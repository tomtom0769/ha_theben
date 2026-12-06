from __future__ import annotations

from pathlib import Path

from custom_components.theben.lxtools.homeassistant import (
    extract_homeassistant_entities,
    homeassistant_entities_to_knx_config,
    parse_luxor_project_to_homeassistant_entities,
    parse_luxor_project_to_knx_config,
)
from custom_components.theben.lxtools.knx import int_to_ga
from custom_components.theben.lxtools.models import Channel, ChannelKind, Datapoint, Device, Floor, Function, Group, Project, Room
from custom_components.theben.lxtools.parser import parse_lxp


def test_int_to_ga_example_from_docs():
    assert int_to_ga("10744") == "5/1/248"


def test_extract_homeassistant_entities_from_project():
    project_path = Path(__file__).resolve().parents[4] / "testdata" / "lxp_01.lxp"
    project = parse_lxp(project_path)
    entities = extract_homeassistant_entities(project)

    assert entities.lights
    assert entities.covers
    assert entities.climates
    assert entities.weather

    assert any(light.brightness_address for light in entities.lights)
    assert any(light.dimmzeit for light in entities.lights)
    assert any(cover.position_address for cover in entities.covers)
    assert any(climate.target_temperature_address for climate in entities.climates)
    assert any(weather.address_wind_speed for weather in entities.weather)
    assert all(light.floor_name and light.room_name for light in entities.lights)
    assert all(
        cover.floor_name and cover.room_name
        for cover in entities.covers
        if not (cover.unique_id or "").startswith("cover_group_")
    )
    assert all(climate.floor_name and climate.room_name for climate in entities.climates)
    assert all(
        any(
            (
                weather.address_temperature,
                weather.address_brightness_front,
                weather.address_brightness_right,
                weather.address_brightness_left,
                weather.address_wind_speed,
                weather.address_rain_alarm,
            )
        )
        for weather in entities.weather
    )
    weather_seeds = [weather.address_temperature or weather.address_wind_speed or weather.name for weather in entities.weather]
    assert len(weather_seeds) == len(set(weather_seeds))


def test_extract_homeassistant_entities_exposes_meteodata_children_from_fixtures():
    for fixture in ("lxp_01.lxp", "lxp_05.lxp"):
        project_path = Path(__file__).resolve().parents[4] / "testdata" / fixture
        entities = extract_homeassistant_entities(parse_lxp(project_path))
        weather = next(item for item in entities.weather if item.name == "Wetterstation 1")
        sensors = [item for item in entities.sensors if item.unique_id and item.unique_id.startswith("meteodata_")]
        binary_sensors = [
            item for item in entities.binary_sensors if item.unique_id and item.unique_id.startswith("meteodata_")
        ]

        assert {(item.name, item.value_type, item.unit, item.device_class) for item in sensors} == {
            ("Wetterstation 1 Temperature", "temperature", "°C", "temperature"),
            ("Wetterstation 1 Wind speed", "wind_speed", "km/h", "wind_speed"),
            ("Wetterstation 1 Front illuminance", "illuminance", "lx", "illuminance"),
            ("Wetterstation 1 Right illuminance", "illuminance", "lx", "illuminance"),
            ("Wetterstation 1 Left illuminance", "illuminance", "lx", "illuminance"),
        }
        assert {item.name for item in binary_sensors} == {
            "Wetterstation 1 Rain",
            "Wetterstation 1 Wind alarm C1",
            "Wetterstation 1 Wind alarm C2",
            "Wetterstation 1 Frost alarm C3",
        }
        assert len({item.device_identifier for item in [weather, *sensors, *binary_sensors]}) == 1
        assert weather.device_identifier and weather.device_identifier.startswith("$")
        assert not {
            "Wind safety 1",
            "Wind safety 2",
            "Frost safety",
            "Rain safety",
        } & {item.name for item in entities.binary_sensors}


