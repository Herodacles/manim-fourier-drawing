"""Browse and play locally rendered glyph videos in a Tk window."""

from functools import lru_cache
from itertools import chain
import math
import os
from pathlib import Path
import re
from time import monotonic
import tkinter as tk
from tkinter import filedialog, ttk

import av
from PIL import Image, ImageTk

from .preferences import load_window_settings, remember_fields, save_window_settings
from .live_export import sidecar_path
from .live_glyph import load_live_glyph
from .live_style_panel import LiveStyleWindow, restore_live_style
from .output_folders import SINGLE_GLYPH, SINGLE_TEXT
from .movie_sections import is_section_movie, read_sections, section_movie_name


_VIDEO = re.compile(r"(.+)([0123])\.mp4", re.DOTALL)
_NUMBERED_VIDEO = re.compile(r"(.+)([0123])-([0-9]+)\.mp4", re.DOTALL)
_INTRO = 3  # Keep the existing h1–h3 indices for the live renderer.
_PARTS = ("h1 Aufbau", "h2 Anzeige", "h3 Abklingen", "h0 Fourier")
_PLAY_ORDER = (_INTRO, 0, 1, 2)


def find_video_sets(root):
    results = {}
    for folder, children, files in os.walk(root):
        children[:] = sorted(child for child in children if not child.startswith("."))
        directory = Path(folder)
        relative = directory.relative_to(root)
        runs = {}
        chaptered = []
        for name in sorted(files):
            parts = section_movie_name(name)
            if parts is not None:
                stem, suffix = parts
                chaptered.append((stem, suffix, (directory / name,) * 4, None))
                continue
            for pattern in (_NUMBERED_VIDEO, _VIDEO):
                match = pattern.fullmatch(name)
                if match:
                    stem, part, *number = match.groups()
                    suffix = number[0] if number else ""
                    runs.setdefault((stem, suffix), {})[int(part)] = directory / name

        used = set()
        accepted = []
        numbered_intros = set()
        # A numbered trio takes precedence if its filenames also resemble a plain trio.
        for (stem, suffix), videos in sorted(runs.items(), key=lambda run: (not run[0][1], run[0])):
            if not all(index in videos for index in (1, 2, 3)):
                continue
            clips = tuple(videos[index] for index in (1, 2, 3))
            if used.intersection(clips):
                continue
            # h0-11, h0-12 and h0-13 can look like a literal h0-1 trio.
            if not suffix and numbered_intros.issuperset(clips) and not sidecar_path(clips[0]).is_file():
                continue
            intro = videos.get(0)
            if suffix and intro is not None:
                numbered_intros.add(intro)
            used.update(clips)
            accepted.append((stem, suffix, clips, intro))

        # A filename can look like an intro and also belong to a complete older trio.
        for stem, suffix, clips, intro in (*chaptered, *accepted):
            if intro is not None and intro not in used:
                clips += (intro,)
                used.add(intro)
            label = f"{stem} · Lauf {suffix}" if suffix else stem
            if relative.parts:
                label += f"  ·  {relative}"
            entry = label
            duplicate = 2
            while entry in results:
                entry = f"{label} ({duplicate})"
                duplicate += 1
            results[entry] = clips
    return results


def parse_seconds(value):
    if not value.strip():
        return None
    try:
        seconds = float(value.strip().replace(",", "."))
        if math.isfinite(seconds) and seconds >= 0:
            return seconds
    except ValueError:
        pass
    raise ValueError("Bitte eine gültige Anzeigezeit ab 0 Sekunden eingeben.")


def source_time(elapsed, original, seconds, *, loop=False):
    if loop:
        return elapsed % original
    return min(elapsed / seconds, 1.0) * original


@lru_cache(maxsize=1)
def _transparency_grid(size):
    tile = 12
    width, height = (math.ceil(edge / tile) for edge in size)
    colors = ((208, 208, 208, 255), (176, 176, 176, 255))
    grid = Image.new("RGBA", (width, height))
    grid.putdata([colors[(x + y) % 2] for y in range(height) for x in range(width)])
    return grid.resize((width * tile, height * tile), Image.Resampling.NEAREST).crop((0, 0, *size))


def _live_preview(picture):
    return Image.alpha_composite(_transparency_grid(picture.size), picture)


