from __future__ import annotations
import logging
import asyncio
import inspect
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from bleak import BleakClient, BleakScanner
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

logger = logging.getLogger(__name__)

RxCallback = Callable[[str, bytearray], Any | Awaitable[Any]]

class BleGattClient:
    """Async BLE GATT client based on Bleak.

    This class uses asyncio only and does not create threads. It can be used
    from a Home Assistant custom integration.
    """

    MESH_PROVISIONING_SERVICE = '00001827-0000-1000-8000-00805f9b34fb'

    READ_GATT_CHAR = 'read_gatt_char'
    WRITE_GATT_CHAR = 'write_gatt_char'
    WRITE_GATT_CHAR_WITH_RESPONSE = 'write_gatt_char_with_response'


    def __init__(self, disconnected_callback: Callable[[], Any | Awaitable[Any]] | None = None,
                 client_factory: Callable[[BLEDevice | str, float, Callable], BleakClient] | None = None) -> None:
        """Create the GATT client.

        Args:
            disconnected_callback: Called when the peripheral disconnects.
            client_factory: Optional factory that creates the underlying
                BleakClient: ``factory(target, timeout, disconnected_callback)``,
                where ``target`` is a resolved BLEDevice or an address string.
                This is the injection point for alternative BleakClient
                implementations (e.g. Home Assistant's
                ``BleakClientWithServiceCache`` sharing the managed adapter).
        """
        self._client: BleakClient | None = None
        self._last_address: str | None = None
        self._last_name: str | None = None
        self._disconnected_callback = disconnected_callback
        self._client_factory = client_factory

        self._rx_callbacks: dict[str, RxCallback] = {}
        self._notification_characteristics: list[str] = []

        self._connect_lock = asyncio.Lock()
        self._operation_lock = asyncio.Lock()

    async def scan(self, timeout: float = 5.0, service_uuids: Sequence[str] | None = None) -> dict[str, dict[str, Any]]:
        """Scan for BLE devices.
        """

        devices = {}

        def detection_callback(device: BLEDevice, advertisement: AdvertisementData) -> None:
            manufacturer_data = advertisement.manufacturer_data
            manufacturer_id = next((k for k in manufacturer_data.keys()), None)
            if manufacturer_id is not None:
                adv_data = manufacturer_data[manufacturer_id].hex(' ')
            else:
                adv_data = None
            try:
                mesh_provisioning_data = advertisement.service_data[self.MESH_PROVISIONING_SERVICE].hex()
                device_uuid = mesh_provisioning_data[0:32]
                oob_info = mesh_provisioning_data[32:]
            except KeyError:
                device_uuid = None
                oob_info = None
            devices[device.address] = {'rssi': advertisement.rssi,
                                       'address': device.address,
                                       'name': device.name,
                                       'local_name': advertisement.local_name,
                                       'manufacturer_id': manufacturer_id,
                                       'data': adv_data,
                                       'device_uuid': device_uuid,
                                       'oob_info': oob_info}

        scanner = BleakScanner(detection_callback=detection_callback, service_uuids=list(service_uuids) if service_uuids else None)

        await scanner.start()
        try:
            await asyncio.sleep(timeout)
        finally:
            await scanner.stop()

        logger.info(f"found {len(devices)} devices")

        return devices

    async def connect(self, address: str, timeout: float = 10.0) -> None:
        """Connect to a BLE address."""

        async with self._connect_lock:
            if self.is_connected and self._last_address == address:
                return

            if self.is_connected:
                await self.disconnect()

            # On some platforms, passing a BLEDevice is preferable to passing
            # an address. Resolve it first when possible.
            device = await BleakScanner.find_device_by_address(
                address,
                timeout=timeout
            )

            target: BLEDevice | str = device if device is not None else address

            factory = self._client_factory or self._default_client_factory
            client = None
            try:
                client = factory(target, timeout, self._handle_disconnect)
                if inspect.isawaitable(client):
                    # Async factories (e.g. bleak_retry_connector.establish_connection
                    # in Home Assistant) return the already-connected client.
                    client = await client
                if not client.is_connected:
                    await client.connect()
            except Exception:
                # A factory may fail after the physical link was established;
                # dispose the half-set-up client so no stale GATT link keeps
                # occupying the peripheral's single connection slot.
                if client is not None:
                    try:
                        await client.disconnect()
                    except Exception:
                        logger.debug("disposing of failed client failed", exc_info=True)
                raise

            self._client = client
            self._last_address = client.address
            self._last_name = client.name

            # The BlueZ backend only reports the real ATT MTU after it was
            # acquired once; otherwise ``mtu_size`` warns and falls back to 23.
            await self._acquire_mtu()

            logger.info(f"connected to {client.address} {client.name}")

            return True

    def set_client_factory(self, client_factory) -> None:
        """Replace the BleakClient factory (takes effect on the next connect)."""
        self._client_factory = client_factory

    @property
    def _default_client_factory(self):
        def factory(target, timeout, disconnected_callback) -> BleakClient:
            return BleakClient(target, disconnected_callback=disconnected_callback, timeout=timeout)
        return factory

    def last_address(self) -> str | None:
        """Return the most recently connected BLE address (even after disconnect)."""
        return self._last_address

    async def disconnect(self) -> None:
        """Disconnect and clear active notification subscriptions."""

        client = self._client
        self._client = None
        self._notification_characteristics.clear()

        if client is not None and client.is_connected:
            await client.disconnect()
            logger.info(f"disconnected from {self._last_address}")

    async def clear_service_cache(self) -> None:
        """Clear the platform's cached GATT services for this device.

        Home Assistant and BlueZ cache discovered services per address; a
        stale entry hides characteristics until the Bluetooth stack is
        restarted. Clearing it lets the next connect re-discover them.
        """
        client = self._client
        clear = getattr(client, "clear_cache", None) if client is not None else None
        if clear is None:
            backend = getattr(client, "_backend", None) if client is not None else None
            clear = getattr(backend, "clear_cache", None) if backend is not None else None
        if clear is None:
            return
        try:
            await clear()
        except Exception:  # noqa: BLE001 - cache clearing is best effort
            logger.debug("could not clear the GATT service cache", exc_info=True)

    async def reconnect(self, *, timeout: float = 10.0) -> None:
        """Disconnect and reconnect to the last connected address."""

        if self._last_address is None:
            raise RuntimeError("No previous BLE address is available")

        address = self._last_address
        await self.disconnect()
        return await self.connect(address, timeout=timeout)

    def get_mtu_size(self) -> int:
        """Return the negotiated ATT MTU.

        Must be called after connecting. Bleak reports the ATT MTU, not
        necessarily the maximum application payload size.
        """

        client = self._require_client()
        backend = getattr(client, "_backend", client)
        # The BlueZ backend warns and returns 23 when the MTU was never
        # acquired; report the same default without triggering the warning.
        if hasattr(backend, "_mtu_size"):
            mtu = backend._mtu_size
            return 23 if mtu is None else mtu
        return client.mtu_size

    async def _acquire_mtu(self) -> None:
        """Negotiate the ATT MTU right after connecting.

        The BlueZ backend only reports the real MTU after ``_acquire_mtu`` was
        called once; reading ``mtu_size`` before that warns and returns the
        default 23. That method lives on the platform backend (``_backend`` on
        bleak's public ``BleakClient`` wrapper), so look there. A failure here
        must never abort the connection.
        """
        client = self._client
        backend = getattr(client, "_backend", client)
        acquire = getattr(backend, "_acquire_mtu", None)
        if acquire is None:
            return
        try:
            await acquire()
        except Exception:  # noqa: BLE001 - MTU acquisition is best effort
            logger.debug("could not acquire the ATT MTU", exc_info=True)

    def get_services(self) -> list[dict[str, Any]]:
        """Return all discovered GATT services and their characteristics."""

        client = self._require_client()
        result: list[dict[str, Any]] = []

        for service in client.services:
            characteristics = []

            for characteristic in service.characteristics:
                descriptors = [
                    {
                        "handle": descriptor.handle,
                        "uuid": descriptor.uuid,
                    }
                    for descriptor in characteristic.descriptors
                ]

                characteristics.append(
                    {
                        "handle": characteristic.handle,
                        "uuid": characteristic.uuid,
                        "description": characteristic.description,
                        "properties": list(characteristic.properties),
                        "descriptors": descriptors,
                    }
                )

            result.append(
                {
                    "handle": service.handle,
                    "uuid": service.uuid,
                    "description": service.description,
                    "characteristics": characteristics,
                }
            )

        return result

    async def send_message(self, 
                           read_write: str,
                           uuid: str,
                           data: bytearray | None = None ) -> bytearray | None:
        """Read or write a GATT characteristic.

        Args:
            read_write:
                READ_GATT_CHAR
                WRITE_GATT_CHAR
                WRITE_GATT_CHAR_WITH_RESPONSE
            characteristic: Characteristic UUID, handle, or Bleak characteristic.
            data: Bytes to write. Not required for READ.

        Returns:
            For READ, the characteristic value.
            For writes, None.
        """

        client = self._require_client()

        if read_write == self.READ_GATT_CHAR:
            if data is not None:
                raise ValueError("message must be omitted when mode is READ")

            async with self._operation_lock:
                logger.info(f">> {uuid}:")
                res = bytearray(await client.read_gatt_char(uuid))
                logger.info(f"<< {uuid}: {res.hex(' ')}")
                return res

        if data is None:
            raise ValueError("message is required for write operations")

        response = read_write == self.WRITE_GATT_CHAR_WITH_RESPONSE

        async with self._operation_lock:
            await client.write_gatt_char(uuid, bytes(data), response=response)
            logger.info(f">> {uuid}: {data.hex(' ')}")

        return None

    async def register_rx_callback(self, uuid: str, callback: RxCallback) -> None:
        """Subscribe to notifications and register a receive callback.

        The callback receives:

            callback(characteristic_uuid, data)

        Both normal and async callbacks are supported. Async callbacks are
        scheduled on the current event loop and do not create threads.
        """

        client = self._require_client()

        self._rx_callbacks[uuid.lower()] = callback

        if uuid.lower() not in self._notification_characteristics:
            try:
                await client.start_notify(uuid, self._notification_handler)
                self._notification_characteristics.append(uuid)
                logger.info(f"registered notification on {uuid}")
            except Exception:
                logger.debug(f"could not start notification on uuid {uuid}", exc_info=True)
                raise

    async def unregister_rx_callback(self, uuid: str) -> None:
        """Stop notifications for a characteristic and remove its callback."""

        client = self._require_client()

        self._rx_callbacks.pop(uuid, None)

        if uuid in self._notification_characteristics:
            await client.stop_notify(uuid)
            self._notification_characteristics.remove(uuid)

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    @property
    def address(self) -> str | None:
        return self._last_address

    @property
    def name(self) -> str | None:
        return self._last_name

    def _require_client(self) -> BleakClient:
        if self._client is None or not self._client.is_connected:
            raise RuntimeError("BLE client is not connected")
        return self._client

    def _notification_handler(self, characteristic: BleakGATTCharacteristic , data: bytearray) -> None:
        """Bleak notification callback.

        Bleak calls this synchronously. Async user callbacks are explicitly
        scheduled on the existing asyncio event loop.
        """

        uuid = characteristic.uuid.lower()
        callback = self._rx_callbacks.get(uuid)

        if callback is None:
            return

        result = callback(characteristic.uuid, bytearray(data))
        logger.info(f"<< {uuid}: {data.hex(' ')}")
        if inspect.isawaitable(result):
            task = asyncio.create_task(result)
            task.add_done_callback(self._consume_callback_exception)

    def _handle_disconnect(self, _client: BleakClient) -> None:
        """Called by Bleak when the peripheral disconnects."""

        # Ignore callbacks from stale clients (previous connect attempts):
        # only the current client's disconnect may clear the state. A late
        # callback of a discarded client would otherwise tear down the state
        # of the healthy current connection and trigger bogus reconnects.
        if self._client is not None and _client is not self._client:
            logger.debug("ignoring disconnect of a superseded client")
            return

        self._client = None
        self._notification_characteristics.clear()

        if self._disconnected_callback is None:
            return

        result = self._disconnected_callback()

        if inspect.isawaitable(result):
            task = asyncio.create_task(result)
            task.add_done_callback(self._consume_callback_exception)

    @staticmethod
    def _consume_callback_exception(task: asyncio.Task[Any]) -> None:
        """Prevent unhandled-task warnings for asynchronous callbacks."""

        try:
            task.result()
        except asyncio.CancelledError:
            pass
        except Exception:
            # A real integration should log this with its integration logger.
            pass
