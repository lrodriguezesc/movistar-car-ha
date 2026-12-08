from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import MovistarCarConfigEntry, MovistarCarCoordinator

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: MovistarCarConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([MovistarCarTracker(config_entry.runtime_data)])


class MovistarCarTracker(CoordinatorEntity[MovistarCarCoordinator], TrackerEntity):
    _attr_has_entity_name = True
    _attr_name = "Location"
    _attr_icon = "mdi:car"
    _attr_source_type = SourceType.GPS

    def __init__(self, coordinator: MovistarCarCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.device_id}_tracker"
        self._attr_device_info = coordinator.device_info
        self._attr_extra_state_attributes = {}
        self._update_position()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update_position()
        super()._handle_coordinator_update()

    def _update_position(self) -> None:
        """Use a position only when the GPS says it is valid.

        A bad fix can put the car in a wrong zone, so keep the last valid one.
        """
        if self.coordinator.data is None:
            return
        data = self.coordinator.data.data
        valid = bool(data.get("valid_position"))
        lat, lon = data.get("latitude"), data.get("longitude")
        if valid and lat is not None and lon is not None:
            self._attr_latitude = lat
            self._attr_longitude = lon

        self._attr_extra_state_attributes = {
            key: value
            for key, value in (
                ("heading", data.get("heading")),
                ("speed", data.get("speed")),
                ("gps_valid", data.get("valid_position")),
            )
            if value is not None
        }
