"""Project output folders for the render and font tools."""

from pathlib import Path
from unicodedata import normalize


COMPLETE_FONTS = "Fertige Fonts"
PARTIAL_FONTS = "Teilfonts"
SINGLE_TEXT = "Einzeltext"
SINGLE_GLYPH = "Einzelzeichen"
FINAL_FONTS = "Endfonts"


def ensure_output_folders(root: Path) -> None:
    for folder in (COMPLETE_FONTS, PARTIAL_FONTS, SINGLE_TEXT, SINGLE_GLYPH, FINAL_FONTS):
        (root / folder).mkdir(parents=True, exist_ok=True)


def single_output_directory(root: Path, text: str) -> Path:
    character_count = len(normalize("NFC", text.strip()))
    return root / (SINGLE_GLYPH if character_count == 1 else SINGLE_TEXT)


def series_lock_path(root: Path, relative: Path) -> Path:
    return root / PARTIAL_FONTS / relative.parent / f".{relative.name}.lock"
