from __future__ import annotations

import base64
from collections.abc import Iterable
import re
from typing import Any

MAX_SEGMENTS = 56
DEFAULT_SEGMENTS = 15
KNOWN_SEGMENTS = {"H16B0": 17, "H6076": 7, "H61D5": 14}
DIM_DARK_SEGMENTS = {"H16B0"}
MASK_BYTES = 7
HEX_COLOR = re.compile(r"^#?([0-9a-fA-F]{6})$")
RGBIC_SCENE_TYPE = 2
RGBIC_STATIC_HEADER = bytes([0, 0, 1, 2, 1, 0xFF, 0xFF, 0, 0, 0, 0, 1, 0, 0])
RGBIC_TRAILER = bytes(7)
RGBIC_FULL = 0x00
RGBIC_FIRST_HALF = 0x50
RGBIC_SECOND_HALF = 0x55
SPLIT_LED_COUNTS = {"H70C5": 300}


def default_count(sku: str, reported: int = 0) -> int:
    key = str(sku).upper()
    if key in KNOWN_SEGMENTS:
        return KNOWN_SEGMENTS[key]
    if reported > 0:
        return min(int(reported), MAX_SEGMENTS)
    return DEFAULT_SEGMENTS


def max_count(sku: str, reported: int = 0) -> int:
    key = str(sku).upper()
    if key in KNOWN_SEGMENTS:
        return KNOWN_SEGMENTS[key]
    if reported > 0:
        return min(int(reported), MAX_SEGMENTS)
    return MAX_SEGMENTS


def parse_color(value: str | None) -> tuple[int, int, int]:
    if not value:
        return (0, 0, 0)
    match = HEX_COLOR.match(value.strip())
    if not match:
        raise ValueError(f"Invalid color: {value}")
    raw = match.group(1)
    return (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))


def _finish(data: list[int]) -> bytes:
    checksum = 0
    for byte in data:
        checksum ^= byte
    return bytes(data) + bytes(19 - len(data)) + bytes([checksum])


def dims_dark_segments(sku: str) -> bool:
    return str(sku).upper() in DIM_DARK_SEGMENTS


def _mask(indexes: Iterable[int]) -> list[int]:
    mask = [0] * MASK_BYTES
    for index in indexes:
        mask[index // 8] |= 1 << (index % 8)
    return mask


def _brightness_packet(brightness: int, indexes: Iterable[int]) -> bytes:
    return _finish([0x33, 0x05, 0x15, 0x02, brightness, *_mask(indexes)])


def light_all_packets(count: int) -> list[bytes]:
    return [_brightness_packet(100, range(count))]


def segment_packets(colors: list[str | None], dim_dark: bool = False) -> list[bytes]:
    if len(colors) > MAX_SEGMENTS:
        raise ValueError(f"At most {MAX_SEGMENTS} segments are supported")
    groups: dict[tuple[int, int, int], list[int]] = {}
    for index, color in enumerate(colors):
        groups.setdefault(parse_color(color), []).append(index)
    lines = []
    for (red, green, blue), indexes in groups.items():
        lines.append(
            _finish([0x33, 0x05, 0x15, 0x01, red, green, blue, 0, 0, 0, 0, 0, *_mask(indexes)])
        )
    if dim_dark:
        dark = groups.get((0, 0, 0), [])
        lit = [index for index in range(len(colors)) if index not in dark]
        if lit:
            lines.append(_brightness_packet(100, lit))
        if dark:
            lines.append(_brightness_packet(0, dark))
    return lines


def resample(colors: list[str | None], count: int) -> list[str | None]:
    if not colors:
        return [None] * count
    size = len(colors)
    return [colors[min(size - 1, int((index + 0.5) * size / count))] for index in range(count)]


def rgbic_code(scenes: Iterable[dict[str, Any]]) -> int | None:
    for scene in scenes:
        if (
            int(scene.get("type") or 0) == RGBIC_SCENE_TYPE
            and scene.get("param")
            and scene.get("code")
        ):
            return int(scene["code"])
    return None


def _led_record(area: int, colors: list[str | None]) -> bytes:
    triples = b"".join(bytes(parse_color(color)) for color in colors)
    return bytes([area]) + RGBIC_STATIC_HEADER + bytes([len(colors)]) + triples + RGBIC_TRAILER


def led_scene(
    code: int, colors: list[str | None], name: str | None = None, sku: str = ""
) -> dict[str, Any]:
    if not 1 <= len(colors) <= MAX_SEGMENTS:
        raise ValueError(f"Between 1 and {MAX_SEGMENTS} colors are supported")
    led_count = SPLIT_LED_COUNTS.get(str(sku).upper())
    if led_count:
        shift = led_count // 2 % len(colors)
        records = [
            _led_record(RGBIC_FIRST_HALF, colors),
            _led_record(RGBIC_SECOND_HALF, colors[shift:] + colors[:shift]),
        ]
    else:
        records = [_led_record(RGBIC_FULL, colors)]
    payload = bytes([len(records)]) + b"".join(
        bytes([len(record)]) + record for record in records
    )
    return {
        "code": int(code),
        "param": base64.b64encode(payload).decode(),
        "type": RGBIC_SCENE_TYPE,
        "name": name or "LED pattern",
    }
