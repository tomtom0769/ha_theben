"""Main runtime module for the Theben Home Assistant integration."""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import partial
import filecmp
import hashlib
import logging
import os
from pathlib import Path
import re
import shutil
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4
import xml.etree.ElementTree as ET

try:
    from homeassistant.components.file_upload import process_uploaded_file
except ImportError:  # pragma: no cover - only used in unit tests without Home Assistant
    process_uploaded_file = None  # type: ignore[assignment]

from .const import (
    CONF_PROJECT_DELETE,
    CONF_PROJECT_FILE,
    CONF_INTERFACE_HOST,
    CONF_INTERFACE_PASSWORD,
    CONF_INTERFACE_USERNAME,
    CONF_INTERFACE_VERIFY_SSL,
    CONF_SMARTSTART_POLL_INTERVAL,
    DEFAULT_SMARTSTART_POLL_INTERVAL,
    CONF_KNX_HOST,
    CONF_KNX_PORT,
    CONF_KNX_SECURE_DEVICE_AUTH,
    CONF_KNX_SECURE_KEYRING,
    CONF_KNX_SECURE_KEYRING_PASSWORD,
    CONF_KNX_SECURE_USER_ID,
    CONF_KNX_SECURE_USER_PASSWORD,
    DEFAULT_KNX_PORT,
    CONF_CONNECTOR_TYPE,
    CONNECTOR_BLUETOOTH_MESH,
    CONNECTOR_LUXORLIVING,
    CONNECTOR_LUXORLIVING_IP1,
    CONNECTOR_LUXORLIVING_SMARTSTART,
    CONF_MESH_APP_KEY,
    CONF_MESH_ELEMENTS,
    CONF_MESH_IDLE_DISCONNECT,
    CONF_MESH_POLL_INTERVAL,
    CONF_MESH_IV_INDEX,
    CONF_MESH_NET_KEY,
    CONF_MESH_RETRANSMITS,
    CONF_MESH_SRC,
    CONF_MESH_TTL,
    CONF_MESH_STACK,
    CONF_MESH_CONTEXT,
    CONF_MESH_BLE_ADDRESS,
    MESH_STACK_DEVICE_540,
    DEFAULT_MESH_STACK,
    DEVICE_540_COORDINATOR,
    DEFAULT_MESH_IDLE_DISCONNECT,
    DEFAULT_MESH_POLL_INTERVAL,
    DEFAULT_MESH_RETRANSMITS,
    DEFAULT_MESH_TTL,
    CONF_PROJECT_SELECTION,
    CONF_PROJECT_UPLOAD,
    DOMAIN,
    PLATFORMS,
    PROJECT_STORAGE_DIRS,
    RUNTIME_DATA,
    MESH_COORDINATOR,
)
from .knx import IKNXInterface, KNXInterface, KNXInterfaceConfig
from .luxor_living.interface import (
    ThebenTunnelStatus,
    check_theben_interface_connection,
    check_theben_interface_reachability,
    get_theben_tunnel_status,
    get_theben_interface_project,
    set_theben_tunnel_enabled,
)
from .lxtools.ip1_client import IP1ConnectionError
from .smartstart.interface import (
    check_smartstart_connection,
)
from .smartstart.transport import SmartstartDatapointTransport
from .lxtools.connection_info import ConnectionInfo
from .lxtools.smartstart_client import AsyncSmartstartClient, SmartstartConnectionError
from .lxtools.homeassistant import (
    ExtractionDiagnostics,
    HomeAssistantProject,
    extract_homeassistant_entities,
    homeassistant_entities_to_knx_config,
    parse_luxor_project_to_homeassistant_entities,
    parse_luxor_project_to_knx_config,
)
from .lxtools.models import Project
from .lxtools.parser import parse_lxp, parse_lxp_text

LOGGER = logging.getLogger(__name__)


class ProjectFileAccessError(ValueError):
    """Raised when a project file cannot be read or copied."""


@dataclass
class LuxorLivingRuntimeData:
    """Runtime data cached per config entry."""

    entry_id: str
    title: str
    project_file: Path | None
    project: HomeAssistantProject
    knx_interface: IKNXInterface | None = None
    datapoint_transport: Any | None = None


def _knx_host_from_interface_host(host: str) -> str:
    """Extract the KNXnet/IP gateway hostname from a REST interface URL."""
    value = host.strip()
    parsed = urlsplit(value if "://" in value else f"//{value}")
    if not parsed.hostname:
        raise ValueError("invalid KNX gateway host")
    return parsed.hostname


