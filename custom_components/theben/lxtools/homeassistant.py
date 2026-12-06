from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

from .knx import int_to_ga
from .models import Channel, ChannelKind, Project


@dataclass(frozen=True)
class KnxLight:
    name: str
    address: Optional[str]
    state_address: Optional[str]
    brightness_address: Optional[str] = None
    brightness_state_address: Optional[str] = None
    color_address: Optional[str] = None
    color_state_address: Optional[str] = None
    color_value_type: Optional[str] = None
    dimmzeit: Optional[float] = None
    unique_id: Optional[str] = None
    floor_name: Optional[str] = None
    room_name: Optional[str] = None


@dataclass(frozen=True)
class KnxCover:
    name: str
    move_long_address: Optional[str]
    move_short_address: Optional[str]
    position_address: Optional[str]
    position_state_address: Optional[str]
    angle_address: Optional[str]
    angle_state_address: Optional[str]
    travelling_time_down: Optional[int]
    travelling_time_up: Optional[int]
    unique_id: Optional[str] = None
    floor_name: Optional[str] = None
    room_name: Optional[str] = None


@dataclass(frozen=True)
class KnxClimate:
    name: str
    temperature_address: Optional[str]
    target_temperature_address: Optional[str]
    target_temperature_state_address: Optional[str]
    valve_position_state_address: Optional[str] = None
    unique_id: Optional[str] = None
    floor_name: Optional[str] = None
    room_name: Optional[str] = None


@dataclass(frozen=True)
class KnxWeather:
    name: str
    address_temperature: Optional[str]
    address_brightness_front: Optional[str]
    address_brightness_right: Optional[str]
    address_brightness_left: Optional[str]
    address_wind_speed: Optional[str]
    address_rain_alarm: Optional[str]
    unique_id: Optional[str] = None
    floor_name: Optional[str] = None
    room_name: Optional[str] = None
    device_identifier: Optional[str] = None
    device_name: Optional[str] = None
    device_model: Optional[str] = None


@dataclass(frozen=True)
class KnxButton:
    name: str
    address: str
    unique_id: Optional[str] = None
    payload: object = True
    value_type: Optional[str] = "binary"
    floor_name: Optional[str] = None
    room_name: Optional[str] = None


@dataclass(frozen=True)
class KnxBinarySensor:
    name: str
    address: str
    device_class: Optional[str] = None
    unique_id: Optional[str] = None
    floor_name: Optional[str] = None
    room_name: Optional[str] = None
    device_identifier: Optional[str] = None
    device_name: Optional[str] = None
    device_model: Optional[str] = None


@dataclass(frozen=True)
class KnxSensor:
    name: str
    address: str
    value_type: str
    unit: Optional[str] = None
    device_class: Optional[str] = None
    unique_id: Optional[str] = None
    floor_name: Optional[str] = None
    room_name: Optional[str] = None
    device_identifier: Optional[str] = None
    device_name: Optional[str] = None
    device_model: Optional[str] = None


@dataclass
class ExtractionDiagnostics:
    """Diagnostics collected while mapping a Luxor project to Home Assistant."""

    unsupported_function_types: Dict[str, int] = field(default_factory=dict)
    missing_actuator_refs: List[str] = field(default_factory=list)
    unknown_datapoint_roles: List[str] = field(default_factory=list)


@dataclass
class HomeAssistantProject:
    lights: List[KnxLight] = field(default_factory=list)
    covers: List[KnxCover] = field(default_factory=list)
    climates: List[KnxClimate] = field(default_factory=list)
    weather: List[KnxWeather] = field(default_factory=list)
    buttons: List[KnxButton] = field(default_factory=list)
    binary_sensors: List[KnxBinarySensor] = field(default_factory=list)
    sensors: List[KnxSensor] = field(default_factory=list)
    diagnostics: ExtractionDiagnostics = field(default_factory=ExtractionDiagnostics)


def _dp_address(channel: Channel, roles: Iterable[str]) -> Optional[str]:
    for role in roles:
        for dp in channel.datapoints:
            if dp.role == role and dp.address:
                return int_to_ga(dp.address)
    return None


def _channels_dp_address(channels: Iterable[Channel], roles: Iterable[str]) -> Optional[str]:
    for channel in channels:
        address = _dp_address(channel, roles)
        if address is not None:
            return address
    return None


