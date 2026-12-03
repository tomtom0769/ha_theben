

class AccessMessage:
    def __init__(self, opcode: int, parameters: bytearray, src: bytearray, dst: bytearray, meta: dict = None):
        self.opcode = opcode
        self.parameters = parameters
        self.src = src
        self.dst = dst
        self.meta = meta or {}

    def to_dict(self) -> dict:
        return {
            'opcode': self.opcode,
            'opcode_hex': f'0x{self.opcode:04x}',
            'parameters': self.parameters.hex(),
            'src': self.src.hex(),
            'dst': self.dst.hex(),
            'meta': self.meta,
        }