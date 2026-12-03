"""Light platform for the LuxorLiving integration."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from ..const import (
    CONNECTOR_BLUETOOTH_MESH,
    CONF_CONNECTOR_TYPE,
    CONF_MESH_STACK,
    DEFAULT_MESH_STACK,
    DOMAIN,
    MESH_COORDINATOR,
    MESH_STACK_DEVICE_540,
    RUNTIME_DATA,
)
from .entities import KnxWatchAddress, LXEntity, knx_binary_value

LOGGER = logging.getLogger(__name__)

_SMARTSTART_FEEDBACK_GUARD_SECONDS = 12
_SMARTSTART_BRIGHTNESS_GUARD_SECONDS = 3
_SMARTSTART_FEEDBACK_SETTLE_SECONDS = 3
_SMARTSTART_FEEDBACK_PERCENT_TOLERANCE = 1.0
_SMARTSTART_FEEDBACK_DEVIATION_LIMIT = 20.0
_SMARTSTART_RECONNECT_GRACE_SECONDS = 15.0
_DEFAULT_DIMMING_SECONDS = 2.0


try:
    from homeassistant.components.light import ATTR_BRIGHTNESS, ATTR_RGB_COLOR, ATTR_RGBW_COLOR, ColorMode, LightEntity
except ImportError:  # pragma: no cover - fallback for unit tests
    ATTR_BRIGHTNESS = "brightness"
    ATTR_RGB_COLOR = "rgb_color"
    ATTR_RGBW_COLOR = "rgbw_color"

    class ColorMode:  # type: ignore[override]
        ONOFF = "onoff"
        BRIGHTNESS = "brightness"
        RGB = "rgb"
        RGBW = "rgbw"

    class LightEntity:  # type: ignore[override]
        pass


def _brightness_to_percent(brightness: int) -> float:
    """Map HA's lowest slider position to KNX off and preserve full scale."""
    brightness = max(0, min(255, brightness))
    return 0.0 if brightness <= 1 else (brightness - 1) * 100 / 254


def _percent_to_brightness(percent: float) -> int:
    percent = max(0.0, min(100.0, percent))
    return 0 if percent <= 0 else max(2, min(255, round((percent / 100) * 254 + 1)))


def _rgb_color_from_knx(value: Any) -> tuple[int, int, int] | None:
    """Convert xknx's DPT 232.600 value to Home Assistant's RGB tuple."""
    if hasattr(value, "as_dict"):
        value = value.as_dict()
    try:
        components = (
            (value["red"], value["green"], value["blue"])
            if isinstance(value, dict)
            else tuple(value)
        )
        rgb_color = tuple(int(component) for component in components)
    except (KeyError, TypeError, ValueError):
        return None
    if len(rgb_color) != 3 or any(component < 0 or component > 255 for component in rgb_color):
        return None
    return rgb_color


def _rgbw_color_from_knx(value: Any) -> tuple[int, int, int, int] | None:
    """Convert xknx's DPT 251.600 value to Home Assistant's RGBW tuple."""
    if hasattr(value, "as_dict"):
        value = value.as_dict()
    try:
        components = (
            (value["red"], value["green"], value["blue"], value["white"])
            if isinstance(value, dict)
            else tuple(value)
        )
        rgbw_color = tuple(int(component) for component in components)
    except (KeyError, TypeError, ValueError):
        return None
    if len(rgbw_color) != 4 or any(component < 0 or component > 255 for component in rgbw_color):
        return None
    return rgbw_color


