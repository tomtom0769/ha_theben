"""Climate platform for the LuxorLiving integration."""

from __future__ import annotations

from typing import Any

from ..const import DOMAIN, RUNTIME_DATA
from .entities import KnxWatchAddress, LXEntity

try:
    from homeassistant.components.climate import ClimateEntity
    from homeassistant.components.climate.const import ClimateEntityFeature, HVACAction, HVACMode
    from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
except ImportError:  # pragma: no cover - fallback for unit tests
    ATTR_TEMPERATURE = "temperature"

    class UnitOfTemperature:  # type: ignore[override]
        CELSIUS = "C"

    class HVACMode:  # type: ignore[override]
        HEAT = "heat"

    class HVACAction:  # type: ignore[override]
        HEATING = "heating"
        IDLE = "idle"

    class ClimateEntityFeature:  # type: ignore[override]
        TARGET_TEMPERATURE = 1

    class ClimateEntity:  # type: ignore[override]
        pass


class LXClimateEntity(LXEntity, ClimateEntity):
    """LUXORliving climate entity backed by KNX telegrams."""

    def __init__(self, runtime_data: Any, model: Any) -> None:
        super().__init__(
            runtime_data,
            model.name,
            model.unique_id or model.target_temperature_state_address or model.target_temperature_address or model.name,
        )
        self._model = model
        self._current_temperature: float | None = None
        self._target_temperature: float | None = None
        self._valve_percent: float | None = None
        self._attr_supported_features = ClimateEntityFeature.TARGET_TEMPERATURE

    @property
    def native_temperature_unit(self) -> str:
        return UnitOfTemperature.CELSIUS

    @property
    def native_current_temperature(self) -> float | None:
        return self._current_temperature

    @property
    def native_target_temperature(self) -> float | None:
        return self._target_temperature

    @property
    def target_temperature_step(self) -> float:
        return 0.5

    @property
    def hvac_mode(self) -> str:
        return HVACMode.HEAT

    @property
    def hvac_modes(self) -> list[str]:
        return [HVACMode.HEAT]

    @property
    def hvac_action(self) -> str | None:
        if self._valve_percent is None:
            return None
        return HVACAction.HEATING if self._valve_percent > 0 else HVACAction.IDLE

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "knx_temperature_address": self._model.temperature_address,
            "knx_target_temperature_address": self._model.target_temperature_address,
            "knx_target_temperature_state_address": self._model.target_temperature_state_address,
            "knx_valve_position_address": self._model.valve_position_state_address,
            "heating_valve_position_percent": self._valve_percent,
        }

    def _watch_addresses(self) -> tuple[KnxWatchAddress, ...]:
        watches: list[KnxWatchAddress] = []
        if self._model.temperature_address:
            watches.append(KnxWatchAddress(self._model.temperature_address, "temperature"))

        target_state_address = self._model.target_temperature_state_address or self._model.target_temperature_address
        if target_state_address:
            watches.append(KnxWatchAddress(target_state_address, "temperature"))

        if self._model.valve_position_state_address:
            watches.append(KnxWatchAddress(self._model.valve_position_state_address, "percent"))

        return tuple(watches)

    def _handle_knx_value(self, destination: str, value: Any) -> bool:
        if value is None:
            return False
        if destination == self._model.temperature_address:
            current = float(value)
            changed = current != self._current_temperature
            self._current_temperature = current
            return changed

        if destination in {
            self._model.target_temperature_address,
            self._model.target_temperature_state_address,
        }:
            target = float(value)
            changed = target != self._target_temperature
            self._target_temperature = target
            return changed

        if destination == self._model.valve_position_state_address:
            valve_percent = float(value)
            changed = valve_percent != self._valve_percent
            self._valve_percent = valve_percent
            return changed

        return False

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if ATTR_TEMPERATURE not in kwargs:
            return
        target = float(kwargs[ATTR_TEMPERATURE])
        await self._async_send_knx(self._model.target_temperature_address, target, "temperature")
        if not self._model.target_temperature_state_address:
            self._target_temperature = target
            self.async_write_ha_state()


async def async_setup_entry(hass: Any, entry: Any, async_add_entities: Any) -> None:
    """Set up LuxorLiving climate entities from a config entry."""
    runtime_data = hass.data[DOMAIN][entry.entry_id][RUNTIME_DATA]
    entities = [LXClimateEntity(runtime_data, item) for item in runtime_data.project.climates]
    async_add_entities(entities)
