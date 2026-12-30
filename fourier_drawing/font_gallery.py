"""Browse rendered font collections as a grid of animated thumbnails."""

from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from io import BytesIO
import math
from pathlib import Path
from threading import Event
from time import monotonic
import tkinter as tk
from tkinter import ttk
from unicodedata import combining

import av
from PIL import ImageChops, ImageTk

from .preferences import load_window_settings, remember_fields, save_window_settings
from .font_collections import FontCollection, discover_collections
from .output_folders import PARTIAL_FONTS
from .live_export import sidecar_path
from .live_glyph import load_live_glyph
from .movie_sections import is_section_movie, read_sections
from .live_style_panel import LiveStyleWindow, restore_live_style


_IMAGE_SIZE = 76
_TILE_WIDTH = 92
_TILE_HEIGHT = 105
_FRAMES_PER_SECOND = 8
_MAX_FRAMES = 72
_WORKERS = 2
_OFFSCREEN_CLIPS = 24


@dataclass(frozen=True)
class _Clip:
    duration: float
    times: tuple[float, ...]
    frames: tuple[bytes, ...]
    width: int

    def frame_at(self, elapsed):
        return self.frames[bisect_right(self.times, elapsed % self.duration) - 1]


def _decode_clip(path, stopped, *, trim=False):
    # Keep only small samples of the display loop. Tk images are created on the UI thread.
    if stopped.is_set():
        return None
    try:
        section = read_sections(path)[1] if is_section_movie(path) else None
        with av.open(str(path)) as container:
            stream = next(iter(container.streams.video), None)
            if stream is None:
                return None
            stream.codec_context.thread_count = 1
            duration = float(stream.duration * stream.time_base) if stream.duration else (
                (container.duration or 0) / av.time_base
            )
            if section is not None:
                start, duration = section
                start += float((stream.start_time or 0) * stream.time_base)
                container.seek(int(start / stream.time_base), stream=stream)
            interval = max(1 / _FRAMES_PER_SECOND, duration / _MAX_FRAMES)
            rate = float(stream.average_rate or 30)
            first_time = None
            timestamps, pictures = [], []
            next_time = 0.0
            left = right = None
            for index, frame in enumerate(container.decode(stream)):
                if stopped.is_set():
                    return None
                if section is not None:
                    if frame.time is None or frame.time < start - 1e-6:
                        continue
                    position = frame.time - start
                    if position >= duration - 1e-6:
                        break
                    if not pictures:
                        position = 0.0
                else:
                    if first_time is None:
                        first_time = frame.time or 0.0
                    position = frame.time - first_time if frame.time is not None else index / rate
                sampled = len(pictures) < _MAX_FRAMES and position + 1e-6 >= next_time
                if not sampled and not trim:
                    if len(pictures) >= _MAX_FRAMES:
                        break
                    continue
                scale = min(1.0, _IMAGE_SIZE / max(frame.width, frame.height))
                image = frame.reformat(
                    width=max(1, round(frame.width * scale)),
                    height=max(1, round(frame.height * scale)),
                    format="rgb24",
                ).to_image()
                if trim:
                    red, green, blue = image.split()
                    bounds = ImageChops.lighter(ImageChops.lighter(red, green), blue).point(
                        lambda value: 255 if value > 8 else 0,
                    ).getbbox()
                    if bounds is not None:
                        left = bounds[0] if left is None else min(left, bounds[0])
                        right = bounds[2] if right is None else max(right, bounds[2])
                if sampled:
                    timestamps.append(position)
                    pictures.append(image)
                    next_time = (math.floor((position + 1e-6) / interval) + 1) * interval
            if pictures:
                if duration <= timestamps[-1]:
                    duration = timestamps[-1] + interval
                frames = []
                for image in pictures:
                    if left is not None:
                        image = image.crop((left, 0, right, image.height))
                    buffer = BytesIO()
                    image.save(buffer, format="PNG", compress_level=1)
                    frames.append(buffer.getvalue())
                return _Clip(duration, tuple(timestamps), tuple(frames), image.width)
    except (OSError, ValueError, av.FFmpegError):
        pass
    return None


def _load_live_clip(path, stopped):
    if stopped.is_set() or path is None:
        return None
    try:
        return load_live_glyph(path)
    except (OSError, ValueError):
        return None


