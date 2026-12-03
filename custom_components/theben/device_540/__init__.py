"""device_540 mesh stack for Theben 540 Series devices.

Parallel implementation to ``series_540`` based on the test-harness stack
(``device-540`` / ``mesh-gatt`` / ``ble-gatt-client``, vendored under ``lib/``).
Supports context import from ``mesh_context.json`` and Trim project files
(``.tpf``), provisioning and configuration via services, and a configurable
polling interval for model status.
"""
