from __future__ import annotations


def int_to_ga(value: str) -> str:
    """Convert a KNX group address encoded as an integer string to area/line/device."""
    raw = int(value)
    area = (raw & 0xF800) >> 11
    line = (raw & 0x0700) >> 8
    device = raw & 0x00FF
    return f"{area}/{line}/{device}"
