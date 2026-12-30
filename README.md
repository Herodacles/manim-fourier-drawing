<p align="center">
  <img src="figs/readme-hero.png" alt="Fourier Drawing hero banner" width="100%" />
</p>

<h1 align="center">Fourier Drawing</h1>

<p align="center">
  Animate text and outline shapes with Fourier epicycles in Manim.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/Manim-0.20.1-3E8E7E" alt="Manim 0.20.1" />
  <img src="https://img.shields.io/badge/Status-Polished%20Starter-FF875F" alt="Polished starter" />
</p>

> A compact, reusable Manim project for turning outlines into rotating-vector drawings. Small enough to understand in one sitting, polished enough to build on.

[Bash-Start und minimales HTML-Beispiel](BASH-UND-HTML.md)

## Animierte Noto Sans für den Browser

Dieses Repository enthält die fertige animierte Schrift mit **2.807 Zeichen** in
einem proportionalen Layout und als feste **32 × 32**-Blöcke. Nach dem Klonen
kannst du die [HTML-Vorschau](fonts/Endfonts/Noto-Sans-Webfont/Animierter-Font-Beispiel.html)
per Doppelklick im Browser öffnen. Die Vorschau enthält eine Anleitung für Empfänger,
wählbare h0–h3-Folgen, Phasendauern und bearbeitbare Live-Ebenen.

