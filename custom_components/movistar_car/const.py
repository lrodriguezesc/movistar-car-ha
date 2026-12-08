from datetime import timedelta

DOMAIN = "movistar_car"

API_BASE_URL = "https://api-xmp-cli.net4things.com/API/v3"
API_SESSION_URL = f"{API_BASE_URL}/session"
API_LOCATION_URL = f"{API_BASE_URL}/session/location-status"
API_OBD_CODES_URL = f"{API_BASE_URL}/obd-diagnostic-codes"

API_USER_AGENT = "MovistarMbility/34 CFNetwork/3826.500.111.2.2 Darwin/24.4.0"
DEFAULT_ENTERPRISE_KEY = "8d2e47e5-8ceb-c824-e216-cc68e9aad39c"

# Seconds to wait for the API. Without a limit, a hung server blocks an HA executor thread.
REQUEST_TIMEOUT = 30

CONF_ENTERPRISE_KEY = "enterprise_key"
CONF_VEHICLE_INDEX = "vehicle_index"
CONF_DEVICE_ID = "device_id"
CONF_SERVICE_ID = "service_id"
CONF_VEHICLE_NAME = "vehicle_name"
CONF_TOKEN = "token"

# The API only gives fuel as a percentage, so tank size is a per-car option (litres).
CONF_TANK_CAPACITY = "tank_capacity"
DEFAULT_TANK_CAPACITY = 45.0
MIN_TANK_CAPACITY = 5.0
MAX_TANK_CAPACITY = 200.0

DEFAULT_SCAN_INTERVAL = 300
MIN_SCAN_INTERVAL = 30

# Poll this often while the car moves, if the option is slower.
MOVING_SCAN_INTERVAL = timedelta(seconds=60)

# OBD codes change rarely. Read them once per this interval, and when the car stops.
OBD_REFRESH_INTERVAL = timedelta(hours=1)

# Repair issues
ISSUE_ITV_DUE = "itv_due"
ISSUE_WIFI_PACK_EXPIRY = "wifi_pack_expiry"
ITV_WARN_DAYS = 30
WIFI_PACK_WARN_DAYS = 7

# Event fired by the OBD code event entity
EVENT_NEW_CODE = "new_code"
