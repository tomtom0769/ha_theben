import logging

from mesh_gatt.access.access_message import AccessMessage
from mesh_gatt.models.models import model_name

logger = logging.getLogger(__name__)


def parse_composition_data_status(
    access_message: AccessMessage,
    context,
) -> None:
    logger.info("composition data status")
    payload = access_message.parameters
    page = payload[0]
    logger.info(f"page: {page}")
    if page != 0:
        logger.info(payload.hex(" "))
        return
    composition = payload[1:]
    cid = int.from_bytes(composition[0:2], byteorder="little")
    pid = int.from_bytes(composition[2:4], byteorder="little")
    vid = int.from_bytes(composition[4:6], byteorder="little")
    crpl = int.from_bytes(composition[6:8], byteorder="little")
    features = int.from_bytes(composition[8:10], byteorder="little")
    logger.info(f"CID      : 0x{cid:04X}")
    logger.info(f"PID      : 0x{pid:04X}")
    logger.info(f"VID      : 0x{vid:04X}")
    logger.info(f"CRPL     : {crpl}")
    logger.info(f"Features : 0x{features:04X}")
    composition_data = {
        "cid": cid,
        "pid": pid,
        "vid": vid,
        "crpl": crpl,
        "features": features,
        "elements": []
    }
    logger.info("Feature Flags")
    if features & 0x0001:
        logger.info("  Relay")
    if features & 0x0002:
        logger.info("  Proxy")
    if features & 0x0004:
        logger.info("  Friend")
    if features & 0x0008:
        logger.info("  Low Power")
    offset = 10
    element_index = 0
    while offset < len(composition):
        if offset + 4 > len(composition):
            break
        location = int.from_bytes(composition[offset:offset+2], "little")
        offset += 2
        num_s = composition[offset]
        offset += 1
        num_v = composition[offset]
        offset += 1
        logger.info("")
        logger.info(f"Element {element_index}")
        logger.info(f"  Location : 0x{location:04X}")
        logger.info(f"  NumS     : {num_s}")
        logger.info(f"  NumV     : {num_v}")
        element = {
            "location": location,
            "sig_models": [],
            "vendor_models": []
        }
        logger.info("  SIG Models")
        for i in range(num_s):
            model_id = int.from_bytes(
                composition[offset:offset+2],
                byteorder="little"
            )
            offset += 2
            element["sig_models"].append(model_id)
            logger.info(f"    0x{model_id:04X} ({model_name(model_id)})")
        if num_v > 0:
            logger.info("  Vendor Models")
        for i in range(num_v):
            vendor_cid = int.from_bytes(composition[offset:offset+2], byteorder="little")
            vendor_model_id = int.from_bytes(composition[offset+2:offset+4], byteorder="little")
            offset += 4
            logger.info(
                f"    CID=0x{vendor_cid:04X} "
                f"MODEL=0x{vendor_model_id:04X} "
                f"({model_name((vendor_cid << 16) | vendor_model_id)})"
            )
            element["vendor_models"].append({"cid": vendor_cid, "model_id": vendor_model_id})
        composition_data["elements"].append(element)
        element_index += 1
    context.set_composition_data(composition_data)
    logger.info("")
    logger.info("composition data stored")