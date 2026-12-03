"""Connector-local KNX transport contract."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from ..datapoint_transport import DatapointTransport


class KNXConnectionState(str, Enum):
    """Observable state of a connector-local KNXnet/IP transport."""

    CONNECTED = "connected"
    DISCONNECTED = "disconnected"


class KNXInterfaceError(RuntimeError):
    """Base error raised by a connector-local KNX interface."""


class KNXConnectionError(KNXInterfaceError):
    """Raised when KNXnet/IP connectivity cannot be established."""


class KNXConversionError(KNXInterfaceError):
    """Raised when a LUXORliving value cannot be encoded as its KNX DPT."""


@dataclass(frozen=True)
class KNXInterfaceConfig:
    """KNXnet/IP tunneling settings for one LUXORliving connector."""

    host: str
    port: int = 3671
    local_ip: str | None = None
    route_back: bool = False
    rate_limit: int = 20
    secure_user_id: int | None = None
    secure_user_password: str | None = None
    secure_device_authentication_password: str | None = None
    secure_keyring_path: str | None = None
    secure_keyring_password: str | None = None

    @property
    def secure(self) -> bool:
        """Return whether this connection uses KNX IP Secure tunneling."""
        return self.secure_user_id is not None or self.secure_keyring_path is not None


KNXValueCallback = Callable[[str, Any], None]
KNXConnectionCallback = Callable[[KNXConnectionState], None]


class IKNXInterface(DatapointTransport):
    """Transport API used by LUXORliving entities.

    Implementations own one KNXnet/IP connection and never route telegrams
    through Home Assistant's process-wide KNX integration.
    """

    @property
    @abstractmethod
    def connected(self) -> bool:
        """Return whether the underlying KNXnet/IP tunnel is connected."""

    @abstractmethod
    async def async_start(self) -> None:
        """Start the interface and establish its KNXnet/IP tunnel."""

    @abstractmethod
    async def async_stop(self) -> None:
        """Stop the interface and release its KNXnet/IP tunnel."""

    @abstractmethod
    async def async_write(self, address: str, value: Any, value_type: str) -> None:
        """Write a DPT-encoded group value to this connector's KNX bus."""

    @abstractmethod
    async def async_read(self, address: str) -> None:
        """Request the current value of a group address."""

    @abstractmethod
    def async_subscribe(
        self, address: str, value_type: str, callback: KNXValueCallback
    ) -> Callable[[], None]:
        """Subscribe to decoded group-value writes and responses for an address."""

    @abstractmethod
    def async_add_connection_listener(
        self, callback: KNXConnectionCallback
    ) -> Callable[[], None]:
        """Subscribe to KNXnet/IP connection-state changes."""
