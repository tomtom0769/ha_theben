"""Bluetooth Mesh stack over the GATT proxy bearer.

Provides the network, transport, access, provisioning and model layers. The
entry point is :class:`mesh_gatt.layers.mesh_stack.MeshStack`, configured with
a :class:`mesh_gatt.common.mesh_context.MeshContext` and a BLE GATT client.
"""