def _optional_seconds(raw: Any) -> Optional[float]:
    """Parse a seconds parameter (e.g. dimmzeit) from the project XML."""
    if raw is None:
        return None
    try:
        seconds = float(raw)
    except (TypeError, ValueError):
        return None
    return seconds if seconds > 0 else None


def _compute_travel_times(channel: Channel) -> tuple[Optional[int], Optional[int]]:
    down_raw = channel.parameters.get("laufzeit")
    up_adjust_raw = channel.parameters.get("laufzeitKorrektur")

    travelling_time_down = None
    travelling_time_up = None

    if down_raw is not None:
        try:
            travelling_time_down = int(int(down_raw, 16) & 0xFFFFFFFF) // 1000
        except ValueError:
            travelling_time_down = None

    if up_adjust_raw is not None:
        try:
            up_adjust = int(up_adjust_raw)
            if up_adjust > 15:
                up_adjust -= 128
        except ValueError:
            up_adjust = None
    else:
        up_adjust = None

    if travelling_time_down is not None and up_adjust is not None:
        travelling_time_up = travelling_time_down + up_adjust

    return travelling_time_down, travelling_time_up


def _channel_index(project: Project) -> Dict[str, Channel]:
    index: Dict[str, Channel] = {}
    for device in project.devices:
        for channel in device.channels:
            if channel.id:
                index[channel.id] = channel
    return index


def _entity_unique_seed(entity_type: str, function_id: Optional[str], channel_id: Optional[str], fallback: str) -> str:
    if function_id and channel_id:
        return f"{entity_type}_{function_id}_{channel_id}"
    if function_id:
        return f"{entity_type}_{function_id}"
    if channel_id:
        return f"{entity_type}_{channel_id}"
    return f"{entity_type}_{fallback}"


def _weather_unique_seed(device_id: Optional[str], serial_number: Optional[str], fallback: str) -> str:
    if device_id:
        return f"weather_{device_id}"
    if serial_number:
        return f"weather_{serial_number}"
    return f"weather_{fallback}"


def _normalized_id(value: Optional[str]) -> str:
    """Normalize LXP IDs, including the UUID spelling used in group roles."""
    return "".join(char for char in (value or "") if char.isalnum()).lower()


def _configured_channel_ids(project: Project) -> set[str]:
    """Return actuator channels that are part of a configured room function."""
    return {
        actuator_ref
        for floor in project.floors
        for room in floor.rooms
        for function in room.functions
        for actuator_ref in function.actuator_refs
    }


def _channel_room_index(project: Project) -> dict[str, tuple[str, str]]:
    """Map configured actuator channels to their first LXP floor and room."""
    locations: dict[str, tuple[str, str]] = {}
    for floor in project.floors:
        for room in floor.rooms:
            for function in room.functions:
                for channel_id in function.actuator_refs:
                    locations.setdefault(channel_id, (floor.name, room.name))
    return locations


def _group_datapoint_addresses(
    project: Project,
    group_id: Optional[str],
    configured_channel_ids: set[str],
) -> dict[str, str]:
    """Return command addresses recorded as ``group@{id}/role`` datapoints."""
    normalized_group_id = _normalized_id(group_id)
    if not normalized_group_id:
        return {}

    addresses: dict[str, str] = {}
    for device in project.devices:
        for channel in device.channels:
            if channel.id not in configured_channel_ids:
                continue
            for datapoint in channel.datapoints:
                prefix, separator, role = datapoint.role.partition("}/")
                if not separator or not prefix.startswith("group@{"):
                    continue
                if _normalized_id(prefix.removeprefix("group@{")) != normalized_group_id:
                    continue
                if datapoint.address:
                    addresses.setdefault(role, int_to_ga(datapoint.address))
    return addresses


def _group_is_connected(project: Project, group: object, configured_channel_ids: set[str]) -> bool:
    """Check whether a project group is attached to a configured function."""
    group_id = getattr(group, "id", None)
    group_address = getattr(group, "address", None)
    normalized_group_id = _normalized_id(group_id)
    group_refs = {
        group_ref
        for floor in project.floors
        for room in floor.rooms
        for function in room.functions
        for group_ref in function.group_refs
    }
    if normalized_group_id and normalized_group_id in {_normalized_id(ref) for ref in group_refs}:
        return True

    for device in project.devices:
        for channel in device.channels:
            if channel.id not in configured_channel_ids:
                continue
            for datapoint in channel.datapoints:
                if group_address and datapoint.address == group_address:
                    return True
                if normalized_group_id and datapoint.role.startswith("group@{"):
                    role_group_id = datapoint.role.partition("}/")[0].removeprefix("group@{")
                    if _normalized_id(role_group_id) == normalized_group_id:
                        return True
    return False


