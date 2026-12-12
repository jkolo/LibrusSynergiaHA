"""Poczatek cyklu: walidacja sesji i obsluga bledow logowania przy setupie."""

from __future__ import annotations

from unittest.mock import AsyncMock

from homeassistant.config_entries import ConfigEntryState

from custom_components.librus_apix import LibrusAuthError, LibrusTransientError


async def test_cycle_starts_with_student_info(
    hass, mock_config_entry, mock_librus_client, mock_student_info
):
    order: list[str] = []

    def _spy(name, result):
        async def _call(*args, **kwargs):
            order.append(name)
            return result
        return _call

    mock_librus_client.async_get_student_information = _spy(
        "student_info", mock_student_info
    )
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = mock_config_entry.runtime_data.coordinator

    for _ in range(5):
        order.clear()
        mock_librus_client.async_get_grades = _spy("grades", [])
        mock_librus_client.async_get_notes = _spy("notes", [])
        mock_librus_client.async_get_announcements = _spy("announcements", [])
        coordinator._rng.seed(_)
        await coordinator.async_refresh()
        assert order[0] == "student_info"
        assert {"grades", "notes", "announcements"} <= set(order)


async def test_setup_not_ready_on_transient_login_error(
    hass, mock_config_entry, mock_librus_client
):
    mock_librus_client.async_authenticate = AsyncMock(
        side_effect=LibrusTransientError("down")
    )
    mock_config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_starts_reauth_when_credentials_rejected_twice(
    hass, mock_config_entry, mock_librus_client
):
    mock_librus_client.async_authenticate = AsyncMock(
        side_effect=LibrusAuthError("rejected twice")
    )
    mock_config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler("librus_apix")
    assert any(f["context"]["source"] == "reauth" for f in flows)


def test_dead_attendance_frequency_fetcher_removed():
    from custom_components.librus_apix import LibrusApiClient

    assert not hasattr(LibrusApiClient, "async_get_attendance_frequency")
