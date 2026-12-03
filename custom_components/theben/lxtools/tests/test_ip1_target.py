from __future__ import annotations

import pytest

from custom_components.theben.lxtools.connection_info import ConnectionInfo
from custom_components.theben.lxtools.lxhelpers import LXHelpers
from custom_components.theben.lxtools.lxinterface import LXInterfaceConfigurationError


def test_normalize_ip1_base_url_adds_https_scheme_to_a_bare_ip_address():
    assert LXHelpers.normalize_ip1_base_url("192.168.8.211") == "https://192.168.8.211"


def test_connection_info_exposes_normalized_base_url():
    connection_info = ConnectionInfo(host="https://ip1.local/", username="admin", password="secret")

    assert connection_info.base_url == "https://ip1.local"


def test_normalize_ip1_base_url_rejects_non_http_urls():
    with pytest.raises(LXInterfaceConfigurationError, match="invalid_host"):
        LXHelpers.normalize_ip1_base_url("ftp://ip1.local")
