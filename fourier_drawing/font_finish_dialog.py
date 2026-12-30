"""Desktop controls for cropping and scaling a rendered font."""

from math import ceil
from queue import Empty, SimpleQueue
from threading import Event, Thread
from time import monotonic
import tkinter as tk
from tkinter import ttk

from .font_finish import finish_collection, finish_collection_font_pair, finish_collection_sizes
from .preferences import FONT_EXPORT_PRESETS, load_export_sizes, remember_fields, save_export_sizes


def _duration(seconds):
    minutes, seconds = divmod(max(0, ceil(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} Std. {minutes:02d} Min."
    if minutes:
        return f"{minutes} Min. {seconds:02d} Sek."
    return f"{seconds} Sek."


class FontFinishDialog:
    def __init__(self, parent, fonts_root, collection, *, open_directory, on_finished):
        self.window = tk.Toplevel(parent)
        self.window.title("Fonts beschneiden")
        self.window.transient(parent)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.fonts_root = fonts_root
        self.collection = collection
        self.open_directory = open_directory
        self.on_finished = on_finished
        self.output = SimpleQueue()
        self.cancelled = Event()
        self.busy = False
        self.close_on_finish = False
        self.destination = None
        self.started_at = 0.0
        self.last_progress = None
        self.estimated_finish = None

        saved = load_export_sizes()
        presets = {(value, value) for value in FONT_EXPORT_PRESETS}
        custom = next((size for size in saved if size not in presets), None)
        width, height = custom or saved[0]
        self.mode = tk.StringVar(self.window, "font")
        self.use_custom_size = tk.BooleanVar(self.window, custom is not None)
        self.width = tk.StringVar(self.window, str(width))
        self.height = tk.StringVar(self.window, str(height))
        self.padding = tk.StringVar(self.window, "8")
        self.font_padding = tk.StringVar(self.window, "2")
        self.status = tk.StringVar(self.window, "Bereit")
        self.count = tk.StringVar(self.window, "0 %")
        self.remaining = tk.StringVar(self.window)
        self.notice = tk.StringVar(self.window)

        frame = ttk.Frame(self.window, padding=16)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        ttk.Label(frame, text=collection.label, wraplength=460).grid(row=0, sticky="w", pady=(0, 10))
        modes = ttk.Frame(frame)
        modes.grid(row=1, sticky="w")
        self.mode_buttons = []
        for mode, label in (("font", "Font für Web und 32 × 32 Blöcke"),
                            ("scale", "Auf feste Zielgrößen skalieren"),
                            ("crop", "Zuschnitt mit variabler Zeichenbreite")):
            button = ttk.Radiobutton(modes, text=label, value=mode, variable=self.mode, command=self._update_controls)
            button.pack(anchor="w")
            self.mode_buttons.append(button)

        targets = ttk.LabelFrame(frame, text="Quadratische Zielgrößen (px)", padding=(10, 7))
        targets.grid(row=2, sticky="ew", pady=(10, 8))
        choices = ttk.Frame(targets)
        choices.pack(anchor="w")
        self.sizes = {}
        self.size_buttons = []
        for value in FONT_EXPORT_PRESETS:
            selected = tk.BooleanVar(self.window, (value, value) in saved)
            self.sizes[value] = selected
            button = ttk.Checkbutton(choices, text=str(value), variable=selected)
            button.pack(side="left", padx=(0, 12))
            self.size_buttons.append(button)

        dimensions = ttk.Frame(targets)
        dimensions.pack(anchor="w", pady=(6, 0))
        custom_button = ttk.Checkbutton(
            dimensions, text="Eigene Größe", variable=self.use_custom_size, command=self._update_controls,
        )
        custom_button.pack(side="left", padx=(0, 12))
        self.size_buttons.append(custom_button)
        width_entry = ttk.Entry(dimensions, textvariable=self.width, width=6)
        height_entry = ttk.Entry(dimensions, textvariable=self.height, width=6)
        width_entry.pack(side="left")
        ttk.Label(dimensions, text="×").pack(side="left", padx=5)
        height_entry.pack(side="left")
        self.dimension_entries = (width_entry, height_entry)

        margin = ttk.Frame(frame)
        margin.grid(row=3, sticky="w", pady=4)
        ttk.Label(margin, text="Rand (px)").pack(side="left", padx=(0, 12))
        self.margin_field = ttk.Spinbox(margin, from_=0, to=128, textvariable=self.padding, width=6)
        self.margin_field.pack(side="left")

        progress = ttk.LabelFrame(frame, text="Gesamtfortschritt", padding=(10, 8))
        progress.grid(row=4, sticky="ew", pady=(9, 7))
        progress.columnconfigure(0, weight=1)
        ttk.Label(progress, textvariable=self.count).grid(row=0, column=0, sticky="w")
        ttk.Label(progress, textvariable=self.remaining).grid(row=0, column=1, sticky="e", padx=(10, 0))
        style_name = "FontExport.Horizontal.TProgressbar"
        ttk.Style(self.window).configure(
            style_name, thickness=12, background="#19835f", troughcolor="#dce5e2", borderwidth=0,
        )
        self.bar = ttk.Progressbar(progress, mode="determinate", style=style_name, maximum=100, value=0)
        self.bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 7))
        ttk.Label(progress, textvariable=self.status, wraplength=420).grid(
            row=2, column=0, columnspan=2, sticky="w",
        )

        actions = ttk.Frame(frame)
        actions.grid(row=5, sticky="w", pady=(5, 0))
        self.start_button = ttk.Button(actions, text="Endfonts erstellen", command=self.start)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(actions, text="Anhalten", command=self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=8)
        self.open_button = ttk.Button(
            actions, text="Ergebnisordner öffnen", command=lambda: self.open_directory(self.destination),
            state="disabled",
        )
        self.open_button.pack(side="left")
        ttk.Label(frame, textvariable=self.notice, wraplength=460).grid(row=6, sticky="w")
        remember_fields(
            "finish", mode=self.mode, custom=self.use_custom_size, width=self.width,
            height=self.height, padding=self.padding, font_padding=self.font_padding,
            **{f"size_{size}": variable for size, variable in self.sizes.items()},
        )
        self._update_controls()

    def _update_controls(self):
        mode = self.mode.get()
        scale = mode == "scale" and not self.busy
        self.margin_field.configure(textvariable=self.font_padding if mode == "font" else self.padding,
                                    to=14 if mode == "font" else 128)
        for button in (*self.mode_buttons, self.margin_field):
            button.configure(state="disabled" if self.busy else "normal")
        for button in self.size_buttons:
            button.configure(state="normal" if scale else "disabled")
        for field in self.dimension_entries:
            field.configure(state="normal" if scale and self.use_custom_size.get() else "disabled")

    def _selected_sizes(self):
        sizes = [(value, value) for value, selected in self.sizes.items() if selected.get()]
        if self.use_custom_size.get():
            try:
                custom = (int(self.width.get()), int(self.height.get()))
            except ValueError as exc:
                raise ValueError("Bitte ganze Zahlen für Breite und Höhe eingeben.") from exc
            sizes.append(custom)
        if not sizes:
            raise ValueError("Bitte mindestens eine Zielgröße auswählen.")
        if any(length < 16 or length > 2048 or length % 2 for size in sizes for length in size):
            raise ValueError("Breite und Höhe müssen gerade Werte zwischen 16 und 2048 Pixeln sein.")
        return tuple(dict.fromkeys(sizes))

    def start(self):
        if self.busy:
            return
        mode = self.mode.get()
        try:
            padding = int(self.font_padding.get() if mode == "font" else self.padding.get())
        except ValueError:
            self.status.set("Bitte eine ganze Zahl für den Rand eingeben.")
            return
        try:
            maximum = 14 if mode == "font" else 128
            if not 0 <= padding <= maximum:
                raise ValueError(f"Der Rand muss zwischen 0 und {maximum} Pixeln liegen.")
            sizes = self._selected_sizes() if mode == "scale" else ()
            for size in sizes:
                if min(size) <= 2 * ((padding + 1) // 2 * 2):
                    raise ValueError(f"Der Rand ist zu groß für {size[0]} × {size[1]} Pixel.")
        except ValueError as exc:
            self.status.set(str(exc))
            return

        self.notice.set("")
        if sizes:
            try:
                save_export_sizes(sizes)
            except OSError:
                self.notice.set("Die Größenauswahl konnte nicht als Vorgabe gespeichert werden.")

        self.cancelled.clear()
        self.busy = True
        self._update_controls()
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.open_button.configure(state="disabled")
        self.last_progress = None
        self.estimated_finish = None
        self.started_at = monotonic()
        self.bar.configure(maximum=100, value=0)
        self.count.set("0 %")
        self.remaining.set("Restzeit wird geschätzt …")
        self.status.set("Clips werden geprüft.")
        Thread(target=self._work, args=(mode, sizes, padding), daemon=True).start()
        self.window.after(80, self._poll)

    def _work(self, mode, sizes, padding):
        try:
            options = {
                "padding": padding,
                "progress": lambda text: self.output.put(("notice", text)) if "Live-Geometrie" in text else None,
                "report": lambda update: self.output.put(("progress", update)),
                "is_stopped": self.cancelled.is_set,
            }
            if mode == "font":
                destination = finish_collection_font_pair(self.collection, self.fonts_root, **options)
            elif mode == "crop":
                destination = finish_collection(
                    self.collection, self.fonts_root, mode="crop", size=(0, 0), **options,
                )
            else:
                destination = finish_collection_sizes(self.collection, self.fonts_root, sizes=sizes, **options)
        except Exception as exc:
            self.output.put(("error", str(exc)))
        else:
            self.output.put(("done", destination))

    def _show_progress(self, update):
        previous = self.last_progress
        self.last_progress = update
        if update.completed and (previous is None or update.completed > previous.completed):
            elapsed = monotonic() - self.started_at
            self.estimated_finish = self.started_at + elapsed * update.total / update.completed
        self.bar.configure(maximum=update.total, value=update.completed)
        percentage = update.completed * 100 // update.total
        self.count.set(f"{percentage} %  ·  {update.exported} / {update.export_total} Clips exportiert")
        self.status.set(update.message)

    def _update_time(self):
        if self.cancelled.is_set() or self.last_progress is None:
            return
        update = self.last_progress
        if update.completed == update.total:
            self.remaining.set("Wird gespeichert …")
        elif self.estimated_finish is not None:
            remaining = self.estimated_finish - monotonic()
            self.remaining.set(f"Restzeit ca. {_duration(remaining)}" if remaining > 0 else "Restzeit wird neu geschätzt …")

    def _poll(self):
        while True:
            try:
                kind, value = self.output.get_nowait()
            except Empty:
                self._update_time()
                self.window.after(80, self._poll)
                return
            if kind == "progress":
                if not self.cancelled.is_set():
                    self._show_progress(value)
                continue
            if kind == "notice":
                self.notice.set(value)
                continue
            self.busy = False
            self._update_controls()
            self.start_button.configure(state="normal")
            self.stop_button.configure(state="disabled")
            self.remaining.set("")
            if kind == "error":
                self.status.set(f"Zuschnitt fehlgeschlagen. {value}")
            elif value is None:
                self.status.set("Zuschnitt angehalten.")
            else:
                self.destination = value
                self.open_button.configure(state="normal")
                self.remaining.set(f"Dauer {_duration(monotonic() - self.started_at)}")
                self.status.set(f"Fertig. {value.name}")
                self.on_finished()
            if self.close_on_finish:
                self.window.destroy()
            return

    def stop(self):
        if self.busy:
            self.cancelled.set()
            self.stop_button.configure(state="disabled")
            self.remaining.set("")
            self.status.set("Zuschnitt hält an.")

    def close(self):
        if self.busy:
            self.close_on_finish = True
            self.stop()
        else:
            self.window.destroy()