Das [Webfont-ZIP mit Endnutzeranleitung](https://github.com/Herodacles/manim-fourier-drawing/releases/tag/webfont-v0.1.0)
enthält den vollständigen Browser-Export zum Entpacken.

Ausgangsprojekt: [jialefu/manim-fourier-drawing](https://github.com/jialefu/manim-fourier-drawing).

## Why This Project

Most Fourier drawing demos are fun to watch but awkward to reuse: the math, path extraction, animation logic, and one-off parameters usually live in a single script.

This repository takes the same visual idea and packages it into something friendlier for real use:

- clearer module boundaries
- reusable scene configuration
- a direct path from "cool demo" to "my own text / logo / SVG"
- documentation that helps new users get from clone to render quickly

If you enjoy math visualizations, generative animation, or elegant little graphics tools, this repo is built to be a pleasant starting point.

## Highlights

- Render text outlines as Fourier epicycle animations with Manim.
- Keep the original `manim fourier_text.py ...` workflow for quick experimentation.
- Reuse the core logic from a lightweight Python package instead of editing one giant script.
- Tune order, sampling density, timing, and layout through a single config object.
- Swap text outlines for SVG outlines when you want to animate logos or custom shapes.

## Quick Start

### 1. Install system prerequisites

Manim needs a local rendering toolchain. Make sure you have:

- Python 3.11+
- FFmpeg available in `PATH`
- the platform dependencies required by Manim Community Edition

Official setup docs:

- [Manim installation guide](https://docs.manim.community/en/stable/installation.html)
- [Manim Windows guide](https://docs.manim.community/en/stable/installation/windows.html)

### 2. Create a virtual environment

```powershell
git clone https://github.com/Herodacles/manim-fourier-drawing.git
cd manim-fourier-drawing
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e .
```

If you prefer the pinned requirements file:

```powershell
python -m pip install -r requirements.txt
```

### 3. Render the default scene

On Linux, `.venv/bin/python fourier_text.py` opens the desktop window. Choose an installed font, fill color, fill effect and strength, highlight color and strength, number of highlight beads, and even width and height in pixels. **Video mit vier Phasen rendern** saves one chaptered MP4 and opens it in the player. For `H`, the file under `fonts/Einzelzeichen/` is `h.phases.mp4`.

- **h0 Fourier** shows the moving circles, pointer and drawing pass. It blends into the first frame of h1.
- **h1 Aufbau** draws the contour and develops the fill.
- **h2 Anzeige** plays the seamless display animation, with three highlight laps and two brightness pulses.
- **h3 Abklingen** plays the frames of h1 in reverse order.

**Farbverlauf** adds a second fill color. **Linear** sets its direction across the entire letter or text. **Farbwechsel** uses a soft or uniform transition from the fill color to the second color in h1, then two back-and-forth color cycles in h2. Both modes have a strength control. The fill effects and contour highlights can be adjusted independently.

The last valid **Füllfarbe** entered in the render window becomes the default for the next launch.

**Animierte Buchstaben anzeigen** opens chaptered MP4s and earlier video sets. Each chapter has an optional duration and a playback multiplier. A blank duration uses the chapter's original length, and zero skips the chapter. With tempo `2`, the chosen duration takes half as long. **Alle abspielen** plays all selected phases for each character in order.

The compressed `.live.json.gz` file accompanies the MP4. **Live-Stil** draws the background, fill, outline and pearls from this geometry. The **Fourier** tab enables circles independently for h0 and h1–h3 and sets their count, color and opacity. The pointer and trace in h0 have their own switches. **MP4 anzeigen** returns to the saved video. Keep the geometry file with its MP4 when moving it.

**Fourier** in the render window sets the order and the number of contour samples. It updates the next render and its live geometry. The same settings are available through `--fourier-order` and `--fourier-samples`.

**Ganze Schriftart rendern** uses the font and settings selected in the main window. A batch starts in `fonts/Teilfonts/` and moves to `fonts/Fertige Fonts/` after all characters are complete. Each character has its own `U+...` folder under the font, size and appearance. Interrupted batches resume in the same folder and skip completed characters. Individual renders are placed in `fonts/Einzelzeichen/` or `fonts/Einzeltext/`.

**Schriftbeispiele** shows the animated display loops for a selected font. Scroll through the character set or enter a sample text. Earlier batches with Unicode character folders also appear in the selection. **Fonts beschneiden** scans the glyph videos once. Select any combination of 516, 256, 128, 64 and 32 pixels, enter a custom size, or crop to variable glyph widths. Each fixed size gets its own folder, for example `fonts/Endfonts/<series>/516x516/`. The dialog remembers the last size selection. The progress bar shows the current size and clip, how many clips have been exported, and the estimated time remaining. The Fourier demonstration in h0 is fitted as a whole. **Fonts-Ordner öffnen** opens the output root in the file manager.

For a non-interactive render, use `.venv/bin/python fourier_text.py --render --text E --font "DejaVu Sans" --width 320 --height 240 --beads 4 --no-preview`.

```powershell
manim -pql fourier_text.py DrawFourierSmooth
```

The original scene name is still supported for backward compatibility:

```powershell
manim -pql fourier_text.py DrawFourierSoomth
```

Manim will typically write the preview video to:

```text
media\videos\fourier_text\480p15\DrawFourierSmooth.mp4
```

## Customize the Animation

The quickest path is to edit `DEFAULT_CONFIG` in [`fourier_text.py`](fourier_text.py).

### Change the text

```python
from fourier_drawing.config import FourierDrawingConfig, TextSource

DEFAULT_CONFIG = FourierDrawingConfig(
    source=TextSource(text="Hello", font="Aptos"),
    order=160,
    samples=5000,
    draw_duration=12.0,
)
```

### Build your own scene

```python
from fourier_drawing.config import FourierDrawingConfig, SvgSource
from fourier_drawing.scenes import FourierDrawingScene


class LogoScene(FourierDrawingScene):
    drawing_config = FourierDrawingConfig(
        source=SvgSource("assets/logo.svg"),
        order=180,
        samples=6000,
        draw_duration=12.0,
        sort_by_amplitude=True,
    )
```

Then render it with:

```powershell
manim -pqh my_scene.py LogoScene
```

## Configuration Guide

| Option | What it controls | Typical adjustment |
| --- | --- | --- |
| `source` | Input outline from text or SVG | Change the text, font, or SVG path |
| `order` | Number of positive and negative Fourier frequencies | Increase for more detail, decrease for faster renders |
| `samples` | Path sampling density before decomposition | Increase for smoother outlines |
| `vector_scale` | Visual size of the epicycle chain | Increase when the trace looks too small |
| `preview_duration` | How long the vector grid spins before rearranging | Increase if you want a longer "math reveal" |
| `transition_duration` | Time spent moving from grid preview to connected chain | Increase for a calmer, more cinematic transition |
| `draw_duration` | Time spent tracing the final shape | Increase for slower, easier-to-follow motion |
| `track_color` / `trace_color` | Visual styling of the helper circles and final path | Use to match your own visual identity |
| `sort_by_amplitude` | Whether large vectors appear earlier in the chain | Useful for cleaner-looking epicycle layouts |

## Project Layout

```text
.
|-- fourier_drawing/
|   |-- config.py     # dataclasses and scene settings
|   |-- fourier.py    # path resampling and Fourier decomposition
|   |-- scenes.py     # reusable Manim scene implementation
|   `-- sources.py    # text/SVG outline extraction
|-- figs/             # demo assets used in the README
|-- fourier_text.py   # default entry point and compatibility scene
|-- pyproject.toml
`-- requirements.txt
```

## Quick Sanity Checks

The reusable math helpers can be verified without rendering a full video:

```powershell
python -m unittest discover tests
```

## Notes and Tradeoffs

- Disconnected contours are currently flattened into one sequential drawing path. That works well for many shapes, but complex multi-part glyphs may include connector strokes between contours.
- Render cost grows with both `order` and `samples`. Start with `-ql`, then move to higher quality once the motion feels right.
- Font support depends on your local machine. If a glyph renders incorrectly, explicitly choose a font that contains it.
