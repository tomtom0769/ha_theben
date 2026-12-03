"""REST client for the LUXORliving SMARTstart (IP-RF) system centre."""

from __future__ import annotations

import json
import asyncio
from typing import Any, Callable
from urllib.parse import urlsplit

from .connection_info import ConnectionInfo
from .lxinterface import (
    LXInterfaceAuthenticationError,
    LXInterfaceConfigurationError,
    LXInterfaceError,
    LXInterfaceTunnelStatus,
)
from .rest import RestClient, RestConnectionError, RestResponse


class SmartstartClientError(LXInterfaceError):
    """Base error raised by a SMARTstart REST request."""


class SmartstartAuthenticationError(SmartstartClientError, LXInterfaceAuthenticationError):
    """Raised when SMARTstart rejects the supplied credentials or token."""


class SmartstartConnectionError(SmartstartClientError):
    """Raised when the SMARTstart HTTP endpoint cannot be reached."""


class SmartstartProtocolError(SmartstartClientError):
    """Raised for a response which is not part of the documented API contract."""


def normalize_smartstart_base_url(host_or_url: str) -> str:
    """Normalize a SMARTstart API base URL.

    The SMARTstart API documentation calls this value ``baseUrl``. A bare
    hostname is accepted as an HTTPS URL on the standard SMARTstart port
    (4433). Callers can include a protocol and an explicit API port (for
    example ``http://gateway.local:8080``) when required by the installed
    SMARTstart firmware.
    """
    value = str(host_or_url).strip()
    if not value:
        raise LXInterfaceConfigurationError("missing_host")
    if "://" not in value:
        value = f"https://{value}"
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise LXInterfaceConfigurationError("invalid_host")
    try:
        port = parsed.port
    except ValueError as err:
        raise LXInterfaceConfigurationError("invalid_host") from err
    if port is None:
        parsed = parsed._replace(netloc=f"{parsed.netloc}:4433")
    return parsed.geturl().rstrip("/")


