"""Light entities backed by device_540 mesh elements.

Generic OnOff + Generic Level (as brightness), updated by pushed status
messages and by the coordinator's poll loop.
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_TRANSITION,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.helpers.device_registry import DeviceInfo

from ..const import DOMAIN, DEVICE_540_COORDINATOR

MODE_ONOFF = "onoff"
MODE_LEVEL = "level"
MODE_LIGHTNESS = "lightness"

LEVEL_MIN = -32768
LEVEL_MAX = 32767


class Device540LightEntity(LightEntity):
    """A configured mesh element (Generic OnOff / Generic Level)."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, coordinator, entry, element: dict) -> None:
        self._coordinator = coordinator
        self._destination = int(element["address"])
        self._mode = element["mode"]
        self._attr_unique_id = f"{entry.entry_id}_device540_{self._destination}"
        node_unicast = int(element.get("node_unicast", self._destination))
        node_name = element.get("node") or f"Node 0x{node_unicast:04X}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_identifier_for(entry.entry_id, bytearray(node_unicast.to_bytes(2, "big"))))},
            name=node_name,
            manufacturer="Theben",
            model="DIMAX 540",
        )
        if self._mode in (MODE_LEVEL, MODE_LIGHTNESS):
            self._attr_color_mode = ColorMode.BRIGHTNESS
            self._attr_supported_color_modes = {ColorMode.BRIGHTNESS}
            self._attr_supported_features = LightEntityFeature.TRANSITION
        else:
            self._attr_color_mode = ColorMode.ONOFF
            self._attr_supported_color_modes = {ColorMode.ONOFF}
            self._attr_supported_features = LightEntityFeature(0)
        self._attr_is_on = False
        self._attr_brightness = 0
        self._attr_available = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self._coordinator.async_add_availability_listener(self._handle_availability)
        )
        self.async_on_remove(
            self._coordinator.async_add_status_listener(self._destination, self._handle_status)
        )
        # Start with the current connection state.
        self._handle_availability()

    def _handle_availability(self) -> None:
        self._attr_available = self._coordinator.connected
        self.async_write_ha_state()

    def _handle_status(self, kind: str, value: int, remaining_time: int) -> None:
        if kind == "onoff":
            self._attr_is_on = bool(value)
            if not value:
                self._attr_brightness = 0
        elif kind == "level" and self._mode == MODE_LEVEL:
            self._attr_is_on = value > LEVEL_MIN
            self._attr_brightness = round((value - LEVEL_MIN) * 255 / (LEVEL_MAX - LEVEL_MIN))
        self.async_write_ha_state()

    async def _async_send(self, command) -> None:
        await self._coordinator.async_paced_send(command)
        # A state change consumed sequence numbers; persist the context.
        await self._coordinator.async_persist()

    def _element_address(self) -> bytearray:
        return bytearray(self._destination.to_bytes(2, "big"))

    async def async_turn_on(self, **kwargs: Any) -> None:
        device = self._coordinator.device
        transition = round((int(kwargs.get(ATTR_TRANSITION, 0) or 0)) * 10)
        if self._mode in (MODE_LEVEL, MODE_LIGHTNESS) and ATTR_BRIGHTNESS in kwargs:
            brightness = int(kwargs[ATTR_BRIGHTNESS])
            level = round(brightness * (LEVEL_MAX - LEVEL_MIN) / 255 + LEVEL_MIN)
            await self._async_send(
                lambda: device.generic_level_set_at(
                    self._element_address(), level, transition_time=transition
                )
            )
            self._attr_brightness = brightness
        else:
            await self._async_send(
                lambda: device.generic_onoff_set_at(self._element_address(), 1, transition_time=transition)
            )
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        device = self._coordinator.device
        transition = round((int(kwargs.get(ATTR_TRANSITION, 0) or 0)) * 10)
        if self._mode in (MODE_LEVEL, MODE_LIGHTNESS):
            await self._async_send(
                lambda: device.generic_level_set_at(
                    self._element_address(), LEVEL_MIN, transition_time=transition
                )
            )
        else:
            await self._async_send(
                lambda: device.generic_onoff_set_at(self._element_address(), 0, transition_time=transition)
            )
        self._attr_is_on = False
        self._attr_brightness = 0
        self.async_write_ha_state()


async def async_setup_entry(hass: Any, entry: Any, async_add_entities: Any) -> None:
    """Set up device_540 light entities from a config entry."""
    coordinator = hass.data[DOMAIN][entry.entry_id][DEVICE_540_COORDINATOR]

    def add_elements(elements: list[dict]) -> None:
        async_add_entities(
            Device540LightEntity(coordinator, entry, element)
            for element in elements
            if element.get("mode")
        )

    # Elements are created dynamically once a node has been configured.
    coordinator.set_entity_adder(add_elements)
