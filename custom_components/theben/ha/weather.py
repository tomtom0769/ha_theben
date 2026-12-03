"""Weather platform for the LuxorLiving integration."""

from __future__ import annotations

from typing import Any

from ..const import DOMAIN, RUNTIME_DATA
from .entities import KnxWatchAddress, LXEntity, knx_binary_value

try:
    from homeassistant.components.weather import WeatherEntity
    from homeassistant.const import UnitOfSpeed, UnitOfTemperature
except ImportError:  # pragma: no cover - fallback for unit tests
    class WeatherEntity:  # type: ignore[override]
        pass

    class UnitOfSpeed:  # type: ignore[override]
        METERS_PER_SECOND = "m/s"
        KILOMETERS_PER_HOUR = "km/h"

    class UnitOfTemperature:  # type: ignore[override]
        CELSIUS = "C"


class LXWeatherEntity(LXEntity, WeatherEntity):
    """LUXORliving weather entity backed by KNX telegrams."""

    def __init__(self, runtime_data: Any, model: Any) -> None:
        super().__init__(
            runtime_data,
            model.name,
            model.unique_id or model.address_temperature or model.address_wind_speed or model.name,
        )
        self._model = model
        self._temperature: float | None = None
        self._wind_speed: float | None = None
        self._rain_alarm = False
        self._brightness_front: float | None = None
        self._brightness_right: float | None = None
        self._brightness_left: float | None = None

    @property
    def native_temperature_unit(self) -> str:
        return UnitOfTemperature.CELSIUS

    @property
    def native_wind_speed_unit(self) -> str:
        # The Meteodata transmits wind speed in km/h on the KNX bus (verified
        # against telegrams), although DPT 9.005 nominally means m/s.
        return UnitOfSpeed.KILOMETERS_PER_HOUR

    @property
    def native_temperature(self) -> float | None:
        return self._temperature

    @property
    def native_wind_speed(self) -> float | None:
        return self._wind_speed

    @property
    def condition(self) -> str | None:
        if self._rain_alarm:
            return "pouring"
        if self._wind_speed is not None and self._wind_speed >= 36:
            return "windy"
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "knx_temperature_address": self._model.address_temperature,
            "knx_brightness_front_address": self._model.address_brightness_front,
            "knx_brightness_right_address": self._model.address_brightness_right,
            "knx_brightness_left_address": self._model.address_brightness_left,
            "knx_wind_speed_address": self._model.address_wind_speed,
            "knx_rain_alarm_address": self._model.address_rain_alarm,
            "brightness_front": self._brightness_front,
            "brightness_right": self._brightness_right,
            "brightness_left": self._brightness_left,
            "rain_alarm": self._rain_alarm,
        }

    def _watch_addresses(self) -> tuple[KnxWatchAddress, ...]:
        watches: list[KnxWatchAddress] = []
        if self._model.address_temperature:
            watches.append(KnxWatchAddress(self._model.address_temperature, "temperature"))
        if self._model.address_brightness_front:
            watches.append(KnxWatchAddress(self._model.address_brightness_front, "illuminance"))
        if self._model.address_brightness_right:
            watches.append(KnxWatchAddress(self._model.address_brightness_right, "illuminance"))
        if self._model.address_brightness_left:
            watches.append(KnxWatchAddress(self._model.address_brightness_left, "illuminance"))
        if self._model.address_wind_speed:
            watches.append(KnxWatchAddress(self._model.address_wind_speed, "wind_speed"))
        if self._model.address_rain_alarm:
            watches.append(KnxWatchAddress(self._model.address_rain_alarm, "binary"))
        return tuple(watches)

    def _handle_knx_value(self, destination: str, value: Any) -> bool:
        if value is None:
            return False
        if destination == self._model.address_temperature:
            temperature = float(value)
            changed = temperature != self._temperature
            self._temperature = temperature
            return changed
        if destination == self._model.address_brightness_front:
            brightness = float(value)
            changed = brightness != self._brightness_front
            self._brightness_front = brightness
            return changed
        if destination == self._model.address_brightness_right:
            brightness = float(value)
            changed = brightness != self._brightness_right
            self._brightness_right = brightness
            return changed
        if destination == self._model.address_brightness_left:
            brightness = float(value)
            changed = brightness != self._brightness_left
            self._brightness_left = brightness
            return changed
        if destination == self._model.address_wind_speed:
            wind_speed = float(value)
            changed = wind_speed != self._wind_speed
            self._wind_speed = wind_speed
            return changed
        if destination == self._model.address_rain_alarm:
            rain_alarm = knx_binary_value(value)
            changed = rain_alarm != self._rain_alarm
            self._rain_alarm = rain_alarm
            return changed
        return False


async def async_setup_entry(hass: Any, entry: Any, async_add_entities: Any) -> None:
    """Set up LuxorLiving weather entities from a config entry."""
    runtime_data = hass.data[DOMAIN][entry.entry_id][RUNTIME_DATA]
    entities = [LXWeatherEntity(runtime_data, item) for item in runtime_data.project.weather]
    async_add_entities(entities)
