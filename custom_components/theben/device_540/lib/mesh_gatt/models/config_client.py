import logging

from mesh_gatt.models.models import Models, encode_model_identifier
from mesh_gatt.models.model_client import ModelClient

logger = logging.getLogger(__name__)


def build_config_composition_data_get(page: int = 0) -> bytearray:
    return bytearray([page])


def build_config_appkey_add(context) -> bytearray:
    payload = bytearray()
    netkey_index = int.from_bytes(context.net_key_index, byteorder="big")
    appkey_index = 0
    payload.append(netkey_index & 0xFF)
    payload.append(
        ((netkey_index >> 8) & 0x0F)
        | ((appkey_index & 0x0F) << 4)
    )
    payload.append((appkey_index >> 4) & 0xFF)
    payload += context.app_key
    return payload


def build_config_model_app_bind(element_address, appkey_index, model_id) -> bytearray:
    payload = bytearray()
    element_address_int = int.from_bytes(element_address, byteorder="big")
    payload += element_address_int.to_bytes(2, byteorder="little")
    payload += (appkey_index & 0x0FFF).to_bytes(2, byteorder="little")
    payload += encode_model_identifier(model_id)
    return payload


def build_config_model_publication_get(element_address, model_id) -> bytearray:
    payload = bytearray()
    element_address_int = int.from_bytes(element_address, byteorder="big")
    payload += element_address_int.to_bytes(2, byteorder="little")
    payload += encode_model_identifier(model_id)
    return payload


def build_config_model_publication_set(element_address, publish_address, appkey_index, model_id) -> bytearray:
    payload = bytearray()
    element_address_int = int.from_bytes(element_address, byteorder="big")
    payload += element_address_int.to_bytes(2, byteorder="little")
    publish_address_int = int.from_bytes(publish_address, byteorder="big")
    payload += publish_address_int.to_bytes(2, byteorder="little")
    credential_flag = 0
    publish_appkey = (credential_flag << 12) | (appkey_index & 0x0FFF)
    payload += publish_appkey.to_bytes(2, byteorder="little")
    payload += bytearray([5])   # TTL
    payload += bytearray([0])   # Period
    payload += bytearray([0])   # Retransmit
    payload += encode_model_identifier(model_id)
    return payload


def build_config_model_subscription_add(element_address, subscription_address, model_id) -> bytearray:
    payload = bytearray()
    element_address_int = int.from_bytes(element_address, byteorder="big")
    payload += element_address_int.to_bytes(2, byteorder="little")
    subscription_address_int = int.from_bytes(subscription_address, byteorder="big")
    payload += subscription_address_int.to_bytes(2, byteorder="little")
    payload += encode_model_identifier(model_id)
    return payload


class ConfigClient(ModelClient):
    """Configuration Client model (SIG 0x0001).

    Sends Config messages to the Config Server on the primary element, using
    the device key (``use_app_key=False``).
    """

    OPCODE_COMPOSITION_DATA_GET = 0x8008
    OPCODE_APPKEY_ADD = 0x00
    OPCODE_MODEL_APP_BIND = 0x803D
    OPCODE_MODEL_PUBLICATION_GET = 0x8018
    OPCODE_MODEL_PUBLICATION_SET = 0x03
    OPCODE_MODEL_SUBSCRIPTION_ADD = 0x801B
    OPCODE_RELAY_SET = 0x8027

    def __init__(self, stack):
        super().__init__(stack, Models.CONFIGURATION_SERVER, use_app_key=False)

    def _dst(self) -> bytearray:
        return self._stack.context.unicast_address

    async def composition_data_get(self, page: int = 0) -> None:
        await self.send(self.OPCODE_COMPOSITION_DATA_GET, build_config_composition_data_get(page))

    async def appkey_add(self) -> None:
        await self.send(self.OPCODE_APPKEY_ADD, build_config_appkey_add(self._stack.context))

    async def model_app_bind(self, element_address, model_id) -> None:
        await self.send(self.OPCODE_MODEL_APP_BIND, build_config_model_app_bind(element_address, 0, model_id))

    async def model_publication_get(self, element_address, model_id) -> None:
        await self.send(self.OPCODE_MODEL_PUBLICATION_GET, build_config_model_publication_get(element_address, model_id))

    async def model_publication_set(self, element_address, publish_address, model_id) -> None:
        await self.send(self.OPCODE_MODEL_PUBLICATION_SET, build_config_model_publication_set(element_address, publish_address, 0, model_id))

    async def model_subscription_add(self, element_address, subscription_address, model_id) -> None:
        await self.send(self.OPCODE_MODEL_SUBSCRIPTION_ADD, build_config_model_subscription_add(element_address, subscription_address, model_id))

    async def relay_set(self, relay: int, relay_retransmit_count: int) -> None:
        payload = bytearray([relay & 0x01, relay_retransmit_count & 0x07])
        await self.send(self.OPCODE_RELAY_SET, payload)
