"""Constants for the LuxorLiving Home Assistant integration."""

DOMAIN = "theben"
PLATFORMS: tuple[str, ...] = ("light", "cover", "climate", "weather", "binary_sensor", "button", "sensor")
RUNTIME_DATA = "runtime_data"
MESH_COORDINATOR = "mesh_coordinator"
CONF_CONNECTOR_TYPE = "connector_type"
CONNECTOR_LUXORLIVING = "luxorliving"
CONNECTOR_LUXORLIVING_IP1 = "luxorliving_ip1"
CONNECTOR_LUXORLIVING_SMARTSTART = "luxorliving_smartstart"
CONNECTOR_BLUETOOTH_MESH = "bluetooth_mesh"
CONF_MESH_FILE = "mesh_file"
CONF_MESH_NET_KEY = "mesh_net_key"
CONF_MESH_APP_KEY = "mesh_app_key"
CONF_MESH_IV_INDEX = "mesh_iv_index"
CONF_MESH_SRC = "mesh_src"
CONF_MESH_ELEMENTS = "mesh_elements"
CONF_MESH_TTL = "mesh_ttl"
CONF_MESH_RETRANSMITS = "mesh_retransmits"
CONF_MESH_IDLE_DISCONNECT = "mesh_idle_disconnect"
CONF_MESH_POLL_INTERVAL = "mesh_poll_interval"
CONF_MESH_STACK = "mesh_stack"
CONF_MESH_CONTEXT = "mesh_context"
CONF_MESH_BLE_ADDRESS = "mesh_ble_address"
MESH_STACK_SERIES_540 = "series_540"
MESH_STACK_DEVICE_540 = "device_540"
DEFAULT_MESH_STACK = MESH_STACK_SERIES_540
DEVICE_540_COORDINATOR = "device_540_coordinator"
DEFAULT_MESH_TTL = 5
DEFAULT_MESH_RETRANSMITS = 3
DEFAULT_MESH_IDLE_DISCONNECT = 30
DEFAULT_MESH_POLL_INTERVAL = 5
CONF_PROJECT_FILE = "project_file"
CONF_PROJECT_DELETE = "project_delete"
CONF_PROJECT_UPLOAD = "project_upload"
CONF_PROJECT_SELECTION = "project_selection"
CONF_INTERFACE_HOST = "interface_host"
CONF_INTERFACE_USERNAME = "interface_username"
CONF_INTERFACE_PASSWORD = "interface_password"
CONF_INTERFACE_VERIFY_SSL = "interface_verify_ssl"
CONF_INTERFACE_TUNNEL_ENABLED = "interface_tunnel_enabled"
CONF_SMARTSTART_POLL_INTERVAL = "smartstart_poll_interval"
DEFAULT_SMARTSTART_POLL_INTERVAL = 5
CONF_KNX_HOST = "knx_host"
CONF_KNX_PORT = "knx_port"
CONF_KNX_LOCAL_IP = "knx_local_ip"
CONF_KNX_ROUTE_BACK = "knx_route_back"
CONF_KNX_SECURE_USER_ID = "knx_secure_user_id"
CONF_KNX_SECURE_USER_PASSWORD = "knx_secure_user_password"
CONF_KNX_SECURE_DEVICE_AUTH = "knx_secure_device_auth"
CONF_KNX_SECURE_KEYRING = "knx_secure_keyring"
CONF_KNX_SECURE_KEYRING_PASSWORD = "knx_secure_keyring_password"
CONF_KNX_SECURE_KEYRING_UPLOAD = "knx_secure_keyring_upload"
PROJECT_STORAGE_DIRS = {
    CONNECTOR_LUXORLIVING_IP1: "theben/luxorliving_ip1",
    CONNECTOR_LUXORLIVING_SMARTSTART: "theben/luxorliving_smartstart",
    CONNECTOR_BLUETOOTH_MESH: "theben/540er",
}

DEFAULT_KNX_PORT = 3671

MANUFACTURER = "Theben"
MODEL = "LUXORliving KNX project"
