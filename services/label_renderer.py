"""OkaPOS-compatible thermal price-tag (cennik) renderer -> PNG preview & Xprinter XP-365B TSPL.

Renders crisp 203 DPI (8 dots/mm) monochrome labels matching OkaPOS templates:
- ``58x40``       : Cennik 58x40 (name top, large bold price middle, barcode bottom-left, artikul bottom-right)
- ``38x58``       : Cennik 38x58 (58x38 layout rotated 90 deg for 38mm narrow label rolls)
- ``58x40-oddiy`` : Cennik 58x40 oddiy (name, extra-large price, centered barcode without artikul)
- ``40x30``       : Etiketka 40x30 (compact proportional cennik)
- ``58x30``       : Cennik 58x30 (compact wide strip)
- ``custom``      : Any width_mm x height_mm (20..100 x 15..120 mm) scaled proportionally

Generates BOTH:
- PNG bytes for live phone/web preview
- Raw TSPL2 ``BITMAP`` payload ready for direct USB RAW spooling to Xprinter XP-365B
"""

from __future__ import annotations

import io
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont

try:
    from config import get_settings as _get_settings
except Exception:  # pragma: no cover
    _get_settings = None  # type: ignore[assignment]


def _local_today_str() -> str:
    """Return today's date in Uzbekistan local timezone (default UTC+5) as DD.MM.YYYY."""
    offset_h = 5
    if _get_settings is not None:
        try:
            offset_h = int(_get_settings().tz_offset_hours)
        except Exception:
            offset_h = 5
    now_local = datetime.now(timezone(timedelta(hours=offset_h)))
    return now_local.strftime("%d.%m.%Y")

# Xprinter XP-365B native resolution is 203 DPI (8 dots per mm)
DOTS_PER_MM = 8.0


@dataclass(frozen=True)
class LabelTemplateSpec:
    slug: str
    name: str
    description: str
    width_mm: float
    height_mm: float
    rotation: int = 0
    show_article: bool = True
    is_default: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "slug": self.slug,
            "name": self.name,
            "description": self.description,
            "width_mm": self.width_mm,
            "height_mm": self.height_mm,
            "rotation": self.rotation,
            "show_article": self.show_article,
            "is_default": self.is_default,
        }


LABEL_TEMPLATES: Tuple[LabelTemplateSpec, ...] = (
    LabelTemplateSpec(
        slug="58x40",
        name="Cennik 58×40",
        description="OkaPOS standart: nomi, katta narx, shtrix-kod + artikul",
        width_mm=58.0,
        height_mm=40.0,
        rotation=0,
        show_article=True,
        is_default=True,
    ),
    LabelTemplateSpec(
        slug="38x58",
        name="Cennik 38×58 (90°)",
        description="38 mm ensiz lenta uchun 90° burilgan variant",
        width_mm=58.0,
        height_mm=38.0,
        rotation=90,
        show_article=True,
        is_default=False,
    ),
    LabelTemplateSpec(
        slug="58x40-oddiy",
        name="Cennik 58×40 oddiy",
        description="Nomi, yirik narx va markazda shtrix-kod (artikulsiz)",
        width_mm=58.0,
        height_mm=40.0,
        rotation=0,
        show_article=False,
        is_default=False,
    ),
    LabelTemplateSpec(
        slug="40x30",
        name="Etiketka 40×30",
        description="Ixcham 40×30 mm nakleyka (nomi, narx, shtrix-kod)",
        width_mm=40.0,
        height_mm=30.0,
        rotation=0,
        show_article=True,
        is_default=False,
    ),
    LabelTemplateSpec(
        slug="58x30",
        name="Cennik 58×30",
        description="Past bo'yli 58×30 mm cennik",
        width_mm=58.0,
        height_mm=30.0,
        rotation=0,
        show_article=True,
        is_default=False,
    ),
)

LABEL_TEMPLATES_BY_SLUG: Dict[str, LabelTemplateSpec] = {t.slug: t for t in LABEL_TEMPLATES}


