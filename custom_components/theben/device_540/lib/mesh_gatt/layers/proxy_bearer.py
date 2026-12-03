from ble_gatt_client import BleGattClient
from mesh_gatt.gatt import MeshGattChar
from mesh_gatt.proxy.proxy_pdu import ProxyPdu, SarReassembler


class ProxyBearer:

    def __init__(self, client: BleGattClient) -> None:
        self._client = client
        self._reassembler = SarReassembler()

    def _mtu(self) -> int:
        try:
            if self._client is not None:
                mtu = self._client.get_mtu_size()
                if mtu is not None:
                    return mtu
        except Exception:
            # MTU negotiation may not be complete yet; the safe default (23)
            # segments the proxy PDU conservatively.
            pass
        return ProxyPdu.DEFAULT_MTU

    async def tx(self, network_pdu: bytearray, msg_type: int = ProxyPdu.TYPE_NETWORK) -> None:
        for segment in ProxyPdu.segment(msg_type=msg_type, data=network_pdu, mtu=self._mtu()):
            await self._client.send_message(
                read_write=BleGattClient.WRITE_GATT_CHAR,
                uuid=MeshGattChar.UUID_MESH_PROXY_DATA_IN,
                data=segment,
            )

    async def send_proxy_config(self, payload: bytearray) -> None:
        """Send a Proxy Configuration message over the proxy bearer."""
        await self.tx(payload, msg_type=ProxyPdu.TYPE_PROXY_CONFIGURATION)

    def rx(self, data: bytearray) -> tuple[int, bytearray] | None:
        return self._reassembler.feed(data)

    def reset(self) -> None:
        self._reassembler.reset()

    def is_rx_type(self, data: bytearray, expected_type: int) -> bool:
        if len(data) == 0:
            return False
        sar_type = data[0]
        return sar_type == ((ProxyPdu.SAR_COMPLETE_MESSAGE << 6) + expected_type)

    def is_provisioning(self, data: bytearray) -> bool:
        return self.is_rx_type(data, ProxyPdu.TYPE_PROVISIONING)

    def is_network(self, data: bytearray) -> bool:
        return self.is_rx_type(data, ProxyPdu.TYPE_NETWORK)

    def is_mesh_beacon(self, data: bytearray) -> bool:
        return self.is_rx_type(data, ProxyPdu.TYPE_MESH_BEACON)