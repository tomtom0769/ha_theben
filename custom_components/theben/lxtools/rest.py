"""Small synchronous REST transport primitives shared by LUXORliving tools."""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import ssl
import warnings
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


LOGGER = logging.getLogger(__name__)


def _legacy_unverified_ssl_context() -> ssl.SSLContext:
    """Create an explicitly opt-in TLS context for legacy local IP1 devices.

    Older IP1 firmware may only negotiate TLS 1.0/1.1 or ciphers rejected by
    current OpenSSL defaults. This is intentionally used only when the user
    has disabled certificate verification for a known local device.
    """
    context = ssl._create_unverified_context()
    tls_v1 = getattr(ssl.TLSVersion, "TLSv1", None)
    if tls_v1 is not None:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            context.minimum_version = tls_v1
    try:
        context.set_ciphers("DEFAULT:@SECLEVEL=0")
    except ssl.SSLError:  # pragma: no cover - depends on the OpenSSL build
        LOGGER.debug("OpenSSL does not support lowering the legacy TLS security level")
    legacy_server_connect = getattr(ssl, "OP_LEGACY_SERVER_CONNECT", 0)
    if legacy_server_connect:
        context.options |= legacy_server_connect
    return context


class RestConnectionError(RuntimeError):
    """Raised when a REST request cannot reach its target."""


@dataclass(frozen=True)
class RestResponse:
    """HTTP response data returned by :class:`RestClient`."""

    status_code: int
    body: str
    headers: Mapping[str, str]


class RestClient:
    """Synchronous JSON-capable REST client with optional TLS verification."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: int = 10,
        verify_ssl: bool = True,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.verify_ssl = verify_ssl
        self._opener = opener or urlopen

    def request(
        self,
        method: str,
        endpoint: str,
        *,
        json_payload: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> RestResponse:
        """Send a request and return its response, including HTTP error statuses."""
        request_headers = {"Accept": "application/json"}
        if headers:
            request_headers.update(headers)

        data: bytes | None = None
        if json_payload is not None:
            request_headers["Content-Type"] = "application/json"
            data = json.dumps(dict(json_payload)).encode("utf-8")

        request = Request(
            f"{self.base_url}{endpoint}",
            data=data,
            headers=request_headers,
            method=method,
        )
        request_options: dict[str, Any] = {"timeout": self.timeout}
        if not self.verify_ssl:
            request_options["context"] = _legacy_unverified_ssl_context()

        LOGGER.debug(
            "REST request %s %s (TLS certificate verification: %s)",
            method,
            endpoint,
            self.verify_ssl,
        )
        try:
            with self._opener(request, **request_options) as response:
                result = RestResponse(
                    status_code=response.getcode(),
                    body=response.read().decode("utf-8").strip(),
                    headers=dict(response.headers.items()),
                )
                LOGGER.debug("REST response %s %s: HTTP %s", method, endpoint, result.status_code)
                return result
        except HTTPError as err:
            result = RestResponse(
                status_code=err.code,
                body=err.read().decode("utf-8", errors="replace").strip(),
                headers=dict((err.headers or {}).items()),
            )
            LOGGER.debug("REST response %s %s: HTTP %s", method, endpoint, result.status_code)
            return result
        except URLError as err:
            detail = getattr(err, "reason", None) or str(err)
            LOGGER.debug("REST request %s %s failed: %s", method, endpoint, detail)
            raise RestConnectionError(str(detail)) from err
