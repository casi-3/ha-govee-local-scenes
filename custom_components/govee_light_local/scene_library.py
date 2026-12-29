from __future__ import annotations

import base64
import json
import logging
from pathlib import Path
import socket
from typing import TYPE_CHECKING, Any
import urllib.request

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

CATALOG_URL = "https://app2.govee.com/appsku/v1/light-effect-libraries?sku={sku}"
CATALOG_HEADERS = {"AppVersion": "6.5.70", "User-Agent": "GoveeHome/6.5.70"}
BUNDLED_DIR = Path(__file__).with_name("catalogs")
CACHE_DIR = "govee_light_local_catalogs"
CATALOG_VERSION = 3
LAN_PORT = 4003
FIRST_CAPACITY = 15
NEXT_CAPACITY = 17
GRAFFITI_SCENE = 3
PANEL_SCENE = 4
DIY_SCENE = 5
SCENE_HEADERS = {1: 0x01, 2: 0x02, 3: 0x07, 4: 0x04, 5: 0x58, 6: 0x0A}
DIY_HEADERS = {0x00: [0x04], 0x41: [0x58, 0x5A]}
PANEL_MARKER = 0x22
PANEL_HEADER = [0x58]

CATEGORY_LABELS = {
    "fr": {
        "Natural": "Nature",
        "Life": "Vie",
        "Emotion": "Émotion",
        "Festival": "Fêtes",
        "Funny": "Fun",
        "Art Styles": "Art",
    },
}

CATEGORY_ORDER = ["Natural", "Life", "Funny", "Emotion", "Festival", "Art Styles"]


def _finish(data: list[int]) -> bytes:
    checksum = 0
    for byte in data:
        checksum ^= byte
    return bytes(data) + bytes(19 - len(data)) + bytes([checksum])


def _multi_frames(header: list[int], payload: bytes) -> list[bytes]:
    capacity = FIRST_CAPACITY - len(header)
    first = [0xA3, 0x00, 0x01, 0x00, *header, *payload[:capacity]]
    rest = payload[capacity:]
    chunks = [rest[start : start + NEXT_CAPACITY] for start in range(0, len(rest), NEXT_CAPACITY)]
    frames = [first]
    frames.extend([0xA3, index, *chunk] for index, chunk in enumerate(chunks[:-1], start=1))
    frames.append([0xA3, 0xFF, *(chunks[-1] if chunks else b"")])
    first[3] = len(frames)
    return [_finish(frame) for frame in frames]


def scene_packets(code: int, param: str | None, scene_type: int) -> list[bytes]:
    lines: list[bytes] = []
    payload = base64.b64decode(param) if param else b""
    header = SCENE_HEADERS.get(scene_type)
    activation = [0x33, 0x05, 0x04, code & 0xFF, (code >> 8) & 0xFF]
    if payload and header is not None:
        if scene_type == GRAFFITI_SCENE and len(payload) > 2:
            payload = payload[2:]
        prefix = [] if header == 0x0A and payload[0] == 0x0A else [header]
        if scene_type == DIY_SCENE:
            prefix = DIY_HEADERS.get(payload[0], prefix)
            payload = payload[1:]
        elif scene_type == PANEL_SCENE and payload[0] == PANEL_MARKER and len(payload) > 1:
            prefix = PANEL_HEADER
            payload = payload[1:]
            activation += [0x00, payload[0]]
        lines = _multi_frames(prefix, payload)
    lines.append(_finish(activation))
    return lines


def send_scene(ip: str, scene: dict[str, Any], transport: Any = None) -> None:
    lines = scene_packets(scene["code"], scene.get("param"), scene.get("type", 0))
    _LOGGER.debug(
        "Sending scene %s (code %s, type %s) to %s: %s",
        scene.get("name"),
        scene["code"],
        scene.get("type", 0),
        ip,
        " | ".join(line.hex(" ") for line in lines),
    )
    send_lines(ip, lines, transport)


