"""Config flow for the Theben integration."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

try:
    import voluptuous as vol
except ImportError:  # pragma: no cover - fallback for unit tests
    class _VoluptuousStub:
        @staticmethod
        def Required(key: str, default: Any = None):
            return key

        @staticmethod
        def Optional(key: str, default: Any = None):
            return (key, default)

        @staticmethod
        def In(values: list[str]):
            return values

        @staticmethod
        def Schema(schema: dict[Any, Any]):
            return schema

        @staticmethod
        def All(*validators: Any):
            return validators

        @staticmethod
        def Any(*validators: Any):
            return validators

        @staticmethod
        def Range(**_kwargs: Any):
            return int

    vol = _VoluptuousStub()  # type: ignore[assignment]

try:
    from homeassistant.components.file_upload import process_uploaded_file
except ImportError:  # pragma: no cover - only used in unit tests without Home Assistant
    process_uploaded_file = None  # type: ignore[assignment]

from .const import (
    CONF_INTERFACE_HOST,
    CONF_INTERFACE_PASSWORD,
    CONF_INTERFACE_USERNAME,
    CONF_KNX_HOST,
    CONF_KNX_PORT,
    CONF_KNX_SECURE_DEVICE_AUTH,
    CONF_KNX_SECURE_KEYRING,
    CONF_KNX_SECURE_KEYRING_PASSWORD,
    CONF_KNX_SECURE_KEYRING_UPLOAD,
    CONF_KNX_SECURE_USER_ID,
    CONF_KNX_SECURE_USER_PASSWORD,
    CONF_CONNECTOR_TYPE,
    CONF_MESH_APP_KEY,
    CONF_MESH_ELEMENTS,
    CONF_MESH_FILE,
    CONF_MESH_IDLE_DISCONNECT,
    CONF_MESH_IV_INDEX,
    CONF_MESH_NET_KEY,
    CONF_MESH_POLL_INTERVAL,
    CONF_MESH_RETRANSMITS,
    CONF_MESH_SRC,
    CONF_MESH_TTL,
    CONF_MESH_STACK,
    CONF_MESH_CONTEXT,
    CONF_MESH_BLE_ADDRESS,
    MESH_STACK_SERIES_540,
    MESH_STACK_DEVICE_540,
    DEFAULT_MESH_STACK,
    CONF_PROJECT_DELETE,
    CONF_PROJECT_FILE,
    CONF_PROJECT_SELECTION,
    CONF_PROJECT_UPLOAD,
    DOMAIN,
    CONNECTOR_BLUETOOTH_MESH,
    CONNECTOR_LUXORLIVING,
    CONNECTOR_LUXORLIVING_IP1,
    CONNECTOR_LUXORLIVING_SMARTSTART,
    DEFAULT_MESH_IDLE_DISCONNECT,
    DEFAULT_MESH_RETRANSMITS,
    DEFAULT_MESH_POLL_INTERVAL,
    DEFAULT_MESH_TTL,
    DEFAULT_KNX_PORT,
    CONF_SMARTSTART_POLL_INTERVAL,
    DEFAULT_SMARTSTART_POLL_INTERVAL,
)
from .theben_integration import (
    async_check_interface_connection,
    async_check_interface_reachability,
    async_check_smartstart_connection,
    async_get_interface_tunnel_status,
    async_get_interface_project,
    async_delete_managed_project_file,
    async_import_uploaded_project_file,
    async_import_uploaded_keyring_file,
    async_list_managed_project_files,
    async_set_interface_tunnel_enabled,
    async_select_managed_project_file,
    ProjectFileAccessError,
)
from .luxor_living.interface import ThebenInterfaceAuthenticationError, ThebenInterfaceError
from .lxtools.parser import parse_lxp_text
from .series_540.mesh.export import ExportError, MeshExport, parse as parse_mesh_export
from .device_540.context_import import ContextImportError, parse_context_json

try:
    from homeassistant.helpers import selector
except ImportError:  # pragma: no cover - only used in unit tests
    selector = None  # type: ignore[assignment]

try:
    from homeassistant import config_entries
except ImportError:  # pragma: no cover - only used in unit tests
    class _ConfigFlowStub:
        def __init_subclass__(cls, **kwargs):
            return super().__init_subclass__()

        def async_create_entry(self, *, title: str, data: dict[str, Any], options: dict[str, Any] | None = None):
            result = {"type": "create_entry", "title": title, "data": data}
            if options is not None:
                result["options"] = options
            return result

        def async_show_form(
            self,
            *,
            step_id: str,
            data_schema: Any,
            errors: dict[str, str],
            description_placeholders: dict[str, str] | None = None,
        ):
            result = {"type": "form", "step_id": step_id, "data_schema": data_schema, "errors": errors}
            if description_placeholders is not None:
                result["description_placeholders"] = description_placeholders
            return result

        def async_show_menu(self, *, step_id: str, menu_options: list[str]):
            return {"type": "menu", "step_id": step_id, "menu_options": menu_options}

    class _OptionsFlowStub:
        def async_create_entry(self, *, title: str, data: dict[str, Any]):
            return {"type": "create_entry", "title": title, "data": data}

        def async_show_form(
            self,
            *,
            step_id: str,
            data_schema: Any,
            errors: dict[str, str],
            description_placeholders: dict[str, str] | None = None,
        ):
            result = {"type": "form", "step_id": step_id, "data_schema": data_schema, "errors": errors}
            if description_placeholders is not None:
                result["description_placeholders"] = description_placeholders
            return result

        def async_show_menu(self, *, step_id: str, menu_options: list[str]):
            return {"type": "menu", "step_id": step_id, "menu_options": menu_options}

    class config_entries:  # type: ignore[override]
        ConfigFlow = _ConfigFlowStub
        OptionsFlow = _OptionsFlowStub


DEFAULT_ENTRY_TITLE = "LUXORliving Connector"
LOGGER = logging.getLogger(__name__)


def _knx_host_from_interface_host(host: str) -> str:
    """Extract the KNXnet/IP host from the connector's REST endpoint."""
    parsed = urlsplit(host if "://" in host else f"//{host}")
    if not parsed.hostname:
        raise ValueError("invalid KNX gateway host")
    return parsed.hostname


def _read_mesh_upload(hass: Any, upload_id: str) -> str:
    """Read one Home Assistant upload while its temporary file is available."""
    if process_uploaded_file is None:
        raise ProjectFileAccessError("file_upload_unavailable")
    with process_uploaded_file(hass, upload_id) as path:
        return path.read_text("utf-8")


def _mesh_unique_id(export: MeshExport) -> str:
    """Return a non-secret stable identity for a Bluetooth Mesh export."""
    if export.uuid:
        return export.uuid
    return hashlib.sha256(b"theben-mesh-identity-v1\0" + export.net_key).hexdigest()


