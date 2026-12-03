"""Reference implementation for the DIMAX540 mesh device (Graesslin/Trim).

Wires up :mod:`ble_gatt_client` and :mod:`mesh_gatt` for a concrete device:
GATT characteristics, provisioning, config client, generic on/off + level and
the Graesslin vendor "Device Parameters" model.
"""

from .device_540 import Device540

__all__ = ["Device540"]