class VideoReader:
    def __init__(self, path, *, section=None):
        self.container = av.open(str(path))
        try:
            self.stream = self.container.streams.video[0]
            self.offset = float((self.stream.start_time or 0) * self.stream.time_base)
            if self.stream.duration:
                self.seconds = float(self.stream.duration * self.stream.time_base)
            else:
                self.seconds = (self.container.duration or 0) / av.time_base
            if self.seconds <= 0:
                raise ValueError("Die Videolänge konnte nicht gelesen werden.")
            self.sectioned = section is not None
            if section is not None:
                start, self.seconds = section
                self.offset += start
                if start:
                    timestamp = round(self.offset / self.stream.time_base)
                    self.container.seek(timestamp, stream=self.stream)
            self.position = 0.0
            self._reset()
        except (IndexError, ValueError, av.FFmpegError):
            self.close()
            raise

    def _reset(self):
        self.frames = self.container.decode(self.stream)
        self.current = None
        self.pending = next(self.frames, None)

    def frame_at(self, position):
        if self.sectioned:
            position = min(position, max(0.0, self.seconds - 0.00001))
        if position < self.position:
            timestamp = int((position + self.offset) / self.stream.time_base)
            self.container.seek(timestamp, stream=self.stream)
            self._reset()
        self.position = position
        while self.pending is not None and (self.pending.time or 0) - self.offset <= position + 1e-6:
            self.current = self.pending
            self.pending = next(self.frames, None)
        return self.current or self.pending

    def close(self):
        self.container.close()


