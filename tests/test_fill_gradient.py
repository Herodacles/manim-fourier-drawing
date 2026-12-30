import unittest

from manim import ManimColor, Rectangle, VGroup, VMobject
import numpy as np

from fourier_drawing.config import GlyphVideoOptions

from fourier_drawing.glyph_fill import GlyphFill, color_progress


class FillGradientTests(unittest.TestCase):
    def test_linear_fill_uses_one_gradient_for_every_letter(self):
        glyph = VGroup(Rectangle(width=1, height=2).shift([-2, 0, 0]), Rectangle(width=1, height=2).shift([2, 0, 0]))
        options = GlyphVideoOptions(gradient_mode="linear", gradient_color="#0000ff")
        fill = GlyphFill(glyph, ManimColor("#ff0000"), options)
        fill.apply(0.0, 0.6, 1.0)
        for path in fill.shape.family_members_with_points():
            np.testing.assert_allclose(path.get_gradient_start_and_end_points(), [[-2.5, 0, 0], [2.5, 0, 0]])
            np.testing.assert_allclose(path.get_fill_rgbas(), [[1, 0, 0, 0.6], [0, 0, 1, 0.6]])

    def test_direction_reverses_the_axis_and_strength_blends_the_target(self):
        options = GlyphVideoOptions(
            gradient_mode="linear", gradient_color="#0000ff", gradient_strength=50, gradient_direction="down",
        )
        fill = GlyphFill(Rectangle(width=3, height=2), ManimColor("#ff0000"), options)
        fill.apply(0.0, 1.0, 1.0)
        path, = fill.shape.family_members_with_points()
        np.testing.assert_allclose(path.get_gradient_start_and_end_points(), [[0, 1, 0], [0, -1, 0]], atol=1e-8)
        np.testing.assert_allclose(path.get_fill_rgbas()[1], [0.5, 0, 0.5, 1])

    def test_curved_outline_reaches_target_at_visible_extent(self):
        arch = VMobject().set_points(np.array([[0, -1, 0], [4, -1, 0], [4, 1, 0], [0, 1, 0]], dtype=float))
        fill = GlyphFill(arch, ManimColor("#ff0000"), GlyphVideoOptions(gradient_mode="linear"))
        path, = fill.shape.family_members_with_points()
        np.testing.assert_allclose(path.get_gradient_start_and_end_points(), [[0, 0, 0], [3, 0, 0]])

    def test_animated_target_matches_both_ends_of_the_display_loop(self):
        self.assertEqual(color_progress(0, "smooth"), 0)
        self.assertEqual(color_progress(1, "smooth"), 1)
        for phase in (0, 0.5, 1):
            self.assertEqual(color_progress(phase, "smooth", display=True), 1)
        for phase in (0.25, 0.75):
            self.assertEqual(color_progress(phase, "smooth", display=True), 0)
        self.assertAlmostEqual(color_progress(0.25, "uniform"), 0.25)
        self.assertAlmostEqual(color_progress(0.25, "smooth"), 0.15625)

    def test_activation_validates_target_color_strength_and_relevant_option(self):
        for arguments in (
            {"gradient_mode": "unknown"},
            {"gradient_mode": "linear", "gradient_color": "red"},
            {"gradient_mode": "linear", "gradient_strength": -1},
            {"gradient_mode": "linear", "gradient_direction": "missing"},
            {"gradient_mode": "animated", "gradient_curve": "missing"},
        ):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                GlyphVideoOptions(**arguments).validate()
