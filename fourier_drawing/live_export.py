"""Write the editable geometry that accompanies a rendered video trio."""

import gzip
from itertools import groupby
import json
from pathlib import Path
import re
import zlib

from .config import DEFAULT_GRADIENT_COLOR, GRADIENT_CURVES, GRADIENT_DIRECTIONS, TextSource


LIVE_GEOMETRY_ENV = "FOURIER_DRAWING_LIVE_GEOMETRY"
FOURIER_FILL_SOURCE = "fourier"


def intro_lead_frames(fps, settings=None):
    if settings is None:
        return max(2, round(0.8 * fps))
    seconds = 1.0 + settings.preview_duration + settings.transition_duration + max(0.0, settings.before_draw_pause)
    return max(2, round(seconds * fps))


def intro_frame_count(fps, draw_frames, lead_frames):
    return lead_frames + draw_frames + max(2, round(0.65 * fps))


def sidecar_path(video: Path) -> Path:
    return Path(video).with_suffix(".live.json.gz")


def uses_fourier_fill(path: Path) -> bool:
    try:
        with gzip.open(path, "rt", encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, EOFError, ValueError, RecursionError, zlib.error):
        return False
    return isinstance(data, dict) and data.get("fill_source") == FOURIER_FILL_SOURCE


def _points(points):
    return [[round(float(x), 6), round(float(y), 6)] for x, y, *_ in points]


def glyph_outline_groups(outlines, settings, options):
    if options.text_fourier_mode == "per-glyph" and isinstance(settings.source, TextSource):
        return tuple(tuple(group) for _, group in groupby(outlines, key=lambda outline: outline.member_index))
    return (outlines,)


def write_live_geometry(path, glyph, outlines, *, camera, options, settings, outline_frames, draw_frames, stroke_width, color):
    members = []
    for member in glyph.family_members_with_points():
        subpaths = [_points(path) for path in member.get_subpaths() if len(path) >= 4]
        if subpaths:
            members.append(subpaths)
    contours = [_points(outline.path.get_start_anchors()) + _points([outline.path.get_end()]) for outline in outlines]
    target_color = options.gradient_color
    if not isinstance(target_color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", target_color):
        target_color = DEFAULT_GRADIENT_COLOR
    strength = options.gradient_strength
    if not isinstance(strength, int) or not 0 <= strength <= 100:
        strength = 100
    lead_frames = intro_lead_frames(camera.frame_rate, settings)
    data = {
        "version": 1,
        "pixel_size": [camera.pixel_width, camera.pixel_height],
        "view_size": [camera.frame_width, camera.frame_height],
        "fps": float(camera.frame_rate),
        "outline_frames": outline_frames,
        "draw_frames": draw_frames,
        "intro_frames": intro_frame_count(camera.frame_rate, draw_frames, lead_frames),
        "intro_lead_frames": lead_frames,
        "stroke_width": stroke_width,
        "fourier_order": settings.order,
        "fourier_samples": max(settings.samples, 2 * settings.order + 1),
        "fill_geometry": members,
        "fill_source": FOURIER_FILL_SOURCE,
        "contours": contours,
        "contour_groups": [len(group) for group in glyph_outline_groups(outlines, settings, options)],
        "style": {
            "fill_color": color,
            "gradient_mode": options.gradient_mode,
            "gradient_color": target_color,
            "gradient_strength": int(strength),
            "gradient_direction": options.gradient_direction if options.gradient_direction in GRADIENT_DIRECTIONS else "right",
            "gradient_curve": options.gradient_curve if options.gradient_curve in GRADIENT_CURVES else "smooth",
            "fill_effect": options.fill_effect,
            "fill_strength": options.fill_strength,
            "outline_color": color,
            "pearl_color": options.glow_color,
            "pearl_count": options.beads,
            "pearl_brightness": options.glow_strength,
        },
    }
    if outlines and all(outline.fourier_components for outline in outlines):
        data["fourier_contours"] = [outline.fourier_components for outline in outlines]
    with gzip.open(path, "wt", encoding="utf-8") as file:
        json.dump(data, file, separators=(",", ":"), allow_nan=False)
