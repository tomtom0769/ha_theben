"""Button platform for project-level LUXORliving commands."""

from __future__ import annotations

from typing import Any

from ..const import DOMAIN, RUNTIME_DATA
from .entities import LXEntity

try:
    from homeassistant.components.button import ButtonEntity
except ImportError:  # pragma: no cover - fallback for unit tests
    class ButtonEntity:  # type: ignore[override]
        pass


class LXButtonEntity(LXEntity, ButtonEntity):
    """A momentary LUXORliving command backed by a KNX group address."""

    def __init__(self, runtime_data: Any, model: Any) -> None:
        super().__init__(runtime_data, model.name, model.unique_id or model.address or model.name)
        self._model = model

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"knx_address": self._model.address}

    async def async_press(self) -> None:
        await self._async_send_knx(self._model.address, self._model.payload, self._model.value_type)


async def async_setup_entry(hass: Any, entry: Any, async_add_entities: Any) -> None:
    """Set up project-level LUXORliving command buttons."""
    runtime_data = hass.data[DOMAIN][entry.entry_id][RUNTIME_DATA]
    entities = [LXButtonEntity(runtime_data, item) for item in runtime_data.project.buttons]
    if entities:
        async_add_entities(entities)
