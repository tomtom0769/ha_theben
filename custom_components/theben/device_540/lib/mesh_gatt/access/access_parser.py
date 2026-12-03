
from mesh_gatt.access.access_message import AccessMessage
from mesh_gatt.access.access_opcode import decode_access_opcode


def parse_access_payload(src: bytearray, dst: bytearray, access_payload: bytearray, meta: dict) -> AccessMessage:
    if len(access_payload) < 1:
        raise ValueError("empty access payload")

    opcode, opcode_len = decode_access_opcode(access_payload)

    parameters = access_payload[opcode_len:]
    return AccessMessage(opcode=opcode,
                         parameters=parameters,
                         src=src,
                         dst=dst,
                         meta=meta)

