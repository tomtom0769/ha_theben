"""Manual reconnect/disconnect buttons for the device_540 mesh proxy."""
from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.helpers.device_registry import DeviceInfo

from ..const import DEVICE_540_COORDINATOR, DOMAIN


class _Device540ActionButton(ButtonEntity):
    """Base for a momentary action operating on the mesh proxy connection."""

    _attr_should_poll = False
    _attr_has_entity_name = True

    def __init__(self, coordinator, entry: Any, key: str, name: str) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_device540_{key}"
        self._attr_name = name
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_device540_proxy")},
            name=getattr(entry, "title", None) or "540 Series",
            manufacturer="Theben",
            model="DIMAX 540",
        )


class Device540ReconnectButton(_Device540ActionButton):
    """Start the mesh proxy reconnect loop."""

    def __init__(self, coordinator, entry: Any) -> None:
        super().__init__(coordinator, entry, "reconnect", "Reconnect")

    async def async_press(self) -> None:
        await self._coordinator.async_reconnect()


class Device540DisconnectButton(_Device540ActionButton):
    """Disconnect the mesh proxy until reconnect is pressed."""

    def __init__(self, coordinator, entry: Any) -> None:
        super().__init__(coordinator, entry, "disconnect", "Disconnect")

    async def async_press(self) -> None:
        await self._coordinator.async_disconnect()


async def async_setup_entry(hass: Any, entry: Any, async_add_entities: Any) -> None:
    """Set up the proxy reconnect/disconnect buttons."""
    coordinator = hass.data[DOMAIN][entry.entry_id][DEVICE_540_COORDINATOR]
    async_add_entities(
        [
            Device540ReconnectButton(coordinator, entry),
            Device540DisconnectButton(coordinator, entry),
        ]
    )