class SmartstartClient:
    """Client for the bearer-token SMARTstart REST API."""

    def __init__(self, connection_info: ConnectionInfo, opener: Callable[..., Any] | None = None) -> None:
        self.connection_info = connection_info
        self._rest = RestClient(
            normalize_smartstart_base_url(connection_info.host),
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
        headers = {"Authorization": f"Bearer {token}"} if token else None
        try:
            response = self._rest.request(method, endpoint, json_payload=payload, headers=headers)
        except RestConnectionError as err:
            raise SmartstartClientError(str(err)) from err
        if response.status_code in {401, 403}:
            raise SmartstartAuthenticationError("authentication_failed")
        if not 200 <= response.status_code < 300:
            raise SmartstartClientError(response.body or f"HTTP {response.status_code}")
        return response

    def login(self) -> str:
        """Create a bearer token using SMARTstart credentials."""
        username = self.connection_info.username.strip()
        if not username:
            raise LXInterfaceConfigurationError("missing_username")
        if not self.connection_info.password:
            raise LXInterfaceConfigurationError("missing_password")
        response = self._request(
            "POST",
            "/token/generate",
            payload={"username": username, "password": self.connection_info.password},
        )
        try:
            payload = json.loads(response.body or "{}")
        except json.JSONDecodeError as err:
            raise SmartstartAuthenticationError("invalid_token_response") from err
        token = str(payload.get("token") or payload.get("access_token") or "").strip()
        if not token:
            raise SmartstartAuthenticationError("authentication_failed")
        return token

    def check_connection(self) -> None:
        """Verify SMARTstart credentials with its read-only settings endpoint."""
        self._request("GET", "/settings", token=self.login())

    def get_tunnel_status(self) -> LXInterfaceTunnelStatus:
        """Return the authenticated KNX tunneling state when exposed by settings."""
        response = self._request("GET", "/settings", token=self.login())
        try:
            payload = json.loads(response.body or "{}")
        except json.JSONDecodeError as err:
            raise SmartstartClientError("invalid_settings_response") from err
        enabled = payload.get("tunneling", payload.get("tunnelingEnabled", False))
        if isinstance(enabled, dict):
            enabled = enabled.get("enable", enabled.get("enabled", False))
        return LXInterfaceTunnelStatus(enabled=bool(enabled))

    def set_tunnel_enabled(self, enabled: bool) -> LXInterfaceTunnelStatus:
        """Enable or disable KNX tunneling through the SMARTstart API."""
        self._request(
            "PUT",
            "/settings/tunneling",
            payload={"enable": bool(enabled)},
            token=self.login(),
        )
        return LXInterfaceTunnelStatus(enabled=bool(enabled))


class AsyncSmartstartClient:
    """Async SMARTstart API client.

    The HTTP API has no KNX tunnel semantics.  Only documented boolean and
    percentage datapoints are accepted so unsupported controls cannot be sent
    with an accidentally plausible JSON representation.
    """

    def __init__(self, connection_info: ConnectionInfo, session: Any) -> None:
        self.connection_info = connection_info
        self.base_url = normalize_smartstart_base_url(connection_info.host)
        self._session = session
        self._token: str | None = None
        self._login_lock = asyncio.Lock()

    async def _request(
        self, method: str, endpoint: str, *, payload: Any = None, retry: bool = True
    ) -> str:
        headers = {"Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        try:
            request = self._session.request(
                method,
                f"{self.base_url}{endpoint}",
                json=payload,
                headers=headers,
                ssl=self.connection_info.verify_ssl,
                timeout=self.connection_info.timeout,
            )
            async with request as response:
                body = await response.text()
                status = response.status
        except Exception as err:  # aiohttp and compatible HA sessions use distinct exception types
            raise SmartstartConnectionError("connection_failed") from err
        if status == 401 and retry and endpoint != "/token/generate":
            self._token = None
            await self.async_login()
            return await self._request(method, endpoint, payload=payload, retry=False)
        if status in {401, 403}:
            raise SmartstartAuthenticationError("authentication_failed")
        if not 200 <= status < 300:
            raise SmartstartClientError(f"HTTP {status}")
        return body

    @staticmethod
    def _parse_json(body: str) -> Any:
        try:
            return json.loads(body)
        except json.JSONDecodeError as err:
            raise SmartstartProtocolError("invalid_json_response") from err

    @property
    def websocket_url(self) -> str:
        """WebSocket push endpoint; the SMARTstart serves it on the API port."""
        return self.base_url.replace("https://", "wss://", 1).replace("http://", "ws://", 1)

    def invalidate_token(self) -> None:
        """Drop the cached bearer token so the next request re-authenticates."""
        self._token = None

    async def async_open_websocket(self) -> Any:
        """Open the datapoint push WebSocket authenticated with the current token."""
        token = await self.async_login()
        return await self._session.ws_connect(
            self.websocket_url,
            headers={"Authorization": f"Bearer {token}"},
            ssl=None if self.connection_info.verify_ssl else False,
        )

    async def async_login(self) -> str:
        username = self.connection_info.username.strip()
        if not username or not self.connection_info.password:
            raise LXInterfaceConfigurationError("missing_credentials")
        async with self._login_lock:
            if self._token:
                return self._token
            payload = self._parse_json(
                await self._request(
                    "POST",
                    "/token/generate",
                    payload={"username": username, "password": self.connection_info.password},
                    retry=False,
                )
            )
            if not isinstance(payload, dict):
                raise SmartstartAuthenticationError("invalid_token_response")
            token = payload.get("token") or payload.get("access_token")
            if not isinstance(token, str) or not token.strip():
                raise SmartstartAuthenticationError("invalid_token_response")
            self._token = token.strip()
            return self._token

    async def async_check_connection(self) -> None:
        await self.async_login()
        await self._request("GET", "/settings")

    async def async_get_project(self) -> str:
        if not self._token:
            await self.async_login()
        body = await self._request("GET", "/project")
        if body.lstrip().startswith("<"):
            return body
        payload = self._parse_json(body)
        data = payload.get("data", payload) if isinstance(payload, dict) else payload
        if isinstance(data, str) and data.lstrip().startswith("<"):
            return data
        if not isinstance(data, dict) or not isinstance(data.get("lxp"), str):
            raise SmartstartProtocolError("invalid_project_response")
        return data["lxp"]

    async def async_get_datapoints(self, datapoints: dict[str, str]) -> dict[str, Any]:
        if not self._token:
            await self.async_login()
        if any(value_type not in {"binary", "percent", "temperature"} for value_type in datapoints.values()):
            raise SmartstartProtocolError("unsupported_datapoint_codec")
        data = self._parse_json(await self._request("GET", "/datapoints/values/"))
        if isinstance(data, dict) and "data" in data:
            data = data["data"]
        if not isinstance(data, list):
            raise SmartstartProtocolError("invalid_datapoint_response")
        result: dict[str, Any] = {}
        for item in data:
            if not isinstance(item, dict) or "address" not in item or "value" not in item:
                raise SmartstartProtocolError("invalid_datapoint_response")
            address = str(item["address"])
            if address in datapoints:
                result[address] = self._decode(item["value"], datapoints[address])
        return result

    async def async_write_datapoint(self, address: str, value: Any, value_type: str) -> None:
        encoded = self._encode(value, value_type)
        if not self._token:
            await self.async_login()
        await self._request(
            "PUT", "/datapoints/values", payload=[{"address": address, "value": encoded}]
        )

    @staticmethod
    def _decode(value: Any, value_type: str) -> bool | float:
        if value_type == "binary":
            if isinstance(value, bool):
                return value
            if isinstance(value, str) and value.casefold() in {"true", "false"}:
                return value.casefold() == "true"
        if value_type == "percent":
            if isinstance(value, str) and value.endswith("%"):
                try:
                    value = float(value[:-1])
                except ValueError:
                    pass
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 100:
                return float(value)
        if value_type == "temperature":
            if isinstance(value, str):
                try:
                    value = float(value)
                except ValueError:
                    pass
            if isinstance(value, (int, float)) and not isinstance(value, bool) and -50 <= value <= 100:
                return float(value)
        raise SmartstartProtocolError("invalid_datapoint_value")

    @staticmethod
    def _encode(value: Any, value_type: str) -> str:
        decoded = AsyncSmartstartClient._decode(value, value_type)
        if value_type == "binary":
            return "true" if decoded else "false"
        if value_type == "percent":
            return f"{decoded:g}%"
        return decoded
