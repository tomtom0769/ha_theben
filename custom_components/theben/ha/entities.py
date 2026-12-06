"""Shared entity helpers for the LuxorLiving integration."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import logging
import re
from typing import Any, Iterable

from ..const import DOMAIN

LOGGER = logging.getLogger(__name__)

try:
    from homeassistant.helpers.entity import Entity
    from homeassistant.exceptions import HomeAssistantError
except ImportError:  # pragma: no cover - fallback for unit tests
    class HomeAssistantError(RuntimeError):
        """Fallback for Home Assistant service failures in unit tests."""

    class Entity:  # type: ignore[override]
        def __init__(self) -> None:
            self.hass: Any | None = None
            self._remove_callbacks: list[Any] = []

        async def async_added_to_hass(self) -> None:
            return None

        async def async_will_remove_from_hass(self) -> None:
            for callback in self._remove_callbacks:
                callback()

        def async_on_remove(self, callback: Any) -> None:
            self._remove_callbacks.append(callback)

        def async_write_ha_state(self) -> None:
            return None

        @property
        def unique_id(self) -> str | None:
            return getattr(self, "_attr_unique_id", None)



@dataclass(frozen=True)
class KnxWatchAddress:
    """Address registration details for KNX value updates."""

    address: str
    value_type: str | None
    read_on_start: bool = True


def knx_binary_value(value: Any) -> bool:
    """Decode a raw or decoded DPT 1 event value as a boolean."""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else 0
    if isinstance(value, Enum):
        value = value.value
    return bool(value)


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")


class LXEntity(Entity):
    """Base entity that proxies a LuxorLiving project object to KNX services/events."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, runtime_data: Any, name: str, unique_seed: str | None = None) -> None:
        super().__init__()
        self._runtime_data = runtime_data
        self._attr_name = name
        self._attr_unique_id = f"{DOMAIN}_{runtime_data.entry_id}_{_slug(unique_seed or name)}"

    @property
    def device_info(self) -> Any | None:
        """Associate models carrying stable device metadata with one HA device."""
        model = getattr(self, "_model", None)
        identifier = getattr(model, "device_identifier", None)
        if not identifier:
            return None
        info = {
            "identifiers": {(DOMAIN, str(identifier))},
            "name": getattr(model, "device_name", None) or self._attr_name,
            "manufacturer": "Theben",
        }
        if model_name := getattr(model, "device_model", None):
            info["model"] = model_name
        try:
            from homeassistant.helpers.device_registry import DeviceInfo
        except ImportError:  # pragma: no cover - unit tests without Home Assistant
            return info
        return DeviceInfo(**info)

    def _watch_addresses(self) -> Iterable[KnxWatchAddress]:
        return ()

    def _knx_address_associations(self) -> tuple[tuple[str, str], ...]:
        """(set address, status address) pairs for the recent-write filter."""
        return ()

    def _handle_knx_value(self, destination: str, value: Any) -> bool:
        return False

    def _log_knx_unavailable_once(self) -> None:
        """Log once when this entry has no configured KNXnet/IP transport."""
        if getattr(self._runtime_data, "knx_interface_unavailable_logged", False):
            return
        LOGGER.warning("LUXORliving KNXnet/IP tunnel is not configured for this entry")
        setattr(self._runtime_data, "knx_interface_unavailable_logged", True)

    async def _async_send_knx(self, address: str | None, payload: Any, value_type: str | None = None) -> None:
        if not address:
            return
        interface = getattr(self._runtime_data, "datapoint_transport", None)
        if interface is None:
            self._log_knx_unavailable_once()
            raise HomeAssistantError("LUXORliving datapoint transport is not configured")
        await interface.async_write(address, payload, value_type or "binary")

    async def _async_assign_lxp_room_area(self) -> None:
        """Create/match the LXP floor and room, then assign this entity once.

        Registry changes only fill an unassigned entity area. This preserves a
        room manually chosen by the Home Assistant user on a later reload.
        Area assignment is cosmetic: registry errors are logged and must never
        prevent the entity itself from being created.
        """
        if not getattr(self._runtime_data, "create_areas", False):
            return
        model = getattr(self, "_model", None)
        floor_name = str(getattr(model, "floor_name", "") or "").strip()
        room_name = str(getattr(model, "room_name", "") or "").strip()
        entity_id = getattr(self, "entity_id", None)
        if not room_name or not entity_id:
            return

        try:
            from homeassistant.helpers import area_registry, entity_registry
        except ImportError:  # pragma: no cover - unit tests without Home Assistant
            return

        try:
            from homeassistant.helpers import floor_registry
        except ImportError:  # pragma: no cover - compatibility with older Home Assistant versions
            floor_registry = None

        try:
            entity_registry_instance = entity_registry.async_get(self.hass)
            entity_entry = entity_registry_instance.async_get(entity_id)
            if entity_entry is None or entity_entry.area_id is not None:
                return

            floor_id = self._async_resolve_lxp_floor(floor_registry, floor_name)
            area_entry = self._async_resolve_lxp_area(area_registry, room_name, floor_id)
            entity_registry_instance.async_update_entity(entity_id, area_id=area_entry.id)
        except Exception as err:  # noqa: BLE001 - room assignment must never break entity setup
            LOGGER.warning(
                "Could not assign %s to LUXORliving room %r: %s", entity_id, room_name, err
            )

    def _async_resolve_lxp_floor(self, floor_registry: Any, floor_name: str) -> str | None:
        """Return the LXP floor id, creating the floor when missing."""
        if not floor_name or floor_registry is None:
            return None
        floor_registry_instance = floor_registry.async_get(self.hass)
        floor_entry = next(
            (
                item
                for item in floor_registry_instance.floors.values()
                if item.name.casefold() == floor_name.casefold()
            ),
            None,
        )
        if floor_entry is None:
            try:
                floor_entry = floor_registry_instance.async_create(floor_name)
            except Exception:  # noqa: BLE001 - fall back to floor-less area matching
                floor_entry = None
        return floor_entry.floor_id if floor_entry else None

    def _async_resolve_lxp_area(self, area_registry: Any, room_name: str, floor_id: str | None) -> Any:
        """Return the matching room area, creating it when missing.

        A same-named area on a different floor is reused rather than letting
        ``async_create`` fail on a duplicate name and abort entity setup.
        """
        area_registry_instance = area_registry.async_get(self.hass)
        areas = area_registry_instance.areas.values()
        area_entry = next(
            (
                item
                for item in areas
                if item.name.casefold() == room_name.casefold()
                and (not floor_id or getattr(item, "floor_id", None) == floor_id)
            ),
            None,
        )
        if area_entry is None:
            area_entry = next(
                (item for item in areas if item.name.casefold() == room_name.casefold()),
                None,
            )
        if area_entry is None:
            try:
                area_entry = area_registry_instance.async_create(room_name, floor_id=floor_id)
            except TypeError:  # pragma: no cover - compatibility with older Home Assistant versions
                area_entry = area_registry_instance.async_create(room_name)
        return area_entry

    async def async_added_to_hass(self) -> None:
        parent_async_added = getattr(super(), "async_added_to_hass", None)
        if parent_async_added is not None:
            await parent_async_added()

        await self._async_assign_lxp_room_area()

        interface = getattr(self._runtime_data, "datapoint_transport", None)
        if interface is None:
            self._log_knx_unavailable_once()
            return

        for watch in self._watch_addresses():
            if not watch.address:
                continue

            self.async_on_remove(
                interface.async_subscribe(
                    watch.address, watch.value_type or "binary", self._handle_dispatched_knx_value
                )
            )

            if watch.read_on_start:
                await interface.async_read(watch.address)

        declare_association = getattr(interface, "declare_association", None)
        if callable(declare_association):
            for set_address, state_address in self._knx_address_associations():
                declare_association(set_address, state_address)

    def _handle_dispatched_knx_value(self, destination: str, value: Any) -> None:
        if self._handle_knx_value(destination, value):
            self.async_write_ha_state()