class LXLightEntity(LXEntity, LightEntity):
    """LUXORliving light entity backed by KNX telegrams."""

    def __init__(self, runtime_data: Any, model: Any) -> None:
        super().__init__(runtime_data, model.name, model.unique_id or model.state_address or model.address or model.name)
        self._model = model
        self._is_on: bool | None = None
        self._brightness: int | None = None
        self._rgb_color: tuple[int, int, int] | None = None
        self._rgbw_color: tuple[int, int, int, int] | None = None
        self._pending_state: bool | None = None
        self._pending_state_until = 0.0
        self._pending_brightness_percent: float | None = None
        self._pending_brightness_until = 0.0
        self._pre_command_brightness_percent: float | None = None
        self._pre_command_until = 0.0
        dimmzeit = getattr(model, "dimmzeit", None)
        self._dim_time = float(dimmzeit) if dimmzeit and float(dimmzeit) > 0 else _DEFAULT_DIMMING_SECONDS
        self._dimming_until = 0.0
        self._remembered_brightness_percent: float | None = None
        self._window_start_percent: float | None = None
        self._dim_timeout_task: asyncio.Task[None] | None = None
        self._attr_color_mode = (
            ColorMode.RGBW
            if getattr(model, "color_value_type", None) == "251.600"
            else ColorMode.RGB
            if getattr(model, "color_value_type", None) == "232.600"
            else ColorMode.BRIGHTNESS
            if model.brightness_address
            else ColorMode.ONOFF
        )
        self._attr_supported_color_modes = {self._attr_color_mode}

    @property
    def is_on(self) -> bool | None:
        return self._is_on

    @property
    def brightness(self) -> int | None:
        return self._brightness

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        return self._rgb_color

    @property
    def rgbw_color(self) -> tuple[int, int, int, int] | None:
        return self._rgbw_color

    @property
    def color_mode(self) -> str:
        """Return the single color mode advertised by this KNX light."""
        return self._attr_color_mode

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "knx_address": self._model.address,
            "knx_state_address": self._model.state_address,
            "knx_brightness_address": self._model.brightness_address,
            "knx_brightness_state_address": self._model.brightness_state_address,
            "knx_color_address": getattr(self._model, "color_address", None),
            "knx_color_state_address": getattr(self._model, "color_state_address", None),
            "knx_color_value_type": getattr(self._model, "color_value_type", None),
        }

    def _watch_addresses(self) -> tuple[KnxWatchAddress, ...]:
        watches: list[KnxWatchAddress] = []
        if self._model.state_address:
            watches.append(KnxWatchAddress(self._model.state_address, "binary"))
        if self._model.brightness_state_address:
            watches.append(KnxWatchAddress(self._model.brightness_state_address, "percent"))
        if getattr(self._model, "color_state_address", None):
            watches.append(
                KnxWatchAddress(
                    self._model.color_state_address,
                    getattr(self._model, "color_value_type", None) or "232.600",
                )
            )
        return tuple(watches)

    def _knx_address_associations(self) -> tuple[tuple[str, str], ...]:
        pairs: list[tuple[str, str]] = []
        if self._model.address and self._model.state_address:
            pairs.append((self._model.address, self._model.state_address))
        if self._model.brightness_address and self._model.brightness_state_address:
            pairs.append((self._model.brightness_address, self._model.brightness_state_address))
        color_address = getattr(self._model, "color_address", None)
        color_state_address = getattr(self._model, "color_state_address", None)
        if color_address and color_state_address:
            pairs.append((color_address, color_state_address))
        return tuple(pairs)

    def _handle_knx_value(self, destination: str, value: Any) -> bool:
        changed = False
        if destination == self._model.state_address and value is not None:
            is_on = knx_binary_value(value)
            if self._ignore_stale_feedback(is_on):
                return False
            changed = is_on != self._is_on
            self._is_on = is_on
            if self._pending_brightness_percent is None:
                self._clear_pending_state_if_matches(is_on)
            if not is_on and self._brightness is not None:
                self._brightness = 0
        elif destination == self._model.brightness_state_address and value is not None:
            brightness_percent = float(value)
            brightness = _percent_to_brightness(brightness_percent)
            if self._dimming_active():
                # The LUXORliving app model: during the parametrised dimming
                # time every status update is only remembered; the last one
                # is applied when the window elapses. Only statuses proving
                # progress towards the commanded value are remembered: ramp
                # statuses approach it monotonically, while the actuator's
                # pre-command echo and delayed gateway replays do not.
                target = self._pending_brightness_percent
                start = self._window_start_percent
                distance = (
                    abs(brightness_percent - target)
                    if target is not None
                    else None
                )
                if (
                    target is None
                    or start is None
                    or distance < abs(start - target) - _SMARTSTART_FEEDBACK_PERCENT_TOLERANCE
                    or (
                        self._remembered_brightness_percent is not None
                        and distance <= abs(self._remembered_brightness_percent - target)
                    )
                ):
                    self._remembered_brightness_percent = brightness_percent
                self._log_ignored_feedback(brightness > 0, brightness_percent, "dimming window is open")
                return False
            if self._ignore_stale_feedback(brightness > 0, brightness_percent):
                return False
            if (
                self._pending_state is not None
                and self._pending_brightness_percent is not None
                and abs(brightness_percent - self._pending_brightness_percent) > _SMARTSTART_FEEDBACK_PERCENT_TOLERANCE
            ):
                LOGGER.debug(
                    "%s: applying SMARTstart feedback percent=%s while commanding percent=%s",
                    self._model.name,
                    brightness_percent,
                    self._pending_brightness_percent,
                )
            changed = brightness != self._brightness or self._is_on is not True
            self._brightness = brightness
            self._is_on = brightness > 0
            self._clear_pending_state_if_matches(brightness > 0, brightness_percent)
        elif destination == getattr(self._model, "color_state_address", None) and value is not None:
            if getattr(self._model, "color_value_type", None) == "251.600":
                rgbw_color = _rgbw_color_from_knx(value)
                if rgbw_color is None:
                    return False
                changed = rgbw_color != self._rgbw_color
                self._rgbw_color = rgbw_color
                return changed
            rgb_color = _rgb_color_from_knx(value)
            if rgb_color is None:
                return False
            changed = rgb_color != self._rgb_color
            self._rgb_color = rgb_color
        return changed

    def _ignore_stale_feedback(self, is_on: bool, brightness_percent: float | None = None) -> bool:
        """Ignore SMARTstart snapshots older than the command they follow."""
        if not (
            getattr(getattr(self._runtime_data, "datapoint_transport", None), "is_eventually_consistent", False)
            and self._pending_state is not None
        ):
            return False
        now = time.monotonic()
        if is_on != self._pending_state:
            if now < self._pending_state_until:
                self._log_ignored_feedback(is_on, brightness_percent, "state differs while the command window is open")
                return True
            return False
        if brightness_percent is None or self._pending_brightness_percent is None:
            return False
        if abs(brightness_percent - self._pending_brightness_percent) <= _SMARTSTART_FEEDBACK_PERCENT_TOLERANCE:
            return False
        # A differing brightness counts as a stale pre-command snapshot while
        # the write race window is open, or while it still reports the
        # pre-command brightness: the gateway may lag the write until the
        # actuator has confirmed (e.g. during a dimming ramp). Any other
        # differing value is authoritative (a minimum-brightness clamp, a
        # ramp status or an external change) and wins immediately.
        if now < self._pending_brightness_until:
            self._log_ignored_feedback(is_on, brightness_percent, "write race window is open")
            return True
        if (
            self._pre_command_brightness_percent is not None
            and now < self._staleness_deadline(now)
            and abs(brightness_percent - self._pre_command_brightness_percent) <= _SMARTSTART_FEEDBACK_PERCENT_TOLERANCE
        ):
            self._log_ignored_feedback(is_on, brightness_percent, "value still equals the pre-command brightness")
            return True
        if (
            now < self._staleness_deadline(now)
            and abs(brightness_percent - self._pending_brightness_percent) > _SMARTSTART_FEEDBACK_DEVIATION_LIMIT
        ):
            # A status far from the commanded value is the actuator still
            # reporting its position from a superseded ramp (rapid slider
            # drags) or a gateway replay after a reconnect, not the result of
            # this command. A near-target deviation (e.g. a minimum-brightness
            # clamp) stays authoritative.
            self._log_ignored_feedback(is_on, brightness_percent, "value is a ramp status far from the commanded brightness")
            return True
        return False

    def _staleness_deadline(self, now: float) -> float:
        """How long delayed feedback stays suspect for the current command."""
        deadline = self._pre_command_until
        transport = getattr(self._runtime_data, "datapoint_transport", None)
        since_connect = getattr(transport, "seconds_since_websocket_connect", None)
        if callable(since_connect):
            since = since_connect()
            if since is not None:
                # A renewed push connection replays cached values that can
                # arrive long after the command windows have closed.
                deadline = max(deadline, now - since + _SMARTSTART_RECONNECT_GRACE_SECONDS)
        return deadline

    def _log_ignored_feedback(self, is_on: bool, brightness_percent: float | None, reason: str) -> None:
        LOGGER.debug(
            "%s: ignoring stale SMARTstart feedback (on=%s, percent=%s): %s",
            self._model.name,
            is_on,
            brightness_percent,
            reason,
        )

    def _clear_pending_state_if_matches(self, is_on: bool, brightness_percent: float | None = None) -> None:
        if self._pending_state != is_on:
            return
        if (
            brightness_percent is not None
            and self._pending_brightness_percent is not None
            and abs(brightness_percent - self._pending_brightness_percent) > _SMARTSTART_FEEDBACK_PERCENT_TOLERANCE
        ):
            return
        # The actuator confirmed the command, but a snapshot fetched before
        # the write may still be in flight and arrive afterwards. Keep a
        # short settle guard on the confirmed values so that snapshot cannot
        # flip the tile back to the pre-command state.
        self._pending_state = is_on
        if brightness_percent is not None:
            self._pending_brightness_percent = brightness_percent
        now = time.monotonic()
        self._pending_state_until = now + _SMARTSTART_FEEDBACK_SETTLE_SECONDS
        self._pending_brightness_until = now + _SMARTSTART_FEEDBACK_SETTLE_SECONDS

    def _set_pending_state(
        self,
        is_on: bool,
        brightness_percent: float | None = None,
        previous_brightness_percent: float | None = None,
    ) -> None:
        now = time.monotonic()
        if self._pending_state is None or now >= self._pending_state_until:
            # First command after an idle period: remember the pre-command
            # brightness so delayed snapshots still reporting it can be
            # recognised even after the race window has closed.
            self._pre_command_brightness_percent = previous_brightness_percent
            self._pre_command_until = now + _SMARTSTART_FEEDBACK_GUARD_SECONDS
        # The LUXORliving app model: while the parametrised dimming time
        # runs, status feedback is only remembered (never applied); when the
        # window elapses the last remembered status updates the tile.
        self._dimming_until = now + self._dim_time
        self._remembered_brightness_percent = None
        self._window_start_percent = previous_brightness_percent
        self._schedule_dim_timeout()
        self._pending_state = is_on
        self._pending_brightness_percent = brightness_percent
        self._pending_state_until = now + _SMARTSTART_FEEDBACK_GUARD_SECONDS
        self._pending_brightness_until = now + _SMARTSTART_BRIGHTNESS_GUARD_SECONDS

    def _dimming_active(self) -> bool:
        if self._dimming_until <= 0.0 or time.monotonic() >= self._dimming_until:
            return False
        transport = getattr(self._runtime_data, "datapoint_transport", None)
        return bool(getattr(transport, "is_eventually_consistent", False))

    def _schedule_dim_timeout(self) -> None:
        if self._dim_timeout_task is not None:
            self._dim_timeout_task.cancel()
        self._dim_timeout_task = asyncio.get_running_loop().create_task(self._async_dim_timeout())

    async def _async_dim_timeout(self) -> None:
        try:
            await asyncio.sleep(max(0.0, self._dimming_until - time.monotonic()))
        except asyncio.CancelledError:
            raise
        self._dimming_until = 0.0
        remembered = self._remembered_brightness_percent
        self._remembered_brightness_percent = None
        # A binary off status may already have zeroed the tile; never
        # resurrect a brightness behind it.
        if remembered is None or self._is_on is False:
            return
        brightness = _percent_to_brightness(remembered)
        changed = brightness != self._brightness or self._is_on is not True
        self._brightness = brightness
        self._is_on = brightness > 0
        if changed:
            self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        brightness = kwargs.get(ATTR_BRIGHTNESS)
        rgb_color = kwargs.get(ATTR_RGB_COLOR)
        rgbw_color = kwargs.get(ATTR_RGBW_COLOR)
        previous_on, previous_brightness, previous_rgb_color, previous_rgbw_color = (
            self._is_on,
            self._brightness,
            self._rgb_color,
            self._rgbw_color,
        )
        previous_pending_state, previous_pending_state_until = self._pending_state, self._pending_state_until
        previous_pending_brightness = self._pending_brightness_percent
        self._is_on = brightness is None or int(brightness) > 1
        brightness_percent = _brightness_to_percent(int(brightness)) if brightness is not None else None
        self._set_pending_state(
            self._is_on,
            brightness_percent,
            _brightness_to_percent(previous_brightness or 0),
        )
        if brightness is not None:
            self._brightness = 0 if int(brightness) <= 1 else int(brightness)
        if rgb_color is not None:
            self._rgb_color = tuple(int(component) for component in rgb_color)
        if rgbw_color is not None:
            self._rgbw_color = tuple(int(component) for component in rgbw_color)
        self.async_write_ha_state()

        try:
            if rgb_color is not None and getattr(self._model, "color_address", None):
                await self._async_send_knx(
                    self._model.color_address,
                    {"red": self._rgb_color[0], "green": self._rgb_color[1], "blue": self._rgb_color[2]},
                    getattr(self._model, "color_value_type", None) or "232.600",
                )
            if rgbw_color is not None and getattr(self._model, "color_address", None):
                await self._async_send_knx(
                    self._model.color_address,
                    {
                        "red": self._rgbw_color[0],
                        "green": self._rgbw_color[1],
                        "blue": self._rgbw_color[2],
                        "white": self._rgbw_color[3],
                    },
                    "251.600",
                )
            if brightness is not None and self._model.brightness_address:
                await self._async_send_knx(
                    self._model.brightness_address,
                    _brightness_to_percent(int(brightness)),
                    "percent",
                )
            elif rgb_color is None and rgbw_color is None and self._model.address:
                await self._async_send_knx(self._model.address, True, "binary")
        except Exception:
            self._is_on, self._brightness, self._rgb_color, self._rgbw_color = (
                previous_on,
                previous_brightness,
                previous_rgb_color,
                previous_rgbw_color,
            )
            self._pending_state, self._pending_state_until = previous_pending_state, previous_pending_state_until
            self._pending_brightness_percent = previous_pending_brightness
            self._dimming_until = 0.0
            self._remembered_brightness_percent = None
            if self._dim_timeout_task is not None:
                self._dim_timeout_task.cancel()
            self.async_write_ha_state()
            raise
        # A poll begun before the API write may have updated this entity while
        # awaiting the HTTP response. Retain the acknowledged local intent until
        # the subsequent, delayed snapshot is available.
        # The dimming ramp only starts once the command has reached the
        # actuator, so anchor the window at write completion: it must cover
        # the whole ramp including the API call latency.
        self._dimming_until = time.monotonic() + self._dim_time
        self._schedule_dim_timeout()
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        previous_on, previous_brightness = self._is_on, self._brightness
        previous_pending_state, previous_pending_state_until = self._pending_state, self._pending_state_until
        previous_pending_brightness = self._pending_brightness_percent
        self._is_on = False
        self._brightness = 0
        self._set_pending_state(False, None, _brightness_to_percent(previous_brightness or 0))
        self.async_write_ha_state()
        try:
            await self._async_send_knx(self._model.address, False, "binary")
        except Exception:
            self._is_on, self._brightness = previous_on, previous_brightness
            self._pending_state, self._pending_state_until = previous_pending_state, previous_pending_state_until
            self._pending_brightness_percent = previous_pending_brightness
            self._dimming_until = 0.0
            self._remembered_brightness_percent = None
            if self._dim_timeout_task is not None:
                self._dim_timeout_task.cancel()
            self.async_write_ha_state()
            raise
        # The dim-to-off ramp also starts only once the command reached the
        # actuator; anchor the window at write completion.
        self._dimming_until = time.monotonic() + self._dim_time
        self._schedule_dim_timeout()
        self.async_write_ha_state()


async def async_setup_entry(hass: Any, entry: Any, async_add_entities: Any) -> None:
    """Set up LuxorLiving light entities from a config entry."""
    if (getattr(entry, "data", {}) or {}).get(CONF_CONNECTOR_TYPE) == CONNECTOR_BLUETOOTH_MESH:
        if (getattr(entry, "data", {}) or {}).get(CONF_MESH_STACK, DEFAULT_MESH_STACK) == MESH_STACK_DEVICE_540:
            from ..device_540.light import async_setup_entry as async_setup_device_540
            await async_setup_device_540(hass, entry, async_add_entities)
            return
        from ..series_540.mesh.light import MeshLightEntity
        coordinator = hass.data[DOMAIN][entry.entry_id][MESH_COORDINATOR]
        async_add_entities(
            MeshLightEntity(coordinator, entry, element)
            for element in entry.data.get("mesh_elements", [])
        )
        return
    runtime_data = hass.data[DOMAIN][entry.entry_id][RUNTIME_DATA]
    entities = [LXLightEntity(runtime_data, item) for item in runtime_data.project.lights]
    async_add_entities(entities)
