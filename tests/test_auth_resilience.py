"""Stany logowania, blokada modulu bez dostepu i obsluga innych wyjatkow."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import requests
from librus_apix.exceptions import (
    AuthorizationError,
    MaintananceError,
    ParseError,
    TokenError,
    TokenKeyError,
)

from custom_components.librus_apix import (
    LibrusApiClient,
    LibrusAuthError,
    LibrusMaintenanceError,
    LibrusTransientError,
)

_GET_TOKEN = "librus_apix.client.Client.get_token"


@pytest.fixture
def api() -> LibrusApiClient:
    return LibrusApiClient("user", "pass", humanize=False)


# ---------------------------------------------------------------------------
# async_authenticate — tabela stanow
# ---------------------------------------------------------------------------


async def test_authenticate_success_resets_backoff(api) -> None:
    api._auth_failures = 1
    api._auth_blocked_until = 0.0
    with patch(_GET_TOKEN, return_value="tok"):
        assert await api.async_authenticate()

    assert api._auth_failures == 0
    assert api._auth_blocked_until == 0.0
    assert api._client is not None


@pytest.mark.parametrize(
    "error",
    [
        requests.ConnectionError("down"),
        requests.Timeout("slow"),
        ValueError("not json"),
        KeyError("status"),
        IndexError("errors"),
    ],
)
async def test_transient_errors_are_not_counted(api, error) -> None:
    with patch(_GET_TOKEN, side_effect=error):
        with pytest.raises(LibrusTransientError):
            await api.async_authenticate()

    assert api._auth_failures == 0
    assert api._auth_blocked_until == 0.0
    assert api._client is None


async def test_maintenance_is_not_counted(api) -> None:
    with patch(_GET_TOKEN, side_effect=MaintananceError("m")):
        with pytest.raises(LibrusMaintenanceError):
            await api.async_authenticate()

    assert api._auth_failures == 0
    assert api._auth_blocked_until == 0.0


@pytest.mark.parametrize("error", [AuthorizationError("bad"), TokenKeyError("bad")])
async def test_rejected_credentials_back_off_then_raise_auth_error(api, error) -> None:
    with patch(_GET_TOKEN, side_effect=error) as get_token:
        # 1. odrzucenie: liczone, backoff 5 min, jeszcze nie reauth.
        with pytest.raises(LibrusTransientError):
            await api.async_authenticate()
        assert api._auth_failures == 1
        wait = api._auth_blocked_until - __import__("time").monotonic()
        assert 290 < wait <= 300

        # W backoffie: bez zapytania do Librusa, nie liczone.
        with pytest.raises(LibrusTransientError):
            await api.async_authenticate()
        assert get_token.call_count == 1
        assert api._auth_failures == 1

        # Po backoffie: drugie odrzucenie z rzedu = LibrusAuthError, backoff x2.
        api._auth_blocked_until = 0.0
        with pytest.raises(LibrusAuthError):
            await api.async_authenticate()
        assert api._auth_failures == 2
        wait = api._auth_blocked_until - __import__("time").monotonic()
        assert 590 < wait <= 600


async def test_backoff_is_capped_at_two_hours(api) -> None:
    api._auth_failures = 10
    with patch(_GET_TOKEN, side_effect=AuthorizationError("bad")):
        with pytest.raises(LibrusAuthError):
            await api.async_authenticate()

    wait = api._auth_blocked_until - __import__("time").monotonic()
    assert 7190 < wait <= 7200


# ---------------------------------------------------------------------------
# _with_retry — logowanie
# ---------------------------------------------------------------------------


async def test_with_retry_returns_none_on_transient_login_error(api) -> None:
    api.async_authenticate = AsyncMock(side_effect=LibrusTransientError("down"))
    work = MagicMock()

    assert await api._with_retry("x", work) is None
    work.assert_not_called()
    assert api._auth_failures == 0


async def test_with_retry_propagates_auth_error(api) -> None:
    api.async_authenticate = AsyncMock(side_effect=LibrusAuthError("bad password"))

    with pytest.raises(LibrusAuthError):
        await api._with_retry("x", MagicMock())


# ---------------------------------------------------------------------------
# _with_retry — "Brak dostepu" (TokenError) i blokada modulu
# ---------------------------------------------------------------------------


def _fresh_login(api):
    async def _login():
        api._client = MagicMock(name="fresh")
        api._token = "t"
        return True

    api.async_authenticate = AsyncMock(side_effect=_login)


async def test_token_error_on_old_client_relogs_without_probe(api) -> None:
    old = MagicMock(name="old")
    api._client, api._token = old, "t"
    _fresh_login(api)
    calls: list = []

    def work(client):
        calls.append(client)
        if client is old:
            raise TokenError("expired")
        return "ok"

    with patch("custom_components.librus_apix._token_still_valid") as probe:
        assert await api._with_retry("notes", work) == "ok"

    probe.assert_not_called()
    assert api.async_authenticate.await_count == 1
    assert calls[0] is old and calls[1] is not old
    assert "notes" not in api._no_access


async def test_no_access_after_fresh_login_blocks_module(api) -> None:
    _fresh_login(api)
    work = MagicMock(side_effect=TokenError("Brak dostepu"))

    with patch("custom_components.librus_apix._token_still_valid", return_value=True):
        assert await api._with_retry("notes", work) is None

    assert work.call_count == 1
    assert api._client is not None  # sesja dziala, nie resetujemy
    import time
    assert 3590 < api._no_access["notes"] - time.monotonic() <= 3600

    # Aktywna blokada: None bez zapytania i bez logowania.
    work.reset_mock()
    api.async_authenticate.reset_mock()
    assert await api._with_retry("notes", work) is None
    work.assert_not_called()
    api.async_authenticate.assert_not_called()


async def test_repeated_no_access_blocks_for_a_day(api) -> None:
    import time

    _fresh_login(api)
    work = MagicMock(side_effect=TokenError("Brak dostepu"))
    with patch("custom_components.librus_apix._token_still_valid", return_value=True):
        await api._with_retry("notes", work)
        api._no_access["notes"] = time.monotonic() - 1  # blokada wygasla
        await api._with_retry("notes", work)

    assert 86390 < api._no_access["notes"] - time.monotonic() <= 86400


async def test_successful_fetch_clears_no_access_history(api) -> None:
    import time

    _fresh_login(api)
    with patch("custom_components.librus_apix._token_still_valid", return_value=True):
        await api._with_retry("notes", MagicMock(side_effect=TokenError("x")))
    api._no_access["notes"] = time.monotonic() - 1
    assert await api._with_retry("notes", lambda c: "ok") == "ok"

    with patch("custom_components.librus_apix._token_still_valid", return_value=True):
        await api._with_retry("notes", MagicMock(side_effect=TokenError("x")))
    assert api._no_access["notes"] - time.monotonic() <= 3600  # znowu 1 h


async def test_dead_session_after_fresh_login_raises_auth_error(api) -> None:
    _fresh_login(api)

    with patch("custom_components.librus_apix._token_still_valid", return_value=False):
        with pytest.raises(LibrusAuthError):
            await api._with_retry("notes", MagicMock(side_effect=TokenError("x")))

    assert "notes" not in api._no_access
    assert api._client is None


@pytest.mark.parametrize(
    "label", ["message_content", "attachment", "list_messages", "student information"]
)
async def test_on_demand_and_session_labels_are_never_blocked(api, label) -> None:
    _fresh_login(api)

    with patch("custom_components.librus_apix._token_still_valid", return_value=True):
        assert await api._with_retry(label, MagicMock(side_effect=TokenError("x"))) is None

    assert label not in api._no_access


# ---------------------------------------------------------------------------
# _with_retry — inne wyjatki
# ---------------------------------------------------------------------------


async def test_other_exception_returns_none_without_reset_or_retry(api, caplog) -> None:
    client = MagicMock()
    api._client, api._token = client, "t"
    api.async_authenticate = AsyncMock()
    work = MagicMock(side_effect=ParseError("layout changed"))

    with caplog.at_level(logging.DEBUG, logger="custom_components.librus_apix"):
        assert await api._with_retry("homework", work) is None

    assert work.call_count == 1
    assert api._client is client and api._token == "t"
    api.async_authenticate.assert_not_called()
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert warnings[0].exc_info is None
    assert "homework" in warnings[0].getMessage()
    assert any(r.levelno == logging.DEBUG and r.exc_info for r in caplog.records)


async def test_request_timeout_in_work_keeps_session(api) -> None:
    client = MagicMock()
    api._client, api._token = client, "t"

    assert await api._with_retry("x", MagicMock(side_effect=requests.Timeout("slow"))) is None
    assert api._client is client


# ---------------------------------------------------------------------------
# Gateway API: 401 / AuthorizationError -> TokenError
# ---------------------------------------------------------------------------


def _gateway_client(api, *, refresh_error=None, status=200):
    lib = MagicMock()
    if refresh_error:
        lib.refresh_oauth.side_effect = refresh_error
    response = MagicMock()
    response.status_code = status
    response.json.return_value = {}
    lib.get.return_value = response
    api._client, api._token = lib, "t"
    return lib


@pytest.mark.parametrize("method", ["async_get_notes", "async_get_attendance_stats"])
async def test_gateway_refresh_authorization_error_becomes_token_error(api, method) -> None:
    _gateway_client(api, refresh_error=AuthorizationError("oauth"))

    async def _login():
        api._client = _gateway_client(api, refresh_error=AuthorizationError("oauth"))

    # stary klient -> reset i ponowne logowanie, nie wyjatek z _with_retry
    api.async_authenticate = AsyncMock(side_effect=_login)
    with patch("custom_components.librus_apix._token_still_valid", return_value=True):
        assert await getattr(api, method)() is None

    api.async_authenticate.assert_awaited_once()  # TokenError -> re-login


@pytest.mark.parametrize("method", ["async_get_notes", "async_get_attendance_stats"])
async def test_gateway_http_401_becomes_token_error(api, method) -> None:
    _gateway_client(api, status=401)

    async def _login():
        _gateway_client(api, status=401)

    api.async_authenticate = AsyncMock(side_effect=_login)
    with patch("custom_components.librus_apix._token_still_valid", return_value=True):
        assert await getattr(api, method)() is None

    api.async_authenticate.assert_awaited_once()
    assert api._no_access  # po swiezym logowaniu 401 = modul niedostepny
