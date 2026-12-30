import gzip
from fcntl import LOCK_EX, flock
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import av
import numpy as np


def write_video(path, boxes):
    frames = np.zeros((len(boxes), 24, 32, 3), dtype=np.uint8)
    for frame, frame_boxes in zip(frames, boxes, strict=True):
        for left, top, right, bottom in frame_boxes:
            frame[top:bottom, left:right] = 255
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "rawvideo", "-pixel_format", "rgb24",
        "-video_size", "32x24", "-framerate", "30", "-i", "-",
        "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", str(path),
    ], input=frames.tobytes(), check=True)


def write_chaptered_video(path, sections):
    source = path.with_suffix(".source.mp4")
    write_video(source, [boxes for frames in sections for boxes in frames])
    metadata = [";FFMETADATA1"]
    start = 0
    titles = ("h0 Fourier", "h1 Aufbau", "h2 Anzeige", "h3 Abklingen")
    for title, frames in zip(titles, sections, strict=True):
        end = start + len(frames)
        metadata.extend(("[CHAPTER]", "TIMEBASE=1/30", f"START={start}", f"END={end}", f"title={title}"))
        start = end
    subprocess.run([
        "ffmpeg", "-v", "error", "-i", str(source), "-f", "ffmetadata", "-i", "-",
        "-map", "0:v", "-map_chapters", "1", "-c", "copy", str(path),
    ], input="\n".join(metadata), text=True, check=True)
    source.unlink()


