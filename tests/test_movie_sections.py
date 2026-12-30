from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from test_font_finish import read_video, write_video


class MovieSectionTests(unittest.TestCase):
    def test_chapter_offsets_and_reader_preserve_each_section(self):
        from fourier_drawing.movie_sections import join_sections, read_sections
        from fourier_drawing.video_player import VideoReader, find_video_sets

        with TemporaryDirectory() as work:
            folder = Path(work)
            clips = tuple(folder / f"source-{phase}.mp4" for phase in range(4))
            for phase, clip in enumerate(clips):
                left = 2 + phase * 6
                write_video(clip, [[(left, 4, left + 4, 14)]] * (phase + 2))
            movie = folder / "x.phases.mp4"
            join_sections(clips, movie)
            self.assertEqual(find_video_sets(folder)["x"], (movie,) * 4)
            sections = read_sections(movie)
            for phase, (start_frame, frame_count) in enumerate(((2, 3), (5, 4), (9, 5), (0, 2))):
                start, seconds = sections[phase]
                self.assertAlmostEqual(start, start_frame / 30, delta=0.001)
                self.assertAlmostEqual(seconds, frame_count / 30, delta=0.002)
                reader = VideoReader(movie, section=(start, seconds))
                try:
                    first = reader.frame_at(0).to_ndarray(format="rgb24")
                    phase_number = (phase + 1) % 4
                    self.assertGreater(first[8, 3 + phase_number * 6, 0], 200)
                finally:
                    reader.close()

    def test_blended_single_frame_prelude_matches_development_and_keeps_all_frames(self):
        from fourier_drawing.movie_sections import join_sections

        with TemporaryDirectory() as work:
            folder = Path(work)
            clips = tuple(folder / f"source-{phase}.mp4" for phase in range(4))
            for phase, clip in enumerate(clips):
                left = 2 + phase * 6
                write_video(clip, [[(left, 4, left + 4, 14)]])
            movie = folder / "x.phases.mp4"
            join_sections(clips, movie, blend_intro=True)
            frames, _ = read_video(movie)
            self.assertEqual(len(frames), 4)
            np.testing.assert_array_equal(frames[0], frames[1])
            self.assertGreater(frames[2][8, 15, 0], 200)
            self.assertGreater(frames[3][8, 21, 0], 200)