def _channel_has_true_parameter(channel: Channel, name: str) -> bool:
    """Return whether a boolean channel parameter is enabled."""
    value = channel.parameters.get(name)
    return isinstance(value, str) and value.strip().casefold() in {"true", "1"}


def _group_participating_channels(
    project: Project,
    group: object,
    configured_channel_ids: set[str],
) -> Iterable[Channel]:
    """Yield configured actuator channels that bind to a project group."""
    group_id = _normalized_id(getattr(group, "id", None))
    group_address = getattr(group, "address", None)
    function_channel_ids = {
        actuator_ref
        for floor in project.floors
        for room in floor.rooms
        for function in room.functions
        if group_id and any(_normalized_id(ref) == group_id for ref in function.group_refs)
        for actuator_ref in function.actuator_refs
    }
    for device in project.devices:
        for channel in device.channels:
            if channel.id not in configured_channel_ids:
                continue
            if channel.id in function_channel_ids:
                yield channel
                continue
            for datapoint in channel.datapoints:
                if group_address and datapoint.address == group_address:
                    yield channel
                    break
                if group_id and datapoint.role.startswith("group@{"):
                    role_group_id = _normalized_id(
                        datapoint.role.partition("}/")[0].removeprefix("group@{")
                    )
                    if role_group_id == group_id:
                        yield channel
                        break


def _affected_sensor_addresses(project: Project) -> set[str]:
    """Return addresses carried by sensor/input channels marked as affected."""
    return {
        datapoint.address
        for device in project.devices
        for channel in device.channels
        if channel.kind == ChannelKind.SENSOR and channel.affected
        for datapoint in channel.datapoints
        if datapoint.address
    }


def _add_binary_sensors(
    project: Project,
    result: HomeAssistantProject,
    configured_channel_ids: set[str],
    channel_rooms: dict[str, tuple[str, str]],
    excluded_addresses: set[str],
) -> None:
    """Expose useful status datapoints that are not room functions."""
    seen: set[tuple[str, str]] = set()
    affected_sensor_addresses = _affected_sensor_addresses(project)
    safety_roles = {
        "SicherheitWind1": ("Wind safety 1", "teilnahmeWindalarm"),
        "SicherheitWind2": ("Wind safety 2", "teilnahmeWindalarm"),
        "SicherheitFrost": ("Frost safety", "teilnahmeFrost"),
        "SicherheitRegen": ("Rain safety", "teilnahmeRegen"),
    }

    for device in project.devices:
        for channel in device.channels:
            if channel.id not in configured_channel_ids:
                continue
            floor_name, room_name = channel_rooms.get(channel.id or "", (None, None))
            for datapoint in channel.datapoints:
                if not datapoint.address:
                    continue
                if datapoint.role == "WindowContact":
                    if datapoint.address not in affected_sensor_addresses:
                        continue
                    address = int_to_ga(datapoint.address)
                    key = (datapoint.role, address)
                    if key in seen:
                        continue
                    seen.add(key)
                    result.binary_sensors.append(
                        KnxBinarySensor(
                            name=f"{channel.name} window contact",
                            address=address,
                            device_class="window",
                            unique_id=f"binary_sensor_window_{channel.id or address}",
                            floor_name=floor_name,
                            room_name=room_name,
                        )
                    )
                elif datapoint.role in safety_roles:
                    label, participation = safety_roles[datapoint.role]
                    if not _channel_has_true_parameter(channel, participation):
                        continue
                    address = int_to_ga(datapoint.address)
                    if address in excluded_addresses:
                        continue
                    key = (datapoint.role, address)
                    if key in seen:
                        continue
                    seen.add(key)
                    result.binary_sensors.append(
                        KnxBinarySensor(
                            name=label,
                            address=address,
                            device_class="safety",
                            unique_id=f"binary_sensor_{datapoint.role}_{address}",
                            floor_name=floor_name,
                            room_name=room_name,
                        )
                    )


