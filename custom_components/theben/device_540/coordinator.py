"""device_540 mesh coordinator for Home Assistant.

Wraps the test-harness stack (``device-540`` / ``mesh-gatt`` /
``ble-gatt-client``, vendored under ``lib/``) so it can run inside a Home
Assistant custom integration:

- one long-lived proxy connection to the configured proxy node
- connection management via Home Assistant's managed bluetooth component
  (injection point: ``BleGattClient(client_factory=...)``)
- push-based status updates for entities (``add_status_listener``)
- configurable polling interval for model status (0 disables polling)
- ``provision`` and ``configure`` services
- context persistence (``Store``), including the sequence number
- context import from ``mesh_context.json`` or Trim project files (``.tpf``)
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
from typing import Any, Callable

import voluptuous as vol

from homeassistant.helpers.storage import Store

from .context_import import ContextImportError, parse_context_json

LOGGER = logging.getLogger(__name__)

LIB_DIR = os.path.join(os.path.dirname(__file__), "lib")
if LIB_DIR not in sys.path:
    sys.path.insert(0, LIB_DIR)

# Vendored test-harness stack. These imports must come after the path setup.
from ble_gatt_client import BleGattClient  # noqa: E402
from device_540.device_540 import Device540  # noqa: E402
from mesh_gatt.common.mesh_context import MeshContext  # noqa: E402
from mesh_gatt.models.models import find_model_address  # noqa: E402
from mesh_gatt.proxy.proxy_protocol import ProvState  # noqa: E402

from ..const import DOMAIN  # noqa: E402

GRAESSLIN_CID = 0x076D
PARAM_ERROR_FLAG = 0xFE
PARAM_OUTPUT_CURRENT = 0x13
PARAM_MIN_DIM_LEVEL = 0x10
MIN_DIM_MIN = 0x0001
MIN_DIM_MAX = 0x7FFF

CONFIG_MODELS = (
    Device540.MODEL_GENERIC_ONOFF,
    Device540.MODEL_GENERIC_LEVEL,
    Device540.MODEL_DEVICE_PARAMETERS_SERVER,
)

PROVISION_TIMEOUT = 90.0
BEACON_TIMEOUT = 15.0
# Minimum gap between two outgoing mesh messages. The firmware drops the
# GATT connection when it receives a burst of messages within a few
# milliseconds (e.g. the parallel initial reads of all entities right after
# connect). The test harness stays stable because it only ever sends single
# requests.
SEND_GAP_S = 0.5

STATUS_LISTENER_KIND_ONOFF = "onoff"
STATUS_LISTENER_KIND_LEVEL = "level"

MESH_PROXY_SERVICE_SHORT_UUID = 0x1828


def _is_mesh_proxy_uuid(value: Any) -> bool:
    """Return whether an advertised service-data key is the Mesh Proxy Service."""
    if isinstance(value, int):
        return value == MESH_PROXY_SERVICE_SHORT_UUID
    text = str(value).lower().replace("-", "")
    return text.startswith("00001828") or text == "1828"


def _advertised_service_data(info: Any) -> dict[Any, Any]:
    """Collect service data from both the service info and its advertisement."""
    advertisement = getattr(info, "advertisement", None)
    data: dict[Any, Any] = {}
    for source in (
        getattr(advertisement, "service_data", None),
        getattr(info, "service_data", None),
    ):
        if isinstance(source, dict):
            data.update(source)
    return data


def _advertises_network_id(info: Any, network_id: bytes) -> bool:
    """Return whether the device advertises this mesh's Network ID.

    Provisioned Mesh Proxy nodes advertise the 8-byte Network ID (derived from
    the NetKey) in the Mesh Proxy Service data, so they can be matched without
    relying on the device name.
    """
    for uuid, payload in _advertised_service_data(info).items():
        if not _is_mesh_proxy_uuid(uuid):
            continue
        try:
            value = bytes(payload)
        except (TypeError, ValueError):
            continue
        if len(value) >= 8 and value[:8] == bytearray(network_id):
            return True
    return False


def _resolve_bleak_client_class():
    """Return the best available BleakClient class with service caching.

    Newer Home Assistant versions stopped exporting
    ``BleakClientWithServiceCache``; degrade gracefully to plain ``BleakClient``.
    """
    try:
        from homeassistant.components.bluetooth import BleakClientWithServiceCache

        return BleakClientWithServiceCache
    except ImportError:
        pass
    try:
        from habluetooth import BleakClientWithServiceCache

        return BleakClientWithServiceCache
    except ImportError:
        pass
    from bleak import BleakClient

    return BleakClient


def _ha_client_factory(hass) -> Callable:
    """Build a BleakClient factory backed by Home Assistant's bluetooth.

    Uses ``bleak_retry_connector.establish_connection`` so
    the connection is registered with HA's bluetooth manager — raw
    ``BleakClient.connect()`` connections get reclaimed by HA otherwise.
    """
    from homeassistant.components import bluetooth

    bleak_client_class = _resolve_bleak_client_class()

    async def factory(target, timeout, disconnected_callback):
        address = target if isinstance(target, str) else target.address
        device = None
        if hasattr(bluetooth, "async_ble_device_from_address"):
            device = bluetooth.async_ble_device_from_address(hass, address, connectable=True)
        elif hasattr(bluetooth, "async_last_service_info"):
            service_info = bluetooth.async_last_service_info(hass, address, connectable=True)
            device = getattr(service_info, "device", None) if service_info is not None else None
        if device is None:
            raise RuntimeError(f"bluetooth device {address} not seen recently")
        try:
            from bleak_retry_connector import establish_connection
        except ImportError:
            establish_connection = None
        if establish_connection is not None:
            return await establish_connection(
                bleak_client_class,
                device,
                f"theben device_540 {address}",
                disconnected_callback=disconnected_callback,
                timeout=timeout,
            )
        client = bleak_client_class(device, disconnected_callback=disconnected_callback, timeout=timeout)
        await client.connect()
        return client

    return factory


class Device540MeshCoordinator:
    """Run one mesh context over a single proxy connection."""

    def __init__(
        self,
        hass,
        storage_key: str,
        context_json: dict | None = None,
        ble_address: str | None = None,
        poll_interval: int = 5,
        elements: list[dict] | None = None,
    ) -> None:
        self.hass = hass
        self._storage_key = storage_key
        self._ble_address = ble_address
        self._poll_interval = int(poll_interval)
        self._elements = elements or []
        self._store = Store(hass, 1, f"theben_device_540_{storage_key}")
        self._context_json = context_json or {}
        self._context_from_storage = False
        self._provisioner_slot_done = False
        self._device: Device540 | None = None
        self._poll_task: asyncio.Task | None = None
        self._send_lock = asyncio.Lock()
        self._persist_lock = asyncio.Lock()
        self._availability_listeners: set[Callable[[], None]] = set()
        self._entity_adder: Callable[[list[dict]], None] | None = None
        self._reconnect_task: asyncio.Task | None = None
        self._suppress_reconnect = False
        self._manual_disconnect = False
        self._shutting_down = False
        self._last_good_proxy: str | None = None
        self._connect_failures = 0
        self._connected_since: float | None = None
        self._connect_lock = asyncio.Lock()
        self._last_send_monotonic = 0.0
        self._service_removes: list[Callable[[], None]] = []

    # ------------------------------------------------------------------ #
    # Setup / shutdown
    # ------------------------------------------------------------------ #

    def _create_background_task(self, coro, name: str) -> asyncio.Task:
        """Start a long-running task without blocking Home Assistant startup.

        Tasks created with ``async_create_task`` are awaited by
        ``async_block_till_done`` during bootstrap, so a perpetual poll or
        reconnect loop would time out the start-up phase.
        ``async_create_background_task`` runs them in the background instead.
        """
        create = getattr(self.hass, "async_create_background_task", None)
        if create is None:
            return self.hass.async_create_task(coro)
        try:
            return create(coro, name=name)
        except TypeError:
            return create(coro)

    async def async_setup(self) -> None:
        """Load the context, connect to the proxy node and start services."""
        await self._async_load_context()
        try:
            await self._async_connect()
        except Exception as err:
            # Let the reconnect loop keep trying; the connection may come up
            # while we wait for it (devices need a moment after a previous
            # GATT client disconnected).
            LOGGER.warning("initial connect failed: %s (waiting for the reconnect loop)", err)
            self._connect_failures = max(self._connect_failures, 1)
            if self._reconnect_task is None or self._reconnect_task.done():
                self._reconnect_task = self._create_background_task(self._async_reconnect_loop(), "theben_device_540_reconnect")
            deadline = asyncio.get_event_loop().time() + 60.0
            while asyncio.get_event_loop().time() < deadline:
                await asyncio.sleep(1)
                if self.connected:
                    break
            else:
                # Do not fail the config entry when a node is not reachable yet
                # (e.g. right after a host reboot, before Bluetooth has
                # discovered it). Set up the entities from the known context
                # and keep reconnecting in the background; they become
                # available once a node appears.
                LOGGER.warning(
                    "no proxy node reachable after 60 s; continuing in the "
                    "background and connecting when a node becomes visible"
                )
        if self.connected:
            await self._async_finish_connection_setup()
        else:
            self._elements = self.elements_from_composition() or self._elements
            if self._poll_interval > 0 and self._elements and self._poll_task is None:
                self._poll_task = self._create_background_task(
                    self._async_poll_loop(), "theben_device_540_poll"
                )
        self._register_services()

    async def _async_finish_connection_setup(self) -> None:
        """Run the steps that need a live proxy connection.

        Called after a successful initial connect or reconnect. Safe to call
        repeatedly: composition is only fetched for nodes that lack it, and the
        provisioner slot and poll task are created once.
        """
        if not self._context_from_storage and not self._provisioner_slot_done:
            # The provisioner address is claimed once, when the project is
            # imported. Later startups reuse the persisted address and must
            # not ask the device for a new one.
            self._provisioner_slot_done = True
            await self._async_ensure_provisioner_slot()
        await self._async_ensure_composition()
        self._elements = self.elements_from_composition() or self._elements
        if self._poll_interval > 0 and self._elements and self._poll_task is None:
            self._poll_task = self._create_background_task(
                self._async_poll_loop(), "theben_device_540_poll"
            )
        self.async_add_element_entities()

    async def async_reconnect(self) -> None:
        """Public entry point for a manual reconnect (also used by services).

        Ensures exactly one reconnect loop is running, regardless of whether
        the disconnect callback fired (e.g. when the Bluetooth scanner is
        down and the disconnect was never detected as a callback).
        """
        if self._shutting_down:
            raise RuntimeError("integration is shutting down")
        self._manual_disconnect = False
        self._suppress_reconnect = False
        self._connect_failures = 0
        if self._reconnect_task is not None and not self._reconnect_task.done():
            return
        LOGGER.info("manual reconnect requested")
        self._reconnect_task = self._create_background_task(self._async_reconnect_loop(), "theben_device_540_reconnect")

    async def async_disconnect(self) -> None:
        """Disconnect the proxy deliberately and stay disconnected.

        Auto-reconnect stays disabled until ``async_reconnect`` (or a reload)
        is called, so the connection does not immediately come back.
        """
        if self._shutting_down:
            raise RuntimeError("integration is shutting down")
        self._manual_disconnect = True
        if self._reconnect_task is not None and not self._reconnect_task.done():
            self._reconnect_task.cancel()
            self._reconnect_task = None
        LOGGER.info("manual disconnect requested")
        await self._async_disconnect_device()
        self._notify_availability_changed()

    async def _async_ensure_provisioner_slot(self) -> None:
        """Claim a dedicated provisioner address slot (like the vendor app).

        The firmware keeps a replay cache per provisioner address. Sharing
        the address that the phone app used (from the imported TPF) makes
        the devices silently drop our messages as replays. Requesting a
        fresh address clears the replay cache for it, giving HA its own
        sequence-number space.
        """
        device = self._device
        if device.ctx.own_address in (None, bytearray.fromhex("0000")):
            return
        for attempt in range(2):
            try:
                await device.get_next_provisioner_address()
                # Re-apply the proxy filter: the Secure Network Beacon arrives
                # only once per connection and was verified before the address
                # request; the filter must match the current context.
                await device.apply_proxy_filter()
                LOGGER.info(
                    "provisioner address 0x%s allocated (replay cache cleared)",
                    device.ctx.own_address.hex(),
                )
                await self.async_persist()
                return
            except Exception as err:  # noqa: BLE001
                LOGGER.warning(
                    "could not request a fresh provisioner address (attempt %d/2): %s",
                    attempt + 1,
                    err,
                )
                if attempt == 0:
                    # The vendor characteristic can be hidden by a stale cached
                    # GATT service table: Home Assistant / BlueZ cache services
                    # per address until the Bluetooth stack is restarted, which
                    # is why reloading the integration alone does not help.
                    # Drop the cache and reconnect so the services are
                    # discovered again before retrying.
                    await self._async_refresh_gatt_services()
        try:
            await device.apply_proxy_filter()
        except Exception as err:  # noqa: BLE001
            LOGGER.debug("could not re-apply the proxy filter: %s", err)

    async def _async_refresh_gatt_services(self) -> None:
        """Drop cached GATT services and reconnect so they are re-discovered."""
        device = self._device
        try:
            await device.clear_service_cache()
        except Exception:  # noqa: BLE001
            LOGGER.debug("could not clear the GATT service cache", exc_info=True)
        await self._async_disconnect_device()
        await self._async_connect()

    async def _async_ensure_composition(self) -> None:
        """Fetch composition data for every device node missing it.

        Entities are derived from composition data, so this must run at setup
        (mesh_context.json imports carry no composition data).
        """
        device = self._device
        own = device.ctx.own_address
        for node in list(device.ctx.nodes):
            unicast = node.get("unicast_address")
            if not unicast or unicast == own:
                continue
            if node.get("composition_data") is not None:
                continue
            device.ctx.activate_node(unicast)
            if await device.config_composition_data_get():
                LOGGER.info("composition data fetched for node 0x%s", unicast.hex())
                await self.async_persist()
            else:
                LOGGER.warning(
                    "no composition data response from node 0x%s "
                    "(run the device_540_configure service)", unicast.hex(),
                )
        # Leave the first device node active as the default config target.
        for node in device.ctx.nodes:
            if node.get("unicast_address") and node["unicast_address"] != own:
                device.ctx.activate_node(node["unicast_address"])
                break

    async def _async_load_context(self) -> None:
        """Restore the mesh context from the Store, falling back to the import."""
        stored = await self._store.async_load()
        if stored and stored.get("context"):
            self._context_json = stored["context"]
            self._context_from_storage = True
            LOGGER.info("mesh context restored from storage (tx_seq=%s)", self._context_json.get("tx_seq"))
            return
        if not self._context_json:
            raise ContextImportError("no mesh context available (no import and no stored state)")
        self._context_from_storage = False

    async def _async_connect(self) -> None:
        # Serialize: overlapping connect sequences (setup + reconnect loop)
        # would disconnect each other's fresh connections.
        async with self._connect_lock:
            await self._async_connect_locked()

    async def _async_connect_locked(self) -> None:
        if self._device is None:
            self._device = self._build_device()
        # Try the pinned proxy node first (if configured) and then fall back to
        # the other visible project nodes, best RSSI first. A pinned node that
        # is temporarily out of range must not prevent connecting through any
        # other node of the same mesh.
        candidates = self._connect_candidates()
        if not candidates:
            raise RuntimeError("no visible proxy node matching the context nodes")
        errors = []
        address = None
        for candidate_address in candidates:
            try:
                await self._device.connect(address=candidate_address, retries=1)
                if not self.connected:
                    # A device that accepts the GATT link but drops it
                    # right away is unusable (e.g. another client still
                    # holds it); fall through to the next candidate.
                    raise RuntimeError("connection dropped immediately")
            except Exception as err:  # noqa: BLE001
                errors.append(f"{candidate_address}: {err}")
                continue
            address = candidate_address
            break
        if address is None:
            raise RuntimeError("no connectable proxy node: " + "; ".join(errors))
        LOGGER.info("connected to proxy node %s", address)
        self._last_good_proxy = address
        if not self.connected:
            # The link dropped again before the connect sequence finished;
            # its disconnect callback is ignored while the connect lock is
            # held, so without this check the caller would treat a dead
            # connection as success and never reconnect.
            raise RuntimeError("proxy connection dropped immediately after connecting")
        # The first paced send (entity initial reads) waits SEND_GAP_S from
        # here so nothing overlaps the connect-time proxy filter write.
        self._last_send_monotonic = asyncio.get_event_loop().time()
        self._notify_availability_changed()

    def _connect_candidates(self) -> list[str]:
        """Ordered BLE addresses to try: pinned node first, then visible nodes."""
        visible = [address for address, _rssi in self._visible_proxies()]
        if self._last_good_proxy and self._last_good_proxy in visible:
            visible.remove(self._last_good_proxy)
            visible.insert(0, self._last_good_proxy)
        candidates: list[str] = []
        if self._ble_address:
            candidates.append(self._ble_address)
        for address in visible:
            if address not in candidates:
                candidates.append(address)
        return candidates

    def _visible_proxies(self) -> list[tuple[str, int]]:
        """Return visible context node addresses sorted by RSSI (best first).

        A device is a candidate when it advertises this mesh's Network ID (the
        spec-compliant Mesh Proxy Service data, which does not depend on the
        advertised name) or when its advertised name matches a context node.
        """
        try:
            from homeassistant.components import bluetooth
        except ImportError:  # pragma: no cover
            return []
        node_names = [
            str(node.get("name", "")).strip().lower()
            for node in self.nodes()
            if node.get("name")
        ]
        network_id = getattr(getattr(self._device, "ctx", None), "network_id", None)
        if not node_names and not network_id:
            return []
        candidates: dict[str, int] = {}
        discovered: list[str] = []
        try:
            infos = tuple(bluetooth.async_discovered_service_info(self.hass, connectable=True))
        except Exception:  # noqa: BLE001
            return []
        for info in infos:
            advertisement = getattr(info, "advertisement", None)
            name = str(getattr(advertisement, "local_name", None) or getattr(info, "name", None) or "").strip().lower()
            discovered.append(name or str(getattr(info, "address", "?")))
            name_match = bool(name) and any(
                node_name == name or node_name in name for node_name in node_names
            )
            network_match = (
                network_id is not None and _advertises_network_id(info, network_id)
            )
            if not name_match and not network_match:
                continue
            rssi = int(getattr(advertisement, "rssi", -999) or -999)
            previous = candidates.get(info.address)
            if previous is None or rssi > previous:
                candidates[info.address] = rssi
        if not candidates:
            LOGGER.debug(
                "no matching proxy among %d discovered device(s): %s "
                "(context nodes: %s, network id: %s)",
                len(infos),
                ", ".join(discovered[:20]) or "-",
                ", ".join(node_names) or "-",
                network_id.hex() if network_id else "-",
            )
        return sorted(candidates.items(), key=lambda item: item[1], reverse=True)

    def _build_device(self) -> Device540:
        ctx = MeshContext()
        ctx.from_json(self._context_json)
        # Activate the first device node (not the provisioner itself) so the
        # config and model clients target a real device.
        own = ctx.own_address
        for node in ctx.nodes:
            if node.get("unicast_address") and node["unicast_address"] != own:
                ctx.activate_node(node["unicast_address"])
                break
        client = BleGattClient(
            disconnected_callback=self._on_disconnected,
            client_factory=_ha_client_factory(self.hass),
        )
        return Device540(ctx=ctx, client=client)

    async def async_shutdown(self) -> None:
        """Stop services, polling and the connection; persist the context."""
        self._shutting_down = True
        for remove in self._service_removes:
            remove()
        self._service_removes.clear()
        if self._poll_task is not None:
            self._poll_task.cancel()
            self._poll_task = None
        if self._reconnect_task is not None:
            self._reconnect_task.cancel()
            self._reconnect_task = None
        if self._device is not None:
            try:
                await self._async_disconnect_device()
            except Exception:  # noqa: BLE001
                LOGGER.debug("disconnect during shutdown failed", exc_info=True)
        await self.async_persist()
        self._availability_listeners.clear()

    async def _async_disconnect_device(self) -> None:
        """Disconnect deliberately: suppress the auto-reconnect loop."""
        self._suppress_reconnect = True
        try:
            if self._device is not None and self._device.is_connected():
                await self._device.disconnect()
        finally:
            self._suppress_reconnect = False

    # ------------------------------------------------------------------ #
    # Persistence
    # ------------------------------------------------------------------ #

    async def async_persist(self) -> None:
        """Write the mesh context (keys, nodes, tx_seq) to the Store."""
        if self._device is None:
            return
        async with self._persist_lock:
            context_json = self._device.ctx.to_json()
            await self._store.async_save({"context": context_json})

    # ------------------------------------------------------------------ #
    # Connection / availability
    # ------------------------------------------------------------------ #

    @property
    def device(self) -> Device540 | None:
        return self._device

    def _on_disconnected(self) -> None:
        # While a connect sequence is running, establish_connection retries
        # produce spurious/stale disconnect callbacks. A reconnect loop
        # started from one of those fights the in-flight connect and tears
        # down the fresh connection — so ignore them.
        if self._connect_lock.locked():
            LOGGER.debug("disconnect callback ignored, connect sequence in progress")
            return
        if self._manual_disconnect:
            LOGGER.debug("disconnect callback ignored, manual disconnect active")
            return
        LOGGER.warning("proxy connection lost, re-selecting the best visible node ...")
        # A connection that dies quickly counts as a failure so the reconnect
        # backoff grows and the device is not hammered by rapid reconnects.
        if self._connected_since is not None:
            stable_s = asyncio.get_event_loop().time() - self._connected_since
            if stable_s < 5.0:
                self._connect_failures += 1
            else:
                self._connect_failures = 0
        self._connected_since = None
        self._notify_availability_changed()
        if self._shutting_down or self._suppress_reconnect:
            return
        if self._reconnect_task is None or self._reconnect_task.done():
            self._reconnect_task = self._create_background_task(self._async_reconnect_loop(), "theben_device_540_reconnect")

    async def _async_reconnect_loop(self) -> None:
        """Reconnect with growing backoff; each attempt re-picks the best node."""
        while not self._shutting_down and not self._manual_disconnect:
            delay = min(2.0 ** min(self._connect_failures, 5), 30.0)
            LOGGER.info("reconnect in %.0f s (consecutive failures: %d)", delay, self._connect_failures)
            await asyncio.sleep(delay)
            if self.connected:
                # Recovered in the meantime (e.g. by another connect source).
                return
            try:
                await self._async_connect()
                if not self.connected:
                    raise RuntimeError("connection dropped immediately after reconnect")
                self._connected_since = asyncio.get_event_loop().time()
                await self._async_finish_connection_setup()
                await self.async_persist()
                return
            except Exception as err:  # noqa: BLE001
                self._connect_failures += 1
                LOGGER.warning("reconnect failed: %s", err)

    @property
    def connected(self) -> bool:
        return self._device is not None and self._device.is_connected()

    async def async_paced_send(self, command: Callable[[], Any]) -> None:
        """Send one mesh message, serialized with a minimum gap (SEND_GAP_S).

        All outgoing traffic (entity initial reads, polling, set commands)
        must go through this: parallel sends produce a burst that makes the
        firmware drop the connection.
        """
        async with self._send_lock:
            if not self.connected:
                raise RuntimeError("mesh proxy connection is not available")
            wait = self._last_send_monotonic + SEND_GAP_S - asyncio.get_event_loop().time()
            if wait > 0:
                await asyncio.sleep(wait)
            if not self.connected:
                raise RuntimeError("mesh proxy connection is not available")
            try:
                await command()
            finally:
                self._last_send_monotonic = asyncio.get_event_loop().time()

    def async_add_availability_listener(self, callback: Callable[[], None]) -> Callable[[], None]:
        self._availability_listeners.add(callback)

        def _remove() -> None:
            self._availability_listeners.discard(callback)

        return _remove

    def _notify_availability_changed(self) -> None:
        for callback in tuple(self._availability_listeners):
            try:
                callback()
            except Exception:  # noqa: BLE001
                LOGGER.exception("availability listener raised")

    # ------------------------------------------------------------------ #
    # Status push
    # ------------------------------------------------------------------ #

    def async_add_status_listener(self, address: int, callback: Callable[[str, int, int], None]) -> Callable[[], None]:
        """Receive (kind, value, remaining_time) updates from one element."""
        source_hex = f"{address:04x}"

        def _forward(status: dict) -> None:
            if status.get("src") != source_hex:
                return
            if "present_onoff" in status:
                callback(STATUS_LISTENER_KIND_ONOFF, int(status["present_onoff"]), status.get("remaining_time", 0))
            elif "present_level" in status:
                callback(STATUS_LISTENER_KIND_LEVEL, int(status["present_level"]), status.get("remaining_time", 0))

        self._device.add_status_listener(_forward)

        def _remove() -> None:
            self._device.remove_status_listener(_forward)

        return _remove

    def async_add_raw_status_listener(self, callback: Callable[[dict], None]) -> Callable[[], None]:
        """Receive every parsed status dict as-is (vendor parameters etc.)."""
        self._device.add_status_listener(callback)

        def _remove() -> None:
            self._device.remove_status_listener(callback)

        return _remove

    async def async_request_parameter(self, element_address: bytearray, param_id: int, timeout_s: float = 5.0) -> dict | None:
        """Read one device parameter and wait for its status response."""
        device = self._device
        if not self.connected:
            LOGGER.debug("parameter request skipped, proxy connection not established")
            return None
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        source_hex = element_address.hex()

        def _on_status(status: dict) -> None:
            if (
                status.get("param_id") == param_id
                and status.get("src") == source_hex
                and not future.done()
            ):
                future.set_result(status)

        device.add_status_listener(_on_status)
        try:
            await self.async_paced_send(
                lambda: device.device_parameters_get_at(element_address, param_id)
            )
            return await asyncio.wait_for(future, timeout=timeout_s)
        except asyncio.TimeoutError:
            LOGGER.debug("parameter 0x%02X request to 0x%s timed out", param_id, element_address.hex())
            return None
        finally:
            device.remove_status_listener(_on_status)

    # ------------------------------------------------------------------ #
    # Polling
    # ------------------------------------------------------------------ #

    async def _async_poll_loop(self) -> None:
        """Periodically request state from the imported elements."""
        while True:
            await asyncio.sleep(self._poll_interval)
            if not self.connected:
                LOGGER.debug("poll skipped, proxy connection not established")
                continue
            for element in self._elements:
                try:
                    await self._async_poll_element(element)
                    await self.async_persist()
                except Exception as err:  # noqa: BLE001 - a failed poll must not stop the loop
                    LOGGER.debug("state poll of 0x%04X failed: %s", element.get("address"), err)
            try:
                await self._async_poll_parameters()
            except Exception as err:  # noqa: BLE001
                LOGGER.debug("vendor parameter poll failed: %s", err)

    async def _async_poll_element(self, element: dict) -> None:
        address = element["address"]
        element_address = bytearray(address.to_bytes(2, "big"))
        if element.get("mode") in ("level", "lightness"):
            await self.async_paced_send(
                lambda: self._device.generic_level_get_at(element_address)
            )
        else:
            await self.async_paced_send(
                lambda: self._device.generic_onoff_get_at(element_address)
            )

    async def _async_poll_parameters(self) -> None:
        """Poll vendor parameters (error flag 0xFE, output current 0x13, min dim level 0x10)."""
        for node in self._device.ctx.nodes:
            element_address = self.vendor_element_address(node)
            if element_address is None:
                continue
            await self.async_paced_send(
                lambda addr=element_address: self._device.device_parameters_get_at(
                    addr, PARAM_ERROR_FLAG
                )
            )
            LOGGER.debug("vendor error flag poll sent to 0x%s", element_address.hex())
            await self.async_paced_send(
                lambda addr=element_address: self._device.device_parameters_get_at(
                    addr, PARAM_OUTPUT_CURRENT
                )
            )
            LOGGER.debug("vendor output current poll sent to 0x%s", element_address.hex())
            await self.async_paced_send(
                lambda addr=element_address: self._device.device_parameters_get_at(
                    addr, PARAM_MIN_DIM_LEVEL
                )
            )
            LOGGER.debug("vendor min dim level poll sent to 0x%s", element_address.hex())

    def vendor_element_address(self, node: dict) -> bytearray | None:
        """Return the element address carrying the vendor model for a node."""
        composition = node.get("composition_data")
        if composition is None and self._device.ctx.unicast_address == node.get("unicast_address"):
            composition = self._device.ctx.composition_data
        if composition is None or not node.get("unicast_address"):
            return None
        base = int.from_bytes(node["unicast_address"], "big")
        for index, element in enumerate(composition.get("elements", [])):
            for vendor in element.get("vendor_models", []):
                if vendor.get("cid") == GRAESSLIN_CID and vendor.get("model_id") == 0x0000:
                    return bytearray((base + index).to_bytes(2, "big"))
        return None

    def device_identifier_for(self, entry_id: str, unicast: bytearray) -> str:
        """Stable HA device identifier for one mesh node."""
        return f"{entry_id}_device540_node_{unicast.hex()}"

    def nodes(self) -> list[dict]:
        """All provisioned nodes of the mesh context."""
        return list(self._device.ctx.nodes) if self._device is not None else []

    # ------------------------------------------------------------------ #
    # Provision / configure
    # ------------------------------------------------------------------ #

    async def async_provision(self, ble_address: str) -> None:
        """Provision the unprovisioned device at ``ble_address`` and configure it."""
        device = self._device
        if self._reconnect_task is not None and not self._reconnect_task.done():
            self._reconnect_task.cancel()
            self._reconnect_task = None
        self._suppress_reconnect = True
        try:
            await device.connect(address=ble_address)
            next_addr = device.next_unicast_address()
            LOGGER.info("provisioning %s with unicast address 0x%s ...", ble_address, next_addr.hex())
            await device.provision(unicast_address=next_addr)

            deadline = asyncio.get_running_loop().time() + PROVISION_TIMEOUT
            while device.provisioner.state not in (ProvState.COMPLETE, ProvState.FAILED):
                if asyncio.get_running_loop().time() > deadline:
                    raise TimeoutError("provisioning did not complete in time")
                await asyncio.sleep(0.5)
            if device.provisioner.state == ProvState.FAILED:
                raise RuntimeError("provisioning failed")

            # After provisioning the node re-advertises with the proxy service.
            LOGGER.info("provisioning complete, reconnecting for configuration ...")
            await device.disconnect()
            await device.connect(address=ble_address)

            deadline = asyncio.get_running_loop().time() + BEACON_TIMEOUT
            while not device.mesh.is_beacon_verified():
                if asyncio.get_running_loop().time() > deadline:
                    raise TimeoutError("secure network beacon was not verified after provisioning")
                await asyncio.sleep(0.5)

            await self.async_configure()
        finally:
            self._suppress_reconnect = False

    async def async_configure(self) -> None:
        """Configure the active node (composition, appkey, relay, models)."""
        device = self._device
        if device.get_active_node() is None:
            raise RuntimeError("no active node, provision a device first")

        if not await device.config_composition_data_get():
            raise RuntimeError("no response to composition data request")

        status = await device.config_appkey_add()
        # 0x06 = Key Index Already Stored: the first attempt succeeded but its
        # status message was lost; the retry legitimately reports this.
        if status not in (0, 0x06):
            raise RuntimeError(f"appkey add failed with status 0x{status:02X}")

        if await device.config_relay_set() != 0:
            raise RuntimeError("relay set failed")

        models = [m for m in CONFIG_MODELS if find_model_address(device.ctx, m) is not None]
        for model_id in models:
            if await device.config_model_app_bind(model_id) != 0:
                raise RuntimeError(f"model app bind of 0x{model_id:04X} failed")
            if await device.config_model_publication_set(model_id) != 0:
                raise RuntimeError(f"model publication set of 0x{model_id:04X} failed")
            if await device.config_model_subscription_add(model_id) != 0:
                raise RuntimeError(f"model subscription add of 0x{model_id:04X} failed")
        await self.async_persist()
        LOGGER.info("node 0x%s configured", device.ctx.unicast_address.hex())

        # Elements and polling become available only after the first configure.
        discovered = self.elements_from_composition()
        if discovered:
            self._elements = discovered
            self.async_add_element_entities()
            if self._poll_interval > 0 and self._poll_task is None:
                self._poll_task = self._create_background_task(self._async_poll_loop(), "theben_device_540_poll")

    # ------------------------------------------------------------------ #
    # Entities (derived from composition data after configure)
    # ------------------------------------------------------------------ #

    def set_entity_adder(self, adder: Callable[[list[dict]], None]) -> None:
        """Register the callback that turns element dicts into HA entities."""
        self._entity_adder = adder
        known = self.elements_from_composition()
        if known:
            adder(known)

    def elements_from_composition(self) -> list[dict]:
        """Derive controllable elements from every node's composition data."""
        device = self._device
        if device is None:
            return []
        elements = []
        for node in device.ctx.nodes:
            composition = node.get("composition_data")
            if composition is None and device.ctx.unicast_address == node.get("unicast_address"):
                composition = device.ctx.composition_data
            if composition is None:
                continue
            base = int.from_bytes(node["unicast_address"], "big")
            node_name = node.get("name") or f"Node 0x{base:04X}"
            for index, element in enumerate(composition.get("elements", [])):
                models = list(element.get("sig_models", []))
                if 0x1300 in models:
                    mode = "lightness"
                elif 0x1002 in models:
                    mode = "level"
                elif 0x1000 in models:
                    mode = "onoff"
                else:
                    continue
                elements.append(
                    {
                        "address": base + index,
                        "name": f"{node_name} 0x{base + index:04X}",
                        "mode": mode,
                        "node": node_name,
                        "node_unicast": base,
                    }
                )
        return elements

    def async_add_element_entities(self) -> None:
        """Create HA entities for elements discovered during configuration."""
        elements = self.elements_from_composition()
        if elements and self._entity_adder is not None:
            self._entity_adder(elements)

    # ------------------------------------------------------------------ #
    # Services
    # ------------------------------------------------------------------ #

    def _register_services(self) -> None:
        if self._service_removes:
            # Already registered; re-registering would add duplicate removal
            # callbacks that then warn about unknown services on shutdown.
            return
        hass = self.hass

        async def handle_provision(call) -> None:
            address = str(call.data.get("address", "")).strip()
            if not address:
                LOGGER.error("device_540_provision called without an address")
                return
            try:
                await self.async_provision(address)
            except Exception as err:  # noqa: BLE001
                LOGGER.error("provisioning %s failed: %s", address, err)

        async def handle_configure(_call) -> None:
            try:
                await self.async_configure()
            except Exception as err:  # noqa: BLE001
                LOGGER.error("configuration failed: %s", err)

        async def handle_reconnect(_call) -> None:
            try:
                await self.async_reconnect()
            except Exception as err:  # noqa: BLE001
                LOGGER.error("reconnect failed: %s", err)

        async def handle_disconnect(_call) -> None:
            try:
                await self.async_disconnect()
            except Exception as err:  # noqa: BLE001
                LOGGER.error("disconnect failed: %s", err)

        hass.services.async_register(
            DOMAIN,
            "device_540_provision",
            handle_provision,
            schema=vol.Schema({vol.Required("address"): str}),
        )
        hass.services.async_register(DOMAIN, "device_540_configure", handle_configure)
        hass.services.async_register(DOMAIN, "device_540_reconnect", handle_reconnect)
        hass.services.async_register(DOMAIN, "device_540_disconnect", handle_disconnect)
        self._service_removes.append(
            lambda: hass.services.async_remove(DOMAIN, "device_540_provision")
        )
        self._service_removes.append(
            lambda: hass.services.async_remove(DOMAIN, "device_540_configure")
        )
        self._service_removes.append(
            lambda: hass.services.async_remove(DOMAIN, "device_540_reconnect")
        )
        self._service_removes.append(
            lambda: hass.services.async_remove(DOMAIN, "device_540_disconnect")
        )
