"""Trim or resize rendered glyph collections without changing their sources."""

from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from fcntl import LOCK_EX, LOCK_NB, LOCK_SH, flock
import gzip
from itertools import count
import json
import math
import os
from pathlib import Path
from shutil import copyfile, which
import subprocess
from tempfile import TemporaryDirectory
import zlib

import av
import numpy as np

from .font_collections import FontCollection, FontGlyph, discover_collections
from .font_metrics import FONT_METRICS_FILE, load_collection_metrics
from .live_export import sidecar_path
from .live_glyph import LiveStyle
from .movie_sections import is_section_movie, join_sections, read_sections
from .output_folders import COMPLETE_FONTS, FINAL_FONTS, PARTIAL_FONTS, series_lock_path
from .preview import safe_output_stem


# Ignore low-level codec noise around the black background, including in the
# chroma channels. The foreground can be dark or saturated, so check RGB.
_BLACK_THRESHOLD = 8
_FONT_HEIGHT = 32
_WEB_EXAMPLES = ("Animierter-Font-Beispiel.html", "WEBFONT-ANLEITUNG.md")


class _Stopped(Exception):
    pass


def _check_stop(is_stopped: Callable[[], bool]) -> None:
    if is_stopped():
        raise _Stopped


@dataclass(frozen=True, slots=True)
class ExportProgress:
    completed: int
    total: int
    message: str
    exported: int
    export_total: int


@dataclass(frozen=True)
class _Bounds:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def size(self) -> tuple[int, int]:
        return self.right - self.left, self.bottom - self.top

    def aligned(self, padding: int = 0):
        # yuv420p cropping and padding require even sizes and offsets.
        return _Bounds(
            (self.left - padding) // 2 * 2, (self.top - padding) // 2 * 2,
            (self.right + padding + 1) // 2 * 2, (self.bottom + padding + 1) // 2 * 2,
        )


@dataclass(frozen=True)
class _ScannedGlyph:
    glyph: FontGlyph
    source_size: tuple[int, int]
    visible: _Bounds | None
    sections: tuple[tuple[float, float], ...] | None = None


@dataclass(frozen=True)
class _Transform:
    source_size: tuple[int, int]
    crop: _Bounds
    scaled_size: tuple[int, int]
    canvas: tuple[int, int]
    offset: tuple[int, int] = (0, 0)

    def filter(self) -> str:
        width, height = self.crop.size
        precise = any(value % 2 for value in (*self.scaled_size, *self.offset))
        filters = ["format=yuv444p"] if precise else []
        filters.append(f"crop={width}:{height}:{self.crop.left}:{self.crop.top}:exact=1")
        if self.scaled_size != self.crop.size:
            scaled_width, scaled_height = self.scaled_size
            filters.append(f"scale={scaled_width}:{scaled_height}:flags=lanczos+accurate_rnd+bitexact")
        if self.scaled_size != self.canvas:
            canvas_width, canvas_height = self.canvas
            x, y = self.offset
            if precise:
                filters.append("format=yuv444p")
            filters.append(f"pad={canvas_width}:{canvas_height}:{x}:{y}:color=black")
        if precise:
            filters.append("format=yuv420p")
        return ",".join((*filters, "setsar=1"))


