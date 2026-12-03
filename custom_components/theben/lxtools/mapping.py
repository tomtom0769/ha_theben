from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict, Optional

from .blocks import BlockKind


class Direction(str, Enum):
    COMMAND = "command"
    STATUS = "status"
    VALUE = "value"


@dataclass(frozen=True)
class RoleSpec:
    english_name: str
    kind: BlockKind
    direction: Direction


ROLE_MAP: Dict[str, RoleSpec] = {
    # Binary on/off
    "OnOff": RoleSpec("on_off", BlockKind.BINARY, Direction.COMMAND),
    "SchaltenOnOff": RoleSpec("on_off", BlockKind.BINARY, Direction.COMMAND),
    "status@OnOff": RoleSpec("on_off_status", BlockKind.BINARY, Direction.STATUS),
    "StatusOnOff": RoleSpec("on_off_status", BlockKind.BINARY, Direction.STATUS),
    "Panik": RoleSpec("panic", BlockKind.BINARY, Direction.COMMAND),
    "ZentralAus": RoleSpec("central_off", BlockKind.BINARY, Direction.COMMAND),
    "WindowContact": RoleSpec("window_contact", BlockKind.BINARY, Direction.STATUS),
    "Regen": RoleSpec("rain", BlockKind.BINARY, Direction.STATUS),
    "DämmerungSperren": RoleSpec("twilight_block", BlockKind.BINARY, Direction.COMMAND),
    "SonnenschutzSperren": RoleSpec("sunshade_block", BlockKind.BINARY, Direction.COMMAND),
    "SicherheitWind1": RoleSpec("wind_safety_1", BlockKind.SAFETY, Direction.STATUS),
    "SicherheitWind2": RoleSpec("wind_safety_2", BlockKind.SAFETY, Direction.STATUS),
    "SicherheitFrost": RoleSpec("frost_safety", BlockKind.SAFETY, Direction.STATUS),
    "SicherheitRegen": RoleSpec("rain_safety", BlockKind.SAFETY, Direction.STATUS),

    # Dimming / percentage
    "DimmenRel": RoleSpec("dimming_relative", BlockKind.PERCENTAGE, Direction.COMMAND),
    "Dimmen%": RoleSpec("dimming", BlockKind.PERCENTAGE, Direction.COMMAND),
    "Status%": RoleSpec("dimming_status", BlockKind.PERCENTAGE, Direction.STATUS),
    "Dimmwertbegrenzung": RoleSpec("dimming_limit", BlockKind.PERCENTAGE, Direction.STATUS),
    "Farbvorgabe": RoleSpec("color", BlockKind.COLOR, Direction.COMMAND),
    "StatusFarbe": RoleSpec("color_status", BlockKind.COLOR, Direction.STATUS),
    "Höhe%": RoleSpec("position", BlockKind.POSITION, Direction.COMMAND),
    "Lamelle%": RoleSpec("tilt", BlockKind.TILT, Direction.COMMAND),
    "StatusHöhe%": RoleSpec("position_status", BlockKind.POSITION, Direction.STATUS),
    "StatusLamelle%": RoleSpec("tilt_status", BlockKind.TILT, Direction.STATUS),
    "Stellgrösse": RoleSpec("valve_position", BlockKind.PERCENTAGE, Direction.STATUS),
    "HelligkeitLinks": RoleSpec("illuminance_left", BlockKind.ILLUMINANCE, Direction.VALUE),
    "HelligkeitMitte": RoleSpec("illuminance_center", BlockKind.ILLUMINANCE, Direction.VALUE),
    "HelligkeitRechts": RoleSpec("illuminance_right", BlockKind.ILLUMINANCE, Direction.VALUE),
    "HelligkeitsschwelleVorgeben": RoleSpec("illuminance_threshold", BlockKind.ILLUMINANCE, Direction.COMMAND),

    # Up/down/stop
    "UpDown": RoleSpec("up_down", BlockKind.UP_DOWN_STOP, Direction.COMMAND),
    "StepStop": RoleSpec("step_stop", BlockKind.UP_DOWN_STOP, Direction.COMMAND),

    # Climate
    "Istwert": RoleSpec("current_temperature", BlockKind.TEMPERATURE, Direction.VALUE),
    "Temperatur": RoleSpec("temperature", BlockKind.TEMPERATURE, Direction.VALUE),
    "Sollwert": RoleSpec("target_temperature", BlockKind.SETPOINT, Direction.COMMAND),
    "StatusSollwert": RoleSpec("target_temperature_status", BlockKind.SETPOINT, Direction.STATUS),
    "status@Sollwert": RoleSpec("target_temperature_status", BlockKind.SETPOINT, Direction.STATUS),
    "UmschaltenHeitzenKühlen": RoleSpec("heat_cool_mode", BlockKind.MODE, Direction.COMMAND),

    # Other numeric
    "Windgeschwindigkeit": RoleSpec("wind_speed", BlockKind.SPEED, Direction.VALUE),
}


def role_spec(role: str) -> Optional[RoleSpec]:
    return ROLE_MAP.get(role)