def read_video(path):
    with av.open(path) as container:
        stream = container.streams.video[0]
        frames = [frame.to_ndarray(format="rgb24") for frame in container.decode(stream)]
        return frames, stream.duration * stream.time_base


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required")
class FontFinishTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.fonts = Path(temporary.name) / "fonts"
        series = self.fonts / "Example"
        glyphs = []
        for character, first, final in (
            ("A", (10, 8, 14, 14), (16, 8, 20, 14)),
            ("B", (8, 4, 12, 18), (8, 4, 12, 18)),
        ):
            directory = series / f"U+{ord(character):04X}"
            directory.mkdir(parents=True)
            files = tuple(directory / f"{character.lower()}{part}.mp4" for part in (1, 2, 3, 0))
            write_video(files[0], [[first], [final]])
            write_video(files[1], [[first], [final], [first]])
            write_video(files[2], [[final], [first]])
            write_video(files[3], [[(0, 0, 4, 4), (28, 20, 32, 24)]] * 2)
            glyphs.append(SimpleNamespace(character=character, files=files))
        self.collection = SimpleNamespace(directory=series, label="Example", glyphs=tuple(glyphs))
        self.original_sidecar = glyphs[0].files[0].with_suffix(".live.json.gz")
        with gzip.open(self.original_sidecar, "wt", encoding="utf-8") as file:
            json.dump({
                "version": 1, "pixel_size": [32, 24], "view_size": [16, 12], "style": {},
                "contours": [[[0, 0], [1, 1]]],
                "fill_geometry": [[[[0, 0], [1, 1], [1, 1], [0, 0]]]],
            }, file)

    def finish(self, mode="crop", *, progress=lambda _: None, is_stopped=lambda: False, report=None):
        from fourier_drawing.font_finish import finish_collection

        return finish_collection(
            self.collection, self.fonts, mode=mode, size=(40, 40), padding=2,
            progress=progress, is_stopped=is_stopped, report=report,
        )

    def test_crop_uses_every_frame_and_preserves_playback_and_intro(self):
        output = self.finish()
        self.assertEqual(output.parent, self.fonts / "Endfonts")
        clips = output / "U+0041"
        build, duration = read_video(clips / "a1.mp4")
        loop, loop_duration = read_video(clips / "a2.mp4")
        reverse, reverse_duration = read_video(clips / "a3.mp4")
        intro, intro_duration = read_video(clips / "a0.mp4")
        other, _ = read_video(output / "U+0042" / "b1.mp4")
        self.assertEqual(build[0].shape, (18, 14, 3))
        self.assertEqual(other[0].shape, (18, 8, 3))
        self.assertGreater(build[0][7, 3, 0], 200)
        self.assertGreater(build[1][7, 9, 0], 200)
        np.testing.assert_array_equal(loop[0], loop[-1])
        np.testing.assert_array_equal(build, reverse[::-1])
        for file, length in zip(self.collection.glyphs[0].files, (duration, loop_duration, reverse_duration, intro_duration)):
            self.assertEqual(read_video(file)[1], length)
        self.assertEqual(intro[0].shape, build[0].shape)
        self.assertGreater(intro[0][4:8, :3].max(), 200)
        self.assertGreater(intro[0][10:15, -3:].max(), 200)

    def test_crop_and_resize_chaptered_movie_preserve_each_section(self):
        glyph = self.collection.glyphs[0]
        path = glyph.files[0].with_name("a.phases-02.mp4")
        intro = [[(0, 0, 4, 4), (28, 20, 32, 24)]] * 2
        build = [[(10, 8, 14, 14)], [(16, 8, 20, 14)]]
        loop = [build[0], build[1], build[0]]
        write_chaptered_video(path, [intro, build, loop, list(reversed(build))])
        sidecar = path.with_suffix(".live.json.gz")
        with gzip.open(self.original_sidecar, "rt", encoding="utf-8") as file:
            geometry = json.load(file)
        geometry["fourier_contours"] = [[[0, 0, 0], [1, 0.1, 0.2]]]
        with gzip.open(sidecar, "wt", encoding="utf-8") as file:
            json.dump(geometry, file)
        self.collection.glyphs = (SimpleNamespace(character="A", files=(path,) * 4),)
        for mode, expected_shape in (("crop", (10, 14, 3)), ("scale", (40, 40, 3))):
            updates = []
            directory = self.finish(mode, report=updates.append) / "U+0041"
            self.assertEqual(updates[-1].completed, updates[-1].total)
            self.assertEqual(updates[-1].exported, 1)
            self.assertEqual(updates[-1].export_total, 1)
            target = directory / path.name
            self.assertEqual({entry.name for entry in directory.iterdir()}, {path.name, sidecar.name})
            frames, _ = read_video(target)
            self.assertEqual(len(frames), 9)
            self.assertEqual(frames[0].shape, expected_shape)
            np.testing.assert_array_equal(frames[1], frames[2])
            np.testing.assert_array_equal(frames[2:4], frames[7:][::-1])
            np.testing.assert_array_equal(frames[4], frames[6])
            self.assertTrue(np.all(frames[0][len(frames[0]) // 2] == 0))
            with av.open(target) as container:
                self.assertEqual([chapter["metadata"]["title"][:2] for chapter in container.chapters()],
                                 ["h0", "h1", "h2", "h3"])
            with gzip.open(directory / sidecar.name, "rt", encoding="utf-8") as file:
                transformed = json.load(file)
            self.assertEqual(transformed["fourier_contours"][0][0][1:], transformed["contours"][0][0])
            self.assertEqual(transformed["fourier_contours"][0][1], [1, 0.1, 0.2])

    def test_font_pair_exports_baseline_aligned_blocks_and_proportional_web_movies(self):
        from fourier_drawing.font_finish import finish_collection_font_pair

        self.original_sidecar.unlink()
        metrics = {
            "A": SimpleNamespace(x_min=0, y_min=0, x_max=500, y_max=800, advance=550),
            "B": SimpleNamespace(x_min=20, y_min=-400, x_max=300, y_max=400, advance=340),
            " ": SimpleNamespace(x_min=0, y_min=0, x_max=0, y_max=0, advance=200),
        }
        with patch("fourier_drawing.font_finish.load_collection_metrics", return_value=("Example", metrics)):
            output = finish_collection_font_pair(self.collection, self.fonts, padding=2,
                                                 progress=lambda _: None, is_stopped=lambda: False)
        proportional = json.loads((output / "Font" / "font-metrics.json").read_text())
        fixed = json.loads((output / "32x32" / "font-metrics.json").read_text())
        self.assertEqual(proportional["baseline_px"], fixed["baseline_px"])
        self.assertNotEqual(proportional["glyphs"]["A"]["width_px"], proportional["glyphs"]["B"]["width_px"])
        self.assertNotEqual(proportional["glyphs"]["A"]["advance_px"], proportional["glyphs"]["B"]["advance_px"])
        self.assertGreater(proportional["glyphs"][" "]["advance_px"], 0)
        baseline = fixed["baseline_px"]
        for char, entry in fixed["glyphs"].items():
            if char.isspace():
                continue
            self.assertEqual((entry["width_px"], entry["height_px"], entry["advance_px"]), (32, 32, 32))
            movie = output / "32x32" / entry["phases"]["h2"]["src"]
            with av.open(movie) as container:
                video = container.streams.video[0]
                self.assertIn(video.codec_context.profile, {"High", "Main", "Baseline", "Constrained Baseline"})
            phase = entry["phases"]["h2"]
            self.assertEqual(len(tuple(movie.parent.glob("*.mp4"))), 1)
            with av.open(movie) as container:
                frames = [frame.to_ndarray(format="rgb24") for frame in container.decode(video=0)
                          if phase["start"] <= frame.time < phase["start"] + phase["duration"] - 1e-6]
            rows, columns = np.nonzero(np.maximum.reduce(frames)[:, :, 0] > 64)
            self.assertLessEqual(abs(float(columns.min() + columns.max()) / 2 - 15.5), 1.0)
            if char == "A":
                self.assertLess(rows.max(), baseline + 1)
            else:
                self.assertGreater(rows.max(), baseline + 1)

    def test_scale_uses_one_canvas_and_shared_scale(self):
        output = self.finish("scale")
        first, _ = read_video(output / "U+0041" / "a1.mp4")
        other, _ = read_video(output / "U+0042" / "b1.mp4")
        self.assertEqual(first[0].shape, (40, 40, 3))
        self.assertEqual(other[0].shape, (40, 40, 3))
        self.assertLessEqual(abs(np.count_nonzero(first[0][20, :, 0] > 128)
                                 - np.count_nonzero(other[0][20, :, 0] > 128)), 1)
        self.assertEqual(int(np.count_nonzero(other[0][:, 20, 0] > 128)), 36)

    def test_export_sizes_share_one_scan_and_count_every_clip(self):
        from fourier_drawing import font_finish

        updates = []
        with patch.object(font_finish, "_scan", wraps=font_finish._scan) as scan:
            output = font_finish.finish_collection_sizes(
                self.collection, self.fonts, sizes=((516, 516), (32, 32)), padding=2,
                progress=lambda _: None, report=updates.append, is_stopped=lambda: False,
            )
        self.assertEqual(scan.call_count, 2)
        self.assertEqual(output.parent, self.fonts / "Endfonts")
        self.assertEqual({folder.name for folder in output.iterdir()}, {"516x516", "32x32"})
        for size in (516, 32):
            for glyph in self.collection.glyphs:
                clips = output / f"{size}x{size}" / f"U+{ord(glyph.character):04X}"
                for file in glyph.files:
                    frames, _ = read_video(clips / file.name)
                    self.assertEqual(frames[0].shape, (size, size, 3))
        self.assertEqual({update.total for update in updates}, {22})
        self.assertEqual({update.export_total for update in updates}, {16})
        self.assertEqual(updates[-1].exported, 16)
        self.assertEqual(list(dict.fromkeys(update.completed for update in updates)), list(range(23)))
        self.assertTrue(any("Größe 1/2 · 516 × 516" in update.message for update in updates))
        self.assertTrue(any("Größe 2/2 · 32 × 32" in update.message for update in updates))

    def test_cancel_during_second_size_leaves_no_collection(self):
        from fourier_drawing import font_finish

        stopped = False

        def report(update):
            nonlocal stopped
            if update.message.startswith("Größe 2/2"):
                stopped = True

        result = font_finish.finish_collection_sizes(
            self.collection, self.fonts, sizes=((64, 64), (32, 32)), padding=2,
            progress=lambda _: None, report=report, is_stopped=lambda: stopped,
        )
        self.assertIsNone(result)
        self.assertTrue(stopped)
        self.assertEqual(list((self.fonts / "Endfonts").iterdir()), [])

    def test_live_geometry_moves_with_the_crop_and_reexports_to_new_directory(self):
        output = self.finish()
        sidecar = output / "U+0041" / self.original_sidecar.name
        with gzip.open(sidecar, "rt", encoding="utf-8") as file:
            geometry = json.load(file)
        self.assertEqual(geometry["pixel_size"], [14, 18])
        self.assertEqual(geometry["view_size"], [7, 9])
        self.assertEqual(geometry["contours"][0][0], [0.5, -0.5])
        self.assertEqual(geometry["fill_geometry"][0][0][0], [0.5, -0.5])
        self.assertNotEqual(output, self.finish())
        with gzip.open(self.original_sidecar, "rt", encoding="utf-8") as file:
            self.assertEqual(json.load(file)["pixel_size"], [32, 24])

    def test_cancel_during_export_leaves_no_collection(self):
        stopped = False

        def progress(message):
            nonlocal stopped
            if message.startswith("Exportiere") and "2/2" in message:
                stopped = True

        self.assertIsNone(self.finish(progress=progress, is_stopped=lambda: stopped))
        self.assertTrue(stopped)
        self.assertEqual(list((self.fonts / "Endfonts").iterdir()), [])

    def _open_partial_source(self):
        from fourier_drawing.font_collections import discover_collections

        partial = self.fonts / "Teilfonts" / "Example"
        partial.parent.mkdir()
        self.collection.directory.rename(partial)
        self.collection, = discover_collections(partial)
        return partial

    def test_export_follows_a_series_promoted_after_its_selection(self):
        partial = self._open_partial_source()
        complete = self.fonts / "Fertige Fonts" / partial.name
        complete.parent.mkdir()
        partial.rename(complete)
        result = self.finish()
        self.assertTrue((result / "U+0041" / "a1.mp4").is_file())

    def test_a_running_render_cannot_move_a_series_during_its_export(self):
        partial = self._open_partial_source()
        with (partial.parent / ".Example.lock").open("a") as lock:
            flock(lock, LOCK_EX)
            with self.assertRaisesRegex(ValueError, "gerade gerendert"):
                self.finish()