def _scan(
    glyph: FontGlyph, is_stopped: Callable[[], bool], clip_done: Callable[[Path], None],
) -> _ScannedGlyph:
    source_size = None
    sections = None
    if glyph.files and is_section_movie(glyph.files[0]):
        path = glyph.files[0]
        _check_stop(is_stopped)
        try:
            sections = read_sections(path)
        except av.FFmpegError as exc:
            raise ValueError(f"{path}: {exc}") from exc
    for part, path in enumerate(glyph.files[:3]):
        _check_stop(is_stopped)
        try:
            with av.open(path) as container:
                stream = next(iter(container.streams.video), None)
                if stream is None:
                    raise ValueError(f"{path.name} enthält keine Videospur.")
                codec = stream.codec_context
                codec.thread_type = "SLICE"
                width, height = codec.width, codec.height
                if source_size is None:
                    source_size = width, height
                    columns = np.zeros(width, dtype=bool)
                    rows = np.zeros(height, dtype=bool)
                if (width, height) != source_size or min(source_size) < 2 or width % 2 or height % 2:
                    raise ValueError(f"{path.name} hat keine passende gerade Bildgröße.")
                if sections is not None:
                    start, duration = sections[part]
                    start += float((stream.start_time or 0) * stream.time_base)
                    end = start + duration
                    container.seek(int(start / stream.time_base), stream=stream)
                has_frames = False
                for frame in container.decode(stream):
                    _check_stop(is_stopped)
                    if sections is not None:
                        if frame.time is None or frame.time < start - 1e-6:
                            continue
                        if frame.time >= end - 1e-6:
                            break
                    if (frame.width, frame.height) != source_size:
                        raise ValueError(f"{path.name} wechselt die Bildgröße.")
                    pixels = frame.to_ndarray(format="rgb24")
                    visible = pixels[:, :, 0] > _BLACK_THRESHOLD
                    visible |= pixels[:, :, 1] > _BLACK_THRESHOLD
                    visible |= pixels[:, :, 2] > _BLACK_THRESHOLD
                    columns |= visible.any(axis=0)
                    rows |= visible.any(axis=1)
                    has_frames = True
                if not has_frames:
                    raise ValueError(f"{path.name} enthält keine lesbaren Bilder.")
        except av.FFmpegError as exc:
            raise ValueError(f"{path}: {exc}") from exc
        clip_done(path)
    if source_size is None:
        raise ValueError(f"{glyph.character} enthält keine Videos.")
    x, y = np.flatnonzero(columns), np.flatnonzero(rows)
    visible = _Bounds(int(x[0]), int(y[0]), int(x[-1] + 1), int(y[-1] + 1)) if x.size else None
    return _ScannedGlyph(glyph, source_size, visible, sections)


def _trim(source_size: tuple[int, int], bounds: _Bounds) -> _Transform:
    width, height = source_size
    crop = _Bounds(max(0, bounds.left), max(0, bounds.top), min(width, bounds.right), min(height, bounds.bottom))
    return _Transform(source_size, crop, crop.size, bounds.size, (crop.left - bounds.left, crop.top - bounds.top))


def _even_size(length: float, limit: int) -> int:
    return min(limit, max(2, 2 * round(length / 2)))


