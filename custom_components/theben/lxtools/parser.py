from __future__ import annotations

from pathlib import Path
from typing import Iterable
import xml.etree.ElementTree as ET

from .models import Channel, ChannelKind, Device, Floor, Function, Group, Project, Room, Scene, datapoint_from_xml


_NAMESPACE = {"lx": "http://www.theben.de/LUXORplug/2016/12"}


def _iter_channels(device_el: ET.Element) -> Iterable[Channel]:
    for tag, kind in (("sensor", ChannelKind.SENSOR), ("actuator", ChannelKind.ACTUATOR)):
        for channel in device_el.findall(f"lx:{tag}", _NAMESPACE):
            channel_obj = Channel(
                name=channel.get("name", ""),
                kind=kind,
                id=channel.get("id"),
                affected=channel.get("affected", "0") == "1",
            )
            for param in channel.findall("lx:parameter", _NAMESPACE):
                name = param.get("name")
                value = param.get("value")
                if name is not None and value is not None:
                    channel_obj.parameters[name] = value
            for dp in channel.findall("lx:datapoint", _NAMESPACE):
                dp_obj = datapoint_from_xml(
                    address=dp.get("address", ""),
                    role=dp.get("role", ""),
                    dp_id=dp.get("id"),
                )
                channel_obj.datapoints.append(dp_obj)
            yield channel_obj


def parse_lxp(path: str | Path) -> Project:
    xml_path = Path(path)
    return parse_lxp_xml(ET.parse(xml_path).getroot(), xml_path.stem)


def parse_lxp_text(xml: str) -> Project:
    """Parse an LXP XML document obtained from an API response."""
    root = ET.fromstring(xml)
    return parse_lxp_xml(root, "SMARTstart")


def parse_lxp_xml(root: ET.Element, fallback_name: str) -> Project:
    """Build a project from an already parsed LXP root."""

    project = Project(name=root.get("name", fallback_name))
    for device in root.findall("lx:devices/lx:device", _NAMESPACE):
        device_obj = Device(
            name=device.get("name", ""),
            app_id=device.get("appId"),
            address=device.get("address"),
            serial_number=device.get("serialNumber"),
            id=device.get("id"),
            is_virtual=device.get("virtual", "0") == "1",
        )
        device_obj.channels.extend(list(_iter_channels(device)))
        project.devices.append(device_obj)

    groups_el = root.find("lx:groups", _NAMESPACE)
    if groups_el is not None:
        for group_el in groups_el.findall("lx:group", _NAMESPACE):
            group = Group(
                name=group_el.get("name", ""),
                address=group_el.get("address"),
                id=group_el.get("id"),
            )
            for sensor_ref in group_el.findall("lx:sensor-refs/lx:sensor-ref", _NAMESPACE):
                ref = sensor_ref.get("ref")
                if ref:
                    group.sensor_refs.append(ref)
            project.groups.append(group)

    scenes_el = root.find("lx:scenes", _NAMESPACE)
    if scenes_el is not None:
        for scene_el in scenes_el.findall("lx:scene", _NAMESPACE):
            project.scenes.append(
                Scene(
                    name=scene_el.get("name", ""),
                    number=scene_el.get("number"),
                    id=scene_el.get("id"),
                )
            )

    floors_el = root.find("lx:floors", _NAMESPACE)
    if floors_el is not None:
        for floor_el in floors_el.findall("lx:floor", _NAMESPACE):
            floor = Floor(name=floor_el.get("name", ""), id=floor_el.get("id"))
            for room_el in floor_el.findall("lx:room", _NAMESPACE):
                room = Room(name=room_el.get("name", ""), id=room_el.get("id"))
                for func_el in room_el.findall("lx:function", _NAMESPACE):
                    function = Function(
                        type=func_el.get("type", ""),
                        id=func_el.get("id"),
                        type_index=func_el.get("typeIndex"),
                        name=func_el.get("name", ""),
                        address=func_el.get("address"),
                        unit=func_el.get("unit"),
                        status_type=func_el.get("statusType"),
                    )
                    for act_ref in func_el.findall("lx:actuator-ref", _NAMESPACE):
                        ref = act_ref.get("ref")
                        if ref:
                            function.actuator_refs.append(ref)
                    for group_ref in func_el.findall("lx:group-refs/lx:group-ref", _NAMESPACE):
                        ref = group_ref.get("ref")
                        if ref:
                            function.group_refs.append(ref)
                    for sensor_ref in func_el.findall("lx:sensor-refs/lx:sensor-ref", _NAMESPACE):
                        ref = sensor_ref.get("ref")
                        if ref:
                            function.sensor_refs.append(ref)
                    for scene_ref in func_el.findall("lx:scene-ref", _NAMESPACE):
                        ref = scene_ref.get("ref")
                        if ref:
                            function.scene_refs.append(ref)
                    room.functions.append(function)
                floor.rooms.append(room)
            project.floors.append(floor)

    return project
