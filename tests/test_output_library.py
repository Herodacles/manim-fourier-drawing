from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fourier_drawing.font_collections import discover_collections
from fourier_drawing.output_folders import ensure_output_folders, single_output_directory


class OutputLibraryTests(unittest.TestCase):
    def test_creates_requested_folders_alongside_existing_files(self):
        with TemporaryDirectory() as work:
            root = Path(work) / "fonts"
            root.mkdir()
            old = root / "h2.mp4"
            old.write_bytes(b"old video")
            ensure_output_folders(root)
            self.assertEqual(
                {path.name for path in root.iterdir() if path.is_dir()},
                {"Fertige Fonts", "Teilfonts", "Einzeltext", "Einzelzeichen", "Endfonts"},
            )
            self.assertEqual(old.read_bytes(), b"old video")
            self.assertEqual(single_output_directory(root, "A"), root / "Einzelzeichen")
            self.assertEqual(single_output_directory(root, "Abc"), root / "Einzeltext")
            self.assertEqual(single_output_directory(root, "A\u0308"), root / "Einzelzeichen")

    def test_finds_legacy_and_completed_fonts_with_latest_coherent_glyph(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            groups = (
                root / "Fertige Fonts" / "Example" / "256x256" / "appearance",
                root / "Legacy" / "256x256" / "appearance",
            )
            for group in groups:
                letter = group / "U+0041"
                letter.mkdir(parents=True)
                for suffix in ("", "-02"):
                    for phase in (1, 2, 3):
                        (letter / f"a{phase}{suffix}.mp4").write_bytes(b"video")
                (letter / "a2-03.mp4").write_bytes(b"incomplete")
                lower = group / "U+0061"
                lower.mkdir()
                for phase in (1, 2, 3):
                    (lower / f"a{phase}.mp4").write_bytes(b"video")
            (root / "Einzeltext").mkdir()
            for phase in (1, 2, 3):
                (root / "Einzeltext" / f"word{phase}.mp4").write_bytes(b"video")

            collections = discover_collections(root)
            self.assertCountEqual([collection.directory for collection in collections], groups)
            for collection in collections:
                self.assertEqual([glyph.character for glyph in collection.glyphs], ["A", "a"])
                self.assertEqual(collection.glyphs[0].files[1].name, "a2-02.mp4")
