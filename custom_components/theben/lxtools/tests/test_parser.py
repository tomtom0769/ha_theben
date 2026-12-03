from __future__ import annotations

from pathlib import Path

from custom_components.theben.lxtools.blocks import BlockKind
from custom_components.theben.lxtools.mapping import Direction
from custom_components.theben.lxtools.parser import parse_lxp


def test_parse_lxp_project_counts():
    project_path = Path(__file__).resolve().parents[4] / "testdata" / "lxp_01.lxp"
    project = parse_lxp(project_path)

    assert project.name == "Friedenskirche"
    assert len(project.devices) == 63

    sensor_channels = 0
    actuator_channels = 0
    datapoints = 0

    for device in project.devices:
        for channel in device.channels:
            if channel.kind.value == "sensor":
                sensor_channels += 1
            elif channel.kind.value == "actuator":
                actuator_channels += 1
            datapoints += len(channel.datapoints)

    assert sensor_channels == 156
    assert actuator_channels == 135
    assert datapoints == 918

    assert len(project.floors) == 3
    function_types = set()
    function_count = 0
    for floor in project.floors:
        for room in floor.rooms:
            for func in room.functions:
                function_types.add(func.type)
                function_count += 1
    assert function_types == {"Blind", "Dimming", "Heating", "Switch"}
    assert function_count == 88


def test_datapoint_role_mapping_and_blocks():
    project_path = Path(__file__).resolve().parents[4] / "testdata" / "lxp_01.lxp"
    project = parse_lxp(project_path)

    # Find a channel that has OnOff + status@OnOff
    candidate = None
    for device in project.devices:
        for channel in device.channels:
            roles = {dp.role for dp in channel.datapoints}
            if {"OnOff", "status@OnOff"}.issubset(roles):
                candidate = channel
                break
        if candidate:
            break

    assert candidate is not None

    onoff = next(dp for dp in candidate.datapoints if dp.role == "OnOff")
    status = next(dp for dp in candidate.datapoints if dp.role == "status@OnOff")

    assert onoff.english_role == "on_off"
    assert onoff.block_kind == BlockKind.BINARY
    assert onoff.direction == Direction.COMMAND

    assert status.english_role == "on_off_status"
    assert status.block_kind == BlockKind.BINARY
    assert status.direction == Direction.STATUS

    blocks = candidate.blocks()
    assert any(block.kind == BlockKind.BINARY for block in blocks)


def test_parse_sro_project_groups():
    project_path = Path(__file__).resolve().parents[4] / "testdata" / "lxp_03.lxp"
    project = parse_lxp(project_path)

    assert project.name == "Home"
    assert [(group.name, group.address) for group in project.groups] == [
        ("Zentral Aus", "10745"),
        ("Panik", "10744"),
        ("Heizen/Kühlen", "10247"),
        ("ALLE Küche", "10752"),
        ("ALLE Wohnen", "10754"),
        ("ALLE AUF/AB", "10753"),
        ("Windalarm", "10755"),
    ]


def test_parse_lxp_04_blind_project_counts():
    project_path = Path(__file__).resolve().parents[4] / "testdata" / "lxp_04.lxp"
    project = parse_lxp(project_path)

    assert len(project.devices) == 10
    assert sum(len(device.channels) for device in project.devices) == 44
    assert sum(len(channel.datapoints) for device in project.devices for channel in device.channels) == 160
    assert {
        function.type
        for floor in project.floors
        for room in floor.rooms
        for function in room.functions
    } == {"Blind"}


def test_parse_lxp_05_full_project_counts():
    project_path = Path(__file__).resolve().parents[4] / "testdata" / "lxp_05.lxp"
    project = parse_lxp(project_path)

    assert len(project.devices) == 69
    assert sum(len(device.channels) for device in project.devices) == 423
    assert sum(len(channel.datapoints) for device in project.devices for channel in device.channels) == 1422
    assert {
        function.type
        for floor in project.floors
        for room in floor.rooms
        for function in room.functions
    } == {"Blind", "Dimming", "Heating", "Scene", "Status", "Switch"}