def _add_project_group_entities(
    project: Project,
    result: HomeAssistantProject,
    configured_channel_ids: set[str],
) -> None:
    """Map explicit global controls and safe blind-control groups from an LXP."""
    global_button_roles = {"Zentral Aus", "Panik"}
    global_button_parameters = {"Panik": "teilnahmePanik"}
    safety_terms = {"alarm", "wind", "rain", "frost", "safety"}

    for group in project.groups:
        if not group.address:
            continue
        if not _group_is_connected(project, group, configured_channel_ids):
            continue
        address = int_to_ga(group.address)
        normalized_name = group.name.casefold()
        if group.name in global_button_roles:
            participation = global_button_parameters.get(group.name)
            if participation and not any(
                _channel_has_true_parameter(channel, participation)
                for channel in _group_participating_channels(project, group, configured_channel_ids)
            ):
                continue
            result.buttons.append(
                KnxButton(
                    name=group.name,
                    address=address,
                    unique_id=f"button_{group.id or address}",
                )
            )
            continue

        if any(term in normalized_name for term in safety_terms):
            continue
        commands = _group_datapoint_addresses(project, group.id, configured_channel_ids)
        move_long_address = commands.get("UpDown")
        move_short_address = commands.get("StepStop")
        if move_long_address and move_short_address:
            result.covers.append(
                KnxCover(
                    name=group.name,
                    move_long_address=move_long_address,
                    move_short_address=move_short_address,
                    position_address=None,
                    position_state_address=None,
                    angle_address=None,
                    angle_state_address=None,
                    travelling_time_down=None,
                    travelling_time_up=None,
                    unique_id=f"cover_group_{group.id or address}",
                )
            )


def _status_sensor_details(unit: Optional[str]) -> tuple[str, Optional[str], Optional[str]] | None:
    """Map LXP status units to their KNX DPT and Home Assistant device class."""
    return {
        "°C": ("temperature", "°C", "temperature"),
        "%": ("humidity", "%", "humidity"),
        "ppm": ("ppm", "ppm", "carbon_dioxide"),
    }.get(unit or "")


def _status_sensor_details_from_datapoints(
    project: Project, address: Optional[str]
) -> tuple[str, Optional[str], Optional[str]] | None:
    """Infer a unitless Status DPT from a datapoint at the same group address."""
    if not address:
        return None
    roles = {
        datapoint.english_role
        for device in project.devices
        for channel in device.channels
        for datapoint in channel.datapoints
        if datapoint.address == address
    }
    if roles & {"current_temperature", "temperature"}:
        return "temperature", "°C", "temperature"
    return None


def _has_weather_addresses(weather: KnxWeather) -> bool:
    return any(
        (
            weather.address_temperature,
            weather.address_brightness_front,
            weather.address_brightness_right,
            weather.address_brightness_left,
            weather.address_wind_speed,
            weather.address_rain_alarm,
        )
    )


def _meteodata_device_identifier(device_id: Optional[str], serial_number: Optional[str]) -> Optional[str]:
    """Return the stable LXP identifier used to group Meteodata entities."""
    return serial_number or device_id


