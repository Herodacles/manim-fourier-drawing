"""Square Fourier lettering animation and its display loop."""

from dataclasses import dataclass, replace
import math
import os

import numpy as np
from manim import ManimColor, Scene, ValueTracker, VGroup, VMobject, config as manim_config, linear

from .config import FourierDrawingConfig, GlyphVideoOptions
from .fourier import TAU, close_polyline, compute_fourier_components, resample_polyline
from .glyph_fill import GlyphFill
from .live_export import LIVE_GEOMETRY_ENV, glyph_outline_groups, write_live_geometry
from .sources import build_source_mobject


_FILL_OPACITY = 0.98
_FILL_PEAK = 0.95 / _FILL_OPACITY


def development_state(phase):
    progress = min(1.0, max(0.0, phase))
    return progress, _FILL_OPACITY * progress, _FILL_PEAK


def display_state(phase):
    cycle = phase % 1.0
    return (3 * cycle) % 1.0, _FILL_PEAK - 0.04 * (1 - math.cos(2 * TAU * cycle))


def fill_state(phase, effect="fade", strength=100, *, display=False):
    weight = strength / 100
    if display:
        progress, brightness = display_state(phase)
        opacity = _FILL_OPACITY
        if effect == "pulse":
            brightness -= 0.16 * (1 - math.cos(2 * TAU * (phase % 1.0)))
        elif effect == "steps":
            level = (1 + math.cos(2 * TAU * (phase % 1.0))) / 2
            brightness = _FILL_PEAK - 0.08 * (1 - math.floor(3 * level) / 3)
    else:
        progress = min(1.0, max(0.0, phase))
        fill_progress = math.floor(progress * 4) / 4 if effect == "steps" else progress
        _, opacity, brightness = development_state(fill_progress)
        if effect == "pulse":
            brightness -= 0.22 * math.sin(TAU * progress) ** 2
    return progress, (1 - weight) * _FILL_OPACITY + weight * opacity, (1 - weight) * _FILL_PEAK + weight * brightness


def pearl_positions(position, count):
    return tuple((position + index / count) % 1.0 for index in range(count))


def _xyz(values):
    values = np.asarray(values)
    return np.stack((values.real, values.imag, np.zeros_like(values.real)), axis=-1)


@dataclass(frozen=True)
class Outline:
    lower: float
    upper: float
    path: VMobject
    distance_map: tuple[np.ndarray, np.ndarray] | None = None
    member_index: int = 0
    source_winding: int = 0
    fourier_components: tuple[tuple[int, float, float], ...] = ()

    def path_proportion(self, progress: float) -> float:
        if self.distance_map is None:
            return progress
        distances, curve_positions = self.distance_map
        return float(np.interp(progress, distances, curve_positions))



def _polylines(glyph):
    t = np.linspace(0.0, 1.0, 13, endpoint=False)
    weights = np.array([(1 - t)**3, 3 * t * (1 - t)**2, 3 * t**2 * (1 - t), t**3]).T
    for member_index, member in enumerate(glyph.family_members_with_points()):
        for path in member.get_subpaths():
            if len(path) < 4:
                continue
            controls = path[:, :2].reshape(-1, 4, 2)
            points = (weights @ controls).reshape(-1, 2)
            polyline = close_polyline(np.vstack((points, controls[-1, -1])))
            length = float(np.linalg.norm(np.diff(polyline, axis=0), axis=-1).sum())
            if length > 1e-8:
                yield polyline, length, member_index


def _winding(vertices):
    x, y = vertices[:, :2].T
    return int(np.sign(x[:-1] @ y[1:] - y[:-1] @ x[1:]))


