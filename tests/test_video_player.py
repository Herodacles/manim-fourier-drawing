from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from fourier_drawing import video_player


class VideoPlayerTests(unittest.TestCase):
    def test_live_transparency_preview_composites_a_checkerboard_under_the_frame(self):
        picture = Image.new("RGBA", (30, 30))
        picture.putpixel((1, 0), (255, 0, 0, 255))
        picture.putpixel((2, 0), (255, 0, 0, 128))
        preview = video_player._live_preview(picture)
        first = preview.getpixel((0, 0))
        self.assertNotEqual(first, preview.getpixel((15, 0)))
        self.assertEqual(first, preview.getpixel((15, 15)))
        self.assertEqual(preview.getpixel((1, 0)), (255, 0, 0, 255))
        blended = preview.getpixel((2, 0))
        self.assertGreater(blended[0], first[0])
        self.assertLess(blended[1], first[1])
        self.assertEqual(blended[3], 255)
        self.assertEqual(picture.getpixel((2, 0)), (255, 0, 0, 128))

    def test_partial_and_numbered_runs_are_never_combined(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            series = root / "DejaVu Sans" / "256x256" / "U+0048"
            series.mkdir(parents=True)
            for name in ("h1.mp4", "h2.mp4", "h3.mp4", "h1-02.mp4", "h2-02.mp4", "h3-03.mp4"):
                (root / name).write_bytes(b"fixture")
            for number in (1, 2, 3):
                (series / f"h{number}-04.mp4").write_bytes(b"fixture")
            sets = list(video_player.find_video_sets(root).values())
            self.assertEqual(len(sets), 2)
            self.assertIn(tuple(root / f"h{i}.mp4" for i in (1, 2, 3)), sets)
            self.assertIn(tuple(series / f"h{i}-04.mp4" for i in (1, 2, 3)), sets)

    def test_duration_accepts_original_length_skip_and_decimal_comma(self):
        self.assertIsNone(video_player.parse_seconds(""))
        self.assertEqual(video_player.parse_seconds("0"), 0)
        self.assertEqual(video_player.parse_seconds(" 1,5 "), 1.5)
        for invalid in ("-1", "unknown", "nan", "inf"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                video_player.parse_seconds(invalid)

    def test_literal_dash_number_and_numbered_run_both_appear(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            numbered = tuple(root / f"h{i}-02.mp4" for i in (1, 2, 3))
            literal = tuple(root / f"h-02{i}.mp4" for i in (1, 2, 3))
            for path in (*numbered, *literal):
                path.write_bytes(b"fixture")
            self.assertCountEqual(video_player.find_video_sets(root).values(), (numbered, literal))

    def test_prelude_matches_only_its_numbered_run(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            old = tuple(root / f"h{i}.mp4" for i in (1, 2, 3))
            current = tuple(root / f"h{i}-02.mp4" for i in (1, 2, 3, 0))
            orphan = root / "h0-03.mp4"
            for path in (*old, *current, orphan):
                path.write_bytes(b"fixture")
            self.assertCountEqual(video_player.find_video_sets(root).values(), (old, current))

    def test_prelude_does_not_claim_a_clip_from_an_existing_literal_name(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            numbered = tuple(root / f"h{i}-11.mp4" for i in (1, 2, 3))
            literal = tuple(root / f"h0-1{i}.mp4" for i in (1, 2, 3))
            for path in (*numbered, *literal):
                path.write_bytes(b"fixture")
            self.assertCountEqual(video_player.find_video_sets(root).values(), (numbered, literal))

    def test_adjacent_numbered_preludes_do_not_create_a_phantom_trio(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            runs = [tuple(root / f"h{i}-{number}.mp4" for i in (1, 2, 3, 0)) for number in (11, 12, 13)]
            for path in (path for run in runs for path in run):
                path.write_bytes(b"fixture")
            self.assertCountEqual(video_player.find_video_sets(root).values(), runs)

    def test_numeric_suffixes_do_not_create_phantom_trios_or_hide_literal_text(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            runs = [tuple(root / f"h{i}-{run}.mp4" for i in (1, 2, 3)) for run in (11, 12, 13)]
            runs.append(tuple(root / f"z1-02{i}.mp4" for i in (1, 2, 3)))
            for run in runs:
                for path in run:
                    path.write_bytes(b"fixture")
            self.assertCountEqual(video_player.find_video_sets(root).values(), runs)

    def test_ramps_scale_to_the_display_time_while_h2_repeats_at_its_own_tempo(self):
        self.assertEqual(video_player.source_time(2.0, 10.0, 4.0), 5.0)
        self.assertEqual(video_player.source_time(4.0, 10.0, 4.0), 10.0)
        self.assertEqual(video_player.source_time(12.0, 10.0, 25.0, loop=True), 2.0)