def _add_meteodata_entities(project: Project, result: HomeAssistantProject) -> set[str]:
    """Add weather and individual Meteodata entities for appId 18585 devices."""
    binary_addresses: set[str] = set()
    sensor_definitions = (
        ("Temperature", "Temperatur", "temperature", "°C", "temperature"),
        ("Wind speed", "Windgeschwindigkeit", "wind_speed", "km/h", "wind_speed"),
        ("Front illuminance", "HelligkeitMitte", "illuminance", "lx", "illuminance"),
        ("Right illuminance", "HelligkeitRechts", "illuminance", "lx", "illuminance"),
        ("Left illuminance", "HelligkeitLinks", "illuminance", "lx", "illuminance"),
    )
    alarm_definitions = (("C1", "Wind alarm C1"), ("C2", "Wind alarm C2"), ("C3", "Frost alarm C3"))

    for device in project.devices:
        if device.app_id != "18585":
            continue
        sensor_channels = [channel for channel in device.channels if channel.kind == ChannelKind.SENSOR]
        if not sensor_channels:
            continue

        device_identifier = _meteodata_device_identifier(device.id, device.serial_number)
        metadata = {
            "device_identifier": device_identifier,
            "device_name": device.name,
            "device_model": "Meteodata",
        }
        weather = KnxWeather(
            name=device.name,
            address_temperature=_channels_dp_address(sensor_channels, ["Temperatur"]),
            address_brightness_front=_channels_dp_address(sensor_channels, ["HelligkeitMitte"]),
            address_brightness_right=_channels_dp_address(sensor_channels, ["HelligkeitRechts"]),
            address_brightness_left=_channels_dp_address(sensor_channels, ["HelligkeitLinks"]),
            address_wind_speed=_channels_dp_address(sensor_channels, ["Windgeschwindigkeit"]),
            address_rain_alarm=_channels_dp_address(sensor_channels, ["Regen"]),
            unique_id=_weather_unique_seed(device.id, device.serial_number, device.name),
            **metadata,
        )
        if _has_weather_addresses(weather):
            result.weather.append(weather)

        for label, role, value_type, unit, device_class in sensor_definitions:
            address = _channels_dp_address(sensor_channels, [role])
            if address:
                result.sensors.append(
                    KnxSensor(
                        name=f"{device.name} {label}",
                        address=address,
                        value_type=value_type,
                        unit=unit,
                        device_class=device_class,
                        unique_id=f"meteodata_{weather.unique_id}_{label.lower().replace(' ', '_')}",
                        **metadata,
                    )
                )

        rain_address = weather.address_rain_alarm
        if rain_address:
            binary_addresses.add(rain_address)
            result.binary_sensors.append(
                KnxBinarySensor(
                    name=f"{device.name} Rain",
                    address=rain_address,
                    unique_id=f"meteodata_{weather.unique_id}_rain",
                    **metadata,
                )
            )
        for channel_suffix, label in alarm_definitions:
            channel = next((item for item in sensor_channels if item.name.rstrip().endswith(channel_suffix)), None)
            address = _dp_address(channel, ["OnOff"]) if channel else None
            if address:
                binary_addresses.add(address)
                result.binary_sensors.append(
                    KnxBinarySensor(
                        name=f"{device.name} {label}",
                        address=address,
                        unique_id=f"meteodata_{weather.unique_id}_{channel_suffix.lower()}",
                        **metadata,
                    )
                )
    return binary_addresses


