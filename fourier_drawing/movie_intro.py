"""Render the adjustable Fourier introduction with the same geometry as h1."""

from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from types import SimpleNamespace

from manim import ManimColor, config
from PIL import Image

from .glyph_videos import _fourier_fill, _frame_duration, _outlines_by_length, prepare_glyph
from .live_export import write_live_geometry
from .live_glyph import load_live_glyph
from .preview import FRAME_RATE


def render_intro(scene_file, output):
    scene = runpy.run_path(str(scene_file))["DrawFontDevelopment"]
    settings, options = scene.drawing_config, scene.glyph_options
    size = options.width, options.height
    height = config.frame_height
    width = height * size[0] / size[1]
    _, outlines = prepare_glyph(
        settings, frame_size=height, frame_width=width,
        separate_characters=options.text_fourier_mode == "per-glyph",
    )
    camera = SimpleNamespace(
        pixel_width=size[0], pixel_height=size[1], frame_width=width, frame_height=height, frame_rate=FRAME_RATE,
    )
    with TemporaryDirectory(prefix="fourier-h0-") as work:
        geometry = Path(work) / "intro.live.json.gz"
        write_live_geometry(
            geometry, _fourier_fill(outlines), _outlines_by_length(outlines), camera=camera,
            options=options, settings=settings,
            outline_frames=round(_frame_duration(min(2.0, settings.draw_duration), FRAME_RATE) * FRAME_RATE),
            draw_frames=round(_frame_duration(settings.draw_duration, FRAME_RATE) * FRAME_RATE),
            stroke_width=1.8 * settings.trace_stroke_width * 0.01,
            color=ManimColor(options.fill_color or settings.trace_color).to_hex(),
        )
        glyph = load_live_glyph(geometry)
    command = [
        "ffmpeg", "-nostdin", "-v", "error", "-f", "rawvideo", "-pixel_format", "rgb24",
        "-video_size", f"{size[0]}x{size[1]}", "-framerate", str(FRAME_RATE), "-i", "pipe:0",
        "-c:v", "libx264", "-threads", "2", "-preset", "fast", "-crf", "0", "-pix_fmt", "yuv420p",
        str(output),
    ]
    total = round(glyph.intro_duration * FRAME_RATE)
    with TemporaryFile() as errors, subprocess.Popen(command, stdin=subprocess.PIPE, stderr=errors) as encoder:
        try:
            with encoder.stdin as stream:
                for index in range(total):
                    elapsed = glyph.intro_duration if index == total - 1 else index / FRAME_RATE
                    rgba = glyph.image(3, elapsed, size, glyph.style)
                    frame = Image.new("RGB", size)
                    frame.paste(rgba, mask=rgba.getchannel("A"))
                    stream.write(frame.tobytes())
        except BrokenPipeError:
            pass
        if encoder.wait() or not output.is_file():
            errors.seek(0)
            raise ValueError(errors.read().decode("utf-8", errors="replace").strip() or "h0 konnte nicht kodiert werden.")


if __name__ == "__main__":
    render_intro(Path(sys.argv[1]), Path(sys.argv[2]))
