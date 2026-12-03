import logging

from mesh_gatt.models.models import get_handler, register_opcode
from mesh_gatt.models.composition_data_status import parse_composition_data_status
from mesh_gatt.models.config_status import (
    parse_config_appkey_status,
    parse_config_model_publication_status,
    parse_config_model_subscription_status,
    parse_config_model_app_status,
    parse_config_relay_status,
)
from mesh_gatt.models.generic_models import (
    GenericOnOffServer,
    GenericLevelServer,
    GenericDefaultTransitionTimeServer,
    GenericPowerOnOffServer,
    GenericPowerLevelServer,
)
from mesh_gatt.models.health_server import HealthServer

logger = logging.getLogger(__name__)


# Built-in SIG model status handlers. Vendor models register their own
# handlers via ``register_opcode`` from outside this module.
_SIG_SERVERS = (
    GenericOnOffServer,
    GenericLevelServer,
    GenericDefaultTransitionTimeServer,
    GenericPowerOnOffServer,
    GenericPowerLevelServer,
)

register_opcode(0x02, parse_composition_data_status)
register_opcode(0x8003, parse_config_appkey_status)
register_opcode(0x8019, parse_config_model_publication_status)
register_opcode(0x801F, parse_config_model_subscription_status)
register_opcode(0x803E, parse_config_model_app_status)
register_opcode(0x8028, parse_config_relay_status)
for server_cls in _SIG_SERVERS:
    register_opcode(server_cls.OPCODE_STATUS, server_cls().handle)

_health_server = HealthServer()
register_opcode(HealthServer.OPCODE_CURRENT_STATUS, _health_server.handle)
register_opcode(HealthServer.OPCODE_FAULT_STATUS, _health_server.handle)
register_opcode(HealthServer.OPCODE_PERIOD_STATUS, _health_server.handle)
register_opcode(HealthServer.OPCODE_ATTENTION_STATUS, _health_server.handle)


def dispatch_access_message(access_message, context):
    opcode = access_message.opcode

    handler = get_handler(opcode)
    if handler is not None:
        handler(access_message, context)
        return

    logger.info("unsupported access opcode: 0x%04x", opcode)
    logger.info("%s", access_message.to_dict())
