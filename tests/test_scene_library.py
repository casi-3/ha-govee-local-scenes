import base64
import importlib.util
from pathlib import Path
from typing import ClassVar
import unittest
from unittest import mock

MODULE = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "govee_light_local"
    / "scene_library.py"
)
spec = importlib.util.spec_from_file_location("scene_library", MODULE)
assert spec is not None
assert spec.loader is not None
scene_library = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scene_library)

FOREST_PARAM = (
    "AyYAAQAKAgH/GQG0CgoCyBQF//8AAP//////AP//lP8AFAGWAAAAACMAAg8FAgH/FAH7AAAB"
    "+goEBP8AtP8AR///4/8AAAAAAAAAABoAAAABAgH/BQHIFBQC7hQBAP8AAAAAAAAAAA=="
)
FOREST_EXPECTED = """a3 00 01 07 02 03 26 00 01 00 0a 02 01 ff 19 01 b4 0a 0a d9
a3 01 02 c8 14 05 ff ff 00 00 ff ff ff ff ff 00 ff ff 94 12
a3 02 ff 00 14 01 96 00 00 00 00 23 00 02 0f 05 02 01 ff 0a
a3 03 14 01 fb 00 00 01 fa 0a 04 04 ff 00 b4 ff 00 47 ff b3
a3 04 ff e3 ff 00 00 00 00 00 00 00 00 1a 00 00 00 01 02 5d
a3 05 01 ff 05 01 c8 14 14 02 ee 14 01 00 ff 00 00 00 00 92
a3 ff 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 5c
33 05 04 d4 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 e6"""

AURORA_PARAM = "LgEAABM5AAAUAAMBAQADAP8xAP/WAP8A"
AURORA_FRAMES = """a3 00 01 02 58 01 00 00 13 39 00 00 14 00 03 01 01 00 03 c7
a3 ff 00 ff 31 00 ff d6 00 ff 00 00 00 00 00 00 00 00 00 44
33 05 04 4d 1f 00 00 00 00 00 00 00 00 00 00 00 00 00 00 60"""

FIREFLY_PARAM = (
    "QQBbJDIAAxgAAwoAAQXj5RYOF05VdTxQAAAC//8AAAAAFwADCQABBL/SAA4iYWg3MgcAAf//"
    "AAAAABYAAwgAAQP/0gAfSV9LWgQAAf//AAAAAA=="
)
FIREFLY_FRAMES = """a3 00 01 05 58 5a 00 5b 24 32 00 03 18 00 03 0a 00 01 05 fe
a3 01 e3 e5 16 0e 17 4e 55 75 3c 50 00 00 02 ff ff 00 00 ab
a3 02 00 00 17 00 03 09 00 01 04 bf d2 00 0e 22 61 68 37 c6
a3 03 32 07 00 01 ff ff 00 00 00 00 16 00 03 08 00 01 03 8b
a3 ff ff d2 00 1f 49 5f 4b 5a 04 00 01 ff ff 00 00 00 00 6c
33 05 04 24 21 00 00 00 00 00 00 00 00 00 00 00 00 00 00 37"""

BREATHE_PARAM = "AAUAIxgAlhTd3wDj5Rb/qwD3eXbYg/+TNv06hv8="
BREATHE_FRAMES = """a3 00 01 02 04 05 00 23 18 00 96 14 dd df 00 e3 e5 16 ff f5
a3 ff ab 00 f7 79 76 d8 83 ff 93 36 fd 3a 86 ff 00 00 00 b0
33 05 04 39 21 00 00 00 00 00 00 00 00 00 00 00 00 00 00 2a"""


def as_hex(lines):
    return "\n".join(" ".join(f"{b:02x}" for b in line) for line in lines)