def _knx_interface_config(entry: Any) -> KNXInterfaceConfig | None:
    """Build per-entry tunneling settings from persisted connector data."""
    if _configured_connector_type(entry) == CONNECTOR_LUXORLIVING_SMARTSTART:
        return None
    data = getattr(entry, "data", {}) or {}
    options = getattr(entry, "options", {}) or {}
    host = str(options.get(CONF_KNX_HOST, data.get(CONF_KNX_HOST, ""))).strip()
    if not host:
        interface_host = str(options.get(CONF_INTERFACE_HOST, data.get(CONF_INTERFACE_HOST, ""))).strip()
        if not interface_host:
            return None
        host = _knx_host_from_interface_host(interface_host)
    secure_options = False
    return KNXInterfaceConfig(
        host=host,
        port=int(options.get(CONF_KNX_PORT, data.get(CONF_KNX_PORT, DEFAULT_KNX_PORT))),
        secure_user_id=(
            int(options.get(CONF_KNX_SECURE_USER_ID, data.get(CONF_KNX_SECURE_USER_ID)))
            if secure_options and options.get(CONF_KNX_SECURE_USER_ID, data.get(CONF_KNX_SECURE_USER_ID)) not in (None, "")
            else None
        ),
        secure_user_password=(
            str(options.get(CONF_KNX_SECURE_USER_PASSWORD, data.get(CONF_KNX_SECURE_USER_PASSWORD, ""))) or None
            if secure_options else None
        ),
        secure_device_authentication_password=(
            str(options.get(CONF_KNX_SECURE_DEVICE_AUTH, data.get(CONF_KNX_SECURE_DEVICE_AUTH, ""))) or None
            if secure_options else None
        ),
        secure_keyring_path=(
            str(options.get(CONF_KNX_SECURE_KEYRING, data.get(CONF_KNX_SECURE_KEYRING, ""))) or None
            if secure_options else None
        ),
        secure_keyring_password=(
            str(options.get(CONF_KNX_SECURE_KEYRING_PASSWORD, data.get(CONF_KNX_SECURE_KEYRING_PASSWORD, ""))) or None
            if secure_options else None
        ),
    )


async def _async_ensure_authenticated_tunnel(hass: Any, entry: Any) -> bool:
    """Enable the configured connector's KNX tunneling before xknx connects."""
    data = getattr(entry, "data", {}) or {}
    options = getattr(entry, "options", {}) or {}
    host = str(options.get(CONF_INTERFACE_HOST, data.get(CONF_INTERFACE_HOST, ""))).strip()
    password = str(options.get(CONF_INTERFACE_PASSWORD, data.get(CONF_INTERFACE_PASSWORD, "")))
    if not host:
        return True
    if not password:
        LOGGER.error("LUXORliving interface credentials are missing for %s", entry.entry_id)
        return False
    username = str(options.get(CONF_INTERFACE_USERNAME, data.get(CONF_INTERFACE_USERNAME, "admin"))).strip() or "admin"
    try:
        await async_set_interface_tunnel_enabled(hass, host, username, password, True, verify_ssl=False)
    except Exception as err:  # noqa: BLE001 - connector REST errors are transport-specific
        LOGGER.warning("Unable to enable LUXORliving tunneling for %s (%s)", entry.entry_id, type(err).__name__)
        return False
    return True


def _configured_project_file(entry: Any) -> str | None:
    """Return the configured project file path from entry options or data."""
    options = getattr(entry, "options", {}) or {}
    data = getattr(entry, "data", {}) or {}
    value = options.get(CONF_PROJECT_FILE, data.get(CONF_PROJECT_FILE))
    if value is None:
        return None
    project_file = str(value).strip()
    return project_file or None


def _configured_connector_type(entry: Any) -> str:
    """Return an entry's connector type; old entries are LUXORliving entries."""
    data = getattr(entry, "data", {}) or {}
    return str(data.get(CONF_CONNECTOR_TYPE, CONNECTOR_LUXORLIVING))


def _configured_interface_host(entry: Any) -> str:
    """Return the interface host from options or entry data."""
    data = getattr(entry, "data", {}) or {}
    options = getattr(entry, "options", {}) or {}
    return str(options.get(CONF_INTERFACE_HOST, data.get(CONF_INTERFACE_HOST, ""))).strip()


def _smartstart_cache_path(hass: Any, entry_id: str, host: str) -> Path:
    endpoint_id = hashlib.sha256(host.strip().casefold().encode()).hexdigest()[:12]
    config_path = getattr(getattr(hass, "config", None), "path", None)
    filename = f"{entry_id}-{endpoint_id}.lxp"
    return Path(config_path("theben", "luxorliving_smartstart", filename)) if callable(config_path) else Path("theben/luxorliving_smartstart") / filename


def _ip1_cache_path(hass: Any, entry_id: str, host: str) -> Path:
    endpoint_id = hashlib.sha256(host.strip().casefold().encode()).hexdigest()[:12]
    config_path = getattr(getattr(hass, "config", None), "path", None)
    filename = f"{entry_id}-{endpoint_id}.lxp"
    return Path(config_path("theben", "luxorliving_ip1", filename)) if callable(config_path) else Path("theben/luxorliving_ip1") / filename


