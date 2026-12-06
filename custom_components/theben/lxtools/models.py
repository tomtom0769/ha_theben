from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional

from .blocks import BlockKind, FunctionBlock, block_class_for
from .mapping import Direction, role_spec


class ChannelKind(str, Enum):
    SENSOR = "sensor"
    ACTUATOR = "actuator"


@dataclass(frozen=True)
class Datapoint:
    address: str
    role: str
    id: Optional[str] = None
    english_role: Optional[str] = None
    block_kind: Optional[BlockKind] = None
    direction: Optional[Direction] = None


@dataclass
class Channel:
    name: str
    kind: ChannelKind
    id: Optional[str] = None
    datapoints: List[Datapoint] = field(default_factory=list)
    parameters: Dict[str, str] = field(default_factory=dict)
    affected: bool = False

    def blocks(self) -> List[FunctionBlock]:
        by_kind: dict[BlockKind, dict[str, list[Datapoint]]] = {}
        for dp in self.datapoints:
            if not dp.block_kind:
                continue
            bucket = by_kind.setdefault(dp.block_kind, {"commands": [], "statuses": [], "all": []})
            bucket["all"].append(dp)
            if dp.direction == Direction.COMMAND:
                bucket["commands"].append(dp)
            elif dp.direction == Direction.STATUS:
                bucket["statuses"].append(dp)

        blocks: List[FunctionBlock] = []
        for kind, payload in by_kind.items():
            cls = block_class_for(kind)
            blocks.append(
                cls(
                    kind=kind,
                    datapoints=payload["all"],
                    commands=payload["commands"],
                    statuses=payload["statuses"],
                )
            )
        return blocks


@dataclass
class Device:
    name: str
    app_id: Optional[str]
    address: Optional[str]
    serial_number: Optional[str]
    id: Optional[str]
    is_virtual: bool
    channels: List[Channel] = field(default_factory=list)


@dataclass
class Function:
    type: str
    id: Optional[str]
    type_index: Optional[str]
    actuator_refs: List[str] = field(default_factory=list)
    group_refs: List[str] = field(default_factory=list)
    sensor_refs: List[str] = field(default_factory=list)
    scene_refs: List[str] = field(default_factory=list)
    name: str = ""
    address: Optional[str] = None
    unit: Optional[str] = None
    status_type: Optional[str] = None


@dataclass
class Group:
    """A project-level LUXORliving group address."""

    name: str
    address: Optional[str]
    id: Optional[str]
    sensor_refs: List[str] = field(default_factory=list)


@dataclass
class Scene:
    name: str
    number: Optional[str]
    id: Optional[str]


@dataclass
class Room:
    name: str
    id: Optional[str]
    functions: List[Function] = field(default_factory=list)


@dataclass
class Floor:
    name: str
    id: Optional[str]
    rooms: List[Room] = field(default_factory=list)


@dataclass
class Project:
    name: str
    devices: List[Device] = field(default_factory=list)
    floors: List[Floor] = field(default_factory=list)
    groups: List[Group] = field(default_factory=list)
    scenes: List[Scene] = field(default_factory=list)


def datapoint_from_xml(address: str, role: str, dp_id: Optional[str]) -> Datapoint:
    spec = role_spec(role)
    return Datapoint(
        address=address,
        role=role,
        id=dp_id,
        english_role=spec.english_name if spec else None,
        block_kind=spec.kind if spec else None,
        direction=spec.direction if spec else None,
    )
