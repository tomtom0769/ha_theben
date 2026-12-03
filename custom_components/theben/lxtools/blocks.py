from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterable, List


class BlockKind(str, Enum):
    STATUS = "status"
    BINARY = "binary"
    PERCENTAGE = "percentage"
    UP_DOWN_STOP = "up_down_stop"
    TEMPERATURE = "temperature"
    SETPOINT = "setpoint"
    MODE = "mode"
    SPEED = "speed"
    ILLUMINANCE = "illuminance"
    SAFETY = "safety"
    POSITION = "position"
    TILT = "tilt"
    COLOR = "color"


@dataclass(frozen=True)
class FunctionBlock:
    kind: BlockKind
    datapoints: List["Datapoint"]
    commands: List["Datapoint"]
    statuses: List["Datapoint"]

    def all_datapoints(self) -> Iterable["Datapoint"]:
        return self.datapoints


class StatusBlock(FunctionBlock):
    pass


class BinaryBlock(FunctionBlock):
    pass


class PercentageBlock(FunctionBlock):
    pass


class UpDownStopBlock(FunctionBlock):
    pass


class TemperatureBlock(FunctionBlock):
    pass


class SetpointBlock(FunctionBlock):
    pass


class ModeBlock(FunctionBlock):
    pass


_BLOCK_CLASS_BY_KIND = {
    BlockKind.STATUS: StatusBlock,
    BlockKind.BINARY: BinaryBlock,
    BlockKind.PERCENTAGE: PercentageBlock,
    BlockKind.UP_DOWN_STOP: UpDownStopBlock,
    BlockKind.TEMPERATURE: TemperatureBlock,
    BlockKind.SETPOINT: SetpointBlock,
    BlockKind.MODE: ModeBlock,
}


def block_class_for(kind: BlockKind) -> type[FunctionBlock]:
    return _BLOCK_CLASS_BY_KIND.get(kind, FunctionBlock)