def resolve_template_dims(
    template_slug: str,
    width_mm: Optional[float] = None,
    height_mm: Optional[float] = None,
    rotation: Optional[int] = None,
) -> Tuple[str, float, float, int, bool]:
    """Return ``(slug, design_width_mm, design_height_mm, rotation, show_article)``."""
    slug = (template_slug or "58x40").strip().lower()
    spec = LABEL_TEMPLATES_BY_SLUG.get(slug)
    if spec is not None:
        w = float(width_mm) if (width_mm and width_mm > 0) else spec.width_mm
        h = float(height_mm) if (height_mm and height_mm > 0) else spec.height_mm
        rot = int(rotation) if rotation is not None else spec.rotation
        return spec.slug, max(20.0, min(100.0, w)), max(15.0, min(120.0, h)), (90 if rot == 90 else 0), spec.show_article
    w = max(20.0, min(100.0, float(width_mm or 58.0)))
    h = max(15.0, min(120.0, float(height_mm or 40.0)))
    rot = 90 if int(rotation or 0) == 90 else 0
    return "custom", w, h, rot, True


# ---------------------------------------------------------------------------
# Pure-Python ISO/IEC 15417 Code 128B/C Barcode Encoder (zero native deps)
# ---------------------------------------------------------------------------

_CODE128_PATTERNS: Tuple[str, ...] = (
    "11011001100", "11001101100", "11001100110", "10010011000", "10010001100",
    "10001001100", "10011001000", "10011000100", "10001100100", "11001001000",
    "11001000100", "11000100100", "10110011100", "10011011100", "10011001110",
    "10111001100", "10011101100", "10011100110", "11001110010", "11001011100",
    "11001001110", "11011100100", "11001110100", "11101101110", "11101001100",
    "11100101100", "11100100110", "11101100100", "11100110100", "11100110010",
    "11011011000", "11011000110", "11000110110", "10100011000", "10001011000",
    "10001000110", "10110001000", "10001101000", "10001100010", "11010001000",
    "11000101000", "11000100010", "10110111000", "10110001110", "10001101110",
    "10111011000", "10111000110", "10001110110", "11101110110", "11010001110",
    "11000101110", "11011101000", "11011100010", "11011101110", "11101011000",
    "11101000110", "11100010110", "11101101000", "11101100010", "11100011010",
    "11101111010", "11001000010", "11110001010", "10100110000", "10100001100",
    "10010110000", "10010000110", "10000101100", "10000100110", "10110010000",
    "10110000100", "10011010000", "10011000010", "10000110100", "10000110010",
    "11000010010", "11001010000", "11110111010", "11000010100", "10001111010",
    "10100111100", "10010111100", "10010011110", "10111100100", "10011110100",
    "10011110010", "11110100100", "11110010100", "11110010010", "11011011110",
    "11011110110", "11110110110", "10101111000", "10100011110", "10001011110",
    "10111101000", "10111100010", "11110101000", "11110100010", "10111011110",
    "10111101110", "11101011110", "11110101110", "11010000100", "11010010000",
    "11010011100",
)
_CODE128_STOP = "1100011101011"


