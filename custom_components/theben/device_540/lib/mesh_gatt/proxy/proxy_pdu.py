
class ProxyPdu():

    SAR_COMPLETE_MESSAGE = 0
    SAR_1ST_SEGMENT = 1
    SAR_CONT_SEGMENT = 2
    SAR_LAST_SEGMENT = 3

    TYPE_NETWORK = 0
    TYPE_MESH_BEACON = 1
    TYPE_PROXY_CONFIGURATION = 2
    TYPE_PROVISIONING = 3

    ATT_WRITE_OVERHEAD = 3
    DEFAULT_MTU = 23

    def __init__(self, sar: int, msg_type: int, data: bytearray):
        self.sar = sar
        self.msg_type = msg_type
        self.data = bytearray(data)
        self.pdu = bytearray()
        self.pdu += bytearray(((sar << 6) + msg_type).to_bytes(1, 'little')) + self.data

    @classmethod
    def segment(cls, msg_type: int, data: bytearray, mtu: int) -> list:
        """Split a proxy message into one or more proxy PDUs (SAR segments).

        Each segment carries a one byte SAR|MessageType header, and is written
        to the GATT characteristic as a single write, so the maximum payload
        per segment is ``mtu - ATT_WRITE_OVERHEAD - 1``.
        """
        data = bytearray(data)
        max_payload = mtu - cls.ATT_WRITE_OVERHEAD - 1
        if max_payload < 1:
            raise ValueError(f"MTU {mtu} is too small for proxy segmentation")

        if len(data) <= max_payload:
            return [cls(sar=cls.SAR_COMPLETE_MESSAGE, msg_type=msg_type, data=data).pdu]

        segments = []
        offset = 0
        total = len(data)
        while offset < total:
            end = min(offset + max_payload, total)
            chunk = data[offset:end]
            if offset == 0:
                sar = cls.SAR_1ST_SEGMENT
            elif end == total:
                sar = cls.SAR_LAST_SEGMENT
            else:
                sar = cls.SAR_CONT_SEGMENT
            segments.append(cls(sar=sar, msg_type=msg_type, data=chunk).pdu)
            offset = end
        return segments


class SarReassembler:
    """Reassembles segmented proxy PDUs (SAR first/continuation/last)."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._msg_type: int | None = None
        self._buffer: bytearray = bytearray()

    def feed(self, data: bytearray) -> tuple[int, bytearray] | None:
        """Feed one received proxy PDU.

        Returns ``(msg_type, payload)`` once a message is complete, otherwise
        ``None`` while segments are still being accumulated.
        """
        if len(data) == 0:
            return None
        sar_type = data[0]
        sar = (sar_type >> 6) & 0x03
        msg_type = sar_type & 0x3F
        payload = bytearray(data[1:])

        if sar == ProxyPdu.SAR_COMPLETE_MESSAGE:
            return msg_type, payload

        if sar == ProxyPdu.SAR_1ST_SEGMENT:
            self._msg_type = msg_type
            self._buffer = payload
            return None

        if self._msg_type is None or self._msg_type != msg_type:
            self.reset()
            return None

        self._buffer += payload

        if sar == ProxyPdu.SAR_LAST_SEGMENT:
            msg_type = self._msg_type
            payload = self._buffer
            self.reset()
            return msg_type, payload

        return None
