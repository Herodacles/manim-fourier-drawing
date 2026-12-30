from pathlib import Path
import tempfile
import unittest

from fourier_drawing.preview import next_output_clips, next_output_set, next_output_stem, safe_output_stem


class PreviewOutputTests(unittest.TestCase):
    def test_text_keeps_its_case_and_spaces(self):
        self.assertEqual(safe_output_stem("H"), "H")
        self.assertEqual(safe_output_stem("Mein H"), "Mein H")

    def test_input_cannot_escape_the_output_folder(self):
        self.assertEqual(safe_output_stem("../H\\Name"), "_H_Name")
        self.assertEqual(safe_output_stem("   "), "Fourier")

    def test_repeated_renders_continue_the_numbering(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            self.assertEqual(next_output_stem(folder, "H"), "H")
            (folder / "H.mp4").write_bytes(b"first")
            self.assertEqual(next_output_stem(folder, "H"), "H-02")
            (folder / "H-04.mp4").write_bytes(b"fourth")
            (folder / "Andere-50.mp4").write_bytes(b"other")
            self.assertEqual(next_output_stem(folder, "H"), "H-05")
            self.assertEqual((folder / "H.mp4").read_bytes(), b"first")

    def test_leftover_live_geometry_reserves_its_number(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            (folder / "a1-04.live.json.gz").write_bytes(b"geometry")
            self.assertEqual(next_output_set(folder, "A"), ("a1-05", "a2-05", "a3-05"))

    def test_prelude_reserves_the_same_run_number_as_the_other_clips(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            (folder / "h0-03.mp4").write_bytes(b"intro")
            self.assertEqual(next_output_clips(folder, "H"), ("h0-04", "h1-04", "h2-04", "h3-04"))
            self.assertEqual(next_output_set(folder, "H"), ("h1-04", "h2-04", "h3-04"))


if __name__ == "__main__":
    unittest.main()
