from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import shutil
import unittest

import av
from PIL import Image, ImageDraw

from fourier_drawing.font_collections import FontGlyph
from fourier_drawing.font_gallery import _decode_clip, _positions
from test_font_finish import write_chaptered_video


class FontGalleryTests(unittest.TestCase):
    def test_sample_preserves_repetition_order_and_unavailable_characters(self):
        a = Path("a2.mp4")
        b = Path("b2.mp4")
        glyphs = (
            FontGlyph("A", (Path("a1.mp4"), a, Path("a3.mp4"))),
            FontGlyph("B", (Path("b1.mp4"), b, Path("b3.mp4"))),
        )

        self.assertEqual(_positions(glyphs, ""), (("A", a), ("B", b)))
        self.assertEqual(_positions(glyphs, "BA BÉ"), (("B", b), ("A", a), (" ", None), ("B", b), ("É", None)))

    def test_clip_preserves_aspect_ratio_and_loops_distinct_frames(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "h2.mp4"
            with av.open(str(path), mode="w") as container:
                stream = container.add_stream("libx264", rate=12)
                stream.codec_context.width, stream.codec_context.height = 96, 48
                stream.codec_context.pix_fmt = "yuv420p"
                for index in range(12):
                    color = "red" if index < 6 else "blue"
                    frame = av.VideoFrame.from_image(Image.new("RGB", (96, 48), color))
                    container.mux(stream.encode(frame))
                container.mux(stream.encode())

            preview = _decode_clip(path, Event())

        self.assertIsNotNone(preview)
        early = preview.frame_at(0.1)
        late = preview.frame_at(0.9)
        with Image.open(BytesIO(early)) as first_image, Image.open(BytesIO(late)) as later_image:
            width, height = first_image.size
            self.assertLess(width, 96)
            self.assertEqual(width, 2 * height)
            red, _, blue = first_image.getpixel((width // 2, height // 2))
            self.assertGreater(red, blue)
            red, _, blue = later_image.getpixel((width // 2, height // 2))
            self.assertGreater(blue, red)
        self.assertEqual(early, preview.frame_at(1.1))

    def test_invalid_clip_can_be_skipped(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "h2.mp4"
            path.write_bytes(b"not a video")
            self.assertIsNone(_decode_clip(path, Event()))

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required")
    def test_chaptered_preview_uses_only_h2_frames_for_loop_and_width(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "a.phases.mp4"
            full = [[(0, 0, 32, 24)]] * 3
            narrow = [[(10, 8, 14, 14)]] * 2
            write_chaptered_video(path, [full, full, narrow, full])
            preview = _decode_clip(path, Event(), trim=True)
        self.assertIsNotNone(preview)
        self.assertAlmostEqual(preview.duration, 2 / 30, delta=0.001)
        self.assertEqual(preview.width, 4)
        self.assertEqual(preview.times[0], 0)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required")
    def test_collection_selects_latest_chaptered_run_across_layouts(self):
        from fourier_drawing.font_collections import discover_collections

        with TemporaryDirectory() as temporary:
            directory = Path(temporary) / "Example"
            glyph = directory / "U+0041"
            glyph.mkdir(parents=True)
            frames = [[(10, 8, 14, 14)]] * 2
            for part in range(1, 4):
                (glyph / f"a{part}-02.mp4").touch()
            newest = glyph / "a.phases-03.mp4"
            write_chaptered_video(glyph / "a.phases.mp4", [frames] * 4)
            write_chaptered_video(newest, [frames] * 4)
            collection, = discover_collections(directory)
            self.assertEqual(collection.glyphs[0].files, (newest,) * 4)

    def test_preview_removes_side_margins_without_moving_frames(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "h2.mp4"
            with av.open(str(path), mode="w") as container:
                stream = container.add_stream("libx264", rate=8)
                stream.codec_context.width, stream.codec_context.height = 64, 48
                stream.codec_context.pix_fmt = "yuv420p"
                stream.codec_context.options = {"crf": "0"}
                for index in range(8):
                    image = Image.new("RGB", (64, 48))
                    left = 20 if index < 4 else 26
                    ImageDraw.Draw(image).rectangle((left, 10, left + 9, 37), fill="white")
                    container.mux(stream.encode(av.VideoFrame.from_image(image)))
                container.mux(stream.encode())

            preview = _decode_clip(path, Event(), trim=True)

        first = Image.open(BytesIO(preview.frame_at(0.1)))
        second = Image.open(BytesIO(preview.frame_at(0.6)))
        self.assertEqual(first.size, (16, 48))
        self.assertEqual(second.size, first.size)
        self.assertEqual(first.getbbox()[0], 0)
        self.assertEqual(second.getbbox()[0], 6)
