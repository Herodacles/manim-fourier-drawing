"""Desktop entry point for repeatable glyph video renders."""

from collections import deque
from pathlib import Path
from queue import Empty, SimpleQueue
import json
import os
import signal
import subprocess
import sys
from threading import Thread
import tkinter as tk
from tkinter import colorchooser, messagebox, ttk

from .config import (
    FILL_EFFECTS, GRADIENT_CURVES, GRADIENT_DIRECTIONS, GRADIENT_MODES,
    FourierDrawingConfig, GlyphVideoOptions, TEXT_FOURIER_MODES, text_render_width,
)
from .font_batch import finished_font_series, font_families
from .output_folders import ensure_output_folders
from .preferences import remember_fields, save_fill_color
from .preview import safe_output_stem
from .video_player import VideoPlayer


DEFAULT_FONT_LABEL = "Systemstandard"
_DIRECTION_LABELS = {key: label for key, (label, _) in GRADIENT_DIRECTIONS.items()}


def _read_output(process, output):
    with process.stdout:
        for line in process.stdout:
            output.put(line.rstrip("\r\n"))
    output.put(process.wait())


def _read_cpu():
    with open("/proc/stat", encoding="ascii") as file:
        values = [int(value) for value in file.readline().split()[1:9]]
    return sum(values), values[3] + values[4]


def _read_hardware(process, output):
    previous = _read_cpu()
    while process.poll() is None:
        try:
            process.wait(timeout=1)
            break
        except subprocess.TimeoutExpired:
            pass
        current = _read_cpu()
        total, idle = (right - left for left, right in zip(previous, current, strict=True))
        previous = current
        cpu = round(100 * (total - idle) / total) if total else 0
        try:
            gpu = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=name,utilization.gpu,utilization.encoder",
                 "--format=csv,noheader,nounits"],
                text=True, timeout=1, stderr=subprocess.DEVNULL,
            ).strip()
        except (OSError, subprocess.SubprocessError):
            gpu = ""
        cards = []
        for line in gpu.splitlines():
            parts = line.split(", ")
            if len(parts) == 3:
                name, core, encoder = parts
                cards.append(f"{name} · GPU {core} % · Encoder {encoder} %")
        output.put(("hardware", process, f"Systemweit · CPU {cpu} % · " + (" / ".join(cards) or "GPU-Messung nicht verfügbar")))


