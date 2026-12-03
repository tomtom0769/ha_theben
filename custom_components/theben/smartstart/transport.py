"""WebSocket push and HTTP fallback datapoint transport for the SMARTstart API."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Callable
from typing import Any
import json
import logging
import time

from ..datapoint_transport import DatapointTransport, DatapointValueCallback
from ..lxtools.smartstart_client import (
    AsyncSmartstartClient,
    SmartstartAuthenticationError,
    SmartstartProtocolError,
)

LOGGER = logging.getLogger(__name__)

# While the WebSocket push connection is healthy the HTTP snapshot is only
# refreshed as a slow keepalive; the configured poll interval applies as the
# fallback cadence while the push connection is unavailable.
WEBSOCKET_KEEPALIVE_INTERVAL = 300.0
WEBSOCKET_RECONNECT_MIN = 1.0
WEBSOCKET_RECONNECT_MAX = 60.0

# Bulk snapshots fetched shortly after a write may still carry the gateway's
# cached pre-write value (the cache only updates once the actuator confirms).
# Such values are withheld; the realtime push stream or a later snapshot
# delivers the truth.
WRITE_SNAPSHOT_SUPPRESS_SECONDS = 15.0
WRITE_SNAPSHOT_MATCH_TOLERANCE = 1.0


def _values_match(snapshot: Any, written: Any) -> bool:
    """Whether a snapshot value is consistent with a recently written value."""
    if isinstance(written, bool) and isinstance(snapshot, bool):
        return snapshot == written
    if (
        isinstance(written, (int, float))
        and not isinstance(written, bool)
        and isinstance(snapshot, (int, float))
        and not isinstance(snapshot, bool)
    ):
        return abs(float(snapshot) - float(written)) <= WRITE_SNAPSHOT_MATCH_TOLERANCE
    return True


class SmartstartDatapointTransport(DatapointTransport):
    """Deliver SMARTstart datapoint values to entity callbacks.

    Datapoint changes are pushed by the SMARTstart WebSocket endpoint.  The
    HTTP bulk snapshot remains as an initial seed, a write read-back, and a
    keepalive while push is healthy; it becomes the regular polling fallback
    while the WebSocket connection is unavailable.
    """

    is_eventually_consistent = True

    def __init__(self, client: AsyncSmartstartClient, poll_interval: float = 5) -> None:
        self._client = client
        self._poll_interval = poll_interval
        self._callbacks: dict[str, list[tuple[str, DatapointValueCallback]]] = defaultdict(list)
        self._task: asyncio.Task[None] | None = None
        self._websocket_task: asyncio.Task[None] | None = None
        self._ws_connected = asyncio.Event()
        self._stopping = False
        self._last_error: str | None = None
        self._ws_last_error: str | None = None
        self._refresh = asyncio.Event()
        self._refresh_not_before = 0.0
        self._generation = 0
        self._recent_writes: dict[str, tuple[float, Any]] = {}
        self._associated_set_addresses: dict[str, tuple[str, ...]] = {}
        self._force_next_snapshot = False
        self._ws_last_connected_monotonic: float | None = None

    async def async_start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._poll(), name="theben_smartstart_poll")
        if self._websocket_task is None:
            self._websocket_task = asyncio.create_task(
                self._websocket_loop(), name="theben_smartstart_websocket"
            )

    async def async_stop(self) -> None:
        self._stopping = True
        tasks = [task for task in (self._websocket_task, self._task) if task is not None]
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._task = None
        self._websocket_task = None

    async def async_write(self, address: str, value: Any, value_type: str) -> None:
        # Never queue a user command behind a slow full-project snapshot. A
        # snapshot started before this write is discarded by _poll instead.
        self._generation += 1
        await self._client.async_write_datapoint(address, value, value_type)
        self._recent_writes[address] = (time.monotonic(), value)
        # The gateway may acknowledge before its datapoint snapshot reflects the
        # transmitted command. Avoid an immediately stale read-back.
        self._refresh_not_before = time.monotonic() + 0.5
        self._refresh.set()

    async def async_read(self, address: str) -> None:
        # Entity startup reads are coalesced into one bulk refresh.
        self._refresh.set()

    async def async_force_read(self) -> None:
        # Trigger a snapshot whose values bypass the recent-write filter; used
        # by entities that are still waiting for an acknowledgement.
        self._force_next_snapshot = True
        self._refresh.set()

    def declare_association(self, set_address: str, *state_addresses: str) -> None:
        """Register which status addresses belong to a written address.

        KNX separates the group address a command is written to from the
        status address its feedback arrives on; the recent-write filter must
        check both.
        """
        for state_address in state_addresses:
            if not state_address:
                continue
            known = self._associated_set_addresses.get(state_address, ())
            if set_address and set_address not in known:
                self._associated_set_addresses[state_address] = (*known, set_address)

    def seconds_since_websocket_connect(self) -> float | None:
        """Seconds since the push connection was last established.

        Entities use this to extend their stale-snapshot protection across a
        reconnect: after an authentication renewal the gateway replays cached
        (superseded) values that can arrive long after the command itself.
        """
        if self._ws_last_connected_monotonic is None:
            return None
        return time.monotonic() - self._ws_last_connected_monotonic

    def async_subscribe(self, address: str, value_type: str, callback: DatapointValueCallback) -> Callable[[], None]:
        item = (value_type, callback)
        self._callbacks[address].append(item)

        def unsubscribe() -> None:
            callbacks = self._callbacks.get(address, [])
            if item in callbacks:
                callbacks.remove(item)
            if not callbacks:
                self._callbacks.pop(address, None)

        return unsubscribe

    def _value_type(self, address: str) -> str:
        callbacks = self._callbacks.get(address)
        return callbacks[0][0] if callbacks else "binary"

    def _dispatch(self, values: dict[str, Any]) -> None:
        for address, value in values.items():
            for _value_type, callback in tuple(self._callbacks.get(address, ())):
                callback(address, value)

    def _dispatch_snapshot(self, values: dict[str, Any]) -> None:
        now = time.monotonic()
        filtered: dict[str, Any] = {}
        for address, value in values.items():
            if self._withheld_by_recent_write(address, value, now):
                continue
            filtered[address] = value
        self._dispatch(filtered)

    def _withheld_by_recent_write(self, address: str, value: Any, now: float) -> bool:
        candidates = (address, *self._associated_set_addresses.get(address, ()))
        for candidate in candidates:
            recent = self._recent_writes.get(candidate)
            if (
                recent is not None
                and now - recent[0] < WRITE_SNAPSHOT_SUPPRESS_SECONDS
                and not _values_match(value, recent[1])
            ):
                LOGGER.debug(
                    "Withholding snapshot value for %s: fetched after a recent write to %s",
                    address,
                    candidate,
                )
                return True
        return False

    def _handle_ws_message(self, payload: str) -> None:
        try:
            message = json.loads(payload)
        except json.JSONDecodeError:
            LOGGER.debug("SMARTstart WebSocket push sent invalid JSON: %s", payload[:200])
            return
        if not isinstance(message, dict) or message.get("type") != "datapoints":
            return
        data = message.get("data")
        if not isinstance(data, list):
            return
        values: dict[str, Any] = {}
        for item in data:
            if not isinstance(item, dict) or "address" not in item:
                continue
            address = str(item["address"])
            if address not in self._callbacks:
                continue
            try:
                values[address] = AsyncSmartstartClient._decode(item.get("value"), self._value_type(address))
            except SmartstartProtocolError:
                LOGGER.debug("SMARTstart WebSocket push sent an invalid value for %s", address)
        self._dispatch(values)

    async def _websocket_loop(self) -> None:
        backoff = WEBSOCKET_RECONNECT_MIN
        while not self._stopping:
            try:
                connection = await self._client.async_open_websocket()
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 - reconnect regardless of the failure reason
                error = type(err).__name__
                if error != self._ws_last_error:
                    LOGGER.warning("SMARTstart WebSocket push connect failed (%s)", error)
                    self._ws_last_error = error
                if getattr(err, "status", None) in {401, 403} or isinstance(err, SmartstartAuthenticationError):
                    self._client.invalidate_token()
                self._ws_connected.clear()
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, WEBSOCKET_RECONNECT_MAX)
                continue
            backoff = WEBSOCKET_RECONNECT_MIN
            self._ws_last_error = None
            self._ws_connected.set()
            self._ws_last_connected_monotonic = time.monotonic()
            # Seed entity states with an HTTP snapshot; afterwards the push
            # connection delivers every change immediately.
            self._refresh.set()
            LOGGER.info("SMARTstart WebSocket push connected (%s)", self._client.websocket_url)
            try:
                async for message in connection:
                    type_name = getattr(message.type, "name", str(message.type))
                    if type_name == "TEXT":
                        self._handle_ws_message(message.data)
                    elif type_name in {"CLOSING", "CLOSED", "ERROR"}:
                        break
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 - keep entities live via polling fallback
                if type(err).__name__ != self._ws_last_error:
                    LOGGER.warning("SMARTstart WebSocket push failed (%s)", type(err).__name__)
                    self._ws_last_error = type(err).__name__
            finally:
                self._ws_connected.clear()
                try:
                    await connection.close()
                except Exception:  # noqa: BLE001 - cleanup best effort
                    pass
            if self._stopping:
                break
            LOGGER.info("SMARTstart WebSocket push closed; reconnecting")
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, WEBSOCKET_RECONNECT_MAX)

    async def _poll(self) -> None:
        while True:
            try:
                interval = WEBSOCKET_KEEPALIVE_INTERVAL if self._ws_connected.is_set() else self._poll_interval
                try:
                    await asyncio.wait_for(self._refresh.wait(), timeout=interval)
                except TimeoutError:
                    pass
                self._refresh.clear()
                delay = self._refresh_not_before - time.monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
                if self._callbacks:
                    snapshot_generation = self._generation
                    values = await self._client.async_get_datapoints(
                        {address: self._value_type(address) for address in self._callbacks}
                    )
                    if snapshot_generation == self._generation:
                        if self._force_next_snapshot:
                            self._force_next_snapshot = False
                            self._dispatch(values)
                        else:
                            self._dispatch_snapshot(values)
                if self._last_error is not None:
                    LOGGER.info("SMARTstart datapoint polling recovered")
                    self._last_error = None
            except asyncio.CancelledError:
                raise
            except Exception as err:  # Keep the last known entity state while the gateway is offline.
                error = type(err).__name__
                if error != self._last_error:
                    LOGGER.warning("SMARTstart datapoint polling failed (%s)", error)
                    self._last_error = error
