import logging

from mesh_gatt.models.models import model_name
from mesh_gatt.access.access_message import AccessMessage

logger = logging.getLogger(__name__)
CONFIG_STATUS_TEXT = {
    0x00: "Success",
    0x01: "Invalid Address",
    0x02: "Invalid Model",
    0x03: "Invalid AppKey Index",
    0x04: "Invalid NetKey Index",
    0x05: "Insufficient Resources",
    0x06: "Key Index Already Stored",
    0x07: "Invalid Publish Parameters",
    0x08: "Not a Subscribe Model",
    0x09: "Storage Failure",
    0x0A: "Feature Not Supported",
    0x0B: "Cannot Update",
    0x0C: "Cannot Remove",
    0x0D: "Cannot Bind",
    0x0E: "Temporarily Unable To Change State",
    0x0F: "Cannot Set",
    0x10: "Unspecified Error",
    0x11: "Invalid Binding"
}

def config_status_text(status: int) -> str:
    return CONFIG_STATUS_TEXT.get(status, f"Unknown Status (0x{status:02X})")

def set_last_config_status(context, status: int) -> None:
    """Record a config status and wake up everyone waiting for it."""
    context.last_config_status = status
    event = getattr(context, 'config_status_event', None)
    if event is not None:
        event.set()

def parse_config_appkey_status(access_message: AccessMessage, context) -> None:
    p = access_message.parameters
    status = p[0]
    logger.info("")
    logger.info("Config AppKey Status")
    logger.info(f"status = 0x{status:02X} ({config_status_text(status)})")
    if status == 0x00:
        logger.info("Config AppKey Success")
    set_last_config_status(context, status)

def parse_config_model_publication_status(access_message: AccessMessage, context):
    p = access_message.parameters
    status = p[0]
    element_address = int.from_bytes(p[1:3], byteorder="little")
    publish_address = int.from_bytes(p[3:5], byteorder="little")
    appkey_field = int.from_bytes(p[5:7], byteorder="little")
    ttl = p[7]
    period = p[8]
    retransmit = p[9]
    model_id = int.from_bytes(p[10:12], byteorder="little")
    logger.info("")
    logger.info("Config Model Publication Status")
    logger.info(f"status          = 0x{status:02X} {config_status_text(status)}")
    logger.info(f"element address = 0x{element_address:04X}")
    logger.info(f"publish address = 0x{publish_address:04X}")
    logger.info(f"appkey field    = 0x{appkey_field:04X}")
    logger.info(f"ttl             = {ttl}")
    logger.info(f"period          = {period}")
    logger.info(f"retransmit      = {retransmit}")
    logger.info(f"model id        = 0x{model_id:04X}")
    credential_flag = (appkey_field >> 12) & 0x01
    appkey_index = appkey_field & 0x0FFF
    logger.info(f"appkey index    = {appkey_index}")
    logger.info(f"credential flag = {credential_flag}")
    context.publication_status = {
        "element_address": element_address,
        "publish_address": publish_address,
        "appkey_index": appkey_index,
        "credential_flag": credential_flag,
        "ttl": ttl,
        "period": period,
        "retransmit": retransmit,
        "model_id": model_id
    }
    if status == 0x00:
        logger.info("Config Model Publication Success")
    set_last_config_status(context, status)

def parse_config_model_app_status(access_message: AccessMessage, context) -> None:
    p = access_message.parameters
    logger.info(f"raw parameters = {p.hex()}")
    status = p[0]
    element_address = int.from_bytes(p[1:3], byteorder="little")
    appkey_index = int.from_bytes(p[3:5], byteorder="little")
    model_id = int.from_bytes(p[5:7], byteorder="little")
    name = model_name(model_id)
    logger.info("")
    logger.info("Config Model App Status")
    logger.info(f"status          = 0x{status:02X} {config_status_text(status)}")
    logger.info(f"element address = 0x{element_address:04X}")
    logger.info(f"appkey index    = {appkey_index}")
    logger.info(f"model id        = 0x{model_id:04X} ({name})")
    if status == 0x00:
        logger.info("Config Model App Success")
    set_last_config_status(context, status)

def parse_config_model_subscription_status(access_message: AccessMessage, context) -> None:
    p = access_message.parameters
    status = p[0]
    logger.info("")
    logger.info("Config Model Subscription Status")
    logger.info(f"status = 0x{status:02X} {config_status_text(status)}")
    if status == 0x00:
        logger.info("Config Model Subscription Success")
    set_last_config_status(context, status)

def parse_config_relay_status(access_message: AccessMessage, context) -> None:
    # Config Relay Status has no Status field. It reports the current state:
    #   Relay (8 bits), RelayRetransmitCount (3 bits),
    #   RelayRetransmitIntervalSteps (5 bits) -> 2 octets total.
    p = access_message.parameters
    relay = p[0]
    relay_retransmit = p[1] if len(p) > 1 else 0
    relay_retransmit_count = relay_retransmit & 0x07
    relay_retransmit_interval_steps = (relay_retransmit >> 3) & 0x1F
    logger.info("")
    logger.info("Config Relay Status")
    logger.info(f"relay = {relay}")
    logger.info(f"relay_retransmit_count = {relay_retransmit_count}")
    logger.info(f"relay_retransmit_interval_steps = {relay_retransmit_interval_steps}")
    # No status field: reaching this point means the Set/Get was acknowledged.
    set_last_config_status(context, 0)
