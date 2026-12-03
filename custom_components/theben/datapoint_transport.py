"""Transport contract shared by KNX and SMARTstart entities."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any


DatapointValueCallback = Callable[[str, Any], None]


class DatapointTransport(ABC):
    """Addressed value transport used by LUXORliving entities."""

    @abstractmethod
    async def async_write(self, address: str, value: Any, value_type: str) -> None:
        """Write a supported value."""

    @abstractmethod
    async def async_read(self, address: str) -> None:
        """Request or refresh an address value."""

    @abstractmethod
    def async_subscribe(self, address: str, value_type: str, callback: DatapointValueCallback) -> Callable[[], None]:
        """Subscribe to updates for an address."""