def _live_size(glyph):
    width, height = glyph.pixel_size
    scale = _IMAGE_SIZE / max(width, height)
    return max(1, round(width * scale)), max(1, round(height * scale))


def _live_crop(glyph, style):
    size = _live_size(glyph)
    transparent = replace(style, show_background=False)
    duration = glyph.draw_frames / glyph.fps
    left, right = size[0], 0
    for sample in range(16):
        bounds = glyph.image(1, duration * sample / 16, size, transparent).getbbox()
        if bounds is not None:
            left, right = min(left, bounds[0]), max(right, bounds[2])
    if right <= left:
        return 0, 0, size[0], size[1]
    return max(0, left - 1), 0, min(size[0], right + 1), size[1]


def _packed_positions(positions, widths, viewport, spacing=0):
    x = y = 0
    for character, path in positions:
        width = 24 if character.isspace() and path is None else widths.get(path, _IMAGE_SIZE)
        if x and x + width > viewport:
            x, y = 0, y + _IMAGE_SIZE
        yield x, y, width, _IMAGE_SIZE
        x += width + spacing


def _positions(glyphs, sample):
    clips = {glyph.character: glyph.files[1] for glyph in glyphs}
    if sample:
        return tuple((character, clips.get(character)) for character in sample)
    return tuple(clips.items())


def _character_label(character):
    if character.isspace() or not character.isprintable():
        return f"U+{ord(character):04X}"
    if combining(character):
        return "◌" + character
    return character


@dataclass
class _Tile:
    path: Path | None
    border: int
    picture: int
    label: int
    message: int
    bounds: tuple[int, int, int, int]
    photo: tk.PhotoImage | None = None


