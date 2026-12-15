import base64
import json
import asyncio
import logging
import os

from typing import Any

from ble_gatt_client import BleGattClient
from device_540.gatt_char_540 import GattChar
from mesh_gatt.gatt import MeshGattChar
from mesh_gatt.common.mesh_context import MeshContext
from mesh_gatt.provisioning.provisioner import Provisioner
from mesh_gatt.layers.mesh_stack import MeshStack
from mesh_gatt.models.models import Models, find_model_address
from mesh_gatt.models.config_client import ConfigClient
from mesh_gatt.models.generic_models import (
    GenericOnOffClient,
    GenericLevelClient,
)
from device_540.vendor_graesslin import (
    register_graesslin_models,
    DeviceParametersClient,
    VENDOR_MODEL_DEVICE_PARAMETERS_SERVER,
    VENDOR_MODEL_DEVICE_PARAMETERS_CLIENT,
    OPCODE_DEVICE_PARAMETERS_GET,
    OPCODE_DEVICE_PARAMETERS_SET,
)

logger = logging.getLogger(__name__)

def _parse_tpf(path: str) -> tuple[dict, bytearray]:
    """Convert a Trim project file (TPF) into the mesh-context JSON schema.

    Returns ``(context_dict, group_address)`` where ``context_dict`` matches
    the schema consumed by :meth:`MeshContext.from_json`.
    """
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)

    def decode(value):
        return json.loads(value) if isinstance(value, str) else value

    network_keys = decode(raw.get("network_keys", [])) or []
    application_keys = decode(raw.get("application_keys", [])) or []
    mesh_network = decode(raw.get("mesh_network", {})) or {}
    nodes = decode(raw.get("provisioned_mesh_nodes", [])) or []
    groups = decode(raw.get("groups", [])) or []
    provisioners = decode(raw.get("provisioners", [])) or []

    if not network_keys or not application_keys:
        raise ValueError("TPF file missing network or application keys")

    net_key = bytearray(base64.b64decode(network_keys[0]["Key"]))
    net_key_index = int(network_keys[0].get("KeyIndex", 0))
    app_key = bytearray(base64.b64decode(application_keys[0]["Key"]))
    iv_index = int(mesh_network.get("IvIndex", 0))
    own_address = int(mesh_network.get("UnicastAddress", 1))

    device_nodes = [
        node for node in nodes
        if int(node.get("UnicastAddress", -1)) != own_address
    ]
    if not device_nodes:
        raise ValueError("TPF file contains no device nodes")

    def composition_from_tpf(node: dict) -> dict | None:
        """Build the composition_data schema from the TPF node's Elements.

        The TPF stores every element's models, so composition data is
        available without a device round trip (config_composition_data_get).
        """
        elements = decode(node.get("Elements"))
        if not elements:
            return None
        composition_elements = []
        composition_elements = []
        # Each element is a dict with a single key: the element address.
        # Process in address order: model lookups (find_model_address) use
        # base + element index.
        for element in sorted(elements, key=lambda e: int(next(iter(e)))):
            for _addr, data in element.items():
                sig_models: list[int] = []
                vendor_models: list[dict] = []
                for model in data.get("models", []):
                    for model_id_str, _model_data in model.items():
                        model_id = int(model_id_str)
                        if model_id > 0xFFFF:
                            vendor_models.append(
                                {"cid": model_id >> 16, "model_id": model_id & 0xFFFF}
                            )
                        else:
                            sig_models.append(model_id)
                composition_elements.append({
                    "location": int(data.get("LocationDescriptor", 0)),
                    "sig_models": sig_models,
                    "vendor_models": vendor_models,
                })
        return {
            "cid": int(node.get("CompanyIdentifier", 0)),
            "pid": int(node.get("ProductIdentifier", 0)),
            "vid": int(node.get("VersionIdentifier", 0)),
            "crpl": int(node.get("Crpl", 0)),
            "features": 0,
            "elements": composition_elements,
        }

    # Highest sequence number used by the provisioner (replay protection).
    seq = 0
    if provisioners:
        seq = int(provisioners[0].get("SequenceNumber", 0))
    for node in nodes:
        if int(node.get("UnicastAddress", -1)) == own_address:
            seq = max(seq, int(node.get("SequenceNumber", 0)))
    for entry in decode(mesh_network.get("SequenceNumbers")) or []:
        if int(entry.get("address", -1)) == own_address:
            seq = max(seq, int(entry.get("value", 0)))

    def to_hex(value) -> str | None:
        return None if value is None else bytes(value).hex()

    context = {
        "net_key": to_hex(net_key),
        "net_key_index": to_hex(net_key_index.to_bytes(2, "big")),
        "app_key": to_hex(app_key),
        "iv_index": to_hex(iv_index.to_bytes(4, "big")),
        "flags": to_hex(bytearray.fromhex("00")),
        "own_address": to_hex(own_address.to_bytes(2, "big")),
        "tx_seq": seq + 1,
        "publication_status": None,
        "composition_data": None,
        "nodes": [
            {
                "unicast_address": to_hex(int(node["UnicastAddress"]).to_bytes(2, "big")),
                "device_key": base64.b64decode(node["DeviceKey"]).hex() if node.get("DeviceKey") else "",
                "composition_data": composition_from_tpf(node),
                "name": node.get("NodeName"),
            }
            for node in device_nodes
        ],
    }
    context["unicast_address"] = context["nodes"][0]["unicast_address"]
    context["device_key"] = context["nodes"][0]["device_key"]

    # The vendor app allocates room groups sequentially from 0xC001 and
    # exports them in rooms[].RoomAddress; the default bucket (always named
    # "HasNoRoom") sits at 0xC000 and is not used by the devices.
    rooms = decode(raw.get("rooms", [])) or []
    room_addresses = [
        int(room["RoomAddress"])
        for room in rooms
        if isinstance(room, dict) and room.get("RoomAddress")
    ]
    real_room_addresses = [address for address in room_addresses if address != 0xC000]
    if real_room_addresses:
        group_address = real_room_addresses[0]
    elif groups:
        group_address = int(groups[0]["Address"])
    else:
        group_address = 0xC000
    return context, group_address.to_bytes(2, "big")


