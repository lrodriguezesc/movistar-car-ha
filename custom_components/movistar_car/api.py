"""Client for the Movistar Mobility API (net4things), plus the pure parser."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

import aiohttp

from .const import (
    API_LOCATION_URL,
    API_OBD_CODES_URL,
    API_SESSION_URL,
    API_USER_AGENT,
    DEFAULT_ENTERPRISE_KEY,
    REQUEST_TIMEOUT,
)

_LOGGER = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": API_USER_AGENT,
    "Content-Type": "application/json; charset=utf-8",
    "Accept": "plain/text,application/json",
}


def _to_number(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_json(value):
    if not isinstance(value, str):
        return None
    try:
        return json.loads(value)
    except ValueError:
        return None


def _bytes_to_mb(value) -> float | None:
    if value is None:
        return None
    return round(value / 1024 / 1024, 2)


def _is_server_error(status: int) -> bool:
    """A server error or rate limit is an outage, not a credential problem."""
    return status >= 500 or status == 429


class MovistarCarAuthError(Exception):
    pass


class MovistarCarConnectionError(Exception):
    pass


class MovistarCarAPIError(Exception):
    pass


def find_device_index(session_data: dict, device_id: int, fallback: int = 0) -> int:
    """Position of the device in ``Devices``. The location endpoint uses it.

    The order of the list can change, so look it up on every poll from the
    device ID. Use the stored index only when the ID is not in the list.
    """
    for i, device in enumerate(session_data.get("Devices") or []):
        if device.get("Id") == device_id:
            return i
    return fallback


def find_service(session_data: dict, device_id, service_id) -> dict:
    """The service of the device: by service ID first, then by device ID."""
    services = session_data.get("Services") or []
    for service in services:
        if service_id and service.get("Id") == service_id:
            return service
    for service in services:
        if device_id is not None and service.get("DeviceId") == device_id:
            return service
    return {}


def find_status(location_data: dict, service_id) -> dict:
    """The location status of this service. Never another car's.

    ``Status`` is a list and its order does not follow ``Devices`` for shared
    cars, so match by ``ServiceId``. Empty if this service is not in the list.
    """
    status_list = location_data.get("Status") or []
    if not service_id:
        return status_list[0] if len(status_list) == 1 else {}
    for status in status_list:
        if status.get("ServiceId") == service_id:
            return status
    return {}


def build_data(
    session_data: dict,
    location_data: dict,
    obd_codes: list,
    vehicle_index: int,
    service_id: int,
    now_ms: int | None = None,
) -> dict:
    """Combine the API replies into one flat dict. No I/O, so it is easy to test."""
    devices = session_data.get("Devices") or []
    device = devices[vehicle_index] if vehicle_index < len(devices) else {}

    wifi = device.get("WiFiStatus") or {}

    service = find_service(session_data, device.get("Id"), service_id)
    status = find_status(location_data, service.get("Id") or service_id)
    latest_event = status.get("LatestEvent") or {}
    vehicles = session_data.get("Vehicles") or []
    vehicle = next(
        (v for v in vehicles if v.get("Id") == service.get("VehicleId")), {}
    )
    service_wifi = service.get("WiFiStatus") or {}
    packs = service_wifi.get("DataPacks") or []
    pack = packs[0] if packs else {}
    theft = service.get("TheftAlarmStatus") or {}
    extra = {e.get("Name"): e.get("Value") for e in service.get("ExtraData") or []}

    if now_ms is None:
        now_ms = int(datetime.now(UTC).timestamp() * 1000)

    return {
        # Service / vehicle data
        "vehicle_make": vehicle.get("Make"),
        "vehicle_model": vehicle.get("Model"),
        "vehicle_year": vehicle.get("ManufacturingYear"),
        "next_itv_date": vehicle.get("NextVTIDate"),
        "avg_consumption": vehicle.get("ConsumptionAverage"),
        "co2_certified": vehicle.get("CO2Certified"),
        "scoring_daily": _to_number(extra.get("SCORING_DAILY")),
        "scoring_monthly": _parse_json(extra.get("SCORING_MONTHLY")),
        "alarm_armed": theft.get("Armed"),
        "alarm_date": theft.get("AlarmDate"),
        "wifi_pack_used_mb": _bytes_to_mb(pack.get("Used")),
        "wifi_pack_size_mb": _bytes_to_mb(pack.get("Size")),
        "wifi_pack_expiry": pack.get("ExpirationDate"),
        # Device data
        "device_id": device.get("Id"),
        "serial": device.get("Serial"),
        "voltage": device.get("Voltage"),
        "connected": device.get("Connected", False),
        "kilometers": device.get("Kilometers"),
        "last_reception": device.get("LastReception"),
        "device_status": device.get("DeviceStatus"),
        "activation_date": device.get("ActivationDate"),
        "association_date": device.get("AssociationDate"),
        "battery_level": device.get("BatteryLevel"),
        "incompatible": device.get("Incompatible", False),
        "disconnection_date": device.get("DisconnectionDate"),
        # WiFi data
        "wifi_enabled": wifi.get("Enabled"),
        "wifi_ssid": wifi.get("SSID"),
        "wifi_password": wifi.get("Password"),
        "wifi_ip_address": wifi.get("IPAddress"),
        # SIM data
        "sim_serial": device.get("SIMSerial"),
        "sim_number": device.get("SIMNumber"),
        # Location data
        "service_id": status.get("ServiceId") or service.get("Id"),
        "latitude": latest_event.get("Latitude"),
        "longitude": latest_event.get("Longitude"),
        "speed": latest_event.get("Speed"),
        "fuel": latest_event.get("Fuel"),
        "heading": latest_event.get("Heading"),
        "valid_position": latest_event.get("ValidPosition", False),
        "location_time": latest_event.get("Date"),
        "total_kilometers": status.get("TotalKilometers"),
        "event_type": latest_event.get("EventType"),
        "parking_status": status.get("OnStreetParkingStatus"),
        # OBD data
        "errors": any(not c.get("Solved", True) for c in obd_codes),
        "error_count": sum(1 for c in obd_codes if not c.get("Solved", True)),
        "obd_codes": obd_codes,
        # Meta
        "data_synced": now_ms,
    }


class MovistarCarAPI:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str,
        password: str,
        enterprise_key: str | None = None,
    ) -> None:
        self._session = session
        self.username = username
        self.password = password
        self.enterprise_key = enterprise_key or DEFAULT_ENTERPRISE_KEY
        self.token: str | None = None

    def set_token(self, token: str | None) -> None:
        self.token = token

    async def _request(
        self, method: str, url: str, *, json_body: dict | None = None, auth: bool = True
    ) -> tuple[int, Any]:
        """Send one request. Returns (status, JSON body or None).

        Network errors and timeouts become ``MovistarCarConnectionError``.
        """
        headers = dict(_HEADERS)
        if auth:
            if not self.token:
                raise MovistarCarAuthError("Not authenticated")
            headers["Token"] = self.token
        try:
            async with self._session.request(
                method,
                url,
                json=json_body,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as resp:
                if resp.status != 200:
                    return resp.status, None
                # The API does not always send a JSON content type.
                return resp.status, await resp.json(content_type=None)
        except (TimeoutError, aiohttp.ClientError, ValueError) as err:
            raise MovistarCarConnectionError(f"Connection failed: {err!r}") from err

    async def login(self) -> dict:
        """Full login with credentials. Returns session data."""
        status, data = await self._request(
            "PUT",
            API_SESSION_URL,
            json_body={
                "Username": self.username,
                "Password": self.password,
                "EnterpriseKey": self.enterprise_key,
            },
            auth=False,
        )
        if _is_server_error(status):
            raise MovistarCarConnectionError(f"Login failed with server status {status}")
        if status != 200 or not isinstance(data, dict):
            raise MovistarCarAuthError(f"Login failed with status {status}")

        self.token = data.get("Token")
        if not self.token:
            raise MovistarCarAuthError("No token in login response")
        return data.get("Data", data)

    async def validate_token(self) -> dict | None:
        """Session data if the stored token is valid, None if it was rejected.

        A server error raises ``MovistarCarConnectionError``: an outage must
        not start a new login (the API limits logins).
        """
        if not self.token:
            return None
        status, data = await self._request("GET", API_SESSION_URL)
        if status == 200 and isinstance(data, dict):
            return data
        if _is_server_error(status):
            raise MovistarCarConnectionError(f"Session check failed: {status}")
        return None

    async def authenticate(self) -> dict:
        """Try the stored token first, log in only if it was rejected."""
        data = await self.validate_token()
        if data is not None:
            return data
        return await self.login()

    async def get_location(self, vehicle_index: int = 0) -> dict:
        status, data = await self._request(
            "GET", f"{API_LOCATION_URL}/{vehicle_index}"
        )
        if status == 401:
            raise MovistarCarAuthError("Token expired")
        if status != 200 or not isinstance(data, dict):
            raise MovistarCarAPIError(f"Location request failed: {status}")
        return data

    async def get_obd_codes(self, service_id: int) -> list:
        status, data = await self._request(
            "POST", f"{API_OBD_CODES_URL}/{service_id}/query"
        )
        if status == 401:
            raise MovistarCarAuthError("Token expired")
        if status == 404:
            return []
        if status != 200:
            _LOGGER.warning("OBD codes request failed: %s", status)
            return []
        return data if isinstance(data, list) else []

    async def get_all_data(
        self,
        device_id: int,
        vehicle_index: int,
        service_id: int,
        obd_codes: list | None = None,
    ) -> dict:
        """Fetch everything for one car. Pass ``obd_codes`` to skip that request."""
        session_data = await self.authenticate()
        index = find_device_index(session_data, device_id, vehicle_index)
        service = find_service(session_data, device_id, service_id)
        wanted = service.get("Id") or service_id
        location = await self.get_location(index)
        if wanted and not find_status(location, wanted):
            # The position in Devices is not the location index for every car
            # (shared cars): try the other positions until the service matches.
            count = max(
                len(session_data.get("Devices") or []),
                len(session_data.get("Services") or []),
            )
            for other in range(count):
                if other == index:
                    continue
                candidate = await self.get_location(other)
                if find_status(candidate, wanted):
                    location = candidate
                    break
            else:
                _LOGGER.warning("No location status for service %s", wanted)

        if obd_codes is None:
            real_service_id = wanted
            obd_codes = (
                await self.get_obd_codes(real_service_id) if real_service_id else []
            )

        return build_data(session_data, location, obd_codes, index, service_id)