class ScenePacketTests(unittest.TestCase):
    def test_hexa_ultra_scene_matches_the_app_frames(self):
        param = base64.b64encode(
            bytes.fromhex(
                "22580101014d2100ff0f00000e00000000001500010000000164035cff00ff3affc2007d0a00030064"
            )
        ).decode()
        lines = scene_library.scene_packets(7520, param, 4)
        self.assertEqual(
            [line.hex() for line in lines],
            [
                "a300010358580101014d2100ff0f00000e000032",
                "a3010000001500010000000164035cff00ff3ab6",
                "a3ffffc2007d0a00030064000000000000000071",
                "330504601d005800000000000000000000000017",
            ],
        )

    def test_scene_with_parameters_matches_reference(self):
        self.assertEqual(as_hex(scene_library.scene_packets(212, FOREST_PARAM, 2)), FOREST_EXPECTED)

    def test_builtin_scene_is_a_single_packet(self):
        lines = scene_library.scene_packets(22, None, 0)
        self.assertEqual(len(lines), 1)
        self.assertEqual(
            as_hex(lines), "33 05 04 16 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 24"
        )

    def test_short_payload_ends_with_an_empty_closing_frame(self):
        lines = scene_library.scene_packets(2658, "gwH/yP8oAAL/AAD/fwA=", 1)
        self.assertEqual(
            as_hex(lines),
            "a3 00 01 02 01 83 01 ff c8 ff 28 00 02 ff 00 00 ff 7f 00 be\n"
            "a3 ff 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 5c\n"
            "33 05 04 62 0a 00 00 00 00 00 00 00 00 00 00 00 00 00 00 5a",
        )

    def test_compose_scenes_use_header_0a(self):
        lines = scene_library.scene_packets(2381, FOREST_PARAM, 6)
        self.assertEqual(lines[0][4], 0x0A)
        self.assertEqual(
            [line[5:-1] for line in lines[:-1]],
            [line[5:-1] for line in scene_library.scene_packets(2381, FOREST_PARAM, 2)[:-1]],
        )

    def test_compose_payload_already_carrying_0a_is_sent_as_is(self):
        payload = bytes([0x0A, 0x02]) + bytes(range(1, 31))
        lines = scene_library.scene_packets(2386, base64.b64encode(payload).decode(), 6)
        self.assertEqual(list(lines[0][:6]), [0xA3, 0x00, 0x01, 0x02, 0x0A, 0x02])
        self.assertEqual(lines[0][4:19], payload[:15])
        self.assertEqual(lines[1][:2], bytes([0xA3, 0xFF]))
        self.assertEqual(lines[1][2:19], payload[15:32])

    def test_diy_scenes_replace_the_first_byte_with_58(self):
        lines = scene_library.scene_packets(8013, AURORA_PARAM, 5)
        self.assertEqual(as_hex(lines), AURORA_FRAMES)

    def test_diy_scenes_starting_with_41_get_58_5a(self):
        lines = scene_library.scene_packets(8484, FIREFLY_PARAM, 5)
        self.assertEqual(as_hex(lines), FIREFLY_FRAMES)

    def test_diy_scenes_starting_with_00_get_04(self):
        lines = scene_library.scene_packets(8505, BREATHE_PARAM, 5)
        self.assertEqual(as_hex(lines), BREATHE_FRAMES)

    def test_graffiti_scenes_drop_the_two_byte_prefix(self):
        lines = scene_library.scene_packets(5, "AQIDBAU=", 3)
        self.assertEqual(lines[0][4], 0x07)
        self.assertEqual(list(lines[0][5:8]), [3, 4, 5])

    def test_static_and_unknown_scenes_only_send_the_activation(self):
        for scene_type in (0, 9):
            lines = scene_library.scene_packets(22, "AQID", scene_type)
            self.assertEqual(len(lines), 1)
            self.assertEqual(lines[0][:3], bytes([0x33, 0x05, 0x04]))

    def test_every_packet_is_twenty_bytes(self):
        for line in scene_library.scene_packets(212, FOREST_PARAM, 2):
            self.assertEqual(len(line), 20)


class SegmentLogTests(unittest.TestCase):
    def test_segment_frames_are_logged_then_sent(self):
        lines = [bytes([0x33, 0x05, 0x15]), bytes([0x33, 0x05, 0x16])]
        with (
            mock.patch.object(scene_library, "send_lines") as send,
            self.assertLogs(scene_library._LOGGER, "DEBUG") as logs,
        ):
            scene_library.send_segments("host", lines)
        send.assert_called_once_with("host", lines, None)
        self.assertIn("33 05 15 | 33 05 16", logs.output[0])


