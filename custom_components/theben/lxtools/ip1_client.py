"""LUXORliving IP1 protocol client built on the shared REST transport."""

from __future__ import annotations

import json
from typing import Any, Callable

from .connection_info import ConnectionInfo
from .lxinterface import (
    LXInterface,
    LXInterfaceAuthenticationError,
    LXInterfaceConfigurationError,
    LXInterfaceError,
    LXInterfaceTunnelStatus,
)
from .rest import RestClient, RestConnectionError, RestResponse


class IP1ClientError(LXInterfaceError):
    """Base error raised by an IP1 REST client request."""


class IP1AuthenticationError(IP1ClientError, LXInterfaceAuthenticationError):
    """Raised when the IP1 rejects credentials or an authenticated request."""


class IP1ConnectionError(IP1ClientError):
    """Raised when the IP1 HTTP endpoint cannot be reached."""


IP1TunnelStatus = LXInterfaceTunnelStatus


class IP1Client(LXInterface):
    """IP1 REST protocol client for one configured target."""

    def __init__(self, connection_info: ConnectionInfo, opener: Callable[..., Any] | None = None) -> None:
        self.connection_info = connection_info
        self._rest = RestClient(
            connection_info.base_url,
            timeout=connection_info.timeout,
            verify_ssl=connection_info.verify_ssl,
            opener=opener,
        )

    def _request(
        self,
        method: str,
        endpoint: str,
        *,
        payload: dict[str, Any] | None = None,
        token: str | None = None,
    ) -> RestResponse:
        headers = {"Cookie": f"user=%22{token}%22"} if token else None
        try:
            response = self._rest.request(method, endpoint, json_payload=payload, headers=headers)
        except RestConnectionError as err:
            raise IP1ConnectionError(str(err)) from err
        if response.status_code in {401, 403}:
            raise IP1AuthenticationError("authentication_failed")
        if not 200 <= response.status_code < 300:
            raise IP1ClientError(response.body or f"HTTP {response.status_code}")
        return response

    def login(self) -> str:
        """Log in to the IP1 and return the opaque session token."""
        username = self.connection_info.username.strip()
        if not username:
            raise LXInterfaceConfigurationError("missing_username")
        if not self.connection_info.password:
            raise LXInterfaceConfigurationError("missing_password")

        response = self._request(
            "POST",
            "/rest/login",
            payload={"username": username, "password": self.connection_info.password},
        )
        token = response.body.strip()
        if not token:
            raise IP1AuthenticationError("authentication_failed")
        return token

    def check_connection(self) -> None:
        """Verify credentials against a general IP1 API endpoint."""
        self._request("GET", "/rest/device", token=self.login())

    def get_project(self) -> str:
        """Download the active LXP project through the authenticated IP1 API."""
        response = self._request("GET", "/rest/project/luxorProject.lxp", token=self.login())
        if not response.body.strip():
            raise IP1ClientError("empty_project_response")
        return response.body

    def check_reachable(self) -> None:
        """Verify that the IP1 HTTP(S) endpoint responds, without credentials.

        Any HTTP response means the configured host, protocol, and TLS settings
        reached an IP1 web server.  The login endpoint normally rejects this
        unauthenticated ``GET`` request, which is still a successful reachability
        check.
        """
        try:
            self._rest.request("GET", "/rest/login")
        except RestConnectionError as err:
            raise IP1ClientError(str(err)) from err

    def get_tunnel_status(self) -> IP1TunnelStatus:
        """Return the current authenticated-tunnelling status."""
        return self._get_tunnel_status(self.login())

    def _get_tunnel_status(self, token: str) -> IP1TunnelStatus:
        """Return tunnel status using the supplied active session token."""
        response = self._request("GET", "/rest/device/authtunneling", token=token)
        payload = json.loads(response.body or "{}")
        return IP1TunnelStatus(enabled=bool(payload.get("enabled")))

    def set_tunnel_enabled(self, enabled: bool) -> IP1TunnelStatus:
        """Enable or disable authenticated tunnelling for this session."""
        token = self.login()
        self._request(
            "PUT",
            "/rest/device/authtunneling",
            payload={"enabled": bool(enabled)},
            token=token,
        )
        status = self._get_tunnel_status(token)
        if status.enabled != bool(enabled):
            raise IP1ClientError("tunneling_state_mismatch")
        return status
