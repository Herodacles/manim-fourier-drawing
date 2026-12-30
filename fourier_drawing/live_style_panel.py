"""Nonmodal style controls for the live glyph viewer."""

from dataclasses import asdict, replace
import re
import tkinter as tk
from tkinter import colorchooser, ttk

from .live_glyph import MAX_FOURIER_CIRCLES, decode_live_style
from .preferences import load_window_settings, save_window_settings
from .config import FILL_EFFECTS, GRADIENT_CURVES, GRADIENT_DIRECTIONS, GRADIENT_MODES


_DIRECTION_LABELS = {key: label for key, (label, _) in GRADIENT_DIRECTIONS.items()}
_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


def restore_live_style(default):
    try:
        return decode_live_style(default, load_window_settings("live-style"))
    except (TypeError, ValueError):
        return default

def _bounded_number(text, minimum, maximum, convert):
    try:
        value = convert(text.replace(",", "."))
    except ValueError:
        return None
    return value if minimum <= value <= maximum else None


class LiveStyleWindow:
    def __init__(self, parent, style, on_change, on_close):
        self.window = tk.Toplevel(parent)
        self.window.withdraw()
        self.window.title("Live-Stil")
        self.window.transient(parent)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda _event: self.close())
        self.window.bind("<Destroy>", self._destroyed)
        self._style = style
        self._on_change = on_change
        self._on_close = on_close
        self._closed = False
        self._traces = []
        self._fourier_palettes = []

        self.window.columnconfigure(0, weight=1)
        self.window.rowconfigure(0, weight=1)
        panel = ttk.Frame(self.window, padding=12)
        panel.grid(sticky="nsew")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(1, weight=1)

        layers = ttk.Frame(panel)
        layers.grid(sticky="ew", pady=(0, 10))
        for field, label in (
            ("show_background", "Hintergrund"),
            ("show_fill", "Füllung"),
            ("show_outline", "Kontur"),
            ("show_pearls", "Glanzperlen"),
        ):
            self._toggle(layers, field, label).pack(side="left", padx=(0, 12))

        tabs = ttk.Notebook(panel)
        tabs.grid(sticky="nsew")
        shape = ttk.Frame(tabs, padding=10)
        pearls = ttk.Frame(tabs, padding=10)
        fourier = ttk.Frame(tabs, padding=10)
        background = ttk.Frame(tabs, padding=10)
        tabs.add(shape, text="Füllung und Kontur")
        tabs.add(pearls, text="Glanzperlen")
        tabs.add(fourier, text="Fourier-Kreise")
        tabs.add(background, text="Hintergrund")
        self._shape_controls(shape)
        self._pearl_controls(pearls)
        self._fourier_controls(fourier)
        self._color_field(background, 0, "Hintergrundfarbe", "background_color")
        self._number_field(background, 1, "Deckkraft (%)", "background_opacity", 0, 100)
        ttk.Button(panel, text="Schließen", command=self.close).grid(sticky="e", pady=(10, 0))
        self._position_beside(parent)
        self.window.deiconify()

    def _position_beside(self, parent):
        self.window.update_idletasks()
        if not parent.winfo_ismapped():
            return
        gap = 16
        width = self.window.winfo_reqwidth()
        height = self.window.winfo_reqheight()
        parent_x = parent.winfo_rootx()
        right = parent_x + parent.winfo_width() + gap
        left = parent_x - width - gap
        if right + width + gap <= parent.winfo_screenwidth():
            x = right
        elif left >= gap:
            x = left
        else:
            return
        bottom_limit = max(gap, parent.winfo_screenheight() - height - gap)
        y = max(gap, min(parent.winfo_rooty(), bottom_limit))
        self.window.geometry(f"+{x}+{y}")

    def _shape_controls(self, form):
        form.columnconfigure(1, weight=1)
        self._color_field(form, 0, "Füllfarbe", "fill_color")
        self._color_field(form, 1, "Konturfarbe", "outline_color")
        self._choice(form, 2, "Fülleffekt", "fill_effect", FILL_EFFECTS)
        self._number_field(form, 3, "Fülleffekt (%)", "fill_strength", 0, 100)
        self._choice(form, 4, "Farbverlauf", "gradient_mode", GRADIENT_MODES)

        self._gradient = ttk.LabelFrame(form, text="Verlaufsoptionen", padding=(8, 4))
        self._gradient.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self._gradient.columnconfigure(1, weight=1)
        self._color_field(self._gradient, 0, "Zielfarbe", "gradient_color")
        self._number_field(self._gradient, 1, "Stärke (%)", "gradient_strength", 0, 100)
        self._direction = self._choice(self._gradient, 2, "Richtung", "gradient_direction", _DIRECTION_LABELS)
        self._curve = self._choice(self._gradient, 3, "Übergang", "gradient_curve", GRADIENT_CURVES)
        self._refresh_gradient()

    def _refresh_gradient(self):
        mode = self._style.gradient_mode
        if mode == "solid":
            self._gradient.grid_remove()
            return
        self._gradient.grid()
        for widgets, visible in ((self._direction, mode == "linear"), (self._curve, mode == "animated")):
            for widget in widgets:
                if visible:
                    widget.grid()
                else:
                    widget.grid_remove()

    def _field_value(self, field, part):
        return getattr(self._style if part is None else self._style.fourier_phase(part), field)

    def _set_field(self, field, value, part):
        if part is None:
            self._set_style(**{field: value})
        else:
            profiles = [self._style.fourier_phase(index) for index in range(4)]
            profiles[part] = replace(profiles[part], **{field: value})
            self._set_style(fourier_phases=tuple(profiles))

    def _toggle(self, form, field, label, *, part=None):
        value = tk.BooleanVar(self.window, self._field_value(field, part))
        return ttk.Checkbutton(
            form, text=label, variable=value,
            command=lambda: self._set_field(field, value.get(), part),
        )

    def _fourier_controls(self, form):
        form.columnconfigure(0, weight=1)
        tabs = ttk.Notebook(form)
        tabs.grid(sticky="ew")
        for part, label in ((3, "h0 Fourier"), (0, "h1 Aufbau"), (1, "h2 Anzeige"), (2, "h3 Abklingen")):
            phase = ttk.Frame(tabs, padding=8)
            tabs.add(phase, text=label)
            self._toggle(phase, "visible", "Kreise anzeigen", part=part).grid(
                row=0, columnspan=2, sticky="w", pady=3,
            )
            self._number_field(phase, 1, "Anzahl", "count", 0, MAX_FOURIER_CIRCLES, part=part)
            self._color_field(phase, 2, "Gemeinsame Kreisfarbe", "color", part=part)
            self._number_field(phase, 3, "Deckkraft (%)", "opacity", 0, 100, part=part)
            self._fourier_palettes.append(self._individual_palette(
                phase, 4, "Kreis",
                get_count=lambda part=part: self._field_value("count", part),
                get_color=lambda part=part: self._field_value("color", part),
                get_overrides=lambda part=part: self._field_value("circle_colors", part),
                save_overrides=lambda colors, part=part: self._set_field("circle_colors", colors, part),
            ))
            if part == 3:
                self._toggle(phase, "show_h0_pointer", "Zeiger anzeigen").grid(
                    row=5, columnspan=2, sticky="w", pady=3,
                )
                self._toggle(phase, "show_h0_trace", "Spur anzeigen").grid(
                    row=6, columnspan=2, sticky="w", pady=3,
                )

    def _pearl_controls(self, form):
        form.columnconfigure(1, weight=1)
        self._number_field(form, 0, "Anzahl", "pearl_count", 0, 32)
        self._number_field(form, 1, "Größe (px bei 256 px)", "pearl_size", 0.5, 16, step=0.5)
        self._number_field(form, 2, "Helligkeit (%)", "pearl_brightness", 0, 100)
        self._number_field(form, 3, "Umläufe (h2)", "pearl_laps", 0, 12)
        self._color_field(form, 4, "Gemeinsame Farbe", "pearl_color")

        self._refresh_pearl_colors = self._individual_palette(
            form, 5, "Perle",
            get_count=lambda: self._style.pearl_count,
            get_color=lambda: self._style.pearl_color,
            get_overrides=lambda: self._style.pearl_colors,
            save_overrides=lambda colors: self._set_style(pearl_colors=colors),
        )

    def _individual_palette(self, form, row, noun, *, get_count, get_color, get_overrides, save_overrides):
        panel = ttk.LabelFrame(form, text="Einzelfarbe", padding=(8, 4))
        panel.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        ttk.Label(panel, text=noun).grid(row=0, column=0, sticky="w", padx=(0, 8))
        selector = ttk.Combobox(panel, width=4, state="readonly")
        selector.grid(row=0, column=1, sticky="w", padx=(0, 8))
        swatch = tk.Label(panel, width=2, relief="solid", borderwidth=1)
        swatch.grid(row=0, column=2, sticky="w", padx=(0, 8))
        label = ttk.Label(panel)
        label.grid(row=0, column=3, sticky="w")

        def override_for(index):
            colors = get_overrides()
            return colors[index] if 0 <= index < len(colors) else ""

        def refresh():
            count = get_count()
            selector.configure(values=tuple(range(1, count + 1)), state="readonly" if count else "disabled")
            override = ""
            if count:
                index = min(int(selector.get() or 1), count) - 1
                selector.current(index)
                override = override_for(index)
                color = override or get_color()
                swatch.configure(background=color)
                swatch.grid()
                label.configure(text=color if override else f"{color} · gemeinsam")
            else:
                selector.set("")
                swatch.grid_remove()
                label.configure(text="")
            choose_button.state(("!disabled",) if count else ("disabled",))
            clear_button.state(("!disabled",) if override else ("disabled",))

        def set_color(index, color):
            colors = list(get_overrides())
            colors.extend([""] * (index + 1 - len(colors)))
            colors[index] = color
            while colors and not colors[-1]:
                colors.pop()
            save_overrides(tuple(colors))

        def choose():
            index = selector.current()
            if index >= 0:
                initial = override_for(index) or get_color()
                _, selected = colorchooser.askcolor(initial, title=f"Farbe für {noun} {index + 1}", parent=self.window)
                if selected:
                    set_color(index, selected)

        def clear():
            index = selector.current()
            if index >= 0:
                set_color(index, "")

        choose_button = ttk.Button(panel, text="Wählen", command=choose)
        choose_button.grid(row=1, column=0, columnspan=2, sticky="w", pady=(5, 0))
        clear_button = ttk.Button(panel, text="Gemeinsame Farbe verwenden", command=clear)
        clear_button.grid(row=1, column=2, columnspan=2, sticky="w", pady=(5, 0))
        selector.bind("<<ComboboxSelected>>", lambda _event: refresh())
        refresh()
        return refresh

    def _set_style(self, **changes):
        updated = replace(self._style, **changes)
        if updated == self._style:
            return
        self._style = updated
        save_window_settings("live-style", asdict(updated))
        if "gradient_mode" in changes:
            self._refresh_gradient()
        if changes.keys() & {"pearl_count", "pearl_color", "pearl_colors"}:
            self._refresh_pearl_colors()
        if "fourier_phases" in changes:
            for refresh in self._fourier_palettes:
                refresh()
        self._on_change(updated)

    def _label(self, form, row, text):
        label = ttk.Label(form, text=text)
        label.grid(row=row, column=0, sticky="w", padx=(0, 10))
        return label

    def _choice(self, form, row, label, field, choices):
        caption = self._label(form, row, label)
        by_label = {label: key for key, label in choices.items()}
        chooser = ttk.Combobox(form, state="readonly", values=tuple(by_label), width=27)
        chooser.set(choices[getattr(self._style, field)])
        chooser.grid(row=row, column=1, sticky="ew", pady=3)
        chooser.bind("<<ComboboxSelected>>", lambda _event: self._set_style(**{field: by_label[chooser.get()]}))
        return caption, chooser

    def _number_field(self, form, row, label, field, minimum, maximum, *, step=1, part=None):
        self._label(form, row, label)
        value = tk.StringVar(self.window, format(self._field_value(field, part), "g"))
        control = ttk.Spinbox(form, textvariable=value, width=7, from_=minimum, to=maximum, increment=step)
        control.grid(row=row, column=1, sticky="w", pady=3)
        convert = int if step == 1 else float

        def changed():
            number = _bounded_number(value.get(), minimum, maximum, convert)
            if number is not None:
                self._set_field(field, number, part)

        self._watch(value, changed)
        self._restore_on_exit(control, value, lambda: format(self._field_value(field, part), "g"))

    def _color_field(self, form, row, label, field, *, part=None):
        self._label(form, row, label)
        value = tk.StringVar(self.window, self._field_value(field, part))
        controls = ttk.Frame(form)
        controls.grid(row=row, column=1, sticky="w", pady=3)
        swatch = tk.Label(controls, width=2, background=value.get(), relief="solid", borderwidth=1)
        swatch.pack(side="left", padx=(0, 6))
        entry = ttk.Entry(controls, textvariable=value, width=9)
        entry.pack(side="left", padx=(0, 6))

        def choose():
            _, selected = colorchooser.askcolor(self._field_value(field, part), title=label, parent=self.window)
            if selected:
                value.set(selected)

        def changed():
            color = value.get().strip()
            if _HEX_COLOR.fullmatch(color):
                swatch.configure(background=color)
                self._set_field(field, color, part)

        ttk.Button(controls, text="Wählen", command=choose).pack(side="left")
        self._watch(value, changed)
        self._restore_on_exit(entry, value, lambda: self._field_value(field, part))

    def _watch(self, value, changed):
        trace = value.trace_add("write", lambda *_: changed())
        self._traces.append((value, trace))

    def _restore_on_exit(self, control, value, current_value):
        for sequence in ("<FocusOut>", "<Return>"):
            control.bind(sequence, lambda _event: value.set(current_value()))

    def lift(self):
        if not self._closed:
            self.window.deiconify()
            self.window.lift()

    def close(self):
        if not self._closed:
            self.window.destroy()

    def _destroyed(self, event):
        if event.widget is self.window:
            self._closed = True
            for value, trace in self._traces:
                value.trace_remove("write", trace)
            self._traces.clear()
            self._on_close()
