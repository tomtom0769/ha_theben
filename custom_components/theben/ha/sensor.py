"""Sensor platform for configured LUXORliving status functions."""

from __future__ import annotations

from typing import Any

from ..const import DOMAIN, RUNTIME_DATA
from .entities import KnxWatchAddress, LXEntity

try:
    from homeassistant.components.sensor import SensorEntity
except ImportError:  # pragma: no cover - fallback for unit tests
    class SensorEntity:  # type: ignore[override]
        pass


class LXSensorEntity(LXEntity, SensorEntity):
    """A configured numeric status value from a LUXORliving project."""

    def __init__(self, runtime_data: Any, model: Any) -> None:
        super().__init__(runtime_data, model.name, model.unique_id or model.address or model.name)
        self._model = model
        self._native_value: float | None = None
        self._attr_native_unit_of_measurement = model.unit
        self._attr_device_class = model.device_class

    @property
    def native_value(self) -> float | None:
        return self._native_value

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"knx_address": self._model.address, "knx_value_type": self._model.value_type}

    def _watch_addresses(self) -> tuple[KnxWatchAddress, ...]:
        return (KnxWatchAddress(self._model.address, self._model.value_type),)

    def _handle_knx_value(self, destination: str, value: Any) -> bool:
        if destination != self._model.address or value is None:
            return False
        native_value = float(value)
        changed = native_value != self._native_value
        self._native_value = native_value
        return changed


async def async_setup_entry(hass: Any, entry: Any, async_add_entities: Any) -> None:
    """Set up configured numeric status entities from a config entry."""
    runtime_data = hass.data[DOMAIN][entry.entry_id][RUNTIME_DATA]
    entities = [LXSensorEntity(runtime_data, item) for item in runtime_data.project.sensors]
    if entities:
        async_add_entities(entities)
