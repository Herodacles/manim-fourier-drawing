"""Read outlines and glyph metrics for the selected installed font face."""

from contextlib import contextmanager
import json
import sys

from fontTools.agl import toUnicode
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.filterPen import ContourFilterPen
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.t1Lib import T1Font
from fontTools.ttLib import TTFont


class OutlineContours(ContourFilterPen):
    def filterContour(self, contour):
        # A move followed by a close is an anchor, not a drawable contour.
        return contour if len(contour) > 2 else []


def _draw_outline(glyph, glyphs, pen):
    outline = DecomposingRecordingPen(glyphs)
    glyph.draw(outline)
    outline.replay(OutlineContours(pen))


def _paths(cmap, glyphs):
    for codepoint, name in sorted(cmap.items()):
        pen = SVGPathPen(glyphs)
        _draw_outline(glyphs[name], glyphs, pen)
        path = pen.getCommands()
        if path:
            yield codepoint, path


@contextmanager
def _font_glyph_set(path, index, format_name):
    if format_name == "Type 1":
        glyphs = T1Font(path).getGlyphSet()
        cmap = {}
        for name in glyphs:
            character = toUnicode(name)
            if len(character) == 1:
                cmap.setdefault(ord(character), name)
        yield cmap, glyphs
        return

    face = index & 0xFFFF
    instance = index >> 16
    # Font collections use the low bits for the face and the high bits for a named instance.
    with TTFont(path, fontNumber=face) as font:
        location = font["fvar"].instances[instance - 1].coordinates if instance else None
        yield font.getBestCmap() or {}, font.getGlyphSet(location=location)


def export_paths(path, index, format_name):
    with _font_glyph_set(path, index, format_name) as (cmap, glyphs):
        return dict(_paths(cmap, glyphs))


def export_metrics(path, index, format_name, codepoints):
    result = {}
    with _font_glyph_set(path, index, format_name) as (cmap, glyphs):
        for codepoint in codepoints:
            name = cmap.get(codepoint)
            if name is None:
                continue
            glyph = glyphs[name]
            pen = BoundsPen(glyphs)
            _draw_outline(glyph, glyphs, pen)
            result[chr(codepoint)] = {
                "font_bounds": pen.bounds or (0, 0, 0, 0),
                "font_advance": glyph.width,
            }
    return result


if __name__ == "__main__":
    font_path, font_index, font_format, *mode = sys.argv[1:]
    if mode == ["--metrics"]:
        print(json.dumps(export_metrics(font_path, int(font_index), font_format, json.load(sys.stdin))))
    else:
        print(json.dumps(export_paths(font_path, int(font_index), font_format)))
