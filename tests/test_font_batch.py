from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
import gzip
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
import unittest
from unittest.mock import patch

from fourier_drawing.font_batch import _font_glyphs, font_families, render_font_series
from fourier_drawing.config import GlyphVideoOptions
from fourier_drawing.live_export import sidecar_path


OUTLINE = "M0 0H10V10H0Z"


def write_geometry(video, fill_source="fourier"):
    with gzip.open(sidecar_path(video), "wt", encoding="utf-8") as file:
        json.dump({"fill_source": fill_source}, file)


class FontBatchTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.scene_file = Path(temporary.name) / "fourier_text.py"
        self.options = GlyphVideoOptions(
            width=320, height=240, fill_color="#1A2B3C", glow_color="#FFFFFF",
            glow_strength=85, beads=8, font="Example Narrow",
        )
        relative = Path("Example Narrow/320x240/Farbe-1A2B3C_Glanz-FFFFFF_Staerke-85_Perlen-8")
        fonts = self.scene_file.parent / "fonts"
        self.partial = fonts / "Teilfonts" / relative
        self.complete = fonts / "Fertige Fonts" / relative
        self.legacy = fonts / relative
        self.output = StringIO()
        self.errors = StringIO()

    def run_series(self, characters, render, **kwargs):
        font_match = ("Example Narrow", dict.fromkeys(characters, OUTLINE))
        with (
            patch("fourier_drawing.font_batch._font_glyphs", return_value=font_match),
            patch("fourier_drawing.font_batch.render_preview", side_effect=render),
            redirect_stdout(self.output),
            redirect_stderr(self.errors),
        ):
            return render_font_series(self.scene_file, ["--progress_bar", "none"], self.options, **kwargs)

    def test_installed_families_are_nonempty_and_unique(self):
        families = font_families()
        self.assertIsInstance(families, tuple)
        self.assertTrue(families)
        self.assertEqual(len(families), len(set(families)))

    def test_drawable_characters_render_in_unicode_folders(self):
        calls = []

        def render(scene_file, text, arguments, **options):
            self.assertIn(OUTLINE, options["svg_override"].read_text(encoding="utf-8"))
            self.assertEqual(options["media_dir"].parent, options["svg_override"].parent)
            calls.append((text, options))
            return 0

        result = self.run_series("AB\ue000\u00ad", render)

        self.assertEqual(result, 0)
        self.assertEqual([text for text, _ in calls], ["A", "B", "U+E000", "U+00AD"])
        for (_, settings), codepoint in zip(calls, ("U+0041", "U+0042", "U+E000", "U+00AD"), strict=True):
            self.assertEqual(settings["options"].font, "Example Narrow")
            self.assertEqual(settings["output_dir"].parent, self.partial)
            self.assertEqual(settings["output_dir"].name, codepoint)
            self.assertTrue((self.complete / codepoint).is_dir())
            self.assertFalse(settings["preview"])
            self.assertFalse(settings["announce"])
        self.assertFalse(self.partial.exists())
        self.assertEqual(
            [line for line in self.output.getvalue().splitlines() if line.startswith("Serienordner: ")],
            [f"Serienordner: {self.partial}", f"Serienordner: {self.complete}"],
        )
        self.assertIn("Fortschritt:", self.output.getvalue())
        self.assertIn("4 gerendert", self.output.getvalue())

    def test_completed_numbered_run_is_skipped_even_with_newer_partial_files(self):
        calls = []

        def publish_partial(scene_file, text, arguments, *, output_dir, **kwargs):
            calls.append(text)
            for name in ("a0-02.mp4", "a1-02.mp4", "a2-02.mp4", "a3-02.mp4", "a1-03.mp4"):
                (output_dir / name).write_bytes(b"video")
            write_geometry(output_dir / "a1-02.mp4")
            return 0

        self.assertEqual(self.run_series("A", publish_partial), 0)
        self.assertEqual(self.run_series("A", publish_partial), 0)
        self.assertEqual(calls, ["A"])
        self.assertIn("1 vorhanden", self.output.getvalue())

    def test_batch_resumes_only_for_matching_gradient_appearance(self):
        directories = []

        def publish(scene_file, text, arguments, *, output_dir, **kwargs):
            directories.append(output_dir)
            for name in ("a0.mp4", "a1.mp4", "a2.mp4", "a3.mp4"):
                (output_dir / name).write_bytes(b"video")
            write_geometry(output_dir / "a1.mp4")
            return 0

        self.options = replace(self.options, gradient_mode="linear", gradient_color="#6578AB")
        self.assertEqual(self.run_series("A", publish), 0)
        self.options = replace(self.options, gradient_direction="down")
        self.assertEqual(self.run_series("A", publish), 0)
        self.assertEqual(self.run_series("A", publish), 0)
        self.assertEqual(len(directories), 2)
        self.assertNotEqual(directories[0], directories[1])

        self.options = replace(self.options, gradient_mode="solid")
        self.assertEqual(self.run_series("A", publish), 0)
        self.options = replace(self.options, gradient_mode="linear", gradient_strength=0)
        self.assertEqual(self.run_series("A", publish), 0)
        self.assertEqual(len(directories), 3)

    def test_batch_rebuilds_an_old_set_without_a_prelude(self):
        calls = []

        def publish(scene_file, text, arguments, *, output_dir, **kwargs):
            calls.append(text)
            for index in range(4):
                (output_dir / f"a{index}-02.mp4").write_bytes(b"video")
            write_geometry(output_dir / "a1-02.mp4")
            return 0

        old_output = self.partial / "U+0041"
        old_output.mkdir(parents=True)
        for index in (1, 2, 3):
            (old_output / f"a{index}.mp4").write_bytes(b"old video")
        write_geometry(old_output / "a1.mp4")

        for _ in range(2):
            self.assertEqual(self.run_series("A", publish), 0)
        self.assertEqual(calls, ["A"])
        self.assertEqual((self.complete / "U+0041" / "a1.mp4").read_bytes(), b"old video")

    def test_batch_upgrades_a_set_that_used_the_source_glyph_for_the_fill(self):
        rendered = []

        def publish(scene_file, text, arguments, *, output_dir, **kwargs):
            rendered.append(text)
            for index in range(4):
                (output_dir / f"a{index}-02.mp4").write_bytes(b"video")
            write_geometry(output_dir / "a1-02.mp4")
            return 0

        old_output = self.partial / "U+0041"
        old_output.mkdir(parents=True)
        for index in range(4):
            (old_output / f"a{index}.mp4").write_bytes(b"old video")
        write_geometry(old_output / "a1.mp4", "source")

        for _ in range(2):
            self.assertEqual(self.run_series("A", publish), 0)
        self.assertEqual(rendered, ["A"])

    def test_partial_runs_with_mixed_numbers_do_not_count_as_complete(self):
        calls = []

        def partial_render(scene_file, text, arguments, *, output_dir, **kwargs):
            calls.append(text)
            for name in ("a1.mp4", "a2-02.mp4", "a3-03.mp4"):
                (output_dir / name).write_bytes(b"video")
            return 1

        self.assertEqual(self.run_series("A", partial_render), 1)
        self.assertEqual(self.run_series("A", partial_render), 1)
        self.assertEqual(calls, ["A", "A"])
        self.assertTrue((self.partial / "U+0041" / "a1.mp4").is_file())
        self.assertFalse(self.complete.exists())

    def test_failed_glyph_does_not_prevent_later_glyphs_from_rendering(self):
        calls = []

        def render(scene_file, text, arguments, **options):
            calls.append(text)
            if text == "A":
                return 1
            if text == "B":
                raise OSError("Speicherfehler")
            return 0

        result = self.run_series("ABC", render)

        self.assertEqual(result, 1)
        self.assertEqual(calls, ["A", "B", "C"])
        self.assertIn("1 gerendert", self.output.getvalue())
        self.assertIn("2 fehlgeschlagen", self.output.getvalue())
        self.assertIn("Speicherfehler", self.errors.getvalue())

    def test_stop_leaves_partial_files_for_resume(self):
        calls = []

        def render(scene_file, text, arguments, *, output_dir, **kwargs):
            calls.append(text)
            stem = text.lower()
            for index in range(4):
                (output_dir / f"{stem}{index}.mp4").write_bytes(b"video")
            write_geometry(output_dir / f"{stem}1.mp4")
            return 0

        result = self.run_series("ABC", render, is_stopped=lambda: bool(calls))

        self.assertEqual(result, 130)
        self.assertEqual(calls, ["A"])
        self.assertTrue((self.partial / "U+0041" / "a0.mp4").is_file())
        self.assertFalse(self.complete.exists())
        self.assertIn("2 offen", self.output.getvalue())

        self.assertEqual(self.run_series("ABC", render), 0)
        self.assertEqual(calls, ["A", "B", "C"])
        self.assertFalse(self.partial.exists())
        self.assertTrue((self.complete / "U+0041" / "a0.mp4").is_file())
        self.assertIn("2 gerendert, 1 vorhanden", self.output.getvalue())

    def test_parallel_stop_finishes_active_glyphs_and_can_resume(self):
        stopped = Event()
        started = Barrier(2, action=stopped.set)

        def write_glyph(output_dir, text):
            for index in range(4):
                (output_dir / f"{text.lower()}{index}.mp4").write_bytes(b"video")
            write_geometry(output_dir / f"{text.lower()}1.mp4")
            return 0

        def render(scene_file, text, arguments, *, output_dir, **kwargs):
            started.wait(timeout=3)
            return write_glyph(output_dir, text)

        result = self.run_series("ABC", render, glyph_workers=2, is_stopped=stopped.is_set)

        self.assertEqual(result, 130)
        self.assertTrue((self.partial / "U+0041" / "a0.mp4").is_file())
        self.assertTrue((self.partial / "U+0042" / "b0.mp4").is_file())
        self.assertFalse((self.partial / "U+0043").exists())
        self.assertFalse(self.complete.exists())
        self.assertIn("2 gerendert, 0 vorhanden, 0 fehlgeschlagen, 1 offen", self.output.getvalue())

        def resume(scene_file, text, arguments, *, output_dir, **kwargs):
            self.assertEqual(text, "C")
            return write_glyph(output_dir, text)

        self.assertEqual(self.run_series("ABC", resume, glyph_workers=2), 0)
        self.assertFalse(self.partial.exists())
        self.assertTrue((self.complete / "U+0043" / "c0.mp4").is_file())

    def test_finished_font_lookup_matches_size_across_appearances(self):
        from fourier_drawing.font_batch import finished_font_series

        alternate = self.complete.with_name(self.complete.name.replace("Perlen-8", "Perlen-1"))
        for series in (self.complete, alternate, self.partial):
            glyph = series / "U+0041"
            glyph.mkdir(parents=True)
            for phase in (1, 2, 3):
                (glyph / f"a{phase}.mp4").write_bytes(b"fixture")

        with patch("fourier_drawing.font_batch._match_font", return_value=("Example Narrow", "", "", "", "True")):
            matches = finished_font_series(self.scene_file.parent / "fonts", replace(self.options, beads=1))
            other_size = finished_font_series(self.scene_file.parent / "fonts", replace(self.options, width=512))
        self.assertEqual([series.directory for series in matches], [alternate, self.complete])
        self.assertEqual(other_size, ())

    def test_existing_legacy_series_is_preserved(self):
        legacy_video = self.legacy / "U+0041" / "a1.mp4"
        legacy_video.parent.mkdir(parents=True)
        legacy_video.write_bytes(b"legacy video")

        self.assertEqual(self.run_series("A", lambda *a, **k: 0), 0)
        self.assertEqual(legacy_video.read_bytes(), b"legacy video")
        self.assertTrue(self.complete.is_dir())


    def test_existing_legacy_glyphs_are_reused_with_the_same_settings(self):
        source = self.legacy / "U+0041"
        source.mkdir(parents=True)
        for index in range(4):
            (source / f"a{index}.mp4").write_bytes(b"existing video")
        write_geometry(source / "a1.mp4")
        calls = []

        def publish(scene_file, text, arguments, *, output_dir, **kwargs):
            calls.append(text)
            for index in range(4):
                (output_dir / f"b{index}.mp4").write_bytes(b"new video")
            write_geometry(output_dir / "b1.mp4")
            return 0

        self.assertEqual(self.run_series("AB", publish), 0)
        self.assertEqual(calls, ["B"])
        self.assertEqual((self.complete / "U+0041" / "a0.mp4").read_bytes(), b"existing video")
        self.assertEqual((source / "a0.mp4").read_bytes(), b"existing video")

    def test_completed_series_resumes_if_the_font_adds_a_glyph(self):
        calls = []

        def render(scene_file, text, arguments, *, output_dir, **kwargs):
            calls.append(text)
            self.assertEqual(output_dir.parent, self.partial)
            self.assertFalse(self.complete.exists())
            stem = text.lower()
            for index in range(4):
                (output_dir / f"{stem}{index}.mp4").write_bytes(b"video")
            write_geometry(output_dir / f"{stem}1.mp4")
            return 0

        self.assertEqual(self.run_series("A", render), 0)
        self.assertEqual(self.run_series("AB", render), 0)
        self.assertEqual(calls, ["A", "B"])
        self.assertTrue((self.complete / "U+0041" / "a0.mp4").is_file())
        self.assertTrue((self.complete / "U+0042" / "b0.mp4").is_file())

    def test_promotion_preserves_a_destination_created_during_rendering(self):
        existing_file = self.complete / "original.mp4"

        def render(scene_file, text, arguments, *, output_dir, **kwargs):
            existing_file.parent.mkdir(parents=True)
            existing_file.write_bytes(b"original")
            (output_dir / "a0.mp4").write_bytes(b"rendered")
            return 0

        self.assertEqual(self.run_series("A", render), 1)
        self.assertEqual(existing_file.read_bytes(), b"original")
        self.assertEqual((self.partial / "U+0041" / "a0.mp4").read_bytes(), b"rendered")

    def test_bitmap_only_fonts_have_no_drawable_characters(self):
        result = self.run_series("", lambda *a, **k: self.fail("No vector outline"))

        self.assertEqual(result, 1)
        self.assertIn("keine Zeichen mit Vektorkontur", self.errors.getvalue())

    def test_direct_outlines_skip_blank_letters_and_preserve_accents(self):
        if "DejaVu Sans" not in font_families():
            self.skipTest("DejaVu Sans is not installed")
        family, glyphs = _font_glyphs("DejaVu Sans")
        self.assertEqual(family, "DejaVu Sans")
        self.assertEqual(glyphs["\u0301"].count("M"), 1)
        self.assertIn("\u00ad", glyphs)
        self.assertNotIn("\u2800", glyphs)
        self.assertNotIn("\u034f", glyphs)

    def test_concurrent_same_series_is_rejected(self):
        def verify_locked():
            result = render_font_series(self.scene_file, [], self.options)
            self.assertEqual(result, 1)

        def render(*args, **kwargs):
            verify_locked()
            return 0

        rename = Path.rename

        def promote(source, target):
            destination = rename(source, target)
            verify_locked()
            return destination

        with patch.object(Path, "rename", promote):
            self.assertEqual(self.run_series("A", render), 0)
        self.assertEqual(self.errors.getvalue().count("läuft bereits"), 2)


if __name__ == "__main__":
    unittest.main()