def test_extract_homeassistant_entities_supports_status_role_variants():
    switch_channel = Channel(
        name="Ceiling",
        kind=ChannelKind.ACTUATOR,
        id="switch-1",
        datapoints=[
            Datapoint(address="4097", role="OnOff"),
            Datapoint(address="4098", role="status@OnOff"),
        ],
    )
    heating_channel = Channel(
        name="Radiator",
        kind=ChannelKind.ACTUATOR,
        id="heat-1",
        datapoints=[
            Datapoint(address="8193", role="Istwert"),
            Datapoint(address="8194", role="Sollwert"),
            Datapoint(address="8195", role="status@Sollwert"),
        ],
    )
    project = Project(
        name="Variant Roles",
        devices=[
            Device(
                name="Actuator",
                app_id=None,
                address=None,
                serial_number=None,
                id="device-1",
                is_virtual=False,
                channels=[switch_channel, heating_channel],
            )
        ],
        floors=[
            Floor(
                name="Ground",
                id="floor-1",
                rooms=[
                    Room(
                        name="Living",
                        id="room-1",
                        functions=[
                            Function(type="Switch", id="func-1", type_index=None, actuator_refs=["switch-1"]),
                            Function(type="Heating", id="func-2", type_index=None, actuator_refs=["heat-1"]),
                        ],
                    )
                ],
            )
        ],
    )

    entities = extract_homeassistant_entities(project)

    assert entities.lights[0].state_address == int_to_ga("4098")
    assert entities.lights[0].unique_id == "light_func-1_switch-1"
    assert entities.climates[0].target_temperature_state_address == int_to_ga("8195")
    assert entities.climates[0].unique_id == "climate_func-2_heat-1"


def test_extract_homeassistant_entities_deduplicates_weather_station_channels():
    weather_device = Device(
        name="Weather Station",
        app_id="18585",
        address=None,
        serial_number=None,
        id="weather-1",
        is_virtual=False,
        channels=[
            Channel(
                name="Primary",
                kind=ChannelKind.SENSOR,
                id="w-1",
                datapoints=[
                    Datapoint(address="5121", role="Temperatur"),
                    Datapoint(address="5122", role="Windgeschwindigkeit"),
                    Datapoint(address="5123", role="Regen"),
                    Datapoint(address="5124", role="HelligkeitMitte"),
                    Datapoint(address="5125", role="HelligkeitRechts"),
                    Datapoint(address="5126", role="HelligkeitLinks"),
                ],
            ),
            Channel(
                name="Duplicate",
                kind=ChannelKind.SENSOR,
                id="w-2",
                datapoints=[
                    Datapoint(address="5121", role="Temperatur"),
                    Datapoint(address="5122", role="Windgeschwindigkeit"),
                    Datapoint(address="5123", role="Regen"),
                    Datapoint(address="5124", role="HelligkeitMitte"),
                    Datapoint(address="5125", role="HelligkeitRechts"),
                    Datapoint(address="5126", role="HelligkeitLinks"),
                ],
            ),
            Channel(
                name="Empty",
                kind=ChannelKind.SENSOR,
                id="w-3",
                datapoints=[],
            ),
        ],
    )
    project = Project(name="Weather", devices=[weather_device])

    entities = extract_homeassistant_entities(project)

    assert len(entities.weather) == 1
    assert entities.weather[0].name == "Weather Station"
    assert entities.weather[0].address_temperature == int_to_ga("5121")
    assert entities.weather[0].address_wind_speed == int_to_ga("5122")
    assert entities.weather[0].address_rain_alarm == int_to_ga("5123")
    assert entities.weather[0].address_brightness_front == int_to_ga("5124")
    assert entities.weather[0].address_brightness_right == int_to_ga("5125")
    assert entities.weather[0].address_brightness_left == int_to_ga("5126")
    assert entities.weather[0].unique_id == "weather_weather-1"

    config = homeassistant_entities_to_knx_config(entities)["knx"]["weather"][0]
    assert config["address_brightness_front"] == int_to_ga("5124")
    assert config["address_brightness_right"] == int_to_ga("5125")
    assert config["address_brightness_left"] == int_to_ga("5126")


