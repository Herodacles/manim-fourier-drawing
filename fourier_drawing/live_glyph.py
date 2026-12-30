"""Draw editable glyph layers from the geometry beside a video trio."""

from dataclasses import dataclass, replace
import gzip
from itertools import accumulate
import json
import math
from pathlib import Path
import re
import sys
import zlib

import cairo
import numpy as np
from PIL import Image

from .config import FILL_EFFECTS, GRADIENT_CURVES, GRADIENT_DIRECTIONS, GRADIENT_MODES
from .fourier import compute_fourier_components
from .live_export import intro_frame_count, intro_lead_frames, sidecar_path


_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
_CAIRO_PREMULTIPLIED = "BGRa" if sys.byteorder == "little" else "aRGB"
_INVALID_GEOMETRY = "Ungültige Live-Geometriedatei."
MAX_FOURIER_CIRCLES = 128


@dataclass(frozen=True, slots=True)
class FourierPhase:
    visible: bool
    count: int
    color: str
    opacity: int
    circle_colors: tuple[str, ...] = ()

    @classmethod
    def from_saved(cls, profile):
        fields = profile.copy()
        if isinstance(fields.get("circle_colors"), list):
            fields["circle_colors"] = tuple(fields["circle_colors"])
        return cls(**fields)

    def validate(self):
        if type(self.visible) is not bool:
            raise ValueError("Der Fourier-Ebenenschalter muss ein Wahrheitswert sein.")
        if type(self.count) is not int or not 0 <= self.count <= MAX_FOURIER_CIRCLES:
            raise ValueError(f"Bitte 0 bis {MAX_FOURIER_CIRCLES} Fourier-Kreise wählen.")
        if not isinstance(self.color, str) or not _COLOR.fullmatch(self.color):
            raise ValueError("Farben müssen das Format #RRGGBB haben.")
        if type(self.opacity) is not int or not 0 <= self.opacity <= 100:
            raise ValueError("Die Kreisdeckkraft muss zwischen 0 und 100 % liegen.")
        if not isinstance(self.circle_colors, tuple) or len(self.circle_colors) > MAX_FOURIER_CIRCLES:
            raise ValueError("Ungültige Einzelfarben für Fourier-Kreise.")
        if any(not isinstance(color, str) or (color and not _COLOR.fullmatch(color))
               for color in self.circle_colors):
            raise ValueError("Einzelfarben müssen das Format #RRGGBB haben.")


