from __future__ import annotations

from io import BytesIO
import logging
import ssl
from urllib.error import HTTPError

from custom_components.theben.lxtools.rest import RestClient, _legacy_unverified_ssl_context


class _FakeResponse:
    def __init__(self, status: int, body: str, headers: dict[str, str] | None = None) -> None:
        self._status = status
        self._body = body.encode("utf-8")
        self.headers = headers or {}

    def getcode(self) -> int:
        return self._status

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_rest_client_sends_json_and_preserves_response_data():
    captured = {}

    def _opener(request, timeout=10):
        captured["method"] = request.method
        captured["url"] = request.full_url
        captured["headers"] = dict(request.headers)
        captured["body"] = request.data
        return _FakeResponse(201, '{"created": true}', {"Location": "/item/1"})

    response = RestClient("https://ip1.local", opener=_opener).request(
        "POST", "/item", json_payload={"name": "test"}, headers={"Cookie": "user=token"}
    )

    assert captured == {
        "method": "POST",
        "url": "https://ip1.local/item",
        "headers": {
            "Accept": "application/json",
            "Cookie": "user=token",
            "Content-type": "application/json",
        },
        "body": b'{"name": "test"}',
    }
    assert response.status_code == 201
    assert response.body == '{"created": true}'
    assert response.headers == {"Location": "/item/1"}


def test_rest_client_returns_http_error_as_a_response():
    def _opener(request, timeout=10):
        raise HTTPError(request.full_url, 404, "Not Found", {"Content-Type": "text/plain"}, BytesIO(b"missing"))

    response = RestClient("https://ip1.local", opener=_opener).request("GET", "/missing")

    assert response.status_code == 404
    assert response.body == "missing"
    assert response.headers == {"Content-Type": "text/plain"}


def test_rest_client_debug_logs_exclude_request_secrets(caplog):
    def _opener(request, timeout=10):
        return _FakeResponse(200, "ok")

    with caplog.at_level(logging.DEBUG, logger="custom_components.theben.lxtools.rest"):
        RestClient("https://ip1.local", opener=_opener).request(
            "POST",
            "/rest/login",
            json_payload={"username": "admin", "password": "secret"},
            headers={"Cookie": "user=token"},
        )

    assert "REST request POST /rest/login" in caplog.text
    assert "REST response POST /rest/login: HTTP 200" in caplog.text
    assert "secret" not in caplog.text
    assert "token" not in caplog.text


def test_legacy_unverified_ssl_context_disables_verification_and_allows_tls_v1():
    context = _legacy_unverified_ssl_context()

    assert context.check_hostname is False
    assert context.verify_mode.name == "CERT_NONE"
    assert context.minimum_version is ssl.TLSVersion.TLSv1
