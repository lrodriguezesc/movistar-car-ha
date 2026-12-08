import json
from pathlib import Path

from movistar_car.api import (
    _bytes_to_mb,
    _parse_json,
    _to_number,
    build_data,
    find_device_index,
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
