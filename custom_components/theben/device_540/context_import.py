"""Context import for the device_540 mesh stack.

Accepts both supported exchange formats and normalises them to the
``MeshContext.from_json`` schema used by the test harness:

- ``mesh_context.json`` (the test-harness format, keys are hex strings)
- Trim project files (``.tpf``) exported by the Theben tool
"""
from __future__ import annotations

import base64
import json
import logging

LOGGER = logging.getLogger(__name__)


class ContextImportError(Exception):
    """The supplied file cannot be used to control a mesh."""


def _decode(value):
    """TPF files may JSON-encode objects inside strings."""
    return json.loads(value) if isinstance(value, str) else value


def _parse_tpf(raw: dict) -> dict:
    """Convert a Trim project file structure into the mesh-context schema."""
    network_keys = _decode(raw.get("network_keys", [])) or []
    application_keys = _decode(raw.get("application_keys", [])) or []
    mesh_network = _decode(raw.get("mesh_network", {})) or {}
    nodes = _decode(raw.get("provisioned_mesh_nodes", [])) or []

    if not network_keys or not application_keys:
        raise ContextImportError("TPF file missing network or application keys")

    try:
        net_key = base64.b64decode(network_keys[0]["Key"])
        app_key = base64.b64decode(application_keys[0]["Key"])
    except (KeyError, TypeError, ValueError) as err:
        raise ContextImportError(f"unreadable keys in TPF file: {err}") from err

    iv_index = int(mesh_network.get("IvIndex", 0))
    own_address = int(mesh_network.get("UnicastAddress", 1))
    device_nodes = [
        node for node in nodes
        if int(node.get("UnicastAddress", -1)) != own_address
    ]
    if not device_nodes:
        raise ContextImportError("no provisioned device nodes found in the TPF")

    imported_nodes = []
    for node in device_nodes:
        unicast = int(node.get("UnicastAddress"))
        name = node.get("NodeName") or node.get("Name") or f"Node 0x{unicast:04X}"
        device_key = base64.b64decode(node["DeviceKey"])
        imported_nodes.append({
            "unicast_address": f"{unicast:04x}",
            "device_key": device_key.hex(),
            "name": name,
        })

    flags = int(mesh_network.get("Flags", 0))
    return {
        "net_key": net_key.hex(),
        "net_key_index": f"{int(network_keys[0].get('KeyIndex', 0)):04x}",
        "app_key": app_key.hex(),
        "iv_index": f"{iv_index:08x}",
        "flags": f"{flags:02x}",
        "unicast_address": f"{own_address:04x}",
        "own_address": f"{own_address:04x}",
        "tx_seq": 0,
        "nodes": imported_nodes,
    }


def parse_context_json(text: str) -> dict:
    """Parse a mesh context in either supported format.

    Returns a dict matching the ``MeshContext.from_json`` schema.
    """
    try:
        raw = json.loads(text)
    except (json.JSONDecodeError, ValueError) as err:
        raise ContextImportError("file is not valid JSON") from err
    if not isinstance(raw, dict):
        raise ContextImportError("unexpected file structure (expected a JSON object)")

    # mesh_context.json schema: top-level hex-string keys and a nodes list.
    if isinstance(raw.get("net_key"), str) and raw.get("net_key"):
        nodes = raw.get("nodes") or []
        if not nodes:
            raise ContextImportError("no provisioned nodes found in the context")
        return raw

    # TPF schema: network_keys/application_keys/mesh_network sections.
    if raw.get("network_keys") or raw.get("application_keys") or raw.get("mesh_network"):
        return _parse_tpf(raw)

    raise ContextImportError(
        "neither mesh_context.json nor a Trim project file (.tpf) was recognised"
    )
