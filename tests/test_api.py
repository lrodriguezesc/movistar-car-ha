import asyncio
import copy
import json
from pathlib import Path

from movistar_car.api import (
    MovistarCarAPI,
    _bytes_to_mb,
    _parse_json,
    _to_number,
    build_data,
    find_device_index,
    find_status,
)
from movistar_car.helpers import fuel_liters, range_km

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "session.json").read_text())
LOCATION = {
    "Status": [
        {
            "ServiceId": 10,
            "TotalKilometers": 973.6,
            "OnStreetParkingStatus": 0,
            "LatestEvent": {
                "Latitude": 40.0,
                "Longitude": -3.0,
                "ValidPosition": True,
                "Speed": 0.0,
                "Fuel": 80.0,
                "Heading": 158,
                "Date": 1700000000000,
                "EventType": 5002,
            },
        }
    ]
}


CODES = [{"Solved": False}, {"Solved": True}]


def data(session=FIXTURE, codes=CODES, service_id=10):
    return build_data(session, LOCATION, codes, 0, service_id)


def test_converters():
    assert _to_number("89") == 89.0
    assert _to_number(None) is None
    assert _to_number("x") is None
    assert _parse_json('{"a": 1}') == {"a": 1}
    assert _parse_json("not json") is None
    assert _parse_json(None) is None
    assert _bytes_to_mb(1048576) == 1.0
    assert _bytes_to_mb(None) is None


def test_vehicle_and_service_data():
    d = data()
    assert (d["vehicle_make"], d["vehicle_model"], d["vehicle_year"]) == ("OPEL", "CORSA", 2014)
    assert d["avg_consumption"] == 5.1
    assert d["scoring_daily"] == 89.0
    assert d["scoring_monthly"]["2026"][:3] == [82, 94, 99]
    assert d["alarm_armed"] is False


def test_wifi_uses_service_pack_not_device():
    d = data()
    # Device-level values are 14.4 and 0. The real pack is on the service.
    assert d["wifi_pack_size_mb"] == 20480.0
    assert d["wifi_pack_used_mb"] == 2.96
    assert d["wifi_pack_expiry"] == 1794956400000


def test_fuel_litres_and_certified_range_use_tank_capacity():
    d = data()
    liters = fuel_liters(d["fuel"], 50)
    assert liters == 40.0  # 80 % of 50 L
    assert range_km(liters, d["avg_consumption"]) == round(40.0 / 5.1 * 100)


def test_obd_errors_count_unsolved_only():
    d = data()
    assert d["errors"] is True
    assert d["error_count"] == 1


def test_service_found_by_device_id_when_service_id_unknown():
    d = data(service_id=0)  # service_id 0 does not match, DeviceId does
    assert d["vehicle_model"] == "CORSA"


def test_device_index_found_by_device_id():
    device_id = FIXTURE["Devices"][0]["Id"]
    assert find_device_index(FIXTURE, device_id, fallback=5) == 0
    assert find_device_index(FIXTURE, -1, fallback=5) == 5  # unknown: stored index


def test_missing_service_does_not_crash():
    d = data(session={"Devices": FIXTURE["Devices"]}, codes=[])
    assert d["vehicle_model"] is None
    assert d["scoring_daily"] is None
    assert d["wifi_pack_size_mb"] is None


# --- Shared car: two devices, and the location index does not follow Devices ---

def two_cars():
    session = copy.deepcopy(FIXTURE)
    device, service = session["Devices"][0], session["Services"][0]
    shared_device = dict(device, Id=device["Id"] + 1000, Serial="SHARED")
    shared_service = dict(service, Id=20, DeviceId=shared_device["Id"])
    session["Devices"] = [device, shared_device]
    session["Services"] = [service, shared_service]
    return session, shared_device["Id"]


def status(service_id, km, fuel):
    return {"ServiceId": service_id, "TotalKilometers": km, "LatestEvent": {"Fuel": fuel}}


OWN = status(10, 115000.0, 10.0)
SHARED = status(20, 26000.0, 97.0)


def test_status_matched_by_service_id_not_position():
    session, _ = two_cars()
    result = build_data(session, {"Status": [OWN, SHARED]}, [], 1, 20)
    assert result["service_id"] == 20
    assert result["total_kilometers"] == 26000.0
    assert result["fuel"] == 97.0


def test_other_car_status_is_never_used():
    session, _ = two_cars()
    result = build_data(session, {"Status": [OWN]}, [], 1, 20)
    assert result["fuel"] is None
    assert result["total_kilometers"] is None


def test_find_status_without_service_id():
    assert find_status({"Status": [OWN]}, None) == OWN
    assert find_status({"Status": [OWN, SHARED]}, None) == {}


class FakeAPI(MovistarCarAPI):
    """The shared car is at Devices[1] but at location index 0."""

    def __init__(self, session, locations):
        super().__init__(None, "u", "p")
        self.session, self.locations, self.calls = session, locations, []

    async def authenticate(self):
        return self.session

    async def get_location(self, vehicle_index=0):
        self.calls.append(vehicle_index)
        return self.locations[vehicle_index]

    async def get_obd_codes(self, service_id):
        self.obd_service = service_id
        return []


def test_get_all_data_tries_other_location_indexes():
    session, shared_id = two_cars()
    api = FakeAPI(session, {0: {"Status": [SHARED]}, 1: {"Status": [OWN]}})
    result = asyncio.run(api.get_all_data(shared_id, 1, 20))
    assert api.calls == [1, 0]
    assert result["fuel"] == 97.0
    assert result["device_id"] == shared_id
    assert api.obd_service == 20


def test_get_all_data_single_request_when_index_matches():
    session, shared_id = two_cars()
    api = FakeAPI(session, {1: {"Status": [SHARED]}})
    asyncio.run(api.get_all_data(shared_id, 1, 20))
    assert api.calls == [1]
