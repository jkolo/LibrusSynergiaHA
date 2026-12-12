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

    assert api._auth_failures == 0  # nie liczone jako odrzucenie hasla
    assert api._client is None


async def test_maintenance_is_not_counted(api) -> None:
    with patch(_GET_TOKEN, side_effect=MaintananceError("m")):
        with pytest.raises(LibrusMaintenanceError):
            await api.async_authenticate()

    assert api._auth_failures == 0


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
    "label", ["message_content", "attachment", "student information", "grades"]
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
async def test_gateway_http_401_becomes_token_error(api, method) -> None:
    _gateway_client(api, status=401)

    async def _login():
        _gateway_client(api, status=401)

    api.async_authenticate = AsyncMock(side_effect=_login)
    with patch("custom_components.librus_apix._token_still_valid", return_value=True):
        assert await getattr(api, method)() is None

    api.async_authenticate.assert_awaited_once()
    assert api._no_access  # po swiezym logowaniu 401 = modul niedostepny


# ---------------------------------------------------------------------------
# Poprawki po review
# ---------------------------------------------------------------------------


def test_probe_is_tri_state() -> None:
    from custom_components.librus_apix import _token_still_valid

    with patch("custom_components.librus_apix.get_student_information"):
        assert _token_still_valid(MagicMock()) is True
    with patch(
        "custom_components.librus_apix.get_student_information",
        side_effect=TokenError("Brak dostepu"),
    ):
        assert _token_still_valid(MagicMock()) is False
    with patch(
        "custom_components.librus_apix.get_student_information",
        side_effect=requests.Timeout("slow"),
    ):
        assert _token_still_valid(MagicMock()) is None


async def test_unknown_probe_result_is_not_reauth_and_not_block(api) -> None:
    _fresh_login(api)
    client = None

    with patch("custom_components.librus_apix._token_still_valid", return_value=None):
        assert await api._with_retry("notes", MagicMock(side_effect=TokenError("x"))) is None

    assert "notes" not in api._no_access
    assert api._client is not None  # sesja zostaje


async def test_grades_unknown_probe_returns_none_not_empty(api) -> None:
    api._client, api._token = MagicMock(), "t"
    with (
        patch("custom_components.librus_apix.get_grades", side_effect=TokenError("x")),
        patch(
            "custom_components.librus_apix.get_student_information",
            side_effect=requests.Timeout("slow"),
        ),
        patch.object(api, "_apply_headers"),
    ):
        assert await api.async_get_grades() is None
    assert api._token == "t"


@pytest.mark.parametrize(
    "error",
    [requests.ConnectionError("down"), ValueError("x"), MaintananceError("m")],
)
async def test_transient_login_failure_blocks_further_logins_briefly(api, error) -> None:
    import time

    with patch(_GET_TOKEN, side_effect=error) as get_token:
        for _ in range(5):
            with pytest.raises((LibrusTransientError, LibrusMaintenanceError)):
                await api.async_authenticate()

    assert get_token.call_count == 1  # reszta cyklu nie loguje sie ponownie
    assert 100 < api._auth_blocked_until - time.monotonic() <= 120
    assert api._auth_failures == 0


async def test_concurrent_logins_produce_one_login(api) -> None:
    import asyncio

    with patch(_GET_TOKEN, return_value="tok") as get_token:
        await asyncio.gather(*(api.async_authenticate() for _ in range(4)))

    assert get_token.call_count == 1


async def test_login_replacing_a_client_closes_the_old_one(api) -> None:
    old = MagicMock()
    api._client, api._token = old, "t"
    with (
        patch(_GET_TOKEN, return_value="tok"),
        patch("custom_components.librus_apix.close_client") as close,
    ):
        await api.async_authenticate()

    close.assert_any_call(old)


async def test_token_error_does_not_reset_a_client_replaced_meanwhile(api) -> None:
    old = MagicMock(name="old")
    api._client, api._token = old, "t"
    newer = MagicMock(name="newer")

    def work(client):
        if client is old:
            api._client = newer  # inna korutyna zdazyla sie zalogowac
            raise TokenError("expired")
        return "ok"

    api.async_authenticate = AsyncMock()
    assert await api._with_retry("notes", work) == "ok"
    assert api._client is newer
    api.async_authenticate.assert_not_called()


