"""Color fills for the Fourier lettering scenes."""

import math

from manim import BLACK, ManimColor, VGroup, VMobject, interpolate_color
import numpy as np

from .config import GRADIENT_DIRECTIONS


def color_progress(phase, curve, *, display=False):
    progress = min(1.0, max(0.0, phase))
    if display:
        progress = abs(2 * ((2 * progress) % 1.0) - 1)
    if curve == "smooth":
        progress = progress * progress * (3 - 2 * progress)
    return progress


class _GradientPath(VMobject):
    def __init__(self, path, endpoints):
        super().__init__(stroke_width=0)
        self.set_points(path.points.copy())
        self.endpoints = endpoints

    def get_gradient_start_and_end_points(self):
        return self.endpoints


def _linear_glyph(glyph, angle):
    paths = glyph.family_members_with_points()
    curves = np.array([curve for path in paths for curve in path.get_cubic_bezier_tuples()])
    center = (curves.min(axis=(0, 1)) + curves.max(axis=(0, 1))) / 2
    radians = math.radians(angle)
    direction = np.array([math.cos(radians), math.sin(radians), 0])
    projected = (curves - center) @ direction
    bounds = _curve_extents(projected)
    endpoints = center + np.array(bounds)[:, None] * direction
    return VGroup(*(_GradientPath(path, endpoints) for path in paths))


def _curve_extents(projected):
    anchors = projected[:, (0, 3)]
    lower, upper = anchors.min(), anchors.max()
    # Only curves with handles beyond these bounds can extend the visible gradient.
    for p0, p1, p2, p3 in projected:
        if lower <= min(p1, p2) and max(p1, p2) <= upper:
            continue
        cubic = p3 - 3 * p2 + 3 * p1 - p0
        quadratic = 3 * (p2 - 2 * p1 + p0)
        linear = 3 * (p1 - p0)
        for root in np.roots((3 * cubic, 2 * quadratic, linear)):
            if np.isreal(root) and 0 < root.real < 1:
                t = root.real
                position = ((cubic * t + quadratic) * t + linear) * t + p0
                lower, upper = min(lower, position), max(upper, position)
    return lower, upper


class GlyphFill:
    def __init__(self, glyph, start, options):
        self.start = start
        self.shape = glyph
        self.mode = options.gradient_mode if options.gradient_strength else "solid"
        self.curve = options.gradient_curve
        if self.mode != "solid":
            self.end = interpolate_color(start, ManimColor(options.gradient_color), options.gradient_strength / 100)
        if self.mode == "linear":
            _, angle = GRADIENT_DIRECTIONS[options.gradient_direction]
            self.shape = _linear_glyph(glyph, angle)
        self.shape.set_stroke(opacity=0)

    def apply(self, phase, opacity, brightness, *, display=False):
        color = self.start
        if self.mode == "animated":
            mix = color_progress(phase, self.curve, display=display)
            color = interpolate_color(self.start, self.end, mix)
        lit = interpolate_color(BLACK, color, brightness)
        if self.mode == "linear":
            lit = [lit, interpolate_color(BLACK, self.end, brightness)]
        self.shape.set_fill(lit, opacity=opacity)