def _sanitize_project_xml(xml: str) -> str:
    """Discard credential material before a gateway project reaches disk."""
    root = ET.fromstring(xml)
    sensitive = ("secure", "toolkey", "keyring", "certificate", "cert", "privatekey", "password", "secret")
    for key in list(root.attrib):
        if any(word in key.casefold() for word in sensitive):
            del root.attrib[key]
    for parent in root.iter():
        for child in list(parent):
            if any(word in child.tag.casefold() for word in sensitive):
                parent.remove(child)
                continue
            for key in list(child.attrib):
                if any(word in key.casefold() for word in sensitive):
                    del child.attrib[key]
    return ET.tostring(root, encoding="unicode")


def _write_private_project_cache(path: Path, xml: str) -> None:
    """Atomically write a sanitized project cache with owner-only permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(xml, encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(path)


async def _async_smartstart_project(hass: Any, entry: Any, client: AsyncSmartstartClient) -> tuple[HomeAssistantProject, str]:
    """Fetch and cache a sanitized API project, falling back while offline."""
    data = getattr(entry, "data", {}) or {}
    options = getattr(entry, "options", {}) or {}
    host = str(options.get(CONF_INTERFACE_HOST, data.get(CONF_INTERFACE_HOST, "")))
    cache_path = _smartstart_cache_path(hass, entry.entry_id, host)
    try:
        raw_xml = await client.async_get_project()
        sanitized_xml = _sanitize_project_xml(raw_xml)
        parsed = parse_lxp_text(sanitized_xml)
        executor = getattr(hass, "async_add_executor_job", None)
        if callable(executor):
            await executor(_write_private_project_cache, cache_path, sanitized_xml)
        else:
            _write_private_project_cache(cache_path, sanitized_xml)
        return _smartstart_safe_project(extract_homeassistant_entities(parsed)), parsed.name
    except SmartstartConnectionError:
        if not cache_path.is_file():
            raise
        parsed = parse_lxp(cache_path)
        return _smartstart_safe_project(extract_homeassistant_entities(parsed)), parsed.name


async def _async_ip1_project(hass: Any, entry: Any) -> tuple[HomeAssistantProject, str]:
    """Fetch and privately cache the authenticated IP1 project."""
    data = getattr(entry, "data", {}) or {}
    options = getattr(entry, "options", {}) or {}
    host = str(options.get(CONF_INTERFACE_HOST, data.get(CONF_INTERFACE_HOST, "")))
    username = str(options.get(CONF_INTERFACE_USERNAME, data.get(CONF_INTERFACE_USERNAME, "admin")))
    password = str(options.get(CONF_INTERFACE_PASSWORD, data.get(CONF_INTERFACE_PASSWORD, "")))
    cache_path = _ip1_cache_path(hass, entry.entry_id, host)
    try:
        request = partial(
            get_theben_interface_project, host, username, password, verify_ssl=False
        )
        executor = getattr(hass, "async_add_executor_job", None)
        raw_xml = await executor(request) if callable(executor) else request()
        sanitized_xml = _sanitize_project_xml(raw_xml)
        parsed = parse_lxp_text(sanitized_xml)
        if callable(executor):
            await executor(_write_private_project_cache, cache_path, sanitized_xml)
        else:
            _write_private_project_cache(cache_path, sanitized_xml)
    except IP1ConnectionError:
        if not cache_path.is_file():
            raise
        parsed = parse_lxp(cache_path)
    return extract_homeassistant_entities(parsed), parsed.name


def _smartstart_safe_project(project: HomeAssistantProject) -> HomeAssistantProject:
    """Limit REST entities to the two codecs documented by SMARTstart."""
    project.lights = [replace(light, color_address=None, color_state_address=None, color_value_type=None) for light in project.lights]
    # The API documents neither scalar sensor/weather codecs nor colour command
    # values. Temperature objects use the native float representation verified
    # against SMARTstart and can safely remain available.
    project.weather.clear()
    project.sensors.clear()
    return project


async def _async_reload_entry(hass: Any, entry: Any) -> None:
    """Reload a config entry after its options change."""
    await hass.config_entries.async_reload(entry.entry_id)


def _load_validated_project(path: str | Path) -> tuple[Path, Project, str]:
    """Validate and parse a configured LXP project file once."""
    project_file = Path(path).expanduser().resolve()
    if not project_file.is_file():
        raise FileNotFoundError(project_file)
    if project_file.suffix.lower() != ".lxp":
        raise ValueError("invalid_extension")

    try:
        project = parse_lxp(project_file)
    except ET.ParseError as err:
        raise ValueError("invalid_project_file") from err
    except OSError as err:
        raise ProjectFileAccessError("project_file_access_error") from err

    return project_file, project, project.name or project_file.stem


def inspect_project_file(path: str | Path) -> tuple[Path, str]:
    """Validate an LXP project file and return its resolved path and project name."""
    project_file, project, project_name = _load_validated_project(path)
    return project_file, project_name


def _safe_project_filename(project_name: str, source: Path) -> str:
    """Return a filesystem-safe managed project filename."""
    seed = project_name or source.stem
    slug = re.sub(r"[^a-zA-Z0-9_.-]+", "_", seed).strip("._-")
    return f"{slug or 'luxorliving_project'}.lxp"


def _project_storage_dir(hass: Any, connector_type: str = CONNECTOR_LUXORLIVING_IP1) -> Path:
    """Return the managed project storage directory for uploaded LXP files."""
    storage_dir = PROJECT_STORAGE_DIRS.get(connector_type, PROJECT_STORAGE_DIRS[CONNECTOR_LUXORLIVING_IP1])
    config = getattr(hass, "config", None)
    config_path = getattr(config, "path", None)
    if callable(config_path):
        return Path(config_path(*storage_dir.split("/")))
    return Path(storage_dir)


def _secure_keyring_storage_dir(hass: Any) -> Path:
    """Return private SMARTstart storage for uploaded ETS keyrings."""
    return _project_storage_dir(hass, CONNECTOR_LUXORLIVING_SMARTSTART) / "secure"


def _import_uploaded_keyring(hass: Any, upload_id: str, storage_dir: str | Path) -> Path:
    """Atomically move an ETS keyring from HA upload storage into private storage."""
    try:
        UUID(str(upload_id))
    except (AttributeError, TypeError, ValueError) as err:
        raise ValueError("invalid_uploaded_file") from err
    if process_uploaded_file is None:
        raise ProjectFileAccessError("file_upload_unavailable")

    destination_dir = Path(storage_dir)
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = destination_dir / f"{uuid4().hex}.knxkeys"
    temporary = destination_dir / f".{uuid4().hex}.tmp"
    try:
        with process_uploaded_file(hass, str(upload_id)) as source_path:
            source = Path(source_path)
            if source.suffix.lower() != ".knxkeys" or not source.is_file():
                raise ValueError("invalid_keyring_file")
            shutil.copyfile(source, temporary)
        os.chmod(temporary, 0o600)
        with temporary.open("rb") as keyring_file:
            os.fsync(keyring_file.fileno())
        os.replace(temporary, destination)
        directory_fd = os.open(destination_dir, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except OSError as err:
        temporary.unlink(missing_ok=True)
        raise ProjectFileAccessError("keyring_file_access_error") from err
    return destination


def _copy_validated_project(source_path: str | Path, storage_dir: str | Path) -> tuple[Path, str]:
    """Validate a local LXP file and copy it into managed integration storage."""
    source_path, _project, project_name = _load_validated_project(source_path)
    destination_dir = Path(storage_dir)
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = _unique_managed_project_path(source_path, destination_dir, project_name)
    if source_path != destination:
        try:
            shutil.copy2(source_path, destination)
        except OSError as err:
            raise ProjectFileAccessError("project_file_access_error") from err
    return destination, project_name


def _import_uploaded_project(hass: Any, upload_id: str, storage_dir: str | Path) -> tuple[Path, str]:
    """Consume a Home Assistant FileSelector upload and copy it into managed storage."""
    try:
        UUID(str(upload_id))
    except (AttributeError, TypeError, ValueError) as err:
        raise ValueError("invalid_uploaded_file") from err

    if process_uploaded_file is None:
        raise ProjectFileAccessError("file_upload_unavailable")

    try:
        with process_uploaded_file(hass, str(upload_id)) as source_path:
            return _copy_validated_project(source_path, storage_dir)
    except ProjectFileAccessError:
        raise
    except OSError as err:
        raise ProjectFileAccessError("project_file_access_error") from err


def _list_managed_project_files(storage_dir: str | Path) -> list[str]:
    """Return uploaded/managed project filenames available for selection."""
    storage_path = Path(storage_dir)
    if not storage_path.is_dir():
        return []
    return sorted(path.name for path in storage_path.iterdir() if path.is_file() and path.suffix.lower() == ".lxp")


def list_managed_project_files(hass: Any) -> list[str]:
    """Return uploaded/managed project filenames available for selection."""
    return _list_managed_project_files(_project_storage_dir(hass))


def _resolve_managed_project(selection: str, storage_dir: str | Path) -> Path:
    """Resolve a selected managed project filename safely within storage."""
    selected = str(selection).strip()
    if not selected:
        raise FileNotFoundError(selection)

    storage_path = Path(storage_dir).resolve()
    candidate = Path(selected)
    if not candidate.is_absolute():
        candidate = storage_path / candidate
    candidate = candidate.resolve()

    if not candidate.is_relative_to(storage_path):
        raise FileNotFoundError(selection)
    if not candidate.is_file():
        raise FileNotFoundError(selection)
    return candidate


def _select_validated_project(selection: str, storage_dir: str | Path) -> tuple[Path, str]:
    """Validate a selected managed project file."""
    project_file = _resolve_managed_project(selection, storage_dir)
    resolved_path, _project, project_name = _load_validated_project(project_file)
    return resolved_path, project_name


def _delete_managed_project(selection: str, storage_dir: str | Path) -> Path:
    """Delete a selected managed project file."""
    project_file = _resolve_managed_project(selection, storage_dir)
    project_file.unlink()
    return project_file


def _unique_managed_project_path(source_path: Path, destination_dir: Path, project_name: str) -> Path:
    """Return a collision-safe destination path for a managed project file."""
    base_name = _safe_project_filename(project_name, source_path)
    base_destination = (destination_dir / base_name).resolve()
    if source_path == base_destination:
        return base_destination

    stem = base_destination.stem
    suffix = base_destination.suffix
    candidate = base_destination
    counter = 2

    while candidate.exists():
        try:
            if filecmp.cmp(source_path, candidate, shallow=False):
                return candidate
        except OSError:
            pass
        candidate = (destination_dir / f"{stem}_{counter}{suffix}").resolve()
        counter += 1

    return candidate


async def async_load_validated_project(hass: Any, path: str | Path) -> tuple[Path, Project, str]:
    """Validate and parse an LXP project file outside Home Assistant's event loop."""
    async_add_executor_job = getattr(hass, "async_add_executor_job", None)
    if callable(async_add_executor_job):
        return await async_add_executor_job(_load_validated_project, path)
    return _load_validated_project(path)


