"""Theme presets, validation and contrast helpers."""
from __future__ import annotations

import colorsys
import re

from .theme import THEMES

COLOR_KEYS = tuple(THEMES["dark"].keys())
_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def validate_theme(value: dict) -> dict:
    """Return a clean theme dictionary or raise ValueError for invalid input."""
    if not isinstance(value, dict):
        raise ValueError("Тема должна быть JSON-объектом.")
    missing = [key for key in COLOR_KEYS if key not in value]
    if missing:
        raise ValueError("В теме отсутствуют цвета: " + ", ".join(missing))
    result = {}
    for key in COLOR_KEYS:
        color = value[key]
        if not isinstance(color, str) or not _HEX_COLOR.fullmatch(color):
            raise ValueError(f"Некорректный цвет {key}: ожидается формат #RRGGBB.")
        result[key] = color.lower()
    return result


def _hex(hue: float, lightness: float, saturation: float) -> str:
    rgb = colorsys.hls_to_rgb(hue % 1.0, lightness, saturation)
    return "#" + "".join(f"{round(channel * 255):02x}" for channel in rgb)


def _relative_luminance(color: str) -> float:
    channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast_for_generation(first: str, second: str) -> float:
    a, b = sorted((_relative_luminance(first), _relative_luminance(second)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def _rainbow_theme(hue: float, *, light: bool = False) -> dict:
    """Build a coordinated hue-tinted UI, not merely an accent-color variation."""
    if light:
        result = dict(THEMES["light"])
        result.update(
            bg=_hex(hue, 0.975, 0.22),
            surface=_hex(hue, 0.995, 0.12),
            surface_alt=_hex(hue, 0.935, 0.23),
            border=_hex(hue, 0.845, 0.25),
            border_strong=_hex(hue, 0.735, 0.28),
            text=_hex(hue, 0.17, 0.20),
            muted=_hex(hue, 0.39, 0.18),
            accent=_hex(hue, 0.43, 0.78),
            accent_hover=_hex(hue, 0.36, 0.82),
            accent_text=(
                "#ffffff"
                if _contrast_for_generation("#ffffff", _hex(hue, 0.43, 0.78))
                >= _contrast_for_generation("#111111", _hex(hue, 0.43, 0.78))
                else "#111111"
            ),
            accent_soft=_hex(hue, 0.91, 0.58),
            link=_hex(hue, 0.36, 0.82),
            selection=_hex(hue, 0.78, 0.52),
            log_bg=_hex(hue, 0.985, 0.12),
        )
    else:
        result = dict(THEMES["dark"])
        result.update(
            bg=_hex(hue, 0.075, 0.30),
            surface=_hex(hue, 0.115, 0.27),
            surface_alt=_hex(hue, 0.16, 0.29),
            border=_hex(hue, 0.245, 0.30),
            border_strong=_hex(hue, 0.34, 0.34),
            text=_hex(hue, 0.92, 0.12),
            muted=_hex(hue, 0.68, 0.16),
            accent=_hex(hue, 0.70, 0.78),
            accent_hover=_hex(hue, 0.79, 0.78),
            accent_text=_hex(hue, 0.10, 0.42),
            accent_soft=_hex(hue, 0.22, 0.48),
            link=_hex(hue, 0.79, 0.72),
            selection=_hex(hue, 0.36, 0.50),
            log_bg=_hex(hue, 0.085, 0.26),
        )
    return validate_theme(result)


RAINBOW_HUES = {
    "Red": 0.00,
    "Orange": 0.075,
    "Yellow": 0.145,
    "Green": 0.34,
    "Blue": 0.56,
    "Indigo": 0.66,
    "Violet": 0.78,
}

DARK_PRESETS = {
    "Midnight Purple": dict(THEMES["dark"]),
    "Deep Ocean": _rainbow_theme(0.57),
    "Emerald": _rainbow_theme(0.40),
}
for _name, _hue in RAINBOW_HUES.items():
    if _name == "Green":
        continue
    DARK_PRESETS[_name] = _rainbow_theme(_hue)

LIGHT_PRESETS = {
    "Clean Light": dict(THEMES["light"]),
    "Midnight Purple Light": _rainbow_theme(0.78, light=True),
}
for _name, _hue in RAINBOW_HUES.items():
    # Keep Violet Light distinct from the purple presets by shifting it toward pink.
    _light_hue = 0.92 if _name == "Violet" else _hue
    LIGHT_PRESETS[f"{_name} Light"] = _rainbow_theme(_light_hue, light=True)

# Keep all dark choices first, followed by all light choices.
BUILTIN_PRESETS = {**DARK_PRESETS, **LIGHT_PRESETS}
DEFAULT_THEME_BY_MODE = {"dark": "Midnight Purple", "light": "Clean Light"}
PRESET_MODE = {
    **{name: "dark" for name in DARK_PRESETS},
    **{name: "light" for name in LIGHT_PRESETS},
}


def contrast_ratio(first: str, second: str) -> float:
    """WCAG contrast ratio between two #RRGGBB colors."""
    def luminance(color: str) -> float:
        channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    a, b = sorted((luminance(first), luminance(second)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def theme_contrast_report(theme: dict) -> dict:
    clean = validate_theme(theme)
    return {
        "text": contrast_ratio(clean["text"], clean["bg"]),
        "muted": contrast_ratio(clean["muted"], clean["bg"]),
        "accent": contrast_ratio(clean["accent_text"], clean["accent"]),
    }