def encode_code128(data: str) -> str:
    """Encode ASCII text into a Code 128 bitstring ('1' = black bar, '0' = white space).

    Uses high-density Code 128C numeric pairs for all-digit strings >= 4 chars
    (and Code 128C + Code B for the trailing odd digit on odd-length numeric codes
    like 5-digit or 13-digit EAN barcodes) so every barcode stays crisp and scannable
    at 203 DPI.
    """
    clean = "".join(ch for ch in (data or "").strip() if 32 <= ord(ch) <= 126)
    if not clean:
        return ""

    if clean.isdigit() and len(clean) >= 4:
        codes = [105]  # Start C
        even_len = (len(clean) // 2) * 2
        for i in range(0, even_len, 2):
            codes.append(int(clean[i : i + 2]))
        if len(clean) % 2 == 1:
            codes.append(100)  # Switch to Code B for final single digit
            codes.append(ord(clean[-1]) - 32)
    else:
        codes = [104]  # Start B
        for ch in clean:
            codes.append(ord(ch) - 32)

    checksum = codes[0]
    for pos, val in enumerate(codes[1:], start=1):
        checksum += pos * val
    codes.append(checksum % 103)

    bits = [_CODE128_PATTERNS[c] for c in codes]
    bits.append(_CODE128_STOP)
    return "".join(bits)


# ---------------------------------------------------------------------------
# Font discovery (Linux Docker DejaVu/Liberation/Roboto + Windows fallbacks)
# ---------------------------------------------------------------------------

LABEL_FONTS: Tuple[Dict[str, str], ...] = (
    {"id": "sans", "name": "Standart"},
    {"id": "condensed", "name": "Tor / Yirik"},
    {"id": "roboto", "name": "Zamonaviy"},
    {"id": "serif", "name": "Klassik"},
    {"id": "mono", "name": "Kassa (Mono)"},
    {"id": "italic", "name": "Qiyshiq"},
)
LABEL_FONT_IDS = frozenset(f["id"] for f in LABEL_FONTS)

_FONT_CANDIDATES: Dict[Tuple[str, bool], List[str]] = {
    ("sans", True): [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
    ],
    ("sans", False): [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
    ],
    ("condensed", True): [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf",
        "/usr/share/fonts/truetype/roboto/unhinted/RobotoCondensed-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSansNarrow-Bold.ttf",
        "C:/Windows/Fonts/arialnb.ttf",
        "C:/Windows/Fonts/bahnschrift.ttf",
        "C:/Windows/Fonts/impact.ttf",
    ],
    ("condensed", False): [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed.ttf",
        "/usr/share/fonts/truetype/roboto/unhinted/RobotoCondensed-Regular.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSansNarrow-Regular.ttf",
        "C:/Windows/Fonts/arialn.ttf",
        "C:/Windows/Fonts/bahnschrift.ttf",
    ],
    ("roboto", True): [
        "/usr/share/fonts/truetype/roboto/unhinted/RobotoTTF/Roboto-Bold.ttf",
        "/usr/share/fonts/truetype/roboto/unhinted/Roboto-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/calibrib.ttf",
    ],
    ("roboto", False): [
        "/usr/share/fonts/truetype/roboto/unhinted/RobotoTTF/Roboto-Regular.ttf",
        "/usr/share/fonts/truetype/roboto/unhinted/Roboto-Regular.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/calibri.ttf",
    ],
    ("serif", True): [
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSerif-Bold.ttf",
        "C:/Windows/Fonts/georgiab.ttf",
        "C:/Windows/Fonts/timesbd.ttf",
    ],
    ("serif", False): [
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSerif-Regular.ttf",
        "C:/Windows/Fonts/georgia.ttf",
        "C:/Windows/Fonts/times.ttf",
    ],
    ("mono", True): [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationMono-Bold.ttf",
        "C:/Windows/Fonts/consolab.ttf",
        "C:/Windows/Fonts/courbd.ttf",
    ],
    ("mono", False): [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationMono-Regular.ttf",
        "C:/Windows/Fonts/consola.ttf",
        "C:/Windows/Fonts/cour.ttf",
    ],
    ("italic", True): [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-BoldItalic.ttf",
        "C:/Windows/Fonts/arialbi.ttf",
        "C:/Windows/Fonts/segoeuiz.ttf",
    ],
    ("italic", False): [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Italic.ttf",
        "C:/Windows/Fonts/ariali.ttf",
        "C:/Windows/Fonts/segoeuii.ttf",
    ],
}

_FONT_CACHE: Dict[Tuple[str, bool, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def _normalize_font_family(font_family: Optional[str]) -> str:
    fam = str(font_family or "sans").strip().lower()
    return fam if fam in LABEL_FONT_IDS else "sans"


def _find_font_path(bold: bool, font_family: str = "sans") -> Optional[str]:
    fam = _normalize_font_family(font_family)
    for p in _FONT_CANDIDATES.get((fam, bold), ()):
        if os.path.isfile(p):
            return p
    if fam != "sans":
        for p in _FONT_CANDIDATES.get(("sans", bold), ()):
            if os.path.isfile(p):
                return p
    return None


def _get_font(
    size_px: int,
    bold: bool = True,
    font_family: str = "sans",
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    fam = _normalize_font_family(font_family)
    sz = max(8, int(round(size_px)))
    key = (fam, bold, sz)
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached
    path = _find_font_path(bold, fam)
    if path:
        font = ImageFont.truetype(path, sz)
    else:
        font = ImageFont.load_default()
    _FONT_CACHE[key] = font
    return font


def _format_price_uzs(price: Any) -> str:
    try:
        num = float(price or 0)
    except (TypeError, ValueError):
        return str(price or "0")
    if abs(num - round(num)) < 1e-4:
        return f"{int(round(num)):,}".replace(",", " ")
    return f"{num:,.2f}".replace(",", " ")


def _measure_text(draw: ImageDraw.ImageDraw, text: str, font) -> Tuple[int, int]:
    bbox = draw.textbbox((0, 0), text, font=font)
    return int(bbox[2] - bbox[0]), int(bbox[3] - bbox[1])


def _wrap_name_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    max_height: int,
    start_px: int,
    min_px: int = 12,
    font_family: str = "sans",
) -> Tuple[List[str], Any]:
    """Fit product name cleanly into up to 2 bold lines inside the top title box."""
    clean = " ".join((text or "").split()).strip() or "Mahsulot"
    words = clean.split(" ")

    for sz in range(start_px, min_px - 1, -1):
        font = _get_font(sz, bold=True, font_family=font_family)
        # Single-line fit
        w1, h1 = _measure_text(draw, clean, font)
        if w1 <= max_width and h1 <= max_height:
            return [clean], font

        # Two-line greedy word wrap
        lines: List[str] = []
        cur = ""
        overflow = False
        for word in words:
            trial = f"{cur} {word}".strip() if cur else word
            wt, _ = _measure_text(draw, trial, font)
            if wt <= max_width:
                cur = trial
            else:
                if cur:
                    lines.append(cur)
                    cur = word
                else:
                    lines.append(word)
                    cur = ""
                if len(lines) >= 2:
                    overflow = True
                    break
        if cur and not overflow:
            lines.append(cur)
        if not overflow and len(lines) <= 2:
            line_h = _measure_text(draw, "Ag", font)[1]
            total_h = line_h * len(lines) + max(2, int(sz * 0.12)) * (len(lines) - 1)
            all_fit = all(_measure_text(draw, ln, font)[0] <= max_width for ln in lines)
            if all_fit and total_h <= max_height:
                return lines, font

    # Fallback: truncate to 2 lines at min_px
    font = _get_font(min_px, bold=True, font_family=font_family)
    lines = ["", ""]
    idx = 0
    for word in words:
        trial = f"{lines[idx]} {word}".strip()
        if _measure_text(draw, trial, font)[0] <= max_width:
            lines[idx] = trial
        elif idx == 0:
            idx = 1
            lines[1] = word
        else:
            break
    out = [ln for ln in lines if ln] or [clean[:24]]
    return out, font


def _fit_single_line_font(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    max_height: int,
    start_px: int,
    min_px: int = 12,
    bold: bool = True,
    font_family: str = "sans",
) -> Any:
    for sz in range(start_px, min_px - 1, -2):
        font = _get_font(sz, bold=bold, font_family=font_family)
        w, h = _measure_text(draw, text, font)
        if w <= max_width and h <= max_height:
            return font
    return _get_font(min_px, bold=bold, font_family=font_family)


def _draw_barcode(
    draw: ImageDraw.ImageDraw,
    code_text: str,
    x: int,
    y: int,
    w: int,
    h: int,
    font_family: str = "sans",
) -> None:
    """Draw a uniform-width Code 128 barcode + human-readable digits underneath.

    Every barcode (regardless of 1, 5, 8, or 13 digits) fills the exact same
    target box width with crisp run-length-aligned 1-bit monochrome bars so all
    printed labels look visually identical and remain scannable at 203 DPI.
    """
    clean = (code_text or "").strip()
    if not clean:
        return
    bits = encode_code128(clean)
    if not bits:
        return

    digit_font = _get_font(max(10, int(h * 0.22)), bold=False, font_family=font_family)
    dw, dh = _measure_text(draw, clean, digit_font)
    # Keep digits nicely inside width
    if dw > w:
        digit_font = _fit_single_line_font(
            draw, clean, w, max(10, int(h * 0.24)), max(10, int(h * 0.22)), 9, bold=False, font_family=font_family
        )
        dw, dh = _measure_text(draw, clean, digit_font)

    bars_h = max(16, h - dh - 4)
    total_modules = len(bits)
    avail_w = max(20, w)
    quiet_px = max(6, int(round(avail_w * 0.035)))
    target_w = max(20, avail_w - 2 * quiet_px)

    # Group consecutive identical bits into runs so scaling never creates internal gaps
    runs: List[Tuple[str, int, int]] = []
    run_ch = bits[0]
    run_start = 0
    for idx in range(1, total_modules):
        if bits[idx] != run_ch:
            runs.append((run_ch, run_start, idx))
            run_ch = bits[idx]
            run_start = idx
    runs.append((run_ch, run_start, total_modules))

    if target_w >= total_modules:
        scale = target_w / float(total_modules)
        start_x = x + quiet_px
    else:
        # Very long non-numeric code fallback: 1px/module centered
        scale = 1.0
        start_x = x + max(0, (avail_w - total_modules) // 2)

    for bit_val, s_mod, e_mod in runs:
        if bit_val == "1":
            x0 = start_x + int(round(s_mod * scale))
            x1 = start_x + int(round(e_mod * scale)) - 1
            if x1 < x0:
                x1 = x0
            draw.rectangle([x0, y, x1, y + bars_h], fill=0)

    text_x = x + max(0, (avail_w - dw) // 2)
    text_y = y + bars_h + 2
    draw.text((text_x, text_y), clean, fill=0, font=digit_font)


# ---------------------------------------------------------------------------
# Main OkaPOS-compatible Label Image Renderer (203 DPI)
# ---------------------------------------------------------------------------


def normalize_layout_config(raw: Optional[Dict[str, Any]] = None, *, default_show_article: bool = True) -> Dict[str, Any]:
    """Normalize custom template style options with safe bounds."""
    cfg = raw if isinstance(raw, dict) else {}

    def _f(key: str, default: float, lo: float, hi: float) -> float:
        try:
            v = float(cfg.get(key, default))
        except (TypeError, ValueError):
            v = default
        return max(lo, min(hi, v))

    return {
        "header_text": str(cfg.get("header_text") or "").strip()[:48],
        "show_name": bool(cfg.get("show_name", True)),
        "show_price": bool(cfg.get("show_price", True)),
        "show_currency": bool(cfg.get("show_currency", False)),
        "currency_text": (str(cfg.get("currency_text") or "so'm").strip() or "so'm")[:12],
        "show_barcode": bool(cfg.get("show_barcode", True)),
        "show_article": bool(cfg.get("show_article", default_show_article)),
        "article_prefix": str(cfg.get("article_prefix") or "").strip()[:12],
        "show_date": bool(cfg.get("show_date", True)),
        "show_border": bool(cfg.get("show_border", False)),
        "font_family": _normalize_font_family(cfg.get("font_family")),
        "name_scale": _f("name_scale", 1.0, 0.6, 1.6),
        "price_scale": _f("price_scale", 1.0, 0.6, 1.6),
        "barcode_height_scale": _f("barcode_height_scale", 1.0, 0.6, 1.4),
        "offset_x_mm": _f("offset_x_mm", 0.0, -8.0, 8.0),
        "offset_y_mm": _f("offset_y_mm", 0.0, -8.0, 8.0),
    }


def render_price_label_image(
    *,
    name: str,
    price: Any,
    barcode: str = "",
    sku: str = "",
    template_slug: str = "58x40",
    width_mm: Optional[float] = None,
    height_mm: Optional[float] = None,
    rotation: Optional[int] = None,
    dots_per_mm: float = DOTS_PER_MM,
    layout_config: Optional[Dict[str, Any]] = None,
) -> Tuple[Image.Image, float, float]:
    """Render a 1-bit monochrome OkaPOS price tag image (preset or custom template).

    Returns ``(image_mode_1, physical_width_mm, physical_height_mm)``.
    """
    _slug, w_mm, h_mm, rot, default_show_art = resolve_template_dims(
        template_slug, width_mm, height_mm, rotation
    )
    cfg = normalize_layout_config(layout_config, default_show_article=default_show_art)
    show_article = cfg["show_article"]
    font_family = cfg["font_family"]

    W = max(120, int(round(w_mm * dots_per_mm)))
    H = max(90, int(round(h_mm * dots_per_mm)))

    img = Image.new("L", (W, H), 255)
    draw = ImageDraw.Draw(img)

    # Proportional scaling factors relative to OkaPOS 58x40 canonical layout
    sx = W / 58.0
    sy = H / 40.0
    ox = int(round(cfg["offset_x_mm"] * dots_per_mm))
    oy = int(round(cfg["offset_y_mm"] * dots_per_mm))

    # Optional crisp border frame
    if cfg["show_border"]:
        pad_b = max(2, int(round(0.6 * min(sx, sy))))
        draw.rectangle(
            [pad_b + ox, pad_b + oy, W - pad_b - 1 + ox, H - pad_b - 1 + oy],
            outline=0,
            width=max(2, int(round(0.25 * dots_per_mm))),
        )

    # Optional shop header strip (e.g. "IFTIXOR") at very top
    has_header = bool(cfg["header_text"])
    y_top_mm = 1.5
    if has_header:
        hdr_x = int(round(2.0 * sx)) + ox
        hdr_y = int(round(1.0 * sy)) + oy
        hdr_w = int(round(54.0 * sx))
        hdr_h = int(round(3.6 * sy))
        hdr_font = _fit_single_line_font(
            draw,
            cfg["header_text"],
            hdr_w,
            hdr_h,
            start_px=max(10, int(round(2.6 * sy))),
            min_px=9,
            bold=True,
            font_family=font_family,
        )
        hw, hh = _measure_text(draw, cfg["header_text"], hdr_font)
        draw.text((hdr_x + max(0, (hdr_w - hw) // 2), hdr_y), cfg["header_text"], fill=0, font=hdr_font)
        line_y = hdr_y + hh + max(2, int(round(0.4 * sy)))
        draw.line([(hdr_x, line_y), (hdr_x + hdr_w, line_y)], fill=0, width=1)
        y_top_mm = 5.4

    # 1) Product Name
    if cfg["show_name"]:
        name_x = int(round(1.5 * sx)) + ox
        name_y = int(round(y_top_mm * sy)) + oy
        name_w = int(round(55.0 * sx))
        name_h = int(round((8.4 if has_header else 10.5) * sy))
        name_start = max(12, int(round(3.6 * sy * cfg["name_scale"] * (0.88 if has_header else 1.0))))
        name_lines, name_font = _wrap_name_lines(
            draw, name, name_w, name_h, start_px=name_start, min_px=10, font_family=font_family
        )
        line_gap = max(2, int(round(0.35 * sy)))
        line_heights = [_measure_text(draw, ln, name_font)[1] for ln in name_lines]
        total_name_h = sum(line_heights) + line_gap * max(0, len(name_lines) - 1)
        cy = name_y + max(0, (name_h - total_name_h) // 2)
        for ln, lh in zip(name_lines, line_heights):
            lw, _ = _measure_text(draw, ln, name_font)
            lx = name_x + max(0, (name_w - lw) // 2)
            draw.text((lx, cy), ln, fill=0, font=name_font)
            cy += lh + line_gap

    # 2) Big Bold Price
    if cfg["show_price"]:
        price_str = _format_price_uzs(price)
        if cfg["show_currency"]:
            price_str = f"{price_str} {cfg['currency_text']}"
        price_x = int(round(2.0 * sx)) + ox
        base_price_y = 14.2 if has_header else (11.8 if not show_article else 12.5)
        price_y = int(round(base_price_y * sy)) + oy
        price_w = int(round(54.0 * sx))
        base_price_h = 10.8 if has_header else (14.0 if not show_article else 12.2)
        price_h = int(round(base_price_h * sy))
        price_start = max(
            18,
            int(round((11.2 if not show_article else 9.8) * sy * cfg["price_scale"] * (0.9 if has_header else 1.0))),
        )
        price_font = _fit_single_line_font(
            draw, price_str, price_w, price_h, price_start, min_px=14, bold=True, font_family=font_family
        )
        p_bbox = draw.textbbox((0, 0), price_str, font=price_font)
        pw = int(p_bbox[2] - p_bbox[0])
        ph = int(p_bbox[3] - p_bbox[1])
        px_pos = price_x + max(0, (price_w - pw) // 2) - int(p_bbox[0])
        py_pos = price_y + max(0, (price_h - ph) // 2) - int(p_bbox[1])
        draw.text((px_pos, py_pos), price_str, fill=0, font=price_font)

    # 3) Bottom row: Barcode + optional Artikul + optional Date (local Tashkent time)
    bc_val = (barcode or "").strip() or (sku or "").strip()
    art_raw = (sku or "").strip()
    art_val = f"{cfg['article_prefix']}{art_raw}".strip() if art_raw else ""
    date_str = _local_today_str() if cfg["show_date"] else ""

    bc_h_px = int(round(12.5 * sy * cfg["barcode_height_scale"]))
    bc_y_px = int(round(25.8 * sy)) + oy
    if bc_y_px + bc_h_px > H - 2:
        bc_y_px = max(int(round(22.0 * sy)), H - bc_h_px - 2)

    has_right_col = (show_article and bool(art_val)) or bool(date_str)
    if cfg["show_barcode"] and bc_val:
        if has_right_col:
            _draw_barcode(
                draw,
                bc_val,
                x=int(round(1.5 * sx)) + ox,
                y=bc_y_px,
                w=int(round(32.5 * sx)),
                h=bc_h_px,
                font_family=font_family,
            )
        else:
            _draw_barcode(
                draw,
                bc_val,
                x=int(round(7.0 * sx)) + ox,
                y=bc_y_px,
                w=int(round(44.0 * sx)),
                h=bc_h_px,
                font_family=font_family,
            )

    if has_right_col:
        right_x = int(round(34.5 * sx)) + ox if cfg["show_barcode"] else int(round(4.0 * sx)) + ox
        right_w = int(round(22.0 * sx)) if cfg["show_barcode"] else int(round(50.0 * sx))
        if show_article and art_val and date_str:
            art_font = _fit_single_line_font(
                draw,
                art_val,
                right_w,
                int(round(5.8 * sy)),
                max(12, int(round(3.6 * sy))),
                10,
                bold=True,
                font_family=font_family,
            )
            aw, ah = _measure_text(draw, art_val, art_font)
            draw.text((right_x + max(0, (right_w - aw) // 2), int(round(26.6 * sy)) + oy), art_val, fill=0, font=art_font)
            dt_font = _fit_single_line_font(
                draw,
                date_str,
                right_w,
                int(round(4.4 * sy)),
                max(10, int(round(2.7 * sy))),
                9,
                bold=True,
                font_family=font_family,
            )
            dw, _ = _measure_text(draw, date_str, dt_font)
            draw.text((right_x + max(0, (right_w - dw) // 2), int(round(33.2 * sy)) + oy), date_str, fill=0, font=dt_font)
        elif show_article and art_val:
            art_y = int(round(28.0 * sy)) + oy
            art_h = int(round(9.5 * sy))
            art_font = _fit_single_line_font(
                draw,
                art_val,
                right_w,
                art_h,
                start_px=max(14, int(round(4.0 * sy))),
                min_px=11,
                bold=True,
                font_family=font_family,
            )
            aw, ah = _measure_text(draw, art_val, art_font)
            draw.text(
                (right_x + max(0, (right_w - aw) // 2), art_y + max(0, (art_h - ah) // 2)),
                art_val,
                fill=0,
                font=art_font,
            )
        elif date_str:
            dt_y = int(round(29.0 * sy)) + oy
            dt_h = int(round(8.0 * sy))
            dt_font = _fit_single_line_font(
                draw,
                date_str,
                right_w,
                dt_h,
                start_px=max(11, int(round(3.0 * sy))),
                min_px=9,
                bold=True,
                font_family=font_family,
            )
            dw, dh = _measure_text(draw, date_str, dt_font)
            draw.text(
                (right_x + max(0, (right_w - dw) // 2), dt_y + max(0, (dt_h - dh) // 2)),
                date_str,
                fill=0,
                font=dt_font,
            )

    # Rotate 90° clockwise for narrow ribbon rolls (e.g. 38x58)
    phys_w, phys_h = w_mm, h_mm
    if rot == 90:
        img = img.rotate(-90, expand=True)
        phys_w, phys_h = h_mm, w_mm

    # Crisp 1-bit threshold (no dithering -> sharp thermal dots & barcode bars)
    mono = img.point(lambda p: 0 if p < 160 else 255, mode="1")
    return mono, phys_w, phys_h


def render_price_label_png(
    *,
    name: str,
    price: Any,
    barcode: str = "",
    sku: str = "",
    template_slug: str = "58x40",
    width_mm: Optional[float] = None,
    height_mm: Optional[float] = None,
    rotation: Optional[int] = None,
    layout_config: Optional[Dict[str, Any]] = None,
) -> bytes:
    """Render a crisp PNG preview of the price tag (for phone/web UI)."""
    mono, _, _ = render_price_label_image(
        name=name,
        price=price,
        barcode=barcode,
        sku=sku,
        template_slug=template_slug,
        width_mm=width_mm,
        height_mm=height_mm,
        rotation=rotation,
        layout_config=layout_config,
    )
    buf = io.BytesIO()
    mono.convert("RGB").save(buf, format="PNG")
    return buf.getvalue()


def image_to_tspl_bitmap(
    mono: Image.Image,
    phys_width_mm: float,
    phys_height_mm: float,
    *,
    qty: int = 1,
    gap_mm: float = 2.0,
) -> bytes:
    """Convert a 1-bit PIL image into an Xprinter XP-365B TSPL2 command payload.

    In TSPL2 ``BITMAP``, bit ``0`` = black printed dot, bit ``1`` = white (unprinted).
    PIL mode ``'1'`` already uses ``0`` = black and ``255`` (bit 1) = white!
    """
    img1 = mono.convert("1")
    w, h = img1.size
    width_bytes = (w + 7) // 8
    pad_w = width_bytes * 8
    if pad_w != w:
        padded = Image.new("1", (pad_w, h), 1)
        padded.paste(img1, (0, 0))
        img1 = padded

    raw_bitmap = img1.tobytes()
    copies = max(1, min(500, int(qty or 1)))
    w_str = f"{phys_width_mm:g}"
    h_str = f"{phys_height_mm:g}"
    g_str = f"{max(0.0, float(gap_mm)):g}"

    header = (
        f"SIZE {w_str} mm,{h_str} mm\r\n"
        f"GAP {g_str} mm,0 mm\r\n"
        f"DIRECTION 1\r\n"
        f"REFERENCE 0,0\r\n"
        f"CLS\r\n"
        f"BITMAP 0,0,{width_bytes},{h},0,"
    ).encode("ascii")
    footer = f"\r\nPRINT {copies},1\r\n".encode("ascii")
    return header + raw_bitmap + footer


def build_tspl_job_payload(
    items: Sequence[Dict[str, Any]],
    *,
    template_slug: str = "58x40",
    width_mm: Optional[float] = None,
    height_mm: Optional[float] = None,
    rotation: Optional[int] = None,
    gap_mm: float = 2.0,
    layout_config: Optional[Dict[str, Any]] = None,
) -> bytes:
    """Render all items in a print job into a single ready-to-spool TSPL2 byte stream."""
    chunks: List[bytes] = []
    for item in items:
        qty = max(1, min(500, int(item.get("qty") or 1)))
        mono, phys_w, phys_h = render_price_label_image(
            name=str(item.get("name") or "Mahsulot"),
            price=item.get("price") or 0,
            barcode=str(item.get("barcode") or ""),
            sku=str(item.get("sku") or ""),
            template_slug=template_slug,
            width_mm=width_mm,
            height_mm=height_mm,
            rotation=rotation,
            layout_config=layout_config,
        )
        chunks.append(
            image_to_tspl_bitmap(mono, phys_w, phys_h, qty=qty, gap_mm=gap_mm)
        )
    return b"".join(chunks)