def send_segments(ip: str, lines: list[bytes], transport: Any = None) -> None:
    _LOGGER.debug("Sending segments to %s: %s", ip, " | ".join(line.hex(" ") for line in lines))
    send_lines(ip, lines, transport)


def send_lines(ip: str, lines: list[bytes], transport: Any = None) -> None:
    message = {
        "msg": {
            "cmd": "ptReal",
            "data": {"command": [base64.b64encode(line).decode() for line in lines]},
        }
    }
    payload = json.dumps(message).encode()
    if transport is not None and not transport.is_closing():
        transport.sendto(payload, (ip, LAN_PORT))
        return
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.sendto(payload, (ip, LAN_PORT))


def _scene_param(sku: str, effect: dict[str, Any]) -> str | None:
    for special in effect.get("specialEffect") or []:
        if sku in (special.get("supportSku") or []) and special.get("scenceParam"):
            return special["scenceParam"]
    return effect.get("scenceParam") or None


def parse_library(sku: str, payload: dict[str, Any]) -> dict[str, Any]:
    scenes = []
    for category in payload.get("data", {}).get("categories", []):
        for scene in category.get("scenes", []):
            effect = (scene.get("lightEffects") or [{}])[0]
            code = effect.get("sceneCode") or scene.get("sceneCode")
            if not code:
                continue
            scenes.append(
                {
                    "category": category.get("categoryName", ""),
                    "name": scene.get("sceneName", str(code)),
                    "code": int(code),
                    "param": _scene_param(sku, effect),
                    "type": int(effect.get("sceneType") or 0),
                }
            )
    return {"sku": sku, "version": CATALOG_VERSION, "scenes": scenes}


def clean_name(name: str) -> str:
    return " ".join(str(name).split())


def match_effect(effect: str | None, effects: list[str] | None) -> str | None:
    if not effect or not effects:
        return None
    if effect in effects:
        return effect
    cleaned = clean_name(effect)
    return cleaned if cleaned in effects else None


def effect_names(catalog: dict[str, Any], language: str) -> dict[str, dict[str, Any]]:
    labels = CATEGORY_LABELS.get(language.split("-")[0].lower(), {})
    order = {name: index for index, name in enumerate(CATEGORY_ORDER)}
    ranked = sorted(
        catalog.get("scenes", []),
        key=lambda s: (order.get(s["category"], len(order)), s["name"].lower()),
    )
    named: dict[str, dict[str, Any]] = {}
    for scene in ranked:
        category = labels.get(scene["category"], scene["category"])
        label = f"{category} · {scene['name']}" if category else scene["name"]
        label = clean_name(label)
        if label in named:
            label = f"{label} ({scene['code']})"
        named[label] = scene
    return named


class SceneLibrary:
    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._cache: dict[str, dict[str, Any]] = {}
        self._cache_dir = Path(hass.config.path(".storage", CACHE_DIR))

    async def async_effects(self, sku: str) -> dict[str, dict[str, Any]]:
        sku = str(sku).upper()
        if sku not in self._cache:
            catalog = await self._hass.async_add_executor_job(self._load, sku)
            if catalog is None:
                return {}
            self._cache[sku] = catalog
        return effect_names(self._cache[sku], self._hass.config.language)

    def _load(self, sku: str) -> dict[str, Any] | None:
        for path in (BUNDLED_DIR / f"{sku}.json", self._cache_dir / f"{sku}.json"):
            if path.is_file():
                catalog = json.loads(path.read_text(encoding="utf-8"))
                if catalog.get("version") == CATALOG_VERSION:
                    return catalog
        try:
            request = urllib.request.Request(CATALOG_URL.format(sku=sku), headers=CATALOG_HEADERS)
            with urllib.request.urlopen(request, timeout=15) as response:
                catalog = parse_library(sku, json.loads(response.read()))
        except (OSError, ValueError) as err:
            _LOGGER.warning("Scene catalog for %s unavailable: %s", sku, err)
            return None
        if not catalog["scenes"]:
            return None
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        (self._cache_dir / f"{sku}.json").write_text(
            json.dumps(catalog, ensure_ascii=False), encoding="utf-8"
        )
        return catalog