def _context_unique_id(net_key: bytes) -> str:
    """Return a non-secret stable identity for a mesh context import."""
    return hashlib.sha256(b"theben-device-540-identity-v1\0" + net_key).hexdigest()


# Sentinel for the "automatic (best RSSI)" proxy selection; an empty string is
# rejected by HA's required-field validation, so a marker value is used here
# and mapped back to "" when the entry is created.
AUTOMATIC_BLE_ADDRESS = "auto"


def _context_display_name(context: dict[str, Any]) -> str:
    """Return a human readable mesh name for a parsed context."""
    node_names = [
        node.get("name")
        for node in context.get("nodes", [])
        if node.get("name")
    ]
    if node_names:
        return f"{len(context['nodes'])} node(s): {', '.join(node_names)}"
    return "Bluetooth Mesh"


def _configured_mesh_sources(hass: Any, net_key: bytes) -> set[int]:
    """Return source addresses reserved by existing entries for this mesh."""
    config_entries = getattr(hass, "config_entries", None)
    async_entries = getattr(config_entries, "async_entries", None)
    if not callable(async_entries):
        return set()
    sources: set[int] = set()
    for entry in async_entries(DOMAIN):
        data = getattr(entry, "data", {}) or {}
        if data.get(CONF_CONNECTOR_TYPE) != CONNECTOR_BLUETOOTH_MESH:
            continue
        try:
            if bytes.fromhex(str(data.get(CONF_MESH_NET_KEY, ""))) == net_key:
                sources.add(int(data[CONF_MESH_SRC]))
        except (TypeError, ValueError):
            continue
    return sources


def _suggest_mesh_source(hass: Any, export: MeshExport) -> int:
    """Allocate an export-local source address not used by another entry."""
    return export.suggest_src(_configured_mesh_sources(hass, export.net_key))


def _configured_project_path(entry: Any) -> str:
    """Return the configured project path from options or data."""
    options = getattr(entry, "options", {}) or {}
    data = getattr(entry, "data", {}) or {}
    value = options.get(CONF_PROJECT_FILE, data.get(CONF_PROJECT_FILE, ""))
    return str(value).strip()


def _configured_interface_host(entry: Any) -> str:
    """Return the configured interface host/IP from entry options or data."""
    options = getattr(entry, "options", {}) or {}
    data = getattr(entry, "data", {}) or {}
    value = options.get(CONF_INTERFACE_HOST, data.get(CONF_INTERFACE_HOST, ""))
    return str(value).strip()


def _configured_interface_username(entry: Any) -> str:
    """Return the configured interface username from entry options or data."""
    options = getattr(entry, "options", {}) or {}
    data = getattr(entry, "data", {}) or {}
    value = options.get(CONF_INTERFACE_USERNAME, data.get(CONF_INTERFACE_USERNAME, "admin"))
    return str(value).strip()


def _configured_interface_password(entry: Any) -> str:
    """Return the configured interface password from entry options or data."""
    options = getattr(entry, "options", {}) or {}
    data = getattr(entry, "data", {}) or {}
    value = options.get(CONF_INTERFACE_PASSWORD, data.get(CONF_INTERFACE_PASSWORD, ""))
    return str(value)


def _configured_interface_verify_ssl(entry: Any) -> bool:
    """Return the HTTPS verification policy for LUXORliving interfaces.

    IP1 and SMARTstart installations use the device's local certificate, which
    is not verified by this connector.  Keeping this policy here also makes
    pre-existing entries behave consistently after an update.
    """
    return False


def _text_selector(*, password: bool = False) -> Any:
    """Return a Home Assistant text selector when available, otherwise plain text."""
    if selector is None or not hasattr(selector, "TextSelector"):
        return str

    text_selector = selector.TextSelector
    selector_config = getattr(selector, "TextSelectorConfig", None)
    text_type = getattr(selector, "TextSelectorType", None)
    selector_kwargs: dict[str, Any] = {}
    if password:
        selector_kwargs["type"] = getattr(text_type, "PASSWORD", "password") if text_type is not None else "password"

    if selector_config is not None:
        try:
            return text_selector(selector_config(**selector_kwargs))
        except TypeError:
            pass

    try:
        return text_selector(selector_kwargs)
    except TypeError:
        return text_selector()


def _boolean_selector() -> Any:
    """Return a Home Assistant boolean selector when available."""
    if selector is None or not hasattr(selector, "BooleanSelector"):
        return bool
    try:
        return selector.BooleanSelector()
    except TypeError:
        return selector.BooleanSelector({})


def _project_file_selector() -> Any:
    """Return Home Assistant's browser upload selector for ``.lxp`` files."""
    if selector is None or not hasattr(selector, "FileSelector"):
        return str

    file_selector = selector.FileSelector
    selector_config = getattr(selector, "FileSelectorConfig", None)
    if selector_config is not None:
        return file_selector(selector_config(accept=".lxp"))
    return file_selector({"accept": ".lxp"})


def _keyring_file_selector() -> Any:
    """Return Home Assistant's browser upload selector for ETS keyrings."""
    if selector is None or not hasattr(selector, "FileSelector"):
        return str
    file_selector = selector.FileSelector
    selector_config = getattr(selector, "FileSelectorConfig", None)
    if selector_config is not None:
        return file_selector(selector_config(accept=".knxkeys"))
    return file_selector({"accept": ".knxkeys"})


def _mesh_file_selector() -> Any:
    """Return Home Assistant's upload selector for Bluetooth Mesh exports."""
    if selector is None or not hasattr(selector, "FileSelector"):
        return str
    file_selector = selector.FileSelector
    selector_config = getattr(selector, "FileSelectorConfig", None)
    if selector_config is not None:
        return file_selector(selector_config(accept=".json,application/json,.tpf"))
    return file_selector({"accept": ".json,application/json,.tpf"})


def _mesh_stack_selector() -> Any:
    """Return a selector choosing between the series_540 and device_540 stacks."""
    options = [MESH_STACK_SERIES_540, MESH_STACK_DEVICE_540]
    if selector is not None and hasattr(selector, "SelectSelector"):
        select_selector = selector.SelectSelector
        select_config = getattr(selector, "SelectSelectorConfig", None)
        select_option = getattr(selector, "SelectOptionDict", dict)
        built = [select_option(value=option, label=option) for option in options]
        if select_config is not None:
            try:
                return select_selector(select_config(options=built))
            except TypeError:
                try:
                    return select_selector(select_config(options=options))
                except TypeError:
                    pass
        try:
            return select_selector({"options": built})
        except TypeError:
            return select_selector()
    return vol.In(options)