@dataclass(frozen=True, slots=True)
class LiveStyle:
    fill_color: str = "#F7A1A3"
    gradient_mode: str = "solid"
    gradient_color: str = "#36A9FF"
    gradient_strength: int = 100
    gradient_direction: str = "right"
    gradient_curve: str = "smooth"
    fill_effect: str = "fade"
    fill_strength: int = 100
    outline_color: str = "#F7A1A3"
    pearl_color: str = "#FFFFFF"
    pearl_colors: tuple[str, ...] = ()
    pearl_count: int = 1
    pearl_size: float = 3.0
    pearl_brightness: int = 100
    pearl_laps: int = 3
    show_fill: bool = True
    show_outline: bool = True
    show_pearls: bool = True
    show_background: bool = False
    background_color: str = "#000000"
    background_opacity: int = 100
    show_fourier: bool = False
    show_h0_fourier: bool = True
    fourier_count: int = 24
    fourier_color: str = "#7BCBFF"
    fourier_opacity: int = 45
    show_h0_pointer: bool = True
    show_h0_trace: bool = True
    fourier_phases: tuple[FourierPhase, ...] = ()

    def fourier_phase(self, part):
        if self.fourier_phases:
            return self.fourier_phases[part]
        visible = self.show_h0_fourier if part == 3 else self.show_fourier
        return FourierPhase(visible, self.fourier_count, self.fourier_color, self.fourier_opacity)

    def validate(self) -> None:
        if not isinstance(self.pearl_colors, tuple) or len(self.pearl_colors) > 32:
            raise ValueError("Bitte höchstens 32 individuelle Perlenfarben wählen.")
        colors = (self.fill_color, self.gradient_color, self.outline_color, self.pearl_color, self.background_color)
        colors += (self.fourier_color,)
        colors += tuple(color for color in self.pearl_colors if color != "")
        if any(not isinstance(color, str) or not _COLOR.fullmatch(color) for color in colors):
            raise ValueError("Farben müssen das Format #RRGGBB haben.")
        choices = (
            (self.fill_effect, FILL_EFFECTS, "Bitte einen gültigen Fülleffekt wählen."),
            (self.gradient_mode, GRADIENT_MODES, "Bitte einen gültigen Farbverlauf wählen."),
            (self.gradient_direction, GRADIENT_DIRECTIONS, "Bitte eine gültige Verlaufsrichtung wählen."),
            (self.gradient_curve, GRADIENT_CURVES, "Bitte einen gültigen Farbübergang wählen."),
        )
        for value, options, message in choices:
            if not isinstance(value, str) or value not in options:
                raise ValueError(message)
        strengths = (self.fill_strength, self.gradient_strength, self.pearl_brightness)
        if any(type(value) is not int or not 0 <= value <= 100 for value in strengths):
            raise ValueError("Stärke und Helligkeit müssen zwischen 0 und 100 % liegen.")
        if type(self.background_opacity) is not int or not 0 <= self.background_opacity <= 100:
            raise ValueError("Die Hintergrunddeckkraft muss zwischen 0 und 100 % liegen.")
        if not isinstance(self.fourier_phases, tuple) or len(self.fourier_phases) not in (0, 4):
            raise ValueError("Die Fourier-Einstellungen müssen vier Phasen enthalten.")
        for part in range(4):
            self.fourier_phase(part).validate()
        if type(self.pearl_count) is not int or not 0 <= self.pearl_count <= 32:
            raise ValueError("Bitte 0 bis 32 Glanzperlen wählen.")
        if type(self.pearl_laps) is not int or not 0 <= self.pearl_laps <= 12:
            raise ValueError("Bitte 0 bis 12 Umläufe wählen.")
        if not _positive(self.pearl_size):
            raise ValueError("Die Perlengröße muss größer als 0 sein.")
        layers = (self.show_fill, self.show_outline, self.show_pearls, self.show_background,
                  self.show_fourier, self.show_h0_fourier, self.show_h0_pointer, self.show_h0_trace)
        if any(type(value) is not bool for value in layers):
            raise ValueError("Die Ebenenschalter müssen Wahrheitswerte sein.")


def decode_live_style(default, values):
    fields = values.copy()
    if "pearl_colors" in fields and isinstance(fields["pearl_colors"], list):
        fields["pearl_colors"] = tuple(fields["pearl_colors"])
    if "fourier_phases" in fields:
        profiles = fields["fourier_phases"]
        if not isinstance(profiles, (list, tuple)):
            raise ValueError("Ungültige Fourier-Einstellungen.")
        if any(not isinstance(profile, dict) for profile in profiles):
            raise ValueError("Ungültige Fourier-Einstellungen.")
        fields["fourier_phases"] = tuple(FourierPhase.from_saved(profile) for profile in profiles)
    style = replace(default, **fields)
    style.validate()
    return style


def _finite(value):
    try:
        return type(value) in (float, int) and math.isfinite(value)
    except OverflowError:
        return False


def _positive(value):
    return _finite(value) and value > 0


def _points(value):
    array = np.asarray(value)
    if array.ndim != 2 or array.shape[1] != 2 or array.dtype.kind not in "iuf" or not np.isfinite(array).all():
        raise ValueError(_INVALID_GEOMETRY)
    return array.astype(float)


def _rgb(color):
    return tuple(channel / 255 for channel in bytes.fromhex(color[1:]))


