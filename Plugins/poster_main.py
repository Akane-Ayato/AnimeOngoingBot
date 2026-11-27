"""
Main-channel poster (design from the user's manhwa-main-poster.py, 1600x900).
Four themes (1 cyan, 2 crimson, 3 lavender, 4 sage; MAIN_POSTER_THEME env var, default 2 = crimson).
Changes vs the original: fonts are bundled (DejaVu), text is filtered to glyphs the font really has,
long titles are cut with an ellipsis, the cover crop keeps the top of tall covers, and the
"verify before posting" provenance footer is replaced by a clean footer. No AniList lookup:
the data comes from the local-manga API.
"""
import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, List, Optional

from PIL import Image, ImageDraw, ImageFilter, ImageFont

import config

CANVAS_WIDTH = 1600
CANVAS_HEIGHT = 900

THEMES = {
    "1": {
        "key": "midnight_cyan",
        "name": "Midnight Cyan",
        "bg": "#F7FAFD", "ink": "#111B2B", "muted": "#6C7B91",
        "accent": "#16C7D7", "accent2": "#A9F0F2",
        "card": "#FFFFFF", "chip": "#EDF4F8", "edge": "#DDE6EF",
        "dark_panel": "#172B48",
        "button_text": "#FFFFFF",
    },
    "2": {
        "key": "crimson_editorial",
        "name": "Crimson Editorial",
        "bg": "#FFF9F8", "ink": "#25191C", "muted": "#806C70",
        "accent": "#D83B4B", "accent2": "#F08B91",
        "card": "#FFFFFF", "chip": "#F7ECEC", "edge": "#EBD9DB",
        "dark_panel": "#4A2028",
        "button_text": "#FFFFFF",
    },
    "3": {
        "key": "lavender_luxe",
        "name": "Lavender Luxe",
        "bg": "#FBF9FF", "ink": "#29243A", "muted": "#79728C",
        "accent": "#8B6ED6", "accent2": "#D2BDF8",
        "card": "#FFFFFF", "chip": "#F1EDFA", "edge": "#E5DDF2",
        "dark_panel": "#41345F",
        "button_text": "#FFFFFF",
    },
    "4": {
        "key": "sage_minimal",
        "name": "Sage Minimal",
        "bg": "#F8FAF5", "ink": "#263329", "muted": "#6E7D70",
        "accent": "#66866A", "accent2": "#A9C3A6",
        "card": "#FFFFFF", "chip": "#EFF3EC", "edge": "#DDE6DA",
        "dark_panel": "#28372B",
        "button_text": "#FFFFFF",
    },
}


@dataclass
class PosterData:
    title: str
    synopsis: str = ""
    genres: Optional[List[str]] = None
    chapters: str = "—"
    status: str = "UNKNOWN"
    media_type: str = "MANHWA"
    rating: str = "NOT RATED"
    quality: str = "HD"
    alternative_title: str = ""
    source_name: str = "API"

    def __post_init__(self):
        if self.genres is None:
            self.genres = []


# ------------------------------------------------------------------ fonts (bundled, cached)
_FILES = {False: "DejaVuSans.ttf", True: "DejaVuSans-Bold.ttf"}
_SYSTEM = {
    False: ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans.ttf", "C:/Windows/Fonts/arial.ttf"],
    True: ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf", "C:/Windows/Fonts/arialbd.ttf"],
}


def _font_path(bold: bool) -> Optional[str]:
    bundled = os.path.join(config.FONT_DIR, _FILES[bold])
    for path in [bundled] + _SYSTEM[bold]:
        if os.path.exists(path):
            return path
    return None


@lru_cache(maxsize=128)
def load_font(size: int, bold: bool = False, serif: bool = False) -> ImageFont.FreeTypeFont:
    path = _font_path(bold or serif)
    return ImageFont.truetype(path, size) if path else ImageFont.load_default()


@lru_cache(maxsize=2)
def _cmap(bold: bool) -> frozenset:
    try:
        from fontTools.ttLib import TTFont
        return frozenset(TTFont(_font_path(bold), lazy=True).getBestCmap().keys())
    except Exception:
        return frozenset()


