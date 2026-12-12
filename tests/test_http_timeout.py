"""Timeout i keep-alive polaczen HTTP do Librusa."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import requests
from librus_apix.client import Token
from librus_apix.exceptions import AuthorizationError

from custom_components.librus_apix import (
    LibrusApiClient,
    close_client,
    isolated_client,
)


def _ok_response(*_args, **_kwargs) -> requests.Response:
    response = requests.Response()
    response.status_code = 200
    response._content = b'{"status": "ok"}'
    return response


def test_get_and_post_get_default_timeout() -> None:
    client = isolated_client()
    client.token = Token(dzienniks="a", sdzienniks="b")
    with patch(
        "requests.adapters.HTTPAdapter.send", autospec=True, side_effect=_ok_response
    ) as send:
        client.get("https://synergia.librus.pl/x")
        client.post("https://synergia.librus.pl/y", data={"a": "b"})

    assert send.call_count == 2
    for call in send.call_args_list:
        assert call.kwargs["timeout"] == (10, 30)


def test_get_token_gets_timeout_too() -> None:
    client = isolated_client()
    with patch(
        "requests.adapters.HTTPAdapter.send", autospec=True, side_effect=_ok_response
    ) as send:
        try:
            client.get_token("u", "p")
        except AuthorizationError:
            pass  # brak ciasteczek w odpowiedzi — interesuje nas tylko timeout

    assert send.call_count >= 3
    assert all(c.kwargs["timeout"] == (10, 30) for c in send.call_args_list)


def test_explicit_timeout_is_respected() -> None:
    client = isolated_client()
    with patch(
        "requests.adapters.HTTPAdapter.send", autospec=True, side_effect=_ok_response
    ) as send:
        client._session.get("https://synergia.librus.pl/x", timeout=3)

    assert send.call_args.kwargs["timeout"] == 3


def test_library_with_block_does_not_close_pool() -> None:
    """`with self._session as s` w bibliotece nie zamyka adapterow (keep-alive)."""
    client = isolated_client()
    client.token = Token(dzienniks="a", sdzienniks="b")
    with (
        patch("requests.adapters.HTTPAdapter.send", autospec=True, side_effect=_ok_response),
        patch("requests.adapters.HTTPAdapter.close") as adapter_close,
    ):
        client.get("https://synergia.librus.pl/x")
        client.get("https://synergia.librus.pl/y")

    adapter_close.assert_not_called()


def test_close_client_closes_adapters() -> None:
    client = isolated_client()
    with patch("requests.adapters.HTTPAdapter.close") as adapter_close:
        close_client(client)

    assert adapter_close.call_count == 2  # http:// i https://


def test_close_client_tolerates_none() -> None:
    close_client(None)


async def test_reset_auth_closes_adapters() -> None:
    api = LibrusApiClient("user", "pass", humanize=False)
    api._client = isolated_client()
    api._token = "t"
    with patch("requests.adapters.HTTPAdapter.close") as adapter_close:
        api._reset_auth()

    assert adapter_close.call_count == 2
    assert api._client is None
    assert api._token is None


async def test_close_connections_closes_current_client() -> None:
    api = LibrusApiClient("user", "pass", humanize=False)
    api._client = isolated_client()
    api._token = "t"
    with patch("requests.adapters.HTTPAdapter.close") as adapter_close:
        api.close_connections()

    assert adapter_close.call_count == 2
    assert api._client is not None  # sesja zostaje, zamykamy tylko pule polaczen


async def test_end_of_cycle_closes_connections(hass, mock_config_entry, mock_librus_client):
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    mock_librus_client.close_connections.reset_mock()

    await mock_config_entry.runtime_data.coordinator.async_refresh()

    mock_librus_client.close_connections.assert_called()


async def test_end_of_cycle_closes_connections_also_on_failure(
    hass, mock_config_entry, mock_librus_client
):
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    mock_librus_client.close_connections.reset_mock()
    mock_librus_client.async_get_grades = AsyncMock(side_effect=RuntimeError("boom"))

    await mock_config_entry.runtime_data.coordinator.async_refresh()

    mock_librus_client.close_connections.assert_called()


async def test_unload_closes_connections(hass, mock_config_entry, mock_librus_client):
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    mock_librus_client.close_connections.reset_mock()

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)

    mock_librus_client.close_connections.assert_called_once()


async def test_config_flow_validation_closes_client(hass) -> None:
    from custom_components.librus_apix.config_flow import validate_input

    def _fake_get_token(self, username, password):
        self.token = Token(dzienniks="d", sdzienniks="s")
        return self.token

    with (
        patch("librus_apix.client.Client.get_token", _fake_get_token),
        patch("requests.adapters.HTTPAdapter.close") as adapter_close,
    ):
        await validate_input(hass, {"username": "ewa", "password": "x"})

    assert adapter_close.call_count == 2