def prepare_glyph(settings, *, frame_size, frame_width=None, separate_characters=False):
    settings.validate()
    glyph = build_source_mobject(
        settings.source, height=min(settings.source_height, frame_size * 0.72),
        separate_characters=separate_characters,
    )
    max_width = (frame_size if frame_width is None else frame_width) * 0.78
    if glyph.width > max_width:
        glyph.scale_to_fit_width(max_width)
    glyph.center()
    outlines = list(_polylines(glyph))
    if not outlines:
        raise ValueError("The source has no drawable glyph outline.")
    lengths = [length for _, length, _ in outlines]
    limits = np.r_[0.0, np.cumsum(lengths) / sum(lengths)]
    positions = np.linspace(0.0, 1.0, max(320, min(1024, 4 * settings.order)) + 1)
    prepared = []
    for index, (polyline, _, member_index) in enumerate(outlines):
        samples = resample_polyline(polyline, max(settings.samples, 2 * settings.order + 1), center=False)
        center = complex(samples.mean())
        parts = compute_fourier_components(samples, settings.order, sort_by_amplitude=True)
        frequencies = np.array([part.frequency for part in parts])
        coefficients = np.array([part.coefficient for part in parts])
        vertices = center + np.exp(1j * TAU * np.outer(positions, frequencies)) @ coefficients
        vertices[-1] = vertices[0]
        curve = VMobject().set_points_as_corners(_xyz(vertices))
        prepared.append(Outline(
            limits[index], limits[index + 1], curve,
            member_index=member_index, source_winding=_winding(polyline),
            fourier_components=(
                (0, center.real, center.imag),
                *((part.frequency, part.coefficient.real, part.coefficient.imag) for part in parts),
            ),
        ))
    return glyph, prepared


def _fourier_fill(outlines):
    members = {}
    for outline in outlines:
        path = outline.path
        member = members.get(outline.member_index)
        if member is None:
            member = members[outline.member_index] = VMobject()
        points = path.points
        # Retain the source winding so interior subpaths still cut holes in the fill.
        vertices = np.vstack((path.get_start_anchors(), path.get_end()))
        if outline.source_winding * _winding(vertices) < 0:
            points = points[::-1]
        member.append_points(points)
    return VGroup(*members.values())


def _strokes(outlines, color, width, opacity=1.0):
    return VGroup(*(VMobject(stroke_color=color, stroke_width=width, stroke_opacity=opacity)
                    for _ in outlines))


def _outlines_by_length(outlines):
    measured = []
    for outline in outlines:
        # The reconstructed paths have straight Bézier segments.
        path = outline.path
        lengths = np.linalg.norm(path.get_end_anchors() - path.get_start_anchors(), axis=1)
        cumulative = np.r_[0.0, np.cumsum(lengths)]
        if cumulative[-1] > 0:
            measured.append((outline, cumulative))
    if not measured:
        return outlines
    limits = np.r_[0.0, np.cumsum([distances[-1] for _, distances in measured])]
    limits /= limits[-1]
    return [
        replace(
            outline, lower=limits[index], upper=limits[index + 1],
            distance_map=(distances / distances[-1], np.linspace(0.0, 1.0, len(distances))),
        )
        for index, (outline, distances) in enumerate(measured)
    ]


def _span(strokes, outlines, start, end):
    for stroke, outline in zip(strokes, outlines, strict=True):
        low, high = max(start, outline.lower), min(end, outline.upper)
        if high <= low:
            stroke.clear_points()
        else:
            interval = outline.upper - outline.lower
            stroke.pointwise_become_partial(
                outline.path,
                outline.path_proportion((low - outline.lower) / interval),
                outline.path_proportion((high - outline.lower) / interval),
            )


def _frame_duration(seconds, fps):
    return max(2, round(seconds * fps)) / fps


class GlyphScene(Scene):
    drawing_config = FourierDrawingConfig()
    glyph_options = GlyphVideoOptions()

    def setup(self):
        self.camera.frame_height = manim_config.frame_height
        self.camera.frame_width = self.camera.frame_height * self.camera.pixel_width / self.camera.pixel_height

    def glyph_geometry(self):
        return prepare_glyph(
            self.drawing_config, frame_size=self.camera.frame_height, frame_width=self.camera.frame_width,
            separate_characters=self.glyph_options.text_fourier_mode == "per-glyph",
        )


