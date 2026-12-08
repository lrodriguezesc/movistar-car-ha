import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_SCAN_INTERVAL, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    MovistarCarAPI,
    MovistarCarAuthError,
    MovistarCarConnectionError,
)
from .const import (
    CONF_DEVICE_ID,
    CONF_ENTERPRISE_KEY,
    CONF_SERVICE_ID,
    CONF_TANK_CAPACITY,
    CONF_TOKEN,
    CONF_VEHICLE_INDEX,
    CONF_VEHICLE_NAME,
    DEFAULT_ENTERPRISE_KEY,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TANK_CAPACITY,
    DOMAIN,
    ISSUE_ITV_DUE,
    ISSUE_WIFI_PACK_EXPIRY,
    ITV_WARN_DAYS,
    MOVING_SCAN_INTERVAL,
    OBD_REFRESH_INTERVAL,
    WIFI_PACK_WARN_DAYS,
)
from .consumption import ConsumptionTracker
from .helpers import (
    code_key,
    days_until,
    fuel_liters,
    is_moving,
    new_unsolved_codes,
    range_km,
)

_LOGGER = logging.getLogger(__name__)

AUTH_RETRY_DELAY = timedelta(minutes=10)
AUTH_MAX_RETRIES = 2
STORAGE_VERSION = 1
SAVE_DELAY = 60  # seconds

type MovistarCarConfigEntry = ConfigEntry["MovistarCarCoordinator"]


def consumption_store(hass: HomeAssistant, entry_id: str) -> Store:
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}_{entry_id}_consumption")


@dataclass
class MovistarCarData:
    vehicle_name: str
    device_id: int
    serial: str
    data: dict