def _mesh_ble_candidates(hass: Any, context: dict[str, Any]) -> list[dict[str, str]]:
    """Match currently visible BLE devices against the context's node names."""
    try:
        from homeassistant.components import bluetooth as bluetooth_component
    except ImportError:  # pragma: no cover - fallback for unit tests
        bluetooth_component = getattr(getattr(hass, "components", None), "bluetooth", None)
    discovered = getattr(bluetooth_component, "async_discovered_service_info", None) if bluetooth_component else None
    if not callable(discovered):
        return []
    node_names = [
        str(node.get("name", "")).strip().lower()
        for node in context.get("nodes", [])
        if node.get("name")
    ]
    if not node_names:
        return []
    try:
        infos = tuple(discovered(hass, connectable=True))
    except Exception:  # noqa: BLE001
        return []
    candidates: dict[str, dict[str, str]] = {}
    for info in infos:
        advertisement = getattr(info, "advertisement", None)
        name = str(getattr(advertisement, "local_name", None) or getattr(info, "name", None) or "").strip()
        if not name:
            continue
        lowered = name.lower()
        if not any(lowered == node_name or node_name in lowered for node_name in node_names):
            continue
        rssi = getattr(advertisement, "rssi", None)
        candidates[info.address] = {
            "value": info.address,
            "label": f"{name} ({info.address}, {rssi} dBm)" if rssi is not None else f"{name} ({info.address})",
        }
    return sorted(candidates.values(), key=lambda candidate: candidate["label"])


def _mesh_ble_address_schema(hass: Any, context: dict[str, Any], ble_address: str) -> Any:
    """Form schema for picking the proxy node: automatic, scan or manual entry."""
    candidates = _mesh_ble_candidates(hass, context)
    automatic = {"value": AUTOMATIC_BLE_ADDRESS, "label": "Automatisch (beste Signalstärke)"}
    if not candidates:
        return vol.Schema(
            {vol.Required(CONF_MESH_BLE_ADDRESS, default=ble_address): str}
        )
    if selector is not None and hasattr(selector, "SelectSelector"):
        select_selector = selector.SelectSelector
        select_config = getattr(selector, "SelectSelectorConfig", None)
        select_option = getattr(selector, "SelectOptionDict", dict)
        built = [select_option(**automatic)]
        for candidate in candidates:
            built.append(select_option(**candidate))
        if select_config is not None:
            try:
                field = select_selector(select_config(options=built))
            except TypeError:
                field = vol.In([AUTOMATIC_BLE_ADDRESS] + [candidate["value"] for candidate in candidates])
        else:
            field = vol.In([candidate["value"] for candidate in candidates])
    else:
        field = vol.In([AUTOMATIC_BLE_ADDRESS] + [candidate["value"] for candidate in candidates])
    return vol.Schema({vol.Required(CONF_MESH_BLE_ADDRESS, default=AUTOMATIC_BLE_ADDRESS): field})


def _uploaded_project_id(value: Any) -> str:
    """Return the opaque upload identifier produced by FileSelector."""
    return str(value).strip() if isinstance(value, str) else ""


