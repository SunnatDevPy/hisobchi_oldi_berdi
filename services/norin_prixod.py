"""Norin scale-sticker photo OCR -> configurable purchase cost calculator + Excel & written report.

Reads single stickers, multiple stickers on glass/table, or notebook pages with many pasted
scale labels for:
- PLU 77 -> ``Norin ot go'shti`` (YesPOS Artikul ``10783``, default purchase cost ``110 000``)
- PLU 78 -> ``Norin mol go'shti`` (YesPOS Artikul ``11045``, default purchase cost ``125 000``)

IMPORTANT: The selling price & total printed on the scale sticker (``Dona narx`` / ``Jami narx``)
are NEVER used as the cost total — they are only used to cross-check OCR weight accuracy.
Cost totals are ALWAYS computed from the editable ``norin_ot_cost`` / ``norin_mol_cost`` settings.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import html
import io
import json
import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import BASE_DIR
from database.crud import format_local_dt, get_app_setting, now_local, set_app_setting
from database.models import NorinStickerEntry
from services.gemini_ai import (
    _call_gemini,
    _log_ai_usage_safe,
    compress_image_for_ocr,
    format_uzs,
)
from services.qassob_prixod import int_to_russian_words

logger = logging.getLogger("hisobot_bot.norin")

DEFAULT_NORIN_OT_COST = 110_000.0
DEFAULT_NORIN_MOL_COST = 125_000.0

DEFAULT_NORIN_CATALOG: Dict[str, Dict[str, Any]] = {
    "ot": {
        "kind": "ot",
        "plu": "77",
        "sku": "10783",
        "name": "Norin ot go'shti",
        "default_sale_price": 125_000.0,
    },
    "mol": {
        "kind": "mol",
        "plu": "78",
        "sku": "11045",
        "name": "Norin mol go'shti",
        "default_sale_price": 150_000.0,
    },
}

NORIN_STICKER_SCHEMA: Dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "is_norin_sticker": {"type": "BOOLEAN"},
        "stickers": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "kind": {"type": "STRING", "enum": ["ot", "mol"]},
                    "plu": {"type": "STRING", "nullable": True},
                    "sticker_date": {"type": "STRING", "nullable": True},
                    "weight_kg": {"type": "NUMBER"},
                    "sticker_unit_price": {"type": "NUMBER", "nullable": True},
                    "sticker_total_price": {"type": "NUMBER", "nullable": True},
                },
                "required": ["kind", "weight_kg"],
            },
        },
    },
    "required": ["is_norin_sticker", "stickers"],
}

NORIN_OCR_PROMPT = """Sen Norin tarozi cheklari (stikerlar) rasmini o'qiydigan yuqori aniqlikdagi AI yordamchisan.

Rasmda 1 ta, 2 ta yoki daftarga yopishtirilgan bir nechta tarozi stikerlari bo'lishi mumkin.
Har bir stikerda quyidagilar yozilgan:
- Nomi: "Norin ot go'shti" (PLU: 77) YOKI "Norin mol go'shti" (PLU: 78)
- Chap chetda vertikal: `PLU: 77` yoki `PLU: 78` va sana masalan `08-12-2026` yoki `03-12-2026`
- `Og'irligi:` masalan `3.135кг`, `7.710кг`, `5.310кг`
- `Dona narx:` (masalan `125000.00` yoki `150000.00`)
- `Jami narx:` (masalan `963750.00`)

