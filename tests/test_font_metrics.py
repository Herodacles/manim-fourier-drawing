import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fourier_drawing.font_batch import font_families
from fourier_drawing.font_collections import FontCollection, FontGlyph
from fourier_drawing.font_metrics import GlyphMetrics, load_collection_metrics


class FontMetricsTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.fonts = Path(temporary.name)

    def collection(self, relative, characters):
        directory = self.fonts / relative
        directory.mkdir(parents=True, exist_ok=True)
        return FontCollection(directory, relative, tuple(FontGlyph(char, ()) for char in characters))

    def test_collection_layouts_resolve_the_same_installed_face(self):
        if "DejaVu Sans" not in font_families():
            self.skipTest("DejaVu Sans is not installed")
        for path in (
            "Fertige Fonts/DejaVu Sans/32x32/Red",
            "Teilfonts/DejaVu Sans/32x32/Red",
            "DejaVu Sans/32x32",
        ):
            with self.subTest(path=path):
                collection = self.collection(path, "Agj")
                family, metrics = load_collection_metrics(collection, self.fonts)

                self.assertEqual(family, "DejaVu Sans")
                self.assertEqual(set(metrics), {"A", "g", "j", " "})
                self.assertEqual(metrics["A"].y_min, 0)
                self.assertGreater(metrics["A"].y_max, metrics["g"].y_max)
                self.assertLess(metrics["g"].y_min, 0)
                self.assertLess(metrics["j"].x_min, 0)
                self.assertGreater(metrics["A"].advance, metrics["A"].x_max)
                self.assertEqual(metrics[" "].x_min, metrics[" "].x_max)
                self.assertGreater(metrics[" "].advance, 0)

    def test_unknown_collection_family_cannot_use_a_fallback_font(self):
        family = "No Installed Font Here 0e088402"
        collection = self.collection(f"Fertige Fonts/{family}/32x32/Red", "A")

        with self.assertRaisesRegex(ValueError, family):
            load_collection_metrics(collection, self.fonts)

    def test_saved_metrics_work_without_the_original_face(self):
        collection = self.collection("Endfonts/A different export name/32x32", "p")
        manifest = {
            "source_family": "Uninstalled Test Face",
            "glyphs": {
                "p": {"font_bounds": [-6, -202, 413, 517], "font_advance": 487},
                "a": {"font_bounds": [10, 0, 420, 510], "font_advance": 455},
                " ": {"font_bounds": [0, 0, 0, 0], "font_advance": 220},
            },
        }
        (collection.directory / "font-metrics.json").write_text(json.dumps(manifest), encoding="utf-8")

        self.assertEqual(
            load_collection_metrics(collection, self.fonts),
            (
                "Uninstalled Test Face",
                {"p": GlyphMetrics(-6, -202, 413, 517, 487), " ": GlyphMetrics(0, 0, 0, 0, 220)},
            ),
        )

    def test_saved_metrics_identify_the_requested_glyph_when_missing(self):
        collection = self.collection("Endfonts/A different export name/32x32", "p")
        (collection.directory / "font-metrics.json").write_text(
            '{"source_family": "Uninstalled Test Face", "glyphs": {}}', encoding="utf-8",
        )

        with self.assertRaisesRegex(ValueError, r"U\+0070"):
            load_collection_metrics(collection, self.fonts)

    def test_saved_metrics_reject_a_nonfinite_bound(self):
        collection = self.collection("Endfonts/A different export name/32x32", "p")
        (collection.directory / "font-metrics.json").write_text(
            '{"source_family": "Test Face", "glyphs": {"p": '
            '{"font_bounds": [0, -202, 413, NaN], "font_advance": 487}}}', encoding="utf-8",
        )

        with self.assertRaisesRegex(ValueError, r"U\+0070"):
            load_collection_metrics(collection, self.fonts)
