import unittest

from fourier_drawing import glyph_videos
from fourier_drawing.config import GlyphVideoOptions


class FillAnimationTests(unittest.TestCase):
    def test_default_uses_the_development_profile(self):
        for phase in (0.0, 0.21, 0.67, 1.0):
            with self.subTest(phase=phase):
                self.assertEqual(glyph_videos.fill_state(phase)[1:], glyph_videos.development_state(phase)[1:])

    def test_step_effect_holds_between_steps_and_reaches_the_final_fill(self):
        state = glyph_videos.fill_state
        self.assertEqual(state(0.06, "steps")[1], 0)
        self.assertEqual(state(0.26, "steps")[1:], state(0.49, "steps")[1:])
        self.assertGreater(state(0.5, "steps")[1], state(0.49, "steps")[1])
        _, opacity, brightness = state(1.0, "steps")
        self.assertAlmostEqual(opacity * brightness, 0.95)

    def test_pulse_strength_changes_the_fill_and_preserves_a_matching_loop_seam(self):
        state = glyph_videos.fill_state
        _, opacity, brightness = state(0.25, "pulse", 0, display=True)
        self.assertAlmostEqual(opacity * brightness, 0.95)
        self.assertLess(state(0.25, "pulse", 40, display=True)[2], brightness)
        self.assertLess(state(0.25, "pulse", 100, display=True)[2], state(0.25, "pulse", 40, display=True)[2])
        self.assertEqual(state(0.0, "pulse", display=True), state(1.0, "pulse", display=True))

    def test_steps_also_change_the_display_fill_without_changing_contour_motion(self):
        state = glyph_videos.fill_state
        start = state(0.20, "steps", display=True)
        end = state(0.23, "steps", display=True)
        self.assertEqual(start[2], end[2])
        self.assertNotEqual(start[2], state(0.20, "fade", display=True)[2])
        self.assertEqual(start[0], state(0.20, "fade", display=True)[0])
        self.assertEqual(state(0, "steps", display=True), state(1, "steps", display=True))

    def test_unknown_effect_and_out_of_range_strength_are_rejected(self):
        for options in (GlyphVideoOptions(fill_effect="unknown"), GlyphVideoOptions(fill_strength=101)):
            with self.subTest(options=options), self.assertRaises(ValueError):
                options.validate()
