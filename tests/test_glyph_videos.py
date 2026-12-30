from pathlib import Path
import tempfile
import unittest

import av
from manim import VGroup, VMobject, tempconfig
import numpy as np

from fourier_drawing.config import FourierDrawingConfig, GlyphVideoOptions, TextSource
from fourier_drawing import glyph_videos
from fourier_drawing.glyph_videos import (
    GlyphDevelopmentScene, development_state, display_state, pearl_positions, prepare_glyph,
)
from fourier_drawing.preview import next_output_pair, next_output_set


class GlyphVideoTests(unittest.TestCase):
    def test_fill_brightens_in_proportion_to_the_traced_length(self):
        for phase, brightness in ((0, 0), (0.25, 0.2375), (0.5, 0.475), (1.0, 0.95)):
            with self.subTest(phase=phase):
                position, opacity, color = development_state(phase)
                self.assertEqual(position, phase)
                self.assertAlmostEqual(opacity * color, brightness)

    def test_half_the_stroke_is_half_its_distance_with_unequal_segments(self):
        path = VMobject().set_points_as_corners([[0, 0, 0], [1, 0, 0], [1, 3, 0]])
        outlines = glyph_videos._outlines_by_length([glyph_videos.Outline(0, 1, path)])
        stroke = VMobject()
        glyph_videos._span(VGroup(stroke), outlines, 0, 0.5)
        np.testing.assert_allclose(stroke.get_end(), [1, 1, 0])

    def test_first_rendered_frame_has_a_partial_outline_and_fill_starts_at_closure(self):
        with tempfile.TemporaryDirectory() as temporary, tempconfig({
            "media_dir": temporary, "pixel_width": 96, "pixel_height": 96, "frame_rate": 20,
            "renderer": "cairo", "write_to_movie": True, "disable_caching": True,
            "verbosity": "ERROR", "progress_bar": "none", "output_file": "outline-test",
        }):
            scene = GlyphDevelopmentScene()
            scene.drawing_config = FourierDrawingConfig(
                source=TextSource(text="H"), order=36, samples=384, draw_duration=0.65,
            )
            scene.glyph_options = GlyphVideoOptions(fill_color="#ff0000", glow_strength=0)
            scene.render()
            with av.open(str(scene.renderer.file_writer.movie_file_path)) as movie:
                frames = [frame.to_ndarray(format="rgb24") for frame in movie.decode(video=0)]

        def lit_pixels(frame):
            return np.count_nonzero(frame.max(axis=-1) > 18)

        self.assertEqual(len(frames), 27)
        self.assertGreater(lit_pixels(frames[0]), 0)
        self.assertLess(lit_pixels(frames[0]), lit_pixels(frames[5]))
        self.assertLess(lit_pixels(frames[5]), lit_pixels(frames[13]))

        filled = frames[-1][..., 0] > 170
        inside = filled.copy()
        for axis in (0, 1):
            for offset in (-3, 3):
                inside &= np.roll(filled, offset, axis=axis)
        self.assertTrue(inside.any())

        def center(frame):
            return float(frame[..., 0][inside].mean())

        self.assertLess(center(frames[12]), 8)
        self.assertLess(center(frames[13]), 8)
        self.assertGreater(center(frames[14]), 10)
        self.assertGreater(center(frames[-1]), 150)

    def test_highlight_beads_are_spaced_evenly_and_wrap(self):
        self.assertEqual(pearl_positions(0.75, 4), (0.75, 0.0, 0.25, 0.5))
        self.assertEqual(pearl_positions(0.5, 0), ())

    def test_render_options_accept_even_dimensions_and_reject_invalid_values(self):
        GlyphVideoOptions(width=320, height=240, fill_color="#3388CC", beads=5).validate()
        for options in (GlyphVideoOptions(width=255), GlyphVideoOptions(beads=33),
                        GlyphVideoOptions(glow_strength=-1), GlyphVideoOptions(fill_color="red")):
            with self.subTest(options=options), self.assertRaises(ValueError):
                options.validate()

    def test_display_repeats_contour_three_times_and_brightness_twice(self):
        self.assertEqual(display_state(0), display_state(1))
        for index in range(3):
            trace, _ = display_state((index + 0.5) / 3)
            self.assertAlmostEqual(trace, 0.5)
        self.assertAlmostEqual(display_state(0)[1], display_state(0.5)[1])
        self.assertLess(display_state(0.25)[1], display_state(0)[1])
        self.assertAlmostEqual(display_state(0.25)[1], display_state(0.75)[1])

    def test_glyph_holes_stay_on_separate_contours(self):
        config = FourierDrawingConfig(source=TextSource(text="B"), order=18, samples=128)
        with tempfile.TemporaryDirectory() as temporary, tempconfig({"media_dir": temporary}):
            glyph, outlines = prepare_glyph(config, frame_size=8.0)
        self.assertEqual(len(outlines), 3)
        self.assertAlmostEqual(float(glyph.get_center()[0]), 0.0)
        self.assertAlmostEqual(float(glyph.get_center()[1]), 0.0)
        self.assertTrue(all(outline.upper > outline.lower for outline in outlines))
        self.assertAlmostEqual(outlines[-1].upper, 1.0)
        for outline in outlines:
            frequency, real, imaginary = np.array(outline.fourier_components).T
            self.assertEqual(frequency[0], 0)
            self.assertEqual(len(frequency), 2 * config.order + 1)
            anchors = outline.path.get_start_anchors()
            phases = np.arange(len(anchors)) / len(anchors)
            reconstructed = np.exp(2j * np.pi * np.outer(phases, frequency)) @ (real + 1j * imaginary)
            np.testing.assert_allclose(reconstructed, anchors[:, 0] + 1j * anchors[:, 1], atol=1e-12)

    def test_both_filenames_share_the_same_run_number(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            self.assertEqual(next_output_pair(directory, "H"), ("h1", "h2"))
            (directory / "h1.mp4").write_bytes(b"first")
            (directory / "h2-04.mp4").write_bytes(b"previous")
            self.assertEqual(next_output_pair(directory, "H"), ("h1-05", "h2-05"))
            self.assertEqual(next_output_pair(directory, "B"), ("b1", "b2"))
            self.assertEqual(next_output_set(directory, "H"), ("h1-05", "h2-05", "h3-05"))
            self.assertEqual(next_output_set(directory, "E"), ("e1", "e2", "e3"))


if __name__ == "__main__":
    unittest.main()
