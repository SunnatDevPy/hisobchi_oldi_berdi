"""Butcher (QASSOB) spreadsheet photo OCR -> YesPOS Artikul mapper + Excel & written report builder.

Maps raw meat rows strictly to YesPOS categories ``Xom mol go'sht`` and ``Xom qo'y go'sht``,
consolidates split cuts that share the same YesPOS SKU and purchase unit cost (e.g.
``atxot qiymaga`` + ``qo'l kachalka`` + ``son kachalka`` -> ``10560 Mol qiyma shapo kachalka``),
verifies table arithmetic (kg * narxi == jami and subtotals), and outputs both:
1. Formatted Uzbek written summary with 5-digit YesPOS Artikullar
2. YesPOS-compatible ``Заказ на покупку`` ``.xlsx`` workbook (+ grouped breakdown sheet).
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

from config import BASE_DIR
from database.crud import format_local_dt, now_local
from services.gemini_ai import (
    _call_gemini,
    _log_ai_usage_safe,
    compress_image_for_ocr,
    format_uzs,
)

logger = logging.getLogger("hisobot_bot.qassob")

ALLOWED_MEAT_CATEGORIES = {"Xom mol go'sht", "Xom qo'y go'sht"}
CAT_MOL = "Xom mol go'sht"
CAT_QOY = "Xom qo'y go'sht"

QASSOB_TABLE_SCHEMA: Dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "is_butcher_table": {"type": "BOOLEAN"},
        "report_date": {"type": "STRING", "nullable": True},
        "mol_total_kg": {"type": "NUMBER", "nullable": True},
        "mol_total_sum": {"type": "NUMBER", "nullable": True},
        "qoy_total_kg": {"type": "NUMBER", "nullable": True},
        "qoy_total_sum": {"type": "NUMBER", "nullable": True},
        "grand_total_sum": {"type": "NUMBER", "nullable": True},
        "rows": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "animal": {"type": "STRING", "enum": ["mol", "qoy"]},
                    "section": {
                        "type": "STRING",
                        "enum": ["qovurga", "qol", "son", "qoy"],
                    },
                    "raw_name": {"type": "STRING"},
                    "qty_kg": {"type": "NUMBER"},
                    "unit_cost": {"type": "NUMBER"},
                    "line_total": {"type": "NUMBER"},
                },
                "required": [
                    "animal",
                    "section",
                    "raw_name",
                    "qty_kg",
                    "unit_cost",
                    "line_total",
                ],
            },
        },
    },
    "required": ["is_butcher_table", "rows"],
}

QASSOB_OCR_PROMPT = """Sen qassobxona (QASSOB) kunlik go'sht kirim jadvali rasmini o'qiydigan yuqori aniqlikdagi AI hisobchisan.

Rasm odatda Excel jadvali ko'rinishida bo'lib, ikkita asosiy qismdan iborat:
1) Chap tomonda: "Mol" jadvali. Unda 3 ta bo'lim bor:
   - "qo'vurg'a" (chap yuqori: to'sh, yog', kareyka laxm, kareyka suyakli, sarpanja laxm, sarpanja suyakli, atxot qiymaga, yog'siz qiyma, ragu, oq to'sh)
   - "qo'l" (chap pastki: laxm, kachalka, matalshka, suyak ilik, suyak)
   - "son" (o'rta ustun: biqin suyakli, shapo, kontir file, bon file, ichki son, tashqi son, kors, yablochka, kachalka, atxot qiyma, yog'li qiyma, matalishka, suyak ilik, suyak, dum, jigar)
   Pastida: "jami kg" va Mol bo'yicha umumiy summa (qizil yozuvda).
2) O'ng tomonda: "Qo'y" jadvali (dumba, qo'l, son, biqin, bo'yin, kareyka, lenta, to'sh, tarash, jigar, charvi, abreska).
   Pastida: "jami kg", Qo'y umumiy summasi va eng pastda "Mol+Qo'y" umumiy summasi.