async def async_import_uploaded_project_file(
    hass: Any, upload_id: str, connector_type: str = CONNECTOR_LUXORLIVING_IP1
) -> tuple[Path, str]:
    """Import a browser-uploaded FileSelector value into managed storage.

    ``process_uploaded_file`` removes the temporary Home Assistant upload after this
    function copies and validates it, so its context must run in an executor job.
    """
    storage_dir = _project_storage_dir(hass, connector_type)
    async_add_executor_job = getattr(hass, "async_add_executor_job", None)
    if callable(async_add_executor_job):
        return await async_add_executor_job(_import_uploaded_project, hass, upload_id, storage_dir)
    return _import_uploaded_project(hass, upload_id, storage_dir)


async def async_import_uploaded_keyring_file(hass: Any, upload_id: str) -> Path:
    """Persist a SMARTstart ETS keyring without exposing its contents in logs."""
    storage_dir = _secure_keyring_storage_dir(hass)
    async_add_executor_job = getattr(hass, "async_add_executor_job", None)
    if callable(async_add_executor_job):
        return await async_add_executor_job(_import_uploaded_keyring, hass, upload_id, storage_dir)
    return _import_uploaded_keyring(hass, upload_id, storage_dir)


async def async_select_managed_project_file(
    hass: Any, selection: str, connector_type: str = CONNECTOR_LUXORLIVING_IP1
) -> tuple[Path, str]:
    """Validate a selected managed project file and return its path and name."""
    storage_dir = _project_storage_dir(hass, connector_type)
    async_add_executor_job = getattr(hass, "async_add_executor_job", None)
    if callable(async_add_executor_job):
        return await async_add_executor_job(_select_validated_project, selection, storage_dir)
    return _select_validated_project(selection, storage_dir)


