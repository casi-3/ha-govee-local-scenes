import base64
import importlib.util
import json
from pathlib import Path
import unittest

CATALOG = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "govee_light_local"
    / "catalogs"
    / "H6076.json"
)
MODULE = (
    Path(__file__).resolve().parents[1] / "custom_components" / "govee_light_local" / "segments.py"
)
SCENE_LIBRARY = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "govee_light_local"
    / "scene_library.py"
)
spec = importlib.util.spec_from_file_location("segments", MODULE)
segments = importlib.util.module_from_spec(spec)
spec.loader.exec_module(segments)
scene_spec = importlib.util.spec_from_file_location("scene_library", SCENE_LIBRARY)
scene_library = importlib.util.module_from_spec(scene_spec)
scene_spec.loader.exec_module(scene_library)


def xor(data):
    value = 0
    for byte in data:
        value ^= byte
    return value


class SegmentPacketsTest(unittest.TestCase):
    def test_two_colors_make_two_frames_grouped_by_color(self):
        lines = segments.segment_packets(["#ff0000", "#0000ff", "#ff0000"])
        self.assertEqual(len(lines), 2)
        self.assertEqual(
            lines[0][:19].hex(" "),
            "33 05 15 01 ff 00 00 00 00 00 00 00 05 00 00 00 00 00 00",
        )
        self.assertEqual(lines[1][4:7], bytes([0, 0, 0xFF]))
        self.assertEqual(lines[1][12], 0x02)

    def test_mask_reaches_the_third_byte_past_sixteen_segments(self):
        lines = segments.segment_packets([None] * 17 + ["#ffffff"])
        white = next(line for line in lines if line[4:7] == bytes([0xFF] * 3))
        self.assertEqual(white[12:15], bytes([0x00, 0x00, 0x02]))

    def test_off_segments_are_sent_black(self):
        self.assertEqual(segments.segment_packets([None])[0][4:7], bytes(3))

    def test_dark_segments_are_dimmed_and_lit_ones_restored(self):
        lines = segments.segment_packets(["#ff0000", None, "#000000", "#00ff00"], dim_dark=True)
        self.assertEqual(lines[:-2], segments.segment_packets(["#ff0000", None, None, "#00ff00"]))
        self.assertEqual(lines[-2][:12].hex(), "330515026409000000000000")
        self.assertEqual(lines[-1][:12].hex(), "330515020006000000000000")
        for line in lines:
            self.assertEqual(len(line), 20)
            self.assertEqual(line[19], xor(line[:19]))

    def test_dimming_skips_the_empty_group(self):
        lit = segments.segment_packets(["#ff0000"] * 17, dim_dark=True)
        dark = segments.segment_packets([None] * 17, dim_dark=True)
        self.assertEqual([line[4:8].hex() for line in lit[1:]], ["64ffff01"])
        self.assertEqual([line[4:8].hex() for line in dark[1:]], ["00ffff01"])

    def test_light_all_restores_every_segment(self):
        self.assertEqual(segments.light_all_packets(17)[0][:12].hex(), "3305150264ffff0100000000")

    def test_only_the_h16b0_dims_dark_segments(self):
        self.assertTrue(segments.dims_dark_segments("h16b0"))
        self.assertFalse(segments.dims_dark_segments("H6076"))

    def test_every_frame_is_twenty_bytes_with_xor_checksum(self):
        colors = [f"#{i * 4:02x}{255 - i:02x}10" for i in range(56)]
        for line in segments.segment_packets(colors):
            self.assertEqual(len(line), 20)
            self.assertEqual(line[19], xor(line[:19]))

    def test_more_than_max_segments_is_refused(self):
        with self.assertRaises(ValueError):
            segments.segment_packets(["#ffffff"] * 57)

    def test_bad_color_is_refused(self):
        with self.assertRaises(ValueError):
            segments.parse_color("rouge")


class ResampleTest(unittest.TestCase):
    def test_resample_keeps_proportions(self):
        source = ["#ff0000"] * 6 + ["#0000ff"] * 6
        self.assertEqual(segments.resample(source, 4), ["#ff0000"] * 2 + ["#0000ff"] * 2)
        self.assertEqual(len(segments.resample(["#ff0000"] * 14, 15)), 15)

    def test_resample_stretches_a_single_color(self):
        self.assertEqual(segments.resample(["#ff0000"], 15), ["#ff0000"] * 15)

    def test_resample_of_nothing_is_all_off(self):
        self.assertEqual(segments.resample([], 3), [None, None, None])

    def test_known_model_count(self):
        self.assertEqual(segments.default_count("h61d5"), 14)
        self.assertEqual(segments.default_count("H6076"), 7)
        self.assertEqual(segments.default_count("H6022"), 15)

    def test_reported_count_is_used_for_unknown_models(self):
        self.assertEqual(segments.default_count("H70C4", 10), 10)

    def test_known_model_count_wins_over_reported_count(self):
        self.assertEqual(segments.default_count("H61D5", 10), 14)

    def test_no_valid_reported_count_falls_back_to_default(self):
        self.assertEqual(segments.default_count("H70C4", 0), 15)
        self.assertEqual(segments.default_count("H70C4", 200), segments.MAX_SEGMENTS)

    def test_max_count_is_the_known_count(self):
        self.assertEqual(segments.max_count("H6076"), 7)
        self.assertEqual(segments.max_count("H61D5", 10), 14)

    def test_floor_lamp_3_covers_the_pole_and_both_rings(self):
        self.assertEqual(segments.default_count("H16B0"), 17)
        self.assertEqual(segments.max_count("H16B0"), 17)

    def test_torchiere_keeps_its_three_reported_segments(self):
        self.assertEqual(segments.default_count("H60B1", 3), 3)
        self.assertEqual(segments.max_count("H60B1", 3), 3)

    def test_max_count_is_the_reported_count(self):
        self.assertEqual(segments.max_count("H70C5", 10), 10)

    def test_max_count_is_free_for_unknown_models(self):
        self.assertEqual(segments.max_count("H6022"), segments.MAX_SEGMENTS)
        self.assertEqual(segments.max_count("H70C4", 200), segments.MAX_SEGMENTS)


