"""Recover a rendered collection's original glyph metrics in font units."""

from dataclasses import dataclass
from importlib.util import find_spec
import json
import math
from pathlib import Path
import re
import subprocess
import sys

from .font_batch import _match_font, font_families
from .font_collections import FontCollection
from .output_folders import COMPLETE_FONTS, FINAL_FONTS, PARTIAL_FONTS, SINGLE_GLYPH, SINGLE_TEXT
from .preview import safe_output_stem


FONT_METRICS_FILE = "font-metrics.json"
_SIZE = re.compile(r"[1-9][0-9]*x[1-9][0-9]*")


@dataclass(frozen=True, slots=True)
class GlyphMetrics:
    """Outline bounds and advance in original font units, with the baseline at y=0."""

    x_min: float
    y_min: float
    x_max: float
    y_max: float
    advance: float


def _source_stem(directory: Path, fonts_root: Path) -> str:
    unknown_family = "Für diese Schriftserie ist die ursprüngliche Schriftfamilie unbekannt."
    try:
        parts = directory.resolve().relative_to(fonts_root.resolve()).parts
    except ValueError as exc:
        raise ValueError(unknown_family) from exc
    if parts and parts[0] in {COMPLETE_FONTS, PARTIAL_FONTS}:
        parts = parts[1:]
    elif parts and parts[0] in {FINAL_FONTS, SINGLE_GLYPH, SINGLE_TEXT}:
        raise ValueError(unknown_family)
    if len(parts) not in {2, 3} or _SIZE.fullmatch(parts[1]) is None:
        raise ValueError(unknown_family)
    return parts[0]


def _exact_outline(stem: str) -> tuple[str, str, str, str]:
    family, file_path, index, format_name, outline = _match_font(stem)
    if family.casefold() != stem.casefold():
        # Batch output folder names may contain replacements for path punctuation.
        candidates = [name for name in font_families() if safe_output_stem(name).casefold() == stem.casefold()]
        if len(candidates) != 1:
            raise ValueError(f"Die ursprüngliche Schriftfamilie „{stem}“ konnte nicht eindeutig gefunden werden.")
        name = candidates[0]
        family, file_path, index, format_name, outline = _match_font(name)
        if family.casefold() != name.casefold():
            raise ValueError(f"Die ursprüngliche Schriftfamilie „{name}“ wurde nicht gefunden.")
    if outline != "True":
        raise ValueError(f"Die Schrift „{family}“ enthält keine Vektorkonturen.")
    return family, file_path, index, format_name


def _installed_metrics(stem, characters):
    family, file_path, index, format_name = _exact_outline(stem)
    # Match the render helper when FontTools is installed only for the system Python.
    python = sys.executable if find_spec("fontTools") is not None else "/usr/bin/python3"
    helper = Path(__file__).with_name("font_outlines.py")
    try:
        exported = subprocess.check_output(
            [python, "-B", str(helper), file_path, index, format_name, "--metrics"],
            input=json.dumps([ord(character) for character in characters | {" "}]),
            text=True,
            stderr=subprocess.PIPE,
        )
    except subprocess.CalledProcessError as exc:
        message = exc.stderr.strip().splitlines()[-1] if exc.stderr and exc.stderr.strip() else str(exc)
        raise ValueError(f"{family}: {message}") from exc
    return family, json.loads(exported)


def _saved_metrics(path: Path):
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        family, entries = saved["source_family"], saved["glyphs"]
        if not isinstance(family, str) or not family.strip() or not isinstance(entries, dict):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"Die Schriftmetriken in „{path.name}“ sind ungültig.") from exc
    return family, entries


def _glyph_metrics(family, character, entry):
    try:
        bounds = entry["font_bounds"]
        if not isinstance(bounds, list) or len(bounds) != 4:
            raise ValueError
        values = [*bounds, entry["font_advance"]]
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
            raise ValueError
        metrics = GlyphMetrics(*values)
        if metrics.x_min > metrics.x_max or metrics.y_min > metrics.y_max:
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"Ungültige Schriftmetriken für U+{ord(character):04X} in „{family}“.") from exc
    return metrics


def load_collection_metrics(collection: FontCollection, fonts_root: Path) -> tuple[str, dict[str, GlyphMetrics]]:
    """Read metrics for the collection's glyphs and its space character, if available."""
    manifest = collection.directory / FONT_METRICS_FILE
    characters = {glyph.character for glyph in collection.glyphs}
    if manifest.is_file():
        family, entries = _saved_metrics(manifest)
    else:
        family, entries = _installed_metrics(_source_stem(collection.directory, fonts_root), characters)
    if " " in entries:
        characters.add(" ")
    missing = characters - entries.keys()
    if missing:
        codepoint = ord(min(missing))
        raise ValueError(f"Für U+{codepoint:04X} fehlen die ursprünglichen Schriftmetriken in „{family}“.")
    return family, {character: _glyph_metrics(family, character, entries[character]) for character in sorted(characters)}