class VideoPlayer:
    def __init__(self, parent, directory, *, render_font):
        self.window = tk.Toplevel(parent)
        self.window.title("Fourier Drawing – Animierte Buchstaben")
        self.window.minsize(465, 440)
        self.window.columnconfigure(0, weight=1)
        self.window.rowconfigure(0, weight=1)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.default_directory = directory
        saved = load_window_settings("player-folder").get("path")
        self.directory = Path(saved) if isinstance(saved, str) and Path(saved).is_dir() else directory
        self.playlist = iter(())
        self.all_characters = False
        self.reader = None
        self.timer = None
        self.frame = None
        self.photo = None
        self.part = 0
        self.source_position = 0.0
        self.source_duration = 0.0
        self.current_file = None
        self.live_path = None
        self.live_glyph = None
        self.live_style = None
        self.live_window = None
        self.live_active = False
        self.times = tuple(tk.StringVar(self.window) for _ in _PARTS)
        self.speeds = tuple(tk.StringVar(self.window, "1") for _ in _PARTS)
        self.selection = tk.StringVar(self.window)
        remember_fields("playback", selection=self.selection,
                        **{f"time_{index}": value for index, value in enumerate(self.times)},
                        **{f"speed_{index}": value for index, value in enumerate(self.speeds)})
        self.status = tk.StringVar(self.window)

        panel = ttk.Frame(self.window, padding=12)
        panel.grid(sticky="nsew")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(1, weight=1)
        top = ttk.Frame(panel)
        top.grid(sticky="ew", pady=(0, 8))
        top.columnconfigure(0, weight=1)
        self.library = ttk.Combobox(top, state="readonly", textvariable=self.selection, width=35)
        self.library.grid(row=0, column=0, sticky="ew")
        self.library.bind("<<ComboboxSelected>>", self.show_selection)
        ttk.Button(top, text="Ordner wählen", command=self.choose_directory).grid(row=0, column=1, padx=(8, 0))

        self.canvas = tk.Canvas(panel, width=460, height=355, background="black", highlightthickness=0)
        self.canvas.grid(row=1, column=0, sticky="nsew")
        self.canvas_image = self.canvas.create_image(0, 0)
        self.canvas.bind("<Configure>", self.draw)

        controls = ttk.Frame(panel)
        controls.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        ttk.Label(controls, text="Anzeigezeit (s)").grid(row=0, column=0, sticky="w")
        ttk.Label(controls, text="Tempo (×)").grid(row=1, column=0, sticky="w")
        for column, part in enumerate(_PLAY_ORDER, start=1):
            controls.columnconfigure(column, weight=1)
            ttk.Entry(controls, textvariable=self.times[part], width=7).grid(row=0, column=column, pady=(0, 4))
            ttk.Entry(controls, textvariable=self.speeds[part], width=7).grid(row=1, column=column, pady=(0, 4))
            ttk.Button(controls, text=_PARTS[part], command=lambda part=part: self.play((part,))).grid(
                row=2, column=column, sticky="ew", padx=(4, 0),
            )
        ttk.Label(controls, text="Anzeigezeit leer = Originallänge · 0 = überspringen").grid(
            row=3, column=0, columnspan=5, sticky="w", pady=(6, 0),
        )
        actions = ttk.Frame(panel)
        actions.grid(row=3, column=0, sticky="w", pady=(10, 6))
        ttk.Button(actions, text="Phasen abspielen", command=lambda: self.play(_PLAY_ORDER)).pack(side="left")
        ttk.Button(actions, text="Stopp", command=self.stop).pack(side="left", padx=(8, 0))
        self.batch_button = ttk.Button(actions, text="Ganze Schriftart rendern", command=render_font)
        self.batch_button.pack(side="left", padx=(8, 0))
        live_actions = ttk.Frame(panel)
        live_actions.grid(row=4, column=0, sticky="w", pady=(0, 6))
        ttk.Button(live_actions, text="Alle abspielen", command=self.play_all).pack(side="left")
        self.next_button = ttk.Button(live_actions, text="Weiter", command=self.next_character, state="disabled")
        self.next_button.pack(side="left", padx=8)
        ttk.Button(live_actions, text="Live-Stil", command=self.open_live_style).pack(side="left")
        self.original_button = ttk.Button(live_actions, text="MP4 anzeigen", state="disabled", command=self.show_original)
        self.original_button.pack(side="left", padx=(8, 0))
        ttk.Label(panel, textvariable=self.status, wraplength=460).grid(row=5, column=0, sticky="w")

    def present(self, *, files=None, stem=None):
        if files is not None:
            self.directory = self.default_directory
        previous = self.selection.get()
        self.sets = find_video_sets(self.directory)
        self.library.configure(values=tuple(self.sets))
        if files is not None:
            preferred = next((name for name, paths in self.sets.items() if paths == files), None)
        else:
            preferred = previous if previous in self.sets else None
            if preferred is None and stem:
                matches = re.compile(rf"{re.escape(stem)}1(?:-([0-9]+))?\.mp4")
                runs = []
                for name, paths in self.sets.items():
                    match = matches.fullmatch(paths[0].name)
                    chaptered = section_movie_name(paths[0])
                    run = (chaptered[1] or "1") if chaptered and chaptered[0] == stem else None
                    if match:
                        run = match[1] or "1"
                    if paths[0].parent in (self.directory, self.directory / SINGLE_GLYPH, self.directory / SINGLE_TEXT) and run is not None:
                        try:
                            runs.append((paths[0].stat().st_mtime_ns, int(run), name))
                        except OSError:
                            continue
                preferred = max(runs)[2] if runs else None
        self.selection.set(preferred or next(iter(self.sets), ""))
        self.window.deiconify()
        self.window.lift()
        if files is not None and preferred:
            self.play(_PLAY_ORDER if files[0].parent.name == SINGLE_TEXT else (1,))
        elif self.reader is None or previous != self.selection.get():
            self.show_selection()

    def choose_directory(self):
        initial = self.directory if self.directory.is_dir() else self.directory.parent
        folder = filedialog.askdirectory(parent=self.window, initialdir=initial, mustexist=True)
        if folder:
            self.stop()
            self.directory = Path(folder)
            save_window_settings("player-folder", {"path": folder})
            self.present()

    def show_selection(self, _event=None):
        self.stop()
        files = self.sets.get(self.selection.get())
        self._select_live_asset(files)
        self.part = 0
        self.source_position = 0.0
        self.current_file = files[0] if files else None
        self.frame = None
        self.draw()
        if files is None:
            self.status.set("Keine vollständigen Videosätze gefunden.")
            return
        try:
            reader = self._reader_for(files[0], 0)
            try:
                self.frame = reader.frame_at(0.0)
            finally:
                reader.close()
            self.draw()
            self.status.set("Bereit")
        except (OSError, ValueError, IndexError, av.FFmpegError) as exc:
            self.status.set(f"Video konnte nicht geöffnet werden. {exc}")

    def _select_live_asset(self, files):
        path = sidecar_path(files[0]) if files else None
        if path == self.live_path:
            return
        if self.live_window is not None:
            self.live_window.close()
        self.live_path = path
        self.live_glyph = None
        self.live_style = None
        self.live_active = False
        self.original_button.configure(state="disabled")

    def open_live_style(self):
        if self.live_path is None or not self.live_path.is_file():
            self.status.set("Für Live-Ebenen im Renderfenster neue Buchstabenvideos erstellen.")
            return
        if self.live_glyph is None:
            try:
                self.live_glyph = load_live_glyph(self.live_path)
            except (OSError, ValueError) as exc:
                self.status.set(f"Live-Ebenen konnten nicht geöffnet werden. {exc}")
                return
            self.live_style = restore_live_style(self.live_glyph.style)
        self._apply_live_style(self.live_style)
        if self.live_window is None:
            self.live_window = LiveStyleWindow(
                self.window, self.live_style, self._apply_live_style, self._live_style_closed,
            )
        else:
            self.live_window.lift()

    def _apply_live_style(self, style):
        self.live_style = style
        self.live_active = True
        self.original_button.configure(state="normal")
        self.draw()

    def _live_style_closed(self):
        self.live_window = None

    def show_original(self):
        self.live_active = False
        self.original_button.configure(state="disabled")
        try:
            if self.reader is not None:
                self.frame = self.reader.frame_at(self.source_position)
            elif self.current_file is not None:
                reader = self._reader_for(self.current_file, self.part)
                try:
                    self.frame = reader.frame_at(self.source_position)
                finally:
                    reader.close()
            self.draw()
        except (OSError, ValueError, IndexError, av.FFmpegError) as exc:
            self.status.set(f"MP4 konnte nicht geöffnet werden. {exc}")

    def draw(self, _event=None):
        if self.frame is None:
            self.photo = None
            self.canvas.itemconfigure(self.canvas_image, image="")
            return
        width, height = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        scale = min(width / self.frame.width, height / self.frame.height)
        size = max(1, round(self.frame.width * scale)), max(1, round(self.frame.height * scale))
        if self.live_active:
            position = self.source_position
            if self.part == _INTRO and self.source_duration:
                position *= self.live_glyph.intro_duration / self.source_duration
            picture = self.live_glyph.image(self.part, position, size, self.live_style)
            picture = _live_preview(picture)
        else:
            picture = self.frame.reformat(width=size[0], height=size[1], format="rgb24").to_image()
        self.photo = ImageTk.PhotoImage(picture, master=self.window)
        self.canvas.coords(self.canvas_image, width // 2, height // 2)
        self.canvas.itemconfigure(self.canvas_image, image=self.photo)

    def _reader_for(self, file, part):
        if is_section_movie(file):
            return VideoReader(file, section=read_sections(file)[part])
        return VideoReader(file)

    def _play_settings(self, part):
        seconds = parse_seconds(self.times[part].get())
        speed = parse_seconds(self.speeds[part].get())
        speed = 1.0 if speed is None else speed
        if not speed:
            raise ValueError("Das Tempo muss größer als 0 sein.")
        return seconds, speed

    def play(self, parts):
        files = self.sets.get(self.selection.get())
        if files is None:
            self.status.set("Bitte einen fertigen Videosatz wählen.")
            return
        self._select_live_asset(files)
        parts = [part for part in parts if part < len(files)]
        if not parts:
            self.status.set("Für h0 das Buchstabenvideo neu rendern.")
            return
        try:
            requested = [(part, files[part], *self._play_settings(part)) for part in parts]
        except ValueError as exc:
            self.stop()
            self.status.set(str(exc))
            return
        self.stop()
        self.playlist = iter(entry for entry in requested if entry[2] != 0)
        self._advance("Keine Phase mit positiver Anzeigezeit ausgewählt.")

    def play_all(self):
        characters = tuple(
            (name, files) for name, files in self.sets.items()
            if SINGLE_TEXT not in files[0].relative_to(self.directory).parts
            and (re.fullmatch(r"U\+[0-9A-Fa-f]{4,6}", files[0].parent.name)
                 or (is_section_movie(files[0]) and len(section_movie_name(files[0])[0]) == 1)
                 or re.fullmatch(r".1(?:-[0-9]+)?\.mp4", files[0].name, re.DOTALL))
        )
        self.stop()
        if not characters:
            self.status.set("Keine fertigen Einzelzeichen in diesem Ordner gefunden.")
            return
        try:
            settings = {part: self._play_settings(part) for part in _PLAY_ORDER
                         if any(part < len(files) for _, files in characters)}
        except ValueError as exc:
            self.status.set(str(exc))
            return
        entries = tuple(
            (part, files[part], *settings[part], (name, files))
            for name, files in characters
            for part in _PLAY_ORDER
            if part < len(files) and settings[part][0] != 0
        )
        if not entries:
            self.status.set("Keine Phase mit positiver Anzeigezeit ausgewählt.")
            return
        self.all_characters = True
        self.next_button.configure(state="normal")
        self.playlist = iter(entries)
        self._advance()

    def next_character(self):
        if self.all_characters:
            if self.timer is not None:
                self.window.after_cancel(self.timer)
            current = self.selection.get()
            for item in self.playlist:
                if item[4][0] != current:
                    self.playlist = chain((item,), self.playlist)
                    break
            self._advance()

    def _advance(self, finished="Wiedergabe beendet."):
        self.timer = None
        if self.reader is not None:
            self.reader.close()
            self.reader = None
        item = next(self.playlist, None)
        if item is None:
            self.all_characters = False
            self.next_button.configure(state="disabled")
            self.status.set(finished)
            return
        self.part, file, seconds, self.speed, *character = item
        if character:
            name, files = character[0]
            self.selection.set(name)
            self._select_live_asset(files)
        self.source_position = 0.0
        self.current_file = file
        try:
            self.reader = self._reader_for(file, self.part)
            self.source_duration = self.reader.seconds
            base_duration = self.source_duration if seconds is None else seconds
            self.seconds = base_duration / self.speed
            if not math.isfinite(self.seconds) or self.seconds <= 0:
                raise ValueError("Anzeigezeit und Tempo ergeben keine gültige Abspieldauer.")
            self.frame = self.reader.frame_at(0.0)
            self.draw()
        except (OSError, ValueError, IndexError, av.FFmpegError) as exc:
            if self.all_characters:
                self.status.set(f"Zeichen übersprungen. {exc}")
                self.timer = self.window.after(1, self._advance)
            else:
                self.stop()
                self.status.set(f"Video konnte nicht geöffnet werden. {exc}")
            return
        self.started = monotonic()
        self._tick()

    def _tick(self):
        self.timer = None
        elapsed = min(monotonic() - self.started, self.seconds)
        try:
            self.source_position = (elapsed * self.speed) % self.reader.seconds if self.part == 1 else (
                source_time(elapsed, self.reader.seconds, self.seconds)
            )
            if self.live_active:
                self.draw()
            else:
                frame = self.reader.frame_at(self.source_position)
                if frame is not self.frame:
                    self.frame = frame
                    self.draw()
        except (OSError, ValueError, av.FFmpegError) as exc:
            if self.all_characters:
                self.status.set(f"Zeichen übersprungen. {exc}")
                self.timer = self.window.after(1, self._advance)
            else:
                self.stop()
                self.status.set(f"Video konnte nicht abgespielt werden. {exc}")
            return
        timing = f"{elapsed:.1f} / {self.seconds:.1f} s".replace(".", ",")
        prefix = f"{self.selection.get()} · " if self.all_characters else ""
        self.status.set(f"{prefix}{_PARTS[self.part]} · {timing}")
        if elapsed >= self.seconds:
            self.timer = self.window.after(1, self._advance)
        else:
            interval = max(1, math.ceil(min(0.025, self.seconds - elapsed) * 1000))
            self.timer = self.window.after(interval, self._tick)

    def stop(self):
        if self.timer is not None:
            self.window.after_cancel(self.timer)
            self.timer = None
        if self.reader is not None:
            self.reader.close()
            self.reader = None
        self.playlist = iter(())
        self.all_characters = False
        self.next_button.configure(state="disabled")
        self.status.set("Wiedergabe gestoppt.")

    def close(self):
        self.stop()
        if self.live_window is not None:
            self.live_window.close()
        self.window.destroy()
