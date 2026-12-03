"""Common interface contract for LUXORliving system interfaces."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


class LXInterfaceError(RuntimeError):
    """Base error raised by a LUXORliving system interface."""


class LXInterfaceConfigurationError(LXInterfaceError, ValueError):
    """Raised when interface connection configuration is missing or invalid."""


class LXInterfaceAuthenticationError(LXInterfaceError):
    """Raised when an interface rejects authentication or authorization."""


@dataclass(frozen=True)
class LXInterfaceTunnelStatus:
    """Authenticated tunnelling state exposed by an LX interface."""

    enabled: bool


class LXInterface(ABC):
    """Contract implemented by concrete LUXORliving interface protocols."""

    @abstractmethod
    def check_reachable(self) -> None:
        """Verify that the interface HTTP(S) endpoint can be contacted."""

    @abstractmethod
    def check_connection(self) -> None:
        """Verify target reachability and configured credentials."""

    @abstractmethod
    def get_tunnel_status(self) -> LXInterfaceTunnelStatus:
        """Return the authenticated-tunnelling state."""

    @abstractmethod
    def set_tunnel_enabled(self, enabled: bool) -> LXInterfaceTunnelStatus:
        """Enable or disable authenticated tunnelling and return the result."""