@dataclass(frozen=True, slots=True)
class _Contour:
    points: np.ndarray
    distances: np.ndarray
    path: cairo.Path
    phases: np.ndarray

    def at(self, distance):
        upper = min(int(np.searchsorted(self.distances, distance, side="right")), len(self.points) - 1)
        lower = upper - 1
        weight = (distance - self.distances[lower]) / (self.distances[upper] - self.distances[lower])
        return upper, self.points[lower] + weight * (self.points[upper] - self.points[lower])


def _fill_paths(context, members):
    paths, curves = [], []
    for member in members:
        if not isinstance(member, list) or not member:
            raise ValueError(_INVALID_GEOMETRY)
        for subpath in member:
            points = _points(subpath).reshape(-1, 4, 2)
            if not len(points):
                raise ValueError(_INVALID_GEOMETRY)
            curves.append(points)
            context.move_to(*points[0, 0])
            for segment in points:
                context.curve_to(*segment[1:].ravel())
            context.close_path()
        paths.append(context.copy_path())
        context.new_path()
    return paths, np.concatenate(curves)


def _contour_paths(context, polylines):
    contours = []
    for polyline in polylines:
        points = _points(polyline)
        if len(points) < 2:
            raise ValueError(_INVALID_GEOMETRY)
        if not np.array_equal(points[0], points[-1]):
            points = np.vstack((points, points[0]))
        deltas = np.diff(points, axis=0)
        lengths = np.hypot(deltas[:, 0], deltas[:, 1])
        nonzero = lengths > 0
        points = points[np.r_[True, nonzero]]
        distances = np.r_[0.0, np.cumsum(lengths[nonzero])]
        if len(points) < 2 or not np.all(np.diff(distances) > 0) or not math.isfinite(distances[-1]):
            raise ValueError(_INVALID_GEOMETRY)
        context.move_to(*points[0])
        for point in points[1:-1]:
            context.line_to(*point)
        context.close_path()
        phases = np.linspace(0.0, 1.0, len(nonzero) + 1)[np.r_[True, nonzero]]
        phases[-1] = 1.0
        contours.append(_Contour(points, distances, context.copy_path(), phases))
        context.new_path()
    return contours


