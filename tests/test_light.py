import asyncio
from types import SimpleNamespace
from typing import Any, cast
import unittest
from unittest.mock import patch

from custom_components.govee_light_local.light import GoveeLight
from custom_components.govee_light_local.patterns import PatternBook

LOCAL_SCENE = {"name": "Test", "code": 22, "param": None, "type": 0}
RGBIC_SCENE = {"name": "Rgbic", "code": 300, "param": "AAAA", "type": 2}


class _Transport:
    def __init__(self, events):
        self.events = events
        self.closing = False

    def is_closing(self):
        return self.closing

    def sendto(self, payload, addr):
        self.events.append("packet")


class _Device:
    def __init__(self, events):
        self.ip = "192.168.1.10"
        self.sku = "H6076"
        self.fingerprint = "test"
        self.capabilities = None
        self.on = False
        self.brightness = 40
        self.temperature_color = 0
        self.rgb_color = (0, 0, 0)
        self.transport = _Transport(events)


class _Coordinator:
    def __init__(self, events):
        self.events = events

    async def set_brightness(self, device, brightness):
        self.events.append("brightness")

    async def turn_on(self, device):
        device.on = True
        self.events.append("turn_on")

    async def set_scene(self, device, scene):
        self.events.append("scene")

    async def set_rgb_color(self, device, red, green, blue):
        self.events.append("color")

    async def set_temperature(self, device, temperature):
        self.events.append("color_temp")


def _entity(events, local_effects=None):
    entity = object.__new__(GoveeLight)
    entity._device = cast(Any, _Device(events))
    entity.coordinator = cast(Any, _Coordinator(events))
    entity._local_effects = local_effects or {}
    entity._store = None
    entity._pattern_effects = {}
    entity._attr_effect_list = ["none", "Test · Scene"]
    entity._attr_effect = None
    entity._last_color_state = None
    entity._fixed_color_mode = None
    return entity


def _turn_on(entity, **kwargs):
    with patch.object(GoveeLight, "async_write_ha_state"):
        asyncio.run(entity.async_turn_on(**kwargs))


def _pattern_entity(events, mode):
    entity = _entity(events, {"Test · Rgbic": RGBIC_SCENE})
    store = PatternBook()
    store.upsert("Mine", ["#ff0000", "#00ff00"], mode)
    entity._store = cast(Any, store)
    entity._pattern_effects = {"My patterns · Mine": "Mine"}
    entity._attr_effect_list = ["none", "My patterns · Mine"]
    entity.hass = cast(Any, SimpleNamespace(config=SimpleNamespace(language="en")))
    return entity


class PatternTests(unittest.TestCase):
    def test_led_pattern_is_sent_before_turn_on(self):
        events = []
        entity = _pattern_entity(events, "leds")
        _turn_on(entity, brightness=102, effect="My patterns · Mine")
        self.assertEqual(events, ["packet", "brightness", "turn_on"])

    def test_segment_pattern_is_sent_after_turn_on(self):
        events = []
        entity = _pattern_entity(events, "segments")
        _turn_on(entity, brightness=102, effect="My patterns · Mine")
        self.assertEqual(events, ["turn_on", "packet", "brightness"])

    def test_painting_an_off_light(self):
        for method, expected in (
            ("async_paint", ["turn_on", "packet"]),
            ("async_paint_leds", ["packet", "turn_on"]),
        ):
            with self.subTest(method=method):
                events = []
                entity = _pattern_entity(events, "segments")
                with (
                    patch.object(GoveeLight, "available", True),
                    patch.object(GoveeLight, "async_write_ha_state"),
                ):
                    asyncio.run(getattr(entity, method)(["#ff0000", "#00ff00"]))
                self.assertEqual(events, expected)

    def test_closed_connection_uses_the_executor(self):
        events = []
        entity = _pattern_entity(events, "leds")
        entity._device.transport.closing = True

        async def run(send, ip, payload):
            events.append(send.__name__)

        entity.hass.async_add_executor_job = run
        _turn_on(entity, effect="My patterns · Mine")
        self.assertEqual(events, ["send_scene", "turn_on"])

    def test_h16b0_lights_all_segments_after_a_color(self):
        events = []
        entity = _entity(events)
        entity._device.sku = "H16B0"
        _turn_on(entity, rgb_color=(10, 20, 30))
        self.assertEqual(events, ["color", "packet", "turn_on"])


class TurnOnTests(unittest.TestCase):
    def test_scene_then_brightness_then_turn_on(self):
        for name, local_effects, scene_event in (
            ("builtin", {}, "scene"),
            ("local", {"Test · Scene": LOCAL_SCENE}, "packet"),
        ):
            with self.subTest(scene=name):
                events = []
                entity = _entity(events, local_effects)

                _turn_on(entity, brightness=102, effect="Test · Scene")

                self.assertEqual(events, [scene_event, "brightness", "turn_on"])

    def test_color_then_brightness_then_turn_on(self):
        for name, kwargs, event in (
            ("rgb", {"rgb_color": (10, 20, 30)}, "color"),
            ("color_temp", {"color_temp_kelvin": 3000}, "color_temp"),
        ):
            with self.subTest(color=name):
                events = []
                entity = _entity(events)

                _turn_on(entity, brightness=102, **kwargs)

                self.assertEqual(events, [event, "brightness", "turn_on"])


if __name__ == "__main__":
    unittest.main()
