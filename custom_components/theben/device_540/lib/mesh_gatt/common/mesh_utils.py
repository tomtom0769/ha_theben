

def seq_to_int(seq: bytearray) -> int:
    if len(seq) != 3:
        raise ValueError(f"sequence number must be 3 bytes, got {len(seq)}")
    return int.from_bytes(seq, byteorder='big')


def int_to_seq(seq: int) -> bytearray:
    return bytearray((seq & 0xFFFFFF).to_bytes(3, byteorder='big'))


def iv_index_to_int(iv_index: bytearray) -> int:
    if len(iv_index) != 4:
        raise ValueError(f"IV index must be 4 bytes, got {len(iv_index)}")
    return int.from_bytes(iv_index, byteorder='big')


def iv_index_newer(received: int, current: int) -> bool:
    """Return True if ``received`` is a newer IV index than ``current``.

    Uses the wrap-around comparison defined by the Mesh Profile: an IV index
    is newer when the difference lies within the next 2^31 values.
    """
    delta = (received - current) & 0xFFFFFFFF
    return 0 < delta < 0x80000000