def _selected_project_filename(value: Any) -> str:
    """Extract the managed project filename from selector output."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("value", "file", "filename"):
            if key in value:
                return _selected_project_filename(value[key])
    return ""


def _project_selection_selector(projects: list[str]) -> Any:
    """Return a selector for already imported project files."""
    if selector is not None and hasattr(selector, "SelectSelector"):
        select_selector = selector.SelectSelector
        select_config = getattr(selector, "SelectSelectorConfig", None)
        select_option = getattr(selector, "SelectOptionDict", dict)
        options = [select_option(value=project, label=project) for project in projects]
        if select_config is not None:
            try:
                return select_selector(select_config(options=options))
            except TypeError:
                try:
                    return select_selector(select_config(options=projects))
                except TypeError:
                    pass
        try:
            return select_selector({"options": options})
        except TypeError:
            return select_selector()

    return vol.In(projects)


def _combined_project_schema(projects: list[str], current_path: str = "") -> Any:
    """Build the project schema for uploaded and managed project files."""
    schema: dict[Any, Any] = {
        vol.Optional(CONF_PROJECT_UPLOAD): _project_file_selector(),
    }
    if projects:
        current_selection = Path(current_path).name if current_path else ""
        if current_selection in projects:
            schema[vol.Optional(CONF_PROJECT_SELECTION, default=current_selection)] = _project_selection_selector(projects)
        else:
            schema[vol.Optional(CONF_PROJECT_SELECTION)] = _project_selection_selector(projects)
    return vol.Schema(schema)


def _selection_project_schema(projects: list[str], key: str, current_path: str = "") -> Any:
    if not projects:
        return vol.Schema({})

    current_selection = Path(current_path).name if current_path else ""
    if current_selection in projects:
        return vol.Schema({vol.Optional(key, default=current_selection): _project_selection_selector(projects)})
    return vol.Schema({vol.Optional(key): _project_selection_selector(projects)})


def _interface_settings_schema(
    current_host: str = "",
    current_username: str = "admin",
    current_password: str = "",
    *,
    smartstart: bool = False,
    secure_current: dict[str, Any] | None = None,
) -> Any:
    schema: dict[Any, Any] = {}
    if current_host:
        schema[vol.Optional(CONF_INTERFACE_HOST, default=current_host)] = _text_selector()
    else:
        schema[vol.Optional(CONF_INTERFACE_HOST)] = _text_selector()

    username_default = current_username or "admin"
    schema[vol.Optional(CONF_INTERFACE_USERNAME, default=username_default)] = _text_selector()

    if current_password:
        schema[vol.Optional(CONF_INTERFACE_PASSWORD, default=current_password)] = _text_selector(password=True)
    else:
        schema[vol.Optional(CONF_INTERFACE_PASSWORD)] = _text_selector(password=True)
    return _smartstart_secure_schema(schema, secure_current) if smartstart else vol.Schema(schema)


def _initial_interface_settings_schema(
    current_host: str = "",
    current_username: str = "admin",
    current_password: str = "",
    *,
    smartstart: bool = False,
) -> Any:
    """Build the first-run interface configuration form after an LXP import."""
    schema: dict[Any, Any] = {
        vol.Optional(CONF_INTERFACE_HOST, default=current_host): _text_selector(),
        vol.Optional(CONF_INTERFACE_USERNAME, default=current_username or "admin"): _text_selector(),
        vol.Optional(CONF_INTERFACE_PASSWORD, default=current_password): _text_selector(password=True),
    }
    return _smartstart_secure_schema(schema) if smartstart else vol.Schema(schema)


def _smartstart_secure_schema(schema: dict[Any, Any], current: dict[str, Any] | None = None) -> Any:
    """Add SMARTstart-only KNX IP Secure credentials to an interface form."""
    current = current or {}
    schema[vol.Optional(CONF_KNX_SECURE_USER_ID, default=current.get(CONF_KNX_SECURE_USER_ID, ""))] = vol.All(
        str, lambda value: int(value) if str(value).strip() else None, vol.Any(None, vol.Range(min=1, max=127))
    )
    schema[vol.Optional(CONF_KNX_SECURE_USER_PASSWORD, default=current.get(CONF_KNX_SECURE_USER_PASSWORD, ""))] = _text_selector(password=True)
    schema[vol.Optional(CONF_KNX_SECURE_DEVICE_AUTH, default=current.get(CONF_KNX_SECURE_DEVICE_AUTH, ""))] = _text_selector(password=True)
    schema[vol.Optional(CONF_KNX_SECURE_KEYRING_UPLOAD)] = _keyring_file_selector()
    schema[vol.Optional(CONF_KNX_SECURE_KEYRING_PASSWORD, default=current.get(CONF_KNX_SECURE_KEYRING_PASSWORD, ""))] = _text_selector(password=True)
    return vol.Schema(schema)


def _interface_settings_from_input(user_input: dict[str, Any]) -> tuple[str, str, str, bool]:
    """Normalize LUXORliving interface settings supplied by a config flow."""
    host = str(user_input.get(CONF_INTERFACE_HOST, "")).strip()
    username = str(user_input.get(CONF_INTERFACE_USERNAME, "admin")).strip() or "admin"
    password = str(user_input.get(CONF_INTERFACE_PASSWORD, ""))
    return host, username, password, False


def _project_flow_menu_options(projects: list[str], *, has_authenticated_tunnel: bool) -> list[str]:
    options = ["interface_settings"]
    if has_authenticated_tunnel:
        options.append("interface_actions")
    options.append("upload_project")
    if projects:
        options.extend(["select_project", "delete_project"])
    options.append("clear_project")
    return options


def _updated_options(entry: Any, **changes: str) -> dict[str, str]:
    """Return config-entry options with selected values updated."""
    data = dict(getattr(entry, "options", {}) or {})
    data.update(changes)
    return data


class LuxorLivingConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configure either a LUXORliving Connector or a 540 Series Connector."""

    VERSION = 1

    def __init__(self) -> None:
        self._mesh_export: MeshExport | None = None
        self._mesh_error_detail = ""
        self._mesh_context: dict[str, Any] | None = None
        self._pending_project_file = ""
        self._pending_project_name = ""
        self._pending_connector_type = CONNECTOR_LUXORLIVING_IP1
        self._legacy_direct_luxorliving_flow = False

    @staticmethod
    def async_get_options_flow(config_entry: Any):
        """Return the options flow for this config entry."""
        return LuxorLivingOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        """Choose the Theben connector to configure.

        Supplying input directly remains compatible with earlier LXP-only flows.
        """
        if user_input is None:
            return self.async_show_menu(
                step_id="user",
                menu_options=["luxorliving_ip1", "luxorliving_smartstart", "bluetooth_mesh"],
            )
        self._legacy_direct_luxorliving_flow = True
        return await self._async_step_luxorliving(CONNECTOR_LUXORLIVING, user_input)

    async def async_step_luxorliving(self, user_input: dict[str, Any] | None = None):
        """Handle the shared project form without losing the selected connector."""
        return await self._async_step_luxorliving(self._pending_connector_type, user_input)

    async def async_step_luxorliving_ip1(self, user_input: dict[str, Any] | None = None):
        """Configure IP1 credentials and retrieve its project directly."""
        self._pending_connector_type = CONNECTOR_LUXORLIVING_IP1
        errors: dict[str, str] = {}
        if user_input is not None:
            host, username, password, verify_ssl = _interface_settings_from_input(user_input)
            if not host or not password:
                errors["base"] = "missing_interface_settings"
            else:
                try:
                    raw_xml = await async_get_interface_project(
                        self.hass, host, username, password, verify_ssl=verify_ssl
                    )
                    project_name = parse_lxp_text(raw_xml).name
                    await async_set_interface_tunnel_enabled(
                        self.hass, host, username, password, True, verify_ssl=verify_ssl
                    )
                except Exception as err:  # noqa: BLE001 - do not expose credentials or project data
                    LOGGER.warning(
                        "LUXORliving IP1 project retrieval failed for %s (%s)",
                        host,
                        type(err).__name__,
                    )
                    errors["base"] = "interface_connection_failed"
                else:
                    return self.async_create_entry(
                        title=f"LUXORliving IP1 - {project_name}",
                        data={
                            CONF_CONNECTOR_TYPE: CONNECTOR_LUXORLIVING_IP1,
                            CONF_INTERFACE_HOST: host,
                            CONF_INTERFACE_USERNAME: username,
                            CONF_INTERFACE_PASSWORD: password,
                            CONF_KNX_HOST: _knx_host_from_interface_host(host),
                            CONF_KNX_PORT: DEFAULT_KNX_PORT,
                        },
                    )
        return self.async_show_form(
            step_id="luxorliving_ip1",
            data_schema=_interface_settings_schema(),
            errors=errors,
        )

    async def async_step_luxorliving_smartstart(self, user_input: dict[str, Any] | None = None):
        """Configure SMARTstart directly; its project comes from the API."""
        self._pending_connector_type = CONNECTOR_LUXORLIVING_SMARTSTART
        errors: dict[str, str] = {}
        if user_input is not None:
            host, username, password, verify_ssl = _interface_settings_from_input(user_input)
            if not host or not password:
                errors["base"] = "missing_interface_settings"
            else:
                try:
                    await async_check_smartstart_connection(self.hass, host, username, password, verify_ssl=verify_ssl)
                except Exception as err:  # noqa: BLE001 - preserve credential details
                    LOGGER.warning(
                        "LUXORliving SMARTstart connection check failed for %s: %s (%s)",
                        host,
                        err,
                        type(err).__name__,
                    )
                    errors["base"] = "interface_connection_failed"
                else:
                    return self.async_create_entry(
                        title="LUXORliving SMARTstart",
                        data={
                            CONF_CONNECTOR_TYPE: CONNECTOR_LUXORLIVING_SMARTSTART,
                            CONF_INTERFACE_HOST: host,
                            CONF_INTERFACE_USERNAME: username,
                            CONF_INTERFACE_PASSWORD: password,
                        },
                    )
        return self.async_show_form(
            step_id="luxorliving_smartstart",
            data_schema=_interface_settings_schema(),
            errors=errors,
        )

    async def _async_step_luxorliving(
        self, connector_type: str, user_input: dict[str, Any] | None = None
    ):
        """Configure a project file for one LUXORliving connection type."""
        self._pending_connector_type = connector_type
        errors: dict[str, str] = {}

        if user_input is not None:
            uploaded_project_id = _uploaded_project_id(user_input.get(CONF_PROJECT_UPLOAD))
            selected_project = _selected_project_filename(user_input.get(CONF_PROJECT_SELECTION))

            if uploaded_project_id:
                try:
                    resolved_path, project_name = await async_import_uploaded_project_file(
                        self.hass, uploaded_project_id, connector_type
                    )
                except ProjectFileAccessError:
                    errors[CONF_PROJECT_UPLOAD] = "project_file_access_error"
                except ValueError:
                    errors[CONF_PROJECT_UPLOAD] = "invalid_project_file"
                else:
                    return await self._async_project_selected(resolved_path, project_name)
            elif selected_project:
                try:
                    resolved_path, project_name = await async_select_managed_project_file(
                        self.hass, selected_project, connector_type
                    )
                except FileNotFoundError:
                    errors[CONF_PROJECT_SELECTION] = "invalid_path"
                except ProjectFileAccessError:
                    errors[CONF_PROJECT_SELECTION] = "project_file_access_error"
                except ValueError:
                    errors[CONF_PROJECT_SELECTION] = "invalid_project_file"
                else:
                    return await self._async_project_selected(resolved_path, project_name)
            else:
                return self.async_create_entry(
                    title=DEFAULT_ENTRY_TITLE,
                    data={CONF_CONNECTOR_TYPE: connector_type},
                )

        projects = await async_list_managed_project_files(self.hass, connector_type)
        return self.async_show_form(
            step_id="luxorliving",
            data_schema=_combined_project_schema(projects),
            errors=errors,
        )

    async def _async_project_selected(self, project_file: Path, project_name: str):
        """Continue LUXORliving setup with its interface credentials form."""
        if self._legacy_direct_luxorliving_flow:
            return self.async_create_entry(
                title=project_name,
                data={
                    CONF_CONNECTOR_TYPE: self._pending_connector_type,
                    CONF_PROJECT_FILE: str(project_file),
                },
            )
        self._pending_project_file = str(project_file)
        self._pending_project_name = project_name
        return await self.async_step_luxorliving_interface()

    async def async_step_luxorliving_interface(self, user_input: dict[str, Any] | None = None):
        """Configure LUXORliving interface access after choosing an LXP file."""
        if not self._pending_project_file:
            return await self.async_step_luxorliving()

        errors: dict[str, str] = {}
        if user_input is not None:
            host, username, password, verify_ssl = _interface_settings_from_input(user_input)
            if host:
                if not password:
                    errors[CONF_INTERFACE_PASSWORD] = "missing_interface_settings"
                else:
                    try:
                        if self._pending_connector_type == CONNECTOR_LUXORLIVING_SMARTSTART:
                            await async_check_smartstart_connection(
                                self.hass, host, username, password, verify_ssl=verify_ssl
                            )
                        else:
                            await async_check_interface_connection(
                                self.hass, host, username, password, verify_ssl=verify_ssl
                            )
                    except Exception as err:  # noqa: BLE001
                        LOGGER.warning(
                            "LUXORliving %s connection check failed for %s (%s)",
                            self._pending_connector_type,
                            host,
                            type(err).__name__,
                        )
                        errors["base"] = "interface_connection_failed"
                    else:
                        if self._pending_connector_type == CONNECTOR_LUXORLIVING_IP1:
                            try:
                                await async_set_interface_tunnel_enabled(
                                    self.hass, host, username, password, True, verify_ssl=verify_ssl
                                )
                            except Exception as err:  # noqa: BLE001
                                LOGGER.warning(
                                    "LUXORliving %s tunnel enable failed for %s (%s)",
                                    self._pending_connector_type,
                                    host,
                                    type(err).__name__,
                                )
                                errors["base"] = "interface_tunnel_enable_failed"

            if not errors:
                data = {
                    CONF_CONNECTOR_TYPE: self._pending_connector_type,
                    CONF_PROJECT_FILE: self._pending_project_file,
                }
                if host:
                    data.update(
                        {
                            CONF_INTERFACE_HOST: host,
                            CONF_INTERFACE_USERNAME: username,
                            CONF_INTERFACE_PASSWORD: password,
                            CONF_KNX_HOST: _knx_host_from_interface_host(host),
                            CONF_KNX_PORT: DEFAULT_KNX_PORT,
                        }
                    )
                if self._pending_connector_type == CONNECTOR_LUXORLIVING_SMARTSTART:
                    keyring_upload = _uploaded_project_id(user_input.get(CONF_KNX_SECURE_KEYRING_UPLOAD))
                    if keyring_upload:
                        try:
                            keyring_path = await async_import_uploaded_keyring_file(self.hass, keyring_upload)
                        except (ProjectFileAccessError, ValueError):
                            errors[CONF_KNX_SECURE_KEYRING_UPLOAD] = "keyring_file_access_error"
                        else:
                            data[CONF_KNX_SECURE_KEYRING] = str(keyring_path)
                    secure_user_id = user_input.get(CONF_KNX_SECURE_USER_ID)
                    if secure_user_id not in (None, ""):
                        data[CONF_KNX_SECURE_USER_ID] = int(secure_user_id)
                    for key in (CONF_KNX_SECURE_USER_PASSWORD, CONF_KNX_SECURE_DEVICE_AUTH, CONF_KNX_SECURE_KEYRING_PASSWORD):
                        value = str(user_input.get(key, ""))
                        if value:
                            data[key] = value
                    has_manual_secure = CONF_KNX_SECURE_USER_ID in data or CONF_KNX_SECURE_USER_PASSWORD in data or CONF_KNX_SECURE_DEVICE_AUTH in data
                    if has_manual_secure and not all(data.get(key) for key in (CONF_KNX_SECURE_USER_ID, CONF_KNX_SECURE_USER_PASSWORD, CONF_KNX_SECURE_DEVICE_AUTH)):
                        errors["base"] = "incomplete_secure_settings"
                    if data.get(CONF_KNX_SECURE_KEYRING) and not data.get(CONF_KNX_SECURE_KEYRING_PASSWORD):
                        errors[CONF_KNX_SECURE_KEYRING_PASSWORD] = "missing_keyring_password"
                connector_name = {
                    CONNECTOR_LUXORLIVING_IP1: "LUXORliving IP1",
                    CONNECTOR_LUXORLIVING_SMARTSTART: "LUXORliving SMARTstart",
                }.get(self._pending_connector_type, "LUXORliving")
                if not errors:
                    return self.async_create_entry(title=f"{connector_name} - {self._pending_project_name}", data=data)
        else:
            host, username, password = "", "admin", ""

        return self.async_show_form(
            step_id="luxorliving_interface",
            data_schema=_initial_interface_settings_schema(
                host, username, password, smartstart=self._pending_connector_type == CONNECTOR_LUXORLIVING_SMARTSTART
            ),
            errors=errors,
        )

    async def async_step_bluetooth_mesh(self, user_input: dict[str, Any] | None = None):
        """Import a mesh context or app export and configure a local 540 Series Connector."""
        errors: dict[str, str] = {}
        if user_input is not None:
            mesh_stack = user_input.get(CONF_MESH_STACK, DEFAULT_MESH_STACK)
            upload_id = _uploaded_project_id(user_input.get(CONF_MESH_FILE))
            if not upload_id:
                errors[CONF_MESH_FILE] = "invalid_mesh_export"
            else:
                try:
                    text = await self.hass.async_add_executor_job(_read_mesh_upload, self.hass, upload_id)
                    if mesh_stack == MESH_STACK_DEVICE_540:
                        context = await self.hass.async_add_executor_job(parse_context_json, text)
                        self._mesh_context = context
                        return await self.async_step_bluetooth_mesh_device_540()
                    self._mesh_export = await self.hass.async_add_executor_job(parse_mesh_export, text)
                except ExportError as err:
                    self._mesh_error_detail = str(err)
                    errors[CONF_MESH_FILE] = "invalid_mesh_export"
                except ContextImportError as err:
                    self._mesh_error_detail = str(err)
                    errors[CONF_MESH_FILE] = "invalid_mesh_export"
                except Exception:  # noqa: BLE001
                    LOGGER.exception("Could not read Bluetooth Mesh export")
                    errors[CONF_MESH_FILE] = "mesh_export_read_error"
                else:
                    if hasattr(self, "async_set_unique_id"):
                        await self.async_set_unique_id(_mesh_unique_id(self._mesh_export))
                        if hasattr(self, "_abort_if_unique_id_configured"):
                            self._abort_if_unique_id_configured()
                    elements = [
                        {
                            "address": element.address,
                            "name": element.name,
                            "mode": element.mode,
                            "node": node.name,
                        }
                        for node in self._mesh_export.nodes
                        for element in node.controllable
                    ]
                    try:
                        net_key, app_key = self._mesh_export.keys_for_elements(
                            [element["address"] for element in elements]
                        )
                    except ExportError:
                        errors["base"] = "mesh_elements_incompatible_keys"
                    else:
                        return self.async_create_entry(
                            title=f"540 Series - {self._mesh_export.name}",
                            data={
                                CONF_CONNECTOR_TYPE: CONNECTOR_BLUETOOTH_MESH,
                                CONF_MESH_STACK: MESH_STACK_SERIES_540,
                                CONF_MESH_NET_KEY: net_key.hex(),
                                CONF_MESH_APP_KEY: app_key.hex(),
                                CONF_MESH_IV_INDEX: self._mesh_export.iv_index,
                                CONF_MESH_SRC: _suggest_mesh_source(self.hass, self._mesh_export),
                                CONF_MESH_ELEMENTS: elements,
                            },
                            options={
                                CONF_MESH_TTL: DEFAULT_MESH_TTL,
                                CONF_MESH_RETRANSMITS: DEFAULT_MESH_RETRANSMITS,
                                CONF_MESH_IDLE_DISCONNECT: DEFAULT_MESH_IDLE_DISCONNECT,
                                CONF_MESH_POLL_INTERVAL: DEFAULT_MESH_POLL_INTERVAL,
                            },
                        )

        return self.async_show_form(
            step_id="bluetooth_mesh",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_MESH_FILE): _mesh_file_selector(),
                    vol.Required(CONF_MESH_STACK, default=DEFAULT_MESH_STACK): _mesh_stack_selector(),
                }
            ),
            errors=errors,
            description_placeholders={"error_detail": self._mesh_error_detail},
        )

    async def async_step_bluetooth_mesh_device_540(
        self, user_input: dict[str, Any] | None = None
    ):
        """Pick the proxy node to connect to (scanned or entered manually)."""
        context = self._mesh_context
        errors: dict[str, str] = {}
        if context is None:
            return await self.async_step_bluetooth_mesh()
        if user_input is None:
            ble_address = ""
        else:
            raw = str(user_input.get(CONF_MESH_BLE_ADDRESS, "")).strip()
            if raw == AUTOMATIC_BLE_ADDRESS:
                raw = ""
            ble_address = raw.upper()
            if not ble_address:
                # Automatic mode (best RSSI): empty address is the signal.
                net_key = bytes.fromhex(context.get("net_key", ""))
                if hasattr(self, "async_set_unique_id"):
                    await self.async_set_unique_id(_context_unique_id(net_key))
                    if hasattr(self, "_abort_if_unique_id_configured"):
                        self._abort_if_unique_id_configured()
                name = _context_display_name(context)
                return self.async_create_entry(
                    title=f"540 Series (device_540) - {name}",
                    data={
                        CONF_CONNECTOR_TYPE: CONNECTOR_BLUETOOTH_MESH,
                        CONF_MESH_STACK: MESH_STACK_DEVICE_540,
                        CONF_MESH_CONTEXT: context,
                        CONF_MESH_BLE_ADDRESS: "",
                        CONF_MESH_ELEMENTS: [],
                    },
                    options={
                        CONF_MESH_POLL_INTERVAL: DEFAULT_MESH_POLL_INTERVAL,
                    },
                )
            net_key = bytes.fromhex(context.get("net_key", ""))
            if hasattr(self, "async_set_unique_id"):
                await self.async_set_unique_id(_context_unique_id(net_key))
                if hasattr(self, "_abort_if_unique_id_configured"):
                    self._abort_if_unique_id_configured()
            name = _context_display_name(context)
            return self.async_create_entry(
                title=f"540 Series (device_540) - {name}",
                data={
                    CONF_CONNECTOR_TYPE: CONNECTOR_BLUETOOTH_MESH,
                    CONF_MESH_STACK: MESH_STACK_DEVICE_540,
                    CONF_MESH_CONTEXT: context,
                    CONF_MESH_BLE_ADDRESS: ble_address,
                    CONF_MESH_ELEMENTS: [],
                },
                options={
                    CONF_MESH_POLL_INTERVAL: DEFAULT_MESH_POLL_INTERVAL,
                },
            )

        return self.async_show_form(
            step_id="bluetooth_mesh_device_540",
            data_schema=_mesh_ble_address_schema(self.hass, context, ble_address),
            errors=errors,
            description_placeholders={"error_detail": self._mesh_error_detail},
        )