def test_extract_homeassistant_entities_collects_diagnostics_for_ignored_project_data():
    known_channel = Channel(
        name="Ceiling",
        kind=ChannelKind.ACTUATOR,
        id="switch-1",
        datapoints=[
            Datapoint(address="4097", role="OnOff", english_role="on_off"),
            Datapoint(address="4098", role="VendorSpecificMagic"),
        ],
    )
    project = Project(
        name="Diagnostics",
        devices=[
            Device(
                name="Actuator",
                app_id=None,
                address=None,
                serial_number=None,
                id="device-1",
                is_virtual=False,
                channels=[known_channel],
            )
        ],
        floors=[
            Floor(
                name="Ground",
                id="floor-1",
                rooms=[
                    Room(
                        name="Living",
                        id="room-1",
                        functions=[
                            Function(type="Switch", id="func-1", type_index=None, actuator_refs=["missing-1"]),
                            Function(type="Scene", id="func-2", type_index=None, actuator_refs=["switch-1"]),
                        ],
                    )
                ],
            )
        ],
    )

    entities = extract_homeassistant_entities(project)

    assert entities.lights == []
    assert entities.diagnostics.missing_actuator_refs == ["missing-1"]
    assert entities.diagnostics.unsupported_function_types == {}
    assert entities.diagnostics.unknown_datapoint_roles == ["VendorSpecificMagic"]


def test_parse_luxor_objects_to_homeassistant_entities_and_knx_config():
    project_path = Path(__file__).resolve().parents[4] / "testdata" / "lxp_01.lxp"
    project = parse_lxp(project_path)

    entities = parse_luxor_project_to_homeassistant_entities(project)
    knx_config = parse_luxor_project_to_knx_config(project)
    knx_from_entities = homeassistant_entities_to_knx_config(entities)

    assert entities.lights
    assert entities.covers
    assert entities.climates
    assert entities.weather

    assert "knx" in knx_config
    assert "light" in knx_config["knx"]
    assert "cover" in knx_config["knx"]
    assert "climate" in knx_config["knx"]
    assert "weather" in knx_config["knx"]

    assert isinstance(knx_config["knx"]["light"][0]["name"], str)
    assert "/" in knx_config["knx"]["light"][0]["address"]
    assert knx_from_entities == knx_config


def test_extract_homeassistant_entities_from_sro_project_groups_and_statuses():
    project_path = Path(__file__).resolve().parents[4] / "testdata" / "lxp_03.lxp"
    entities = extract_homeassistant_entities(parse_lxp(project_path))

    assert len(entities.lights) == 2
    assert len(entities.covers) == 8
    assert {cover.name for cover in entities.covers} >= {"ALLE Küche", "ALLE Wohnen", "ALLE AUF/AB"}
    assert "Windalarm" not in {cover.name for cover in entities.covers}

    assert [(button.name, button.address) for button in entities.buttons] == [
        ("Zentral Aus", "5/1/249"),
    ]

    # Safety binary sensors, Panik and window contacts are only exposed when
    # their enabling condition is met; lxp_03 has none of them configured.
    assert entities.binary_sensors == []
    assert entities.diagnostics.unknown_datapoint_roles == []


def test_optional_entities_require_a_configured_function_connection():
    connected = Channel(
        name="Configured actuator",
        kind=ChannelKind.ACTUATOR,
        id="connected",
        datapoints=[
            Datapoint(address="100", role="ZentralAus"),
            Datapoint(address="101", role="WindowContact"),
            Datapoint(address="200", role="group@{blindgroup}/UpDown"),
            Datapoint(address="201", role="group@{blindgroup}/StepStop"),
        ],
    )
    unconnected = Channel(
        name="Unconfigured actuator",
        kind=ChannelKind.ACTUATOR,
        id="unconnected",
        datapoints=[
            Datapoint(address="102", role="WindowContact"),
            Datapoint(address="300", role="ZentralAus"),
        ],
    )
    # A window contact is only exposed when an affected input carries the
    # same address.
    window_input = Channel(
        name="Window input",
        kind=ChannelKind.SENSOR,
        id="window-input",
        affected=True,
        datapoints=[Datapoint(address="101", role="OnOff")],
    )
    project = Project(
        name="Connected only",
        devices=[
            Device(
                name="Actuator",
                app_id=None,
                address=None,
                serial_number=None,
                id="device-1",
                is_virtual=False,
                channels=[connected, unconnected, window_input],
            )
        ],
        floors=[
            Floor(
                name="Ground",
                id="floor-1",
                rooms=[
                    Room(
                        name="Living",
                        id="room-1",
                        functions=[Function(type="Switch", id="function-1", type_index=None, actuator_refs=["connected"])],
                    )
                ],
            )
        ],
        groups=[
            Group(name="Zentral Aus", address="100", id="central-connected"),
            Group(name="Zentral Aus", address="300", id="central-unconnected"),
            Group(name="All blinds", address="200", id="blindgroup"),
        ],
    )

    entities = extract_homeassistant_entities(project)

    assert [(button.name, button.address) for button in entities.buttons] == [("Zentral Aus", int_to_ga("100"))]
    assert [(sensor.name, sensor.address) for sensor in entities.binary_sensors] == [
        ("Configured actuator window contact", int_to_ga("101"))
    ]
    assert [(cover.name, cover.move_long_address, cover.move_short_address) for cover in entities.covers] == [
        ("All blinds", int_to_ga("200"), int_to_ga("201"))
    ]