MUHIM QOIDALAR:
- Agar rasm go'sht/qassob kirim jadvali yoki ro'yxati bo'lmasa, `is_butcher_table = false` va `rows = []` qaytar.
- FAQAT `kg` ustunida 0 dan katta vazn yozilgan qatorlarni `rows` ichiga ol! Bo'sh (`jami = 0`) qatorlarni OLMA.
- Vergul bilan yozilgan o'nlik sonlarni aniq o'qi: masalan `25,8` -> `25.8`, `0,8` -> `0.8`, `15,3` -> `15.3`, `25,0` -> `25.0`.
- Har bir qator uchun `qty_kg * unit_cost == line_total` ekanini rasmdagi `jami` ustuni bilan tekshirib, raqamni adashtirma (masalan 3 va 8, 5 va 6, 1 va 7 ni `jami` ustuni orqali tekshir!).
- Sanani `YYYY-MM-DD` formatida qaytar (masalan rasmda `06.12.2026` bo'lsa -> `"2026-12-06"`).
- `animal`: Mol qismidagilar uchun `"mol"`, Qo'y qismidagilar uchun `"qoy"`.
- `section`: Mol ichida `"qovurga"`, `"qol"` yoki `"son"`; Qo'y ichida `"qoy"`."""


# Built-in fallback YesPOS catalog strictly from "Xom mol go'sht" & "Xom qo'y go'sht".
# Live cache (data/yespos_catalog_cache.json) overrides name & sale_price whenever present.
DEFAULT_YESPOS_RAW_MEAT: Dict[str, Tuple[str, str, float]] = {
    # sku: (official_name, category_name, default_sale_price)
    "10562": ("Mol qo'l lahm", CAT_MOL, 188_000.0),
    "10535": ("Mol ragu", CAT_MOL, 20_000.0),
    "10533": ("Sarpanja suyakli", CAT_MOL, 155_000.0),
    "10998": ("Sarpanja laxm", CAT_MOL, 188_000.0),
    "10671": ("Mol jigar", CAT_MOL, 100_000.0),
    "10664": ("Mol dum", CAT_MOL, 160_000.0),
    "10522": ("Mol yablochka", CAT_MOL, 188_000.0),
    "10520": ("Kors", CAT_MOL, 188_000.0),
    "10523": ("Tashqi son", CAT_MOL, 188_000.0),
    "10521": ("Ichki son", CAT_MOL, 188_000.0),
    "10184": ("Suyak ilik / trubka", CAT_MOL, 35_000.0),
    "10536": ("Mol chashka / matalashka", CAT_MOL, 100_000.0),
    "10560": ("Mol qiyma shapo kachalka", CAT_MOL, 165_000.0),
    "11509": ("Mol Shponder / Qovurg'a to'sh", CAT_MOL, 125_000.0),
    "12825": ("Oq to'sh", CAT_MOL, 40_000.0),
    "10537": ("Mol yog'i", CAT_MOL, 25_000.0),
    "12536": ("Mol oq yog'i", CAT_MOL, 10_000.0),
    "10310": ("Bon File", CAT_MOL, 280_000.0),
    "12774": ("Kontir file", CAT_MOL, 280_000.0),
    "12773": ("Bonfile suyakli", CAT_MOL, 155_000.0),
    "13132": ("Biqin kareyka", CAT_MOL, 155_000.0),
    "10307": ("Mol til butun", CAT_MOL, 90_000.0),
    "11469": ("Mol oyoq", CAT_MOL, 100_000.0),
    "10840": ("Mol xom sur go'sht", CAT_MOL, 185_000.0),
    "12761": ("Trubka", CAT_MOL, 45_000.0),
    # Xom qo'y go'sht
    "10532": ("Qo'y jigar kg", CAT_QOY, 140_000.0),
    "10182": ("Qo'y lenta", CAT_QOY, 165_000.0),
    "10169": ("Qo'y kareyka 1-kg", CAT_QOY, 185_000.0),
    "10285": ("Qo'y bo'yin sarpanja kg", CAT_QOY, 185_000.0),
    "10271": ("Qo'y biqin 1kg", CAT_QOY, 185_000.0),
    "10183": ("Qo'y son", CAT_QOY, 185_000.0),
    "10168": ("Qo'y qo'l kg", CAT_QOY, 185_000.0),
    "10170": ("Qo'y dumba kg", CAT_QOY, 140_000.0),
    "10551": ("Qo'y charvi kg", CAT_QOY, 60_000.0),
    "11034": ("Qo'y to'sh laxm", CAT_QOY, 120_000.0),
    "10579": ("Qo'y xom sur to'sh", CAT_QOY, 185_000.0),
    "12426": ("Oq yo'g' kg", CAT_QOY, 50_000.0),
}

# Preferred display order matching the store's YesPOS Заказ на покупку template
PREFERRED_SKU_ORDER: List[str] = [
    "11509",
    "10562",
    "10535",
    "10533",
    "10532",
    "10182",
    "10169",
    "10285",
    "10271",
    "10183",
    "10168",
    "10170",
    "10551",
    "11034",
    "10671",
    "10664",
    "10522",
    "10520",
    "10523",
    "10521",
    "10184",
    "10536",
    "10560",
    "10998",
]


@dataclass
class RawButcherRow:
    animal: str  # 'mol' | 'qoy'
    section: str  # 'qovurga' | 'qol' | 'son' | 'qoy'
    raw_name: str
    qty_kg: float
    unit_cost: float
    line_total: float


@dataclass
class MappedQassobItem:
    sku: str
    name: str
    category_name: str
    unit: str
    qty_kg: float
    unit_cost: float
    cost_sum: float
    sale_price: float
    sale_sum: float
    sources: List[str] = field(default_factory=list)


@dataclass
class QassobPrixodResult:
    report_date: str  # YYYY-MM-DD
    items: List[MappedQassobItem]
    raw_rows: List[RawButcherRow]
    total_kg: float
    total_cost_sum: float
    total_sale_sum: float
    mol_kg: float
    mol_cost_sum: float
    qoy_kg: float
    qoy_cost_sum: float
    expected_mol_kg: Optional[float] = None
    expected_mol_sum: Optional[float] = None
    expected_qoy_kg: Optional[float] = None
    expected_qoy_sum: Optional[float] = None
    expected_grand_sum: Optional[float] = None
    warnings: List[str] = field(default_factory=list)

    @property
    def is_math_exact(self) -> bool:
        return len(self.warnings) == 0


def _norm_key(text: str) -> str:
    s = (text or "").strip().lower()
    for ch in ("‘", "’", "`", "ʼ", "ʻ", "'", '"'):
        s = s.replace(ch, "'")
    s = s.replace("o'", "o").replace("g'", "g")
    s = re.sub(r"[^a-z0-9а-яё]+", " ", s)
    return " ".join(s.split())


def load_yespos_raw_meat_catalog(cache_path=None) -> Dict[str, Tuple[str, str, float]]:
    """Load ``sku -> (name, category_name, sale_price)`` strictly for Xom mol/qo'y go'sht."""
    catalog = dict(DEFAULT_YESPOS_RAW_MEAT)
    path = cache_path or (BASE_DIR / "data" / "yespos_catalog_cache.json")
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            for p in data.get("products", []):
                cat = str(p.get("category_name") or "").strip()
                sku = str(p.get("sku") or "").strip()
                name = str(p.get("name") or "").strip()
                if cat in ALLOWED_MEAT_CATEGORIES and sku and name:
                    price = float(p.get("price") or 0.0)
                    if price <= 0 and sku in catalog:
                        price = catalog[sku][2]
                    catalog[sku] = (name, cat, price)
    except Exception as exc:
        logger.debug("YesPOS raw meat cache read fallback: %s", exc)
    return catalog


def resolve_meat_sku(
    animal: str,
    section: str,
    raw_name: str,
    unit_cost: float,
    catalog: Dict[str, Tuple[str, str, float]],
) -> Tuple[str, str, str, float]:
    """Deterministically resolve a butcher spreadsheet row to (sku, name, category, sale_price)."""
    nk = _norm_key(raw_name)
    anim = "qoy" if (animal or "").lower().startswith("q") or "qoy" in nk else "mol"
    sec = _norm_key(section)

    sku: Optional[str] = None
    if anim == "qoy":
        if "dumba" in nk:
            sku = "10170"
        elif "qol" in nk:
            sku = "10168"
        elif "son" in nk:
            sku = "10183"
        elif "biqin" in nk:
            sku = "10271"
        elif "boyin" in nk or "sarpanja" in nk:
            sku = "10285"
        elif "kareyka" in nk:
            sku = "10169"
        elif "lenta" in nk:
            sku = "10182"
        elif "jigar" in nk:
            sku = "10532"
        elif "charvi" in nk:
            sku = "10551"
        elif "sur" in nk and "tosh" in nk:
            sku = "10579"
        elif "tosh" in nk:
            sku = "11034"
        elif "oq yog" in nk or "yog" in nk:
            sku = "12426"
    else:
        if "sarpanja" in nk and ("laxm" in nk or "lahm" in nk):
            sku = "10998"
        elif "sarpanja" in nk and "suyak" in nk:
            sku = "10533"
        elif "oq tosh" in nk:
            sku = "12825"
        elif "tosh" in nk or "shponder" in nk:
            sku = "11509"
        elif "oq yog" in nk:
            sku = "12536"
        elif nk in ("yog", "mol yogi", "yogi"):
            sku = "10537"
        elif "ragu" in nk:
            sku = "10535"
        elif "kontir" in nk or "kontr" in nk:
            sku = "12774"
        elif "bon" in nk and "suyak" in nk:
            sku = "12773"
        elif "bon" in nk and "file" in nk:
            sku = "10310"
        elif "ichki" in nk and "son" in nk:
            sku = "10521"
        elif "tashqi" in nk and "son" in nk:
            sku = "10523"
        elif "kors" in nk:
            sku = "10520"
        elif "yabloch" in nk:
            sku = "10522"
        elif "matal" in nk or "chashka" in nk:
            sku = "10536"
        elif "suyak ilik" in nk or "ilik" in nk:
            sku = "10184"
        elif "trubka" in nk:
            sku = "12761" if "12761" in catalog and "ilik" not in nk else "10184"
        elif "dum" in nk and "dumba" not in nk:
            sku = "10664"
        elif "jigar" in nk:
            sku = "10671"
        elif "biqin" in nk or ("kareyka" in nk and "suyak" in nk):
            sku = "13132"
        elif "til" in nk:
            sku = "10307"
        elif "oyoq" in nk:
            sku = "11469"
        elif "sur" in nk:
            sku = "10840"
        elif any(k in nk for k in ("kachalka", "atxot", "qiyma", "shapo")):
            sku = "10560"
        elif ("laxm" in nk or "lahm" in nk) and ("qol" in sec or "qol" in nk or sec == ""):
            sku = "10562"

    target_cat = CAT_QOY if anim == "qoy" else CAT_MOL

    if sku and sku in catalog:
        name, cat, sale_price = catalog[sku]
        if sale_price <= 0:
            sale_price = unit_cost + 5_000.0 if unit_cost > 20_000 else unit_cost
        return sku, name, cat, sale_price

    # Dynamic fallback strictly inside target_cat ("Xom mol go'sht" or "Xom qo'y go'sht")
    best_sku = ""
    best_score = 0
    tokens = set(nk.split())
    for c_sku, (c_name, c_cat, c_price) in catalog.items():
        if c_cat != target_cat:
            continue
        c_tokens = set(_norm_key(c_name).split())
        overlap = len(tokens & c_tokens)
        if overlap > best_score:
            best_score = overlap
            best_sku = c_sku

    if best_sku and best_score > 0:
        name, cat, sale_price = catalog[best_sku]
        return best_sku, name, cat, (sale_price if sale_price > 0 else unit_cost + 5_000.0)

    prefix = "Qo'y" if anim == "qoy" else "Mol"
    clean_title = raw_name.strip()
    if not clean_title.lower().startswith(("mol", "qo'y", "qoy")):
        clean_title = f"{prefix} {clean_title}"
    fallback_sale = unit_cost + 5_000.0 if unit_cost > 20_000 else unit_cost
    return "—", clean_title, target_cat, fallback_sale


def _normalize_date_str(raw_date: Optional[str]) -> str:
    if raw_date:
        s = raw_date.strip()
        m_iso = re.search(r"(\d{4})[-./](\d{2})[-./](\d{2})", s)
        if m_iso:
            return f"{m_iso.group(1)}-{m_iso.group(2)}-{m_iso.group(3)}"
        m_dmy = re.search(r"(\d{2})[-./](\d{2})[-./](\d{4})", s)
        if m_dmy:
            return f"{m_dmy.group(3)}-{m_dmy.group(2)}-{m_dmy.group(1)}"
    return now_local().strftime("%Y-%m-%d")


_SEC_LABELS = {
    "qovurga": "qo'vurg'a",
    "qol": "qo'l",
    "son": "son",
    "qoy": "qo'y",
}


def build_qassob_result_from_payload(
    payload: Dict[str, Any],
    catalog: Optional[Dict[str, Tuple[str, str, float]]] = None,
) -> QassobPrixodResult:
    """Validate OCR payload, cross-check table math, map to YesPOS SKUs, and merge split cuts."""
    cat_map = catalog if catalog is not None else load_yespos_raw_meat_catalog()
    report_date = _normalize_date_str(payload.get("report_date"))
    warnings: List[str] = []
    raw_rows: List[RawButcherRow] = []

    for r in payload.get("rows") or []:
        try:
            qty = round(float(r.get("qty_kg") or 0), 3)
            unit_cost = round(float(r.get("unit_cost") or 0), 2)
            line_total = round(float(r.get("line_total") or 0), 2)
        except (TypeError, ValueError):
            continue
        if qty <= 0 and line_total <= 0:
            continue

        raw_name = str(r.get("raw_name") or "").strip()
        if not raw_name:
            continue
        animal = str(r.get("animal") or "mol").strip().lower()
        section = str(r.get("section") or ("qoy" if animal == "qoy" else "son")).strip().lower()

        # Cross-verify qty * unit_cost vs line_total
        if unit_cost > 0 and line_total > 0:
            calc_total = round(qty * unit_cost, 2)
            if abs(calc_total - line_total) > 1.0:
                implied_qty = round(line_total / unit_cost, 3)
                # If line_total / unit_cost gives a clean 1-decimal weight (e.g. 15.3 instead of misread 15.8)
                if abs(round(implied_qty, 1) - implied_qty) < 1e-6 and implied_qty > 0:
                    warnings.append(
                        f"«{raw_name}»: vazn {qty:g} kg o'rniga jami ({format_uzs(line_total)}) asosida {implied_qty:g} kg olindi"
                    )
                    qty = round(implied_qty, 3)
                else:
                    warnings.append(
                        f"«{raw_name}»: {qty:g} × {format_uzs(unit_cost)} = {format_uzs(calc_total)} (rasmda {format_uzs(line_total)})"
                    )
                    line_total = calc_total
        elif unit_cost > 0 and qty > 0 and line_total <= 0:
            line_total = round(qty * unit_cost, 2)

        raw_rows.append(
            RawButcherRow(
                animal="qoy" if animal.startswith("q") else "mol",
                section=section,
                raw_name=raw_name,
                qty_kg=qty,
                unit_cost=unit_cost,
                line_total=line_total,
            )
        )

    # Group by (sku, name, category_name, round(unit_cost)) so split cuts with equal purchase cost merge cleanly
    grouped: Dict[Tuple[str, str, str, int], MappedQassobItem] = {}
    for row in raw_rows:
        sku, name, cat_name, sale_price = resolve_meat_sku(
            row.animal, row.section, row.raw_name, row.unit_cost, cat_map
        )
        key = (sku, name, cat_name, int(round(row.unit_cost)))
        sec_lbl = _SEC_LABELS.get(row.section, row.section)
        src_desc = f"{sec_lbl} {row.raw_name}: {row.qty_kg:g} kg"
        if key not in grouped:
            grouped[key] = MappedQassobItem(
                sku=sku,
                name=name,
                category_name=cat_name,
                unit="кг",
                qty_kg=row.qty_kg,
                unit_cost=row.unit_cost,
                cost_sum=round(row.qty_kg * row.unit_cost, 2),
                sale_price=sale_price,
                sale_sum=round(row.qty_kg * sale_price, 2),
                sources=[src_desc],
            )
        else:
            existing = grouped[key]
            existing.qty_kg = round(existing.qty_kg + row.qty_kg, 3)
            existing.cost_sum = round(existing.qty_kg * existing.unit_cost, 2)
            existing.sale_sum = round(existing.qty_kg * existing.sale_price, 2)
            existing.sources.append(src_desc)

    order_index = {sku: idx for idx, sku in enumerate(PREFERRED_SKU_ORDER)}
    items = sorted(
        grouped.values(),
        key=lambda it: (order_index.get(it.sku, 999), it.category_name, it.name),
    )

    mol_kg = round(sum(r.qty_kg for r in raw_rows if r.animal == "mol"), 3)
    mol_sum = round(sum(r.line_total for r in raw_rows if r.animal == "mol"), 2)
    qoy_kg = round(sum(r.qty_kg for r in raw_rows if r.animal == "qoy"), 3)
    qoy_sum = round(sum(r.line_total for r in raw_rows if r.animal == "qoy"), 2)
    total_kg = round(sum(it.qty_kg for it in items), 3)
    total_cost_sum = round(sum(it.cost_sum for it in items), 2)
    total_sale_sum = round(sum(it.sale_sum for it in items), 2)

    def _opt_num(k: str) -> Optional[float]:
        v = payload.get(k)
        try:
            f = float(v)
            return f if f > 0 else None
        except (TypeError, ValueError):
            return None

    exp_mol_kg = _opt_num("mol_total_kg")
    exp_mol_sum = _opt_num("mol_total_sum")
    exp_qoy_kg = _opt_num("qoy_total_kg")
    exp_qoy_sum = _opt_num("qoy_total_sum")
    exp_grand_sum = _opt_num("grand_total_sum")

    if exp_mol_kg is not None and abs(mol_kg - exp_mol_kg) > 0.05:
        warnings.append(f"Mol vazni: qatorlar yig'indisi {mol_kg:g} kg ≠ jadvalda {exp_mol_kg:g} kg")
    if exp_mol_sum is not None and abs(mol_sum - exp_mol_sum) > 10:
        warnings.append(
            f"Mol summasi: qatorlar {format_uzs(mol_sum)} ≠ jadvalda {format_uzs(exp_mol_sum)}"
        )
    if exp_qoy_kg is not None and abs(qoy_kg - exp_qoy_kg) > 0.05:
        warnings.append(f"Qo'y vazni: qatorlar yig'indisi {qoy_kg:g} kg ≠ jadvalda {exp_qoy_kg:g} kg")
    if exp_qoy_sum is not None and abs(qoy_sum - exp_qoy_sum) > 10:
        warnings.append(
            f"Qo'y summasi: qatorlar {format_uzs(qoy_sum)} ≠ jadvalda {format_uzs(exp_qoy_sum)}"
        )
    if exp_grand_sum is not None and abs(total_cost_sum - exp_grand_sum) > 10:
        warnings.append(
            f"Umumiy summa: hisoblangan {format_uzs(total_cost_sum)} ≠ jadvalda {format_uzs(exp_grand_sum)}"
        )

    return QassobPrixodResult(
        report_date=report_date,
        items=items,
        raw_rows=raw_rows,
        total_kg=total_kg,
        total_cost_sum=total_cost_sum,
        total_sale_sum=total_sale_sum,
        mol_kg=mol_kg,
        mol_cost_sum=mol_sum,
        qoy_kg=qoy_kg,
        qoy_cost_sum=qoy_sum,
        expected_mol_kg=exp_mol_kg,
        expected_mol_sum=exp_mol_sum,
        expected_qoy_kg=exp_qoy_kg,
        expected_qoy_sum=exp_qoy_sum,
        expected_grand_sum=exp_grand_sum,
        warnings=warnings,
    )


async def extract_qassob_prixod_from_image(
    image_bytes: bytes,
) -> Tuple[bool, Optional[QassobPrixodResult]]:
    """Run Gemini Vision OCR on a butcher spreadsheet photo and return ``(is_table, result)``."""
    compressed, mime = compress_image_for_ocr(image_bytes, max_side=1800, quality=90)
    b64 = base64.b64encode(compressed).decode("ascii")
    parts = [
        {"inline_data": {"mime_type": mime, "data": b64}},
        {"text": QASSOB_OCR_PROMPT},
    ]
    data, usage, used_model = await _call_gemini(
        parts, response_schema=QASSOB_TABLE_SCHEMA, max_output_tokens=4096
    )
    await _log_ai_usage_safe("qassob_ocr", used_model, usage)

    if not data or not data.get("is_butcher_table"):
        return False, None

    result = build_qassob_result_from_payload(data)
    if not result.items:
        return False, None
    return True, result


def _fmt_kg(val: float) -> str:
    if abs(val - round(val)) < 1e-6:
        return f"{int(round(val))}"
    return f"{val:.2f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------------------
# Russian number-in-words for 1-to-1 YesPOS "Заказ на покупку" row
# ---------------------------------------------------------------------------

_RU_ONES_M = (
    "",
    "Один",
    "Два",
    "Три",
    "Четыре",
    "Пять",
    "Шесть",
    "Семь",
    "Восемь",
    "Девять",
)
_RU_ONES_F = (
    "",
    "Одна",
    "Две",
    "Три",
    "Четыре",
    "Пять",
    "Шесть",
    "Семь",
    "Восемь",
    "Девять",
)
_RU_TEENS = (
    "Десять",
    "Одиннадцать",
    "Двенадцать",
    "Тринадцать",
    "Четырнадцать",
    "Пятнадцать",
    "Шестнадцать",
    "Семнадцать",
    "Восемнадцать",
    "Девятнадцать",
)
_RU_TENS = (
    "",
    "",
    "Двадцать",
    "Тридцать",
    "Сорок",
    "Пятьдесят",
    "Шестьдесят",
    "Семьдесят",
    "Восемьдесят",
    "Девяносто",
)
_RU_HUNDREDS = (
    "",
    "Сто",
    "Двести",
    "Триста",
    "Четыреста",
    "Пятьсот",
    "Шестьсот",
    "Семьсот",
    "Восемьсот",
    "Девятьсот",
)


def _ru_plural(n: int, forms: Tuple[str, str, str]) -> str:
    n100 = n % 100
    n10 = n % 10
    if 11 <= n100 <= 19:
        return forms[2]
    if n10 == 1:
        return forms[0]
    if 2 <= n10 <= 4:
        return forms[1]
    return forms[2]


def int_to_russian_words(num: int) -> str:
    """Convert non-negative integer into Title-Cased Russian words matching YesPOS format."""
    n = int(round(abs(num)))
    if n == 0:
        return "Ноль"

    scales = [
        (1_000_000_000, ("Миллиард", "Миллиарда", "Миллиардов"), False),
        (1_000_000, ("Миллион", "Миллиона", "Миллионов"), False),
        (1_000, ("Тысяча", "Тысячи", "Тысяч"), True),
        (1, ("", "", ""), False),
    ]
    words: List[str] = []
    rem = n
    for div, forms, fem in scales:
        chunk = rem // div
        rem %= div
        if chunk == 0:
            continue
        h = chunk // 100
        t = (chunk % 100) // 10
        o = chunk % 10
        if h:
            words.append(_RU_HUNDREDS[h])
        if t == 1:
            words.append(_RU_TEENS[o])
        else:
            if t > 1:
                words.append(_RU_TENS[t])
            if o:
                words.append((_RU_ONES_F if fem else _RU_ONES_M)[o])
        if forms[0]:
            words.append(_ru_plural(chunk, forms))
    return " ".join(w for w in words if w)


# ---------------------------------------------------------------------------
# Written Report Formatter (Telegram HTML + Plain Copyable Text)
# ---------------------------------------------------------------------------


def format_qassob_written_report(result: QassobPrixodResult, html_mode: bool = True) -> str:
    """Render structured written list with 5-digit YesPOS Artikullar grouped by Xom mol / Xom qo'y."""
    d_parts = result.report_date.split("-")
    d_uz = (
        f"{d_parts[2]}.{d_parts[1]}.{d_parts[0]}"
        if len(d_parts) == 3
        else result.report_date
    )

    mol_items = [it for it in result.items if it.category_name == CAT_MOL]
    qoy_items = [it for it in result.items if it.category_name == CAT_QOY]
    margin = result.total_sale_sum - result.total_cost_sum

    if not html_mode:
        lines = [
            f"🥩 QASSOB PRIXOD — {d_uz}",
            f"Поставщик: QASSOB | Получатель: IFTIQOR 80",
            "",
        ]
        if mol_items:
            lines.append(
                f"🐂 Xom mol go'sht ({_fmt_kg(result.mol_kg)} kg • {format_uzs(result.mol_cost_sum)} so'm):"
            )
            for idx, it in enumerate(mol_items, 1):
                lines.append(
                    f"{idx}. [{it.sku}] {it.name} — {_fmt_kg(it.qty_kg)} kg × {format_uzs(it.unit_cost)} = {format_uzs(it.cost_sum)} (sotuv: {format_uzs(it.sale_price)})"
                )
            lines.append("")
        if qoy_items:
            lines.append(
                f"🐏 Xom qo'y go'sht ({_fmt_kg(result.qoy_kg)} kg • {format_uzs(result.qoy_cost_sum)} so'm):"
            )
            for idx, it in enumerate(qoy_items, 1):
                lines.append(
                    f"{idx}. [{it.sku}] {it.name} — {_fmt_kg(it.qty_kg)} kg × {format_uzs(it.unit_cost)} = {format_uzs(it.cost_sum)} (sotuv: {format_uzs(it.sale_price)})"
                )
            lines.append("")
        lines.append(
            f"JAMI: {len(result.items)} pozitsiya | {_fmt_kg(result.total_kg)} kg"
        )
        lines.append(f"Tannarx (Стоимость): {format_uzs(result.total_cost_sum)} so'm")
        lines.append(
            f"Sotuv (Цена): {format_uzs(result.total_sale_sum)} so'm (+{format_uzs(margin)})"
        )
        return "\n".join(lines)

    out: List[str] = [
        f"🥩 <b>QASSOB PRIXOD — {html.escape(d_uz)}</b>",
        "🏢 Поставщик: <b>QASSOB</b>  •  Получатель: <b>IFTIQOR 80</b>",
    ]
    if result.is_math_exact:
        out.append("✅ <i>Jadval matematikasi 100% tekshirildi va mos keldi</i>")
    else:
        out.append("⚠️ <i>Ba'zi satrlarda tafovut aniqlandi (pastda ko'rsatilgan)</i>")

    def _render_group(title_emoji: str, title: str, grp: Sequence[MappedQassobItem], kg_tot: float, sum_tot: float) -> None:
        if not grp:
            return
        out.append("")
        out.append(
            f"{title_emoji} <b>{html.escape(title)}</b> "
            f"(<b>{_fmt_kg(kg_tot)} kg</b> • <b>{format_uzs(sum_tot)}</b> so'm):"
        )
        block_lines: List[str] = []
        for it in grp:
            merged_hint = f"  [{len(it.sources)} joydan]" if len(it.sources) > 1 else ""
            block_lines.append(
                f"{it.sku:<5} | {it.name} — {_fmt_kg(it.qty_kg)} kg × {format_uzs(it.unit_cost)} = {format_uzs(it.cost_sum)}{merged_hint}"
            )
        out.append(f"<pre>{html.escape(chr(10).join(block_lines))}</pre>")

    _render_group("🐂", CAT_MOL, mol_items, result.mol_kg, result.mol_cost_sum)
    _render_group("🐏", CAT_QOY, qoy_items, result.qoy_kg, result.qoy_cost_sum)

    out.append("")
    out.append(
        f"📦 Pozitsiyalar: <b>{len(result.items)} ta</b>  •  Jami vazn: <b>{_fmt_kg(result.total_kg)} kg</b>\n"
        f"💰 Tannarx (Стоимость): <b>{format_uzs(result.total_cost_sum)} so'm</b>\n"
        f"🏷 Sotuvda (Цена): <b>{format_uzs(result.total_sale_sum)} so'm</b> "
        f"(<i>ustama: +{format_uzs(margin)} so'm</i>)"
    )

    if result.warnings:
        out.append("")
        out.append("⚠️ <b>Tekshiruv eslatmalari:</b>")
        for w in result.warnings[:6]:
            out.append(f"• {html.escape(w)}")

    return "\n".join(out)


# ---------------------------------------------------------------------------
# Excel (.xlsx) Generator — 1-to-1 YesPOS "Заказ на покупку" + Breakdown Sheet
# ---------------------------------------------------------------------------


def build_qassob_prixod_excel(
    result: QassobPrixodResult,
    order_number: Optional[str] = None,
    recipient: str = "IFTIQOR 80",
    supplier: str = "QASSOB",
) -> bytes:
    """Build polished .xlsx matching YesPOS ``Заказ на покупку`` + category breakdown sheet."""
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
    fill_zebra = PatternFill("solid", fgColor="F9FAFB")

    align_center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    align_left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    align_right = Alignment(horizontal="right", vertical="center")

    col_widths = {
        "A": 3,
        "B": 6,
        "C": 11,
        "D": 32,
        "E": 9,
        "F": 10,
        "G": 16,
        "H": 16,
        "I": 14,
        "J": 16,
    }
    for col_letter, width in col_widths.items():
        ws.column_dimensions[col_letter].width = width

    title_str = (
        f"Заказ на покупку № {order_number}"
        if order_number
        else f"Заказ на покупку ({result.report_date})"
    )
    ws.merge_cells("B2:J2")
    ws["B2"] = title_str
    ws["B2"].font = font_title
    ws["B2"].alignment = align_center
    ws.row_dimensions[2].height = 24

    ws.merge_cells("B4:D4")
    ws["B4"] = f"Получатель: {recipient}"
    ws["B4"].font = font_meta
    ws["B4"].alignment = align_left

    ws.merge_cells("G4:J4")
    ws["G4"] = f"Поставщик: {supplier}"
    ws["G4"].font = font_meta
    ws["G4"].alignment = align_left

    ws.merge_cells("B5:D5")
    ws["B5"] = "Адрес: "
    ws["B5"].font = font_cell
    ws.merge_cells("G5:J5")
    ws["G5"] = "Адрес: "
    ws["G5"].font = font_cell

    ws.merge_cells("B6:D6")
    ws["B6"] = "Телефон: "
    ws["B6"].font = font_cell
    ws.merge_cells("G6:J6")
    ws["G6"] = "Телефон: "
    ws["G6"].font = font_cell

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
        cell = ws[f"{col_l}8"]
        cell.value = h_text
        cell.font = font_hdr
        cell.fill = fill_hdr
        cell.border = hdr_border
        cell.alignment = align_center

    money_fmt = "#,##0.00"
    qty_fmt = "0.###"

    row_idx = 9
    for idx, it in enumerate(result.items, start=1):
        ws.row_dimensions[row_idx].height = 19
        zebra = fill_zebra if idx % 2 == 0 else None

        c_num = ws.cell(row_idx, 2, idx)
        c_sku = ws.cell(row_idx, 3, it.sku)
        c_name = ws.cell(row_idx, 4, f"{it.name} ")
        c_unit = ws.cell(row_idx, 5, it.unit)
        c_qty = ws.cell(
            row_idx,
            6,
            int(round(it.qty_kg)) if abs(it.qty_kg - round(it.qty_kg)) < 1e-6 else it.qty_kg,
        )
        c_ucost = ws.cell(row_idx, 7, it.unit_cost)
        c_csum = ws.cell(row_idx, 8, it.cost_sum)
        c_sprice = ws.cell(row_idx, 9, it.sale_price)
        c_ssum = ws.cell(row_idx, 10, it.sale_sum)

        c_num.alignment = align_center
        c_sku.alignment = align_center
        c_name.alignment = align_left
        c_unit.alignment = align_center
        c_qty.alignment = align_right
        c_ucost.alignment = align_right
        c_csum.alignment = align_right
        c_sprice.alignment = align_right
        c_ssum.alignment = align_right

        c_qty.number_format = qty_fmt
        for mc in (c_ucost, c_csum, c_sprice, c_ssum):
            mc.number_format = money_fmt

        for col_i in range(2, 11):
            ce = ws.cell(row_idx, col_i)
            ce.font = font_sku if col_i == 3 else font_cell
            ce.border = grid_border
            if zebra is not None:
                ce.fill = zebra

        row_idx += 1

    # Итого row
    tot_row = row_idx
    ws.row_dimensions[tot_row].height = 21
    ws.merge_cells(start_row=tot_row, start_column=2, end_row=tot_row, end_column=5)
    ws.cell(tot_row, 2, "Итого:").alignment = align_right
    c_tqty = ws.cell(
        tot_row,
        6,
        int(round(result.total_kg))
        if abs(result.total_kg - round(result.total_kg)) < 1e-6
        else result.total_kg,
    )
    c_tqty.alignment = align_right
    c_tqty.number_format = qty_fmt

    c_tcost = ws.cell(tot_row, 8, result.total_cost_sum)
    c_tcost.alignment = align_right
    c_tcost.number_format = money_fmt

    c_tsale = ws.cell(tot_row, 10, result.total_sale_sum)
    c_tsale.alignment = align_right
    c_tsale.number_format = money_fmt

    for col_i in range(2, 11):
        ce = ws.cell(tot_row, col_i)
        ce.font = font_total
        ce.fill = fill_total
        ce.border = hdr_border

    # Russian sum-in-words row
    words_row = tot_row + 1
    ws.row_dimensions[words_row].height = 20
    ws.merge_cells(start_row=words_row, start_column=2, end_row=words_row, end_column=10)
    c_words = ws.cell(words_row, 2, int_to_russian_words(int(round(result.total_cost_sum))))
    c_words.font = font_words
    c_words.alignment = align_left

    # Signatures & Date footer
    sig_row = words_row + 2
    ws.cell(sig_row, 3, "Директор:").font = font_cell
    ws.cell(sig_row, 5, "Получатель:").font = font_cell
    ws.cell(sig_row + 2, 3, "МП:").font = font_cell
    ws.cell(sig_row + 4, 3, "Поставщик:").font = font_cell
    stamp_now = format_local_dt(now_local(), "%H:%M:%S")
    ws.cell(sig_row + 6, 3, f"Дата: {result.report_date} {stamp_now}").font = font_cell

    # -----------------------------------------------------------------------
    # Sheet 2: Kategoriya bo'yicha (Xom mol go'sht & Xom qo'y go'sht)
    # -----------------------------------------------------------------------
    ws2 = wb.create_sheet(title="Xom go'sht tafsiloti")
    ws2_widths = {
        "A": 5,
        "B": 11,
        "C": 30,
        "D": 22,
        "E": 11,
        "F": 15,
        "G": 16,
        "H": 15,
        "I": 16,
        "J": 34,
    }
    for col_l, w in ws2_widths.items():
        ws2.column_dimensions[col_l].width = w

    ws2.merge_cells("A1:J1")
    ws2["A1"] = f"QASSOB PRIXOD TAFSILOTI — {result.report_date}"
    ws2["A1"].font = Font(name="Calibri", size=13, bold=True, color="064E28")
    ws2["A1"].alignment = align_left
    ws2.row_dimensions[1].height = 24

    cat_hdr_fill = PatternFill("solid", fgColor="DCFCE7")
    ws2_headers = [
        "№",
        "Artikul",
        "Mahsulot nomi (YesPOS)",
        "Kategoriya",
        "Vazn (kg)",
        "Kirim narxi",
        "Kirim summasi",
        "Sotuv narxi",
        "Sotuv summasi",
        "Jadvaldagi manbasi",
    ]
    ws2.row_dimensions[3].height = 22
    for idx_h, h_title in enumerate(ws2_headers, start=1):
        ce = ws2.cell(3, idx_h, h_title)
        ce.font = font_hdr
        ce.fill = cat_hdr_fill
        ce.border = hdr_border
        ce.alignment = align_center

    r2 = 4
    for category_label in (CAT_MOL, CAT_QOY):
        grp_items = [it for it in result.items if it.category_name == category_label]
        if not grp_items:
            continue
        for idx_g, it in enumerate(grp_items, start=1):
            ws2.row_dimensions[r2].height = 19
            ws2.cell(r2, 1, idx_g).alignment = align_center
            c2_sku = ws2.cell(r2, 2, it.sku)
            c2_sku.alignment = align_center
            c2_sku.font = font_sku
            ws2.cell(r2, 3, it.name).alignment = align_left
            ws2.cell(r2, 4, it.category_name).alignment = align_left
            c2_q = ws2.cell(r2, 5, it.qty_kg)
            c2_q.alignment = align_right
            c2_q.number_format = qty_fmt
            for col_m, val_m in (
                (6, it.unit_cost),
                (7, it.cost_sum),
                (8, it.sale_price),
                (9, it.sale_sum),
            ):
                cm = ws2.cell(r2, col_m, val_m)
                cm.alignment = align_right
                cm.number_format = money_fmt
            ws2.cell(r2, 10, " + ".join(it.sources)).alignment = align_left
            for col_i in range(1, 11):
                ce = ws2.cell(r2, col_i)
                if col_i != 2:
                    ce.font = font_cell
                ce.border = grid_border
            r2 += 1

        # Category subtotal row
        ws2.row_dimensions[r2].height = 20
        ws2.merge_cells(start_row=r2, start_column=1, end_row=r2, end_column=4)
        ws2.cell(r2, 1, f"Jami — {category_label}:").alignment = align_right
        sub_kg = round(sum(x.qty_kg for x in grp_items), 3)
        sub_cost = round(sum(x.cost_sum for x in grp_items), 2)
        sub_sale = round(sum(x.sale_sum for x in grp_items), 2)
        c_sk = ws2.cell(r2, 5, sub_kg)
        c_sk.alignment = align_right
        c_sk.number_format = qty_fmt
        c_sc = ws2.cell(r2, 7, sub_cost)
        c_sc.alignment = align_right
        c_sc.number_format = money_fmt
        c_ss = ws2.cell(r2, 9, sub_sale)
        c_ss.alignment = align_right
        c_ss.number_format = money_fmt
        for col_i in range(1, 11):
            ce = ws2.cell(r2, col_i)
            ce.font = font_total
            ce.fill = fill_total
            ce.border = hdr_border
        r2 += 1

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
