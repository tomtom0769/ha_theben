"""Compatibility helpers for the class-based LUXORliving IP1 REST client."""

from __future__ import annotations

from ..lxtools.ip1_client import (
    IP1AuthenticationError,
    IP1Client,
    IP1ClientError,
    IP1ConnectionError,
    IP1TunnelStatus,
)
from ..lxtools.connection_info import ConnectionInfo
from ..lxtools.lxhelpers import LXHelpers
from ..lxtools.lxinterface import (
    LXInterfaceAuthenticationError,
    LXInterfaceConfigurationError,
    LXInterfaceError,
)


DEFAULT_TIMEOUT = 10

# Kept for callers that still use the original integration helper API.  Use
# the common authentication class so diagnostics also classify SMARTstart
# bearer-token failures as authentication failures.
ThebenInterfaceError = LXInterfaceError
ThebenInterfaceConfigurationError = LXInterfaceConfigurationError
ThebenInterfaceAuthenticationError = LXInterfaceAuthenticationError
ThebenTunnelStatus = IP1TunnelStatus


def normalize_interface_base_url(host_or_url: str) -> str:
    """Normalize a user-provided IP1 hostname/IP to an HTTP(S) base URL."""
    return LXHelpers.normalize_ip1_base_url(host_or_url)


def _client(host: str, username: str, password: str, verify_ssl: bool) -> IP1Client:
    return IP1Client(
        ConnectionInfo(
            host=host,
            username=username,
            password=password,
            timeout=DEFAULT_TIMEOUT,
            verify_ssl=verify_ssl,
        )
    )


def login_theben_interface(
    host: str, username: str, password: str, *, verify_ssl: bool = True
) -> str:
    """Log into the IP1 REST API and return the session token."""
    return _client(host, username, password, verify_ssl).login()


def get_theben_tunnel_status(
    host: str, username: str, password: str, *, verify_ssl: bool = True
) -> ThebenTunnelStatus:
    """Return the authenticated-tunnelling status for the configured IP1."""
    return _client(host, username, password, verify_ssl).get_tunnel_status()


def check_theben_interface_connection(
    host: str, username: str, password: str, *, verify_ssl: bool = True
) -> None:
    """Verify authenticated IP1 connectivity without requiring tunnel access."""
    _client(host, username, password, verify_ssl).check_connection()


def get_theben_interface_project(
    host: str, username: str, password: str, *, verify_ssl: bool = True
) -> str:
    """Download the active LXP project from an authenticated IP1."""
    return _client(host, username, password, verify_ssl).get_project()


def check_theben_interface_reachability(host: str, *, verify_ssl: bool = True) -> None:
    """Verify that the IP1 HTTP(S) endpoint responds without using credentials."""
    _client(host, "", "", verify_ssl).check_reachable()


def set_theben_tunnel_enabled(
    host: str,
    username: str,
    password: str,
    enabled: bool,
    *,
    verify_ssl: bool = True,
) -> ThebenTunnelStatus:
    """Enable or disable authenticated tunnelling for the configured IP1."""
    return _client(host, username, password, verify_ssl).set_tunnel_enabled(enabled)
