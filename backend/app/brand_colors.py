"""Brand-aware colour picks for contrast fixes.

Every fallback ink or field comes from the brand's own palette (darkest /
lightest / best-contrast swatch), never from a hard-coded colour of another
brand. Without a palette the neutrals below are used.
"""
from __future__ import annotations

NEUTRAL_DARK = "#111111"
NEUTRAL_LIGHT = "#FFFFFF"
READABLE = 3.0  # large display type; the vision judge checks the painted result


def _rgb(hexv: str) -> tuple[int, int, int] | None:
    s = str(hexv or "").strip().lstrip("#")
    if len(s) in (3, 4):
        s = "".join(c * 2 for c in s)
    s = s[:6] if len(s) == 8 else s  # #RRGGBBAA: the colour, alpha aside (a backing card is near opaque)
    if len(s) != 6:
        return None
    try:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return None


def luminance(hexv: str) -> float:
    rgb = _rgb(hexv)
    if rgb is None:
        return 0.5

    def ch(c: int) -> float:
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (ch(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    la, lb = luminance(a), luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def palette_hexes(palette) -> list[str]:
    """Hexes from a grammar palette ([{hex: ...}]) or a plain list of hexes."""
    out = []
    for p in palette or []:
        h = p.get("hex") if isinstance(p, dict) else p
        if _rgb(str(h or "")):
            out.append("#" + str(h).strip().lstrip("#").upper())
    return out


def dark_ink(palette=None) -> str:
    hexes = palette_hexes(palette)
    return min(hexes, key=luminance) if hexes else NEUTRAL_DARK


def light_ink(palette=None) -> str:
    hexes = palette_hexes(palette)
    return max(hexes, key=luminance) if hexes else NEUTRAL_LIGHT


def readable_ink(bg: str, palette=None) -> str:
    """The palette colour that reads best on `bg` (extremes as a fallback)."""
    cands = palette_hexes(palette) + [dark_ink(palette), light_ink(palette)]
    return max(cands, key=lambda c: contrast(c, bg))


def ink_that_reads(bg: str, palette=None, minimum: float = READABLE) -> str | None:
    best = readable_ink(bg, palette)
    return best if contrast(best, bg) >= minimum else None


def field_for(ink: str, palette=None) -> str:
    """A field colour from the palette that carries `ink`."""
    cands = palette_hexes(palette) + [dark_ink(palette), light_ink(palette)]
    return max(cands, key=lambda c: contrast(c, ink))