def _load_fourier_contour(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError(_INVALID_GEOMETRY)
    frequencies, coefficients = [], []
    for row in rows:
        if not isinstance(row, list) or len(row) != 3:
            raise ValueError(_INVALID_GEOMETRY)
        frequency, real, imaginary = row
        if type(frequency) is not int or not all(_finite(value) for value in (real, imaginary)):
            raise ValueError(_INVALID_GEOMETRY)
        frequencies.append(frequency)
        coefficients.append(complex(real, imaginary))
    if frequencies[0] != 0 or len(set(frequencies)) != len(frequencies):
        raise ValueError(_INVALID_GEOMETRY)
    return np.asarray(frequencies, dtype=np.int64), np.asarray(coefficients)


def _estimate_fourier_contour(contour):
    # Version 1 originally stored only samples at regular Fourier phases.
    phase = np.linspace(0.0, 1.0, 512, endpoint=False)
    x, y = contour.points.T
    samples = np.interp(phase, contour.phases, x) + 1j * np.interp(phase, contour.phases, y)
    parts = compute_fourier_components(samples, MAX_FOURIER_CIRCLES // 2, sort_by_amplitude=True)
    return np.array([0, *(part.frequency for part in parts)]), np.array([
        samples.mean(), *(part.coefficient for part in parts),
    ])


def _smoothstep(value):
    return value * value * (3 - 2 * value)


class LiveGlyph:
    def __init__(self, pixel_size, view_size, fps, outline_frames, draw_frames, stroke_width,
                 members, polylines, style, *, intro_frames, lead_frames, fourier_contours, contour_groups):
        self.pixel_size = pixel_size
        self.view_size = view_size
        self.fps = fps
        self.outline_frames = outline_frames
        self.draw_frames = draw_frames
        self.intro_frames = intro_frames
        self.intro_duration = self.intro_frames / fps
        self._intro_lead = lead_frames / fps
        self.stroke_width = stroke_width
        self.style = style
        self._outline_duration = outline_frames / fps
        self._draw_duration = draw_frames / fps
        self._build_duration = (outline_frames + draw_frames) / fps
        if not all(_positive(value) for value in (self._outline_duration, self._draw_duration, self._build_duration, self.intro_duration)):
            raise ValueError(_INVALID_GEOMETRY)

        context = cairo.Context(cairo.RecordingSurface(cairo.CONTENT_COLOR, None))
        # Cairo stores path coordinates at subpixel precision in device space.
        context.scale(256, 256)
        self._fill_paths, self._curves = _fill_paths(context, members)
        self._contours = _contour_paths(context, polylines)
        self._distances = np.r_[0.0, np.cumsum([contour.distances[-1] for contour in self._contours])]
        if not np.all(np.diff(self._distances) > 0) or not math.isfinite(self._distances[-1]):
            raise ValueError(_INVALID_GEOMETRY)
        group_ends = (0, *accumulate(contour_groups))
        self._groups = tuple(zip(group_ends[:-1], group_ends[1:], strict=True))
        self._gradient_vectors = {}
        self._fourier_contours = (
            None if fourier_contours is None else [_load_fourier_contour(rows) for rows in fourier_contours]
        )

    def image(self, part: int, elapsed: float, size: tuple[int, int], style: LiveStyle) -> Image.Image:
        width, height = size
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
        context = cairo.Context(surface)
        if style.show_background and style.background_opacity:
            context.set_source_rgba(*_rgb(style.background_color), style.background_opacity / 100)
            context.paint()
        context.translate(width / 2, height / 2)
        context.scale(width / self.view_size[0], -height / self.view_size[1])

        if part == 3 and elapsed < self.intro_duration:
            self._intro(context, elapsed, size, style)
        else:
            if part == 3:
                part, elapsed = 0, 0.0
            self._glyph_layers(context, part, elapsed, size, style)

        surface.flush()
        premultiplied = Image.frombuffer(
            "RGBa", size, surface.get_data(), "raw", _CAIRO_PREMULTIPLIED, surface.get_stride(), 1,
        )
        return premultiplied.convert("RGBA")

    def _glyph_layers(self, context, part, elapsed, size, style):
        if part == 2:
            elapsed = self._build_duration - elapsed
        display = part == 1
        tracing = not display and elapsed < self._outline_duration
        if tracing:
            # As in the encoded video, the very first frame already starts the outline.
            initial = 1 / self.outline_frames
            phase = min(1.0, max(0.0, elapsed / self._outline_duration))
            progress = initial + (1 - initial) * phase
            if style.show_outline:
                self._stroke(context, progress, 0.96, style.outline_color)
        else:
            start = 0.0 if display else self._outline_duration
            phase = min(1.0, max(0.0, (elapsed - start) / self._draw_duration))
            progress = phase % 1.0
            if style.show_fill:
                self._fill(context, phase, style, display=display)
            if style.show_outline:
                opacity = 0.80 if display else 0.96 - 0.16 * phase
                self._stroke(context, 1.0, opacity, style.outline_color)
            if style.show_pearls and style.pearl_count and style.pearl_brightness:
                self._pearls(context, phase, size, style, display=display)
        circles = style.fourier_phase(part)
        if circles.visible:
            for start, stop in self._groups:
                index, phase, _ = self._path_position(progress, start, stop)
                self._circles(context, index, phase, circles)

    def _group_distance(self, progress, start, stop):
        first, last = self._distances[start], self._distances[stop]
        return first + progress * (last - first)

    def _path_position(self, progress, start, stop):
        distance = self._group_distance(progress, start, stop)
        index = min(int(np.searchsorted(self._distances, distance, side="right")) - 1, stop - 1)
        contour = self._contours[index]
        local_distance = distance - self._distances[index]
        _, point = contour.at(local_distance)
        phase = np.interp(local_distance, contour.distances, contour.phases)
        return index, phase, complex(*point)

    def _circles(self, context, index, phase, circles, opacity=1.0, offset=0j, separated=0.0):
        count = circles.count
        alpha = opacity * circles.opacity / 100
        if not count or not alpha:
            return None
        if self._fourier_contours is None:
            self._fourier_contours = [_estimate_fourier_contour(contour) for contour in self._contours]
        frequencies, coefficients = self._fourier_contours[index]
        vectors = coefficients[1:count + 1] * np.exp(1j * math.tau * phase * frequencies[1:count + 1])
        if not len(vectors):
            return None
        starts = coefficients[0] + offset + np.r_[0j, np.cumsum(vectors[:-1])]
        unit = min(self.view_size)
        if separated:
            width, height = self.view_size
            columns = min(len(vectors), math.ceil(math.sqrt(len(vectors) * width / height)))
            rows = math.ceil(len(vectors) / columns)
            spacing = 0.8 * min(width / columns, height / rows)
            indices = np.arange(len(vectors))
            grid = (indices % columns - (columns - 1) / 2) - 1j * (indices // columns - (rows - 1) / 2)
            starts = (1 - separated) * starts + separated * spacing * grid
            shrink = min(1.0, spacing * 0.42 / max(float(np.max(np.abs(vectors))), unit * 0.001))
            vectors *= (1 - separated) + separated * shrink
        ends = starts + vectors

        pixel, _ = context.device_to_user_distance(1, 0)
        context.set_line_width(max(unit * 0.002, pixel * 1.15))
        color = _rgb(circles.color)
        radii = np.abs(vectors)
        if circles.circle_colors:
            for number, (center, tip, radius) in enumerate(zip(starts, ends, radii, strict=True)):
                override = circles.circle_colors[number] if number < len(circles.circle_colors) else ""
                rgb = _rgb(override) if override else color
                if radius > unit * 0.0007:
                    context.new_sub_path()
                    context.arc(center.real, center.imag, radius, 0, math.tau)
                    context.set_source_rgba(*rgb, alpha)
                    context.stroke()
                context.move_to(center.real, center.imag)
                context.line_to(tip.real, tip.imag)
                context.set_source_rgba(*rgb, alpha * 0.7)
                context.stroke()
            return ends[-1]
        for center, radius in zip(starts, radii, strict=True):
            if radius > unit * 0.0007:
                context.new_sub_path()
                context.arc(center.real, center.imag, radius, 0, math.tau)
        context.set_source_rgba(*color, alpha)
        context.stroke()
        # One continuous chain avoids compositing overlapping strokes at its joints.
        context.move_to(starts[0].real, starts[0].imag)
        for start, end in zip(starts, ends, strict=True):
            if separated:
                context.move_to(start.real, start.imag)
            context.line_to(end.real, end.imag)
        context.set_source_rgba(*color, alpha * 0.7)
        context.stroke()
        return ends[-1]

    def _intro(self, context, elapsed, size, style):
        circles = style.fourier_phase(3)
        draw_time = elapsed - self._intro_lead
        end_of_draw = self._intro_lead + self._draw_duration
        progress = min(1.0, max(0.0, draw_time / self._draw_duration))
        fade_in = min(0.8, self._intro_lead)
        opacity = _smoothstep(min(1.0, max(0.0, elapsed / fade_in)))
        handoff = _smoothstep(max(0.0, (elapsed - end_of_draw) / (self.intro_duration - end_of_draw)))
        pixel, _ = context.device_to_user_distance(1, 0)
        if style.show_h0_trace:
            self._stroke(context, progress, 0.96 * (1 - handoff), style.outline_color, min_width=pixel)

        lead_progress = min(1.0, max(0.0, elapsed / self._intro_lead))
        preview_grid = (len(self._groups) == 1 and self._intro_lead >= 2.0
                        and circles.visible and circles.count and circles.opacity)
        for start, stop in self._groups:
            separated = 0.0
            initial = self._contours[start]
            first = complex(*initial.points[0])
            if draw_time < 0:
                index = start
                if preview_grid:
                    separated = 1 - _smoothstep(min(1.0, max(0.0, (lead_progress - 1 / 3) / (0.9 - 1 / 3))))
                    phase = _smoothstep(min(1.0, 3 * lead_progress))
                    point = first
                else:
                    phase = _smoothstep(lead_progress)
                    distance = np.interp(phase, initial.phases, initial.distances)
                    _, position = initial.at(distance)
                    point = complex(*position)
            else:
                index, phase, point = self._path_position(progress, start, stop)
            offset = (first - point) * handoff

            if circles.visible:
                tip = self._circles(context, index, phase, circles, opacity * (1 - handoff), offset, separated)
                if separated and tip is not None:
                    point += (tip - point) * separated
            if style.show_h0_pointer and opacity > handoff:
                point += offset
                context.set_source_rgba(*_rgb(style.pearl_color), opacity - handoff)
                context.arc(point.real, point.imag, max(min(self.view_size) * 0.008, pixel * 1.4), 0, math.tau)
                context.fill()
        if handoff:
            # Blend directly into the first H1 state, including optional circles.
            context.push_group()
            self._glyph_layers(context, 0, 0.0, size, style)
            context.pop_group_to_source()
            context.paint_with_alpha(handoff)

    def _fill(self, context, phase, style, *, display):
        from .glyph_fill import color_progress
        from .glyph_videos import fill_state

        _, opacity, brightness = fill_state(phase, style.fill_effect, style.fill_strength, display=display)
        start = np.array(_rgb(style.fill_color))
        mode = style.gradient_mode if style.gradient_strength else "solid"
        if mode == "solid":
            context.set_source_rgba(*(start * brightness), opacity)
        else:
            end = start + (np.array(_rgb(style.gradient_color)) - start) * (style.gradient_strength / 100)
            if mode == "linear":
                gradient = cairo.LinearGradient(*self._gradient_vector(style.gradient_direction))
                gradient.add_color_stop_rgba(0, *(start * brightness), opacity)
                gradient.add_color_stop_rgba(1, *(end * brightness), opacity)
                context.set_source(gradient)
            else:
                mix = color_progress(phase, style.gradient_curve, display=display)
                context.set_source_rgba(*((start + (end - start) * mix) * brightness), opacity)
        for path in self._fill_paths:
            context.append_path(path)
            context.fill()

    def _gradient_vector(self, direction):
        if direction not in self._gradient_vectors:
            from .glyph_fill import _curve_extents

            angle = math.radians(GRADIENT_DIRECTIONS[direction][1])
            unit = np.array([math.cos(angle), math.sin(angle)])
            low, high = _curve_extents(self._curves @ unit)
            self._gradient_vectors[direction] = (*(low * unit), *(high * unit))
        return self._gradient_vectors[direction]

    def _stroke(self, context, progress, opacity, color, *, min_width=0):
        if not self.stroke_width or not progress:
            return
        context.set_line_width(max(self.stroke_width, min_width))
        context.set_line_join(cairo.LINE_JOIN_ROUND)
        context.set_line_cap(cairo.LINE_CAP_ROUND)
        context.set_source_rgba(*_rgb(color), opacity)
        for first, last in self._groups:
            end = self._group_distance(progress, first, last)
            for index in range(first, last):
                contour = self._contours[index]
                start, stop = self._distances[index:index + 2]
                if end >= stop:
                    context.append_path(contour.path)
                elif end > start:
                    upper, endpoint = contour.at(end - start)
                    context.move_to(*contour.points[0])
                    for point in contour.points[1:upper]:
                        context.line_to(*point)
                    context.line_to(*endpoint)
                    break
                else:
                    break
        context.stroke()

    def _pearls(self, context, phase, size, style, *, display):
        position = (phase * style.pearl_laps if display else phase) % 1.0
        strength = style.pearl_brightness / 100
        if not display:
            strength *= min(1.0, 8 * phase)
        if strength <= 0:
            return
        radius = style.pearl_size * min(size) / 256
        halo = 2.45 * radius
        for index in range(style.pearl_count):
            distance = ((position + index / style.pearl_count) % 1.0) * self._distances[-1]
            contour = int(np.searchsorted(self._distances, distance, side="right")) - 1
            _, point = self._contours[contour].at(distance - self._distances[contour])
            x, y = context.user_to_device(*point)
            override = style.pearl_colors[index] if index < len(style.pearl_colors) else ""
            color = _rgb(override or style.pearl_color)
            pattern = cairo.RadialGradient(x, y, 0, x, y, halo)
            for offset, alpha in ((0.0, 1.0), (0.25, 0.96), (0.45, 0.55), (0.68, 0.15), (1.0, 0.0)):
                pattern.add_color_stop_rgba(offset, *color, strength * alpha)
            context.save()
            context.identity_matrix()
            context.set_source(pattern)
            context.arc(x, y, halo, 0, math.tau)
            context.fill()
            context.restore()


def load_live_glyph(path: Path) -> LiveGlyph:
    try:
        with gzip.open(path, "rt", encoding="utf-8") as file:
            data = json.load(file)
    except (EOFError, zlib.error, RecursionError) as exc:
        raise ValueError(_INVALID_GEOMETRY) from exc
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError(_INVALID_GEOMETRY)

    try:
        pixel_size = tuple(data["pixel_size"])
        view_size = tuple(data["view_size"])
        fps = data["fps"]
        frames = data["outline_frames"], data["draw_frames"]
        lead_frames = data.get("intro_lead_frames", intro_lead_frames(fps))
        intro_frames = data.get("intro_frames", intro_frame_count(fps, frames[1], lead_frames))
        fourier_contours = data.get("fourier_contours")
        stroke_width = data["stroke_width"]
        members, contours = data["fill_geometry"], data["contours"]
        if (
            len(pixel_size) != 2 or any(type(value) is not int or value < 1 for value in pixel_size)
            or len(view_size) != 2 or any(not _positive(value) for value in (*view_size, fps))
            or any(type(value) is not int or value < 1 for value in frames)
            or type(lead_frames) is not int or lead_frames < 1
            or type(intro_frames) is not int or intro_frames <= lead_frames + frames[1]
            or ("fourier_contours" in data and (
                not isinstance(fourier_contours, list) or len(fourier_contours) != len(contours)
            ))
            or not (type(stroke_width) in (float, int) and (stroke_width == 0 or _positive(stroke_width)))
            or any(not isinstance(value, list) or not value for value in (members, contours))
        ):
            raise ValueError(_INVALID_GEOMETRY)
        contour_groups = data.get("contour_groups", [len(contours)])
        if (not isinstance(contour_groups, list) or not contour_groups
                or any(type(count) is not int or count < 1 for count in contour_groups)
                or sum(contour_groups) != len(contours)):
            raise ValueError(_INVALID_GEOMETRY)
        style_data = data["style"]
        if not isinstance(style_data, dict):
            raise ValueError(_INVALID_GEOMETRY)
        style = decode_live_style(LiveStyle(), style_data)
        return LiveGlyph(
            pixel_size, view_size, fps, *frames, stroke_width, members, contours, style,
            intro_frames=intro_frames, lead_frames=lead_frames, fourier_contours=fourier_contours,
            contour_groups=contour_groups,
        )
    except (AttributeError, KeyError, TypeError, OverflowError, cairo.Error) as exc:
        raise ValueError(_INVALID_GEOMETRY) from exc
