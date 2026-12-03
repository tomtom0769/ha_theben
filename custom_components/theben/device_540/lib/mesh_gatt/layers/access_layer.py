from mesh_gatt.access.access_opcode import encode_access_opcode, decode_access_opcode
from mesh_gatt.access.access_message import AccessMessage


class AccessLayer:

    def tx(self, opcode: int, parameters: bytearray) -> bytearray:
        access_payload = bytearray()
        access_payload += encode_access_opcode(opcode)
        access_payload += parameters
        return access_payload

    def rx(self, access_payload: bytearray, src: bytearray, dst: bytearray, meta: dict) -> AccessMessage:
        opcode, opcode_len = decode_access_opcode(access_payload)
        parameters = access_payload[opcode_len:]
        return AccessMessage(
            opcode=opcode,
            parameters=parameters,
            src=src,
            dst=dst,
            meta=meta,
        )