from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any

from .segments import MAX_SEGMENTS, default_count, parse_color

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

STORAGE_KEY = "govee_light_local.patterns"
STORAGE_VERSION = 1
PATTERN_LABEL = "My patterns"
PATTERN_LABELS = {"fr": "Mes motifs"}
SEPARATOR = " · "
MODE_SEGMENTS = "segments"
MODE_LEDS = "leds"
VALID_MODES = (MODE_SEGMENTS, MODE_LEDS)


def pattern_label(language: str) -> str:
    return PATTERN_LABELS.get(language.split("-")[0].lower(), PATTERN_LABEL)


def pattern_name(effect: str | None, names: Iterable[str]) -> str | None:
    if not effect:
        return None
    known = set(names)
    for label in (PATTERN_LABEL, *PATTERN_LABELS.values()):
        prefix = f"{label}{SEPARATOR}"
        if effect.startswith(prefix) and effect[len(prefix) :] in known:
            return effect[len(prefix) :]
    return None


def normalize_name(name: str | None) -> str:
    cleaned = " ".join(str(name or "").split())
    if not cleaned:
        raise ValueError("A pattern needs a name")
    return cleaned


def normalize_colors(colors: list[str | None]) -> list[str | None]:
    if not colors or len(colors) > MAX_SEGMENTS:
        raise ValueError(f"A pattern needs between 1 and {MAX_SEGMENTS} colors")
    result: list[str | None] = []
    for color in colors:
        if color:
            red, green, blue = parse_color(color)
            result.append(f"#{red:02x}{green:02x}{blue:02x}")
        else:
            result.append(None)
    return result


class PatternBook:
    def __init__(self, data: dict[str, Any] | None = None) -> None:
        data = data or {}
        self._patterns: dict[str, list[str | None]] = dict(data.get("patterns", {}))
        self._segments: dict[str, int] = dict(data.get("segments", {}))
        modes = data.get("modes")
        self._modes: dict[str, str] = (
            {k: v for k, v in modes.items() if k in self._patterns and v == MODE_LEDS}
            if isinstance(modes, dict)
            else {}
        )

    @property
    def data(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "patterns": dict(self._patterns),
            "segments": dict(self._segments),
        }
        if self._modes:
            payload["modes"] = dict(self._modes)
        return payload

    @property
    def patterns(self) -> dict[str, list[str | None]]:
        return dict(self._patterns)

    @property
    def modes(self) -> dict[str, str]:
        return dict(self._modes)

    def pattern_mode(self, name: str) -> str:
        return self._modes.get(name, MODE_SEGMENTS)

    def upsert(
        self, name: str | None, colors: list[str | None], mode: str = MODE_SEGMENTS
    ) -> str:
        if mode not in VALID_MODES:
            raise ValueError(f"Unknown pattern mode: {mode}")
        key = normalize_name(name)
        self._patterns[key] = normalize_colors(colors)
        if mode == MODE_LEDS:
            self._modes[key] = MODE_LEDS
        else:
            self._modes.pop(key, None)
        return key

    def remove(self, name: str | None) -> None:
        key = " ".join(str(name or "").split())
        self._patterns.pop(key, None)
        self._modes.pop(key, None)

    def segment_count(self, fingerprint: str, sku: str, reported: int = 0) -> int:
        return self._segments.get(fingerprint, default_count(sku, reported))

    def set_segment_count(self, fingerprint: str, count: int) -> None:
        if not 1 <= int(count) <= MAX_SEGMENTS:
            raise ValueError(f"Segment count must be between 1 and {MAX_SEGMENTS}")
        self._segments[fingerprint] = int(count)


class PatternStore(PatternBook):
    def __init__(self, hass: HomeAssistant) -> None:
        from homeassistant.helpers.storage import Store

        super().__init__()
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._listeners: list[Callable[[], None]] = []

    async def async_load(self) -> None:
        PatternBook.__init__(self, await self._store.async_load())

    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    async def _async_commit(self) -> None:
        await self._store.async_save(self.data)
        for listener in list(self._listeners):
            listener()

    async def async_save_pattern(
        self, name: str, colors: list[str | None], mode: str = MODE_SEGMENTS
    ) -> str:
        key = self.upsert(name, colors, mode=mode)
        await self._async_commit()
        return key

    async def async_delete_pattern(self, name: str) -> None:
        self.remove(name)
        await self._async_commit()

    async def async_set_segment_count(self, fingerprint: str, count: int) -> None:
        self.set_segment_count(fingerprint, count)
        await self._async_commit()
