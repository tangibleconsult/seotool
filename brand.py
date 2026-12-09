"""
Brand settings: the one place to change the product name, tagline, logo and colours.

Rename the app by editing NAME (or set the APP_NAME environment variable). Everything else picks it up:
app pages, reports, the free-audit widget and alert emails.

Palette: clean light neutrals with Tangible green (#23B729) as the one accent: green reads as growth,
success and "go". Chart colours (blue for SEO, magenta for AI search) were checked for colour-blind
separation and contrast in light and dark mode, and stay clear of the green so scores never look like status.
"""

import html
import os

NAME = os.environ.get("APP_NAME") or "seotool"
TAGLINE = os.environ.get("APP_TAGLINE") or "Win the top spot on Google and in AI answers"

# Light / dark tokens. Text pairs meet WCAG AA (4.5:1+) on their surfaces.
# Primary is Tangible's green #23B729. Text on it is near-black (7:1); green text on white uses the deeper #15801B (5:1).
LIGHT = {
    "bg": "#F7F8F7", "surface": "#FFFFFF", "surface-2": "#F1F3F1", "line": "#E4E8E5",
    "ink": "#0E1411", "ink-2": "#4D5751", "ink-3": "#88918B",
    "accent": "#15801B", "accent-ink": "#FFFFFF",               # links, focus
    "band": "#FFFFFF", "band-ink": "#0E1411", "band-2": "#4D5751",   # top bar
    "primary": "#23B729", "primary-ink": "#15801B", "on-primary": "#04140A",
    "seo": "#2F5BD8", "aio": "#B8478F",
}
DARK = {
    "bg": "#0B0F0D", "surface": "#121815", "surface-2": "#18201C", "line": "#253029",
    "ink": "#ECF1EE", "ink-2": "#A3ADA7", "ink-3": "#76807A",
    "accent": "#4ADE52", "accent-ink": "#04140A",
    "band": "#0E1411", "band-ink": "#ECF1EE", "band-2": "#A3ADA7",
    "primary": "#3DD143", "primary-ink": "#4ADE52", "on-primary": "#04140A",
    "seo": "#5F86EE", "aio": "#D46AAE",
}


def css_vars(t):
    return "; ".join(f"--{k}: {v}" for k, v in t.items()) + ";"


def logo(size=28):
    """Logo mark: three rising bars with the top one lit, on Tangible green."""
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 32 32" aria-hidden="true" focusable="false" style="flex:none;display:block">'
            '<rect width="32" height="32" rx="9" fill="#23B729"/>'
            '<rect x="7.5" y="17" width="4.4" height="8" rx="2.2" fill="#04140A" opacity=".35"/>'
            '<rect x="13.8" y="12.5" width="4.4" height="12.5" rx="2.2" fill="#04140A" opacity=".6"/>'
            '<rect x="20.1" y="7" width="4.4" height="18" rx="2.2" fill="#FFFFFF"/>'
            '<circle cx="22.3" cy="4.2" r="1.6" fill="#FFFFFF" opacity=".9"/></svg>')


def wordmark(size=28, color="currentColor"):
    return (f'<span style="display:inline-flex;align-items:center;gap:10px;font-weight:700;letter-spacing:-.02em;color:{color}">'
            f'{logo(size)}<span>{html.escape(NAME)}</span></span>')


FAVICON = ("data:image/svg+xml," + logo(32).replace('"', "'").replace("#", "%23").replace("<", "%3C").replace(">", "%3E")
           .replace(' aria-hidden=\'true\' focusable=\'false\' style=\'flex:none;display:block\'', " xmlns='http://www.w3.org/2000/svg'"))