class GlyphDevelopmentScene(GlyphScene):
    def construct(self):
        settings, options = self.drawing_config, self.glyph_options
        _, outlines = self.glyph_geometry()
        fill_geometry = _fourier_fill(outlines)
        outlines = [outline for group in glyph_outline_groups(outlines, settings, options)
                    for outline in _outlines_by_length(group)]
        color = ManimColor(options.fill_color or settings.trace_color)
        glow = ManimColor(options.glow_color)
        width = 1.8 * settings.trace_stroke_width
        fill = GlyphFill(fill_geometry, color, options)
        trace = _strokes(outlines, color, width, 0.96)
        fps = self.camera.frame_rate
        outline_duration = _frame_duration(min(2.0, settings.draw_duration), fps)
        duration = _frame_duration(settings.draw_duration, fps)
        live_file = os.environ.get(LIVE_GEOMETRY_ENV)
        if live_file:
            write_live_geometry(
                live_file, fill_geometry, outlines, camera=self.camera, options=options, settings=settings,
                outline_frames=round(outline_duration * fps), draw_frames=round(duration * fps),
                stroke_width=width * self.camera.cairo_line_width_multiple, color=color.to_hex(),
            )
        clock = ValueTracker(1 / round(outline_duration * fps))

        def draw_outline(strokes):
            _span(strokes, outlines, 0, clock.get_value())

        draw_outline(trace)
        trace.add_updater(draw_outline)
        self.add(trace)
        self.play(clock.animate.set_value(1), run_time=outline_duration, rate_func=linear)
        trace.remove_updater(draw_outline)
        _span(trace, outlines, 0, 1)
        self.remove(trace)
        clock.set_value(0)

        highlight = _strokes(outlines, glow, width + 1.4, options.glow_strength / 100)
        ink = VGroup(fill.shape, trace, highlight)

        def update(_):
            phase = clock.get_value()
            progress, opacity, brightness = fill_state(phase, options.fill_effect, options.fill_strength)
            fill.apply(phase, opacity, brightness)
            if 0 < progress < 1:
                _span(highlight, outlines, max(0, progress - 0.12), progress)
            else:
                _span(highlight, outlines, 0, 0)

        update(ink)
        ink.add_updater(update)
        self.add(ink)
        self.play(clock.animate.set_value(1), run_time=duration, rate_func=linear)
        self.wait(1.0 / fps, frozen_frame=False)


class GlyphDisplayScene(GlyphScene):
    def construct(self):
        settings, options = self.drawing_config, self.glyph_options
        _, outlines = self.glyph_geometry()
        color = ManimColor(options.fill_color or settings.trace_color)
        glow = ManimColor(options.glow_color)
        width = 1.8 * settings.trace_stroke_width
        strength = options.glow_strength / 100
        fill = GlyphFill(_fourier_fill(outlines), color, options)
        contour = _strokes(outlines, color, width, 0.80)
        _span(contour, outlines, 0, 1)
        count = options.beads if strength else 0
        trails = []
        for _ in range(count):
            halo, halo_wrap = (_strokes(outlines, glow, width + 6, 0.23 * strength) for _ in range(2))
            shine, shine_wrap = (_strokes(outlines, glow, width + 1.7, 0.94 * strength) for _ in range(2))
            trails.append((halo, halo_wrap, shine, shine_wrap))
        halo_length = min(0.16, 0.42 / max(count, 1))
        shine_length = min(0.075, 0.20 / max(count, 1))
        clock = ValueTracker(0.0)
        display = VGroup(fill.shape, contour, *(layer for trail in trails for layer in trail))

        def update(_):
            phase = clock.get_value()
            position, opacity, brightness = fill_state(phase, options.fill_effect, options.fill_strength, display=True)
            fill.apply(phase, opacity, brightness, display=True)
            for head, trail in zip(pearl_positions(position, count), trails, strict=True):
                halo, halo_wrap, shine, shine_wrap = trail
                for strokes, wrapped, length in ((halo, halo_wrap, halo_length), (shine, shine_wrap, shine_length)):
                    start = head - length
                    _span(strokes, outlines, max(0, start), head)
                    _span(wrapped, outlines, 1 + start if start < 0 else 1, 1)

        update(display)
        display.add_updater(update)
        self.add(display)
        duration = _frame_duration(settings.draw_duration, self.camera.frame_rate)
        self.play(clock.animate.set_value(1), run_time=duration, rate_func=linear)
        self.wait(1.0 / self.camera.frame_rate, frozen_frame=False)