def extract_homeassistant_entities(project: Project) -> HomeAssistantProject:
    result = HomeAssistantProject()
    channels_by_id = _channel_index(project)
    configured_channel_ids = _configured_channel_ids(project)
    channel_rooms = _channel_room_index(project)
    scenes_by_id = {scene.id: scene for scene in project.scenes if scene.id}
    emitted_status_addresses: set[str] = set()

    unknown_roles: set[str] = set()
    for device in project.devices:
        for channel in device.channels:
            for datapoint in channel.datapoints:
                if datapoint.role and datapoint.english_role is None:
                    # ``group@{uuid}/role`` is a project-group binding rather
                    # than an unknown datapoint role. Group controls are
                    # resolved separately below.
                    if datapoint.role.startswith("group@{") and "}/" in datapoint.role:
                        continue
                    unknown_roles.add(datapoint.role)
    result.diagnostics.unknown_datapoint_roles = sorted(unknown_roles)

    for floor in project.floors:
        for room in floor.rooms:
            for function in room.functions:
                name_prefix = " ".join(part for part in [floor.name, room.name] if part)
                if function.type == "Status":
                    if not function.address:
                        continue
                    address = int_to_ga(function.address)
                    if address in emitted_status_addresses:
                        continue
                    emitted_status_addresses.add(address)
                    name = " ".join(part for part in [name_prefix, function.name or "Status"] if part)
                    if function.status_type == "1":
                        result.binary_sensors.append(
                            KnxBinarySensor(
                                name=name,
                                address=address,
                                unique_id=_entity_unique_seed("binary_sensor", function.id, None, name),
                                floor_name=floor.name,
                                room_name=room.name,
                            )
                        )
                    else:
                        details = _status_sensor_details(function.unit) or _status_sensor_details_from_datapoints(
                            project, function.address
                        )
                        if details is None:
                            result.diagnostics.unsupported_function_types["Status"] = (
                                result.diagnostics.unsupported_function_types.get("Status", 0) + 1
                            )
                            continue
                        value_type, unit, device_class = details
                        result.sensors.append(
                            KnxSensor(
                                name=name,
                                address=address,
                                value_type=value_type,
                                unit=unit,
                                device_class=device_class,
                                unique_id=_entity_unique_seed("sensor", function.id, None, name),
                                floor_name=floor.name,
                                room_name=room.name,
                            )
                        )
                    continue

                if function.type == "Scene":
                    scene = next((scenes_by_id.get(ref) for ref in function.scene_refs if ref in scenes_by_id), None)
                    scene_name = scene.name if scene else function.name
                    if not scene_name:
                        continue
                    address = _channels_dp_address(
                        (channels_by_id[ref] for ref in function.sensor_refs if ref in channels_by_id),
                        ["OnOff", "SchaltenOnOff"],
                    )
                    if address is None:
                        continue
                    name = " ".join(part for part in [name_prefix, scene_name] if part)
                    result.buttons.append(
                        KnxButton(
                            name=name,
                            address=address,
                            unique_id=_entity_unique_seed("button", function.id, None, name),
                            floor_name=floor.name,
                            room_name=room.name,
                        )
                    )
                    continue

                if function.type not in {"Switch", "Dimming", "Blind", "Heating"}:
                    result.diagnostics.unsupported_function_types[function.type] = (
                        result.diagnostics.unsupported_function_types.get(function.type, 0) + 1
                    )
                    continue

                for actuator_ref in function.actuator_refs:
                    channel = channels_by_id.get(actuator_ref)
                    if channel is None:
                        result.diagnostics.missing_actuator_refs.append(actuator_ref)
                        continue

                    name = " ".join(part for part in [name_prefix, channel.name] if part)

                    if function.type == "Switch":
                        result.lights.append(
                            KnxLight(
                                name=name,
                                address=_dp_address(channel, ["OnOff", "SchaltenOnOff"]),
                                state_address=_dp_address(channel, ["StatusOnOff", "status@OnOff"]),
                                unique_id=_entity_unique_seed("light", function.id, channel.id, name),
                                floor_name=floor.name,
                                room_name=room.name,
                            )
                        )
                    elif function.type == "Dimming":
                        color_control = channel.parameters.get("farbsteuerung")
                        color_value_type = {
                            "1": "232.600",
                            "2": "251.600",
                        }.get(color_control)
                        color_address = _dp_address(channel, ["Farbvorgabe"])
                        color_state_address = _dp_address(channel, ["StatusFarbe"])
                        if not color_address or not color_state_address:
                            color_value_type = None
                        result.lights.append(
                            KnxLight(
                                name=name,
                                address=_dp_address(channel, ["SchaltenOnOff", "OnOff"]),
                                state_address=_dp_address(channel, ["StatusOnOff", "status@OnOff"]),
                                brightness_address=_dp_address(channel, ["Dimmen%"]),
                                brightness_state_address=_dp_address(channel, ["Status%"]),
                                color_address=color_address if color_value_type else None,
                                color_state_address=color_state_address if color_value_type else None,
                                color_value_type=color_value_type,
                                dimmzeit=_optional_seconds(channel.parameters.get("dimmzeit")),
                                unique_id=_entity_unique_seed("light", function.id, channel.id, name),
                                floor_name=floor.name,
                                room_name=room.name,
                            )
                        )
                    elif function.type == "Blind":
                        travel_down, travel_up = _compute_travel_times(channel)
                        result.covers.append(
                            KnxCover(
                                name=name,
                                move_long_address=_dp_address(channel, ["UpDown"]),
                                move_short_address=_dp_address(channel, ["StepStop"]),
                                position_address=_dp_address(channel, ["Höhe%"]),
                                position_state_address=_dp_address(channel, ["StatusHöhe%"]),
                                angle_address=_dp_address(channel, ["Lamelle%"]),
                                angle_state_address=_dp_address(channel, ["StatusLamelle%"]),
                                travelling_time_down=travel_down,
                                travelling_time_up=travel_up,
                                unique_id=_entity_unique_seed("cover", function.id, channel.id, name),
                                floor_name=floor.name,
                                room_name=room.name,
                            )
                        )
                    elif function.type == "Heating":
                        valve_position_state_address = _dp_address(channel, ["Stellgrösse", "StatusStellgrösse", "Heizen%"])
                        result.climates.append(
                            KnxClimate(
                                name=name,
                                temperature_address=_dp_address(channel, ["Istwert"]),
                                target_temperature_address=_dp_address(channel, ["Sollwert"]),
                                target_temperature_state_address=_dp_address(
                                    channel,
                                    ["StatusSollwert", "status@Sollwert"],
                                ),
                                valve_position_state_address=valve_position_state_address,
                                unique_id=_entity_unique_seed("climate", function.id, channel.id, name),
                                floor_name=floor.name,
                                room_name=room.name,
                            )
                        )
                        if valve_position_state_address:
                            result.sensors.append(
                                KnxSensor(
                                    name=f"{name} heat setpoint",
                                    address=valve_position_state_address,
                                    value_type="percent",
                                    unit="%",
                                    unique_id=_entity_unique_seed("sensor_valve", function.id, channel.id, name),
                                    floor_name=floor.name,
                                    room_name=room.name,
                                )
                            )

    meteodata_binary_addresses = _add_meteodata_entities(project, result)
    _add_project_group_entities(project, result, configured_channel_ids)
    _add_binary_sensors(project, result, configured_channel_ids, channel_rooms, meteodata_binary_addresses)

    return result


