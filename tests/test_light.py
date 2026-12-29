import asyncio
from typing import Any, cast
import unittest
from unittest.mock import patch

from custom_components.govee_light_local.light import GoveeLight

LOCAL_SCENE = {"name": "Test", "code": 22, "param": None, "type": 0}


class _Transport:
    def __init__(self, events):
        self.events = events

    def is_closing(self):
        return False

    def sendto(self, payload, addr):
        self.events.append("local_scene")


class _Device:
    def __init__(self, events):
        self.ip = "192.168.1.10"
        self.sku = "H6076"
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


class TurnOnTests(unittest.TestCase):
    def test_scene_then_brightness_then_turn_on(self):
        for name, local_effects, scene_event in (
            ("builtin", {}, "scene"),
            ("local", {"Test · Scene": LOCAL_SCENE}, "local_scene"),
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