class MovistarCarCoordinator(DataUpdateCoordinator[MovistarCarData]):
    config_entry: MovistarCarConfigEntry

    def __init__(self, hass: HomeAssistant, config_entry: ConfigEntry) -> None:
        self.vehicle_index: int = config_entry.data.get(CONF_VEHICLE_INDEX, 0)
        self.service_id: int = config_entry.data.get(CONF_SERVICE_ID, 0)
        self.device_id: int = config_entry.data.get(CONF_DEVICE_ID, 0)
        self.vehicle_name: str = config_entry.data.get(CONF_VEHICLE_NAME, "Movistar Car")
        self.serial: str = config_entry.data.get("serial", "")

        # The update listener reloads only when these change, not on a token save.
        self.loaded_options = dict(config_entry.options)
        self.scan_interval = timedelta(
            seconds=config_entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        )
        self.tank_capacity: float = config_entry.options.get(
            CONF_TANK_CAPACITY, DEFAULT_TANK_CAPACITY
        )

        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} ({config_entry.unique_id})",
            update_interval=self.scan_interval,
            config_entry=config_entry,
        )

        self.api = MovistarCarAPI(
            async_get_clientsession(hass),
            username=config_entry.data[CONF_USERNAME],
            password=config_entry.data[CONF_PASSWORD],
            enterprise_key=config_entry.data.get(
                CONF_ENTERPRISE_KEY, DEFAULT_ENTERPRISE_KEY
            ),
        )
        self.api.set_token(config_entry.data.get(CONF_TOKEN))

        self._store = consumption_store(hass, config_entry.entry_id)
        self.consumption = ConsumptionTracker()
        self._consumption_loaded = False

        self._auth_retry_count: int = 0
        self._next_auth_retry_at: datetime | None = None

        # OBD codes change rarely: fetch them once per OBD_REFRESH_INTERVAL,
        # and again when the car stops.
        self._obd_codes: list | None = None
        self._obd_fetched_at: datetime | None = None
        self._was_moving = False
        # Keys of the unsolved codes already known. None until the first poll,
        # so the codes present at start-up do not fire events.
        self._seen_codes: set[str] | None = None
        self.new_codes: list[dict] = []

    @property
    def device_info(self) -> dict:
        data = self.data.data if self.data else {}
        make, model = data.get("vehicle_make"), data.get("vehicle_model")
        return {
            "identifiers": {(DOMAIN, str(self.device_id))},
            "name": self.vehicle_name,
            "manufacturer": "Movistar",
            "model": " ".join(x for x in (make, model) if x)
            or "Car Connected Device",
            "serial_number": self.serial,
        }

    async def async_save_consumption(self) -> None:
        """Write the consumption state now (on unload), not after SAVE_DELAY."""
        if self._consumption_loaded:
            await self._store.async_save(self.consumption.to_dict())

    async def _async_update_consumption(self, data: dict) -> None:
        """Update the measured consumption and the values that depend on it."""
        if not self._consumption_loaded:
            self.consumption = ConsumptionTracker.from_dict(
                await self._store.async_load()
            )
            self._consumption_loaded = True

        if self.consumption.add_sample(data.get("kilometers"), data.get("fuel")):
            self._store.async_delay_save(self.consumption.to_dict, SAVE_DELAY)

        measured = self.consumption.consumption(self.tank_capacity)
        data["real_consumption"] = measured
        data["consumption_window_km"] = self.consumption.window_km

        # Range: use the measured consumption when we have it, else the certified one.
        liters = fuel_liters(data.get("fuel"), self.tank_capacity)
        data["fuel_liters"] = liters
        data["range_estimate"] = range_km(liters, measured or data.get("avg_consumption"))
        data["range_basis"] = "measured" if measured else "certified"

    def _obd_due(self) -> bool:
        if self._obd_codes is None or self._obd_fetched_at is None:
            return True
        return dt_util.utcnow() - self._obd_fetched_at >= OBD_REFRESH_INTERVAL

    async def _async_fetch(self) -> dict:
        refresh_obd = self._obd_due()
        data = await self.api.get_all_data(
            self.device_id,
            self.vehicle_index,
            self.service_id,
            obd_codes=None if refresh_obd else self._obd_codes,
        )
        if refresh_obd:
            self._obd_codes = data["obd_codes"]
            self._obd_fetched_at = dt_util.utcnow()
        return data

    async def _async_update_data(self) -> MovistarCarData:
        if (
            self._next_auth_retry_at is not None
            and dt_util.utcnow() < self._next_auth_retry_at
        ):
            raise UpdateFailed(
                f"Waiting for auth retry at {self._next_auth_retry_at.isoformat()}"
            )

        try:
            data = await self._async_fetch()
        except MovistarCarAuthError:
            # Try a full re-login once with the stored credentials.
            try:
                self.api.set_token(None)
                data = await self._async_fetch()
            except MovistarCarAuthError as retry_err:
                self._auth_retry_count += 1
                if self._auth_retry_count > AUTH_MAX_RETRIES:
                    self._auth_retry_count = 0
                    self._next_auth_retry_at = None
                    raise ConfigEntryAuthFailed(
                        f"Authentication failed after {AUTH_MAX_RETRIES} retries. "
                        "Please reconfigure."
                    ) from retry_err
                self._next_auth_retry_at = dt_util.utcnow() + AUTH_RETRY_DELAY
                raise UpdateFailed(
                    f"Auth re-login failed, retry {self._auth_retry_count}/"
                    f"{AUTH_MAX_RETRIES} at {self._next_auth_retry_at.isoformat()}"
                ) from retry_err
            except Exception as retry_err:
                raise UpdateFailed(f"Re-login failed: {retry_err}") from retry_err
        except MovistarCarConnectionError as err:
            raise UpdateFailed(f"Connection error: {err}") from err
        except Exception as err:
            raise UpdateFailed(f"Error fetching data: {err}") from err

        # Successful fetch: clear any pending auth retry state.
        self._auth_retry_count = 0
        self._next_auth_retry_at = None

        await self._async_update_consumption(data)
        self._update_motion(data)
        self._update_new_codes(data)
        self._update_issues(data)

        # Save a refreshed token. The update listener does not reload for this.
        if self.api.token and self.api.token != self.config_entry.data.get(CONF_TOKEN):
            self.hass.config_entries.async_update_entry(
                self.config_entry,
                data={**self.config_entry.data, CONF_TOKEN: self.api.token},
            )

        return MovistarCarData(
            vehicle_name=self.vehicle_name,
            device_id=self.device_id,
            serial=self.serial,
            data=data,
        )

    def _update_motion(self, data: dict) -> None:
        """Set ``moving`` and poll faster while the car moves."""
        now_ms = int(dt_util.utcnow().timestamp() * 1000)
        moving = is_moving(data, now_ms)
        data["moving"] = moving

        if self._was_moving and not moving:
            # The car stopped: read the OBD codes on the next poll.
            self._obd_fetched_at = None
        self._was_moving = moving

        self.update_interval = (
            min(MOVING_SCAN_INTERVAL, self.scan_interval)
            if moving
            else self.scan_interval
        )

    def _update_new_codes(self, data: dict) -> None:
        codes = data.get("obd_codes") or []
        unsolved = {code_key(c) for c in codes if not c.get("Solved", True)}
        if self._seen_codes is None:
            self.new_codes = []
        else:
            self.new_codes = new_unsolved_codes(codes, self._seen_codes)
        # A solved code leaves the set, so it fires again if it comes back.
        self._seen_codes = unsolved

    def _update_issues(self, data: dict) -> None:
        """Create or delete the repair issues for the ITV and the WiFi pack."""
        today = dt_util.now().date()
        tz = dt_util.get_default_time_zone()
        entry_id = self.config_entry.entry_id

        itv_days = days_until(data.get("next_itv_date"), today, tz)
        self._set_issue(
            f"{ISSUE_ITV_DUE}_{entry_id}",
            ISSUE_ITV_DUE if itv_days is not None and itv_days > 0 else "itv_overdue",
            itv_days is not None and itv_days <= ITV_WARN_DAYS,
            {"vehicle": self.vehicle_name, "days": str(itv_days)},
            ir.IssueSeverity.ERROR
            if itv_days is not None and itv_days <= 0
            else ir.IssueSeverity.WARNING,
        )

        wifi_days = days_until(data.get("wifi_pack_expiry"), today, tz)
        self._set_issue(
            f"{ISSUE_WIFI_PACK_EXPIRY}_{entry_id}",
            ISSUE_WIFI_PACK_EXPIRY,
            wifi_days is not None and wifi_days <= WIFI_PACK_WARN_DAYS,
            {"vehicle": self.vehicle_name, "days": str(wifi_days)},
            ir.IssueSeverity.WARNING,
        )

    def _set_issue(
        self,
        issue_id: str,
        translation_key: str,
        active: bool,
        placeholders: dict,
        severity: ir.IssueSeverity,
    ) -> None:
        if active:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=severity,
                translation_key=translation_key,
                translation_placeholders=placeholders,
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