def parse_luxor_project_to_homeassistant_entities(project: Project) -> HomeAssistantProject:
    """Convert parsed Luxor project objects into Home Assistant entity objects."""
    return extract_homeassistant_entities(project)


def homeassistant_entities_to_knx_config(entities: HomeAssistantProject) -> Dict[str, Dict[str, List[dict]]]:
    """Convert extracted entities into Home Assistant KNX configuration structure."""
    knx: Dict[str, List[dict]] = {}

    if entities.lights:
        lights: List[dict] = []
        for light in entities.lights:
            item = {
                "name": light.name,
                "address": light.address,
                "state_address": light.state_address,
            }
            if light.brightness_address is not None:
                item["brightness_address"] = light.brightness_address
            if light.brightness_state_address is not None:
                item["brightness_state_address"] = light.brightness_state_address
            if light.color_address is not None:
                item["color_address"] = light.color_address
            if light.color_state_address is not None:
                item["color_state_address"] = light.color_state_address
            if light.dimmzeit is not None:
                item["dimmzeit"] = light.dimmzeit
            lights.append(item)
        knx["light"] = lights

    if entities.covers:
        covers: List[dict] = []
        for cover in entities.covers:
            item = {
                "name": cover.name,
                "move_long_address": cover.move_long_address,
                "move_short_address": cover.move_short_address,
                "position_address": cover.position_address,
                "position_state_address": cover.position_state_address,
                "angle_address": cover.angle_address,
                "angle_state_address": cover.angle_state_address,
            }
            if cover.travelling_time_down is not None:
                item["travelling_time_down"] = cover.travelling_time_down
            if cover.travelling_time_up is not None:
                item["travelling_time_up"] = cover.travelling_time_up
            covers.append(item)
        knx["cover"] = covers

    if entities.climates:
        climates: List[dict] = []
        for climate in entities.climates:
            climates.append(
                {
                    "name": climate.name,
                    "temperature_address": climate.temperature_address,
                    "target_temperature_address": climate.target_temperature_address,
                    "target_temperature_state_address": climate.target_temperature_state_address,
                }
            )
        knx["climate"] = climates

    if entities.weather:
        weather_items: List[dict] = []
        for weather in entities.weather:
            weather_items.append(
                {
                    "name": weather.name,
                    "address_temperature": weather.address_temperature,
                    "address_brightness_front": weather.address_brightness_front,
                    "address_brightness_right": weather.address_brightness_right,
                    "address_brightness_left": weather.address_brightness_left,
                    "address_wind_speed": weather.address_wind_speed,
                    "address_rain_alarm": weather.address_rain_alarm,
                }
            )
        knx["weather"] = weather_items

    if entities.sensors:
        sensors: List[dict] = []
        for sensor in entities.sensors:
            item = {
                "name": sensor.name,
                "state_address": sensor.address,
                "type": sensor.value_type,
            }
            if sensor.unit is not None:
                item["unit_of_measurement"] = sensor.unit
            if sensor.device_class is not None:
                item["device_class"] = sensor.device_class
            sensors.append(item)
        knx["sensor"] = sensors

    return {"knx": knx}


def parse_luxor_project_to_knx_config(project: Project) -> Dict[str, Dict[str, List[dict]]]:
    """Convert parsed Luxor project objects directly to Home Assistant KNX config."""
    return homeassistant_entities_to_knx_config(parse_luxor_project_to_homeassistant_entities(project))