def _safe(text: str, bold: bool = True) -> str:
    """Drop characters the font cannot draw (emoji, CJK ...) so no missing-glyph boxes appear."""
    cmap = _cmap(bold)
    text = str(text or "")
    if not cmap:
        return text
    return " ".join("".join(c for c in text if ord(c) in cmap or c == " ").split())


# ------------------------------------------------------------------ drawing (from the original script)
def crop_to_fill(image: Image.Image, width: int, height: int) -> Image.Image:
    ratio = width / height
    iw, ih = image.size
    if iw / ih > ratio:
        new_width = int(ih * ratio)
        left = (iw - new_width) // 2
        image = image.crop((left, 0, left + new_width, ih))
    else:
        new_height = int(iw / ratio)
        top = max(0, int((ih - new_height) * 0.22))   # tall covers: keep the top (faces)
        image = image.crop((0, top, iw, top + new_height))
    return image.resize((width, height), Image.Resampling.LANCZOS)


def draw_wrapped(draw: ImageDraw.ImageDraw, text: str, xy: tuple[int, int],
                 font: ImageFont.ImageFont, fill: str, max_width: int,
                 line_height: int, max_lines: int = 5) -> int:
    lines = []
    current = ""
    for word in (text or "").split():
        trial = (current + " " + word).strip()
        if draw.textlength(trial, font=font) <= max_width:
            current = trial
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        if lines:
            lines[-1] = lines[-1].rstrip(" .") + "…"
    x, y = xy
    for index, line in enumerate(lines):
        draw.text((x, y + index * line_height), line, font=font, fill=fill)
    return len(lines)


