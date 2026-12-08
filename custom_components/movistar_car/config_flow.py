import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_PASSWORD, CONF_SCAN_INTERVAL, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    MovistarCarAPI,
    MovistarCarAuthError,
    MovistarCarConnectionError,
    find_service,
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
    MAX_TANK_CAPACITY,
    MIN_SCAN_INTERVAL,
    MIN_TANK_CAPACITY,
)

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
        vol.Optional(
            CONF_ENTERPRISE_KEY, default=DEFAULT_ENTERPRISE_KEY
        ): str,
    }
)


STEP_SETUP_DATA_SCHEMA = STEP_USER_DATA_SCHEMA.extend(
    {
        vol.Required(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): vol.All(
            vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL, max=3600)
        ),
        vol.Required(CONF_TANK_CAPACITY, default=DEFAULT_TANK_CAPACITY): vol.All(
            vol.Coerce(float),
            vol.Range(min=MIN_TANK_CAPACITY, max=MAX_TANK_CAPACITY),
        ),
    }
)


class MovistarCarConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1
    MINOR_VERSION = 2

    def __init__(self) -> None:
        self._session_data: dict = {}
        self._devices: list[dict] = []
        self._username: str = ""
        self._password: str = ""
        self._enterprise_key: str = ""
        self._token: str = ""
        self._options: dict = {}

    async def _async_login(self, user_input: dict) -> tuple[MovistarCarAPI, dict]:
        api = MovistarCarAPI(
            async_get_clientsession(self.hass),
            user_input[CONF_USERNAME],
            user_input[CONF_PASSWORD],
            user_input.get(CONF_ENTERPRISE_KEY, DEFAULT_ENTERPRISE_KEY),
        )
        return api, await api.login()

    async def async_step_user(
        self, user_input: dict | None = None
    ) -> ConfigFlowResult:
        errors = {}

        if user_input is not None:
            self._username = user_input[CONF_USERNAME]
            self._password = user_input[CONF_PASSWORD]
            self._enterprise_key = user_input.get(
                CONF_ENTERPRISE_KEY, DEFAULT_ENTERPRISE_KEY
            )
            self._options = {
                CONF_SCAN_INTERVAL: user_input.get(
                    CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
                ),
                CONF_TANK_CAPACITY: user_input.get(
                    CONF_TANK_CAPACITY, DEFAULT_TANK_CAPACITY
                ),
            }

            try:
                api, self._session_data = await self._async_login(user_input)
            except MovistarCarAuthError:
                errors["base"] = "invalid_auth"
            except MovistarCarConnectionError:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected error during login")
                errors["base"] = "unknown"
            else:
                self._token = api.token
                self._devices = self._session_data.get("Devices") or []

                if not self._devices:
                    errors["base"] = "no_devices"
                elif len(self._devices) == 1:
                    return await self._create_entry(0)
                else:
                    return await self.async_step_select_vehicle()

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_SETUP_DATA_SCHEMA,
            errors=errors,
        )

    async def async_step_select_vehicle(
        self, user_input: dict | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            index = int(user_input[CONF_VEHICLE_INDEX])
            return await self._create_entry(index)

        vehicle_options = {}
        for i, device in enumerate(self._devices):
            name = (device.get("WiFiStatus") or {}).get("SSID") or f"Vehicle {i + 1}"
            serial = device.get("Serial", "")
            label = f"{name} ({serial})" if serial else name
            vehicle_options[str(i)] = label

        return self.async_show_form(
            step_id="select_vehicle",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_VEHICLE_INDEX): vol.In(vehicle_options),
                }
            ),
        )

    async def _create_entry(self, vehicle_index: int) -> ConfigFlowResult:
        device = self._devices[vehicle_index]
        device_id = device.get("Id", 0)
        serial = device.get("Serial", "")
        vehicle_name = (device.get("WiFiStatus") or {}).get(
            "SSID"
        ) or f"Vehicle {vehicle_index + 1}"
        # The service links the device to the car. It is in the login reply.
        service_id = find_service(self._session_data, device_id, None).get("Id", 0)

        await self.async_set_unique_id(str(device_id))
        self._abort_if_unique_id_configured()

        return self.async_create_entry(
            title=vehicle_name,
            data={
                CONF_USERNAME: self._username,
                CONF_PASSWORD: self._password,
                CONF_ENTERPRISE_KEY: self._enterprise_key,
                CONF_TOKEN: self._token,
                CONF_VEHICLE_INDEX: vehicle_index,
                CONF_DEVICE_ID: device_id,
                CONF_SERVICE_ID: service_id,
                CONF_VEHICLE_NAME: vehicle_name,
                "serial": serial,
            },
            options=self._options,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict | None = None
    ) -> ConfigFlowResult:
        errors = {}
        entry = self._get_reauth_entry()

        if user_input is not None:
            try:
                api, session_data = await self._async_login(user_input)
            except MovistarCarAuthError:
                errors["base"] = "invalid_auth"
            except MovistarCarConnectionError:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected error during reauth")
                errors["base"] = "unknown"
            else:
                device_ids = {d.get("Id") for d in session_data.get("Devices") or []}
                if entry.data.get(CONF_DEVICE_ID) not in device_ids:
                    # A different account: it does not have this car.
                    return self.async_abort(reason="wrong_account")

                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_USERNAME: user_input[CONF_USERNAME],
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                        CONF_ENTERPRISE_KEY: user_input.get(
                            CONF_ENTERPRISE_KEY, DEFAULT_ENTERPRISE_KEY
                        ),
                        CONF_TOKEN: api.token,
                    },
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                STEP_USER_DATA_SCHEMA,
                {CONF_USERNAME: entry.data.get(CONF_USERNAME)},
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return MovistarCarOptionsFlow()


class MovistarCarOptionsFlow(OptionsFlow):
    async def async_step_init(
        self, user_input: dict | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        current_interval = self.config_entry.options.get(
            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
        )

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SCAN_INTERVAL, default=current_interval
                    ): vol.All(
                        vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL, max=3600)
                    ),
                    vol.Required(
                        CONF_TANK_CAPACITY,
                        default=self.config_entry.options.get(
                            CONF_TANK_CAPACITY, DEFAULT_TANK_CAPACITY
                        ),
                    ): vol.All(
                        vol.Coerce(float),
                        vol.Range(min=MIN_TANK_CAPACITY, max=MAX_TANK_CAPACITY),
                    ),
                }
            ),
        )