class LuxorLivingOptionsFlow(config_entries.OptionsFlow):
    """Handle integration options."""

    def _is_bluetooth_mesh_entry(self) -> bool:
        return (getattr(self.config_entry, "data", {}) or {}).get(CONF_CONNECTOR_TYPE) == CONNECTOR_BLUETOOTH_MESH

    def _uses_authenticated_tunnel(self) -> bool:
        """Return whether this entry supports authenticated KNX tunneling."""
        connector_type = (getattr(self.config_entry, "data", {}) or {}).get(
            CONF_CONNECTOR_TYPE, CONNECTOR_LUXORLIVING
        )
        return connector_type in {
            CONNECTOR_LUXORLIVING,
            CONNECTOR_LUXORLIVING_IP1,
        }

    def _is_smartstart_connector(self) -> bool:
        """Return whether this entry uses the SMARTstart bearer-token API."""
        return (getattr(self.config_entry, "data", {}) or {}).get(CONF_CONNECTOR_TYPE) == CONNECTOR_LUXORLIVING_SMARTSTART

    def _is_ip1_connector(self) -> bool:
        """Return whether this entry retrieves its project from an IP1 API."""
        return (getattr(self.config_entry, "data", {}) or {}).get(CONF_CONNECTOR_TYPE) == CONNECTOR_LUXORLIVING_IP1

    def _interface_credentials(self) -> tuple[str, str, str, bool]:
        return (
            _configured_interface_host(self.config_entry),
            _configured_interface_username(self.config_entry),
            _configured_interface_password(self.config_entry),
            _configured_interface_verify_ssl(self.config_entry),
        )

    async def _async_connection_state(self) -> str:
        """Return a user-facing LUXORliving interface authentication state."""
        host, username, password, verify_ssl = self._interface_credentials()
        if not host:
            return "Not configured"

        if not username or not password:
            return "Credentials not configured"
        try:
            if self._is_smartstart_connector():
                await async_check_smartstart_connection(
                    self.hass, host, username, password, verify_ssl=verify_ssl
                )
            else:
                await async_check_interface_connection(
                    self.hass, host, username, password, verify_ssl=verify_ssl
                )
        except ThebenInterfaceAuthenticationError as err:
            LOGGER.debug("LUXORliving interface authentication check failed: %s", err)
            return "Reachable (authentication failed)"
        except ThebenInterfaceError as err:
            LOGGER.debug("LUXORliving authenticated connection check failed: %s", err)
            return "Reachable (authentication check failed)"
        except Exception as err:
            LOGGER.debug("Unexpected LUXORliving authenticated connection-check failure: %s", err)
            return "Reachable (authentication check failed)"
        return "Reachable and authenticated"

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        """Show project management actions in the integration options view."""
        if self._is_bluetooth_mesh_entry():
            return self.async_show_menu(step_id="init", menu_options=["bluetooth_mesh_settings"])
        if self._is_smartstart_connector():
            return self.async_show_menu(step_id="init", menu_options=["interface_settings", "smartstart_settings", "refresh_project"])
        if self._is_ip1_connector():
            return self.async_show_menu(
                step_id="init",
                menu_options=["interface_settings", "interface_actions", "refresh_project"],
            )
        projects = await async_list_managed_project_files(self.hass)
        return self.async_show_menu(
            step_id="init",
            menu_options=_project_flow_menu_options(
                projects, has_authenticated_tunnel=self._uses_authenticated_tunnel()
            ),
        )

    async def async_step_smartstart_settings(self, user_input: dict[str, Any] | None = None):
        """Configure the SMARTstart HTTP bulk polling interval."""
        current = getattr(self.config_entry, "options", {}) or {}
        if user_input is not None:
            return self.async_create_entry(title="", data=_updated_options(self.config_entry, **user_input))
        return self.async_show_form(
            step_id="smartstart_settings",
            data_schema=vol.Schema({
                vol.Optional(CONF_SMARTSTART_POLL_INTERVAL, default=current.get(CONF_SMARTSTART_POLL_INTERVAL, DEFAULT_SMARTSTART_POLL_INTERVAL)): vol.All(int, vol.Range(min=1, max=3600)),
            }),
            errors={},
        )

    async def async_step_bluetooth_mesh_settings(self, user_input: dict[str, Any] | None = None):
        """Configure 540 Series Connector radio behaviour."""
        current = getattr(self.config_entry, "options", {}) or {}
        if user_input is not None:
            return self.async_create_entry(title="", data=_updated_options(self.config_entry, **user_input))
        return self.async_show_form(
            step_id="bluetooth_mesh_settings",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_MESH_TTL, default=current.get(CONF_MESH_TTL, DEFAULT_MESH_TTL)): vol.All(
                        int, vol.Range(min=0, max=127)
                    ),
                    vol.Optional(
                        CONF_MESH_RETRANSMITS,
                        default=current.get(CONF_MESH_RETRANSMITS, DEFAULT_MESH_RETRANSMITS),
                    ): vol.All(int, vol.Range(min=1, max=6)),
                    vol.Optional(
                        CONF_MESH_IDLE_DISCONNECT,
                        default=current.get(CONF_MESH_IDLE_DISCONNECT, DEFAULT_MESH_IDLE_DISCONNECT),
                    ): vol.All(int, vol.Range(min=0, max=600)),
                    vol.Optional(
                        CONF_MESH_POLL_INTERVAL,
                        default=current.get(CONF_MESH_POLL_INTERVAL, DEFAULT_MESH_POLL_INTERVAL),
                    ): vol.All(int, vol.Range(min=0, max=3600)),
                }
            ),
            errors={},
        )

    async def async_step_interface_settings(self, user_input: dict[str, Any] | None = None):
        """Configure LUXORliving IP1 or SMARTstart interface access settings."""
        if user_input is not None:
            interface_host = str(user_input.get(CONF_INTERFACE_HOST, "")).strip()
            interface_username = str(user_input.get(CONF_INTERFACE_USERNAME, "admin")).strip() or "admin"
            interface_password = str(user_input.get(CONF_INTERFACE_PASSWORD, ""))
            data = _updated_options(
                self.config_entry,
                **{
                    CONF_INTERFACE_HOST: interface_host,
                    CONF_INTERFACE_USERNAME: interface_username,
                    CONF_INTERFACE_PASSWORD: interface_password,
                },
            )
            if interface_host:
                if not self._is_smartstart_connector():
                    data[CONF_KNX_HOST] = _knx_host_from_interface_host(interface_host)
                    data[CONF_KNX_PORT] = DEFAULT_KNX_PORT
            return self.async_create_entry(title="", data=data)

        current_host = _configured_interface_host(self.config_entry)
        current_username = _configured_interface_username(self.config_entry)
        current_password = _configured_interface_password(self.config_entry)
        connection_state = await self._async_connection_state()
        return self.async_show_form(
            step_id="interface_settings",
            data_schema=_interface_settings_schema(
                current_host,
                current_username,
                current_password,
                smartstart=False,
            ),
            errors={},
            description_placeholders={"connection_state": connection_state},
        )

    async def async_step_interface_actions(self, user_input: dict[str, Any] | None = None):
        """Show available authenticated interface actions."""
        if not self._uses_authenticated_tunnel():
            return await self.async_step_init()
        return self.async_show_menu(
            step_id="interface_actions",
            menu_options=["check_tunnel_status", "enable_tunnel", "disable_tunnel"],
        )

    async def async_step_check_tunnel_status(self, user_input: dict[str, Any] | None = None):
        """Check the authenticated tunneling status on the LUXORliving interface."""
        return await self._async_run_interface_action("check_tunnel_status")

    async def async_step_enable_tunnel(self, user_input: dict[str, Any] | None = None):
        """Enable authenticated tunneling on the LUXORliving interface."""
        return await self._async_run_interface_action("enable_tunnel")

    async def async_step_disable_tunnel(self, user_input: dict[str, Any] | None = None):
        """Disable authenticated tunneling on the LUXORliving interface."""
        return await self._async_run_interface_action("disable_tunnel")

    async def _async_run_interface_action(self, action: str):
        """Execute an authenticated LUXORliving interface action and return to its menu.

        Interface actions do not modify config-entry options. Ending an options
        flow with ``async_create_entry`` therefore causes Home Assistant to show
        an unnecessary "operation saved" dialog. Keep the flow open instead.
        """
        host, username, password, verify_ssl = self._interface_credentials()
        if not host or not username or password == "":
            return self.async_show_form(
                step_id="interface_settings",
                data_schema=_interface_settings_schema(host, username, password),
                errors={"base": "missing_interface_settings"},
            )

        try:
            if action == "check_tunnel_status":
                status = await async_get_interface_tunnel_status(
                    self.hass, host, username, password, verify_ssl=verify_ssl
                )
                LOGGER.info("LUXORliving authenticated tunneling is %s", "enabled" if status.enabled else "disabled")
            elif action == "enable_tunnel":
                await async_set_interface_tunnel_enabled(
                    self.hass, host, username, password, True, verify_ssl=verify_ssl
                )
                LOGGER.info("LUXORliving authenticated tunneling was enabled")
            elif action == "disable_tunnel":
                await async_set_interface_tunnel_enabled(
                    self.hass, host, username, password, False, verify_ssl=verify_ssl
                )
                LOGGER.info("LUXORliving authenticated tunneling was disabled")
            else:
                LOGGER.warning("Unsupported LUXORliving interface action: %s", action)
        except Exception as err:
            LOGGER.debug("LUXORliving interface action %s failed: %s", action, err, exc_info=True)
            return self.async_show_form(
                step_id="interface_actions",
                data_schema=vol.Schema({}),
                errors={"base": "interface_request_failed"},
            )

        return await self.async_step_interface_actions()

    async def async_step_refresh_project(self, user_input: dict[str, Any] | None = None):
        """Reload the API project on demand without exposing an upload path."""
        await self.hass.config_entries.async_reload(self.config_entry.entry_id)
        return await self.async_step_init()

    async def async_step_upload_project(self, user_input: dict[str, Any] | None = None):
        """Import a project file from the Home Assistant config directory."""
        errors: dict[str, str] = {}

        if user_input is not None:
            uploaded_project_id = _uploaded_project_id(user_input.get(CONF_PROJECT_UPLOAD))
            if uploaded_project_id:
                try:
                    resolved_path, project_name = await async_import_uploaded_project_file(
                        self.hass, uploaded_project_id, self.config_entry.data.get(CONF_CONNECTOR_TYPE)
                    )
                except ProjectFileAccessError:
                    errors[CONF_PROJECT_UPLOAD] = "project_file_access_error"
                except ValueError:
                    errors[CONF_PROJECT_UPLOAD] = "invalid_project_file"
                else:
                    self._update_entry_title(project_name)
                    return self.async_create_entry(
                        title="",
                        data=_updated_options(self.config_entry, **{CONF_PROJECT_FILE: str(resolved_path)}),
                    )
            else:
                errors[CONF_PROJECT_UPLOAD] = "invalid_path"

        return self.async_show_form(
            step_id="upload_project",
            data_schema=_combined_project_schema([]),
            errors=errors,
        )

    async def async_step_select_project(self, user_input: dict[str, Any] | None = None):
        """Select one of the managed project files."""
        errors: dict[str, str] = {}

        if user_input is not None:
            selected_project = _selected_project_filename(user_input.get(CONF_PROJECT_SELECTION))
            if not selected_project:
                errors[CONF_PROJECT_SELECTION] = "invalid_path"
            else:
                try:
                    resolved_path, project_name = await async_select_managed_project_file(
                        self.hass, selected_project, self.config_entry.data.get(CONF_CONNECTOR_TYPE)
                    )
                except FileNotFoundError:
                    errors[CONF_PROJECT_SELECTION] = "invalid_path"
                except ValueError:
                    errors[CONF_PROJECT_SELECTION] = "invalid_project_file"
                else:
                    self._update_entry_title(project_name)
                    return self.async_create_entry(
                        title="",
                        data=_updated_options(self.config_entry, **{CONF_PROJECT_FILE: str(resolved_path)}),
                    )

        projects = await async_list_managed_project_files(self.hass, self.config_entry.data.get(CONF_CONNECTOR_TYPE))
        current_path = _configured_project_path(self.config_entry)
        return self.async_show_form(
            step_id="select_project",
            data_schema=_selection_project_schema(projects, CONF_PROJECT_SELECTION, current_path),
            errors=errors,
        )

    async def async_step_delete_project(self, user_input: dict[str, Any] | None = None):
        """Delete a managed project file."""
        errors: dict[str, str] = {}

        if user_input is not None:
            selected_project = _selected_project_filename(user_input.get(CONF_PROJECT_DELETE))
            if not selected_project:
                errors[CONF_PROJECT_DELETE] = "invalid_path"
            else:
                try:
                    deleted_path = await async_delete_managed_project_file(
                        self.hass, selected_project, self.config_entry.data.get(CONF_CONNECTOR_TYPE)
                    )
                except FileNotFoundError:
                    errors[CONF_PROJECT_DELETE] = "invalid_path"
                else:
                    data = _updated_options(self.config_entry)
                    configured_path = _configured_project_path(self.config_entry)
                    if configured_path and Path(configured_path).resolve() == deleted_path.resolve():
                        data[CONF_PROJECT_FILE] = ""
                        self._update_entry_title(DEFAULT_ENTRY_TITLE)
                    return self.async_create_entry(title="", data=data)

        projects = await async_list_managed_project_files(self.hass, self.config_entry.data.get(CONF_CONNECTOR_TYPE))
        return self.async_show_form(
            step_id="delete_project",
            data_schema=_selection_project_schema(projects, CONF_PROJECT_DELETE),
            errors=errors,
        )

    async def async_step_clear_project(self, user_input: dict[str, Any] | None = None):
        """Clear the active project without deleting imported files."""
        self._update_entry_title(DEFAULT_ENTRY_TITLE)
        return self.async_create_entry(
            title="",
            data=_updated_options(self.config_entry, **{CONF_PROJECT_FILE: ""}),
        )

    def _update_entry_title(self, title: str) -> None:
        if hasattr(self.hass, "config_entries") and hasattr(self.hass.config_entries, "async_update_entry"):
            connector_name = {
                CONNECTOR_LUXORLIVING_IP1: "LUXORliving IP1",
                CONNECTOR_LUXORLIVING_SMARTSTART: "LUXORliving SMARTstart",
            }.get((getattr(self.config_entry, "data", {}) or {}).get(CONF_CONNECTOR_TYPE))
            if connector_name and title != DEFAULT_ENTRY_TITLE:
                title = f"{connector_name} - {title}"
            self.hass.config_entries.async_update_entry(self.config_entry, title=title)
