from mesh_gatt.models.models import register_vendor_model, register_opcode
from mesh_gatt.models.model_client import ModelClient
from mesh_gatt.models.model_server import ModelServer


GRAESSLIN_CID = 0x076D

MODEL_DEVICE_PARAMETERS_SERVER = 0x0000
MODEL_DEVICE_PARAMETERS_CLIENT = 0x0001

# Full 32-bit vendor model IDs used by the config client (app bind etc.)
VENDOR_MODEL_DEVICE_PARAMETERS_SERVER = (GRAESSLIN_CID << 16) | MODEL_DEVICE_PARAMETERS_SERVER
VENDOR_MODEL_DEVICE_PARAMETERS_CLIENT = (GRAESSLIN_CID << 16) | MODEL_DEVICE_PARAMETERS_CLIENT

OPCODE_DEVICE_PARAMETERS_GET = 0xC06D07
OPCODE_DEVICE_PARAMETERS_SET = 0xC16D07
OPCODE_DEVICE_PARAMETERS_STATUS = 0xC26D07

DEVICE_PARAMETER_NAMES = {
    0x01: "Factory Reset",
    0x02: "Device Name",
    0x03: "Serial Number",
    0x04: "FW Version",
    0x05: "HW Version",
    0x06: "Product Type",
    0x0F: "All Settings",
    0x10: "Minimum Dimming Level",
    0x11: "Auto Off Timer",
    0x12: "Line Voltage",
    0x13: "Output Current",
    0x14: "ELPA",
    0x20: "Energy Metering Period",
    0x21: "Energy Metering Data",
    0x30: "PIR",
    0xFD: "Temperature",
    0xFE: "Error Flag",
}


class DeviceParametersClient(ModelClient):

    async def get(self, param_id: int) -> None:
        await self.send(OPCODE_DEVICE_PARAMETERS_GET, bytearray([param_id & 0xFF]))

    async def set(self, param_id: int, value: bytearray) -> None:
        await self.send(
            OPCODE_DEVICE_PARAMETERS_SET,
            bytearray([param_id & 0xFF]) + bytearray(value),
        )


class DeviceParametersServer(ModelServer):

    def parse(self, parameters: bytearray) -> dict:
        if len(parameters) < 1:
            return {}
        param_id = parameters[0]
        name = DEVICE_PARAMETER_NAMES.get(param_id, "Unknown")
        return {
            "name": name,
            "param_id": param_id,
            "value": parameters[1:],
        }


def register_graesslin_models() -> None:
    register_vendor_model(
        GRAESSLIN_CID, MODEL_DEVICE_PARAMETERS_SERVER, "Device Parameters Server"
    )
    register_vendor_model(
        GRAESSLIN_CID, MODEL_DEVICE_PARAMETERS_CLIENT, "Device Parameters Client"
    )
    register_opcode(
        OPCODE_DEVICE_PARAMETERS_STATUS, DeviceParametersServer().handle
    )
