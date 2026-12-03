"""Vendor parameter entities per mesh node: error flag and output current."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfElectricCurrent
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityCategory

from ..const import DOMAIN, DEVICE_540_COORDINATOR
from .coordinator import PARAM_ERROR_FLAG, PARAM_OUTPUT_CURRENT

LOGGER = logging.getLogger(__name__)


class Device540ErrorFlagSensor(SensorEntity):
    """Error flag register (vendor parameter 0xFE) as a diagnostic sensor.

    Bits (per "Trim device parameters" doc):
      bit 0: overcurrent detected
      bit 1: inductive load detected
      bit 2: overtemperature
      bit 3: undervoltage detection circuit error
    """

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_name = "Error flag"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:alert-circle"

    # bit index -> label (strings for the state attribute)
    _FLAGS = (
        (0, "overcurrent"),
        (1, "inductive_load"),
        (2, "overtemperature"),
        (3, "undervoltage_circuit"),
    )

    def __init__(self, coordinator, entry, node: dict, element_address: bytearray) -> None:
        self._coordinator = coordinator
        self._element_address = element_address
        self._source_hex = element_address.hex()
        node_unicast = int.from_bytes(node["unicast_address"], "big")
        self._attr_unique_id = f"{entry.entry_id}_device540_errflag_{node_unicast:04x}"
        self._attr_device_info = DeviceInfo(
            identifiers={
                (DOMAIN, coordinator.device_identifier_for(entry.entry_id, node["unicast_address"]))
            },
            name=node.get("name") or f"Node 0x{node_unicast:04X}",
            manufacturer="Theben",
            model="DIMAX 540",
        )
        self._attr_native_value = None
        self._attr_extra_state_attributes = {}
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
            status = await self._coordinator.async_request_parameter(
                self._element_address, PARAM_ERROR_FLAG
            )
        except Exception:  # noqa: BLE001 - the connection may drop mid-request
            return
        if status is not None:
            self._update_from_status(status)
            self.async_write_ha_state()

    def _update_from_status(self, status: dict) -> None:
        value = status.get("value")
        if not value:
            return
        raw = value[0]
        self._attr_native_value = raw
        self._attr_extra_state_attributes = {
            name: bool(raw & (1 << bit)) for bit, name in self._FLAGS
        }
        self._attr_available = True

    def _handle_status(self, status: dict) -> None:
        if status.get("src") == self._source_hex and status.get("param_id") == PARAM_ERROR_FLAG:
            LOGGER.debug(
                "error flag status raw: src=%s value=%s",
                self._source_hex, bytes(status.get("value") or []).hex(),
            )
            self._update_from_status(status)
            self.async_write_ha_state()

    def _handle_availability(self) -> None:
        was_available = self._attr_available
        self._attr_available = self._coordinator.connected
        if self._attr_available and not was_available:
            self._coordinator.hass.async_create_task(self._async_initial_read())
        self.async_write_ha_state()

    async def async_update(self) -> None:
        if self._coordinator.connected:
            await self._coordinator.async_request_parameter(
                self._element_address, PARAM_ERROR_FLAG
            )


class Device540OutputCurrentSensor(SensorEntity):
    """Output current register (vendor parameter 0x13) in mA.

    The register stores the actual RMS output current in units of 10 mA
    (per "IWD BLE protocol": "the actual current [10mA]"); the vendor app
    displays the register value directly. The sensor reports the same raw
    value in mA (raw × 10).
    """

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_name = "Output current"
    _attr_native_unit_of_measurement = UnitOfElectricCurrent.MILLIAMPERE
    _attr_device_class = SensorDeviceClass.CURRENT
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, entry, node: dict, element_address: bytearray) -> None:
        self._coordinator = coordinator
        self._element_address = element_address
        self._source_hex = element_address.hex()
        node_unicast = int.from_bytes(node["unicast_address"], "big")
        self._attr_unique_id = f"{entry.entry_id}_device540_current_{node_unicast:04x}"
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
            status = await self._coordinator.async_request_parameter(
                self._element_address, PARAM_OUTPUT_CURRENT
            )
        except Exception:  # noqa: BLE001 - the connection may drop mid-request
            return
        if status is not None:
            self._update_from_status(status)
            self.async_write_ha_state()

    def _update_from_status(self, status: dict) -> None:
        value = status.get("value")
        if not value:
            return
        # uint16 LE in units of 10 mA (per doc: uint8[2]; the app parses
        # it as int16 LE). Negative readings (inductive loads) are clamped.
        raw = int.from_bytes(value[0:2], "little", signed=True)
        self._attr_native_value = max(0, raw) * 10
        self._attr_available = True

    def _handle_status(self, status: dict) -> None:
        if status.get("src") == self._source_hex and status.get("param_id") == PARAM_OUTPUT_CURRENT:
            LOGGER.debug(
                "output current status raw: src=%s value=%s",
                self._source_hex, bytes(status.get("value") or []).hex(),
            )
            self._update_from_status(status)
            self.async_write_ha_state()

    def _handle_availability(self) -> None:
        was_available = self._attr_available
        self._attr_available = self._coordinator.connected
        if self._attr_available and not was_available:
            self._coordinator.hass.async_create_task(self._async_initial_read())
        self.async_write_ha_state()

    async def async_update(self) -> None:
        if self._coordinator.connected:
            await self._coordinator.async_request_parameter(
                self._element_address, PARAM_OUTPUT_CURRENT
            )


async def async_setup_entry(hass: Any, entry: Any, async_add_entities: Any) -> None:
    """Set up error flag and output current sensors per node with a vendor model."""
    coordinator = hass.data[DOMAIN][entry.entry_id][DEVICE_540_COORDINATOR]
    entities = []
    for node in coordinator.nodes():
        element_address = coordinator.vendor_element_address(node)
        if element_address is not None:
            entities.append(Device540ErrorFlagSensor(coordinator, entry, node, element_address))
            entities.append(Device540OutputCurrentSensor(coordinator, entry, node, element_address))
    async_add_entities(entities)
