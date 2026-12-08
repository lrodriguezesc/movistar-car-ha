import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import CONF_DEVICE_ID, DOMAIN
from .coordinator import (
    MovistarCarConfigEntry,
    MovistarCarCoordinator,
    consumption_store,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.DEVICE_TRACKER,
    Platform.EVENT,
]

# Entities removed in 1.3.0. The WiFi password was a sensor state, so the
# recorder kept it in plain text.
REMOVED_ENTITY_KEYS = ("wifi_password",)


async def async_setup_entry(hass: HomeAssistant, entry: MovistarCarConfigEntry) -> bool:
    coordinator = MovistarCarCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    registry = er.async_get(hass)
    for key in REMOVED_ENTITY_KEYS:
        unique_id = f"{DOMAIN}_{coordinator.device_id}_{key}"
        if entity_id := registry.async_get_entity_id("sensor", DOMAIN, unique_id):
            registry.async_remove(entity_id)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: MovistarCarConfigEntry) -> None:
    """Reload only when the options change. A saved token must not reload."""
    if dict(entry.options) != entry.runtime_data.loaded_options:
        await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: MovistarCarConfigEntry) -> bool:
    await entry.runtime_data.async_save_consumption()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the stored consumption data with the entry."""
    await consumption_store(hass, entry.entry_id).async_remove()


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """1.1 -> 1.2: the unique ID is the device ID, not "<email>_<device ID>"."""
    if entry.version > 1:
        return False

    if entry.minor_version < 2:
        device_id = entry.data.get(CONF_DEVICE_ID)
        unique_id = str(device_id) if device_id else entry.unique_id
        hass.config_entries.async_update_entry(
            entry, unique_id=unique_id, minor_version=2
        )
        _LOGGER.debug("Migrated %s to minor version 2", entry.entry_id)

    return True
