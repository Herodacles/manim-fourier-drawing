"""Default entry point kept for direct `manim fourier_text.py ...` usage."""

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import signal
import sys

from manim import ManimColor

from fourier_drawing.config import (
    DEFAULT_GRADIENT_COLOR, FILL_EFFECTS, GRADIENT_CURVES, GRADIENT_DIRECTIONS, GRADIENT_MODES,
    FourierDrawingConfig, GlyphVideoOptions, SvgSource, TEXT_FOURIER_MODES, TextSource, text_render_width,
)
from fourier_drawing.glyph_videos import GlyphDevelopmentScene, GlyphDisplayScene
from fourier_drawing.preview import GLYPH_OPTIONS_ENV, GLYPH_SVG_ENV, GLYPH_TEXT_ENV, render_preview
from fourier_drawing.preferences import load_fill_color
from fourier_drawing.scenes import FourierPointerScene, FourierTextScene

DEFAULT_CONFIG = FourierDrawingConfig(
    source=TextSource(text="E"),
    order=144,
    samples=4000,
    source_height=5.0,
    vector_scale=0.4,
    preview_columns=24,
    preview_spacing=0.3,
    preview_duration=2.5,
    transition_duration=6.0,
    before_draw_pause=1.0,
    draw_duration=10.0,
)


class DrawFourierSmooth(FourierTextScene):
    """Default scene featured in the README."""

    drawing_config = DEFAULT_CONFIG


# Backward-compatible alias for the original typo.
DrawFourierSoomth = DrawFourierSmooth


def _render_settings():
    original = DEFAULT_CONFIG.source
    settings = os.environ.get(GLYPH_OPTIONS_ENV)
    if settings is None:
        font = original.font if isinstance(original, TextSource) else None
        options = GlyphVideoOptions(font=font)
    else:
        options = GlyphVideoOptions(**json.loads(settings))
    options.validate()
    drawing = replace(
        DEFAULT_CONFIG,
        order=options.fourier_order if options.fourier_order is not None else DEFAULT_CONFIG.order,
        samples=options.fourier_samples if options.fourier_samples is not None else DEFAULT_CONFIG.samples,
    )
    svg = os.environ.get(GLYPH_SVG_ENV)
    if svg is not None:
        return replace(drawing, source=SvgSource(path=svg)), options
    chosen = os.environ.get(GLYPH_TEXT_ENV)
    if chosen is not None:
        return replace(drawing, source=TextSource(text=chosen, font=options.font)), options
    if isinstance(original, TextSource) and original.font != options.font:
        return replace(drawing, source=replace(original, font=options.font)), options
    return drawing, options


_GLYPH_CONFIG, _GLYPH_OPTIONS = _render_settings()


class DrawFontIntro(FourierPointerScene):
    drawing_config = _GLYPH_CONFIG


class DrawFontDevelopment(GlyphDevelopmentScene):
    drawing_config, glyph_options = _GLYPH_CONFIG, _GLYPH_OPTIONS


class DrawFontDisplay(GlyphDisplayScene):
    drawing_config, glyph_options = _GLYPH_CONFIG, _GLYPH_OPTIONS


