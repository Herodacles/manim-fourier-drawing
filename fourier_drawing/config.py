from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re


@dataclass(frozen=True, slots=True)
class TextSource:
    """A Manim Text outline used as the Fourier input shape."""

    text: str
    font: str | None = None


@dataclass(frozen=True, slots=True)
class SvgSource:
    """An SVG outline used as the Fourier input shape."""

    path: str

    def resolve(self) -> Path:
        return Path(self.path).expanduser().resolve()


ShapeSource = TextSource | SvgSource
TEXT_FOURIER_MODES = {"shared": "Ein Zeiger für den Text", "per-glyph": "Ein Zeiger je Zeichen"}
FILL_EFFECTS = {"fade": "Aufhellen", "pulse": "Pulsieren", "steps": "Stufenweise"}
GRADIENT_MODES = {"solid": "Einfarbig", "linear": "Linear", "animated": "Farbwechsel"}
GRADIENT_DIRECTIONS = {
    "right": ("Links nach rechts", 0),
    "up-right": ("Unten links nach oben rechts", 45),
    "up": ("Unten nach oben", 90),
    "up-left": ("Unten rechts nach oben links", 135),
    "left": ("Rechts nach links", 180),
    "down-left": ("Oben rechts nach unten links", 225),
    "down": ("Oben nach unten", 270),
    "down-right": ("Oben links nach unten rechts", 315),
}
GRADIENT_CURVES = {"smooth": "Weich", "uniform": "Gleichmäßig"}
DEFAULT_GRADIENT_COLOR = "#36A9FF"


@dataclass(frozen=True, slots=True)
class FourierDrawingConfig:
    """Scene-level configuration for the Fourier drawing animation."""

    source: ShapeSource = field(default_factory=lambda: TextSource(text="知"))
    order: int = 144
    samples: int = 4000
    source_height: float = 6.0
    vector_scale: float = 0.6
    preview_columns: int = 24
    preview_spacing: float = 0.3
    preview_duration: float = 2.5
    transition_duration: float = 6.0
    before_draw_pause: float = 1.0
    draw_duration: float = 10.0
    track_stroke_width: float = 0.5
    trace_stroke_width: float = 2.0
    track_color: str = "BLUE_A"
    trace_color: str = "RED_A"
    include_zero_frequency: bool = False
    sort_by_amplitude: bool = False

    @property
    def component_count(self) -> int:
        return self.order * 2 + (1 if self.include_zero_frequency else 0)

    def validate(self) -> None:
        if self.order < 1:
            raise ValueError("order must be greater than 0")
        if self.samples < 32:
            raise ValueError("samples must be at least 32")
        if self.preview_columns < 1:
            raise ValueError("preview_columns must be greater than 0")
        if self.vector_scale <= 0:
            raise ValueError("vector_scale must be greater than 0")


def text_render_width(text: str, height: int, single_width: int) -> int:
    return len(text) * height if len(text) > 1 else single_width


@dataclass(frozen=True, slots=True)
class GlyphVideoOptions:
    width: int = 256
    height: int = 256
    fill_color: str | None = None
    glow_color: str = "#ffffff"
    glow_strength: int = 100
    beads: int = 1
    font: str | None = None
    fill_effect: str = "fade"
    fill_strength: int = 100
    gradient_mode: str = "solid"
    gradient_color: str = DEFAULT_GRADIENT_COLOR
    gradient_strength: int = 100
    gradient_direction: str = "right"
    gradient_curve: str = "smooth"
    fourier_order: int | None = None
    fourier_samples: int | None = None
    text_fourier_mode: str = "shared"

    def validate(self) -> None:
        if not isinstance(self.text_fourier_mode, str) or self.text_fourier_mode not in TEXT_FOURIER_MODES:
            raise ValueError("Bitte einen gültigen Fourier-Modus für Text wählen.")
        for size in (self.width, self.height):
            if not isinstance(size, int) or not 16 <= size <= 2048 or size % 2:
                raise ValueError("Breite und Höhe müssen gerade Werte zwischen 16 und 2048 Pixeln sein.")
        colors = (self.glow_color,) if self.fill_color is None else (self.glow_color, self.fill_color)
        if self.gradient_mode != "solid":
            colors += (self.gradient_color,)
        for color in colors:
            if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                raise ValueError("Farben müssen das Format #RRGGBB haben.")
        if not isinstance(self.glow_strength, int) or not 0 <= self.glow_strength <= 100:
            raise ValueError("Die Glanzstärke muss zwischen 0 und 100 % liegen.")
        if not isinstance(self.beads, int) or not 0 <= self.beads <= 32:
            raise ValueError("Bitte 0 bis 32 Glanzperlen wählen.")
        if self.fill_effect not in FILL_EFFECTS:
            raise ValueError("Bitte einen gültigen Fülleffekt wählen.")
        if not isinstance(self.fill_strength, int) or not 0 <= self.fill_strength <= 100:
            raise ValueError("Die Füllstärke muss zwischen 0 und 100 % liegen.")
        if self.gradient_mode not in GRADIENT_MODES:
            raise ValueError("Bitte einen gültigen Farbverlauf wählen.")
        if self.gradient_mode != "solid" and (
            not isinstance(self.gradient_strength, int) or not 0 <= self.gradient_strength <= 100
        ):
            raise ValueError("Die Verlaufstärke muss zwischen 0 und 100 % liegen.")
        if self.gradient_mode == "linear" and self.gradient_direction not in GRADIENT_DIRECTIONS:
            raise ValueError("Bitte eine gültige Verlaufsrichtung wählen.")
        if self.gradient_mode == "animated" and self.gradient_curve not in GRADIENT_CURVES:
            raise ValueError("Bitte einen gültigen Farbübergang wählen.")
        if self.fourier_order is not None and (not isinstance(self.fourier_order, int) or self.fourier_order < 1):
            raise ValueError("Die Fourier-Ordnung muss eine positive ganze Zahl sein.")
        if self.fourier_samples is not None and (
            not isinstance(self.fourier_samples, int) or self.fourier_samples < 32
        ):
            raise ValueError("Es werden mindestens 32 Abtastpunkte benötigt.")
        if self.fourier_order is not None and self.fourier_samples is not None:
            minimum = 2 * self.fourier_order + 1
            if self.fourier_samples < minimum:
                raise ValueError(f"Bei Fourier-Ordnung {self.fourier_order} sind mindestens {minimum} Abtastpunkte nötig.")
