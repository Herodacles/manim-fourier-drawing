"""Render and resume a series of glyph videos for one installed font face."""

from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import replace
from fcntl import LOCK_EX, LOCK_NB, flock
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory

import av
from manimpango import list_fonts

from .config import GlyphVideoOptions
from .live_export import sidecar_path, uses_fourier_fill
from .output_folders import COMPLETE_FONTS, PARTIAL_FONTS, ensure_output_folders, series_lock_path
from .movie_sections import read_sections, section_movie_name
from .preview import GLYPH_SCENES, _publish_outputs, next_output_clips, next_output_stem, render_preview, safe_output_stem


def font_families() -> tuple[str, ...]:
    return tuple(sorted(set(list_fonts()), key=lambda family: (family.casefold(), family)))


def _match_font(requested_font: str | None) -> tuple[str, str, str, str, str]:
    pattern = re.sub(r"([\\,:=\-])", r"\\\1", requested_font or "sans-serif")
    output = subprocess.check_output(
        ["fc-match", "-f", r"%{family}\n%{file}\n%{index}\n%{fontformat}\n%{outline}\n", "--", pattern],
        text=True,
    )
    families, file_path, index, format_name, outline = output.splitlines()
    aliases = families.split(",")
    if not aliases[0]:
        raise ValueError("Fontconfig hat keine passende Schrift gefunden.")
    family = next(
        (alias for alias in aliases if alias.casefold() == (requested_font or "").casefold()),
        aliases[0],
    )
    return family, file_path, index, format_name, outline


def _font_glyphs(requested_font: str | None) -> tuple[str, dict[str, str]]:
    family, file_path, index, format_name, outline = _match_font(requested_font)
    if outline != "True":
        return family, {}
    # Linux distributions often install FontTools for the system Python.
    python = sys.executable if find_spec("fontTools") is not None else "/usr/bin/python3"
    helper = Path(__file__).with_name("font_outlines.py")
    try:
        exported = subprocess.check_output(
            [python, "-B", str(helper), file_path, index, format_name], text=True, stderr=subprocess.PIPE,
        )
    except subprocess.CalledProcessError as exc:
        message = exc.stderr.strip().splitlines()[-1] if exc.stderr and exc.stderr.strip() else str(exc)
        raise ValueError(f"{family}: {message}") from exc
    paths = json.loads(exported)
    return family, {chr(int(codepoint)): path for codepoint, path in paths.items()}


def _complete_artifacts(directory: Path, text: str) -> tuple[Path, ...] | None:
    if not directory.is_dir():
        return None
    stem = safe_output_stem(text.lower())
    for path in directory.iterdir():
        name = section_movie_name(path)
        if name is None or name[0] != stem or not path.is_file():
            continue
        geometry = sidecar_path(path)
        if not uses_fourier_fill(geometry):
            continue
        try:
            read_sections(path)
        except (OSError, ValueError, av.FFmpegError):
            continue
        return path, geometry
    first_video = re.compile(rf"{re.escape(stem)}1(-[0-9]+)?\.mp4")
    for path in directory.iterdir():
        match = first_video.fullmatch(path.name)
        if match:
            suffix = match[1] or ""
            videos = tuple(directory / f"{stem}{version}{suffix}.mp4" for version in range(4))
            geometry = sidecar_path(path)
            if all(video.is_file() and video.stat().st_size > 0 for video in videos) and uses_fourier_fill(geometry):
                return (*videos, geometry)
    return None


def _reuse_legacy(directory: Path, legacy: Path, text: str) -> bool:
    sources = _complete_artifacts(legacy, text)
    if sources is None:
        return False
    if len(sources) == 2:
        stem = next_output_stem(directory, f"{safe_output_stem(text.lower())}.phases")
        movie = directory / (stem + ".mp4")
        targets = movie, sidecar_path(movie)
    else:
        videos = tuple(directory / f"{stem}.mp4" for stem in next_output_clips(directory, text))
        targets = (*videos, sidecar_path(videos[1]))
    with TemporaryDirectory(prefix=".vorhandener-satz-", dir=directory) as work:
        copies = tuple(Path(work) / path.name for path in targets)
        for source, copy in zip(sources, copies, strict=True):
            copyfile(source, copy)
        _publish_outputs(copies, targets)
    return True