class Device540:

    MODEL_GENERIC_ONOFF = Models.GENERIC_ONOFF_SERVER
    MODEL_GENERIC_LEVEL = Models.GENERIC_LEVEL_SERVER

    MODEL_DEVICE_PARAMETERS_SERVER = VENDOR_MODEL_DEVICE_PARAMETERS_SERVER
    MODEL_DEVICE_PARAMETERS_CLIENT = VENDOR_MODEL_DEVICE_PARAMETERS_CLIENT

    GROUP_ADDRESS = bytearray.fromhex("C000")

    NET_KEY = bytearray.fromhex('00000000000000000000000000000001')
    NET_KEY_INDEX = bytearray.fromhex('0001')
    APP_KEY = bytearray.fromhex('00112233445566778899aabbccddeeff')
    IV_INDEX = bytearray.fromhex('00000000')
    FLAGS = bytearray.fromhex('00')
    UNICAST_ADDRESS = bytearray.fromhex('0002')
    OWN_ADDRESS = bytearray.fromhex('0001')

    def __init__(self, ctx: MeshContext = None, client: BleGattClient = None):
        self.ctx = ctx if ctx is not None else MeshContext()
        if ctx is None:
            # Fresh context: apply the default (test network) parameters.
            self.ctx.configure(
                net_key=self.NET_KEY,
                net_key_index=self.NET_KEY_INDEX,
                app_key=self.APP_KEY,
                iv_index=self.IV_INDEX,
                flags=self.FLAGS,
                unicast_address=self.UNICAST_ADDRESS,
                own_address=self.OWN_ADDRESS,
            )
        # Auto-reconnect state. The reconnect loop is started by the
        # disconnected callback and retries with exponential backoff.
        self._auto_reconnect = False
        self._reconnect_task: asyncio.Task | None = None
        self._intentional_disconnect = False
        self._client = client if client is not None else BleGattClient(
            disconnected_callback=self._on_disconnected,
        )
        self.mesh = MeshStack(context=self.ctx, client=self._client)
        register_graesslin_models()
        self.config = ConfigClient(self.mesh)
        self.generic_onoff = GenericOnOffClient(self.mesh)
        self.generic_level = GenericLevelClient(self.mesh)
        self.device_parameters = DeviceParametersClient(self.mesh, VENDOR_MODEL_DEVICE_PARAMETERS_SERVER)
        self.provisioner = Provisioner(
            client=self._client,
            context=self.ctx,
            on_before=self.get_next_provisioner_address,
            on_complete=self._on_provision_complete,
        )

    async def scan(self, timeout: float) -> dict[str, dict[str, Any]]:
        """Scan for devices."""
        return await self._client.scan(timeout=timeout)

    async def connect(self, address: str, retries: int = 3) -> None:
        """Connect to a device, reset per-connection mesh receive state and register callbacks."""
        self.mesh.reset()
        retry_cnt = 0
        logger.info(f"connecting to device {address}")
        for retry_cnt in range(retries):
            try:
                await self._client.connect(address=address)
                break
            except Exception as err:
                if retry_cnt >= retries - 1:
                    raise RuntimeError(f"connection to device {address} failed: {err}") from err
                logger.info(f"connection to device {address} timed out, retrying...: {err}")
        self.ctx.name = self._client.name
        try:
            await self._client.register_rx_callback(uuid=MeshGattChar.UUID_MESH_PROVISIONING_DATA_OUT, callback=self.msg_callback)
        except Exception:
            # Provisioned devices only expose the proxy service; the
            # provisioning characteristic does not exist there.
            logger.debug("provisioning data out characteristic not available (expected on provisioned devices)")
        try:
            await self._client.register_rx_callback(uuid=MeshGattChar.UUID_MESH_PROXY_DATA_OUT, callback=self.msg_callback)
        except Exception:
            # Unprovisioned devices only expose the provisioning service; the
            # proxy characteristic does not exist there (use 'provision').
            logger.info("proxy data out characteristic not available (unprovisioned device)")

    async def apply_proxy_filter(self) -> None:
        """(Re-)send the proxy filter configuration for the current context.

        Normally the filter is configured automatically after the first
        verified Secure Network Beacon. The firmware sends that beacon only
        ONCE per connection though — so when the context is loaded after the
        connect (e.g. `load_tpf` on an established connection), the beacon
        was verified against the old keys and the filter was never
        configured. Call this method explicitly in that case.
        """
        if not self.is_connected():
            raise RuntimeError("not connected")
        # Reset the one-shot flag so the call re-sends the configuration.
        self.mesh._proxy_filter_configured = False
        await self.mesh._ensure_proxy_filter()

    async def disconnect(self) -> None:
        """Disconnect to a device and unregister callbacks."""
        self._intentional_disconnect = True
        try:
            self.mesh.reset()  # cancel pending segment-ack timers first
            if not self._client.is_connected:
                return
            await self._client.unregister_rx_callback(uuid=MeshGattChar.UUID_MESH_PROVISIONING_DATA_OUT)
            await self._client.unregister_rx_callback(uuid=MeshGattChar.UUID_MESH_PROXY_DATA_OUT)
            await self._client.disconnect()
        finally:
            self._intentional_disconnect = False

    def is_connected(self) -> bool:
        return self._client.is_connected

    async def clear_service_cache(self) -> None:
        """Clear the cached GATT services so the next connect re-discovers them."""
        await self._client.clear_service_cache()

    # Auto-reconnect

    def _on_disconnected(self) -> None:
        """BLE disconnected callback: start the reconnect loop when enabled."""
        if not self._auto_reconnect or self._intentional_disconnect:
            return
        address = self._client.last_address()
        if address is None:
            return
        logger.info("connection lost, reconnecting to %s", address)
        self._reconnect_task = asyncio.create_task(self._reconnect_loop(address))

    async def _reconnect_loop(self, address: str) -> None:
        delay = 1.0
        while self._auto_reconnect:
            try:
                await self.connect(address=address)
                logger.info("reconnected to %s", address)
                return
            except Exception as exc:
                logger.warning(
                    "reconnect to %s failed: %s (retrying in %.0f s)",
                    address, exc, delay,
                )
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)

    def enable_auto_reconnect(self) -> None:
        """Reconnect automatically after an unexpected disconnection."""
        self._auto_reconnect = True

    def disable_auto_reconnect(self) -> None:
        """Stop automatic reconnection (a running loop exits on its next check)."""
        self._auto_reconnect = False

    def add_status_listener(self, listener) -> None:
        """Register a callback invoked with every parsed model status dict."""
        self.ctx.add_status_listener(listener)

    def remove_status_listener(self, listener) -> None:
        self.ctx.remove_status_listener(listener)

    def _on_provision_complete(self, node: dict) -> None:
        logger.info("provisioned node at unicast address 0x%s", node['unicast_address'].hex())
        # The caller is responsible for disconnecting and reconnecting: after
        # provisioning the node re-advertises with the proxy service.

    async def provision(self, unicast_address: bytearray = None) -> None:
        """Start provisioning the connected device.

        Assigns the next free unicast address when ``unicast_address`` is not
        given. Completion is signalled via :meth:`_on_provision_complete`.
        """
        await self.provisioner.auto_provision(unicast_address=unicast_address)

    def activate_node(self, unicast_address: bytearray) -> bool:
        """Make an already provisioned node the target for config/model commands."""
        return self.ctx.activate_node(unicast_address)

    def remove_node(self, unicast_address: bytearray) -> bool:
        """Remove a provisioned node from the mesh context."""
        return self.ctx.remove_node(unicast_address)

    def list_nodes(self) -> list:
        return self.ctx.nodes

    def get_active_node(self) -> dict | None:
        if self.ctx.unicast_address is None:
            return None
        return self.ctx.get_node(self.ctx.unicast_address)

    def next_unicast_address(self) -> bytearray:
        return self.ctx.allocate_unicast_address()

    def save_context(self, path: str = "mesh_context.json") -> None:
        self.ctx.save(path)

    def load_context(self, path: str = "mesh_context.json") -> None:
        self.ctx.load(path)

    def load_tpf(self, path: str = "test_tpf.json") -> None:
        """Import a Trim project file (TPF) into the mesh context.

        Converts the TPF into the mesh-context JSON schema, restores the
        context via ``from_json`` and persists the result to
        ``mesh_context.json``. Device keys are imported for every provisioned
        node except the provisioner itself.

        The sequence number from the TPF is a snapshot from the last app
        export — replaying it would rewind our sequence counter below what
        the devices have already seen, and their replay protection would
        silently drop every message. So the TPF value is only a LOWER BOUND:
        the previously stored context's tx_seq wins if it is higher.
        """
        try:
            if os.path.exists("mesh_context.json"):
                with open("mesh_context.json", "r", encoding="utf-8") as f:
                    previous_tx_seq = int(json.load(f).get("tx_seq", 0))
            else:
                previous_tx_seq = 0
        except (OSError, ValueError, json.JSONDecodeError):
            previous_tx_seq = 0
        context, group_address = _parse_tpf(path)
        # Seed the (fresh) context with the highest known sequence number so
        # from_json's max() logic keeps it.
        if previous_tx_seq > self.ctx.tx_seq:
            self.ctx.tx_seq = previous_tx_seq
        self.ctx.from_json(context)
        self.GROUP_ADDRESS = bytearray(group_address)
        self.ctx.group_address = bytearray(group_address)
        self.save_context()
        logger.info("imported %d device(s) from %s (net_key=%s, app_key=%s)",
                    len(context['nodes']), path, context['net_key'], context['app_key'])

    async def factory_reset_stop(self) -> None:
        await self._client.send_message(read_write=BleGattClient.WRITE_GATT_CHAR, uuid=GattChar.UUID_FACTORY_RESET, data=bytearray([0x00]))

    async def factory_reset_start(self) -> None:
        await self._client.send_message(read_write=BleGattClient.WRITE_GATT_CHAR, uuid=GattChar.UUID_FACTORY_RESET, data=bytearray([0xA5]))

    async def get_next_provisioner_address(self) -> None:
        # Write 42 (0x002A) to request the next free provisioner address. The
        # device also clears the replay cache for that address, so a fresh
        # sequence number space is available. The characteristic is little-
        # endian, hence 42 = 0x002A is sent as [0x2A, 0x00].
        await self._client.send_message(read_write=BleGattClient.WRITE_GATT_CHAR, uuid=GattChar.UUID_NEXT_PROVISIONER_ADDRESS, data=bytearray([0x2A, 0x00]))
        await asyncio.sleep(1.0)
        data = await self._client.send_message(read_write=BleGattClient.READ_GATT_CHAR, uuid=GattChar.UUID_NEXT_PROVISIONER_ADDRESS)
        assert len(data) == 2
        self.ctx.own_address = bytearray([data[1], data[0]])  # little-endian
        if self.ctx.own_address == bytearray.fromhex("0000"):
            logger.warning("next provisioner address: 0x0000 (write 42 did not take effect)")
        else:
            self.ctx.set_tx_seq(0)  # fresh address: replay cache was cleared
            logger.info("own address: %s (tx_seq reset)", self.ctx.own_address.hex())

    # Configuration Client wrappers

    def _reset_config_status(self) -> None:
        """Clear the last config status before sending a new config request."""
        self.ctx.last_config_status = None
        if hasattr(self.ctx, 'config_status_event'):
            self.ctx.config_status_event.clear()

    async def _config_request(self, send, what: str, timeout_s: float = 3.0, retries: int = 3) -> int | None:
        """Send a config request and wait for its status, resending on timeout.

        Unsegmented status messages are never retransmitted by the device, so
        a single lost BLE notification would leave the request unanswered
        forever. Retrying the (idempotent) config command recovers from that.

        Returns the status value, or ``None`` on timeout.
        """
        for attempt in range(1, retries + 1):
            self._reset_config_status()
            await send()
            try:
                await asyncio.wait_for(self.ctx.config_status_event.wait(), timeout=timeout_s)
            except asyncio.TimeoutError:
                if attempt < retries:
                    logger.warning("%s: no response (attempt %d/%d), retrying ...", what, attempt, retries)
                    continue
                logger.warning("timeout waiting for %s (%d attempts)", what, retries)
                return None
            return self.ctx.last_config_status
        return None

    async def config_composition_data_get(self, page: int = 0, timeout_s: float = 5.0, retries: int = 3) -> bool:
        """Request composition data and wait for it, resending on timeout.

        If a BLE notification gets lost the device stalls until it receives a
        new Composition Data Get, so retrying the request recovers from that.
        """
        for attempt in range(1, retries + 1):
            self.ctx.composition_data = None
            self._reset_config_status()
            self.ctx.composition_data_event.clear()
            await self.config.composition_data_get(page=page)
            try:
                await asyncio.wait_for(self.ctx.composition_data_event.wait(), timeout=timeout_s)
                return True
            except asyncio.TimeoutError:
                if attempt < retries:
                    logger.warning("composition data: no response (attempt %d/%d), retrying ...", attempt, retries)
                    continue
                logger.warning("timeout waiting for composition data (%d attempts)", retries)
                return False
        return False

    async def config_appkey_add(self) -> int | None:
        return await self._config_request(self.config.appkey_add, "appkey add")

    async def config_model_app_bind(self, model_id: int) -> int | None:
        element_address = self._element_address(model_id)
        return await self._config_request(
            lambda: self.config.model_app_bind(element_address=element_address, model_id=model_id),
            "model app bind",
        )

    async def config_model_publication_get(self, model_id: int) -> int | None:
        element_address = self._element_address(model_id)
        return await self._config_request(
            lambda: self.config.model_publication_get(element_address=element_address, model_id=model_id),
            "model publication get",
        )

    async def config_model_publication_set(self, model_id: int, publish_address: bytearray = None) -> int | None:
        element_address = self._element_address(model_id)
        if publish_address is None:
            # Publish on the context's group address (the "room" address).
            # Group-addressed publishes reach the GATT client as soon as the
            # proxy filter is configured the vendor way: Proxy Configuration
            # messages are encrypted network PDUs (proxy nonce, dst=0x0000,
            # CTL=1, TTL=0) — see MeshStack._ensure_proxy_filter.
            publish_address = self.ctx.group_address or self.GROUP_ADDRESS
        return await self._config_request(
            lambda: self.config.model_publication_set(
                element_address=element_address,
                publish_address=publish_address,
                model_id=model_id,
            ),
            "model publication set",
        )

    async def config_model_subscription_add(self, model_id: int, subscription_address: bytearray = None) -> int | None:
        element_address = self._element_address(model_id)
        if subscription_address is None:
            subscription_address = self.GROUP_ADDRESS
        return await self._config_request(
            lambda: self.config.model_subscription_add(
                element_address=element_address,
                subscription_address=subscription_address,
                model_id=model_id,
            ),
            "model subscription add",
        )

    async def config_relay_set(self, relay: int = 1, relay_retransmit_count: int = 7) -> int | None:
        return await self._config_request(
            lambda: self.config.relay_set(relay=relay, relay_retransmit_count=relay_retransmit_count),
            "relay set",
        )

    # Generic OnOff Client wrappers

    async def generic_onoff_get(self) -> None:
        await self.generic_onoff.get()

    async def generic_onoff_get_at(self, element_address: bytearray) -> None:
        """Poll the Generic OnOff state of a specific element address."""
        await self.generic_onoff.send(self.generic_onoff.OPCODE_GET, dst=element_address)

    async def generic_onoff_set_at(
        self, element_address: bytearray, onoff: int, transition_time: int = None
    ) -> None:
        """Set the Generic OnOff state of a specific element address."""
        await self.generic_onoff.set_group(
            onoff, group=element_address, transition_time=transition_time, delay=0
        )

    async def generic_onoff_set(self, onoff: int) -> None:
        await self.generic_onoff.set(onoff)

    async def generic_onoff_set_unack(self, onoff: int) -> None:
        await self.generic_onoff.set_unack(onoff)

    async def generic_onoff_set_group(self, onoff: int, group: bytearray = None) -> None:
        await self.generic_onoff.set_group(
            onoff,
            group if group is not None else self.GROUP_ADDRESS,
        )

    async def generic_onoff_set_group_unack(self, onoff: int, group: bytearray = None) -> None:
        await self.generic_onoff.set_group_unack(
            onoff,
            group if group is not None else self.GROUP_ADDRESS,
        )

    # Generic Level Client wrappers

    async def generic_level_get(self) -> None:
        await self.generic_level.get()

    async def generic_level_get_at(self, element_address: bytearray) -> None:
        """Poll the Generic Level state of a specific element address."""
        await self.generic_level.send(self.generic_level.OPCODE_GET, dst=element_address)

    async def generic_level_set_at(
        self, element_address: bytearray, level: int, transition_time: int = None
    ) -> None:
        """Set the Generic Level state of a specific element address."""
        await self.generic_level.set_group(
            level, group=element_address, transition_time=transition_time, delay=0
        )

    async def generic_level_set(self, level: int, transition_time: int = None, delay: int = None) -> None:
        await self.generic_level.set(level, transition_time=transition_time, delay=delay)

    async def generic_level_set_unack(self, level: int, transition_time: int = None, delay: int = None) -> None:
        await self.generic_level.set_unack(level, transition_time=transition_time, delay=delay)

    async def generic_level_set_group(self, level: int, group: bytearray = None, transition_time: int = None, delay: int = None) -> None:
        await self.generic_level.set_group(
            level,
            group if group is not None else self.GROUP_ADDRESS,
            transition_time=transition_time,
            delay=delay,
        )

    # Graesslin vendor model wrappers

    async def device_parameters_get(self, param_id: int) -> None:
        await self.device_parameters.get(param_id=param_id)

    async def device_parameters_get_at(self, element_address: bytearray, param_id: int) -> None:
        """Read a device parameter from a specific element address."""
        await self.device_parameters.send(
            OPCODE_DEVICE_PARAMETERS_GET, bytearray([param_id & 0xFF]), dst=element_address,
        )

    async def device_parameters_set(self, param_id: int, value: bytearray) -> None:
        await self.device_parameters.set(param_id=param_id, value=value)

    async def device_parameters_set_at(self, element_address: bytearray, param_id: int, value: bytearray) -> None:
        """Write a device parameter on a specific element address."""
        await self.device_parameters.send(
            OPCODE_DEVICE_PARAMETERS_SET,
            bytearray([param_id & 0xFF]) + bytearray(value),
            dst=element_address,
        )

    # Helper

    def _element_address(self, model_id: int) -> bytearray:
        address = find_model_address(self.ctx, model_id)
        if address is None:
            raise ValueError(f"model 0x{model_id:04x} not found in composition data")
        return address

    # GATT message callback

    async def msg_callback(self, uuid: str, data: bytearray) -> None:
        if uuid == MeshGattChar.UUID_MESH_PROVISIONING_DATA_OUT:
            await self.provisioner.on_data(data)
        elif uuid == MeshGattChar.UUID_MESH_PROXY_DATA_OUT:
            await self.mesh.receive(data)
