from enum import IntEnum
from typing import Callable


class Models(IntEnum):
    # Foundation models
    CONFIGURATION_SERVER = 0x0000
    CONFIGURATION_CLIENT = 0x0001
    HEALTH_SERVER = 0x0002
    HEALTH_CLIENT = 0x0003

    # Generic models
    GENERIC_ONOFF_SERVER = 0x1000
    GENERIC_ONOFF_CLIENT = 0x1001
    GENERIC_LEVEL_SERVER = 0x1002
    GENERIC_LEVEL_CLIENT = 0x1003
    GENERIC_DEFAULT_TRANSITION_TIME_SERVER = 0x1004
    GENERIC_DEFAULT_TRANSITION_TIME_CLIENT = 0x1005
    GENERIC_POWER_ONOFF_SERVER = 0x1006
    GENERIC_POWER_ONOFF_SETUP_SERVER = 0x1007
    GENERIC_POWER_ONOFF_CLIENT = 0x1008
    GENERIC_POWER_LEVEL_SERVER = 0x1009
    GENERIC_POWER_LEVEL_SETUP_SERVER = 0x100A
    GENERIC_POWER_LEVEL_CLIENT = 0x100B
    GENERIC_BATTERY_SERVER = 0x100C
    GENERIC_BATTERY_CLIENT = 0x100D
    GENERIC_LOCATION_SERVER = 0x100E
    GENERIC_LOCATION_SETUP_SERVER = 0x100F
    GENERIC_LOCATION_CLIENT = 0x1010
    GENERIC_ADMIN_PROPERTY_SERVER = 0x1011
    GENERIC_MANUFACTURER_PROPERTY_SERVER = 0x1012
    GENERIC_USER_PROPERTY_SERVER = 0x1013
    GENERIC_CLIENT_PROPERTY_SERVER = 0x1014
    GENERIC_PROPERTY_CLIENT = 0x1015

    # Sensor models
    SENSOR_SERVER = 0x1100
    SENSOR_SETUP_SERVER = 0x1101
    SENSOR_CLIENT = 0x1102

    # Time and Scene models
    TIME_SERVER = 0x1200
    TIME_SETUP_SERVER = 0x1201
    TIME_CLIENT = 0x1202
    SCENE_SERVER = 0x1203
    SCENE_SETUP_SERVER = 0x1204
    SCENE_CLIENT = 0x1205
    SCHEDULER_SERVER = 0x1206
    SCHEDULER_SETUP_SERVER = 0x1207
    SCHEDULER_CLIENT = 0x1208

    # Lighting models
    LIGHT_LIGHTNESS_SERVER = 0x1300
    LIGHT_LIGHTNESS_SETUP_SERVER = 0x1301
    LIGHT_LIGHTNESS_CLIENT = 0x1302
    LIGHT_CTL_SERVER = 0x1303
    LIGHT_CTL_SETUP_SERVER = 0x1304
    LIGHT_CTL_CLIENT = 0x1305
    LIGHT_CTL_TEMPERATURE_SERVER = 0x1306
    LIGHT_HSL_SERVER = 0x1307
    LIGHT_HSL_SETUP_SERVER = 0x1308
    LIGHT_HSL_CLIENT = 0x1309
    LIGHT_HSL_HUE_SERVER = 0x130A
    LIGHT_HSL_SATURATION_SERVER = 0x130B
    LIGHT_XYL_SERVER = 0x130C
    LIGHT_XYL_SETUP_SERVER = 0x130D
    LIGHT_XYL_CLIENT = 0x130E
    LIGHT_LC_SERVER = 0x130F
    LIGHT_LC_SETUP_SERVER = 0x1310
    LIGHT_LC_CLIENT = 0x1311


# Full model ID -> name. Vendor models (and any SIG overrides) register here.
# A full model ID is 16-bit for SIG models and 32-bit (cid << 16 | model_id)
# for vendor models, so both namespaces never collide.
_model_names: dict[int, str] = {}

# Access opcode -> handler(access_message, context). Shared by SIG and vendor
# models; the access dispatcher only performs this lookup.
_opcode_handlers: dict[int, Callable] = {}


def register_model(model_id: int, name: str) -> None:
    """Register a model name by its full model ID (SIG or vendor)."""
    _model_names[model_id] = name


def register_vendor_model(company_id: int, model_id: int, name: str) -> None:
    """Register a vendor model name by company ID and model ID."""
    register_model((company_id << 16) | model_id, name)


def register_opcode(opcode: int, handler: Callable) -> None:
    """Register a handler for an incoming access opcode (SIG or vendor)."""
    _opcode_handlers[opcode] = handler


def model_name(model_id: int) -> str:
    """Resolve the name of a model by its full ID (16-bit SIG or 32-bit vendor)."""
    name = _model_names.get(model_id)
    if name is not None:
        return name
    if model_id <= 0xFFFF:
        try:
            return Models(model_id).name
        except ValueError:
            pass
    return "Unknown"


def get_handler(opcode: int) -> Callable | None:
    return _opcode_handlers.get(opcode)


def encode_model_identifier(model_id: int) -> bytearray:
    """Encode a model identifier for config messages.

    SIG models use a 2-octet identifier, vendor models a 4-octet identifier
    (company ID followed by model ID, both little-endian).
    """
    if model_id <= 0xFFFF:
        return bytearray(model_id.to_bytes(2, "little"))
    company_id = (model_id >> 16) & 0xFFFF
    vendor_model_id = model_id & 0xFFFF
    return bytearray(
        company_id.to_bytes(2, "little")
        + vendor_model_id.to_bytes(2, "little")
    )


def find_model_address(context, model_id: int) -> bytearray | None:
    """Resolve the unicast address of the element exposing the given model.

    ``model_id`` may be a 16-bit SIG model ID or a 32-bit vendor model ID.
    Uses the last received composition data. Returns ``None`` if the
    composition data is unavailable or the model is not present.
    """
    composition = context.composition_data
    if not composition:
        return None
    unicast = int.from_bytes(context.unicast_address, "big")
    for index, element in enumerate(composition["elements"]):
        if model_id in element["sig_models"]:
            return (unicast + index).to_bytes(2, "big")
        for vendor in element["vendor_models"]:
            if ((vendor["cid"] << 16) | vendor["model_id"]) == model_id:
                return (unicast + index).to_bytes(2, "big")
    return None