def main(argv):
    scene_file = Path(__file__).resolve()
    source = DEFAULT_CONFIG.source
    text = source.text if isinstance(source, TextSource) else Path(source.path).stem
    default_font = source.font if isinstance(source, TextSource) else None
    default_fill = load_fill_color(ManimColor(DEFAULT_CONFIG.trace_color).to_hex())
    if not argv:
        from fourier_drawing.preview_window import show_preview_window

        show_preview_window(scene_file, text, GlyphVideoOptions(
            fill_color=default_fill, font=default_font,
            fourier_order=DEFAULT_CONFIG.order, fourier_samples=DEFAULT_CONFIG.samples,
        ))
        return 0

    parser = argparse.ArgumentParser(description="Buchstabenvideos und Schriftserien rendern.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--render", action="store_true", help="Ein Buchstabenvideo mit vier Kapiteln rendern")
    mode.add_argument("--render-font", action="store_true", help="Alle darstellbaren Zeichen einer installierten Schrift rendern")
    parser.add_argument("--parallel-glyphs", type=int, help="Maximal gleichzeitig gerenderte Buchstaben")
    parser.add_argument("--text")
    parser.add_argument("--font", default=default_font)
    parser.add_argument("--width", type=int, help="Feste Breite in Pixeln. Bei Text automatisch Zeichenanzahl × Höhe.")
    parser.add_argument("--height", type=int, default=256)
    parser.add_argument("--fill-color", default=default_fill)
    parser.add_argument("--fill-effect", choices=FILL_EFFECTS, default="fade")
    parser.add_argument("--fill-strength", type=int, default=100)
    parser.add_argument("--gradient-mode", choices=GRADIENT_MODES, default="solid")
    parser.add_argument("--gradient-color", default=DEFAULT_GRADIENT_COLOR)
    parser.add_argument("--gradient-strength", type=int, default=100)
    parser.add_argument("--gradient-direction", choices=GRADIENT_DIRECTIONS, default="right")
    parser.add_argument("--gradient-curve", choices=GRADIENT_CURVES, default="smooth")
    parser.add_argument("--glow-color", default="#ffffff")
    parser.add_argument("--glow-strength", type=int, default=100)
    parser.add_argument("--beads", type=int, default=1)
    parser.add_argument("--text-fourier-mode", choices=TEXT_FOURIER_MODES, default="shared",
                        help="Ein gemeinsamer Zeiger oder ein Zeiger pro gezeichnetem Schriftzeichen")
    parser.add_argument("--fourier-order", type=int, default=DEFAULT_CONFIG.order, help="Fourier-Ordnung pro Richtung")
    parser.add_argument("--fourier-samples", type=int, default=DEFAULT_CONFIG.samples, help="Abtastpunkte der Kontur")
    parser.add_argument("--no-preview", action="store_true")
    args, manim_arguments = parser.parse_known_args(argv)
    if args.parallel_glyphs is not None and args.parallel_glyphs < 1:
        parser.error("--parallel-glyphs muss mindestens 1 sein.")
    width = args.width
    if width is None:
        width = 256 if args.render_font else text_render_width(args.text if args.text is not None else text, args.height, 256)
    options = GlyphVideoOptions(
        width=width, height=args.height, fill_color=args.fill_color, glow_color=args.glow_color,
        glow_strength=args.glow_strength, beads=args.beads, font=args.font or None,
        fill_effect=args.fill_effect, fill_strength=args.fill_strength,
        gradient_mode=args.gradient_mode, gradient_color=args.gradient_color, gradient_strength=args.gradient_strength,
        gradient_direction=args.gradient_direction, gradient_curve=args.gradient_curve,
        fourier_order=args.fourier_order, fourier_samples=args.fourier_samples, text_fourier_mode=args.text_fourier_mode,
    )
    try:
        options.validate()
    except ValueError as exc:
        parser.error(str(exc))
    if args.render_font:
        from fourier_drawing.font_batch import font_series_workers, render_font_series

        interrupted = False

        def stop_after_active_characters(_signal, _frame):
            nonlocal interrupted
            interrupted = True

        previous = signal.signal(signal.SIGINT, stop_after_active_characters)
        try:
            return render_font_series(
                scene_file, manim_arguments, options, is_stopped=lambda: interrupted,
                glyph_workers=args.parallel_glyphs or font_series_workers(),
            )
        finally:
            signal.signal(signal.SIGINT, previous)

    chosen = args.text
    if chosen is not None and not chosen.strip():
        parser.error("Bitte Buchstabe oder Text angeben.")
    return render_preview(scene_file, chosen if chosen is not None else text, manim_arguments,
                          text_override=chosen, preview=not args.no_preview, options=options)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