async def test_rejected_password_reaches_reauth_across_setup_retries(
    hass, mock_config_entry
) -> None:
    from homeassistant.config_entries import ConfigEntryState

    from custom_components.librus_apix.const import DOMAIN

    mock_config_entry.add_to_hass(hass)
    entry_id = mock_config_entry.entry_id
    with patch(_GET_TOKEN, side_effect=AuthorizationError("bad")) as get_token:
        await hass.config_entries.async_setup(entry_id)
        await hass.async_block_till_done()
        assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
        assert get_token.call_count == 1

        # Ponowna proba setupu w oknie backoffu: bez logowania.
        await hass.config_entries.async_reload(entry_id)
        await hass.async_block_till_done()
        assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
        assert get_token.call_count == 1

        # Po backoffie drugie odrzucenie z rzedu => reauth.
        hass.data[DOMAIN][entry_id].blocked_until = 0.0
        await hass.config_entries.async_reload(entry_id)
        await hass.async_block_till_done()

    assert get_token.call_count == 2
    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler("librus_apix")
    assert any(f["context"]["source"] == "reauth" for f in flows)


async def test_no_access_state_shared_with_auth_state() -> None:
    from custom_components.librus_apix import AuthState

    state = AuthState()
    a = LibrusApiClient("user", "pass", humanize=False, auth_state=state)
    b = LibrusApiClient("user", "pass", humanize=False, auth_state=state)
    a._auth_failures = 1
    a._no_access["notes"] = 5.0

    assert b._auth_failures == 1
    assert b._no_access["notes"] == 5.0


@pytest.mark.parametrize("status", [500, 503, 429, None])
@pytest.mark.parametrize("method", ["async_get_notes", "async_get_attendance_stats"])
async def test_gateway_outage_is_not_a_token_error(api, method, status) -> None:
    lib = _gateway_client(api, refresh_error=AuthorizationError("oauth"))
    lib._session.last_status = status
    api.async_authenticate = AsyncMock()

    assert await getattr(api, method)() is None

    assert api._client is lib          # bez resetu
    assert not api._no_access          # bez blokady
    api.async_authenticate.assert_not_called()


@pytest.mark.parametrize("status", [401, 403])
async def test_gateway_oauth_401_403_are_token_errors(api, status) -> None:
    lib = _gateway_client(api, refresh_error=AuthorizationError("oauth"))
    lib._session.last_status = status

    async def _login():
        api._client = _gateway_client(api, refresh_error=AuthorizationError("oauth"))
        api._client._session.last_status = status

    api.async_authenticate = AsyncMock(side_effect=_login)
    with patch("custom_components.librus_apix._token_still_valid", return_value=True):
        assert await api.async_get_notes() is None

    api.async_authenticate.assert_awaited_once()
    assert "notes" in api._no_access


async def test_gateway_http_403_is_token_error(api) -> None:
    _gateway_client(api, status=403)

    async def _login():
        _gateway_client(api, status=403)

    api.async_authenticate = AsyncMock(side_effect=_login)
    with patch("custom_components.librus_apix._token_still_valid", return_value=True):
        assert await api.async_get_notes() is None

    assert "notes" in api._no_access


def test_isolated_client_records_last_status() -> None:
    from custom_components.librus_apix import isolated_client

    client = isolated_client()
    response = requests.Response()
    response.status_code = 503
    response._content = b""
    with patch("requests.adapters.HTTPAdapter.send", autospec=True, return_value=response):
        client._session.get("https://synergia.librus.pl/x")

    assert client._session.last_status == 503


async def test_login_skipped_flag_for_transient_and_maintenance(api) -> None:
    assert api.take_login_skipped() is False
    api.async_authenticate = AsyncMock(side_effect=LibrusTransientError("x"))
    await api._with_retry("x", MagicMock())
    assert api.take_login_skipped() is True
    assert api.take_login_skipped() is False  # odbior czysci

    api.async_authenticate = AsyncMock(side_effect=LibrusMaintenanceError("m"))
    await api._with_retry("x", MagicMock())
    assert api.take_login_skipped() is True


async def test_credential_retry_delay_only_after_first_rejection(api) -> None:
    import time

    assert api.credential_retry_delay() is None
    api._auth_failures = 1
    api._auth_blocked_until = time.monotonic() + 300
    assert 300 <= api.credential_retry_delay() <= 335
    api._auth_failures = 2
    assert api.credential_retry_delay() is None


async def test_on_demand_wrappers_close_connections(api) -> None:
    api._client, api._token = MagicMock(), "t"
    with patch.object(api, "close_connections") as close:
        api._with_retry = AsyncMock(return_value=None)
        await api.async_get_message_content("1")
        await api.async_download_attachment("/wiadomosci/pobierz_zalacznik/1/2")

    assert close.call_count == 2