async def async_list_managed_project_files(
    hass: Any, connector_type: str = CONNECTOR_LUXORLIVING_IP1
) -> list[str]:
    """Return uploaded/managed project filenames without blocking the event loop."""
    storage_dir = _project_storage_dir(hass, connector_type)
    async_add_executor_job = getattr(hass, "async_add_executor_job", None)
    if callable(async_add_executor_job):
        return await async_add_executor_job(_list_managed_project_files, storage_dir)
    return _list_managed_project_files(storage_dir)


async def async_delete_managed_project_file(
    hass: Any, selection: str, connector_type: str = CONNECTOR_LUXORLIVING_IP1
) -> Path:
    """Delete a selected managed project file."""
    storage_dir = _project_storage_dir(hass, connector_type)
    async_add_executor_job = getattr(hass, "async_add_executor_job", None)
    if callable(async_add_executor_job):
        return await async_add_executor_job(_delete_managed_project, selection, storage_dir)
    return _delete_managed_project(selection, storage_dir)


async def async_inspect_project_file(hass: Any, path: str | Path) -> tuple[Path, str]:
    """Validate an LXP project file asynchronously and return its path and name."""
    project_file, _project, project_name = await async_load_validated_project(hass, path)
    return project_file, project_name


async def async_get_interface_tunnel_status(
    hass: Any,
    host: str,
    username: str,
    password: str,
    verify_ssl: bool = True,
) -> ThebenTunnelStatus:
    """Fetch the current authenticated tunneling status from the IP1 interface."""
    async_add_executor_job = getattr(hass, "async_add_executor_job", None)
    if callable(async_add_executor_job):
        request = partial(get_theben_tunnel_status, host, username, password, verify_ssl=verify_ssl)
        return await async_add_executor_job(request)
    return get_theben_tunnel_status(host, username, password, verify_ssl=verify_ssl)