class FontGallery:
    def __init__(
        self,
        parent,
        root: Path,
        *,
        open_directory: Callable[[Path], None],
        finish: Callable[[FontCollection], None],
    ):
        self.root = root
        self.open_directory = open_directory
        self.finish = finish
        self.collections = ()
        self.positions = ()
        self.window = tk.Toplevel(parent)
        self.window.title("Fourier Drawing – Beispielfläche")
        self.window.geometry("1050x720")
        self.window.minsize(580, 350)
        self.window.columnconfigure(0, weight=1)
        self.window.rowconfigure(0, weight=1)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Destroy>", self._destroyed)
        self.window.bind("<Escape>", lambda _: self.close())
        self.sample = tk.StringVar(self.window)
        self.live_only = tk.BooleanVar(self.window, False)
        self.compact = tk.BooleanVar(self.window, False)
        self.trim_preview = tk.BooleanVar(self.window, False)
        saved_spacing = tk.StringVar(self.window, "0")
        self._widths = {}
        self._live_boxes = {}
        self.live_window = None
        self.live_style = None
        self._geometry = {}
        remember_fields("gallery", sample=self.sample, live_only=self.live_only,
                        compact=self.compact, trim_preview=self.trim_preview, letter_spacing=saved_spacing)
        try:
            self.letter_spacing = max(0, int(saved_spacing.get()))
        except ValueError:
            self.letter_spacing = 0
        self.spacing_input = tk.StringVar(self.window, str(self.letter_spacing))
        self.status = tk.StringVar(self.window)

        panel = ttk.Frame(self.window, padding=12)
        panel.grid(sticky="nsew")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(3, weight=1)

        selection = ttk.Frame(panel)
        selection.grid(sticky="ew")
        selection.columnconfigure(1, weight=1)
        ttk.Label(selection, text="Schriftserie").grid(row=0, column=0, padx=(0, 8))
        self.library = ttk.Combobox(selection, state="readonly")
        self.library.grid(row=0, column=1, sticky="ew")
        self.library.bind("<<ComboboxSelected>>", self._remember_collection)
        ttk.Button(selection, text="Aktualisieren", command=self.present).grid(row=0, column=2, padx=(8, 0))
        self.folder_button = ttk.Button(selection, text="Ordner öffnen", command=self._open_folder)
        self.folder_button.grid(row=0, column=3, padx=(8, 0))
        self.finish_button = ttk.Button(selection, text="Fonts beschneiden", command=self._finish_font)
        self.finish_button.grid(row=0, column=4, padx=(8, 0))

        example = ttk.Frame(panel)
        example.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        example.columnconfigure(1, weight=1)
        ttk.Label(example, text="Beispieltext").grid(row=0, column=0, padx=(0, 8))
        ttk.Entry(example, textvariable=self.sample).grid(row=0, column=1, sticky="ew")
        ttk.Button(example, text="Ganzer Zeichensatz", command=lambda: self.sample.set("")).grid(
            row=0, column=2, padx=(8, 0),
        )

        ttk.Checkbutton(example, text="Nur Live-Schrift", variable=self.live_only, command=self._switch_view).grid(
            row=1, column=0, sticky="w", pady=(6, 0),
        )
        ttk.Checkbutton(
            example, text="Zwischenraum ausblenden", variable=self.compact, command=self._change_spacing,
        ).grid(row=1, column=1, sticky="w", padx=(8, 0), pady=(6, 0))
        self.live_button = ttk.Button(example, text="Live-Stil", command=self._open_live_style)
        self.live_button.grid(row=1, column=2, sticky="w", padx=(8, 0), pady=(6, 0))
        ttk.Checkbutton(
            example, text="Leeren Bildrand abschneiden", variable=self.trim_preview, command=self._switch_view,
        ).grid(row=2, column=0, sticky="w", pady=(6, 0))
        spacing_controls = ttk.Frame(example)
        spacing_controls.grid(row=2, column=1, sticky="w", padx=(8, 0), pady=(6, 0))
        ttk.Label(spacing_controls, text="Buchstabenabstand (px)").pack(side="left", padx=(0, 6))
        ttk.Entry(spacing_controls, textvariable=self.spacing_input, width=6).pack(side="left")

        partial = ttk.LabelFrame(panel, text="Teilgerenderte Schriftserien", padding=8)
        partial.grid(row=2, sticky="ew", pady=(8, 0))
        partial.columnconfigure(0, weight=1)
        self.partial_series = ttk.Combobox(partial, state="disabled")
        self.partial_series.grid(row=0, column=0, sticky="ew")
        self.partial_series.bind("<<ComboboxSelected>>", self._show_partial)
        self.partial_button = ttk.Button(partial, text="Teilserie ansehen", command=self._show_partial)
        self.partial_button.grid(row=0, column=1, padx=(8, 0))
        self.partial_status = ttk.Label(partial)
        self.partial_status.grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.partial_indices = ()

        grid = ttk.Frame(panel)
        grid.grid(row=3, column=0, sticky="nsew", pady=(10, 6))
        grid.columnconfigure(0, weight=1)
        grid.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(grid, background="#0d0f12", highlightthickness=0, yscrollincrement=24, takefocus=True)
        self.canvas.grid(sticky="nsew")
        scrollbar = ttk.Scrollbar(grid, orient="vertical", command=self._scroll)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.canvas.bind("<Configure>", self._layout)
        self.canvas.bind("<Button-1>", lambda _: self.canvas.focus_set())
        self.canvas.bind("<MouseWheel>", self._mouse_wheel)
        self.canvas.bind("<Button-4>", self._mouse_wheel)
        self.canvas.bind("<Button-5>", self._mouse_wheel)
        self.canvas.bind("<Up>", lambda _: self._scroll("scroll", -3, "units"))
        self.canvas.bind("<Down>", lambda _: self._scroll("scroll", 3, "units"))
        self.canvas.bind("<Prior>", lambda _: self._scroll("scroll", -1, "pages"))
        self.canvas.bind("<Next>", lambda _: self._scroll("scroll", 1, "pages"))
        self.canvas.bind("<Home>", lambda _: self._scroll("moveto", 0))
        self.canvas.bind("<End>", lambda _: self._scroll("moveto", 1))
        ttk.Label(panel, textvariable=self.status).grid(row=4, column=0, sticky="w")

        self._closed = False
        self._tiles = {}
        self._jobs = {}
        self._clips = OrderedDict()
        self._photos = {}
        self._wanted = ()
        self._started = monotonic()
        self._pool = ThreadPoolExecutor(max_workers=_WORKERS, thread_name_prefix="font-thumbnail")
        self._sample_trace = self.sample.trace_add("write", self._apply_selection)
        self._timer = self.window.after(0, self._tick)

        def update_spacing(*_):
            try:
                value = int(self.spacing_input.get())
            except ValueError:
                return
            if value >= 0:
                self.letter_spacing = value
                saved_spacing.set(str(value))
                if self.trim_preview.get():
                    self._layout()

        self.spacing_input.trace_add("write", update_spacing)

    @property
    def _selected(self):
        index = self.library.current()
        return self.collections[index] if 0 <= index < len(self.collections) else None

    def present(self, *, directory=None):
        selected = self._selected
        old_directory = selected.directory if selected is not None else None
        old_view = self.canvas.yview()[0]
        self.collections = discover_collections(self.root)
        self.library["values"] = tuple(collection.label for collection in self.collections)
        self._refresh_partial_series()
        if self.collections:
            preferred = directory or old_directory
            previous = str(preferred) if preferred else load_window_settings("gallery-series").get("directory")
            index = next((i for i, item in enumerate(self.collections) if str(item.directory) == previous), 0)
            self.library.current(index)
            if directory is not None and self.collections[index].directory == directory:
                save_window_settings("gallery-series", {"directory": str(directory)})
        else:
            self.library.set("")
        for _, stopped in self._jobs.values():
            stopped.set()
        self._clips.clear()
        self._widths.clear()
        self._live_boxes.clear()
        self._apply_selection()
        if self._selected is not None and self._selected.directory == old_directory:
            self._scroll("moveto", old_view)
        self.window.deiconify()
        self.window.lift()

    def _refresh_partial_series(self):
        partial_root = self.root / PARTIAL_FONTS
        previous = self.partial_series.get()
        self.partial_indices = tuple(
            index for index, collection in enumerate(self.collections)
            if collection.directory.is_relative_to(partial_root)
        )
        labels = tuple(
            f"{self.collections[index].label.removeprefix(PARTIAL_FONTS + ' / ')}"
            f" · {len(self.collections[index].glyphs)} Zeichen gerendert"
            for index in self.partial_indices
        )
        available = bool(labels)
        self.partial_series.configure(values=labels, state="readonly" if available else "disabled")
        self.partial_button.configure(state="normal" if available else "disabled")
        if available:
            self.partial_series.current(labels.index(previous) if previous in labels else 0)
            self.partial_status.configure(text="Zum Fertigrendern dieselbe Schrift mit denselben Einstellungen erneut starten.")
        else:
            self.partial_series.set("Keine teilgerenderten Schriftserien")
            self.partial_status.configure(text="")

    def _show_partial(self, _event=None):
        index = self.partial_series.current()
        if 0 <= index < len(self.partial_indices):
            self.library.current(self.partial_indices[index])
            self._remember_collection(None)

    def _remember_collection(self, _event):
        if self._selected is not None:
            save_window_settings("gallery-series", {"directory": str(self._selected.directory)})
        self._apply_selection()

    def _apply_selection(self, *_):
        collection = self._selected
        glyphs = collection.glyphs if collection is not None else ()
        self.positions = _positions(glyphs, self.sample.get())
        self._geometry = {glyph.files[1]: sidecar_path(glyph.files[0]) for glyph in glyphs}
        self.live_button.configure(state="normal" if glyphs else "disabled")
        state = "normal" if collection is not None else "disabled"
        self.folder_button.configure(state=state)
        self.finish_button.configure(state=state)
        self._clear_tiles()
        self._scroll("moveto", 0)

    def _switch_view(self):
        for _, stopped in self._jobs.values():
            stopped.set()
        self._clips.clear()
        self._widths.clear()
        self._live_boxes.clear()
        self._clear_tiles()
        self._layout()

    def _open_live_style(self):
        if not self.live_only.get():
            self.live_only.set(True)
            self._switch_view()
        if self.live_window is not None:
            self.live_window.lift()
            return
        if self.live_style is None:
            for path in self._geometry.values():
                glyph = _load_live_clip(path, Event())
                if glyph is not None:
                    self.live_style = restore_live_style(glyph.style)
                    break
            else:
                return
        self.live_window = LiveStyleWindow(
            self.window, self.live_style, self._apply_live_style, self._live_style_closed,
        )

    def _apply_live_style(self, style):
        self.live_style = style
        if self.live_only.get():
            if self.trim_preview.get():
                self._live_boxes.clear()
                self._widths.clear()
                self._measure_live_previews()
                self._layout()
            self._animate()

    def _live_style_closed(self):
        self.live_window = None

    def _open_folder(self):
        if self._selected is not None:
            self.open_directory(self._selected.directory)

    def _finish_font(self):
        if self._selected is not None:
            self.finish(self._selected)

    def _clear_tiles(self):
        self.canvas.delete("all")
        self._tiles.clear()
        self._photos.clear()

    def _scroll(self, *args):
        self.canvas.yview(*args)
        self._layout()
        return "break"

    def _mouse_wheel(self, event):
        if event.num == 4 or event.delta > 0:
            direction = -1
        elif event.num == 5 or event.delta < 0:
            direction = 1
        else:
            return None
        return self._scroll("scroll", direction * max(3, 3 * (abs(event.delta) // 120)), "units")

    def _change_spacing(self):
        self._clear_tiles()
        self._layout()

    def _layout(self, *_):
        viewport = self.canvas.winfo_width()
        if self.trim_preview.get():
            positions = tuple(_packed_positions(self.positions, self._widths, viewport, self.letter_spacing))
            height = positions[-1][1] + _IMAGE_SIZE if positions else 0
            self.canvas.configure(scrollregion=(0, 0, viewport, height))
            top = self.canvas.canvasy(0) - _IMAGE_SIZE
            bottom = self.canvas.canvasy(self.canvas.winfo_height())
            visible = {index: bounds for index, bounds in enumerate(positions) if top <= bounds[1] <= bottom}
        else:
            width, height = (_IMAGE_SIZE, _IMAGE_SIZE) if self.compact.get() else (_TILE_WIDTH, _TILE_HEIGHT)
            columns = max(1, viewport // width)
            rows = (len(self.positions) + columns - 1) // columns
            self.canvas.configure(scrollregion=(0, 0, columns * width, rows * height))
            first_row = max(0, int(self.canvas.canvasy(0)) // height)
            last_row = int(self.canvas.canvasy(self.canvas.winfo_height())) // height + 1
            visible = {
                index: (index % columns * width, index // columns * height, width, height)
                for index in range(first_row * columns, min(last_row * columns, len(self.positions)))
            }
        for index, tile in tuple(self._tiles.items()):
            if visible.get(index) != tile.bounds:
                self._tiles.pop(index)
                for item in (tile.border, tile.picture, tile.label, tile.message):
                    self.canvas.delete(item)
        for index, bounds in visible.items():
            if index not in self._tiles:
                self._tiles[index] = self._create_tile(index, bounds)
        self._wanted = tuple(dict.fromkeys(tile.path for tile in self._tiles.values() if tile.path is not None))
        wanted = set(self._wanted)
        for path, (_, stopped) in self._jobs.items():
            if path not in wanted:
                stopped.set()
        for path in self._wanted:
            if path in self._clips:
                self._clips.move_to_end(path)
        hidden = [path for path in self._clips if path not in wanted]
        for path in hidden[:-_OFFSCREEN_CLIPS]:
            del self._clips[path]
        self._report()

    def _create_tile(self, index, bounds):
        character, path = self.positions[index]
        x, y, width, height = bounds
        center = x + width / 2
        space = path is None and character.isspace()
        compact = self.compact.get() or self.trim_preview.get()
        bare = space or self.live_only.get() or compact
        inset = 0 if bare else 3
        border = self.canvas.create_rectangle(
            x + inset, y + inset, x + width - inset, y + height - inset,
            fill="#0d0f12" if bare else "#15181d", outline="" if bare else "#30353d",
        )
        picture_y = y + (height / 2 if compact else 42)
        picture = self.canvas.create_image(center, picture_y)
        label = self.canvas.create_text(
            center, y + 90, text="" if bare else _character_label(character), fill="#eef0f3",
        )
        text = "Lädt …" if path is not None else "" if space else "Fehlt"
        message = self.canvas.create_text(center, picture_y, text=text, fill="#b9c1cb")
        return _Tile(path, border, picture, label, message, bounds)

    def _report(self):
        collection = self._selected
        if collection is None:
            self.status.set("Noch keine gerenderten Schriftserien vorhanden.")
            return
        parts = [f"{len(collection.glyphs)} gerenderte Zeichen"]
        if self.sample.get():
            missing = sum(path is None and not character.isspace() for character, path in self.positions)
            parts.append(f"{len(self.positions)} im Beispiel")
            if missing:
                parts.append(f"{missing} davon fehlen")
        if any(path not in self._clips for path in self._wanted):
            parts.append("Vorschau wird geladen …")
        unreadable = sum(path in self._clips and self._clips[path] is None for path in self._wanted)
        if unreadable:
            noun = "Vorschauen" if unreadable > 1 else "Vorschau"
            if self.live_only.get():
                parts.append(f"{unreadable} Zeichen ohne lesbare Live-Geometrie")
            else:
                parts.append(f"{unreadable} sichtbare {noun} nicht lesbar")
        message = " · ".join(parts)
        if self.status.get() != message:
            self.status.set(message)

    def _measure_live_previews(self):
        changed = False
        for path in self._wanted:
            clip = self._clips.get(path)
            if clip is None or path in self._live_boxes:
                continue
            if self.live_style is None:
                self.live_style = restore_live_style(clip.style)
            box = _live_crop(clip, self.live_style)
            self._live_boxes[path] = box
            self._widths[path] = box[2] - box[0]
            changed = True
        return changed

    def _tick(self):
        trim = self.trim_preview.get()
        layout_changed = False
        for path, (future, stopped) in tuple(self._jobs.items()):
            if future.done():
                del self._jobs[path]
                if not stopped.is_set():
                    clip = future.result()
                    self._clips[path] = clip
                    if trim and isinstance(clip, _Clip) and self._widths.get(path) != clip.width:
                        self._widths[path] = clip.width
                        layout_changed = True

        if self.window.winfo_viewable():
            if trim and self.live_only.get():
                layout_changed |= self._measure_live_previews()
            if layout_changed:
                self._layout()
            for path in self._wanted:
                if len(self._jobs) >= _WORKERS:
                    break
                if path not in self._clips and path not in self._jobs:
                    stopped = Event()
                    if self.live_only.get():
                        future = self._pool.submit(_load_live_clip, self._geometry.get(path), stopped)
                    else:
                        future = self._pool.submit(_decode_clip, path, stopped, trim=trim)
                    self._jobs[path] = future, stopped
            self._animate()
            self._report()
        self._timer = self.window.after(100, self._tick)

    def _animate(self):
        elapsed = monotonic() - self._started
        photos = {}
        for path in self._wanted:
            clip = self._clips.get(path)
            if clip is None:
                continue
            if self.live_only.get():
                if self.live_style is None:
                    self.live_style = restore_live_style(clip.style)
                image = clip.image(1, elapsed % (clip.draw_frames / clip.fps), _live_size(clip), self.live_style)
                box = self._live_boxes.get(path)
                if box is not None:
                    image = image.crop(box)
                photos[path] = None, ImageTk.PhotoImage(image, master=self.canvas)
            else:
                data = clip.frame_at(elapsed)
                cached = self._photos.get(path)
                photos[path] = cached if cached is not None and cached[0] is data else (
                    data, tk.PhotoImage(master=self.canvas, data=data, format="png"),
                )
        for tile in self._tiles.values():
            if tile.path not in self._clips:
                continue
            if tile.path not in photos:
                self.canvas.itemconfigure(tile.message, text="Live fehlt" if self.live_only.get() else "Nicht lesbar")
                continue
            photo = photos[tile.path][1]
            if tile.photo is None:
                self.canvas.itemconfigure(tile.message, text="")
            if tile.photo is not photo:
                self.canvas.itemconfigure(tile.picture, image=photo)
                tile.photo = photo
        self._photos = photos

    def _destroyed(self, event):
        if event.widget is self.window:
            self._stop()

    def _stop(self):
        if self._closed:
            return
        self._closed = True
        self.window.after_cancel(self._timer)
        self.sample.trace_remove("write", self._sample_trace)
        for _, stopped in self._jobs.values():
            stopped.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._jobs.clear()
        self._tiles.clear()
        self._clips.clear()
        self._photos.clear()

    def close(self):
        if self.live_window is not None:
            self.live_window.close()
        self._stop()
        if self.window.winfo_exists():
            self.window.destroy()
