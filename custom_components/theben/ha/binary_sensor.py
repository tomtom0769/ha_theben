"""Binary sensor entities for Theben LUXORliving interface and project statuses."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from ..const import (
    CONF_INTERFACE_HOST,
    CONF_INTERFACE_PASSWORD,
    CONF_INTERFACE_USERNAME,
    CONF_KNX_HOST,
    CONF_KNX_PORT,
    CONF_CONNECTOR_TYPE,
    CONNECTOR_LUXORLIVING_SMARTSTART,
    DOMAIN,
    RUNTIME_DATA,
)
from .entities import KnxWatchAddress, LXEntity, knx_binary_value
from ..theben_integration import async_check_interface_connection, async_check_smartstart_connection
from ..luxor_living.interface import ThebenInterfaceAuthenticationError, ThebenInterfaceError

try:
    from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
    from homeassistant.helpers.entity import EntityCategory
except ImportError:  # pragma: no cover - fallback for unit tests
    class BinarySensorEntity:  # type: ignore[override]
        pass

    class BinarySensorDeviceClass:  # type: ignore[override]
        CONNECTIVITY = "connectivity"

    class EntityCategory:  # type: ignore[override]
        DIAGNOSTIC = "diagnostic"

SCAN_INTERVAL = timedelta(seconds=30)
LOGGER = logging.getLogger(__name__)


def _interface_credentials(entry: Any) -> tuple[str, str, str, bool]:
    options = getattr(entry, "options", {}) or {}
    data = getattr(entry, "data", {}) or {}
    host = str(options.get(CONF_INTERFACE_HOST, data.get(CONF_INTERFACE_HOST, ""))).strip()
    username = str(options.get(CONF_INTERFACE_USERNAME, data.get(CONF_INTERFACE_USERNAME, "admin"))).strip() or "admin"
    password = str(options.get(CONF_INTERFACE_PASSWORD, data.get(CONF_INTERFACE_PASSWORD, "")))
    return host, username, password, False


class ThebenInterfaceConnectionEntity(BinarySensorEntity):
    """Show whether a LUXORliving interface accepts its configured credentials."""

    _attr_has_entity_name = True
    _attr_name = "LUXORliving connection"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = True

    def __init__(self, entry: Any) -> None:
        self._entry = entry
        self._host, self._username, self._password, self._verify_ssl = _interface_credentials(entry)
        connector_type = (getattr(entry, "data", {}) or {}).get(CONF_CONNECTOR_TYPE)
        self._is_smartstart = connector_type == CONNECTOR_LUXORLIVING_SMARTSTART
        self._attr_name = (
            "SMARTstart connection"
            if connector_type == CONNECTOR_LUXORLIVING_SMARTSTART
            else "IP1 connection"
        )
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_ip1_connection"
        self._is_on: bool | None = None
        self._tunnel_enabled: bool | None = None
        self._error: str | None = None

    @property
    def is_on(self) -> bool | None:
        return self._is_on

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attributes: dict[str, Any] = {"interface_host": self._host}
        data = getattr(self._entry, "data", {}) or {}
        knx_host = data.get(CONF_KNX_HOST)
        if knx_host:
            attributes["knx_gateway_host"] = knx_host
            attributes["knx_gateway_port"] = data.get(CONF_KNX_PORT, 3671)
        runtime_data = getattr(getattr(self, "hass", None), "data", {}).get(DOMAIN, {}).get(
            self._entry.entry_id, {}
        ).get(RUNTIME_DATA)
        knx_interface = getattr(runtime_data, "knx_interface", None)
        if knx_interface is not None:
            attributes["knx_tunnel_connected"] = knx_interface.connected
        if self._tunnel_enabled is not None:
            attributes["authenticated_tunneling"] = self._tunnel_enabled
        if self._error is not None:
            attributes["last_error"] = self._error
        return attributes

    async def async_update(self) -> None:
        """Check connectivity and credentials through an authenticated API request."""
        if not self._host or not self._password:
            self._is_on = False
            self._tunnel_enabled = None
            self._error = "missing_credentials"
            return

        try:
            if self._is_smartstart:
                await async_check_smartstart_connection(
                    self.hass, self._host, self._username, self._password, verify_ssl=self._verify_ssl
                )
            else:
                await async_check_interface_connection(
                    self.hass, self._host, self._username, self._password, verify_ssl=self._verify_ssl
                )
        except ThebenInterfaceAuthenticationError:
            if self._error != "authentication_failed":
                LOGGER.warning("%s authentication failed for %s", self._attr_name, self._host)
            self._is_on = False
            self._tunnel_enabled = None
            self._error = "authentication_failed"
        except ThebenInterfaceError as err:
            if self._error != "connection_failed":
                LOGGER.warning(
                    "%s connection check failed for %s (%s)",
                    self._attr_name,
                    self._host,
                    type(err).__name__,
                )
            self._is_on = False
            self._tunnel_enabled = None
            self._error = "connection_failed"
        else:
            self._is_on = True
            self._tunnel_enabled = None
            self._error = None


class LXBinarySensorEntity(LXEntity, BinarySensorEntity):
    """A read-only LUXORliving binary datapoint."""

    def __init__(self, runtime_data: Any, model: Any) -> None:
        super().__init__(runtime_data, model.name, model.unique_id or model.address or model.name)
        self._model = model
        self._is_on: bool | None = None
        self._attr_device_class = getattr(BinarySensorDeviceClass, (model.device_class or "").upper(), model.device_class)

    @property
    def is_on(self) -> bool | None:
        return self._is_on

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"knx_address": self._model.address}

    def _watch_addresses(self) -> tuple[KnxWatchAddress, ...]:
        return (KnxWatchAddress(self._model.address, "binary"),)

    def _handle_knx_value(self, destination: str, value: Any) -> bool:
        if destination != self._model.address or value is None:
            return False
        is_on = knx_binary_value(value)
        changed = is_on != self._is_on
        self._is_on = is_on
        return changed


async def async_setup_entry(hass: Any, entry: Any, async_add_entities: Any) -> None:
    """Set up project binary sensors and an optional IP1 connection indicator."""
    runtime_data = hass.data[DOMAIN][entry.entry_id].get(RUNTIME_DATA)
    entities = [
        LXBinarySensorEntity(runtime_data, item)
        for item in getattr(getattr(runtime_data, "project", None), "binary_sensors", ())
    ]
    host, _username, _password, _verify_ssl = _interface_credentials(entry)
    if entities:
        async_add_entities(entities)
    if host:
        # Check the configured IP1 before publishing the diagnostic entity.
        async_add_entities([ThebenInterfaceConnectionEntity(entry)], update_before_add=True)
