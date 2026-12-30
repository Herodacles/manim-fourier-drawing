"""Discover rendered fonts, including earlier Unicode-folder layouts."""

from dataclasses import dataclass
import os
from pathlib import Path
import re

from .movie_sections import section_movie_name
from .video_player import find_video_sets


_CODEPOINT = re.compile(r"U\+([0-9A-Fa-f]{4,6})")
_RUN = re.compile(r"1-([0-9]+)\.mp4\Z")


@dataclass(frozen=True, slots=True)
class FontGlyph:
    character: str
    files: tuple[Path, ...]


@dataclass(frozen=True, slots=True)
class FontCollection:
    directory: Path
    label: str
    glyphs: tuple[FontGlyph, ...]


def _glyph_directory(name):
    match = _CODEPOINT.fullmatch(name)
    if match is None:
        return None
    value = int(match[1], 16)
    if value > 0x10FFFF or 0xD800 <= value <= 0xDFFF:
        return None
    return chr(value)


def _run_order(files):
    movie = section_movie_name(files[0])
    if movie is not None:
        return int(movie[1] or "1"), True
    match = _RUN.search(files[0].name)
    return (int(match[1]) if match else 1), False


def discover_collections(root: Path) -> tuple[FontCollection, ...]:
    collections = []
    for folder, children, _ in os.walk(root):
        directory = Path(folder)
        glyph_dirs = {}
        visible_children = []
        for child in children:
            if child.startswith("."):
                continue
            character = _glyph_directory(child)
            if character is None:
                visible_children.append(child)
            else:
                glyph_dirs[directory / child] = character
        children[:] = sorted(visible_children)
        if not glyph_dirs:
            continue

        latest = {}
        for files in find_video_sets(directory).values():
            path = files[0].parent
            if path in glyph_dirs and (path not in latest or _run_order(files) > _run_order(latest[path])):
                latest[path] = files
        glyphs = tuple(
            FontGlyph(glyph_dirs[path], files)
            for path, files in sorted(latest.items(), key=lambda entry: glyph_dirs[entry[0]])
        )
        if glyphs:
            label = " / ".join(directory.relative_to(root).parts) or directory.name
            collections.append(FontCollection(directory, label, glyphs))
    return tuple(sorted(collections, key=lambda collection: collection.label.casefold()))
