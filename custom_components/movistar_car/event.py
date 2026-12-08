"""Event entity: fires when a new unsolved OBD code appears."""

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, EVENT_NEW_CODE
from .coordinator import MovistarCarConfigEntry, MovistarCarCoordinator

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: MovistarCarConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([MovistarCarObdEvent(config_entry.runtime_data)])


class MovistarCarObdEvent(CoordinatorEntity[MovistarCarCoordinator], EventEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "obd_code"
    _attr_event_types = [EVENT_NEW_CODE]
    _attr_icon = "mdi:engine-outline"

    def __init__(self, coordinator: MovistarCarCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.device_id}_obd_code"
        self._attr_device_info = coordinator.device_info

    @callback
    def _handle_coordinator_update(self) -> None:
        for code in self.coordinator.new_codes:
            # The code fields are not documented: send the whole record.
            self._trigger_event(EVENT_NEW_CODE, {"code": code})
        super()._handle_coordinator_update()
