import gzip
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import av
from manim import tempconfig
import numpy as np

from fourier_text import DrawFontIntro
from fourier_drawing import preferences
from fourier_drawing.config import FourierDrawingConfig, SvgSource, TextSource
from fourier_drawing.glyph_videos import GlyphDevelopmentScene
from fourier_drawing.live_export import LIVE_GEOMETRY_ENV


def small_video(folder, name, rate=12):
    return tempconfig({
        "media_dir": folder, "pixel_width": 96, "pixel_height": 96, "frame_rate": rate,
        "renderer": "cairo", "write_to_movie": True, "disable_caching": True,
        "verbosity": "ERROR", "progress_bar": "none", "output_file": name,
    })


class RenderUpdateTests(unittest.TestCase):
    def test_fill_geometry_export_matches_the_fourier_outline_for_each_glyph(self):
        with TemporaryDirectory() as work, small_video(work, "fill", 20):
            geometry = Path(work) / "glyph.live.json.gz"
            scene = GlyphDevelopmentScene()
            scene.drawing_config = FourierDrawingConfig(
                source=TextSource(text="BO"), order=2, samples=128, draw_duration=0.2,
            )
            with patch.dict(os.environ, {LIVE_GEOMETRY_ENV: str(geometry)}):
                scene.render()
            with gzip.open(geometry, "rt", encoding="utf-8") as file:
                data = json.load(file)

        self.assertEqual([len(group) for group in data["fill_geometry"]], [3, 2])
        paths = [path for group in data["fill_geometry"] for path in group]
        for path, outline in zip(paths, data["contours"], strict=True):
            fill_vertices = np.array(path[::4] + [path[-1]])
            outline_vertices = np.array(outline)
            self.assertEqual(fill_vertices.shape, outline_vertices.shape)
            if not np.allclose(fill_vertices, outline_vertices):
                np.testing.assert_allclose(fill_vertices, outline_vertices[::-1])

    def test_h0_includes_the_drawing_pass_and_its_moving_pointer(self):
        with TemporaryDirectory() as work, small_video(work, "h0"):
            scene = DrawFontIntro()
            scene.drawing_config = FourierDrawingConfig(
                source=TextSource(text="H"), order=6, samples=64, preview_duration=0.25,
                transition_duration=0.25, before_draw_pause=0.25, draw_duration=1.0,
            )
            scene.render()
            with av.open(str(scene.renderer.file_writer.movie_file_path)) as movie:
                frames = [frame.to_ndarray(format="rgb24") for frame in movie.decode(video=0)]
        self.assertEqual(len(frames), 33)

        def pointer(image):
            intensity = np.minimum(image[..., 0], image[..., 1]).astype(int)
            return np.argwhere((intensity > 150) & (intensity - image[..., 2] > 40))

        self.assertGreater(len(pointer(frames[12])), 0)
        first, later = pointer(frames[22]), pointer(frames[28])
        self.assertGreater(len(first), 0)
        self.assertGreater(len(later), 0)
        self.assertGreater(np.linalg.norm(first.mean(axis=0) - later.mean(axis=0)), 1.0)

    def test_h0_can_render_when_the_selected_frequencies_have_no_vectors(self):
        with TemporaryDirectory() as work, small_video(work, "h0-empty"):
            path = Path(work) / "twice.svg"
            path.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg"><path d="M 0 0 H 50 V 50 H 0 Z M 0 0 H 50 V 50 H 0 Z"/></svg>',
                encoding="utf-8",
            )
            scene = DrawFontIntro()
            scene.drawing_config = FourierDrawingConfig(
                source=SvgSource(path=str(path)), order=1, samples=32, preview_duration=0.25,
                transition_duration=0.25, before_draw_pause=0.25, draw_duration=1.0,
            )
            scene.render()
            with av.open(str(scene.renderer.file_writer.movie_file_path)) as movie:
                self.assertEqual(sum(1 for _ in movie.decode(video=0)), 33)

    def test_valid_fill_color_becomes_the_next_default(self):
        with TemporaryDirectory() as work, patch.dict(os.environ, {"XDG_CONFIG_HOME": work}):
            self.assertEqual(preferences.load_fill_color("#FFFFFF"), "#FFFFFF")
            preferences.save_fill_color("#abc123")
            preferences.save_fill_color("#AB")
            self.assertEqual(preferences.load_fill_color("#FFFFFF"), "#ABC123")

    def test_font_export_sizes_are_restored_on_the_next_launch(self):
        with TemporaryDirectory() as work, patch.dict(os.environ, {"XDG_CONFIG_HOME": work}):
            self.assertEqual(preferences.load_export_sizes(), ((516, 516),))
            selections = ((516, 516), (32, 32), (100, 120))
            preferences.save_export_sizes(selections)
            self.assertEqual(preferences.load_export_sizes(), selections)
            settings = Path(work) / "fourier-drawing" / "font-export-sizes.json"
            settings.write_text("[[0, 3]]", encoding="ascii")
            self.assertEqual(preferences.load_export_sizes(), ((516, 516),))