async def async_check_interface_connection(
    hass: Any,
    host: str,
    username: str,
    password: str,
    verify_ssl: bool = True,
) -> None:
    """Verify IP1 connectivity and credentials without tunnel permission."""
    async_add_executor_job = getattr(hass, "async_add_executor_job", None)
    if callable(async_add_executor_job):
        request = partial(check_theben_interface_connection, host, username, password, verify_ssl=verify_ssl)
        await async_add_executor_job(request)
        return
    check_theben_interface_connection(host, username, password, verify_ssl=verify_ssl)


async def async_get_interface_project(
    hass: Any,
    host: str,
    username: str,
    password: str,
    verify_ssl: bool = True,
) -> str:
    """Download the active project from an authenticated IP1."""
    request = partial(get_theben_interface_project, host, username, password, verify_ssl=verify_ssl)
    executor = getattr(hass, "async_add_executor_job", None)
    return await executor(request) if callable(executor) else request()


async def async_check_interface_reachability(
    hass: Any,
    host: str,
    verify_ssl: bool = True,
) -> None:
    """Verify that the configured IP1 HTTP(S) endpoint is reachable."""
    async_add_executor_job = getattr(hass, "async_add_executor_job", None)
    if callable(async_add_executor_job):
        request = partial(check_theben_interface_reachability, host, verify_ssl=verify_ssl)
        await async_add_executor_job(request)
        return
    check_theben_interface_reachability(host, verify_ssl=verify_ssl)


async def async_set_interface_tunnel_enabled(
    hass: Any,
    host: str,
    username: str,
    password: str,
    enabled: bool,
    verify_ssl: bool = True,
) -> ThebenTunnelStatus:
    """Enable or disable authenticated tunneling on the IP1 interface."""
    async_add_executor_job = getattr(hass, "async_add_executor_job", None)
    if callable(async_add_executor_job):
        request = partial(set_theben_tunnel_enabled, host, username, password, enabled, verify_ssl=verify_ssl)
        return await async_add_executor_job(request)
    return set_theben_tunnel_enabled(host, username, password, enabled, verify_ssl=verify_ssl)


async def async_check_smartstart_connection(
    hass: Any,
    host: str,
    username: str,
    password: str,
    verify_ssl: bool = False,
) -> None:
    """Verify SMARTstart credentials using its bearer-token API."""
    async_add_executor_job = getattr(hass, "async_add_executor_job", None)
    if callable(async_add_executor_job):
        request = partial(check_smartstart_connection, host, username, password, verify_ssl=verify_ssl)
        await async_add_executor_job(request)
        return
    check_smartstart_connection(host, username, password, verify_ssl=verify_ssl)


def _log_project_diagnostics(diagnostics: ExtractionDiagnostics) -> None:
    """Log project constructs that were ignored during entity extraction."""
    if diagnostics.unsupported_function_types:
        LOGGER.warning(
            "Unsupported LUXORliving function types ignored: %s",
            diagnostics.unsupported_function_types,
        )
    if diagnostics.missing_actuator_refs:
        LOGGER.warning(
            "LUXORliving functions referenced missing actuator channels: %s",
            sorted(set(diagnostics.missing_actuator_refs)),
        )
    if diagnostics.unknown_datapoint_roles:
        LOGGER.info(
            "Unknown LUXORliving datapoint roles ignored by semantic mapping: %s",
            diagnostics.unknown_datapoint_roles,
        )


async def async_setup(hass: Any, config: dict[str, Any]) -> bool:
    """Set up the integration domain."""
    hass.data.setdefault(DOMAIN, {})
    return True