class LedSceneTest(unittest.TestCase):
    def test_rgbic_code_selects_first_type_two_scene_from_catalog(self):
        catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
        self.assertEqual(segments.rgbic_code(catalog["scenes"]), 2143)
        self.assertIsNone(
            segments.rgbic_code(
                [
                    {"code": 1, "type": 0, "param": None},
                    {"code": 2, "type": 5, "param": "AAAA"},
                    {"code": 3, "type": 2, "param": None},
                ]
            )
        )

    def test_led_scene_encodes_minimal_static_rgbic_payload(self):
        scene = segments.led_scene(12322, ["#00ffff", "#ffff00", "#ff00ff"], name="CMY")
        self.assertEqual(scene["code"], 12322)
        self.assertEqual(scene["type"], 2)
        self.assertEqual(scene["name"], "CMY")
        self.assertEqual(scene["param"], "ASAAAAABAgH//wAAAAABAAADAP////8A/wD/AAAAAAAAAA==")
        raw = base64.b64decode(scene["param"])
        self.assertEqual(raw[0], 1)
        self.assertEqual(raw[1], 32)
        self.assertEqual(raw[-7:], bytes(7))

    def test_led_scene_off_and_limits(self):
        raw = base64.b64decode(segments.led_scene(2143, [None])["param"])
        self.assertEqual(raw[18:21], bytes(3))
        self.assertEqual(
            len(base64.b64decode(segments.led_scene(2143, ["#ff0000"] * 56)["param"])), 193
        )
        with self.assertRaises(ValueError):
            segments.led_scene(2143, [])
        with self.assertRaises(ValueError):
            segments.led_scene(2143, ["#ff0000"] * 57)

    def test_rgbic_code_skips_other_types_zero_code_and_empty_input(self):
        self.assertIsNone(segments.rgbic_code([]))
        self.assertIsNone(
            segments.rgbic_code(
                [
                    {"code": 10, "type": 1, "param": "AAAA"},
                    {"code": 20, "type": 3, "param": "AAAA"},
                    {"code": 30, "type": 6, "param": "AAAA"},
                    {"code": 0, "type": 2, "param": "AAAA"},
                ]
            )
        )

    def test_led_scene_default_name_and_bad_color(self):
        scene = segments.led_scene(2143, ["#ff0000"])
        self.assertEqual(scene["name"], "LED pattern")
        with self.assertRaises(ValueError):
            segments.led_scene(2143, ["rouge"])

    def test_led_scene_covers_a_long_string_in_two_halves(self):
        colors = ["#ff0000", "#00ff00", "#0000ff", "#ffffff"]
        raw = base64.b64decode(segments.led_scene(12322, colors, sku="h70c5")["param"])
        size = raw[1]
        first, second = raw[2 : 2 + size], raw[3 + size :]
        self.assertEqual(raw[0], 2)
        self.assertEqual(raw[2 + size], size)
        self.assertEqual(len(second), size)
        self.assertEqual((first[0], second[0]), (0x50, 0x55))
        self.assertEqual(first[1:16], second[1:16])
        self.assertEqual(first[16:28].hex(), "ff000000ff000000ffffffff")
        self.assertEqual(second[16:28].hex(), "0000ffffffffff000000ff00")

    def test_led_scene_halves_continue_the_pattern_at_every_length(self):
        for count in range(1, 57):
            colors = [f"#0000{index + 1:02x}" for index in range(count)]
            raw = base64.b64decode(segments.led_scene(12322, colors, sku="H70C5")["param"])
            size = raw[1]
            shown = []
            for record in (raw[2 : 2 + size], raw[3 + size :]):
                blues = record[18 : 16 + 3 * count : 3]
                shown.extend(blues[led % count] for led in range(150))
            self.assertEqual(shown, [led % count + 1 for led in range(300)])

    def test_led_scene_keeps_one_layer_on_other_models(self):
        colors = ["#ff0000", "#00ff00"]
        for sku in ("", "H70C4", "H6076"):
            self.assertEqual(
                segments.led_scene(12322, colors, sku=sku), segments.led_scene(12322, colors)
            )

    def test_led_scene_produces_valid_scene_packets(self):
        for colors, sku in (
            (["#00ffff", "#ffff00", "#ff00ff"], ""),
            (["#ff0000"] * 56, ""),
            (["#ff0000"] * 56, "H70C5"),
        ):
            scene = segments.led_scene(12322, colors, sku=sku)
            lines = scene_library.scene_packets(scene["code"], scene["param"], scene["type"])
            self.assertGreaterEqual(len(lines), 2)
            for line in lines:
                self.assertEqual(len(line), 20)
                self.assertEqual(line[19], xor(line[:19]))
            self.assertEqual(lines[0][:5], bytes([0xA3, 0x00, 0x01, len(lines) - 1, 0x02]))
            self.assertEqual(lines[-1][:5], bytes([0x33, 0x05, 0x04, 12322 & 0xFF, 12322 >> 8]))


if __name__ == "__main__":
    unittest.main()