MUHIM QOIDALAR:
- Agar rasmda Norin tarozi stikeri bo'lmasa (`Norin ot go'shti`, `Norin mol go'shti`, `PLU: 77`, `PLU: 78`), `is_norin_sticker = false` va `stickers = []` qaytar.
- Rasmda ko'ringan BARCHA to'liq stikerlarni (chapdan o'ngga, yuqoridan pastga) alohida element sifatida `stickers` ichiga ol!
- Rasmning chetida qirqilib qolgan, `Og'irligi` to'liq ko'rinmaydigan chala/kesilgan cheklarni OLMA!
- `kind`: "Norin ot go'shti" yoki `PLU: 77` bo'lsa `"ot"`; "Norin mol go'shti" yoki `PLU: 78` bo'lsa `"mol"`.
- `weight_kg` ni 3 xonagacha aniq o'qi (masalan `3.135`, `4.075`, `7.71`, `5.29`).
- Raqamni adashtirmaslik uchun chekdagi `weight_kg * sticker_unit_price == sticker_total_price` tengligini tekshir!
- `sticker_date` ni `YYYY-MM-DD` formatida qaytar (masalan `08-12-2026` -> `"2026-12-08"`, `03-12-2026` -> `"2026-12-03"`)."""


@dataclass
class NorinStickerItem:
    kind: str  # 'ot' | 'mol'
    plu: str  # '77' | '78'
    sticker_date: str  # 'YYYY-MM-DD'
    weight_kg: float
    warning: Optional[str] = None


@dataclass
class NorinSummaryRow:
    kind: str  # 'ot' | 'mol'
    plu: str
    sku: str
    name: str
    sticker_count: int
    total_kg: float
    unit_cost: float  # configurable kelish tani
    cost_sum: float
    sale_price: float  # YesPOS retail price
    sale_sum: float
    weights: List[float] = field(default_factory=list)


@dataclass
class NorinPrixodResult:
    report_date: str  # primary date (YYYY-MM-DD)
    dates_included: List[str]
    stickers: List[NorinStickerItem]
    rows: List[NorinSummaryRow]
    total_stickers: int
    total_kg: float
    total_cost_sum: float
    total_sale_sum: float
    ot_cost_per_kg: float
    mol_cost_per_kg: float
    warnings: List[str] = field(default_factory=list)


def _normalize_date(raw_date: Optional[str]) -> str:
    if raw_date:
        s = raw_date.strip()
        m_iso = re.search(r"(\d{4})[-./](\d{2})[-./](\d{2})", s)
        if m_iso:
            return f"{m_iso.group(1)}-{m_iso.group(2)}-{m_iso.group(3)}"
        m_dmy = re.search(r"(\d{2})[-./](\d{2})[-./](\d{4})", s)
        if m_dmy:
            return f"{m_dmy.group(3)}-{m_dmy.group(2)}-{m_dmy.group(1)}"
    return now_local().strftime("%Y-%m-%d")


def _fmt_kg3(val: float) -> str:
    return f"{val:.3f}".rstrip("0").rstrip(".")


def load_yespos_norin_catalog(cache_path=None) -> Dict[str, Dict[str, Any]]:
    """Load live YesPOS SKU, official name, and selling price for Norin ot / Norin mol."""
    cat = {k: dict(v) for k, v in DEFAULT_NORIN_CATALOG.items()}
    path = cache_path or (BASE_DIR / "data" / "yespos_catalog_cache.json")
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            for p in data.get("products", []):
                nm = str(p.get("name") or "").strip()
                low = nm.lower()
                sku = str(p.get("sku") or "").strip()
                price = float(p.get("price") or 0.0)
                if "norin" not in low:
                    continue
                if "ot" in low and sku:
                    cat["ot"]["sku"] = sku
                    cat["ot"]["name"] = nm
                    if price > 0:
                        cat["ot"]["default_sale_price"] = price
                elif "mol" in low and sku:
                    cat["mol"]["sku"] = sku
                    cat["mol"]["name"] = nm
                    if price > 0:
                        cat["mol"]["default_sale_price"] = price
    except Exception as exc:
        logger.debug("YesPOS Norin cache fallback: %s", exc)
    return cat


async def get_norin_cost_prices(db: AsyncSession) -> Tuple[float, float]:
    """Read editable purchase costs ``(ot_cost_per_kg, mol_cost_per_kg)`` from app_settings."""
    raw_ot = await get_app_setting(db, "norin_ot_cost", str(int(DEFAULT_NORIN_OT_COST)))
    raw_mol = await get_app_setting(db, "norin_mol_cost", str(int(DEFAULT_NORIN_MOL_COST)))
    try:
        ot_val = float(raw_ot)
        if ot_val <= 0:
            ot_val = DEFAULT_NORIN_OT_COST
    except (TypeError, ValueError):
        ot_val = DEFAULT_NORIN_OT_COST
    try:
        mol_val = float(raw_mol)
        if mol_val <= 0:
            mol_val = DEFAULT_NORIN_MOL_COST
    except (TypeError, ValueError):
        mol_val = DEFAULT_NORIN_MOL_COST
    return ot_val, mol_val


async def set_norin_cost_price(db: AsyncSession, kind: str, new_cost: float) -> Tuple[float, float]:
    """Persist updated purchase cost for ``ot`` or ``mol`` and return ``(ot_cost, mol_cost)``."""
    val = round(float(new_cost), 2)
    if val <= 0:
        raise ValueError("Narx 0 dan katta bo'lishi kerak")
    key = "norin_ot_cost" if kind == "ot" else "norin_mol_cost"
    await set_app_setting(db, key, f"{val:.0f}" if abs(val - round(val)) < 1e-6 else str(val))
    return await get_norin_cost_prices(db)


def parse_norin_stickers_payload(payload: Dict[str, Any]) -> Tuple[List[NorinStickerItem], List[str]]:
    """Validate OCR stickers and verify weight_kg via sticker printed unit/total price (without using sticker price as cost)."""
    items: List[NorinStickerItem] = []
    warnings: List[str] = []
    for idx, raw in enumerate(payload.get("stickers") or [], start=1):
        try:
            weight = round(float(raw.get("weight_kg") or 0), 3)
        except (TypeError, ValueError):
            continue
        if weight <= 0 or weight > 200:
            continue

        plu_raw = re.sub(r"\D+", "", str(raw.get("plu") or ""))
        kind_raw = str(raw.get("kind") or "").strip().lower()
        if plu_raw == "77":
            kind = "ot"
            plu = "77"
        elif plu_raw == "78":
            kind = "mol"
            plu = "78"
        elif kind_raw == "mol":
            kind = "mol"
            plu = "78"
        else:
            kind = "ot"
            plu = "77"

        st_date = _normalize_date(raw.get("sticker_date"))
        warn_msg: Optional[str] = None

        # Use sticker printed unit_price & total_price ONLY to verify/heal weight_kg OCR
        try:
            st_unit = float(raw.get("sticker_unit_price") or 0)
            st_tot = float(raw.get("sticker_total_price") or 0)
        except (TypeError, ValueError):
            st_unit = st_tot = 0.0

        if st_unit > 10_000 and st_tot > 0:
            calc_st = round(weight * st_unit, 2)
            if abs(calc_st - st_tot) > 150.0:
                implied = round(st_tot / st_unit, 3)
                if 0 < implied < 200 and abs(round(implied * st_unit, 2) - st_tot) <= 10.0:
                    warn_msg = (
                        f"Chek #{idx} ({kind}): vazn {weight:.3f} kg o'rniga chek hisobi bo'yicha "
                        f"{implied:.3f} kg ga tuzatildi"
                    )
                    warnings.append(warn_msg)
                    weight = implied
                else:
                    warn_msg = (
                        f"Chek #{idx} ({kind}): vazn {weight:.3f} kg tekshiruvda biroz farq berdi"
                    )
                    warnings.append(warn_msg)

        items.append(
            NorinStickerItem(
                kind=kind,
                plu=plu,
                sticker_date=st_date,
                weight_kg=weight,
                warning=warn_msg,
            )
        )
    return items, warnings


def build_norin_result(
    stickers: Sequence[NorinStickerItem],
    ot_cost_per_kg: float = DEFAULT_NORIN_OT_COST,
    mol_cost_per_kg: float = DEFAULT_NORIN_MOL_COST,
    warnings: Optional[Sequence[str]] = None,
    catalog: Optional[Dict[str, Dict[str, Any]]] = None,
) -> NorinPrixodResult:
    """Aggregate stickers into Norin ot (PLU 77) and Norin mol (PLU 78) using configured purchase costs."""
    cat = catalog if catalog is not None else load_yespos_norin_catalog()
    st_list = list(stickers)
    dates = sorted({s.sticker_date for s in st_list if s.sticker_date})
    report_date = dates[-1] if dates else now_local().strftime("%Y-%m-%d")

    rows: List[NorinSummaryRow] = []
    for kind, unit_cost in (("ot", ot_cost_per_kg), ("mol", mol_cost_per_kg)):
        grp = [s for s in st_list if s.kind == kind]
        if not grp:
            continue
        meta = cat[kind]
        tot_kg = round(sum(s.weight_kg for s in grp), 3)
        cost_sum = round(tot_kg * unit_cost, 2)
        sale_price = float(meta["default_sale_price"])
        sale_sum = round(tot_kg * sale_price, 2)
        rows.append(
            NorinSummaryRow(
                kind=kind,
                plu=str(meta["plu"]),
                sku=str(meta["sku"]),
                name=str(meta["name"]),
                sticker_count=len(grp),
                total_kg=tot_kg,
                unit_cost=unit_cost,
                cost_sum=cost_sum,
                sale_price=sale_price,
                sale_sum=sale_sum,
                weights=[s.weight_kg for s in grp],
            )
        )

    return NorinPrixodResult(
        report_date=report_date,
        dates_included=dates or [report_date],
        stickers=st_list,
        rows=rows,
        total_stickers=len(st_list),
        total_kg=round(sum(r.total_kg for r in rows), 3),
        total_cost_sum=round(sum(r.cost_sum for r in rows), 2),
        total_sale_sum=round(sum(r.sale_sum for r in rows), 2),
        ot_cost_per_kg=ot_cost_per_kg,
        mol_cost_per_kg=mol_cost_per_kg,
        warnings=list(warnings or []),
    )


async def extract_norin_stickers_from_image(
    image_bytes: bytes,
) -> Tuple[bool, List[NorinStickerItem], List[str]]:
    """Run Gemini Vision OCR on a photo containing 1..N Norin scale stickers."""
    compressed, mime = compress_image_for_ocr(image_bytes, max_side=1800, quality=90)
    b64 = base64.b64encode(compressed).decode("ascii")
    parts = [
        {"inline_data": {"mime_type": mime, "data": b64}},
        {"text": NORIN_OCR_PROMPT},
    ]
    data, usage, used_model = await _call_gemini(
        parts, response_schema=NORIN_STICKER_SCHEMA, max_output_tokens=2048
    )
    await _log_ai_usage_safe("norin_ocr", used_model, usage)

    if not data or not data.get("is_norin_sticker"):
        return False, [], []

    stickers, warnings = parse_norin_stickers_payload(data)
    if not stickers:
        return False, [], warnings
    return True, stickers, warnings


# ---------------------------------------------------------------------------
# Per-chat / per-date Norin sticker ledger (handles multi-photo days cleanly)
# ---------------------------------------------------------------------------


async def save_norin_stickers_and_load_day(
    db: AsyncSession,
    chat_id: int,
    stickers: Sequence[NorinStickerItem],
    photo_unique_id: Optional[str] = None,
) -> Tuple[List[NorinStickerItem], bool]:
    """Save new stickers for ``chat_id`` (deduplicating by ``photo_unique_id``) and return all stickers for the touched date(s)."""
    already_seen = False
    if photo_unique_id:
        existing_id = await db.scalar(
            select(NorinStickerEntry.id)
            .where(
                NorinStickerEntry.chat_id == int(chat_id),
                NorinStickerEntry.photo_unique_id == photo_unique_id,
            )
            .limit(1)
        )
        already_seen = existing_id is not None

    if not already_seen:
        for s in stickers:
            db.add(
                NorinStickerEntry(
                    chat_id=int(chat_id),
                    report_date=s.sticker_date,
                    kind=s.kind,
                    plu=s.plu,
                    weight_kg=s.weight_kg,
                    photo_unique_id=photo_unique_id,
                )
            )
        await db.commit()

    target_dates = sorted({s.sticker_date for s in stickers})
    rows = list(
        (
            await db.scalars(
                select(NorinStickerEntry)
                .where(
                    NorinStickerEntry.chat_id == int(chat_id),
                    NorinStickerEntry.report_date.in_(target_dates),
                )
                .order_by(NorinStickerEntry.report_date, NorinStickerEntry.id)
            )
        ).all()
    )
    all_items = [
        NorinStickerItem(
            kind=r.kind,
            plu=r.plu,
            sticker_date=r.report_date,
            weight_kg=round(float(r.weight_kg), 3),
        )
        for r in rows
    ]
    return all_items, already_seen


async def clear_norin_day_entries(db: AsyncSession, chat_id: int, report_date: str) -> int:
    """Clear stored Norin stickers for a specific ``chat_id`` and ``report_date``."""
    res = await db.execute(
        delete(NorinStickerEntry).where(
            NorinStickerEntry.chat_id == int(chat_id),
            NorinStickerEntry.report_date == report_date,
        )
    )
    await db.commit()
    return int(res.rowcount or 0)


# ---------------------------------------------------------------------------
# Written Report Formatter
# ---------------------------------------------------------------------------


def _fmt_date_uz(iso: str) -> str:
    p = iso.split("-")
    return f"{p[2]}.{p[1]}.{p[0]}" if len(p) == 3 else iso


def format_norin_written_report(
    batch_result: NorinPrixodResult,
    daily_result: Optional[NorinPrixodResult] = None,
    html_mode: bool = True,
    duplicate_photo: bool = False,
) -> str:
    """Format written Norin sticker summary with configurable purchase costs (ignoring sticker retail price)."""
    active = daily_result if (daily_result and daily_result.total_stickers > batch_result.total_stickers) else batch_result
    dates_str = ", ".join(_fmt_date_uz(d) for d in active.dates_included)

    if not html_mode:
        lines = [
            f"🍜 NORIN PRIXOD — {dates_str}",
            f"Kelish tani: Ot = {format_uzs(active.ot_cost_per_kg)} | Mol = {format_uzs(active.mol_cost_per_kg)} so'm/kg",
            "",
        ]
        for r in active.rows:
            w_list = " + ".join(_fmt_kg3(w) for w in r.weights)
            emoji = "🐴" if r.kind == "ot" else "🐂"
            lines.append(
                f"{emoji} [{r.sku} | PLU {r.plu}] {r.name}: {r.sticker_count} ta chek"
            )
            lines.append(f"   Vaznlar: {w_list} = {_fmt_kg3(r.total_kg)} kg")
            lines.append(
                f"   Summa: {_fmt_kg3(r.total_kg)} kg × {format_uzs(r.unit_cost)} = {format_uzs(r.cost_sum)} so'm"
            )
        lines.append("")
        lines.append(
            f"JAMI: {active.total_stickers} ta chek | {_fmt_kg3(active.total_kg)} kg | {format_uzs(active.total_cost_sum)} so'm"
        )
        return "\n".join(lines)

    out: List[str] = [
        f"🍜 <b>NORIN PRIXOD — {html.escape(dates_str)}</b>",
        f"💵 Kelish tani: Ot <b>{format_uzs(active.ot_cost_per_kg)}</b> • Mol <b>{format_uzs(active.mol_cost_per_kg)}</b> so'm/kg",
        "<i>(Chekdagi sotuv summasi hisoblanmaydi — faqat vazn × kelish tani)</i>",
    ]
    if duplicate_photo:
        out.append("ℹ️ <i>Bu rasm avval ham o'qilgan — qayta qo'shilmadi.</i>")

    if daily_result is not None and daily_result.total_stickers > batch_result.total_stickers:
        b_parts = [
            f"{'Ot' if r.kind == 'ot' else 'Mol'}: {r.sticker_count} ta ({_fmt_kg3(r.total_kg)} kg = {format_uzs(r.cost_sum)})"
            for r in batch_result.rows
        ]
        out.append("")
        out.append(f"📸 <b>Hozirgi rasmda:</b> {' | '.join(b_parts)}")
        out.append(f"📅 <b>{html.escape(dates_str)} KUNLIK UMUMIY YIG'INDI:</b>")

    for r in active.rows:
        emoji = "🐴" if r.kind == "ot" else "🐂"
        w_list = " + ".join(_fmt_kg3(w) for w in r.weights)
        out.append("")
        out.append(
            f"{emoji} <b>{html.escape(r.name)}</b> (Artikul <code>{r.sku}</code> • PLU <code>{r.plu}</code>):"
        )
        block = (
            f"Cheklar ({r.sticker_count} ta): {w_list}\n"
            f"Jami vazn: {_fmt_kg3(r.total_kg)} kg\n"
            f"Kelish summasi: {_fmt_kg3(r.total_kg)} × {format_uzs(r.unit_cost)} = {format_uzs(r.cost_sum)} so'm"
        )
        out.append(f"<pre>{html.escape(block)}</pre>")

    out.append("")
    out.append(
        f"📦 Jami cheklar: <b>{active.total_stickers} ta</b>  •  Jami vazn: <b>{_fmt_kg3(active.total_kg)} kg</b>\n"
        f"💰 <b>UMUMIY KELISH SUMMASI: {format_uzs(active.total_cost_sum)} so'm</b>"
    )

    if batch_result.warnings:
        out.append("")
        out.append("⚠️ <b>Tekshiruv eslatmalari:</b>")
        for w in batch_result.warnings[:5]:
            out.append(f"• {html.escape(w)}")

    return "\n".join(out)


# ---------------------------------------------------------------------------
# Excel (.xlsx) Builder — YesPOS "Заказ на покупку" + Individual Stickers Sheet
# ---------------------------------------------------------------------------


def build_norin_prixod_excel(
    result: NorinPrixodResult,
    recipient: str = "IFTIQOR 80",
    supplier: str = "ASADBEK (норин)",
) -> bytes:
    """Build YesPOS-format .xlsx (Sheet1) + individual sticker breakdown (Cheklar tafsiloti)."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"

    thin = Side(border_style="thin", color="BFBFBF")
    med_dark = Side(border_style="thin", color="404040")
    grid_border = Border(left=thin, right=thin, top=thin, bottom=thin)
    hdr_border = Border(left=med_dark, right=med_dark, top=med_dark, bottom=med_dark)

    font_title = Font(name="Calibri", size=14, bold=True, color="111827")
    font_meta = Font(name="Calibri", size=10, bold=True, color="1F2937")
    font_hdr = Font(name="Calibri", size=10, bold=True, color="111827")
    font_cell = Font(name="Calibri", size=10, bold=False, color="111827")
    font_sku = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_total = Font(name="Calibri", size=10, bold=True, color="111827")
    font_words = Font(name="Calibri", size=10, italic=True, bold=True, color="374151")

    fill_hdr = PatternFill("solid", fgColor="E5E7EB")
    fill_total = PatternFill("solid", fgColor="F3F4F6")

    align_center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    align_left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    align_right = Alignment(horizontal="right", vertical="center")

    for col_l, w in {
        "A": 3,
        "B": 6,
        "C": 11,
        "D": 28,
        "E": 9,
        "F": 11,
        "G": 16,
        "H": 16,
        "I": 14,
        "J": 16,
    }.items():
        ws.column_dimensions[col_l].width = w

    ws.merge_cells("B2:J2")
    ws["B2"] = f"Заказ на покупку — NORIN ({result.report_date})"
    ws["B2"].font = font_title
    ws["B2"].alignment = align_center
    ws.row_dimensions[2].height = 24

    ws.merge_cells("B4:D4")
    ws["B4"] = f"Получатель: {recipient}"
    ws["B4"].font = font_meta
    ws.merge_cells("G4:J4")
    ws["G4"] = f"Поставщик: {supplier}"
    ws["G4"].font = font_meta

    headers = [
        ("B", "№"),
        ("C", "Артикул"),
        ("D", "Наименование товара"),
        ("E", "Ед. изм."),
        ("F", "Кол-во"),
        ("G", "Стоимость покупки"),
        ("H", "Сумма"),
        ("I", "Цена"),
        ("J", "Сумма"),
    ]
    ws.row_dimensions[8].height = 24
    for col_l, h_text in headers:
        ce = ws[f"{col_l}8"]
        ce.value = h_text
        ce.font = font_hdr
        ce.fill = fill_hdr
        ce.border = hdr_border
        ce.alignment = align_center

    money_fmt = "#,##0.00"
    qty_fmt = "0.###"

    row_idx = 9
    for idx, r in enumerate(result.rows, start=1):
        ws.row_dimensions[row_idx].height = 20
        ws.cell(row_idx, 2, idx).alignment = align_center
        ws.cell(row_idx, 3, r.sku).alignment = align_center
        ws.cell(row_idx, 4, f"{r.name} (PLU {r.plu})").alignment = align_left
        ws.cell(row_idx, 5, "кг").alignment = align_center
        cq = ws.cell(row_idx, 6, r.total_kg)
        cq.alignment = align_right
        cq.number_format = qty_fmt
        for ci, val in (
            (7, r.unit_cost),
            (8, r.cost_sum),
            (9, r.sale_price),
            (10, r.sale_sum),
        ):
            cm = ws.cell(row_idx, ci, val)
            cm.alignment = align_right
            cm.number_format = money_fmt
        for ci in range(2, 11):
            ce = ws.cell(row_idx, ci)
            ce.font = font_sku if ci == 3 else font_cell
            ce.border = grid_border
        row_idx += 1

    tot_row = row_idx
    ws.row_dimensions[tot_row].height = 21
    ws.merge_cells(start_row=tot_row, start_column=2, end_row=tot_row, end_column=5)
    ws.cell(tot_row, 2, "Итого:").alignment = align_right
    ctq = ws.cell(tot_row, 6, result.total_kg)
    ctq.alignment = align_right
    ctq.number_format = qty_fmt
    ctc = ws.cell(tot_row, 8, result.total_cost_sum)
    ctc.alignment = align_right
    ctc.number_format = money_fmt
    cts = ws.cell(tot_row, 10, result.total_sale_sum)
    cts.alignment = align_right
    cts.number_format = money_fmt
    for ci in range(2, 11):
        ce = ws.cell(tot_row, ci)
        ce.font = font_total
        ce.fill = fill_total
        ce.border = hdr_border

    words_row = tot_row + 1
    ws.row_dimensions[words_row].height = 20
    ws.merge_cells(start_row=words_row, start_column=2, end_row=words_row, end_column=10)
    cw = ws.cell(words_row, 2, int_to_russian_words(int(round(result.total_cost_sum))))
    cw.font = font_words
    cw.alignment = align_left

    sig_row = words_row + 2
    ws.cell(sig_row, 3, "Директор:").font = font_cell
    ws.cell(sig_row, 5, "Получатель:").font = font_cell
    ws.cell(sig_row + 2, 3, "Поставщик:").font = font_cell
    stamp_now = format_local_dt(now_local(), "%H:%M:%S")
    ws.cell(sig_row + 4, 3, f"Дата: {result.report_date} {stamp_now}").font = font_cell

    # Sheet 2: Individual sticker log
    ws2 = wb.create_sheet(title="Cheklar tafsiloti")
    for col_l, w in {
        "A": 5,
        "B": 13,
        "C": 8,
        "D": 10,
        "E": 24,
        "F": 13,
        "G": 15,
        "H": 16,
    }.items():
        ws2.column_dimensions[col_l].width = w

    ws2.merge_cells("A1:H1")
    ws2["A1"] = f"NORIN TAROZI CHEKLARI TAFSILOTI — {result.report_date}"
    ws2["A1"].font = Font(name="Calibri", size=13, bold=True, color="064E28")
    ws2.row_dimensions[1].height = 24

    hdr_fill2 = PatternFill("solid", fgColor="FEF3C7")
    for idx_h, title in enumerate(
        ["№", "Sana", "PLU", "Artikul", "Mahsulot", "Og'irligi (kg)", "Kelish tani", "Kelish summasi"],
        start=1,
    ):
        ce = ws2.cell(3, idx_h, title)
        ce.font = font_hdr
        ce.fill = hdr_fill2
        ce.border = hdr_border
        ce.alignment = align_center

    cat = load_yespos_norin_catalog()
    r2 = 4
    for idx_s, st in enumerate(result.stickers, start=1):
        meta = cat[st.kind]
        unit_cost = result.ot_cost_per_kg if st.kind == "ot" else result.mol_cost_per_kg
        line_cost = round(st.weight_kg * unit_cost, 2)
        ws2.row_dimensions[r2].height = 19
        ws2.cell(r2, 1, idx_s).alignment = align_center
        ws2.cell(r2, 2, st.sticker_date).alignment = align_center
        ws2.cell(r2, 3, st.plu).alignment = align_center
        ws2.cell(r2, 4, meta["sku"]).alignment = align_center
        ws2.cell(r2, 5, meta["name"]).alignment = align_left
        cw2 = ws2.cell(r2, 6, st.weight_kg)
        cw2.alignment = align_right
        cw2.number_format = qty_fmt
        cu2 = ws2.cell(r2, 7, unit_cost)
        cu2.alignment = align_right
        cu2.number_format = money_fmt
        cs2 = ws2.cell(r2, 8, line_cost)
        cs2.alignment = align_right
        cs2.number_format = money_fmt
        for ci in range(1, 9):
            ce = ws2.cell(r2, ci)
            ce.font = font_sku if ci in (3, 4) else font_cell
            ce.border = grid_border
        r2 += 1

    ws2.merge_cells(start_row=r2, start_column=1, end_row=r2, end_column=5)
    ws2.cell(r2, 1, "Jami:").alignment = align_right
    ctw2 = ws2.cell(r2, 6, result.total_kg)
    ctw2.alignment = align_right
    ctw2.number_format = qty_fmt
    cts2 = ws2.cell(r2, 8, result.total_cost_sum)
    cts2.alignment = align_right
    cts2.number_format = money_fmt
    for ci in range(1, 9):
        ce = ws2.cell(r2, ci)
        ce.font = font_total
        ce.fill = fill_total
        ce.border = hdr_border

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
