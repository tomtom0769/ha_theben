

def encode_access_opcode(
    opcode: int
) -> bytearray:

    if opcode <= 0x7F:
        return bytearray(
            opcode.to_bytes(
                1,
                byteorder="big"
            )
        )

    if opcode <= 0xFFFF:
        return bytearray(
            opcode.to_bytes(
                2,
                byteorder="big"
            )
        )

    return bytearray(
        opcode.to_bytes(
            3,
            byteorder="big"
        )
    )

def decode_access_opcode(
    access_payload: bytearray
) -> tuple[int, int]:

    if len(access_payload) < 1:
        raise ValueError("empty access payload")

    first = access_payload[0]

    if first & 0x80 == 0x00:

        return (
            first,
            1
        )

    if first & 0xC0 == 0x80:

        return (
            int.from_bytes(
                access_payload[0:2],
                byteorder='big'
            ),
            2
        )

    return (
        int.from_bytes(
            access_payload[0:3],
            byteorder='big'
        ),
        3
    )
