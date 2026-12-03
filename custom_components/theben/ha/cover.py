"""Cover platform for the LuxorLiving integration."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from ..const import DOMAIN, RUNTIME_DATA
from .entities import KnxWatchAddress, LXEntity

_DEFAULT_TRAVELLING_SECONDS = 2.0
_ECHO_TOLERANCE = 1.0

try:
    from homeassistant.components.cover import ATTR_POSITION, ATTR_TILT_POSITION, CoverEntity, CoverEntityFeature
except ImportError:  # pragma: no cover - fallback for unit tests
    ATTR_POSITION = "position"
    ATTR_TILT_POSITION = "tilt_position"

    class CoverEntity:  # type: ignore[override]
        pass

    class CoverEntityFeature:  # type: ignore[override]
        OPEN = 1
        CLOSE = 2
        STOP = 4
        SET_POSITION = 8
        SET_TILT_POSITION = 128


class LXCoverEntity(LXEntity, CoverEntity):
    """LUXORliving cover entity backed by KNX telegrams."""

    def __init__(self, runtime_data: Any, model: Any) -> None:
        super().__init__(
            runtime_data,
            model.name,
            model.unique_id or model.position_state_address or model.move_long_address or model.name,
        )
        self._model = model
        self._position: int | None = None
        self._tilt: int | None = None
        self._moving_until = 0.0
        self._remembered_position: int | None = None
        self._remembered_tilt: int | None = None
        self._moving_target_position: int | None = None
        self._moving_target_tilt: int | None = None
        self._moving_start_position: int | None = None
        self._moving_start_tilt: int | None = None
        self._moving_timeout_task: asyncio.Task[None] | None = None

        features = CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.STOP
        if model.position_address:
            features |= CoverEntityFeature.SET_POSITION
        if model.angle_address:
            features |= CoverEntityFeature.SET_TILT_POSITION
        self._attr_supported_features = features

    @property
    def current_cover_position(self) -> int | None:
        return self._position

    @property
    def current_cover_tilt_position(self) -> int | None:
        return self._tilt

    @property
    def is_closed(self) -> bool | None:
        if self._position is None:
            return None
        return self._position == 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "knx_move_long_address": self._model.move_long_address,
            "knx_move_short_address": self._model.move_short_address,
            "knx_position_address": self._model.position_address,
            "knx_position_state_address": self._model.position_state_address,
            "knx_angle_address": self._model.angle_address,
            "knx_angle_state_address": self._model.angle_state_address,
            "travelling_time_down": self._model.travelling_time_down,
            "travelling_time_up": self._model.travelling_time_up,
        }

    def _watch_addresses(self) -> tuple[KnxWatchAddress, ...]:
        watches: list[KnxWatchAddress] = []
        if self._model.position_state_address:
            watches.append(KnxWatchAddress(self._model.position_state_address, "percent"))
        if self._model.angle_state_address:
            watches.append(KnxWatchAddress(self._model.angle_state_address, "percent"))
        return tuple(watches)

    def _handle_knx_value(self, destination: str, value: Any) -> bool:
        if value is None:
            return False
        if destination == self._model.position_state_address:
            # LUXORliving height is 0% open and 100% closed; Home Assistant
            # cover position uses the inverse convention.
            position = 100 - int(round(float(value)))
            if self._moving_active():
                # Only statuses proving progress towards the target are
                # remembered: travel statuses approach it monotonically,
                # while the actuator's pre-command echo and delayed gateway
                # replays do not.
                if self._tracks_target(self._moving_target_position, self._moving_start_position, self._remembered_position, position):
                    self._remembered_position = position
                return False
            changed = position != self._position
            self._position = position
            return changed
        if destination == self._model.angle_state_address:
            tilt = int(round(float(value)))
            if self._moving_active():
                if self._tracks_target(self._moving_target_tilt, self._moving_start_tilt, self._remembered_tilt, tilt):
                    self._remembered_tilt = tilt
                return False
            changed = tilt != self._tilt
            self._tilt = tilt
            return changed
        return False

    @staticmethod
    def _tracks_target(target: int | None, start: int | None, remembered: int | None, value: int) -> bool:
        if target is None or start is None:
            return True
        distance = abs(value - target)
        return (
            distance < abs(start - target) - _ECHO_TOLERANCE
            or (remembered is not None and distance <= abs(remembered - target))
        )

    def _knx_address_associations(self) -> tuple[tuple[str, str], ...]:
        pairs: list[tuple[str, str]] = []
        if self._model.position_address and self._model.position_state_address:
            pairs.append((self._model.position_address, self._model.position_state_address))
        if self._model.angle_address and self._model.angle_state_address:
            pairs.append((self._model.angle_address, self._model.angle_state_address))
        return tuple(pairs)

    def _travelling_seconds(self, closing: bool) -> float:
        down = getattr(self._model, "travelling_time_down", None)
        up = getattr(self._model, "travelling_time_up", None)
        seconds = down if closing else up
        if seconds is None:
            seconds = up if closing else down
        if seconds is None:
            return _DEFAULT_TRAVELLING_SECONDS
        return max(1.0, float(seconds))

    def _moving_active(self) -> bool:
        if self._moving_until <= 0.0 or time.monotonic() >= self._moving_until:
            return False
        transport = getattr(self._runtime_data, "datapoint_transport", None)
        return bool(getattr(transport, "is_eventually_consistent", False))

    def _open_moving_window(self, closing: bool, target_position: int | None = None, target_tilt: int | None = None) -> None:
        transport = getattr(self._runtime_data, "datapoint_transport", None)
        if not getattr(transport, "is_eventually_consistent", False):
            return
        now = time.monotonic()
        self._moving_until = now + self._travelling_seconds(closing)
        self._remembered_position = None
        self._remembered_tilt = None
        self._moving_target_position = target_position
        self._moving_target_tilt = target_tilt
        # Captured before the caller applies its optimistic target: the
        # pre-command position bounds which statuses count as progress.
        self._moving_start_position = self._position
        self._moving_start_tilt = self._tilt
        self._schedule_moving_timeout()

    def _end_moving_window(self) -> None:
        self._moving_until = 0.0
        self._remembered_position = None
        self._remembered_tilt = None
        self._moving_target_position = None
        self._moving_target_tilt = None
        self._moving_start_position = None
        self._moving_start_tilt = None
        if self._moving_timeout_task is not None:
            self._moving_timeout_task.cancel()

    def _extend_moving_window(self, closing: bool) -> None:
        # The travel starts only once the command reached the actuator, so
        # anchor the window at write completion: it must cover the whole
        # travel including the API call latency.
        self._moving_until = time.monotonic() + self._travelling_seconds(closing)
        self._schedule_moving_timeout()

    def _schedule_moving_timeout(self) -> None:
        if self._moving_timeout_task is not None:
            self._moving_timeout_task.cancel()
        self._moving_timeout_task = asyncio.get_running_loop().create_task(self._async_moving_timeout())

    async def _async_moving_timeout(self) -> None:
        try:
            await asyncio.sleep(max(0.0, self._moving_until - time.monotonic()))
        except asyncio.CancelledError:
            raise
        self._moving_until = 0.0
        position, tilt = self._remembered_position, self._remembered_tilt
        self._remembered_position = None
        self._remembered_tilt = None
        changed = (position is not None and position != self._position) or (
            tilt is not None and tilt != self._tilt
        )
        if position is not None:
            self._position = position
        if tilt is not None:
            self._tilt = tilt
        if changed:
            self.async_write_ha_state()

    async def async_open_cover(self, **kwargs: Any) -> None:
        self._open_moving_window(closing=False, target_position=100)
        try:
            await self._async_send_knx(self._model.move_long_address, False, "binary")
        except Exception:
            self._end_moving_window()
            raise
        self._extend_moving_window(closing=False)
        # The up/down arrows drive the cover: the tile waits for the reported
        # end position instead of jumping optimistically to the target. Only
        # without any status address is the target shown optimistically.
        if not self._model.position_state_address:
            self._position = 100
        self.async_write_ha_state()

    async def async_close_cover(self, **kwargs: Any) -> None:
        self._open_moving_window(closing=True, target_position=0)
        try:
            await self._async_send_knx(self._model.move_long_address, True, "binary")
        except Exception:
            self._end_moving_window()
            raise
        self._extend_moving_window(closing=True)
        if not self._model.position_state_address:
            self._position = 0
        self.async_write_ha_state()

    async def async_stop_cover(self, **kwargs: Any) -> None:
        await self._async_send_knx(self._model.move_short_address, True, "binary")
        # The cover halts mid-travel; let its status flow immediately again.
        self._end_moving_window()
        self._moving_target_position = None
        self._moving_target_tilt = None

    async def async_set_cover_position(self, **kwargs: Any) -> None:
        position = kwargs.get(ATTR_POSITION)
        if position is None:
            return
        position = int(position)
        closing = self._position is None or position < self._position
        self._open_moving_window(closing=closing, target_position=position)
        try:
            await self._async_send_knx(self._model.position_address, 100 - position, "percent")
        except Exception:
            self._end_moving_window()
            raise
        self._extend_moving_window(closing=closing)
        self._position = position
        self.async_write_ha_state()

    async def async_set_cover_tilt_position(self, **kwargs: Any) -> None:
        tilt = kwargs.get(ATTR_TILT_POSITION)
        if tilt is None:
            return
        tilt = int(tilt)
        self._open_moving_window(closing=False, target_tilt=tilt)
        try:
            await self._async_send_knx(self._model.angle_address, tilt, "percent")
        except Exception:
            self._end_moving_window()
            raise
        self._extend_moving_window(closing=False)
        self._tilt = tilt
        self.async_write_ha_state()


async def async_setup_entry(hass: Any, entry: Any, async_add_entities: Any) -> None:
    """Set up LuxorLiving cover entities from a config entry."""
    runtime_data = hass.data[DOMAIN][entry.entry_id][RUNTIME_DATA]
    entities = [LXCoverEntity(runtime_data, item) for item in runtime_data.project.covers]
    async_add_entities(entities)
