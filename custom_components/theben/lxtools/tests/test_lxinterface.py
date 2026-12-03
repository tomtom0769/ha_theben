from __future__ import annotations

import pytest

from custom_components.theben.lxtools.ip1_client import IP1Client
from custom_components.theben.lxtools.lxinterface import LXInterface, LXInterfaceAuthenticationError, LXInterfaceError


def test_lxinterface_is_an_abstract_contract():
    with pytest.raises(TypeError):
        LXInterface()


def test_ip1_client_is_an_lxinterface_implementation():
    assert issubclass(IP1Client, LXInterface)


def test_authentication_errors_are_interface_errors():
    assert issubclass(LXInterfaceAuthenticationError, LXInterfaceError)