def test_window_contact_requires_an_affected_input_at_the_same_address():
    def build(affected: bool | None) -> Project:
        channels = [
            Channel(
                name="Blind",
                kind=ChannelKind.ACTUATOR,
                id="blind",
                datapoints=[Datapoint(address="101", role="WindowContact")],
            )
        ]
        if affected is not None:
            channels.append(
                Channel(
                    name="Input",
                    kind=ChannelKind.SENSOR,
                    id="input",
                    affected=affected,
                    datapoints=[Datapoint(address="101", role="OnOff")],
                )
            )
        return Project(
            name="WC",
            devices=[
                Device(
                    name="Device",
                    app_id=None,
                    address=None,
                    serial_number=None,
                    id="device-1",
                    is_virtual=False,
                    channels=channels,
                )
            ],
            floors=[
                Floor(
                    name="Ground",
                    id="floor-1",
                    rooms=[
                        Room(
                            name="Living",
                            id="room-1",
                            functions=[
                                Function(type="Blind", id="function-1", type_index=None, actuator_refs=["blind"])
                            ],
                        )
                    ],
                )
            ],
        )

    assert len(extract_homeassistant_entities(build(True)).binary_sensors) == 1
    assert extract_homeassistant_entities(build(False)).binary_sensors == []
    assert extract_homeassistant_entities(build(None)).binary_sensors == []


def test_extract_homeassistant_entities_from_standard_knx_functions():
    project_path = Path(__file__).resolve().parents[4] / "testdata" / "lxp_02.lxp"
    entities = extract_homeassistant_entities(parse_lxp(project_path))

    assert {(sensor.name, sensor.address, sensor.value_type) for sensor in entities.sensors} >= {
        ("Keller Sauna Luftfeuchtigkeit", "1/3/3", "humidity"),
        ("Keller Sauna CO2", "1/3/4", "ppm"),
        ("Keller Carport Temperatur", "1/3/0", "temperature"),
        ("Erdgeschoss Wohnzimmer Außentemperatur", "5/0/2", "temperature"),
    }
    assert {sensor.name for sensor in entities.binary_sensors} >= {
        "Keller Carport Wartung notwendig?",
        "Keller Garage Wartung notwendig",
    }
    scene_buttons = [button for button in entities.buttons if button.name != "Zentral Aus" and button.name != "Panik"]
    assert len(scene_buttons) == 13
    assert ("Dachgeschoss Hannes Nachtlicht", "5/3/3") in {(button.name, button.address) for button in scene_buttons}
    assert entities.diagnostics.unsupported_function_types == {}

    rgb_light = next(light for light in entities.lights if light.name.endswith("LED-Band - Sauna"))
    assert (
        rgb_light.color_address,
        rgb_light.color_state_address,
        rgb_light.color_value_type,
    ) == ("2/6/11", "2/7/11", "232.600")


def test_extract_homeassistant_entities_maps_dali_rgbw_but_not_unverified_ccw_cw():
    project_path = Path(__file__).resolve().parents[4] / "testdata" / "lxp_06.lxp"
    entities = extract_homeassistant_entities(parse_lxp(project_path))

    rgbw_light = next(light for light in entities.lights if light.name.endswith("Dali D4 RGBW"))
    assert (rgbw_light.color_address, rgbw_light.color_state_address, rgbw_light.color_value_type) == (
        "2/6/0",
        "2/7/0",
        "251.600",
    )

    ccw_cw_light = next(light for light in entities.lights if light.name.endswith("DALI D4 CCW/CW"))
    assert (ccw_cw_light.color_address, ccw_cw_light.color_state_address, ccw_cw_light.color_value_type) == (
        None,
        None,
        None,
    )


