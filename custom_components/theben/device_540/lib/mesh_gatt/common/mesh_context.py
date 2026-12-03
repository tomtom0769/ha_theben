import asyncio
import inspect
import json
import logging

from mesh_gatt.common.cypher_tools import CypherTools

logger = logging.getLogger(__name__)

# First unicast address assigned to a provisioned node. Addresses 0x0000 and
# 0x0001 are reserved (unassigned and primary element of the provisioner).
FIRST_UNICAST_ADDRESS = 0x0002

# Default group address for model subscriptions/publications (the "room"
# address in the Theben tool). Overridable via TPF import; carried on the
# context so lower layers (proxy filter, publication default) don't need to
# hardcode it.
DEFAULT_GROUP_ADDRESS = bytearray.fromhex('C000')


class MeshContext:
    """Per-node mesh state (keys, addresses, sequence number, parsed data).

    Shared network state (net key, app key, IV index, sequence number) lives on
    the context itself. Everything that is specific to a single provisioned
    device (its unicast address, device key and composition data) is kept both
    on the context as the *active* node and in :attr:`nodes`, so multiple
    devices can be provisioned and addressed in turn.
    """

    def __init__(self) -> None:
        self.net_key = None
        self.net_key_index = None
        self.app_key = None
        self.device_key = bytearray()
        self.iv_index = None
        self.flags = None
        self.unicast_address = None
        self.own_address = None
        self.network_id = None
        self.group_address = bytearray(DEFAULT_GROUP_ADDRESS)

        self.tx_seq = 0

        self.publication_status = None
        self.composition_data = None
        self.last_status = None
        self.last_config_status = None
        # Set by the access layer whenever a config status message arrives,
        # so waiters can react immediately instead of polling a flag.
        self.config_status_event = asyncio.Event()
        # Set when composition data has been fully parsed and stored.
        self.composition_data_event = asyncio.Event()
        # Set whenever a model status message arrives (Generic OnOff/Level,
        # vendor models, ...). Listeners are called with the parsed status
        # dict, so applications (e.g. Home Assistant entities) get pushed
        # state changes instead of having to poll.
        self.last_status_event = asyncio.Event()
        self.status_listeners: list = []

        self.nodes: list[dict] = []

    def configure(self,
                  net_key: bytearray,
                  net_key_index: bytearray,
                  app_key: bytearray,
                  iv_index: bytearray,
                  flags: bytearray,
                  unicast_address: bytearray,
                  own_address: bytearray) -> None:
        self.net_key = bytearray(net_key)
        self.net_key_index = bytearray(net_key_index)
        self.app_key = bytearray(app_key)
        self.device_key = bytearray()
        self.iv_index = bytearray(iv_index)
        self.flags = bytearray(flags)
        self.unicast_address = bytearray(unicast_address)
        self.name = None
        self.own_address = bytearray(own_address)
        self.network_id = CypherTools.network_id(net_key=self.net_key)

    def add_node(self, unicast_address: bytearray, device_key: bytearray, name: str = None) -> dict:
        """Register a provisioned node, updating it if it already exists.

        Returns the stored node dict and makes it the active node.
        """
        node = self.get_node(unicast_address)
        if node is None:
            node = {'unicast_address': bytearray(unicast_address)}
            self.nodes.append(node)
        node['device_key'] = bytearray(device_key)
        node.setdefault('composition_data', None)
        node.setdefault('name', None)
        if name is not None:
            node['name'] = name
        self.activate_node(unicast_address)
        return node

    def get_node(self, unicast_address: bytearray) -> dict | None:
        """Return the node with the given unicast address, or ``None``."""
        if unicast_address is None:
            return None
        target = bytearray(unicast_address)
        for node in self.nodes:
            if node['unicast_address'] == target:
                return node
        return None

    def remove_node(self, unicast_address: bytearray) -> bool:
        """Remove the node with the given unicast address.

        Returns ``True`` if a node was removed. If the removed node was the
        active one, the active state is cleared.
        """
        target = bytearray(unicast_address)
        remaining = [n for n in self.nodes if n['unicast_address'] != target]
        removed = len(remaining) != len(self.nodes)
        self.nodes = remaining
        if removed and self.unicast_address == target:
            self.unicast_address = None
            self.device_key = bytearray()
            self.composition_data = None
        return removed

    def activate_node(self, unicast_address: bytearray) -> bool:
        """Make the given node the active one (device key, address, composition).

        Returns ``False`` if no such node is registered.
        """
        node = self.get_node(unicast_address)
        if node is None:
            return False
        self.unicast_address = node['unicast_address']
        self.device_key = node['device_key']
        self.composition_data = node.get('composition_data')
        return True

    def allocate_unicast_address(self) -> bytearray:
        """Return the next free unicast address for a device to provision."""
        used = {int.from_bytes(node['unicast_address'], 'big') for node in self.nodes}
        address = FIRST_UNICAST_ADDRESS
        while address in used:
            address += 1
        return address.to_bytes(2, 'big')

    def set_composition_data(self, composition_data) -> None:
        """Store composition data for the active node."""
        self.composition_data = composition_data
        self.composition_data_event.set()
        node = self.get_node(self.unicast_address)
        if node is not None:
            node['composition_data'] = composition_data

    def add_status_listener(self, listener) -> None:
        """Register a callback invoked with every parsed model status dict."""
        if listener not in self.status_listeners:
            self.status_listeners.append(listener)

    def remove_status_listener(self, listener) -> None:
        """Remove a previously registered status listener."""
        if listener in self.status_listeners:
            self.status_listeners.remove(listener)

    def notify_status(self, status: dict) -> None:
        """Record a parsed model status and push it to all listeners.

        Listener callbacks may be sync or async; async callbacks are
        scheduled on the running event loop.
        """
        self.last_status = status
        self.last_status_event.set()
        for listener in list(self.status_listeners):
            try:
                result = listener(status)
            except Exception:
                logger.exception("status listener raised")
                continue
            if inspect.isawaitable(result):
                task = asyncio.create_task(result)
                task.add_done_callback(self._consume_listener_exception)

    @staticmethod
    def _consume_listener_exception(task: asyncio.Task) -> None:
        try:
            task.result()
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("async status listener raised")

    def next_tx_seq(self) -> bytearray:
        """Allocate and return the next 24-bit sequence number."""
        seq = self.tx_seq & 0xFFFFFF
        self.tx_seq = (self.tx_seq + 1) & 0xFFFFFF
        return bytearray(seq.to_bytes(3, "big"))

    def get_tx_seq(self) -> int:
        return self.tx_seq

    def set_tx_seq(self, seq: int) -> None:
        self.tx_seq = seq & 0xFFFFFF

    def to_dict(self) -> dict:
        return self.__dict__

    @staticmethod
    def _bytes_to_hex(value) -> str | None:
        return None if value is None else bytes(value).hex()

    @staticmethod
    def _hex_to_bytes(value) -> bytearray | None:
        return None if value is None else bytearray.fromhex(value)

    def to_json(self) -> dict:
        """Return a JSON-serializable snapshot of the context."""
        return {
            'net_key': self._bytes_to_hex(self.net_key),
            'net_key_index': self._bytes_to_hex(self.net_key_index),
            'app_key': self._bytes_to_hex(self.app_key),
            # 'device_key': self._bytes_to_hex(self.device_key),
            'iv_index': self._bytes_to_hex(self.iv_index),
            'flags': self._bytes_to_hex(self.flags),
            'unicast_address': self._bytes_to_hex(self.unicast_address),
            'own_address': self._bytes_to_hex(self.own_address),
            'group_address': self._bytes_to_hex(self.group_address),
            'network_id': self._bytes_to_hex(self.network_id),
            'tx_seq': self.tx_seq,
            # 'publication_status': self.publication_status,
            'composition_data': self.composition_data,
            'nodes': [
                {
                    'unicast_address': self._bytes_to_hex(node.get('unicast_address')),
                    'device_key': self._bytes_to_hex(node.get('device_key')),
                    'composition_data': node.get('composition_data'),
                    'name': node.get('name'),
                }
                for node in self.nodes
            ],
        }

    def from_json(self, data: dict) -> None:
        """Restore the context from a snapshot produced by :meth:`to_json`."""
        self.net_key = self._hex_to_bytes(data.get('net_key'))
        self.net_key_index = self._hex_to_bytes(data.get('net_key_index'))
        self.app_key = self._hex_to_bytes(data.get('app_key'))
        self.device_key = self._hex_to_bytes(data.get('device_key')) or bytearray()
        self.iv_index = self._hex_to_bytes(data.get('iv_index'))
        self.flags = self._hex_to_bytes(data.get('flags'))
        self.unicast_address = self._hex_to_bytes(data.get('unicast_address'))
        self.own_address = self._hex_to_bytes(data.get('own_address'))
        self.group_address = (
            self._hex_to_bytes(data.get('group_address')) or bytearray(DEFAULT_GROUP_ADDRESS)
        )
        self.network_id = CypherTools.network_id(self.net_key) if self.net_key else None
        # Never rewind the sequence number: a replayed (older) sequence number
        # is rejected by the devices' replay protection. A freshly loaded
        # snapshot may contain a stale (lower) value, so keep the maximum.
        self.tx_seq = max(self.tx_seq, data.get('tx_seq', 0))
        self.publication_status = data.get('publication_status')
        self.composition_data = data.get('composition_data')
        self.nodes = [
            {
                'unicast_address': self._hex_to_bytes(node.get('unicast_address')),
                'device_key': self._hex_to_bytes(node.get('device_key')),
                'composition_data': node.get('composition_data'),
                'name': node.get('name'),
            }
            for node in data.get('nodes', [])
        ]
        # The snapshot's top-level unicast_address names the active node, but
        # the device key lives only in the node entries. Activate that node so
        # the device key (and composition data) matches the active address —
        # otherwise config messages are encrypted with an empty device key.
        if self.unicast_address and self.get_node(self.unicast_address) is not None:
            self.activate_node(self.unicast_address)

    def save(self, path: str) -> None:
        """Write the context to a JSON file."""
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(self.to_json(), f, indent=2)

    def load(self, path: str) -> None:
        """Load the context from a JSON file."""
        with open(path, 'r', encoding='utf-8') as f:
            self.from_json(json.load(f))
