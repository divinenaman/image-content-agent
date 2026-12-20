import logging
from pathlib import Path

from PIL import Image, ImageDraw

from .. import config, store
from ..imutil import ensure_raster
from ..models import Brief

log = logging.getLogger("crux.plan")


def _backdrop(im: "Image.Image") -> tuple:
    """White for normal assets; dark slate for light ones (a white logo on a
    white cell is invisible)."""
    alpha = im.getchannel("A")
    rgb = im.convert("RGB")
    px = [p for p, a in zip(rgb.getdata(), alpha.getdata()) if a > 128]
    if not px:
        return (255, 255, 255, 255)
    light = sum(1 for r, g, b in px if 0.2126 * r + 0.7152 * g + 0.0722 * b > 225) / len(px)
    return (43, 52, 69, 255) if light > 0.6 else (255, 255, 255, 255)


def build_contact_sheet(brand_id: str, brief: Brief, out_path: Path, cols: int = 4, cell: int = 360) -> str:
    # show every distinct selected asset (capped at 8 cells) — independent of
    # MAX_ASSET_REFS which only limits raw refs attached to the image API call
    seen: set[str] = set()
    fills = []
    for f in brief.slots:
        if f.asset_id in seen:
            continue
        seen.add(f.asset_id)
        fills.append(f)
    fills = fills[:8]
    if not fills:  # nothing placed: no sheet (an empty file is no image to a vision model)
        Path(out_path).unlink(missing_ok=True)
        return ""

    cols = min(cols, len(fills))  # no empty cells: the sheet is as wide as its assets
    rows = (len(fills) + cols - 1) // cols
    label_h = 56
    sheet = Image.new("RGB", (cols * cell, rows * (cell + label_h)), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)

    for i, fill in enumerate(fills):
        asset = store.get_asset(brand_id, fill.asset_id)
        if not asset or not asset.png or not Path(asset.png).exists():
            continue
        try:
            im = Image.open(ensure_raster(asset.png)).convert("RGBA")
        except Exception:
            continue
        im.thumbnail((cell - 24, cell - 24))
        bg = Image.new("RGBA", (cell, cell), _backdrop(im))
        bg.paste(im, ((cell - im.width) // 2, (cell - im.height) // 2), im)
        x = (i % cols) * cell
        y = (i // cols) * (cell + label_h)
        sheet.paste(bg.convert("RGB"), (x, y))
        draw.rectangle([x + 2, y + 2, x + cell - 2, y + cell - 2], outline=(200, 200, 200))
        draw.text((x + 10, y + cell + 10), f"{i + 1}. {asset.name[:28]}", fill=(0, 0, 0))
        draw.text((x + 10, y + cell + 30), f"role: {fill.role}", fill=(80, 80, 80))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)
    return str(out_path)


def reference_sheet(assets: list, out_path: Path, cols: int = 4, cell: int = 320) -> list:
    """A numbered contact sheet (1..n) of the given assets' images, for a
    vision call to compare them; returns the assets shown, in number order."""
    shown = []
    tiles = []
    for a in assets:
        path = store.resolve_workspace_path(a.png) if a.png else ""
        if not path or not Path(path).exists():
            continue
        try:
            im = Image.open(ensure_raster(path)).convert("RGBA")
        except (OSError, ValueError) as e:
            log.warning("[curate] %s left off the sheet (%s)", a.id, str(e)[:80])
            continue
        im.thumbnail((cell - 24, cell - 24))
        shown.append(a)
        tiles.append(im)
    if not tiles:
        return []
    cols = min(cols, len(tiles))
    rows = (len(tiles) + cols - 1) // cols
    label_h = 36
    sheet = Image.new("RGB", (cols * cell, rows * (cell + label_h)), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)
    for i, (a, im) in enumerate(zip(shown, tiles)):
        x, y = (i % cols) * cell, (i // cols) * (cell + label_h)
        bg = Image.new("RGBA", (cell, cell), _backdrop(im))
        bg.paste(im, ((cell - im.width) // 2, (cell - im.height) // 2), im)
        sheet.paste(bg.convert("RGB"), (x, y))
        draw.text((x + 10, y + cell + 10), f"{i + 1}. {a.name[:30]}", fill=(0, 0, 0))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)
    return shown
