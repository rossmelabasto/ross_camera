"""Brand colors and the application stylesheet.

The single source of truth is ross_brand (``~/.local/share/ross/brand/dist/marca.json``).
We never hard-code a new color here: the dict below is only a fallback in case the file
is missing, and its values are copied from the dark theme of that same file.
"""

from __future__ import annotations

import json
from pathlib import Path
from string import Template

BRAND_JSON = Path.home() / ".local/share/ross/brand/dist/marca.json"

FALLBACK = {
    "bg": "#0a0a0a", "bg-2": "#171717", "bg-3": "#222222", "line": "#2e2e2e",
    "muted": "#929292", "fg": "#ebebeb", "accent": "#afff00", "accent-ink": "#0a0a0a",
    "danger": "#ff3658",
}
RADII = {"sm": 6, "md": 13, "lg": 24}


def load_theme() -> dict[str, str]:
    theme = dict(FALLBACK)
    try:
        data = json.loads(BRAND_JSON.read_text(encoding="utf-8"))
        theme.update(data["temas"]["oscuro"])
    except (OSError, KeyError, ValueError):
        pass
    return theme


# GTK CSS. ``$name`` placeholders are filled from the brand theme.
_CSS = Template("""
@define-color accent_bg_color $accent;
@define-color accent_color $accent;
@define-color accent_fg_color $accent_ink;
@define-color window_bg_color $bg;
@define-color view_bg_color $bg;
@define-color card_bg_color $bg_2;
@define-color popover_bg_color $bg_2;
@define-color destructive_bg_color $danger;

window.rosscam { background: $bg; color: $fg; font-family: "Inter", system-ui, sans-serif; }
.stage { background: $bg; }

/* Floating control bar: translucent, rounded, only visible on mouse movement.
   Sizes come in three steps (normal / compact / tiny) chosen by the window width, see
   window.py (_on_tick). Buttons are circles slightly bigger than their icon (icon + 16px). */
.bar {
  background: alpha($bg, 0.62);
  border-radius: ${lg}px;
  padding: 6px 12px;
  border: 1px solid alpha($fg, 0.08);
}
.bar button {
  background: transparent; color: $fg; box-shadow: none; border: none;
  min-width: 36px; min-height: 36px; padding: 0; border-radius: 999px;
  transition: background 120ms, color 120ms;
}
.bar button:hover { background: alpha($fg, 0.12); }
.bar button.on { color: $accent; background: alpha($accent, 0.16); }
.bar button image, .bar togglebutton image { -gtk-icon-size: 20px; }
.bar .timer-label { font-size: 13px; font-family: "Chakra Petch", "JetBrains Mono", monospace; font-weight: 600; }
.bar .seg { background: alpha($fg, 0.06); border-radius: 999px; padding: 2px; }
.bar .seg button { min-width: 32px; min-height: 32px; }
.bar .seg button:checked { background: $accent; color: $accent_ink; }

/* Shutter: lima ring; red square while recording. */
.bar button.shutter {
  min-width: 56px; min-height: 56px; padding: 0; border-radius: 999px;
  background: $accent;
  border: 3px solid $fg;
  box-shadow: inset 0 0 0 4px $bg;
  transition: all 140ms;
}
.bar button.shutter:hover { background: shade($accent, 1.08); }
.bar button.shutter.video { background: $danger; }
.bar button.shutter.rec { border-radius: 16px; box-shadow: inset 0 0 0 12px $bg; }

window.rosscam.compact .bar { padding: 4px 8px; }
window.rosscam.compact .bar button { min-width: 32px; min-height: 32px; }
window.rosscam.compact .bar button image { -gtk-icon-size: 18px; }
window.rosscam.compact .bar .seg button { min-width: 28px; min-height: 28px; }
window.rosscam.compact .bar button.shutter { min-width: 46px; min-height: 46px; }
window.rosscam.compact .toast {
  background: alpha($bg_2, 0.94); color: $fg; border-radius: ${md}px; padding: 8px 16px;
  border: 1px solid alpha($fg, 0.10); font-size: 14px;
}
.sidebar entry.value-entry {
  min-height: 0; min-width: 0; padding: 4px 6px; border-radius: ${sm}px;
  background: alpha($fg, 0.06); box-shadow: none;
}
.sidebar entry.value-entry:focus-within { background: alpha($accent, 0.14); }
.countdown { font-size: 110px; }
window.rosscam.tiny .bar { padding: 3px 6px; }
window.rosscam.tiny .bar button { min-width: 28px; min-height: 28px; }
window.rosscam.tiny .bar button image { -gtk-icon-size: 16px; }
window.rosscam.tiny .bar .seg button { min-width: 24px; min-height: 24px; }
window.rosscam.tiny .bar button.shutter { min-width: 38px; min-height: 38px; border-width: 2px; }
window.rosscam.tiny .countdown { font-size: 64px; }
window.rosscam.tiny .pill { font-size: 11px; padding: 2px 8px; }

.topbtn {
  background: alpha($bg, 0.62); color: $fg; border-radius: 999px;
  min-width: 36px; min-height: 36px; box-shadow: none; border: none; padding: 0;
}
.topbtn image { -gtk-icon-size: 18px; }
.topbtn:hover { background: alpha($bg, 0.85); }
.pill {
  background: alpha($bg, 0.62); border-radius: 999px; padding: 4px 12px;
  color: $fg; font-size: 14px;
}
.pill.rec { color: $danger; font-family: "Chakra Petch", "JetBrains Mono", monospace; font-weight: 700; }

.countdown {
  font-family: "Chakra Petch", "JetBrains Mono", monospace; font-weight: 700;
  font-size: 180px; color: $accent; text-shadow: 0 6px 40px alpha($bg, 0.8);
}
.flash { background: #ffffff; opacity: 0; transition: opacity 160ms ease-out; }
.flash.on { opacity: 0.85; transition: opacity 30ms; }

.message {
  background: alpha($bg_2, 0.9); border-radius: ${md}px; padding: 16px 20px; color: $fg;
}

/* Sidebar (full mode). */
.sidebar { background: $bg_2; border-right: 1px solid $line; }
.sidebar preferencespage, .sidebar preferencespage > scrolledwindow { background: transparent; }
.sidebar row { background: $bg_3; }
.sidebar .boxed-list, .sidebar list.boxed-list { background: $bg_3; }
.gallery button { padding: 0; border-radius: ${sm}px; min-width: 0; min-height: 0; }
.gallery picture { border-radius: ${sm}px; }
""")


def build_css(theme: dict[str, str] | None = None) -> str:
    t = theme or load_theme()
    values: dict[str, object] = {k.replace("-", "_"): v for k, v in t.items()}
    values.update({"sm": RADII["sm"], "md": RADII["md"], "lg": RADII["lg"]})
    return _CSS.safe_substitute(values)