async def async_setup_entry(hass: Any, entry: Any) -> bool:
    """Set up either a LUXORliving project or a Bluetooth Mesh connector."""
    hass.data.setdefault(DOMAIN, {})
    if _configured_connector_type(entry) == CONNECTOR_BLUETOOTH_MESH:
        return await _async_setup_bluetooth_mesh_entry(hass, entry)
    runtime_bucket: dict[str, Any] = {RUNTIME_DATA: None}
    hass.data[DOMAIN][entry.entry_id] = runtime_bucket

    try:
        if _configured_connector_type(entry) == CONNECTOR_LUXORLIVING_SMARTSTART:
            data = getattr(entry, "data", {}) or {}
            options = getattr(entry, "options", {}) or {}
            session_getter = None
            try:
                from homeassistant.helpers.aiohttp_client import async_get_clientsession
                session_getter = async_get_clientsession
            except ImportError:
                import aiohttp
                session_getter = lambda _hass: aiohttp.ClientSession()
            client = AsyncSmartstartClient(ConnectionInfo(
                host=str(options.get(CONF_INTERFACE_HOST, data.get(CONF_INTERFACE_HOST, ""))),
                username=str(options.get(CONF_INTERFACE_USERNAME, data.get(CONF_INTERFACE_USERNAME, "admin"))),
                password=str(options.get(CONF_INTERFACE_PASSWORD, data.get(CONF_INTERFACE_PASSWORD, ""))),
                verify_ssl=False,
            ), session_getter(hass))
            project, project_name = await _async_smartstart_project(hass, entry, client)
            project_file = None
        elif _configured_connector_type(entry) == CONNECTOR_LUXORLIVING_IP1 and _configured_interface_host(entry):
            project, project_name = await _async_ip1_project(hass, entry)
            project_file = None
        else:
            project_path = _configured_project_file(entry)
            if not project_path:
                return True
            project_file, parsed_project, project_name = await async_load_validated_project(hass, project_path)
            project = extract_homeassistant_entities(parsed_project)
    except Exception as err:  # SMARTstart may be offline without a usable cached project.
        LOGGER.error("Unable to set up %s entry %s: %s", DOMAIN, entry.entry_id, err)
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        return False

    runtime_data = LuxorLivingRuntimeData(
        entry_id=entry.entry_id,
        title=entry.title or project_name,
        project_file=project_file,
        project=project,
    )
    if _configured_connector_type(entry) == CONNECTOR_LUXORLIVING_SMARTSTART:
        runtime_data.datapoint_transport = SmartstartDatapointTransport(
            client, float((getattr(entry, "options", {}) or {}).get(CONF_SMARTSTART_POLL_INTERVAL, DEFAULT_SMARTSTART_POLL_INTERVAL))
        )
        await runtime_data.datapoint_transport.async_start()
        knx_config = None
    else:
        knx_config = _knx_interface_config(entry)
    if knx_config is not None:
        if not await _async_ensure_authenticated_tunnel(hass, entry):
            hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
            return False
        runtime_data.knx_interface = KNXInterface(knx_config)
        runtime_data.datapoint_transport = runtime_data.knx_interface
        try:
            await runtime_data.knx_interface.async_start()
        except Exception as err:  # noqa: BLE001 - xknx exposes transport-specific errors
            LOGGER.error("Unable to connect LUXORliving KNX tunnel for %s: %s", entry.entry_id, type(err).__name__)
            hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
            return False
    _log_project_diagnostics(project.diagnostics)
    runtime_bucket[RUNTIME_DATA] = runtime_data
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception as err:  # noqa: BLE001 - Home Assistant platform setup is external
        if runtime_data.knx_interface is not None:
            await runtime_data.knx_interface.async_stop()
        if isinstance(runtime_data.datapoint_transport, SmartstartDatapointTransport):
            await runtime_data.datapoint_transport.async_stop()
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        LOGGER.error("Unable to forward %s entry %s: %s", DOMAIN, entry.entry_id, err)
        return False

    add_update_listener = getattr(entry, "add_update_listener", None)
    async_on_unload = getattr(entry, "async_on_unload", None)
    if callable(add_update_listener) and callable(async_on_unload):
        async_on_unload(add_update_listener(_async_reload_entry))
    return True


async def _async_setup_bluetooth_mesh_entry(hass: Any, entry: Any) -> bool:
    """Set up the local Bluetooth Mesh proxy connector."""
    coordinator = None
    mesh_stack = (getattr(entry, "data", {}) or {}).get(CONF_MESH_STACK, DEFAULT_MESH_STACK)
    try:
        if mesh_stack == MESH_STACK_DEVICE_540:
            from .device_540.coordinator import Device540MeshCoordinator
            data = getattr(entry, "data", {}) or {}
            options = getattr(entry, "options", {}) or {}
            coordinator = Device540MeshCoordinator(
                hass,
                storage_key=getattr(entry, "unique_id", None) or entry.entry_id,
                context_json=data.get(CONF_MESH_CONTEXT),
                ble_address=data.get(CONF_MESH_BLE_ADDRESS, ""),
                poll_interval=int(options.get(CONF_MESH_POLL_INTERVAL, DEFAULT_MESH_POLL_INTERVAL)),
                elements=data.get(CONF_MESH_ELEMENTS, []),
            )
        else:
            from .series_540.mesh.coordinator import MeshCoordinator
            data = getattr(entry, "data", {}) or {}
            options = getattr(entry, "options", {}) or {}
            coordinator = MeshCoordinator(
            hass,
            storage_key=getattr(entry, "unique_id", None) or entry.entry_id,
            net_key=bytes.fromhex(data[CONF_MESH_NET_KEY]),
            app_key=bytes.fromhex(data[CONF_MESH_APP_KEY]),
            iv_index=int(data[CONF_MESH_IV_INDEX]),
            source=int(data[CONF_MESH_SRC]),
            ttl=int(options.get(CONF_MESH_TTL, DEFAULT_MESH_TTL)),
            retransmits=int(options.get(CONF_MESH_RETRANSMITS, DEFAULT_MESH_RETRANSMITS)),
            idle_disconnect=int(options.get(CONF_MESH_IDLE_DISCONNECT, DEFAULT_MESH_IDLE_DISCONNECT)),
            poll_interval=int(options.get(CONF_MESH_POLL_INTERVAL, DEFAULT_MESH_POLL_INTERVAL)),
            elements=data.get(CONF_MESH_ELEMENTS, []),
        )
        await coordinator.async_setup()
    except Exception as err:  # noqa: BLE001 - optional Bluetooth dependencies and runtime setup
        if coordinator is not None:
            await coordinator.async_shutdown()
        LOGGER.error("Unable to set up Bluetooth Mesh entry %s: %s", entry.entry_id, err)
        return False

    if mesh_stack == MESH_STACK_DEVICE_540:
        hass.data[DOMAIN][entry.entry_id] = {DEVICE_540_COORDINATOR: coordinator}
        platforms: tuple[str, ...] = ("light", "sensor", "number")
    else:
        hass.data[DOMAIN][entry.entry_id] = {MESH_COORDINATOR: coordinator}
        platforms = ("light",)
    try:
        await hass.config_entries.async_forward_entry_setups(entry, platforms)
    except Exception as err:  # noqa: BLE001 - Home Assistant platform setup is external
        await coordinator.async_shutdown()
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        LOGGER.error("Unable to forward Bluetooth Mesh entry %s: %s", entry.entry_id, err)
        return False

    add_update_listener = getattr(entry, "add_update_listener", None)
    async_on_unload = getattr(entry, "async_on_unload", None)
    if callable(add_update_listener) and callable(async_on_unload):
        async_on_unload(add_update_listener(_async_reload_entry))
    return True


