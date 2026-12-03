import logging

from mesh_gatt.layers.proxy_bearer import ProxyBearer
from mesh_gatt.layers.network_layer import NetworkLayer
from mesh_gatt.layers.lower_transport import LowerTransport
from mesh_gatt.layers.upper_transport import UpperTransport
from mesh_gatt.layers.access_layer import AccessLayer
from mesh_gatt.proxy.proxy_pdu import ProxyPdu
from mesh_gatt.common.mesh_utils import iv_index_newer
from mesh_gatt.common.mesh_context import MeshContext, DEFAULT_GROUP_ADDRESS
from mesh_gatt.access.access_dispatcher import dispatch_access_message
from mesh_gatt.access.access_message import AccessMessage
from mesh_gatt.beacon.mesh_beacon import MeshBeacon
from mesh_gatt.common.cypher_tools import CypherTools

logger = logging.getLogger(__name__)


class MeshStack:

    def __init__(self, context: MeshContext, client):
        self.context = context
        self.client = client
        self.access = AccessLayer()
        self.upper_transport = UpperTransport(context)
        self.proxy = ProxyBearer(client)
        self.network = NetworkLayer(context)
        self.lower_transport = LowerTransport(
            proxy_bearer=self.proxy,
            network_layer=self.network,
            context=context,
        )
        self._proxy_filter_configured = False
        self._beacon_verified = False

    def is_beacon_verified(self) -> bool:
        """True once a Secure Network Beacon was verified for this connection."""
        return self._beacon_verified

    async def send_access(self,
                    access_payload: bytearray,
                    dst: bytearray,
                    src: bytearray,
                    use_app_key: bool = True,
                    ttl: int = 5) -> None:

        seqauth_seq = self.context.next_tx_seq()
        akf = 1 if use_app_key else 0

        upper_transport = self.upper_transport.tx(
            access_payload=access_payload,
            dst=dst,
            src=src,
            seq=seqauth_seq,
            akf=akf,
            szmic=0,
        )

        lower_pdus = self.lower_transport.tx(
            upper_transport=upper_transport,
            seqauth_seq=seqauth_seq,
        )

        for lower in lower_pdus:
            network_pdu = self.network.tx(
                lower_transport_pdu=lower['pdu'],
                dst=dst,
                src=src,
                seq=lower['seq'],
                ctl=0,
                ttl=ttl,
            )
            await self.proxy.tx(
                network_pdu=network_pdu,
                msg_type=ProxyPdu.TYPE_NETWORK,
            )

    async def send_control(self,
                     lower_transport_pdu: bytearray,
                     dst: bytearray,
                     src: bytearray,
                     ttl: int = 5) -> None:

        seq = self.context.next_tx_seq()

        network_pdu = self.network.tx(
            lower_transport_pdu=lower_transport_pdu,
            dst=dst,
            src=src,
            seq=seq,
            ctl=1,
            ttl=ttl,
        )

        await self.proxy.tx(
            network_pdu=network_pdu,
            msg_type=ProxyPdu.TYPE_NETWORK,
        )

    async def receive(self, data: bytearray) -> AccessMessage | None:

        result = self.proxy.rx(data)
        if result is None:
            return None
        msg_type, payload = result

        if msg_type == ProxyPdu.TYPE_MESH_BEACON:
            await self._handle_beacon(payload)
            return None

        if msg_type == ProxyPdu.TYPE_PROXY_CONFIGURATION:
            # The firmware sends the Filter Status (and expects config
            # requests) as an ENCRYPTED network PDU with the proxy nonce,
            # wrapped in the proxy-config SAR type (see _ensure_proxy_filter).
            net_info = self.network.rx(payload, proxy_bearer=True)
            if net_info is None:
                logger.debug("proxy configuration PDU dropped (decryption failed)")
                return None
            self._handle_transport_control(net_info)
            return None

        if msg_type == ProxyPdu.TYPE_NETWORK:

            net_info = self.network.rx(payload)
            if net_info is None:
                return None

            self._track_peer_sequence(net_info)

            if net_info['ctl'] == 1:
                self._handle_transport_control(net_info)
                return None

            logger.info(
                "network PDU: src=0x%s dst=0x%s seq=%s ttl=%d",
                net_info['src'].hex(), net_info['dst'].hex(),
                net_info['seq'].hex(), net_info['ttl'],
            )

            upper_transport = await self.lower_transport.rx(net_info)
            if upper_transport is None:
                return None

            rx_context = {**net_info, 'upper_transport': upper_transport}

            access_payload = self.upper_transport.rx(rx_context)
            if access_payload is None:
                return None

            access_message = self.access.rx(
                access_payload=access_payload,
                src=net_info['src'],
                dst=net_info['dst'],
                meta={
                    'ivi': net_info['ivi'],
                    'nid': net_info['nid'],
                    'ctl': net_info['ctl'],
                    'ttl': net_info['ttl'],
                    'seq': net_info['seq'].hex(),
                    'akf': upper_transport['akf'],
                    'aid': upper_transport['aid'],
                    'seg': upper_transport['seg'],
                },
            )

            logger.info("%s", access_message.to_dict())

            dispatch_access_message(access_message, self.context)

            return access_message

        return None

    def _handle_transport_control(self, net_info: dict) -> None:
        """Parse an incoming encrypted CTL=1 network PDU.

        The vendor firmware answers proxy configuration requests with
        Filter Status messages (opcode 0x03) inside encrypted CTL=1 PDUs
        addressed to the provisioner — same transport the app uses for its
        proxy configuration (see _ensure_proxy_filter).
        """
        ltc = net_info['lower_transport_pdu']
        opcode = ltc[0] & 0x7F
        parameters = ltc[1:]
        if opcode == 0x03:  # Proxy Filter Status
            # parameters: filter type (1 byte) + list size (2 bytes, BE)
            if len(parameters) >= 3:
                logger.info(
                    "proxy filter status: type=%s list_size=%d",
                    "white" if parameters[0] == 0x01 else "black",
                    int.from_bytes(parameters[1:3], "big"),
                )
            else:
                logger.info("proxy filter status: %s", parameters.hex())
        else:
            logger.info(
                f"CTL=1 opcode=0x{opcode:02x} "
                f"src=0x{net_info['src'].hex()} PDU={ltc.hex()}"
            )

    async def _handle_beacon(self, payload: bytearray) -> None:
        try:
            mesh_beacon = MeshBeacon(data=payload)
        except ValueError:
            logger.debug("unknown beacon: invalid payload")
            return
        if mesh_beacon.network_id != self.context.network_id:
            logger.debug("unknown beacon: network_id mismatch")
            return
        expected = CypherTools.authentication_value(
            net_key=self.context.net_key,
            flags=self.context.flags,
            network_id=self.context.network_id,
            iv_index=self.context.iv_index,
        )
        if mesh_beacon.authentication_value != expected:
            logger.debug("unknown beacon: authentication value mismatch")
            return

        received_iv = int.from_bytes(mesh_beacon.iv_index, "big")
        current_iv = int.from_bytes(self.context.iv_index, "big")
        if iv_index_newer(received_iv, current_iv):
            self.context.iv_index = bytearray(mesh_beacon.iv_index)
            self.context.tx_seq = 0
            logger.info("IV index updated to 0x%08X", received_iv)

        logger.debug("beacon verified")
        self._beacon_verified = True
        await self._ensure_proxy_filter()

    async def _ensure_proxy_filter(self) -> None:
        if self._proxy_filter_configured:
            return
        self._proxy_filter_configured = True
        # The vendor app/firmware transport Proxy Configuration messages as
        # ENCRYPTED network PDUs (not the plaintext proxy-bearer PDUs of the
        # Mesh spec):
        #   - SAR/type byte 0x02 (TYPE_PROXY_CONFIGURATION) on the GATT char
        #   - payload = network-PDU format (ivi_nid + obfuscated header +
        #     encrypted payload), CTL=1, TTL=0, dst = unassigned (0x0000)
        #   - ENCRYPTED WITH THE PROXY NONCE (nonce type 0x03, no CTL/TTL
        #     byte) — see CypherTools.enc_nonce_proxy; the app uses it both
        #     ways (trim/NetworkLayer.cs:125 TX, BaseMeshMessageHandler.cs:117 RX)
        #   - "Add Addresses" without the 2-byte count field
        #     (trim/ProxyConfigAddAddressToFilter.cs)
        # Plaintext proxy config PDUs are ignored by the firmware — which is
        # why it never answered with a Filter Status before.
        addresses = [self.context.group_address or DEFAULT_GROUP_ADDRESS]
        for address in addresses:
            # ADD_ADDRESS (0x01), count-less: opcode + addresses
            ltcp = bytearray([0x01]) + address
            seq = self.context.next_tx_seq()
            network_pdu = self.network.tx(
                lower_transport_pdu=ltcp,
                dst=bytearray.fromhex("0000"),  # UNASSIGNED_ADDRESS
                src=self.context.own_address,
                seq=seq,
                ctl=1,
                ttl=0,
                proxy_bearer=True,
            )
            await self.proxy.tx(
                network_pdu=network_pdu,
                msg_type=ProxyPdu.TYPE_PROXY_CONFIGURATION,
            )
        logger.info("proxy filter addresses added: %s",
                    b"".join(addresses).hex())

    def _track_peer_sequence(self, net_info: dict) -> None:
        """Keep our sequence number ahead of other senders using our address.

        Multiple provisioners (vendor app, harness, HA) may share the same
        unicast address. Whenever a message from our own address is seen,
        advance our sequence number past it so our messages are not
        rejected by the devices' replay protection.
        """
        if net_info['src'] != self.context.own_address:
            return
        src_seq = int.from_bytes(net_info['seq'], 'big')
        if src_seq >= self.context.get_tx_seq():
            self.context.set_tx_seq(src_seq + 1)
            logger.info("advanced tx_seq to %d (peer used %d)", src_seq + 1, src_seq)

    def handle_rx_data(self, data: bytearray) -> None:
        if self.proxy.is_provisioning(data):
            return
        asyncio.create_task(self.receive(data))

    def reset(self) -> None:
        """Clear per-connection receive state (segment buffers, reassembly).

        Call on (re)connect so stale partially-reassembled messages from a
        previous connection are discarded.
        """
        self.lower_transport.reset()
        self.proxy.reset()
        self._proxy_filter_configured = False
        self._beacon_verified = False
