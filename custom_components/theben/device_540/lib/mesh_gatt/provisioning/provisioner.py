import logging

import os
from ble_gatt_client import BleGattClient
from mesh_gatt.gatt import MeshGattChar
from mesh_gatt.common.cypher_tools import CypherTools
from mesh_gatt.proxy.proxy_protocol import ProvState
from mesh_gatt.proxy.proxy_pdu import ProxyPdu, SarReassembler
from mesh_gatt.provisioning.provisioning_context import ProvisioningContext
from mesh_gatt.provisioning.provisioning_pdu import *
from mesh_gatt.provisioning.provisioning_capabilities import ProvisioningCapabilities

logger = logging.getLogger(__name__)


class Provisioner:
    """Provisioning over GATT (PB-GATT) client.
    Drives the provisioning state machine and owns ``prov_ctx``. It only knows
    the PB-GATT bearer and the provisioning cryptography; all other concerns
    (GATT setup, config client, generic models) live elsewhere.
    """
    def __init__(self, client: BleGattClient, context, on_before=None, on_complete=None) -> None:
        self._client = client
        self._context = context
        self._prov_ctx = ProvisioningContext()
        self._rx = SarReassembler()
        self._auto = False
        self._on_before = on_before
        self._on_complete = on_complete

    @property
    def state(self) -> ProvState:
        """Current provisioning state machine state."""
        return self._prov_ctx.state

    async def auto_provision(self, unicast_address: bytearray = None) -> None:
        """Run the full provisioning sequence, advancing on received PDUs.

        Assigns ``unicast_address`` to the device (allocating the next free
        address when omitted) and stores the resulting node on completion.
        """
        if unicast_address is None:
            unicast_address = self._context.allocate_unicast_address()
        self._context.unicast_address = bytearray(unicast_address)
        self._auto = True
        self._rx.reset()
        if self._on_before is not None:
            await self._on_before()
        await self.pb_gatt_invite()

    # PB-GATT send helpers
    async def _send(self, pdu: ProvisioningPdu) -> None:
        mtu = self._client.get_mtu_size() or ProxyPdu.DEFAULT_MTU
        for segment in pdu.segments(mtu=mtu):
            await self._client.send_message(
                read_write=BleGattClient.WRITE_GATT_CHAR,
                uuid=MeshGattChar.UUID_MESH_PROVISIONING_DATA_IN,
                data=segment,
            )

    async def pb_gatt_invite(self) -> None:
        pdu_invite = ProvPduInvite(attention_duration=0)
        await self._send(pdu_invite)
        self._prov_ctx.invite_value = pdu_invite.parameters
        self._prov_ctx.state = ProvState.INVITE_SENT

    async def pb_gatt_start(self) -> None:
        pdu_start = ProvPduStart(algorithm=ProvPduStart.ELLIPTIC_CURVE,
                                 public_key=ProvPduStart.OOB_PUBLIC_KEY_NOT_USED,
                                 authentication_method=ProvPduStart.NO_OOB,
                                 authentication_action=0,
                                 authentication_size=0)
        self._prov_ctx.random_value = os.urandom(16)
        self._prov_ctx.auth_value = b"\x00" * 16
        await self._send(pdu_start)
        self._prov_ctx.start_value = pdu_start.parameters
        self._prov_ctx.state = ProvState.START_SENT

    async def pb_gatt_public_key(self) -> None:
        key_pair = CypherTools.gen_key_pair()
        self._prov_ctx.private_key_raw = key_pair['private_key_raw']
        self._prov_ctx.public_key_raw = key_pair['public_key_raw']
        await self._send(ProvPduPublicKey(public_key=key_pair['public_key_raw']))
        self._prov_ctx.state = ProvState.PUBLIC_KEY_SENT

    async def pb_gatt_confirmation(self) -> None:
        confirmation_inputs = bytearray()
        confirmation_inputs += self._prov_ctx.invite_value        # 1 byte
        confirmation_inputs += self._prov_ctx.capabilities        # 11 bytes
        confirmation_inputs += self._prov_ctx.start_value         # 5 bytes
        confirmation_inputs += self._prov_ctx.public_key_raw      # 64 bytes
        confirmation_inputs += self._prov_ctx.public_key_peer_raw  # 64 bytes
        if len(confirmation_inputs) != 145:
            raise ValueError("incomplete provisioning confirmation inputs")
        self._prov_ctx.confirmation_salt = CypherTools.confirmation_salt(confirmation_inputs=confirmation_inputs)
        confirmation_key = CypherTools.confirmation_key(salt=self._prov_ctx.confirmation_salt, secret=self._prov_ctx.ecdh_secret)
        self._prov_ctx.confirmation_value = CypherTools.confirmation_value(
            random=self._prov_ctx.random_value,
            auth=self._prov_ctx.auth_value,
            confirmation_key=confirmation_key,
        )
        await self._send(ProvPduConfirmation(confirmation=self._prov_ctx.confirmation_value))
        self._prov_ctx.state = ProvState.CONFIRMATION_SENT

    async def pb_gatt_random(self) -> None:
        await self._send(ProvPduRandom(random=self._prov_ctx.random_value))
        self._prov_ctx.state = ProvState.RANDOM_SENT

    async def pb_gatt_data(self) -> None:
        self._prov_ctx.provisioning_salt = CypherTools.provisioning_salt(
            confirmation_salt=self._prov_ctx.confirmation_salt,
            random_provisioner=self._prov_ctx.random_value,
            random_device=self._prov_ctx.random_value_peer,
        )
        self._context.device_key = CypherTools.device_key(salt=self._prov_ctx.provisioning_salt, secret=self._prov_ctx.ecdh_secret)
        self._prov_ctx.session_key = CypherTools.session_key(salt=self._prov_ctx.provisioning_salt, secret=self._prov_ctx.ecdh_secret)
        self._prov_ctx.session_nonce = CypherTools.session_nonce(salt=self._prov_ctx.provisioning_salt, secret=self._prov_ctx.ecdh_secret)
        enc_data, mic = CypherTools.enc_provisioning_data(
            net_key=self._context.net_key,
            key_index=self._context.net_key_index,
            flags=self._context.flags,
            iv_index=self._context.iv_index,
            unicast_address=self._context.unicast_address,
            session_key=self._prov_ctx.session_key,
            session_nonce=self._prov_ctx.session_nonce,
        )
        await self._send(ProvPduData(enc_data=enc_data, mic=mic))
        self._prov_ctx.state = ProvState.DATA_SENT

    # PB-GATT receive
    async def on_data(self, data: bytearray) -> None:
        result = self._rx.feed(data)
        if result is None:
            return
        msg_type, payload = result
        await self._parse(msg_type=msg_type, payload=payload)
        logger.info(self._prov_ctx.state)

    async def _parse(self, msg_type: int, payload: bytearray) -> None:
        if msg_type != ProxyPdu.TYPE_PROVISIONING:
            return
        if len(payload) < 1:
            return
        pdu_type = payload[0]
        parameters = payload[1:]
        if pdu_type == ProvisioningPdu.TYPE_CAPABILITIES:
            capabilities = ProvisioningCapabilities(data=parameters)
            self._prov_ctx.capabilities = capabilities.data
            self._prov_ctx.state = ProvState.CAPABILITIES_RECEIVED
        elif pdu_type == ProvisioningPdu.TYPE_PUBLIC_KEY:
            self._prov_ctx.public_key_peer_raw = parameters
            self._prov_ctx.ecdh_secret = CypherTools.ecdh_secret(
                private_key_raw=self._prov_ctx.private_key_raw,
                public_key_peer_raw=self._prov_ctx.public_key_peer_raw,
            )
            self._prov_ctx.state = ProvState.PUBLIC_KEY_RECEIVED
        elif pdu_type == ProvisioningPdu.TYPE_CONFIRMATION:
            self._prov_ctx.confirmation_value_peer = parameters
            self._prov_ctx.state = ProvState.CONFIRMATION_RECEIVED
        elif pdu_type == ProvisioningPdu.TYPE_RANDOM:
            self._prov_ctx.random_value_peer = parameters
            self._verify_confirmation()
            self._prov_ctx.state = ProvState.RANDOM_RECEIVED
        elif pdu_type == ProvisioningPdu.TYPE_INPUT_COMPLETE:
            pass
        elif pdu_type == ProvisioningPdu.TYPE_COMPLETE:
            self._prov_ctx.state = ProvState.COMPLETE
        elif pdu_type == ProvisioningPdu.TYPE_FAILED:
            self._prov_ctx.state = ProvState.FAILED
        else:
            logger.info(f"unknown pdu type {pdu_type}")
        await self._auto_advance(pdu_type)

    async def _auto_advance(self, pdu_type: int) -> None:
        if not self._auto:
            return
        if pdu_type == ProvisioningPdu.TYPE_CAPABILITIES:
            await self.pb_gatt_start()
            await self.pb_gatt_public_key()
        elif pdu_type == ProvisioningPdu.TYPE_PUBLIC_KEY:
            await self.pb_gatt_confirmation()
        elif pdu_type == ProvisioningPdu.TYPE_CONFIRMATION:
            await self.pb_gatt_random()
        elif pdu_type == ProvisioningPdu.TYPE_RANDOM:
            await self.pb_gatt_data()
        elif pdu_type == ProvisioningPdu.TYPE_COMPLETE:
            self._auto = False
            node = self._context.add_node(
                unicast_address=self._context.unicast_address,
                device_key=self._context.device_key,
                name=self._context.name
            )
            if self._on_complete is not None:
                self._on_complete(node)
        elif pdu_type == ProvisioningPdu.TYPE_FAILED:
            self._auto = False
            logger.info("provisioning failed")

    def _verify_confirmation(self) -> None:
        confirmation_inputs = bytearray()
        confirmation_inputs += self._prov_ctx.invite_value
        confirmation_inputs += self._prov_ctx.capabilities
        confirmation_inputs += self._prov_ctx.start_value
        confirmation_inputs += self._prov_ctx.public_key_raw
        confirmation_inputs += self._prov_ctx.public_key_peer_raw
        confirmation_salt = CypherTools.confirmation_salt(confirmation_inputs=confirmation_inputs)
        confirmation_key = CypherTools.confirmation_key(salt=confirmation_salt, secret=self._prov_ctx.ecdh_secret)
        expected_confirmation = CypherTools.confirmation_value(
            random=self._prov_ctx.random_value_peer,
            auth=self._prov_ctx.auth_value,
            confirmation_key=confirmation_key,
        )
        if expected_confirmation != self._prov_ctx.confirmation_value_peer:
            raise RuntimeError("Provisioning confirmation verification failed")
        logger.info("peer confirmation verified")
