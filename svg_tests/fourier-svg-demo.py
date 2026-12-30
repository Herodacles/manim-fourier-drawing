"""Kurze Manim-Fourieranimation aus der mathematischen Blume."""

from pathlib import Path

from fourier_drawing.config import FourierDrawingConfig, SvgSource
from fourier_drawing.scenes import FourierDrawingScene


class FourierSvgDemo(FourierDrawingScene):
    drawing_config = FourierDrawingConfig(
        source=SvgSource(str(Path(__file__).with_name("mathematische-blume.svg"))),
        order=20,
        samples=1024,
        preview_columns=10,
        preview_duration=0.25,
        transition_duration=0.6,
        before_draw_pause=0.1,
        draw_duration=3.0,
    )