class CatalogTests(unittest.TestCase):
    payload: ClassVar[dict] = {
        "data": {
            "categories": [
                {
                    "categoryName": "Life",
                    "scenes": [
                        {
                            "sceneName": "Movie",
                            "lightEffects": [{"sceneCode": 2143, "scenceParam": "AQID"}],
                        }
                    ],
                },
                {
                    "categoryName": "Natural",
                    "scenes": [
                        {
                            "sceneName": "Rainbow",
                            "lightEffects": [{"sceneCode": 22, "scenceParam": ""}],
                        },
                        {"sceneName": "Broken", "lightEffects": [{"sceneCode": 0}]},
                    ],
                },
            ]
        }
    }

    def test_parse_keeps_valid_scenes_only(self):
        catalog = scene_library.parse_library("H0000", self.payload)
        self.assertEqual([s["name"] for s in catalog["scenes"]], ["Movie", "Rainbow"])
        self.assertIsNone(catalog["scenes"][1]["param"])
        self.assertEqual(catalog["version"], scene_library.CATALOG_VERSION)

    def test_model_specific_parameters_replace_the_generic_ones(self):
        effect = {
            "sceneCode": 18551,
            "sceneType": 5,
            "scenceParam": "SgoB",
            "specialEffect": [
                {"supportSku": ["H1111"], "scenceParam": "SgoC"},
                {"supportSku": ["H80D1", "H70D1"], "scenceParam": "SgoD"},
            ],
        }
        scene = {"sceneName": "Disco", "lightEffects": [effect]}
        payload = {"data": {"categories": [{"categoryName": "Life", "scenes": [scene]}]}}
        for sku, param in (("H80D1", "SgoD"), ("H1111", "SgoC"), ("H0000", "SgoB")):
            with self.subTest(sku=sku):
                parsed = scene_library.parse_library(sku, payload)["scenes"][0]
                self.assertEqual(parsed["param"], param)
                self.assertEqual(parsed["code"], 18551)
                self.assertEqual(parsed["type"], 5)

    def test_effect_names_are_grouped_and_translated(self):
        catalog = scene_library.parse_library("H0000", self.payload)
        self.assertEqual(
            list(scene_library.effect_names(catalog, "en")), ["Natural · Rainbow", "Life · Movie"]
        )
        self.assertEqual(
            list(scene_library.effect_names(catalog, "fr")), ["Nature · Rainbow", "Vie · Movie"]
        )

    def test_duplicate_names_get_their_code(self):
        catalog = {
            "scenes": [
                {"category": "Natural", "name": "Sea", "code": 1, "param": None},
                {"category": "Natural", "name": "Sea", "code": 2, "param": None},
            ]
        }
        self.assertEqual(
            list(scene_library.effect_names(catalog, "en")), ["Natural · Sea", "Natural · Sea (2)"]
        )

    def test_effect_names_only_use_regular_spaces(self):
        scene = {"category": "Universe", "name": "Milky\u00a0Way ", "code": 7, "type": 0}
        self.assertEqual(
            list(scene_library.effect_names({"scenes": [scene]}, "en")), ["Universe · Milky Way"]
        )

    def test_match_effect_accepts_any_kind_of_space(self):
        effects = ["none", "Universe · Milky Way"]
        for effect in ("Universe · Milky Way", "Universe · Milky\u00a0Way"):
            self.assertEqual(scene_library.match_effect(effect, effects), "Universe · Milky Way")

    def test_match_effect_keeps_a_listed_name_untouched(self):
        effect = "Milky\u00a0Way"
        self.assertEqual(scene_library.match_effect(effect, [effect]), effect)

    def test_match_effect_refuses_unknown_names(self):
        self.assertIsNone(scene_library.match_effect("Nope", ["none"]))
        self.assertIsNone(scene_library.match_effect("Nope", None))
        self.assertIsNone(scene_library.match_effect(None, ["none"]))

    def test_bundled_catalog_is_valid(self):
        import json

        bundled = json.loads(
            (MODULE.parent / "catalogs" / "H6076.json").read_text(encoding="utf-8")
        )
        self.assertEqual(bundled["sku"], "H6076")
        self.assertEqual(len(bundled["scenes"]), 108)
        self.assertEqual(bundled["version"], scene_library.CATALOG_VERSION)
        self.assertTrue(all("type" in scene for scene in bundled["scenes"]))
        self.assertIn("Natural · Rainbow", scene_library.effect_names(bundled, "en"))


if __name__ == "__main__":
    unittest.main()
