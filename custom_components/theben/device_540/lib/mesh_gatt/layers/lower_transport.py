import logging

import asyncio
import time

from mesh_gatt.common.mesh_utils import seq_to_int, iv_index_to_int, int_to_seq
from mesh_gatt.proxy.proxy_pdu import ProxyPdu
from mesh_gatt.layers.proxy_bearer import ProxyBearer
from mesh_gatt.layers.network_layer import NetworkLayer

SEQZERO_MASK = 0x1FFF
SEQZERO_RANGE = 0x2000

# Drop partially reassembled segmented messages after this many seconds.
SEGMENT_TIMEOUT = 10.0

# Segment Acknowledgment timer (Mesh Profile 3.5.3): minimum 150 + 50 * TTL ms.
ACK_TIMER_MIN_MS = 150
ACK_TIMER_PER_TTL_MS = 50


class LowerTransport:

    def __init__(self, proxy_bearer: ProxyBearer, network_layer: NetworkLayer, context) -> None:
        self._proxy = proxy_bearer
        self._network = network_layer
        self._ctx = context
        self._rx_segment_buffers: dict = {}

    def reset(self) -> None:
        for entry in self._rx_segment_buffers.values():
            task = entry.get('ack_task')
            if task is not None:
                task.cancel()
        self._rx_segment_buffers.clear()

    def _discard_stale_segments(self) -> None:
        now = time.monotonic()
        stale = [
            key for key, entry in self._rx_segment_buffers.items()
            if now - entry['received_at'] > SEGMENT_TIMEOUT
        ]
        for key in stale:
            entry = self._rx_segment_buffers.pop(key)
            task = entry.get('ack_task')
            if task is not None:
                task.cancel()

    def tx(self, upper_transport: dict, seqauth_seq: bytearray) -> list[dict]:

        encrypted_upper_transport_pdu = upper_transport['data']
        seg = upper_transport.get('seg', 0)
        akf = upper_transport.get('akf', 0)
        aid = upper_transport.get('aid', 0)
        szmic = upper_transport.get('szmic', 0)

        if seg == 0 and len(encrypted_upper_transport_pdu) <= 15:
            lower_transport_pdu = self._build_unsegmented_access_pdu(upper_transport)
            return [{'pdu': lower_transport_pdu, 'seq': seqauth_seq}]

        segments = [
            encrypted_upper_transport_pdu[i:i + 12]
            for i in range(0, len(encrypted_upper_transport_pdu), 12)
        ]
        seg_n = len(segments) - 1
        seqzero = int.from_bytes(seqauth_seq, byteorder='big') & 0x1FFF

        network_pdus = []
        for seg_o, segment_m in enumerate(segments):
            seq = seqauth_seq if seg_o == 0 else self._ctx.next_tx_seq()
            lower_transport_pdu = self._build_segmented_access_pdu(
                segment_m=segment_m, akf=akf, aid=aid,
                szmic=szmic, seqzero=seqzero, seg_o=seg_o, seg_n=seg_n,
            )
            network_pdus.append({'pdu': lower_transport_pdu, 'seq': seq})

        return network_pdus

    async def rx(self, net_info: dict) -> dict | None:
        lower_transport_pdu = net_info['lower_transport_pdu']
        seg = (lower_transport_pdu[0] >> 7) & 0x01
        if seg == 0:
            return self._rx_unsegmented(lower_transport_pdu)
        return await self._rx_segmented(net_info, lower_transport_pdu)

    @staticmethod
    def build_segment_ack_pdu(seqzero: int, block_ack: int) -> bytearray:
        pdu = bytearray()
        pdu.append(0x00)
        pdu.append(((0 & 0x01) << 7) | ((seqzero >> 6) & 0x7F))
        pdu.append(((seqzero & 0x3F) << 2))
        pdu += block_ack.to_bytes(4, 'big')
        return pdu

    @staticmethod
    def _build_unsegmented_access_pdu(upper_transport: dict) -> bytearray:
        seg = upper_transport['seg'] & 0x01
        akf = upper_transport['akf'] & 0x01
        aid = upper_transport['aid'] & 0x3F
        if seg != 0 or akf not in (0, 1):
            raise ValueError("invalid unsegmented access PDU header")
        first_octet = (seg << 7) | (akf << 6) | aid
        pdu = bytearray([first_octet])
        pdu += upper_transport['data']
        return pdu

    @staticmethod
    def _build_segmented_access_pdu(
        segment_m: bytearray, akf: int, aid: int,
        szmic: int, seqzero: int, seg_o: int, seg_n: int,
    ) -> bytearray:
        first_octet = (1 << 7) | ((akf & 0x01) << 6) | (aid & 0x3F)
        b1 = ((szmic & 0x01) << 7) | ((seqzero >> 6) & 0x7F)
        b2 = ((seqzero & 0x3F) << 2) | ((seg_o >> 3) & 0x03)
        b3 = ((seg_o & 0x07) << 5) | (seg_n & 0x1F)
        pdu = bytearray([first_octet, b1, b2, b3])
        pdu += segment_m
        return pdu

    def _rx_unsegmented(self, lower_transport_pdu: bytearray) -> dict:
        akf = (lower_transport_pdu[0] >> 6) & 0x01
        aid = lower_transport_pdu[0] & 0x3F
        upper_transport = {
            'seg': 0, 'akf': akf, 'aid': aid,
            'szmic': 0, 'seqauth': None,
            'data': lower_transport_pdu[1:],
        }
        return upper_transport

    async def _rx_segmented(self, net_info: dict, lower_transport_pdu: bytearray) -> dict | None:
        header = {
            'ivi': net_info['ivi'], 'nid': net_info['nid'],
            'ctl': net_info['ctl'], 'ttl': net_info['ttl'],
            'seq': net_info['seq'], 'src': net_info['src'],
        }
        dst = net_info['dst']

        first_octet = lower_transport_pdu[0]
        akf = (first_octet >> 6) & 0x01
        aid = first_octet & 0x3F
        b1, b2, b3 = lower_transport_pdu[1], lower_transport_pdu[2], lower_transport_pdu[3]

        szmic = (b1 >> 7) & 0x01
        seqzero = ((b1 & 0x7F) << 6) | ((b2 >> 2) & 0x3F)
        seg_o = ((b2 & 0x03) << 3) | ((b3 >> 5) & 0x07)
        seg_n = b3 & 0x1F
        segment_m = lower_transport_pdu[4:]

        seqauth_info = self._reconstruct_seqauth(header, seqzero)

        self._discard_stale_segments()

        key = (header['src'].hex(), dst.hex(), akf, aid, seqauth_info['seqauth'])

        if key not in self._rx_segment_buffers:
            self._rx_segment_buffers[key] = {
                'akf': akf, 'aid': aid, 'szmic': szmic,
                'seg_n': seg_n, 'seqzero': seqzero,
                'seqauth': seqauth_info['seqauth'],
                'seqauth_seq': seqauth_info['seqauth_seq'],
                'segments': {}, 'block_ack': 0,
                'received_at': time.monotonic(),
                'ack_src': dst, 'ack_dst': header['src'],
                'ack_task': None,
            }

        buffer = self._rx_segment_buffers[key]
        buffer['segments'][seg_o] = segment_m
        buffer['block_ack'] |= (1 << seg_o)
        buffer['received_at'] = time.monotonic()

        if len(buffer['segments']) < (seg_n + 1):
            # Start the acknowledgment timer once. When it fires it sends a
            # partial Segment Acknowledgment so the sender retransmits the
            # still-missing segments (reliable delivery of lost segments).
            if buffer['ack_task'] is None:
                delay_ms = ACK_TIMER_MIN_MS + ACK_TIMER_PER_TTL_MS * net_info['ttl']
                buffer['ack_task'] = asyncio.create_task(
                    self._send_delayed_segment_ack(key, delay_ms / 1000.0)
                )
            return None

        task = buffer.pop('ack_task', None)
        if task is not None:
            task.cancel()
        del self._rx_segment_buffers[key]

        await self._send_segment_ack(
            dst=buffer['ack_dst'], src=buffer['ack_src'],
            seqzero=seqzero, block_ack=buffer['block_ack'],
        )

        upper_transport_pdu = bytearray()
        for i in range(seg_n + 1):
            if i not in buffer['segments']:
                return None
            upper_transport_pdu += buffer['segments'][i]

        upper_transport = {
            'seg': 1, 'akf': buffer['akf'], 'aid': buffer['aid'],
            'szmic': buffer['szmic'], 'seqzero': buffer['seqzero'],
            'seqauth': buffer['seqauth'], 'seqauth_seq': buffer['seqauth_seq'],
            'data': upper_transport_pdu,
        }
        return upper_transport

    async def _send_delayed_segment_ack(self, key: tuple, delay_s: float) -> None:
        try:
            await asyncio.sleep(delay_s)
        except asyncio.CancelledError:
            return

        buffer = self._rx_segment_buffers.get(key)
        if buffer is None:
            return
        buffer['ack_task'] = None

        # If the message completed in the meantime, the full ACK was already
        # sent when reassembly finished; nothing more to do.
        if len(buffer['segments']) >= (buffer['seg_n'] + 1):
            return

        try:
            await self._send_segment_ack(
                dst=buffer['ack_dst'], src=buffer['ack_src'],
                seqzero=buffer['seqzero'], block_ack=buffer['block_ack'],
            )
        except Exception as exc:
            # The connection may be gone between the timer and the ACK; the
            # buffer is reset on (re)connect anyway.
            logging.getLogger(__name__).debug("delayed segment ack failed: %s", exc)

    def _reconstruct_seqauth(self, header: dict, seqzero: int) -> dict:
        rx_seq = seq_to_int(header['seq'])
        seqauth_seq = (rx_seq & 0xFFE000) | (seqzero & SEQZERO_MASK)
        if seqauth_seq > rx_seq:
            seqauth_seq = (seqauth_seq - SEQZERO_RANGE) & 0xFFFFFF
        iv_index = iv_index_to_int(self._ctx.iv_index)
        full_seqauth = (iv_index << 24) | seqauth_seq
        return {
            'seqauth': full_seqauth,
            'seqauth_seq': int_to_seq(seqauth_seq),
            'seqzero': seqzero,
        }

    async def _send_segment_ack(self, dst: bytearray, src: bytearray, seqzero: int, block_ack: int) -> None:
        lower_transport_pdu = self.build_segment_ack_pdu(
            seqzero=seqzero, block_ack=block_ack,
        )
        seq = self._ctx.next_tx_seq()
        network_pdu = self._network.tx(
            lower_transport_pdu=lower_transport_pdu,
            dst=dst, src=src, seq=seq, ctl=1, ttl=5,
        )
        await self._proxy.tx(
            network_pdu=network_pdu,
            msg_type=ProxyPdu.TYPE_NETWORK,
        )