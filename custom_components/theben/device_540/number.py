"""Vendor parameter entities: minimum dimming level as a number per node."""
from __future__ import annotations

from typing import Any

from homeassistant.components.number import NumberEntity
from homeassistant.helpers.device_registry import DeviceInfo

from ..const import DOMAIN, DEVICE_540_COORDINATOR
from .coordinator import (
    PARAM_MIN_DIM_LEVEL,
    MIN_DIM_MAX,
)


MIN_DIM_RANGE = 65535  # app scaling: pct/100 * (short.MaxValue - short.MinValue)


def _percent_to_raw(pct: float) -> int:
    pct = max(0.0, min(100.0, float(pct)))
    # Exactly the vendor app's scaling (DeviceDetailsViewModel.ReparseMinDimLevel):
    # raw = round(pct/100 * 65535), clamped to 0x7FFF.
    return min(round(pct / 100.0 * MIN_DIM_RANGE), MIN_DIM_MAX)


def _raw_to_percent(raw: int) -> int:
    raw = max(0, min(MIN_DIM_MAX, int(raw)))
    return round(raw / MIN_DIM_RANGE * 100.0)


class Device540MinDimNumber(NumberEntity):
    """Minimum dimming level (vendor parameter 0x10) as 0..100 %.

    The firmware accepts raw values 0x0001..0x7FFF; the vendor app's UI
    range is 1..50 % mapped as pct/100*65535 (see _percent_to_raw).
    """

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_name = "Minimum dimming level"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = "%"
    _attr_mode = "slider"

    def __init__(self, coordinator, entry, node: dict, element_address: bytearray) -> None:
        self._coordinator = coordinator
        self._element_address = element_address
        self._source_hex = element_address.hex()
        node_unicast = int.from_bytes(node["unicast_address"], "big")
        self._attr_unique_id = f"{entry.entry_id}_device540_mindim_{node_unicast:04x}"
        self._attr_device_info = DeviceInfo(
            identifiers={
                (DOMAIN, coordinator.device_identifier_for(entry.entry_id, node["unicast_address"]))
            },
            name=node.get("name") or f"Node 0x{node_unicast:04X}",
            manufacturer="Theben",
            model="DIMAX 540",
        )
        self._attr_native_value = None
        self._attr_available = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self._coordinator.async_add_availability_listener(self._handle_availability)
        )
        self.async_on_remove(
            self._coordinator.async_add_raw_status_listener(self._handle_status)
        )
        self._handle_availability()
        self._coordinator.hass.async_create_task(self._async_initial_read())

    async def _async_initial_read(self) -> None:
        try:
            status = await self._coordinator.async_request_parameter(self._element_address, PARAM_MIN_DIM_LEVEL)
        except Exception:  # noqa: BLE001 - the connection may drop mid-request
            return
        if status is not None:
            self._update_from_status(status)
            self.async_write_ha_state()

    def _update_from_status(self, status: dict) -> None:
        value = status.get("value")
        if not value:
            return
        if len(value) == 1:
            self._attr_native_value = _raw_to_percent(value[0])
        else:
            self._attr_native_value = _raw_to_percent(int.from_bytes(value[0:2], "little"))
        self._attr_available = True

    def _handle_status(self, status: dict) -> None:
        if status.get("src") == self._source_hex and status.get("param_id") == PARAM_MIN_DIM_LEVEL:
            self._update_from_status(status)
            self.async_write_ha_state()

    def _handle_availability(self) -> None:
        was_available = self._attr_available
        self._attr_available = self._coordinator.connected
        if self._attr_available and not was_available:
            self._coordinator.hass.async_create_task(self._async_initial_read())
        self.async_write_ha_state()

    async def async_set_native_value(self, value: float) -> None:
        device = self._coordinator.device
        await self._coordinator.async_paced_send(
            lambda: device.device_parameters_set_at(
                self._element_address,
                PARAM_MIN_DIM_LEVEL,
                _percent_to_raw(value).to_bytes(2, "little"),
            )
        )
        self._attr_native_value = round(float(value))
        self.async_write_ha_state()
        await self._coordinator.async_persist()


async def async_setup_entry(hass: Any, entry: Any, async_add_entities: Any) -> None:
    """Set up one minimum dimming level number per node with a vendor model."""
    coordinator = hass.data[DOMAIN][entry.entry_id][DEVICE_540_COORDINATOR]
    entities = []
    for node in coordinator.nodes():
        element_address = coordinator.vendor_element_address(node)
        if element_address is not None:
            entities.append(Device540MinDimNumber(coordinator, entry, node, element_address))
    async_add_entities(entities)
