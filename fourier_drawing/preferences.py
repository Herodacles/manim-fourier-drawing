"""Store the last fill color and chosen font export sizes."""

import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


FONT_EXPORT_PRESETS = (516, 256, 128, 64, 32)
_HEX_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")


def _preference_path(name):
    root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    if not root.is_absolute():
        root = Path.home() / ".config"
    return root / "fourier-drawing" / name


def _write_preference(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="ascii", dir=path.parent, delete=False) as file:
        pending = Path(file.name)
        try:
            file.write(content + "\n")
            file.close()
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


def load_fill_color(default):
    try:
        color = _preference_path("fill-color").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return default
    return color.upper() if _HEX_COLOR.fullmatch(color) else default


def save_fill_color(color):
    color = color.strip().upper()
    if _HEX_COLOR.fullmatch(color) and load_fill_color(None) != color:
        _write_preference(_preference_path("fill-color"), color)


def load_export_sizes():
    try:
        data = json.loads(_preference_path("font-export-sizes.json").read_text(encoding="ascii"))
    except (OSError, ValueError):
        data = None
    if isinstance(data, list) and data and all(
        isinstance(size, list) and len(size) == 2
        and all(type(value) is int and 16 <= value <= 2048 and value % 2 == 0 for value in size)
        for size in data
    ):
        return tuple(dict.fromkeys(tuple(size) for size in data))
    default = FONT_EXPORT_PRESETS[0]
    return ((default, default),)


def save_export_sizes(sizes):
    _write_preference(_preference_path("font-export-sizes.json"), json.dumps(sizes))


def load_window_settings(name):
    try:
        data = json.loads(_preference_path(f"window-{name}.json").read_text(encoding="ascii"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_window_settings(name, values):
    try:
        _write_preference(_preference_path(f"window-{name}.json"), json.dumps(values))
    except OSError:
        pass


def remember_fields(name, **fields):
    saved = load_window_settings(name)
    for key, variable in fields.items():
        value = saved.get(key)
        if type(value) is type(variable.get()):
            variable.set(value)

    def save(*_):
        save_window_settings(name, {key: variable.get() for key, variable in fields.items()})

    for variable in fields.values():
        variable.trace_add("write", save)
