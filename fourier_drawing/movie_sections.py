"""Lossless chaptered glyph videos and section timing."""

from fractions import Fraction
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

import av


_SECTION_MOVIE = re.compile(r"(.+)\.phases(?:-([0-9]+))?\.mp4\Z", re.DOTALL)
_TITLES = ("h0 Fourier", "h1 Aufbau", "h2 Anzeige", "h3 Abklingen")
_TICKS = 1000000


def section_movie_name(path):
    match = _SECTION_MOVIE.fullmatch(Path(path).name)
    return match.groups() if match else None


def is_section_movie(path):
    return section_movie_name(path) is not None


def read_sections(path):
    """Return timed sections in player order (h1, h2, h3, h0)."""
    with av.open(str(path)) as movie:
        chapters = movie.chapters()
        if len(chapters) != len(_TITLES):
            raise ValueError(f"{Path(path).name} enthält keine vier Animationskapitel.")
        video = next(iter(movie.streams.video), None)
        if video is None:
            raise ValueError(f"{Path(path).name} enthält keine Videospur.")
        fps = video.average_rate
        sections = []
        for chapter, title in zip(chapters, _TITLES, strict=True):
            if chapter["metadata"].get("title") != title:
                raise ValueError(f"{Path(path).name} enthält ungültige Animationskapitel.")
            unit = chapter["time_base"]
            start, end = chapter["start"] * unit, chapter["end"] * unit
            if fps:
                start, end = round(start * fps) / fps, round(end * fps) / fps
            if end <= start or start < 0:
                raise ValueError(f"{Path(path).name} enthält ungültige Kapitelzeiten.")
            sections.append((float(start), float(end - start)))
        return (*sections[1:], sections[0])


def join_sections(parts, output, *, blend_intro=False, web_safe=False, check_stop=lambda: None):
    """Encode chronological h0–h3 in one MP4 with frame-aligned chapter markers."""
    parts = tuple(parts)
    lengths = []
    rate = None
    for part in parts:
        check_stop()
        with av.open(str(part)) as movie:
            video = movie.streams.video[0]
            current_rate = Fraction(video.average_rate or 30)
            if rate is None:
                rate = current_rate
            if rate != current_rate:
                raise ValueError("Alle Animationskapitel müssen dieselbe Bildrate haben.")
            frames = video.frames or sum(1 for _ in movie.decode(video))
            if not frames:
                raise ValueError(f"{Path(part).name} enthält keine Bilder.")
            lengths.append(frames)

    frame = 0
    metadata = [";FFMETADATA1"]
    key_frames = []
    for frames, label in zip(lengths, _TITLES, strict=True):
        start = Fraction(frame, 1) / rate
        frame += frames
        end = Fraction(frame, 1) / rate
        key_frames.append(f"{float(start):.9f}")
        metadata.extend(("[CHAPTER]", f"TIMEBASE=1/{_TICKS}", f"START={round(start * _TICKS)}",
                         f"END={round(end * _TICKS)}", f"title={label}"))
    with TemporaryDirectory(prefix="fourier-kapitel-") as work:
        chapters = Path(work) / "chapters.ffmeta"
        chapters.write_text("\n".join(metadata) + "\n", encoding="utf-8")
        command = ["ffmpeg", "-nostdin", "-v", "error", "-filter_complex_threads", "1"]
        for part in parts:
            command.extend(("-i", str(part)))
        filters = [f"[{index}:v]setpts=PTS-STARTPTS,setsar=1[v{index}]" for index in range(4)]
        if blend_intro:
            intro_frames = lengths[0]
            fade_start = max(0, intro_frames - max(2, round(rate * Fraction(3, 10))))
            span = max(1, intro_frames - 1 - fade_start)
            weight = f"clip((N-1-{fade_start})/{span},0,1)"
            filters.extend((
                "[v1]split[development][first]",
                f"[first]trim=end_frame=1,tpad=stop_mode=clone:stop={intro_frames - 1}[still]",
                f"[v0][still]blend=all_expr='if(gte(N,{intro_frames}),B,A*(1-{weight})+B*{weight})'"
                ":shortest=1[intro]",
                "[intro][development][v2][v3]concat=n=4:v=1:a=0[splice]",
            ))
        else:
            filters.append("[v0][v1][v2][v3]concat=n=4:v=1:a=0[splice]")
        # A video-only one-frame segment carries no duration through the concat filter.
        filters.append(f"[splice]setpts=N/(({rate})*TB)[video]")
        quality = ("-crf", "17", "-profile:v", "high") if web_safe else ("-crf", "0")
        command.extend((
            "-f", "ffmetadata", "-i", str(chapters), "-filter_complex", ";".join(filters),
            "-map", "[video]", "-map_chapters", "4", "-c:v", "libx264", "-preset", "fast",
            *quality, "-threads", "2", "-pix_fmt", "yuv420p", "-r", str(rate),
            "-force_key_frames", ",".join(key_frames), "-movflags", "+faststart", str(output),
        ))
        with subprocess.Popen(command, stderr=subprocess.PIPE, text=True) as process:
            try:
                while True:
                    check_stop()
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
            raise ValueError(errors.strip() or "FFmpeg konnte die Animationskapitel nicht zusammenfügen.")
