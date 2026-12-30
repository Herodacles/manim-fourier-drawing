from dataclasses import replace
import gzip
import json
from pathlib import Path
import tempfile
import unittest

from fourier_drawing import live_glyph


def cubic_polygon(vertices):
    controls = []
    for start, end in zip(vertices, vertices[1:]):
        controls.extend((start, start, end, end))
    return controls


_OUTER = [(-3, -2), (3, -2), (3, 2), (-3, 2), (-3, -2)]
_HOLE = [(-1, -1), (-1, 1), (1, 1), (1, -1), (-1, -1)]
_SIZE = (80, 80)


class LiveGlyphTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = live_glyph.sidecar_path(Path(directory.name) / "b1-02.mp4")
        self.data = {
            "version": 1,
            "pixel_size": _SIZE,
            "view_size": (10, 8),
            "fps": 4,
            "outline_frames": 8,
            "draw_frames": 8,
            "stroke_width": 0.2,
            "fill_geometry": [[cubic_polygon(_OUTER), cubic_polygon(_HOLE)]],
            "contours": [_OUTER],
            "style": {"pearl_colors": ["#FF0000", ""], "pearl_color": "#0080FF"},
        }

    def load(self):
        with gzip.open(self.path, "wt", encoding="utf-8") as file:
            json.dump(self.data, file)
        return live_glyph.load_live_glyph(self.path)

    def test_fill_preserves_the_hole_and_can_be_hidden(self):
        glyph = self.load()
        style = replace(glyph.style, show_outline=False, show_pearls=False, fill_color="#FF0000")
        picture = glyph.image(1, 0, _SIZE, style)
        self.assertEqual(picture.mode, "RGBA")
        self.assertEqual(picture.getpixel((40, 40)), (0, 0, 0, 0))
        self.assertGreater(picture.getpixel((55, 40))[0], 200)
        hidden = glyph.image(1, 0, _SIZE, replace(style, show_fill=False))
        self.assertIsNone(hidden.getbbox())

    def test_background_color_is_composited_beneath_the_glyph(self):
        self.data["style"].update(
            show_background=True, background_color="#FF8040", background_opacity=50,
            fill_color="#0000FF", show_outline=False, show_pearls=False,
        )
        glyph = self.load()
        style = glyph.style
        picture = glyph.image(1, 0, _SIZE, style)
        red, green, blue, alpha = picture.getpixel((40, 40))
        self.assertEqual((red, alpha), (255, 128))
        self.assertAlmostEqual(green, 128, delta=1)
        self.assertAlmostEqual(blue, 64, delta=1)
        self.assertEqual(picture.getpixel((0, 0)), (red, green, blue, alpha))
        foreground = picture.getpixel((55, 40))
        self.assertGreater(foreground[2], foreground[0])
        self.assertGreater(foreground[3], alpha)

    def test_hidden_or_zero_opacity_background_does_not_change_any_phase(self):
        glyph = self.load()
        transparent = replace(glyph.style, show_fill=False, show_outline=False, show_pearls=False)
        opaque = replace(transparent, show_background=True, background_color="#0080FF")
        for part, elapsed in ((0, 0), (1, 0), (2, 0)):
            with self.subTest(part=part):
                self.assertEqual(glyph.image(part, elapsed, _SIZE, opaque).getpixel((0, 0)), (0, 128, 255, 255))
                for style in (transparent, replace(opaque, background_opacity=0), replace(opaque, show_background=False)):
                    self.assertIsNone(glyph.image(part, elapsed, _SIZE, style).getbbox())

    def test_gradient_spans_all_members(self):
        left = [(-4, -2), (-2, -2), (-2, 2), (-4, 2), (-4, -2)]
        right = [(2, -2), (4, -2), (4, 2), (2, 2), (2, -2)]
        self.data["fill_geometry"] = [[cubic_polygon(left)], [cubic_polygon(right)]]
        glyph = self.load()
        style = replace(glyph.style, gradient_mode="linear", gradient_color="#0000FF",
                        fill_color="#FF0000", show_outline=False, show_pearls=False)
        picture = glyph.image(1, 0, _SIZE, style)
        self.assertGreater(picture.getpixel((16, 40))[0], 195)
        self.assertGreater(picture.getpixel((64, 40))[2], 195)

    def test_partial_outline_uses_length_and_decay_reverses_the_build(self):
        glyph = self.load()
        style = replace(glyph.style, show_fill=False, show_pearls=False, outline_color="#00FF00")
        picture = glyph.image(0, 0.5, _SIZE, style)
        self.assertGreater(picture.getpixel((64, 56))[3], 100)
        self.assertEqual(picture.getpixel((64, 47)), (0, 0, 0, 0))
        self.assertEqual(picture.tobytes(), glyph.image(2, 3.5, _SIZE, style).tobytes())

    def test_pearls_follow_equal_distances_with_individual_and_shared_colors(self):
        glyph = self.load()
        style = replace(glyph.style, show_fill=False, show_outline=False, pearl_count=2, pearl_laps=1)
        self.assertEqual(glyph.style.pearl_colors, ("#FF0000", ""))
        self.assertIsNone(glyph.image(0, 1.5, _SIZE, style).getbbox())
        picture = glyph.image(1, 0.5, _SIZE, style)
        self.assertGreater(picture.getpixel((56, 60))[0], 200)
        self.assertGreater(picture.getpixel((56, 60))[3], 200)
        self.assertGreater(picture.getpixel((24, 20))[2], 200)
        self.assertGreater(picture.getpixel((24, 20))[3], 200)
        self.assertEqual(picture.getpixel((16, 60)), (0, 0, 0, 0))

    def test_all_phases_share_full_boundary_and_loop_frames(self):
        glyph = self.load()
        style = replace(glyph.style, fill_effect="steps", gradient_mode="animated", pearl_count=2, pearl_laps=7)
        reference = glyph.image(1, 0, _SIZE, style)
        for part, elapsed in ((0, 4), (1, 2), (2, 0)):
            with self.subTest(part=part, elapsed=elapsed):
                self.assertEqual(reference.tobytes(), glyph.image(part, elapsed, _SIZE, style).tobytes())

    def test_intro_layers_are_independent_and_end_at_h1_start(self):
        glyph = self.load()
        hidden = replace(glyph.style, show_outline=False, show_h0_trace=False,
                         show_h0_pointer=False, show_h0_fourier=False)
        midpoint = glyph.intro_duration / 2
        self.assertGreater(glyph.intro_duration, glyph.draw_frames / glyph.fps)
        self.assertIsNone(glyph.image(3, midpoint, _SIZE, hidden).getbbox())
        for field in ("show_h0_trace", "show_h0_pointer", "show_h0_fourier"):
            with self.subTest(field=field):
                style = replace(hidden, **{field: True})
                self.assertIsNotNone(glyph.image(3, midpoint, _SIZE, style).getbbox())

        for style in (glyph.style, replace(glyph.style, show_fourier=True)):
            self.assertEqual(
                glyph.image(3, glyph.intro_duration, _SIZE, style).tobytes(),
                glyph.image(0, 0, _SIZE, style).tobytes(),
            )

    def test_independent_text_groups_trace_both_letters_in_h0_and_h1(self):
        left = [(-4, -2), (-2, -2), (-2, 2), (-4, 2), (-4, -2)]
        right = [(2, -2), (4, -2), (4, 2), (2, 2), (2, -2)]
        self.data["contours"] = [left, right]
        self.data["fill_geometry"] = [[cubic_polygon(left)], [cubic_polygon(right)]]
        single = self.load()
        self.data["contour_groups"] = [1, 1]
        parallel = self.load()
        style = replace(single.style, show_h0_fourier=False, show_h0_pointer=False)
        for part, time in ((3, 1.25), (0, 0.4)):
            with self.subTest(part=part):
                def right_alpha(glyph):
                    return glyph.image(part, time, _SIZE, style).crop((45, 0, 80, 80)).getchannel("A")
                self.assertIsNone(right_alpha(single).getbbox())
                self.assertIsNotNone(right_alpha(parallel).getbbox())

    def test_fourier_circle_colors_are_independent_within_a_phase(self):
        self.data["fourier_contours"] = [[[0, 0, 0], [1, 2, 0], [-1, 0.6, 0]]]
        self.data["style"].update({
            "show_fill": False, "show_outline": False, "show_pearls": False,
            "fourier_phases": [
                {"visible": True, "count": 2, "color": "#00FF00", "opacity": 100,
                 "circle_colors": ["#FF0000", "#0000FF"]},
                *[{"visible": False, "count": 2, "color": "#00FF00", "opacity": 100}] * 3,
            ],
        })
        glyph = self.load()
        self.assertEqual(glyph.style.fourier_phase(0).circle_colors, ("#FF0000", "#0000FF"))
        self.assertEqual(glyph.style.fourier_phase(1).circle_colors, ())
        pixels = list(glyph.image(0, 0, _SIZE, glyph.style).getdata())
        self.assertTrue(any(red > 220 and blue < 60 and alpha > 80 for red, _, blue, alpha in pixels))
        self.assertTrue(any(blue > 220 and red < 60 and alpha > 80 for red, _, blue, alpha in pixels))

    def test_explicit_coefficients_control_the_visible_circles(self):
        self.data["fourier_contours"] = [[[0, 0, 0], [1, 2, 0], [-1, 0.6, 0]]]
        glyph = self.load()
        style = replace(glyph.style, show_outline=False, show_fourier=True, fourier_count=1)
        first = glyph.image(0, 0.5, _SIZE, style)
        both = glyph.image(0, 0.5, _SIZE, replace(style, fourier_count=2))
        colored = glyph.image(0, 0.5, _SIZE, replace(style, fourier_color="#FF0000"))
        self.assertIsNotNone(first.getbbox())
        self.assertNotEqual(first.tobytes(), both.tobytes())
        self.assertNotEqual(first.tobytes(), colored.tobytes())
        for settings in (dict(fourier_count=0), dict(fourier_opacity=0), dict(show_fourier=False)):
            self.assertIsNone(glyph.image(0, 0.5, _SIZE, replace(style, **settings)).getbbox())

    def test_fourier_style_validates_the_new_fields(self):
        for changes in (dict(fourier_count=-1), dict(fourier_count=129), dict(fourier_opacity=101),
                        dict(fourier_color="blue"), dict(show_h0_fourier="yes"), dict(show_h0_trace=1)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(live_glyph.LiveStyle(), **changes).validate()

    def test_rejects_malformed_optional_intro_geometry(self):
        for value in (None, [[]], [[[1, 0, 0]]], [[[0, 0, 0], [0, 1, 2]]]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.data["fourier_contours"] = value
                self.load()

    def test_malformed_sidecar_reports_value_error(self):
        self.data["contours"] = [[(0, 0), (0, 0)]]
        with self.assertRaises(ValueError):
            self.load()
        self.path.write_bytes(b"\x1f\x8b\x08")
        with self.assertRaises(ValueError):
            live_glyph.load_live_glyph(self.path)
