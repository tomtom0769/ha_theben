"""Home Assistant number platform entrypoint."""

from __future__ import annotations

from typing import Any

from .const import CONNECTOR_BLUETOOTH_MESH, CONF_CONNECTOR_TYPE, CONF_MESH_STACK, MESH_STACK_DEVICE_540, DOMAIN, DEVICE_540_COORDINATOR


async def async_setup_entry(hass: Any, entry: Any, async_add_entities: Any) -> None:
    """Dispatch the number platform per connector type."""
    data = getattr(entry, "data", {}) or {}
    if data.get(CONF_CONNECTOR_TYPE) == CONNECTOR_BLUETOOTH_MESH and data.get(CONF_MESH_STACK) == MESH_STACK_DEVICE_540:
        if DEVICE_540_COORDINATOR in hass.data.get(DOMAIN, {}).get(entry.entry_id, {}):
            from .device_540.number import async_setup_entry as async_setup_device_540
            await async_setup_device_540(hass, entry, async_add_entities)
        return
    # No number entities for other connector types.
    return

__all__ = ["async_setup_entry"]
