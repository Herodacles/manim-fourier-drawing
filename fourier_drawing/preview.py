"""Render and publish the project's square glyph videos under fonts."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from fcntl import LOCK_EX, flock
import json
import os
from pathlib import Path
import re
from shutil import which
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock

from .config import GlyphVideoOptions
from .live_export import LIVE_GEOMETRY_ENV, sidecar_path
from .output_folders import single_output_directory
from .movie_sections import join_sections

GLYPH_OPTIONS_ENV = "FOURIER_DRAWING_GLYPH_OPTIONS"
GLYPH_TEXT_ENV = "FOURIER_DRAWING_GLYPH_TEXT"
GLYPH_SVG_ENV = "FOURIER_DRAWING_GLYPH_SVG"
FRAME_RATE = 30
GLYPH_SCENES = ("DrawFontIntro", "DrawFontDevelopment", "DrawFontDisplay")
_NVENC_LOCK = Lock()


def safe_output_stem(text: str) -> str:
    stem = re.sub(r'[<>:"/\\|?*{}\x00-\x1f\x7f]', "_", text).strip(" .")
    short_stem = stem.encode("utf-8")[:180].decode("utf-8", errors="ignore").rstrip(" .")
    return short_stem or "Fourier"


def _next_number(directory: Path, stems: tuple[str, ...]) -> int:
    options = "|".join(re.escape(stem) for stem in stems)
    pattern = re.compile(rf"(?:{options})(?:-(\d+))?\.(?:mp4|mov|webm|gif|png|live\.json\.gz)")
    highest = 0
    for entry in directory.iterdir():
        match = pattern.fullmatch(entry.name)
        if match:
            highest = max(highest, int(match[1]) if match[1] is not None else 1)
    return highest + 1


def next_output_stem(directory: Path, stem: str) -> str:
    number = _next_number(directory, (stem,))
    return f"{stem}-{number:02d}" if number > 1 else stem


def _numbered_outputs(directory: Path, text: str, parts: range) -> tuple[str, ...]:
    stem = safe_output_stem(text.lower())
    names = tuple(f"{stem}{index}" for index in parts)
    number = _next_number(directory, names)
    suffix = f"-{number:02d}" if number > 1 else ""
    return tuple(name + suffix for name in names)


def next_output_pair(directory: Path, text: str) -> tuple[str, ...]:
    return _numbered_outputs(directory, text, range(1, 3))


def next_output_set(directory: Path, text: str) -> tuple[str, ...]:
    return next_output_clips(directory, text)[1:]


def next_output_clips(directory: Path, text: str) -> tuple[str, ...]:
    return _numbered_outputs(directory, text, range(4))


def _encode_movie(command, output):
    tail = ["-pix_fmt", "yuv420p", "-r", str(FRAME_RATE), "-movflags", "+faststart", str(output)]
    hardware = ["-c:v", "h264_nvenc", "-preset", "p4", "-tune", "lossless"]
    if which("nvidia-smi"):
        with _NVENC_LOCK:
            print("Encoder: NVIDIA NVENC wird geprüft", flush=True)
            result = subprocess.run([*command, *hardware, *tail], stderr=subprocess.PIPE)
        if result.returncode == 0:
            print("Encoder: NVIDIA NVENC", flush=True)
            return
        output.unlink(missing_ok=True)
    print("Encoder: CPU · libx264", flush=True)
    subprocess.run([*command, "-c:v", "libx264", "-preset", "fast", "-crf", "0", *tail], check=True)


def _match_loop_ends(original: Path, output: Path) -> None:
    frame_count = int(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=nb_frames",
        "-of", "default=noprint_wrappers=1:nokey=1", str(original),
    ], text=True).strip())
    if frame_count < 2:
        raise ValueError("The display loop must have at least two frames.")
    # Use the same decoded image at the seam, regardless of the initial Manim encoding.
    filters = (f"[0:v]split[body][seed];[body]trim=end_frame={frame_count - 1},setpts=PTS-STARTPTS[before];"
               f"[seed]trim=end_frame=1,setpts=PTS-STARTPTS[first];[before][first]concat=n=2:v=1:a=0,"
               f"setpts=N/{FRAME_RATE}/TB[loop]")
    _encode_movie([
        "ffmpeg", "-v", "error", "-i", str(original), "-filter_complex", filters, "-map", "[loop]",
        "-an",
    ], output)


def reverse_movie(original: Path, output: Path) -> None:
    _encode_movie([
        "ffmpeg", "-v", "error", "-i", str(original), "-vf", f"reverse,setpts=N/{FRAME_RATE}/TB",
        "-an",
    ], output)


def _publish_outputs(sources, targets):
    published = []
    try:
        for source, target in zip(sources, targets, strict=True):
            os.link(source, target)
            published.append((source, target))
    except OSError:
        for source, target in published:
            if target.exists() and target.samefile(source):
                target.unlink()
        raise


def open_display(video):
    player = which("vlc")
    command = [player, "--no-one-instance", "--loop", "--no-video-title-show", "--avcodec-hw=none"] if player else ["xdg-open"]
    try:
        return subprocess.Popen([*command, str(video)], start_new_session=True,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        print(f"Vorschau konnte nicht geöffnet werden: {exc}", file=sys.stderr)
        return None


def render_preview(
    scene_file: Path, text: str, arguments: list[str], *, text_override=None, svg_override=None, preview=True,
    options=None, output_dir=None, media_dir=None, announce=True, report=lambda *_: None,
) -> int:
    scene_file = scene_file.resolve()
    root = scene_file.parent / "fonts"
    directory = (output_dir or single_output_directory(root, text)).resolve()
    default_media = directory if output_dir is not None else root / ".renderdaten"
    render_files = (media_dir or default_media).resolve()
    options = options or GlyphVideoOptions()
    options.validate()
    directory.mkdir(parents=True, exist_ok=True)
    environment = os.environ.copy()
    environment[GLYPH_OPTIONS_ENV] = json.dumps(asdict(options))
    if text_override is not None:
        environment[GLYPH_TEXT_ENV] = text_override
    else:
        environment.pop(GLYPH_TEXT_ENV, None)
    if svg_override is not None:
        environment[GLYPH_SVG_ENV] = str(svg_override)
    else:
        environment.pop(GLYPH_SVG_ENV, None)

    directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        flock(directory_fd, LOCK_EX)
        name = next_output_stem(directory, f"{safe_output_stem(text.lower())}.phases")
        target = directory / (name + ".mp4")
        with TemporaryDirectory(prefix=".glyph-render-", dir=directory) as temporary:
            stage = Path(temporary)
            outputs = tuple(stage / phase for phase in ("h0", "h1", "h2"))
            geometry = stage / "geometry.live.json.gz"
            environment[LIVE_GEOMETRY_ENV] = str(geometry)
            workers = min(len(GLYPH_SCENES), len(os.sched_getaffinity(0)))
            print(f"Rendertechnik: CPU · Manim Cairo · {workers} parallele Szenen", flush=True)

            def render_scene(output, scene):
                if scene == GLYPH_SCENES[0]:
                    subprocess.run(
                        [sys.executable, "-B", "-m", "fourier_drawing.movie_intro", str(scene_file),
                         str(output) + ".mp4"], cwd=scene_file.parent, env=environment, check=True,
                    )
                    return
                command = [
                    sys.executable, "-B", "-m", "manim", *arguments,
                    "--renderer", "cairo", "--resolution", f"{options.width},{options.height}", "--fps", str(FRAME_RATE),
                    "--format", "mp4", "--media_dir", str(render_files / scene), "--output_file", str(output),
                    str(scene_file), scene,
                ]
                subprocess.run(command, cwd=scene_file.parent, env=environment, check=True)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                jobs = {pool.submit(render_scene, output, scene): phase
                        for output, scene, phase in zip(outputs, GLYPH_SCENES, ("h0", "h1", "h2"), strict=True)}
                for completed, future in enumerate(as_completed(jobs), start=1):
                    future.result()
                    report(completed, f"{jobs[future]} gerendert")
            intro, development, display = (Path(str(output) + ".mp4") for output in outputs)
            seamless = stage / "display-loop.mp4"
            decay = stage / "decay.mp4"
            _match_loop_ends(display, seamless)
            report(4, "Endlosschleife kodiert")
            reverse_movie(development, decay)
            report(5, "Rücklauf kodiert")
            movie = stage / "animation.mp4"
            join_sections((intro, development, seamless, decay), movie, blend_intro=True)
            _publish_outputs((movie, geometry), (target, sidecar_path(target)))
            report(6, "Vier Kapitel gespeichert")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Rendern fehlgeschlagen: {exc}", file=sys.stderr)
        return 1
    finally:
        os.close(directory_fd)

    if announce:
        print(f"Erstellt: {target}", flush=True)
    if preview:
        open_display(target)
    return 0