def font_series_workers() -> int:
    return max(1, len(os.sched_getaffinity(0)) // len(GLYPH_SCENES))


def _series_relative(family, options):
    fill = options.fill_color.lstrip("#").upper() if options.fill_color else "Standard"
    appearance = (
        f"Farbe-{fill}_Glanz-{options.glow_color.lstrip('#').upper()}"
        f"_Staerke-{options.glow_strength}_Perlen-{options.beads}"
    )
    if (options.fill_effect, options.fill_strength) != ("fade", 100):
        appearance += f"_Fuelleffekt-{options.fill_effect}-{options.fill_strength}"
    if options.gradient_mode != "solid" and options.gradient_strength:
        target = options.gradient_color.lstrip("#").upper()
        variation = options.gradient_direction if options.gradient_mode == "linear" else options.gradient_curve
        appearance += f"_Verlauf-{options.gradient_mode}-{target}-{options.gradient_strength}-{variation}"
    if options.fourier_order is not None or options.fourier_samples is not None:
        appearance += f"_Fourier-{options.fourier_order or 'Standard'}-{options.fourier_samples or 'Standard'}"
    return Path(safe_output_stem(family)) / f"{options.width}x{options.height}" / appearance


def finished_font_series(fonts_root, options):
    from .font_collections import discover_collections

    family, *_ = _match_font(options.font)
    current = fonts_root / COMPLETE_FONTS / _series_relative(family, options)
    matches = discover_collections(current.parent)
    return tuple(sorted(matches, key=lambda collection: collection.directory != current))


def render_font_series(
    scene_file: Path,
    arguments: list[str],
    options: GlyphVideoOptions,
    *,
    is_stopped: Callable[[], bool] = lambda: False,
    glyph_workers: int = 1,
) -> int:
    try:
        options.validate()
        family, glyphs = _font_glyphs(options.font)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Schrift konnte nicht gelesen werden: {exc}", file=sys.stderr, flush=True)
        return 1
    if not glyphs:
        print(f"{family} enthält keine Zeichen mit Vektorkontur.", file=sys.stderr, flush=True)
        return 1

    options = replace(options, font=family)
    root = scene_file.resolve().parent / "fonts"
    relative = _series_relative(family, options)
    partial = root / PARTIAL_FONTS / relative
    complete = root / COMPLETE_FONTS / relative
    legacy = root / relative
    try:
        ensure_output_folders(root)
        partial.parent.mkdir(parents=True, exist_ok=True)
        # The lock stays in place when the appearance folder is promoted.
        with series_lock_path(root, relative).open("a") as lock:
            try:
                flock(lock, LOCK_EX | LOCK_NB)
            except BlockingIOError:
                print("Eine Schriftserie mit diesen Einstellungen läuft bereits oder wird exportiert.", file=sys.stderr, flush=True)
                return 1

            return _render_glyphs(
                partial, complete, legacy, family, glyphs, scene_file, arguments, options,
                is_stopped, glyph_workers,
            )
    except OSError as exc:
        print(f"Serienordner konnte nicht verarbeitet werden: {exc}", file=sys.stderr, flush=True)
        return 1


def _move_series(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"Der Zielordner ist bereits vorhanden: {target}")
    source.rename(target)
    print(f"Serienordner: {target}", flush=True)


def _render_glyph(scene_file, text, arguments, path, output_dir, options):
    def report(completed, phase):
        event = json.dumps((output_dir.name, text, completed, phase))
        sys.stdout.write(f"Zeichenstatus: {event}\n")
        sys.stdout.flush()

    report(0, "Szenen werden gerendert")
    try:
        with TemporaryDirectory(prefix="fourier-glyph-") as work:
            svg = Path(work) / "glyph.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg">'
                f'<path transform="scale(1,-1)" d="{path}"/></svg>',
                encoding="utf-8",
            )
            status = render_preview(
                scene_file, text, arguments, svg_override=svg, preview=False, options=options,
                output_dir=output_dir, media_dir=Path(work) / "media", announce=False, report=report,
            )
        if status == 0:
            return True
        print(f"Rendern fehlgeschlagen für {output_dir.name} (Status {status}).", file=sys.stderr, flush=True)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Rendern fehlgeschlagen für {output_dir.name}: {exc}", file=sys.stderr, flush=True)
    finally:
        report(None, "")
    return False


def _render_glyphs(partial, complete, legacy, family, glyphs, scene_file, arguments, options, is_stopped, glyph_workers):
    directory = complete if complete.is_dir() else partial
    directory.mkdir(exist_ok=True)
    total = len(glyphs)
    workers = min(total, max(1, glyph_workers))
    scenes = min(len(GLYPH_SCENES), len(os.sched_getaffinity(0)))
    rendered = skipped = failed = 0
    print(f"Serienordner: {directory}", flush=True)
    print(f"Parallelisierung: CPU · Manim Cairo · bis zu {workers} Zeichen / {workers * scenes} Szenen gleichzeitig",
          flush=True)

    def collect(done):
        nonlocal rendered, failed
        for future in done:
            if future.result():
                rendered += 1
            else:
                failed += 1

    # Only the coordinator scans or moves the series directory. Each worker
    # publishes into its own Unicode directory and uses its own render cache.
    with ThreadPoolExecutor(max_workers=workers) as pool:
        active = set()
        for character, path in glyphs.items():
            if len(active) >= workers:
                done, active = wait(active, return_when=FIRST_COMPLETED)
                collect(done)
            if is_stopped():
                break
            codepoint = f"U+{ord(character):04X}"
            output_dir = directory / codepoint
            text = character if character.isprintable() and not character.isspace() else codepoint
            print(f"Fortschritt: {rendered + skipped + failed}/{total} · {family} · {codepoint}", flush=True)
            try:
                if _complete_artifacts(output_dir, text):
                    skipped += 1
                    continue
                if directory == complete:
                    # Installed font updates can add characters to a published series.
                    _move_series(complete, partial)
                    directory = partial
                    output_dir = directory / codepoint
                output_dir.mkdir(parents=True, exist_ok=True)
                if _reuse_legacy(output_dir, legacy / codepoint, text):
                    skipped += 1
                    continue
            except (OSError, ValueError) as exc:
                print(f"Rendern fehlgeschlagen für {codepoint}: {exc}", file=sys.stderr, flush=True)
                failed += 1
                continue
            if is_stopped():
                break
            active.add(pool.submit(_render_glyph, scene_file, text, arguments, path, output_dir, options))
        done, _ = wait(active)
        collect(done)

    pending = total - rendered - skipped - failed
    outcome = "Schriftserie gestoppt" if pending else "Schriftserie abgeschlossen"
    print(
        f"Fortschritt: {outcome} · {rendered} gerendert, {skipped} vorhanden, "
        f"{failed} fehlgeschlagen, {pending} offen",
        flush=True,
    )
    if pending:
        return 130
    if failed:
        return 1
    if directory == partial:
        _move_series(partial, complete)
    return 0