def test_extract_homeassistant_entities_from_lxp_04_blind_project():
    project_path = Path(__file__).resolve().parents[4] / "testdata" / "lxp_04.lxp"
    entities = extract_homeassistant_entities(parse_lxp(project_path))

    assert len(entities.covers) == 10
    assert len(entities.binary_sensors) == 3
    assert [(button.name, button.address) for button in entities.buttons] == [("Panik", "5/1/248")]
    assert entities.diagnostics.unsupported_function_types == {}
    assert entities.diagnostics.unknown_datapoint_roles == []
    assert entities.diagnostics.missing_actuator_refs == []


def test_safety_entities_follow_teilnahme_parameters():
    hil_path = Path(__file__).resolve().parents[4] / "testdata" / "HIL-SMST.lxp"
    hil = extract_homeassistant_entities(parse_lxp(hil_path))

    # HIL-SMST: wind/rain/frost participation is disabled, panic is enabled
    # and no window contact has a matching affected input.
    assert hil.binary_sensors == []
    assert [(button.name, button.address) for button in hil.buttons] == [
        ("Zentral Aus", "5/1/249"),
        ("Panik", "5/1/248"),
    ]


def test_safety_entities_appear_when_participation_is_enabled():
    channel = Channel(
        name="Blind",
        kind=ChannelKind.ACTUATOR,
        id="blind",
        parameters={
            "teilnahmeWindalarm": "true",
            "teilnahmeRegen": "true",
            "teilnahmeFrost": "true",
            "teilnahmePanik": "true",
        },
        datapoints=[
            Datapoint(address="100", role="SicherheitWind1"),
            Datapoint(address="101", role="SicherheitWind2"),
            Datapoint(address="102", role="SicherheitRegen"),
            Datapoint(address="103", role="SicherheitFrost"),
            Datapoint(address="10744", role="Panik"),
        ],
    )
    project = Project(
        name="Safety",
        devices=[
            Device(
                name="Actuator",
                app_id=None,
                address=None,
                serial_number=None,
                id="device-1",
                is_virtual=False,
                channels=[channel],
            )
        ],
        floors=[
            Floor(
                name="Ground",
                id="floor-1",
                rooms=[
                    Room(
                        name="Living",
                        id="room-1",
                        functions=[
                            Function(
                                type="Blind",
                                id="function-1",
                                type_index=None,
                                actuator_refs=["blind"],
                                group_refs=["panic"],
                            )
                        ],
                    )
                ],
            )
        ],
        groups=[Group(name="Panik", address="10744", id="panic")],
    )

    entities = extract_homeassistant_entities(project)

    assert {sensor.name for sensor in entities.binary_sensors if sensor.device_class == "safety"} == {
        "Wind safety 1",
        "Wind safety 2",
        "Rain safety",
        "Frost safety",
    }
    assert [(button.name, button.address) for button in entities.buttons] == [("Panik", int_to_ga("10744"))]


def test_extract_homeassistant_entities_from_lxp_05_full_project():
    project_path = Path(__file__).resolve().parents[4] / "testdata" / "lxp_05.lxp"
    entities = extract_homeassistant_entities(parse_lxp(project_path))

    assert len(entities.lights) == 59
    assert len(entities.covers) == 30
    assert len(entities.climates) == 16
    assert len(entities.weather) == 1
    assert len(entities.binary_sensors) == 5
    assert len(entities.buttons) == 7
    assert ("EG Eingang Ist", "1/3/2", "temperature") in {
        (sensor.name, sensor.address, sensor.value_type) for sensor in entities.sensors
    }
    assert entities.diagnostics.unsupported_function_types == {}
    assert entities.diagnostics.unknown_datapoint_roles == ["Fußbodenisttemperatur", "MasterSlave"]
    assert entities.diagnostics.missing_actuator_refs == []