def _fit(source_size: tuple[int, int], crop: _Bounds, canvas: tuple[int, int],
         scale: float, padding: int = 0) -> _Transform:
    scaled = tuple(_even_size(length * scale, target - 2 * padding)
                   for length, target in zip(crop.size, canvas, strict=True))
    offset = tuple((target - length) // 4 * 2 for target, length in zip(canvas, scaled, strict=True))
    return _Transform(source_size, crop, scaled, canvas, offset)


def _glyph_transforms(
    scanned: list[_ScannedGlyph], mode: str, size: tuple[int, int], padding: int,
) -> list[_Transform]:
    heights = {item.source_size[1] for item in scanned}
    if len(heights) != 1:
        raise ValueError("Die Schriftvideos haben unterschiedliche Bildhöhen.")
    visible = [item.visible for item in scanned if item.visible is not None]
    top = min((box.top for box in visible), default=0)
    bottom = max((box.bottom for box in visible), default=scanned[0].source_size[1])
    bounds = [
        _Bounds(item.visible.left if item.visible else 0, top,
                item.visible.right if item.visible else item.source_size[0], bottom)
        .aligned(padding if mode == "crop" else 0)
        for item in scanned
    ]
    if mode == "crop":
        return [_trim(item.source_size, box) for item, box in zip(scanned, bounds, strict=True)]
    max_width = max(box.size[0] for box in bounds)
    common_height = bounds[0].size[1]
    scale = min((size[0] - 2 * padding) / max_width, (size[1] - 2 * padding) / common_height)
    return [_fit(item.source_size, box, size, scale, padding) for item, box in zip(scanned, bounds, strict=True)]


def _source_outline(item):
    path = sidecar_path(item.glyph.files[0])
    width, height = item.source_size
    try:
        with gzip.open(path, "rt", encoding="utf-8") as file:
            geometry = json.load(file)
        if tuple(geometry["pixel_size"]) != item.source_size:
            raise ValueError("Bildmaße der Kontur stimmen nicht überein.")
        view_width, view_height = geometry["view_size"]
        if not all(math.isfinite(value) and value > 0 for value in (view_width, view_height)):
            raise ValueError("Ungültige Koordinaten der Kontur.")
        points = np.concatenate(geometry["contours"], axis=0)
        low, high = points.min(axis=0), points.max(axis=0)
        left = width * (0.5 + low[0] / view_width)
        right = width * (0.5 + high[0] / view_width)
        top = height * (0.5 - high[1] / view_height)
        bottom = height * (0.5 - low[1] / view_height)
        if not all(math.isfinite(value) for value in (left, top, right, bottom)):
            raise ValueError("Ungültige Koordinaten der Kontur.")
        return left, top, right, bottom
    except (OSError, EOFError, ValueError, TypeError, KeyError, IndexError, AttributeError,
            OverflowError, RecursionError, zlib.error):
        box = item.visible or _Bounds(0, 0, width, height)
        return box.left, box.top, box.right, box.bottom


@dataclass(frozen=True)
class _LetterInk:
    crop: _Bounds
    pixels_per_unit: float
    baseline: float
    outline_left: float


def _letter_ink(item, metric):
    left, top, right, bottom = _source_outline(item)
    font_height = metric.y_max - metric.y_min
    font_width = metric.x_max - metric.x_min
    if font_height > 0 and bottom > top:
        pixels_per_unit = (bottom - top) / font_height
    elif font_width > 0 and right > left:
        pixels_per_unit = (right - left) / font_width
    else:
        raise ValueError(f"U+{ord(item.glyph.character):04X} hat keine messbare Schriftkontur.")
    baseline = bottom + metric.y_min * pixels_per_unit
    width, height = item.source_size
    outline = _Bounds(math.floor(left), math.floor(top), math.ceil(right), math.ceil(bottom))
    visible = item.visible or outline
    crop = _Bounds(max(0, min(visible.left, outline.left)), max(0, min(visible.top, outline.top)),
                   min(width, max(visible.right, outline.right)), min(height, max(visible.bottom, outline.bottom)))
    if min(crop.size) < 1:
        raise ValueError(f"U+{ord(item.glyph.character):04X} hat keine sichtbare Kontur im Bild.")
    return _LetterInk(crop, pixels_per_unit, baseline, left)


def _font_layouts(scanned, metrics, padding):
    """Align the same typographic scale and integer baseline in both layouts."""
    ink = [_letter_ink(item, metrics[item.glyph.character]) for item in scanned]
    available = _FONT_HEIGHT - 2 * padding
    top = max(0, *((letter.baseline - letter.crop.top) / letter.pixels_per_unit for letter in ink))
    bottom = max(0, *((letter.crop.bottom - letter.baseline) / letter.pixels_per_unit for letter in ink))
    # Reserve one pixel per vertical edge for rasterizing the same baseline on every canvas.
    scale = (available - 2) / (top + bottom)
    fitted = []
    for letter in ink:
        width, height = letter.crop.size
        scaled_width, scaled_height = (max(1, round(length * scale / letter.pixels_per_unit))
                                       for length in (width, height))
        baseline = round((letter.baseline - letter.crop.top) * scaled_height / height)
        fitted.append((scaled_width, scaled_height, baseline))
    above = max(0, *(item[2] for item in fitted))
    below = max(0, *(height - baseline for _, height, baseline in fitted))
    baseline = (_FONT_HEIGHT - above - below) // 2 + above
    layouts = []
    for blocks, name in ((False, "Font"), (True, "32x32")):
        transforms, offsets = [], []
        for item, letter, (width, height, glyph_baseline) in zip(scanned, ink, fitted, strict=True):
            if blocks:
                width = min(width, available)
            image_width = _FONT_HEIGHT if blocks else (width + 2 * padding + 1) // 2 * 2
            x = (image_width - width) // 2
            y = baseline - glyph_baseline
            transforms.append(_Transform(item.source_size, letter.crop, (width, height),
                                         (image_width, _FONT_HEIGHT), (x, y)))
            metric = metrics[item.glyph.character]
            # Canvas left relative to the typesetting pen, including cropped glow and padding.
            offsets.append(metric.x_min * scale - (x + (letter.outline_left - letter.crop.left)
                                                    * width / letter.crop.size[0]))
        layouts.append((name, transforms, offsets))
    return layouts, baseline, scale


def _web_glyph(metric, transform, offset, phases, *, baseline, scale, blocks):
    width, height = transform.canvas if transform is not None else ((_FONT_HEIGHT if blocks else 0), _FONT_HEIGHT)
    return {
        "width_px": width, "height_px": height, "baseline_px": baseline,
        "advance_px": _FONT_HEIGHT if blocks else round(metric.advance * scale, 4),
        "offset_x_px": 0 if blocks else round(offset, 4),
        "font_bounds": [metric.x_min, metric.y_min, metric.x_max, metric.y_max],
        "font_advance": metric.advance, "phases": phases,
    }


def _web_phases(directory, series, files, movie):
    labels = ("h1", "h2", "h3", "h0")
    if movie is not None:
        relative = movie.relative_to(series).as_posix()
        return {label: {"src": relative, "start": start, "duration": duration}
                for label, (start, duration) in zip(labels, read_sections(movie), strict=True)}
    phases = {}
    for label, file in zip(labels, files):
        movie = directory / file.name
        with av.open(movie) as container:
            stream = container.streams.video[0]
            duration = float(stream.duration * stream.time_base) if stream.duration else (
                (container.duration or 0) / av.time_base
            )
        phases[label] = {"src": movie.relative_to(series).as_posix(), "start": 0, "duration": duration}
    return phases


def _intro_transform(path: Path, canvas: tuple[int, int]) -> _Transform:
    try:
        with av.open(path) as container:
            stream = next(iter(container.streams.video), None)
            if stream is None:
                raise ValueError(f"{path.name} enthält keine Videospur.")
            codec = stream.codec_context
            source_size = codec.width, codec.height
            if min(source_size) < 2:
                raise ValueError(f"{path.name} hat keine gültige Bildgröße.")
    except av.FFmpegError as exc:
        raise ValueError(f"{path}: {exc}") from exc
    scale = min(target / length for target, length in zip(canvas, source_size, strict=True))
    return _fit(source_size, _Bounds(0, 0, *source_size), canvas, scale)


def _encode(
    ffmpeg: str, source: Path, target: Path, transform: _Transform,
    is_stopped: Callable[[], bool], *, section: tuple[float, float] | None = None, web_safe=False,
) -> None:
    _check_stop(is_stopped)
    command = [ffmpeg, "-nostdin", "-v", "error", "-xerror"]
    filters = transform.filter()
    if section is not None:
        start, duration = section
        # The chapter reader aligns these times to the original video frame grid.
        command.extend(("-ss", f"{max(0, start - 1e-6):.9f}"))
        filters = f"trim=duration={duration:.9f},setpts=PTS-STARTPTS,{filters}"
    quality = ("-crf", "17", "-profile:v", "high") if web_safe else ("-crf", "0")
    command.extend((
        "-i", str(source), "-map", "0:v:0",
        *(("-map_chapters", "-1") if section is not None else ("-map", "0:a?")),
        "-filter_threads", "1",
        "-vf", filters, "-fps_mode", "passthrough", "-enc_time_base", "-1",
        "-c:v", "libx264", "-preset", "fast", *quality, "-pix_fmt", "yuv420p",
        "-c:a", "copy", "-movflags", "+faststart", str(target),
    ))
    with subprocess.Popen(command, stderr=subprocess.PIPE, text=True) as process:
        try:
            while True:
                _check_stop(is_stopped)
                try:
                    _, errors = process.communicate(timeout=0.15)
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
    if process.returncode:
        raise ValueError(f"{source}: {errors.strip() or 'FFmpeg konnte das Video nicht schreiben.'}")


def _copy_geometry(source: Path, target: Path, transform: _Transform) -> None:
    with gzip.open(source, "rt", encoding="utf-8") as file:
        data = json.load(file)
    if type(data["version"]) is not int or data["version"] != 1 or tuple(data["pixel_size"]) != transform.source_size:
        raise ValueError("Die Live-Geometrie passt nicht zum Quellvideo.")
    source_width, source_height = transform.source_size
    view_width, view_height = data["view_size"]
    if not all(math.isfinite(value) and value > 0 for value in (view_width, view_height)):
        raise ValueError("Die Live-Geometrie enthält ungültige Bildmaße.")
    canvas_width, canvas_height = transform.canvas
    crop_width, crop_height = transform.crop.size
    offset_x, offset_y = transform.offset
    scale_x = transform.scaled_size[0] / crop_width
    scale_y = transform.scaled_size[1] / crop_height
    # Keep the contour, stroke width and distances in their original units.
    # Recenter the coordinate origin at the center of the new video.
    units_x, units_y = view_width / source_width, view_height / source_height
    center_x = transform.crop.left + (canvas_width / 2 - offset_x) / scale_x
    center_y = transform.crop.top + (canvas_height / 2 - offset_y) / scale_y
    dx = (source_width / 2 - center_x) * units_x
    dy = (center_y - source_height / 2) * units_y
    for path in data["contours"]:
        for point in path:
            point[0] += dx
            point[1] += dy
    for member in data["fill_geometry"]:
        for path in member:
            for point in path:
                point[0] += dx
                point[1] += dy
    for coefficients in data.get("fourier_contours", ()):
        coefficients[0][1] += dx
        coefficients[0][2] += dy
    data["pixel_size"] = list(transform.canvas)
    data["view_size"] = [canvas_width * units_x / scale_x, canvas_height * units_y / scale_y]
    if "style" in data:
        style = data["style"]
        pearl_size = style.get("pearl_size", LiveStyle().pearl_size)
        style["pearl_size"] = pearl_size * min(transform.source_size) * math.sqrt(scale_x * scale_y) / min(transform.canvas)
    with gzip.open(target, "wt", encoding="utf-8") as file:
        json.dump(data, file, separators=(",", ":"), allow_nan=False)


def _publish(stage: Path, root: Path, name: str, is_stopped: Callable[[], bool]) -> Path:
    directory_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        flock(directory_fd, LOCK_EX)
        for number in count(1):
            _check_stop(is_stopped)
            target = root / (name if number == 1 else f"{name}-{number:02d}")
            if not os.path.lexists(target):
                return stage.rename(target)
    finally:
        os.close(directory_fd)


@contextmanager
def _stable_collection(collection, root):
    root = root.resolve()
    directory = collection.directory.resolve()
    for category, alternate in ((PARTIAL_FONTS, COMPLETE_FONTS), (COMPLETE_FONTS, PARTIAL_FONTS)):
        base = root / category
        if not directory.is_relative_to(base):
            continue
        relative = directory.relative_to(base)
        lock_path = series_lock_path(root, relative)
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("a") as lock:
            try:
                flock(lock, LOCK_SH | LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("Diese Schriftserie wird gerade gerendert. Starte den Zuschnitt nach ihrem Abschluss.") from exc
            for candidate in (directory, root / alternate / relative):
                current = next((item for item in discover_collections(candidate) if item.directory == candidate), None)
                if current is not None:
                    yield FontCollection(
                        candidate, " / ".join(candidate.relative_to(root).parts), current.glyphs,
                    )
                    return
            raise ValueError("Diese Schriftserie konnte nicht mehr gefunden werden.")
    yield collection


def finish_collection(
    collection: FontCollection,
    fonts_root: Path,
    *,
    mode: str,
    size: tuple[int, int],
    padding: int,
    progress: Callable[[str], None],
    is_stopped: Callable[[], bool],
    report: Callable[[ExportProgress], None] | None = None,
) -> Path | None:
    """Scan all glyph clips and atomically publish a new Endfonts collection."""
    return _finish(collection, fonts_root, mode, (size,), padding, progress, is_stopped, report, size_folders=False)


def finish_collection_sizes(
    collection: FontCollection,
    fonts_root: Path,
    *,
    sizes: tuple[tuple[int, int], ...],
    padding: int,
    progress: Callable[[str], None],
    is_stopped: Callable[[], bool],
    report: Callable[[ExportProgress], None] | None = None,
) -> Path | None:
    """Publish a group of fixed-size collections using one scan of the source."""
    return _finish(collection, fonts_root, "scale", sizes, padding, progress, is_stopped, report, size_folders=True)


def finish_collection_font_pair(collection, fonts_root, *, padding, progress, is_stopped, report=None):
    """Export proportional and 32 × 32 web layouts in one pass."""
    sizes = ((_FONT_HEIGHT, _FONT_HEIGHT),) * 2
    return _finish(collection, fonts_root, "font", sizes, padding, progress, is_stopped, report, size_folders=True)


def _finish(collection, fonts_root, mode, sizes, padding, progress, is_stopped, report, *, size_folders):
    if is_stopped():
        return None
    if mode not in {"crop", "scale", "font"} or type(padding) is not int or padding < 0:
        raise ValueError("Ungültiger Exportmodus oder Rand.")
    if mode == "scale":
        padding = (padding + 1) // 2 * 2
        if not sizes:
            raise ValueError("Bitte mindestens eine Zielgröße auswählen.")
        for size in sizes:
            if len(size) != 2 or any(type(value) is not int or value % 2 or value <= 2 * padding for value in size):
                raise ValueError("Breite und Höhe müssen gerade sein und Platz für den gewählten Rand lassen.")
        sizes = tuple(dict.fromkeys(sizes))

    if mode == "font" and padding > 14:
        raise ValueError("Für 32 × 32 Pixel darf der Rand höchstens 14 Pixel betragen.")

    with _stable_collection(collection, fonts_root) as current:
        return _export_collection(current, fonts_root, mode, sizes, padding, progress, is_stopped, report, size_folders)


def _export_collection(collection, fonts_root, mode, sizes, padding, progress, is_stopped, report, size_folders):
    if not collection.glyphs:
        raise ValueError("Die Schriftserie enthält keine vollständigen Zeichenvideos.")
    ffmpeg = which("ffmpeg")
    if ffmpeg is None:
        raise ValueError("FFmpeg wurde nicht gefunden.")
    font_export = mode == "font"
    movie_count = sum(len(glyph.files) == 4 and (font_export or is_section_movie(glyph.files[0]))
                      for glyph in collection.glyphs)
    clip_count = sum(len(glyph.files) for glyph in collection.glyphs)
    export_total = len(sizes) * (clip_count - 3 * movie_count)
    total = len(sizes) * (clip_count + movie_count) + sum(len(glyph.files[:3]) for glyph in collection.glyphs)
    completed = exported = 0

    def update(message, *, advance=False, encoded=False):
        nonlocal completed, exported
        completed += int(advance)
        exported += int(encoded)
        if report is not None:
            report(ExportProgress(completed, total, message, exported, export_total))

    try:
        _check_stop(is_stopped)
        if font_export:
            update("Grundlinien und Zeichenmaße werden aus der Schrift gelesen …")
            family, metrics = load_collection_metrics(collection, fonts_root)
        update("Konturen werden ermittelt …")
        scanned = []
        glyph_count = len(collection.glyphs)
        for index, glyph in enumerate(collection.glyphs, 1):
            codepoint = f"U+{ord(glyph.character):04X}"
            message = f"Untersuche {index}/{glyph_count} · {codepoint}"
            progress(message)
            update(message)
            scanned.append(_scan(glyph, is_stopped, lambda path: update(f"{message} · {path.name}", advance=True)))

        _check_stop(is_stopped)
        root = fonts_root / FINAL_FONTS
        root.mkdir(parents=True, exist_ok=True)
        label = safe_output_stem(collection.label or collection.directory.name)
        if font_export:
            layouts, baseline, scale = _font_layouts(scanned, metrics, padding)
        else:
            layouts = (("Zuschnitt" if mode == "crop" else f"{size[0]}x{size[1]}",
                        _glyph_transforms(scanned, mode, size, padding), ())
                       for size in sizes)
        with TemporaryDirectory(prefix=".endfonts-", dir=root) as temporary:
            stage = Path(temporary)
            for size_index, (suffix, transforms, offsets) in enumerate(layouts, 1):
                series = stage / suffix if size_folders else stage
                series.mkdir(exist_ok=True)
                format_status = f"Ausgabe {size_index}/{len(sizes)} · {suffix}" if font_export else (
                    f"Größe {size_index}/{len(sizes)} · {suffix.replace('x', ' × ')}"
                    if mode == "scale" else "Zuschnitt"
                )
                web_glyphs = {}
                blocks = suffix == "32x32"
                for index, (item, transform) in enumerate(zip(scanned, transforms, strict=True), 1):
                    glyph = item.glyph
                    codepoint = f"U+{ord(glyph.character):04X}"
                    progress(f"Exportiere {index}/{glyph_count} · {codepoint}")
                    _check_stop(is_stopped)
                    directory = series / codepoint
                    directory.mkdir()
                    part_order = (3, 0, 1, 2) if len(glyph.files) == 4 else range(len(glyph.files))
                    merge = item.sections is not None or (font_export and len(glyph.files) == 4)
                    temporary_parts = (
                        TemporaryDirectory(prefix=".sections-", dir=directory) if merge else nullcontext()
                    )
                    movie = None
                    with temporary_parts as work:
                        parts = []
                        message = f"{format_status} · Zeichen {index}/{glyph_count} · {codepoint}"
                        for part in part_order:
                            source = glyph.files[part]
                            label = source.name if item.sections is None else f"h{(part + 1) % 4}"
                            update(f"{message} · {label}")
                            clip_transform = transform if part < 3 else _intro_transform(source, transform.canvas)
                            if merge:
                                target = Path(work) / f"{part}.mp4"
                                section = item.sections[part] if item.sections is not None else None
                                _encode(ffmpeg, source, target, clip_transform, is_stopped, section=section)
                                parts.append(target)
                            else:
                                _encode(ffmpeg, source, directory / source.name, clip_transform, is_stopped,
                                        web_safe=font_export)
                            update(f"{message} · {label}", advance=True, encoded=not merge)
                        if parts:
                            movie = directory / (glyph.files[0].name if item.sections is not None
                                                 else f"{safe_output_stem(glyph.character.lower())}.phases.mp4")
                            update(f"{message} · {movie.name}")
                            join_sections(
                                parts, movie, blend_intro=True, web_safe=font_export,
                                check_stop=lambda: _check_stop(is_stopped),
                            )
                            update(f"{message} · {movie.name}", advance=True, encoded=True)
                    geometry = sidecar_path(glyph.files[0])
                    if geometry.is_file():
                        target = sidecar_path(movie) if movie is not None else directory / geometry.name
                        try:
                            _copy_geometry(geometry, target, transform)
                        except (OSError, EOFError, ValueError, TypeError, KeyError, IndexError, AttributeError,
                                OverflowError, RecursionError, zlib.error):
                            target.unlink(missing_ok=True)
                            progress(f"{codepoint} · Live-Geometrie konnte nicht übernommen werden.")
                    if font_export:
                        phases = _web_phases(directory, series, glyph.files, movie)
                        web_glyphs[glyph.character] = _web_glyph(
                            metrics[glyph.character], transform, offsets[index - 1], phases,
                            baseline=baseline, scale=scale, blocks=blocks,
                        )
                if font_export:
                    if " " in metrics and " " not in web_glyphs:
                        web_glyphs[" "] = _web_glyph(metrics[" "], None, 0, {},
                                                     baseline=baseline, scale=scale, blocks=blocks)
                    manifest = {
                        "format": "fourier-animated-font", "version": 1,
                        "source_family": family, "layout": "blocks" if blocks else "proportional",
                        "height_px": _FONT_HEIGHT, "baseline_px": baseline,
                        "pixels_per_font_unit": scale, "glyphs": web_glyphs,
                    }
                    (series / FONT_METRICS_FILE).write_text(
                        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
                    )
            if font_export:
                for name in _WEB_EXAMPLES:
                    source = fonts_root / name
                    if source.is_file():
                        copyfile(source, stage / name)
            update("Ausgabeordner wird gespeichert …")
            name = label if size_folders else f"{label} – {suffix}"
            return _publish(stage, root, name, is_stopped)
    except _Stopped:
        return None