def _render(data, theme, config, artwork):
    W, H = CANVAS_WIDTH, CANVAS_HEIGHT
    bg, ink, muted = theme["bg"], theme["ink"], theme["muted"]
    accent, accent2 = theme["accent"], theme["accent2"]
    card, chip, edge = theme["card"], theme["chip"], theme["edge"]

    image = Image.new("RGB", (W, H), bg)
    draw = ImageDraw.Draw(image)

    # Decorative geometry is intentionally subtle so the content stays legible.
    draw.ellipse((1130, -260, 1770, 380), fill=chip)
    draw.polygon([(0, 0), (460, 0), (0, 165)], fill=chip)
    draw.rectangle((0, 0, W, 11), fill=accent)
    draw.line((72, 128, 1528, 128), fill=edge, width=2)

    # Header / branding
    brand = config.get("brand", "MANHWA VOID")
    handle = config.get("telegram_handle", "@MMWC_VOID")
    draw.text((78, 54), brand, font=load_font(25, True), fill=ink)
    draw.text((78, 89), "MANHWA RELEASE  /  TELEGRAM EDITION",
              font=load_font(11, True), fill=muted)
    draw.text((1320, 66), handle, font=load_font(14, True), fill=muted)

    # Title: dynamically shrink long titles so they do not run into artwork.
    title_font_size = 54
    title_font = load_font(title_font_size, True)
    title = data.title.upper()
    while draw.textlength(title, font=title_font) > 700 and title_font_size > 34:
        title_font_size -= 2
        title_font = load_font(title_font_size, True)
    if draw.textlength(title, font=title_font) > 700:          # still too wide: cut with an ellipsis
        while len(title) > 4 and draw.textlength(title.rstrip() + "…", font=title_font) > 700:
            title = title[:-1]
        title = title.rstrip() + "…"
    draw.text((78, 163), title, font=title_font, fill=ink)

    subtitle = data.alternative_title.strip()
    if subtitle and subtitle.lower() != data.title.lower():
        draw.text((82, 230), subtitle[:60], font=load_font(18), fill=muted)
        rule_y = 270
    else:
        rule_y = 245

    # Theme accents differ without changing the approved information hierarchy.
    if theme["key"] == "crimson_editorial":
        draw.polygon([(80, rule_y), (475, rule_y), (455, rule_y + 12),
                      (80, rule_y + 12)], fill=accent)
    elif theme["key"] == "lavender_luxe":
        draw.rounded_rectangle((80, rule_y, 460, rule_y + 9), radius=5, fill=accent)
        draw.ellipse((468, rule_y - 4, 486, rule_y + 13), fill=accent2)
    elif theme["key"] == "sage_minimal":
        draw.rectangle((80, rule_y, 106, rule_y + 9), fill=accent)
        draw.rectangle((115, rule_y, 435, rule_y + 9), fill=edge)
    else:
        draw.rounded_rectangle((80, rule_y, 430, rule_y + 9), radius=5, fill=accent)
        draw.rounded_rectangle((440, rule_y, 490, rule_y + 9), radius=5, fill=accent2)

    # Genres
    genres = (data.genres or [])[:4]
    if not genres:
        genres = ["GENRE NOT SET"]
    x = 80
    chip_y = 300 if rule_y < 260 else 325
    for genre in genres:
        label = str(genre).upper()
        fnt = load_font(13, True)
        width = int(draw.textlength(label, font=fnt)) + 34
        width = min(max(width, 95), 180)
        draw.rounded_rectangle((x, chip_y, x + width, chip_y + 39),
                               radius=19, fill=chip, outline=edge, width=1)
        draw.text((x + 17, chip_y + 12), label[:18], font=fnt, fill=muted)
        x += width + 12
        if x > 650:
            break

    # Synopsis card
    synopsis_top = chip_y + 68
    synopsis_bottom = synopsis_top + 190
    draw.rounded_rectangle((78, synopsis_top, 790, synopsis_bottom),
                           radius=20, fill=card, outline=edge, width=2)
    draw.rounded_rectangle((78, synopsis_top, 90, synopsis_bottom),
                           radius=5, fill=accent)
    draw.text((116, synopsis_top + 25), "THE STORY",
              font=load_font(15, True), fill=accent)
    synopsis = data.synopsis or "Synopsis not available yet. Add an approved synopsis in manual_overrides."
    draw_wrapped(draw, synopsis, (116, synopsis_top + 61),
                 load_font(17), ink, 620, 27, 4)     # 4 lines fit the card (5 touched its edge)

    # Metadata row — no invented values; missing values render as an em dash.
    meta_y = synopsis_bottom + 27
    draw.line((80, meta_y, 790, meta_y), fill=edge, width=2)
    meta_items = [
        (str(data.chapters or "—"), "CHAPTERS"),
        (str(data.status or "UNKNOWN").upper(), "STATUS"),
        (str(data.media_type or "MANHWA").upper(), "TYPE"),
    ]
    meta_xs = [82, 326, 568]
    for (value, label), mx in zip(meta_items, meta_xs):
        vf = load_font(22, True)
        while draw.textlength(value, font=vf) > 190 and vf.size > 14:
            vf = load_font(vf.size - 1, True)
        draw.text((mx, meta_y + 23), value, font=vf, fill=ink)
        draw.text((mx, meta_y + 57), label, font=load_font(11, True), fill=muted)
    for sx in [294, 536]:
        draw.line((sx, meta_y + 20, sx, meta_y + 82), fill=edge, width=2)

    # CTA / footer
    cta_y = 790
    if theme["key"] == "crimson_editorial":
        draw.rounded_rectangle((80, cta_y, 330, cta_y + 62), radius=9, fill=accent)
        draw.text((112, cta_y + 20), "READ NOW  →",
                  font=load_font(18, True), fill=theme["button_text"])
    elif theme["key"] == "lavender_luxe":
        draw.rounded_rectangle((80, cta_y, 330, cta_y + 62), radius=30, fill=accent)
        draw.text((119, cta_y + 20), "READ NOW  →",
                  font=load_font(18, True), fill=theme["button_text"])
    elif theme["key"] == "sage_minimal":
        draw.rounded_rectangle((80, cta_y, 330, cta_y + 62), radius=14, fill=ink)
        draw.text((119, cta_y + 20), "READ NOW  →",
                  font=load_font(18, True), fill=bg)
    else:
        draw.rounded_rectangle((80, cta_y, 330, cta_y + 62), radius=30, fill=ink)
        draw.text((119, cta_y + 20), "READ NOW",
                  font=load_font(18, True), fill="#FFFFFF")
        draw.ellipse((278, cta_y + 10, 322, cta_y + 54), fill=accent)
        draw.line((292, cta_y + 32, 308, cta_y + 32), fill=ink, width=3)
        draw.line((301, cta_y + 25, 309, cta_y + 32, 301, cta_y + 39),
                  fill=ink, width=3)

    draw.text((352, cta_y + 21),
              f"POWERED BY  {brand.upper()}",
              font=load_font(12, True), fill=muted)

    # Artwork panel
    panel = (878, 137, 1540, 839)
    frame = (900, 158, 1518, 816)

    # Soft shadow under the art card
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shadow_draw = ImageDraw.Draw(shadow)
    shadow_draw.rounded_rectangle(
        (panel[0] + 10, panel[1] + 15, panel[2] + 10, panel[3] + 15),
        radius=36, fill=(20, 25, 40, 48)
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(18))
    image = Image.alpha_composite(image.convert("RGBA"), shadow)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(panel, radius=36, fill=card, outline=edge, width=2)

    if artwork is not None:
        art = crop_to_fill(artwork.copy(), frame[2] - frame[0], frame[3] - frame[1])
        if theme["key"] == "crimson_editorial":
            overlay = Image.new("RGB", art.size, accent)
            art = Image.blend(art, overlay, 0.045)
        mask = Image.new("L", art.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, art.width - 1, art.height - 1), radius=26, fill=255
        )
        image.paste(art, (frame[0], frame[1]), mask)
    else:
        # Placeholder if no verified artwork was found. Never silently invent art.
        draw.rounded_rectangle(frame, radius=26, fill=chip, outline=edge, width=2)
        draw.text((frame[0] + 90, frame[1] + 280),
                  "ADD OFFICIAL COVER ARTWORK",
                  font=load_font(22, True), fill=muted)

    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((930, 185, 1150, 226), radius=18,
                           fill=card, outline=edge, width=1)
    draw.text((950, 198), "SERIES SPOTLIGHT",
              font=load_font(11, True), fill=ink)

    draw.rounded_rectangle((930, 755, 1488, 793), radius=17, fill=ink)
    draw.text((953, 766), (data.title[:28]).upper(),
              font=load_font(13, True), fill="#FFFFFF")
    draw.text((1272, 767), (data.status or "UNKNOWN").upper()[:18],
              font=load_font(11, True), fill=accent2)

    # Release detail card
    detail_box = (1260, 650, 1538, 844)
    detail_bg = "#FFFFFF" if theme["key"] != "sage_minimal" else "#F7F8F2"
    draw.rounded_rectangle(detail_box, radius=22, fill=detail_bg,
                           outline=edge, width=2)
    draw.text((1285, 674), "RELEASE INFO",
              font=load_font(11, True), fill=muted)
    genre_label = (data.genres or ["GENRE"])[0].upper()
    draw.text((1285, 710), genre_label[:16],
              font=load_font(22, True), fill=ink)
    draw.text((1285, 750), f"{(data.media_type or 'MANHWA').upper()}  /  {data.quality}",
              font=load_font(10, True), fill=accent)
    draw.line((1285, 780, 1510, 780), fill=edge, width=2)
    draw.text((1285, 797), f"RATING  :  {data.rating or 'NOT RATED'}",
              font=load_font(10, True), fill=muted)

    # Footer
    draw.text((80, 870), f"{config.get('footer', 'MMWC VOID  •  MANHWA DISCOVERY')}",
              font=load_font(9, True), fill=muted)

    return image.convert("RGB")


def render_poster(data: PosterData, artwork: Optional[Image.Image] = None, theme_key: Optional[str] = None) -> Image.Image:
    """Returns a 1600x900 RGB image."""
    theme = THEMES.get(str(theme_key or config.MAIN_POSTER_THEME), THEMES["2"])
    clean = PosterData(
        title=_safe(data.title) or "UNTITLED",
        synopsis=_safe(data.synopsis, bold=False),
        genres=[g for g in (_safe(x) for x in (data.genres or [])) if g],
        chapters=_safe(data.chapters) or "—",
        status=_safe(data.status) or "UNKNOWN",
        media_type=_safe(data.media_type) or "MANHWA",
        rating=_safe(data.rating) or "NOT RATED",
        quality=_safe(data.quality) or "HD",
    )
    cfg = {"brand": config.MAIN_POSTER_BRAND, "telegram_handle": config.MAIN_POSTER_HANDLE}
    return _render(clean, theme, cfg, artwork)