async def async_unload_entry(hass: Any, entry: Any) -> bool:
    """Unload a config entry and remove cached runtime data."""
    entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
    mesh_stack = (getattr(entry, "data", {}) or {}).get(CONF_MESH_STACK, DEFAULT_MESH_STACK)
    if mesh_stack == MESH_STACK_DEVICE_540:
        mesh_coordinator = entry_data.get(DEVICE_540_COORDINATOR)
    else:
        mesh_coordinator = entry_data.get(MESH_COORDINATOR)
    if mesh_coordinator is not None:
        mesh_stack = (getattr(entry, "data", {}) or {}).get(CONF_MESH_STACK, DEFAULT_MESH_STACK)
        platforms = ("light", "sensor", "number") if mesh_stack == MESH_STACK_DEVICE_540 else ("light",)
        unload_ok = await hass.config_entries.async_unload_platforms(entry, platforms)
        if unload_ok:
            await mesh_coordinator.async_shutdown()
            hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        return unload_ok

    runtime_data = entry_data.get(RUNTIME_DATA)
    if runtime_data is None:
        unload_ok = True
    else:
        unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        knx_interface = getattr(runtime_data, "knx_interface", None)
        if knx_interface is not None:
            await knx_interface.async_stop()
        transport = getattr(runtime_data, "datapoint_transport", None)
        if isinstance(transport, SmartstartDatapointTransport):
            await transport.async_stop()
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unload_ok


def load_homeassistant_project_from_lxp(path: str | Path) -> HomeAssistantProject:
    """Parse a LuxorLiving project file and build Home Assistant entity data."""
    project = parse_lxp(path)
    return extract_homeassistant_entities(project)


def load_homeassistant_knx_config_from_lxp(path: str | Path) -> dict[str, Any]:
    """Parse a LuxorLiving project file and build Home Assistant KNX configuration."""
    project = parse_lxp(path)
    return parse_luxor_project_to_knx_config(project)


__all__ = [
    "CONF_PROJECT_FILE",
    "CONF_PROJECT_DELETE",
    "CONF_INTERFACE_HOST",
    "CONF_INTERFACE_USERNAME",
    "CONF_INTERFACE_PASSWORD",
    "CONF_PROJECT_SELECTION",
    "CONF_PROJECT_UPLOAD",
    "DOMAIN",
    "HomeAssistantProject",
    "LuxorLivingRuntimeData",
    "PLATFORMS",
    "RUNTIME_DATA",
    "async_setup",
    "async_setup_entry",
    "async_unload_entry",
    "async_delete_managed_project_file",
    "async_import_uploaded_project_file",
    "async_inspect_project_file",
    "async_check_interface_connection",
    "async_check_interface_reachability",
    "async_check_smartstart_connection",
    "async_get_interface_tunnel_status",
    "async_list_managed_project_files",
    "async_load_validated_project",
    "async_set_interface_tunnel_enabled",
    "async_select_managed_project_file",
    "extract_homeassistant_entities",
    "homeassistant_entities_to_knx_config",
    "inspect_project_file",
    "load_homeassistant_knx_config_from_lxp",
    "load_homeassistant_project_from_lxp",
    "list_managed_project_files",
    "parse_luxor_project_to_homeassistant_entities",
    "parse_luxor_project_to_knx_config",
    "parse_lxp",
]
