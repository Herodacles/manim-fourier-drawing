import gzip
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from manim import Rectangle

from fourier_text import _render_settings
from fourier_drawing.config import FourierDrawingConfig, GlyphVideoOptions
from fourier_drawing.glyph_videos import Outline
from fourier_drawing.live_export import write_live_geometry
from fourier_drawing.live_glyph import load_live_glyph
from fourier_drawing.preview import GLYPH_OPTIONS_ENV


class LiveConfigurationTests(unittest.TestCase):
    def test_selected_fourier_parameters_reach_the_render_scene(self):
        settings = {GLYPH_OPTIONS_ENV: json.dumps({"fourier_order": 24, "fourier_samples": 192})}
        with patch.dict(os.environ, settings):
            drawing, _ = _render_settings()
        self.assertEqual((drawing.order, drawing.samples), (24, 192))

    def test_invalid_fourier_parameters_are_rejected(self):
        for values in ({"fourier_order": 0}, {"fourier_samples": 16}, {"fourier_order": 40, "fourier_samples": 64}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                GlyphVideoOptions(**values).validate()

    def test_inactive_gradient_fields_do_not_prevent_opening_the_live_layers(self):
        options = GlyphVideoOptions(gradient_mode="solid", gradient_color="red", gradient_strength=-1)
        options.validate()
        camera = SimpleNamespace(pixel_width=256, pixel_height=256, frame_width=8, frame_height=8, frame_rate=30)
        rectangle = Rectangle(width=2, height=2)
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "glyph.live.json.gz"
            write_live_geometry(
                path, rectangle, [Outline(0, 1, rectangle)], camera=camera, options=options,
                settings=FourierDrawingConfig(), outline_frames=60, draw_frames=300,
                stroke_width=0.036, color="#F7A1A3",
            )
            live = load_live_glyph(path)
            with gzip.open(path, "rt", encoding="utf-8") as file:
                data = json.load(file)
        self.assertEqual(data["intro_lead_frames"], 315)
        self.assertEqual(live.intro_frames, 315 + 300 + 20)
        self.assertAlmostEqual(live.intro_duration, live.intro_frames / 30)
        self.assertEqual(live.style.gradient_mode, "solid")
        self.assertEqual(live.style.fill_color, "#F7A1A3")
