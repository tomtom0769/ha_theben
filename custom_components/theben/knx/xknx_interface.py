"""xknx-backed KNXnet/IP tunneling interface."""

from __future__ import annotations

from collections.abc import Callable
import logging
from typing import Any

from xknx import XKNX
from xknx.core import XknxConnectionState
from xknx.dpt import DPTBase
from xknx.exceptions import ConversionError, XKNXException
from xknx.io import ConnectionConfig, ConnectionType, SecureConfig
from xknx.telegram import Telegram
from xknx.telegram.address import parse_device_group_address
from xknx.telegram.apci import GroupValueRead, GroupValueResponse, GroupValueWrite

from .interface import (
    IKNXInterface,
    KNXConnectionCallback,
    KNXConnectionError,
    KNXConnectionState,
    KNXConversionError,
    KNXInterfaceConfig,
    KNXInterfaceError,
    KNXValueCallback,
)

LOGGER = logging.getLogger(__name__)

_VALUE_TYPES = {
    "binary": "1.001",
    "percent": "5.001",
    "temperature": "9.001",
    "illuminance": "9.004",
    # 9.005 is used because xknx has no 9.017 transcoder; both share the same
    # 2-byte-float encoding. The Meteodata transmits wind speed in km/h even
    # though 9.005 nominally means m/s - entities declare km/h natively.
    "wind_speed": "9.005",
    "humidity": "9.007",
    "ppm": "9.008",
    "rgb": "232.600",
    "rgbw": "251.600",
}


class KNXInterface(IKNXInterface):
    """One isolated xknx tunneling connection per config entry."""

    def __init__(self, config: KNXInterfaceConfig) -> None:
        self._config = config
        secure_config = None
        connection_type = ConnectionType.TUNNELING
        if config.secure:
            connection_type = ConnectionType.TUNNELING_TCP_SECURE
            secure_config = SecureConfig(
                user_id=config.secure_user_id,
                user_password=config.secure_user_password,
                device_authentication_password=config.secure_device_authentication_password,
                knxkeys_file_path=config.secure_keyring_path,
                knxkeys_password=config.secure_keyring_password,
            )
        self._uses_keyring = config.secure_keyring_path is not None
        self._xknx = XKNX(
            connection_config=ConnectionConfig(
                connection_type=connection_type,
                gateway_ip=config.host,
                gateway_port=config.port,
                local_ip=config.local_ip,
                route_back=config.route_back,
                auto_reconnect=True,
                threaded=True,
                secure_config=secure_config,
            ),
            rate_limit=config.rate_limit,
        )
        self._connected = False
        self._started = False
        self._callbacks: dict[str, list[KNXValueCallback]] = {}
        self._transcoders: dict[str, type[DPTBase]] = {}
        self._connection_callbacks: list[KNXConnectionCallback] = []
        self._telegram_callback = self._xknx.telegram_queue.register_telegram_received_cb(
            self._telegram_received
        )
        self._xknx.connection_manager.register_connection_state_changed_cb(
            self._connection_state_changed
        )

    @property
    def connected(self) -> bool:
        """Return current xknx connection state."""
        return self._connected

    async def async_start(self) -> None:
        """Start xknx and its auto-reconnecting UDP tunnel."""
        if self._started:
            return
        try:
            await self._xknx.start()
            if self._uses_keyring:
                # xknx 3.20 has no durable Data Secure sequence-state API. Do
                # not encrypt group telegrams with crash-unsafe counters.
                self._xknx.cemi_handler.data_secure = None
        except XKNXException as err:
            raise KNXConnectionError("unable to start KNXnet/IP tunnel") from err
        self._started = True

    async def async_stop(self) -> None:
        """Stop xknx and release the connector's tunneling slot."""
        if not self._started:
            return
        await self._xknx.stop()
        self._started = False
        self._set_connection_state(False)

    async def async_write(self, address: str, value: Any, value_type: str) -> None:
        """Encode and enqueue a group-value write."""
        transcoder = self._transcoder(value_type)
        try:
            payload = transcoder.to_knx(value)
            telegram = Telegram(
                destination_address=parse_device_group_address(address),
                payload=GroupValueWrite(payload),
                source_address=self._xknx.current_address,
            )
            await self._xknx.telegrams.put(telegram)
        except (ConversionError, ValueError) as err:
            raise KNXConversionError(f"invalid {value_type} value for {address}") from err
        except XKNXException as err:
            raise KNXInterfaceError(f"unable to write KNX address {address}") from err

    async def async_read(self, address: str) -> None:
        """Enqueue a group-value read without waiting for a response."""
        try:
            await self._xknx.telegrams.put(
                Telegram(
                    destination_address=parse_device_group_address(address),
                    payload=GroupValueRead(),
                    source_address=self._xknx.current_address,
                )
            )
        except (ValueError, XKNXException) as err:
            raise KNXInterfaceError(f"unable to read KNX address {address}") from err

    def async_subscribe(
        self, address: str, value_type: str, callback: KNXValueCallback
    ) -> Callable[[], None]:
        """Register a callback and enforce one DPT per group address."""
        transcoder = self._transcoder(value_type)
        current = self._transcoders.get(address)
        if current is not None and current is not transcoder:
            raise KNXInterfaceError(f"conflicting DPT registrations for {address}")
        self._transcoders[address] = transcoder
        self._callbacks.setdefault(address, []).append(callback)

        def _remove() -> None:
            callbacks = self._callbacks.get(address, [])
            if callback in callbacks:
                callbacks.remove(callback)
            if not callbacks:
                self._callbacks.pop(address, None)
                self._transcoders.pop(address, None)

        return _remove

    def async_add_connection_listener(
        self, callback: KNXConnectionCallback
    ) -> Callable[[], None]:
        """Register one connection-state listener."""
        self._connection_callbacks.append(callback)

        def _remove() -> None:
            if callback in self._connection_callbacks:
                self._connection_callbacks.remove(callback)

        return _remove

    def _transcoder(self, value_type: str) -> type[DPTBase]:
        dpt = _VALUE_TYPES.get(value_type, value_type)
        transcoder = DPTBase.parse_transcoder(dpt)
        if transcoder is None:
            raise KNXConversionError(f"unsupported KNX value type: {value_type}")
        return transcoder

    def _connection_state_changed(self, state: XknxConnectionState) -> None:
        self._set_connection_state(state is XknxConnectionState.CONNECTED)

    def _set_connection_state(self, connected: bool) -> None:
        if connected == self._connected:
            return
        self._connected = connected
        state = KNXConnectionState.CONNECTED if connected else KNXConnectionState.DISCONNECTED
        for callback in list(self._connection_callbacks):
            callback(state)

    def _telegram_received(self, telegram: Telegram) -> None:
        if not isinstance(telegram.payload, (GroupValueWrite, GroupValueResponse)):
            return
        address = str(telegram.destination_address)
        transcoder = self._transcoders.get(address)
        if transcoder is None or telegram.payload.value is None:
            return
        try:
            value = transcoder.from_knx(telegram.payload.value)
        except (ConversionError, XKNXException) as err:
            LOGGER.warning("Unable to decode KNX telegram for %s: %s", address, type(err).__name__)
            return
        LOGGER.debug(
            "KNX telegram %s raw=%s decoded=%s (%s)",
            address,
            telegram.payload.value,
            value,
            type(transcoder).__name__,
        )
        for callback in list(self._callbacks.get(address, ())):
            callback(address, value)
