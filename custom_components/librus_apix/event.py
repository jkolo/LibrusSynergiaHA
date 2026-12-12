"""Event entities for the Librus APIX integration (v3.0).

Replaces the legacy `hass.bus.fire` mechanism. Each event entity (`new_grade`,
`new_message`, `new_exam`, `new_announcement`, `new_absence`, `new_homework`,
`new_schedule_event`, `new_note`, `new_behavior_entry`,
`new_timetable_change`) reads pending
payloads from the coordinator on every refresh — when present, it triggers
an event of type `"new"` carrying the payload as attributes.

Automation migrates from `trigger.platform=event, event_type=librus_apix_*`
to `trigger.platform=state, entity_id=event.<student>_<key>` — state-based
triggers are easier to write, history is persisted, and dashboard cards see
the latest event without a custom template.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.event import EventEntity, EventEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import LibrusDataUpdateCoordinator
from .entity import LibrusBaseEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class LibrusEventEntityDescription(EventEntityDescription):
    """Description for Librus event entities."""


EVENTS: tuple[LibrusEventEntityDescription, ...] = (
    LibrusEventEntityDescription(
        key="new_grade",
        translation_key="new_grade",
        icon="mdi:school",
        event_types=["new"],
    ),
    LibrusEventEntityDescription(
        key="new_message",
        translation_key="new_message",
        icon="mdi:email",
        event_types=["new"],
    ),
    LibrusEventEntityDescription(
        key="new_exam",
        translation_key="new_exam",
        icon="mdi:calendar-alert",
        event_types=["new"],
    ),
    LibrusEventEntityDescription(
        key="new_announcement",
        translation_key="new_announcement",
        icon="mdi:bullhorn",
        event_types=["new"],
    ),
    LibrusEventEntityDescription(
        key="new_absence",
        translation_key="new_absence",
        icon="mdi:account-remove",
        event_types=["new"],
    ),
    LibrusEventEntityDescription(
        key="new_homework",
        translation_key="new_homework",
        icon="mdi:book-plus",
        event_types=["new"],
    ),
    LibrusEventEntityDescription(
        key="new_schedule_event",
        translation_key="new_schedule_event",
        icon="mdi:calendar-plus",
        event_types=["new"],
    ),
    LibrusEventEntityDescription(
        key="new_note",
        translation_key="new_note",
        icon="mdi:alert-box-outline",
        event_types=["new"],
    ),
    LibrusEventEntityDescription(
        key="new_timetable_change",
        translation_key="new_timetable_change",
        icon="mdi:swap-horizontal",
        event_types=["new"],
    ),
    LibrusEventEntityDescription(
        key="new_behavior_entry",
        translation_key="new_behavior_entry",
        icon="mdi:emoticon-outline",
        event_types=["new"],
    ),
)


class LibrusEvent(LibrusBaseEntity, EventEntity):
    """Generic event entity backed by a coordinator pending-events queue."""

    entity_description: LibrusEventEntityDescription

    def __init__(
        self,
        coordinator: LibrusDataUpdateCoordinator,
        config_entry: ConfigEntry,
        description: LibrusEventEntityDescription,
    ) -> None:
        super().__init__(coordinator, config_entry)
        self.entity_description = description
        self._attr_unique_id = f"{config_entry.entry_id}_{description.key}"

    @callback
    def _handle_coordinator_update(self) -> None:
        """Emit every pending event of this entity's key (oldest first).

        Kazdy element dostaje wlasny zapis stanu, zeby N zdarzen w cyklu dalo
        N zmian stanu (`state_changed`), a nie jedna scalona.
        """
        pending = self.coordinator.consume_pending_events(self.entity_description.key)
        for payload in pending:
            self._trigger_event("new", payload)
            self.async_write_ha_state()
        if not pending:
            super()._handle_coordinator_update()


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Librus event entities from a config entry."""
    coordinator: LibrusDataUpdateCoordinator = config_entry.runtime_data.coordinator
    async_add_entities(
        LibrusEvent(coordinator, config_entry, description)
        for description in EVENTS
    )
