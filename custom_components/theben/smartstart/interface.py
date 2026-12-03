"""Compatibility helpers for the LUXORliving SMARTstart REST API."""

from __future__ import annotations

from ..lxtools.connection_info import ConnectionInfo
from ..lxtools.smartstart_client import (
    SmartstartAuthenticationError,
    SmartstartClient,
    SmartstartClientError,
    normalize_smartstart_base_url,
)


DEFAULT_TIMEOUT = 10


def _client(host: str, username: str, password: str, verify_ssl: bool) -> SmartstartClient:
    return SmartstartClient(
        ConnectionInfo(
            host=host,
            username=username,
            password=password,
            timeout=DEFAULT_TIMEOUT,
            verify_ssl=verify_ssl,
        )
    )


def check_smartstart_connection(host: str, username: str, password: str, *, verify_ssl: bool = False) -> None:
    """Verify SMARTstart credentials through ``GET /settings``."""
    _client(host, username, password, verify_ssl).check_connection()


def get_smartstart_tunnel_status(host: str, username: str, password: str, *, verify_ssl: bool = False):
    """Get SMARTstart's KNX tunneling state."""
    return _client(host, username, password, verify_ssl).get_tunnel_status()


def set_smartstart_tunnel_enabled(
    host: str, username: str, password: str, enabled: bool, *, verify_ssl: bool = False
):
    """Change SMARTstart's KNX tunneling state."""
    return _client(host, username, password, verify_ssl).set_tunnel_enabled(enabled)


__all__ = [
    "SmartstartAuthenticationError",
    "SmartstartClientError",
    "check_smartstart_connection",
    "get_smartstart_tunnel_status",
    "normalize_smartstart_base_url",
    "set_smartstart_tunnel_enabled",
]