class PreviewWindow:
    def __init__(self, root, scene_file, initial_text, initial_options=None):
        options = initial_options if initial_options is not None else GlyphVideoOptions()
        self.root = root
        self.scene_file = Path(scene_file).resolve()
        self.output_root = (self.scene_file.parent / "fonts").resolve()
        self.process = None
        self.viewer = None
        self.gallery = None
        self.finish_dialog = None
        self.output = SimpleQueue()
        self.log_tail = deque(maxlen=10)
        self.videos = []
        self.is_batch = False
        self.stop_requested = False
        self.progress = ""
        self.series_path = ""
        self.text = tk.StringVar(root, initial_text)
        self.font = tk.StringVar(root, options.font or DEFAULT_FONT_LABEL)
        self.width = tk.StringVar(root, options.width)
        self.height = tk.StringVar(root, options.height)
        self.fill_color = tk.StringVar(root, options.fill_color or "")
        self.fill_effect = tk.StringVar(root, FILL_EFFECTS[options.fill_effect])
        self.fill_strength = tk.StringVar(root, options.fill_strength)
        self.gradient_mode = tk.StringVar(root, GRADIENT_MODES[options.gradient_mode])
        self.gradient_color = tk.StringVar(root, options.gradient_color)
        self.gradient_strength = tk.StringVar(root, options.gradient_strength)
        self.gradient_direction = tk.StringVar(root, _DIRECTION_LABELS[options.gradient_direction])
        self.gradient_curve = tk.StringVar(root, GRADIENT_CURVES[options.gradient_curve])
        self.glow_color = tk.StringVar(root, options.glow_color)
        self.glow_strength = tk.StringVar(root, options.glow_strength)
        self.beads = tk.StringVar(root, options.beads)
        defaults = FourierDrawingConfig()
        self.fourier_order = tk.StringVar(root, options.fourier_order or defaults.order)
        self.fourier_samples = tk.StringVar(root, options.fourier_samples or defaults.samples)
        self.text_fourier_mode = tk.StringVar(root, TEXT_FOURIER_MODES[options.text_fourier_mode])
        saved_parallel = tk.StringVar(root, "2")
        remember_fields(
            "render", **{name: getattr(self, name) for name in (
                "text", "font", "width", "height", "fill_color", "fill_effect", "fill_strength",
                "gradient_mode", "gradient_color", "gradient_strength", "gradient_direction",
                "gradient_curve", "glow_color", "glow_strength", "beads", "fourier_order", "fourier_samples", "text_fourier_mode",
            )}, parallel_glyphs=saved_parallel,
        )
        try:
            initial_parallel = max(1, int(saved_parallel.get()))
        except ValueError:
            initial_parallel = 2
        self.parallel_glyphs = tk.StringVar(root, str(initial_parallel))

        def remember_parallel(*_):
            try:
                value = int(self.parallel_glyphs.get())
            except ValueError:
                return
            if value > 0:
                saved_parallel.set(str(value))

        self.parallel_glyphs.trace_add("write", remember_parallel)
        self.status = tk.StringVar(root, "Bereit")
        self.render_tech = tk.StringVar(root, f"CPU · {len(os.sched_getaffinity(0))} verfügbare logische Kerne")
        self.encoder_tech = tk.StringVar(root)
        self.hardware_usage = tk.StringVar(root)
        self.fill_color.trace_add("write", self._remember_fill_color)
        try:
            ensure_output_folders(self.output_root)
        except OSError as exc:
            self.status.set(f"Ausgabeordner konnten nicht angelegt werden. {exc}")

        root.title("Fourier Drawing – Buchstabenvideos")
        root.columnconfigure(0, weight=1)
        form = ttk.Frame(root, padding=18)
        form.grid(sticky="nsew")
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="Buchstabe oder Text").grid(row=0, column=0, sticky="w", padx=(0, 12))
        entry = ttk.Entry(form, textvariable=self.text, width=28)
        entry.grid(row=0, column=1, sticky="ew", pady=3)
        entry.bind("<Return>", lambda _event: self.start())
        entry.select_range(0, tk.END)
        entry.focus_set()

        ttk.Label(form, text="Schrift").grid(row=1, column=0, sticky="w")
        fonts = list(font_families())
        if options.font and options.font not in fonts:
            fonts.insert(0, options.font)
        ttk.Combobox(form, textvariable=self.font, state="readonly", values=(DEFAULT_FONT_LABEL, *fonts)).grid(
            row=1, column=1, sticky="ew", pady=3,
        )

        ttk.Label(form, text="Bildgröße (px)").grid(row=2, column=0, sticky="w")
        size = ttk.Frame(form)
        size.grid(row=2, column=1, sticky="w", pady=3)
        ttk.Entry(size, textvariable=self.width, width=6).pack(side="left")
        ttk.Label(size, text="×").pack(side="left", padx=6)
        ttk.Entry(size, textvariable=self.height, width=6).pack(side="left")
        text_width_label = ttk.Label(size)
        text_width_label.pack(side="left", padx=(8, 0))

        def update_text_width(*_):
            text = self.text.get()
            try:
                width = text_render_width(text, int(self.height.get()), 0)
            except ValueError:
                width = 0
            text_width_label.configure(text=f"Textbreite automatisch {width} px" if width > 0 else "")

        self.text.trace_add("write", update_text_width)
        self.height.trace_add("write", update_text_width)
        update_text_width()


        self._color_field(form, 3, "Füllfarbe", self.fill_color)
        self._gradient_controls(form)
        ttk.Label(form, text="Fülleffekt").grid(row=6, column=0, sticky="w")
        ttk.Combobox(form, textvariable=self.fill_effect, state="readonly", values=tuple(FILL_EFFECTS.values())).grid(
            row=6, column=1, sticky="ew", pady=3,
        )
        ttk.Label(form, text="Fülleffekt (%)").grid(row=7, column=0, sticky="w")
        ttk.Spinbox(form, textvariable=self.fill_strength, from_=0, to=100, width=6).grid(
            row=7, column=1, sticky="w", pady=3,
        )
        self._color_field(form, 8, "Glanzfarbe", self.glow_color)
        ttk.Label(form, text="Glanzstärke (%)").grid(row=9, column=0, sticky="w")
        ttk.Spinbox(form, textvariable=self.glow_strength, from_=0, to=100, width=6).grid(
            row=9, column=1, sticky="w", pady=3,
        )
        ttk.Label(form, text="Glanzperlen").grid(row=10, column=0, sticky="w")
        ttk.Spinbox(form, textvariable=self.beads, from_=0, to=32, width=6).grid(
            row=10, column=1, sticky="w", pady=3,
        )
        ttk.Label(form, text="Fourier").grid(row=11, column=0, sticky="w")
        fourier_fields = ttk.Frame(form)
        fourier_fields.grid(row=11, column=1, sticky="w", pady=3)
        ttk.Label(fourier_fields, text="Ordnung").pack(side="left")
        ttk.Entry(fourier_fields, textvariable=self.fourier_order, width=5).pack(side="left", padx=(5, 10))
        ttk.Label(fourier_fields, text="Abtastpunkte").pack(side="left")
        ttk.Entry(fourier_fields, textvariable=self.fourier_samples, width=7).pack(side="left", padx=(5, 0))

        ttk.Label(form, text="Fourier bei Text").grid(row=12, column=0, sticky="w")
        ttk.Combobox(
            form, textvariable=self.text_fourier_mode, values=tuple(TEXT_FOURIER_MODES.values()),
            state="readonly",
        ).grid(row=12, column=1, sticky="ew", pady=3)

        ttk.Label(form, text="Buchstaben parallel").grid(row=13, column=0, sticky="w")
        self.parallel_choice = ttk.Combobox(
            form, textvariable=self.parallel_glyphs, values=("1", "2", "3", "4", "6", "8", "12", "16"), width=6,
        )
        self.parallel_choice.grid(row=13, column=1, sticky="w", pady=3)

        actions = ttk.Frame(form)
        actions.grid(row=14, column=0, columnspan=2, sticky="w", pady=(14, 8))
        self.render_button = ttk.Button(actions, text="Video mit vier Phasen rendern", command=self.start)
        self.render_button.pack(side="left", padx=(0, 6))
        self.batch_button = ttk.Button(actions, text="Ganze Schriftart rendern", command=self.start_batch)
        self.batch_button.pack(side="left", padx=(0, 6))
        self.stop_button = ttk.Button(actions, text="Anhalten", command=self.stop_batch, state="disabled")
        self.stop_button.pack(side="left")
        library = ttk.Frame(form)
        library.grid(row=15, column=0, columnspan=2, sticky="w", pady=(0, 8))
        ttk.Button(library, text="Animierte Buchstaben anzeigen", command=self.show_videos).pack(side="left")
        ttk.Button(library, text="Schriftbeispiele", command=self.show_gallery).pack(side="left", padx=6)
        ttk.Button(library, text="Fonts-Ordner öffnen", command=self.open_output_folder).pack(side="left")
        ttk.Label(form, textvariable=self.status, wraplength=420, justify="left").grid(
            row=16, column=0, columnspan=2, sticky="w",
        )
        hardware = ttk.LabelFrame(form, text="Hardware und Auslastung", padding=8)
        hardware.grid(row=17, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        for value in (self.render_tech, self.encoder_tech, self.hardware_usage):
            ttk.Label(hardware, textvariable=value, wraplength=440).pack(anchor="w")
        self.glyph_panel = ttk.LabelFrame(form, text="Zeichen in Arbeit", padding=8)
        self.glyph_panel.grid(row=18, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.glyph_panel.grid_remove()
        self.glyph_rows = {}
        root.protocol("WM_DELETE_WINDOW", self.close)

    def _gradient_controls(self, form):
        ttk.Label(form, text="Farbverlauf").grid(row=4, column=0, sticky="w")
        ttk.Combobox(form, textvariable=self.gradient_mode, state="readonly", values=tuple(GRADIENT_MODES.values())).grid(
            row=4, column=1, sticky="ew", pady=3,
        )
        self.gradient_details = ttk.LabelFrame(form, text="Verlaufsoptionen", padding=(9, 3))
        self.gradient_details.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(2, 6))
        self.gradient_details.columnconfigure(1, weight=1)
        self._color_field(self.gradient_details, 0, "Zielfarbe", self.gradient_color)
        ttk.Label(self.gradient_details, text="Stärke (%)").grid(row=1, column=0, sticky="w", padx=(0, 12))
        ttk.Spinbox(self.gradient_details, textvariable=self.gradient_strength, from_=0, to=100, width=6).grid(
            row=1, column=1, sticky="w", pady=3,
        )
        self.gradient_label = ttk.Label(self.gradient_details)
        self.gradient_label.grid(row=2, column=0, sticky="w")
        self.gradient_choice = ttk.Combobox(self.gradient_details, state="readonly", width=28)
        self.gradient_choice.grid(row=2, column=1, sticky="ew", pady=3)
        self.gradient_mode.trace_add("write", self._show_gradient_options)
        self._show_gradient_options()

    def _show_gradient_options(self, *_):
        if self.gradient_mode.get() == GRADIENT_MODES["solid"]:
            self.gradient_details.grid_remove()
            return
        if self.gradient_mode.get() == GRADIENT_MODES["linear"]:
            self.gradient_label.configure(text="Richtung")
            self.gradient_choice.configure(textvariable=self.gradient_direction, values=tuple(_DIRECTION_LABELS.values()))
        else:
            self.gradient_label.configure(text="Übergang")
            self.gradient_choice.configure(textvariable=self.gradient_curve, values=tuple(GRADIENT_CURVES.values()))
        self.gradient_details.grid()

    def _color_field(self, form, row, label, variable):
        ttk.Label(form, text=label).grid(row=row, column=0, sticky="w")
        controls = ttk.Frame(form)
        controls.grid(row=row, column=1, sticky="w", pady=3)
        ttk.Entry(controls, textvariable=variable, width=10).pack(side="left", padx=(0, 6))
        ttk.Button(controls, text="Wählen", command=lambda: self._choose_color(label, variable)).pack(side="left")

    def _choose_color(self, label, variable):
        current = variable.get().strip()
        if current:
            try:
                self.root.winfo_rgb(current)
            except tk.TclError:
                current = None
        _, selected = colorchooser.askcolor(color=current or None, title=label, parent=self.root)
        if selected:
            variable.set(selected)

    def _options(self, text=""):
        gradient_mode = next(key for key, label in GRADIENT_MODES.items() if label == self.gradient_mode.get())
        try:
            height = int(self.height.get())
            width = text_render_width(text, height, int(self.width.get()) if len(text) <= 1 else 0)
            glow_strength = int(self.glow_strength.get())
            beads = int(self.beads.get())
            fill_strength = int(self.fill_strength.get())
            gradient_strength = 100 if gradient_mode == "solid" else int(self.gradient_strength.get())
            fourier_order = int(self.fourier_order.get())
            fourier_samples = int(self.fourier_samples.get())
        except ValueError as exc:
            raise ValueError("Bitte ganze Zahlen für Größe, Stärken, Perlen und Fourier-Einstellungen eingeben.") from exc
        if len(text) > 1 and width > 2048:
            raise ValueError(f"Die automatische Textbreite beträgt {width} px. "
                             "Für höchstens 2048 px eine kleinere Bildhöhe wählen.")
        font = self.font.get()
        options = GlyphVideoOptions(
            width=width,
            height=height,
            fill_color=self.fill_color.get().strip() or None,
            fill_effect=next(effect for effect, label in FILL_EFFECTS.items() if label == self.fill_effect.get()),
            fill_strength=fill_strength,
            fourier_order=fourier_order,
            fourier_samples=fourier_samples,
            text_fourier_mode=next(
                (mode for mode, label in TEXT_FOURIER_MODES.items() if label == self.text_fourier_mode.get()),
                "shared",
            ),
            gradient_mode=gradient_mode,
            gradient_color=self.gradient_color.get().strip(),
            gradient_strength=gradient_strength,
            gradient_direction=next(key for key, label in _DIRECTION_LABELS.items() if label == self.gradient_direction.get()),
            gradient_curve=next(key for key, label in GRADIENT_CURVES.items() if label == self.gradient_curve.get()),
            glow_color=self.glow_color.get().strip(),
            glow_strength=glow_strength,
            beads=beads,
            font=None if font == DEFAULT_FONT_LABEL else font,
        )
        options.validate()
        return options

    def _remember_fill_color(self, *_):
        try:
            save_fill_color(self.fill_color.get())
        except OSError as exc:
            self.status.set(f"Füllfarbe als Standard konnte nicht gespeichert werden. {exc}")

    def start(self):
        if self.process is not None:
            return
        value = self.text.get()
        if not value.strip():
            self.status.set("Bitte einen Buchstaben oder Text eingeben.")
            return
        self._start_worker(["--render", "--text=" + value], is_batch=False, text=value)

    def start_batch(self):
        if self.process is not None:
            return
        self.root.deiconify()
        self.root.lift()
        try:
            workers = int(self.parallel_glyphs.get())
        except ValueError:
            workers = 0
        if workers < 1:
            self.status.set("Bitte eine ganze Zahl ab 1 für parallele Buchstaben eingeben.")
            return
        try:
            options = self._options()
            finished = finished_font_series(self.output_root, options)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self.status.set(str(exc))
            return
        if finished:
            self._choose_finished_font(finished, workers)
        else:
            self._start_worker(["--render-font", f"--parallel-glyphs={workers}"], is_batch=True)

    def _choose_finished_font(self, collections, workers):
        dialog = tk.Toplevel(self.root)
        dialog.title("Schrift bereits vorhanden")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        panel = ttk.Frame(dialog, padding=16)
        panel.grid(sticky="nsew")
        family = collections[0].directory.parent.parent.name
        size = collections[0].directory.parent.name.replace("x", " × ")
        ttk.Label(panel, text=f"{family} · {size} px ist bereits fertig.").grid(row=0, sticky="w")
        series = ttk.Combobox(panel, state="readonly", width=55, values=tuple(
            f"{item.directory.name} · {len(item.glyphs)} Zeichen" for item in collections
        ))
        series.grid(row=1, sticky="ew", pady=(8, 12))
        series.current(0)

        def open_existing(_event=None):
            directory = collections[series.current()].directory
            dialog.destroy()
            self.show_gallery(directory=directory)

        def render_variant():
            dialog.destroy()
            self._start_worker(["--render-font", f"--parallel-glyphs={workers}"], is_batch=True)

        buttons = ttk.Frame(panel)
        buttons.grid(row=2, sticky="w")
        open_button = ttk.Button(buttons, text="Vorhandene Serie öffnen", command=open_existing)
        open_button.pack(side="left")
        ttk.Button(buttons, text="Aktuelle Variante rendern", command=render_variant).pack(side="left", padx=8)
        ttk.Button(buttons, text="Abbrechen", command=dialog.destroy).pack(side="left")
        dialog.bind("<Return>", open_existing)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.wait_visibility()
        dialog.grab_set()
        open_button.focus_set()

    def show_videos(self, *, files=None):
        if self.viewer is None or not self.viewer.window.winfo_exists():
            self.viewer = VideoPlayer(self.root, self.output_root, render_font=self.start_batch)
            self._set_batch_button_state("normal" if self.process is None else "disabled")
        self.viewer.present(files=files, stem=safe_output_stem(self.text.get().lower()))

    def open_output_folder(self, directory=None):
        path = self.output_root if directory is None else directory
        try:
            if path == self.output_root:
                ensure_output_folders(path)
            subprocess.Popen(
                ["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
            )
        except OSError as exc:
            self.status.set(f"Ordner konnte nicht geöffnet werden. {exc}")

    def show_gallery(self, *, directory=None):
        from .font_gallery import FontGallery

        if self.gallery is None or not self.gallery.window.winfo_exists():
            self.gallery = FontGallery(
                self.root, self.output_root, open_directory=self.open_output_folder, finish=self.show_finish_dialog,
            )
        self.gallery.present(directory=directory)

    def show_finish_dialog(self, collection):
        from .font_finish_dialog import FontFinishDialog

        if self.finish_dialog is not None and self.finish_dialog.window.winfo_exists():
            if self.finish_dialog.busy:
                self.finish_dialog.window.lift()
                return
            self.finish_dialog.close()
        self.finish_dialog = FontFinishDialog(
            self.root, self.output_root, collection,
            open_directory=self.open_output_folder, on_finished=self.refresh_gallery,
        )

    def refresh_gallery(self):
        if self.gallery is not None and self.gallery.window.winfo_exists():
            self.gallery.present()

    def _set_batch_button_state(self, state):
        self.batch_button.configure(state=state)
        if self.viewer is not None and self.viewer.window.winfo_exists():
            self.viewer.batch_button.configure(state=state)

    def _start_worker(self, arguments, *, is_batch, text=""):
        if self.process is not None:
            return
        try:
            options = self._options(text)
            settings = [
                f"--width={options.width}", f"--height={options.height}",
                f"--glow-color={options.glow_color}", f"--glow-strength={options.glow_strength}",
                f"--beads={options.beads}", f"--font={options.font or ''}",
                f"--fill-effect={options.fill_effect}", f"--fill-strength={options.fill_strength}",
                f"--fourier-order={options.fourier_order}", f"--fourier-samples={options.fourier_samples}",
                f"--text-fourier-mode={options.text_fourier_mode}",
            ]
            if options.fill_color:
                settings.append(f"--fill-color={options.fill_color}")
            if options.gradient_mode != "solid":
                settings.extend((
                    f"--gradient-mode={options.gradient_mode}", f"--gradient-color={options.gradient_color}",
                    f"--gradient-strength={options.gradient_strength}", f"--gradient-direction={options.gradient_direction}",
                    f"--gradient-curve={options.gradient_curve}",
                ))
            self.process = subprocess.Popen(
                [sys.executable, "-B", "-u", str(self.scene_file), *arguments, *settings,
                 "--no-preview", "--progress_bar", "none", "--verbosity", "WARNING"],
                cwd=self.scene_file.parent, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                encoding="utf-8", errors="replace", start_new_session=True,
            )
        except (OSError, ValueError) as exc:
            self.status.set(str(exc))
            return
        self.is_batch = is_batch
        self.stop_requested = False
        self.log_tail.clear()
        self.videos.clear()
        self.progress = ""
        self.series_path = ""
        self.parallel_choice.configure(state="disabled")
        self.render_button.configure(state="disabled")
        self._set_batch_button_state("disabled")
        self.stop_button.configure(state="normal" if is_batch else "disabled")
        self.status.set("Zeichen der Schrift werden ermittelt …" if is_batch else "Vier Animationsphasen werden gerendert …")
        self.encoder_tech.set("")
        self.hardware_usage.set("Auslastung wird gemessen …")
        Thread(target=_read_hardware, args=(self.process, self.output), daemon=True).start()
        Thread(target=_read_output, args=(self.process, self.output), daemon=True).start()
        self.root.after(100, self._poll)

    def stop_batch(self):
        if self.process is None or not self.is_batch or self.stop_requested:
            return
        self.process.send_signal(signal.SIGINT)
        self.stop_requested = True
        self.stop_button.configure(state="disabled")
        self._batch_status("Die Serie hält nach den laufenden Zeichen an …")

    def _batch_status(self, *messages):
        location = f"Zielordner {self.series_path}" if self.series_path else ""
        self.status.set("\n".join(filter(None, (*messages, self.progress, location))))

    def _poll(self):
        while True:
            try:
                line = self.output.get_nowait()
            except Empty:
                self.root.after(100, self._poll)
                return
            if isinstance(line, int):
                self._finish(line)
                return
            if isinstance(line, tuple):
                _, process, message = line
                if process is self.process:
                    self.hardware_usage.set(message)
                continue
            if line.startswith("Zeichenstatus: "):
                self._show_glyph_progress(*json.loads(line.removeprefix("Zeichenstatus: ")))
                continue
            if line.startswith("Parallelisierung: "):
                self.render_tech.set(line.removeprefix("Parallelisierung: "))
                continue
            if line.startswith("Rendertechnik: "):
                if not self.is_batch:
                    self.render_tech.set(line.removeprefix("Rendertechnik: "))
                continue
            if line.startswith("Encoder: "):
                self.encoder_tech.set(line)
                continue
            self.log_tail.append(line)
            if self.is_batch and line.startswith("Fortschritt: "):
                self.progress = line.removeprefix("Fortschritt: ")
            elif self.is_batch and line.startswith("Serienordner: "):
                self.series_path = line.removeprefix("Serienordner: ")
            elif not self.is_batch and line.startswith("Erstellt: "):
                self.videos.append(Path(line.removeprefix("Erstellt: ")))
            else:
                continue
            if self.is_batch:
                headline = "Die Serie hält nach den laufenden Zeichen an …" if self.stop_requested else ""
                self._batch_status(headline)

    def _show_glyph_progress(self, codepoint, text, completed, phase):
        if completed is None:
            row = self.glyph_rows.pop(codepoint, None)
            if row is not None:
                row[0].destroy()
            if not self.glyph_rows:
                self.glyph_panel.grid_remove()
            return
        if codepoint not in self.glyph_rows:
            self.glyph_panel.grid()
            frame = ttk.Frame(self.glyph_panel)
            frame.pack(fill="x", pady=2)
            frame.columnconfigure(1, weight=1)
            ttk.Label(frame, text=f"{text}  ·  {codepoint}", width=16).grid(row=0, column=0, sticky="w")
            bar = ttk.Progressbar(frame, maximum=6, mode="determinate")
            bar.grid(row=0, column=1, sticky="ew", padx=(0, 8))
            label = ttk.Label(frame, width=28)
            label.grid(row=0, column=2, sticky="w")
            self.glyph_rows[codepoint] = (frame, bar, label)
        _, bar, label = self.glyph_rows[codepoint]
        bar.configure(value=completed)
        label.configure(text=f"{completed}/6 · {phase}")

    def _finish(self, exit_code):
        for codepoint in tuple(self.glyph_rows):
            self._show_glyph_progress(codepoint, "", None, "")
        self.process = None
        self.hardware_usage.set("")
        self.parallel_choice.configure(state="normal")
        self.render_button.configure(state="normal")
        self._set_batch_button_state("normal")
        self.stop_button.configure(state="disabled")
        if self.is_batch:
            self.refresh_gallery()
        if self.is_batch and exit_code == 0:
            self._batch_status("" if self.progress else "Schriftserie abgeschlossen.")
        elif self.is_batch and self.stop_requested and exit_code in (130, -signal.SIGINT):
            headline = "" if self.progress.startswith("Schriftserie gestoppt") else "Schriftserie angehalten."
            self._batch_status(headline)
        elif exit_code == 0 and len(self.videos) == 1:
            movie = self.videos[0]
            folder = movie.parent.relative_to(self.output_root)
            self.status.set(f"Gespeichert in {folder}\n{movie.name}")
            self.show_videos(files=(movie,) * 4)
        else:
            if self.is_batch:
                self._batch_status("Schriftserie mit Fehlern beendet.")
            else:
                self.status.set("Rendern fehlgeschlagen.")
            details = "\n".join(self.log_tail) or "Der Renderlauf hat keine Ausgabedateien gemeldet."
            messagebox.showerror("Renderfehler", details, parent=self.root)

    def close(self):
        if self.process is not None:
            if self.is_batch and not self.stop_requested:
                self._batch_status("Klicke auf „Anhalten“, um den Lauf nach den laufenden Zeichen zu stoppen.")
            elif not self.is_batch:
                self.status.set("Der Renderlauf ist aktiv. Du kannst das Fenster danach schließen.")
            return
        if self.finish_dialog is not None and self.finish_dialog.window.winfo_exists() and self.finish_dialog.busy:
            self.finish_dialog.window.lift()
            self.status.set("Zuschnitt läuft. Im Zuschnittfenster kannst du ihn anhalten.")
            return
        if self.viewer is not None and self.viewer.window.winfo_exists():
            self.viewer.close()
        if self.gallery is not None and self.gallery.window.winfo_exists():
            self.gallery.close()
        self.root.destroy()


def show_preview_window(scene_file, initial_text, initial_options=None):
    root = tk.Tk()
    PreviewWindow(root, scene_file, initial_text, initial_options)
    root.mainloop()
