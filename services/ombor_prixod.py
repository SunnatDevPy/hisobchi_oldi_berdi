"""OKA Ombor Rulet invoice photo OCR -> YesPOS Artikul written report + 1-to-1 YesPOS import Excel.

Reads OKA warehouse (OMBOR) printed invoices (e.g. ``№ NAK-953``) using Gemini Vision,
maps every item strictly to YesPOS products across the 6 Ombor Rulet categories:
  1) Mol go'sht mahsulotlar
  2) Kolbasa mahsulotlar
  3) Oka tushonka
  4) Qo'y go'sht mahsulotlar
  5) Ot go'sht mahsulotlar
  6) Tovuq go'sht mahsulotlar
(plus OKA Holodes items ``10048`` / ``10717`` which appear on OKA invoices),
resolves exact ``Kg`` vs ``Dona`` units and live YesPOS selling prices, and produces:
  1. A formatted written summary grouped by category with Artikul, qty, unit, cost & selling price
  2. A 1-to-1 single-sheet YesPOS import ``.xlsx`` (``Nomi | O'lchovBirlik | Barcode | Narxi | KelishNarxi | Soni``)
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import html
import io
import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from openpyxl import Workbook
from openpyxl.styles import Font

from config import BASE_DIR
from database.crud import _cyr_to_lat, now_local
from services.gemini_ai import (
    _call_gemini,
    _log_ai_usage_safe,
    compress_image_for_ocr,
    format_uzs,
)

logger = logging.getLogger("hisobot_bot.ombor_prixod")

CAT_MOL = "Mol go'sht mahsulotlar"
CAT_KOLBASA = "Kolbasa mahsulotlar"
CAT_TUSHONKA = "Oka tushonka"
CAT_QOY = "Qo'y go'sht mahsulotlar"
CAT_OT = "Ot go'sht mahsulotlar"
CAT_TOVUQ = "Tovuq go'sht mahsulotlar"
CAT_HOLODES = "Tushonka maxsulotlar"

OMBOR_ALLOWED_CATEGORIES = (
    CAT_OT,
    CAT_MOL,
    CAT_QOY,
    CAT_KOLBASA,
    CAT_TOVUQ,
    CAT_TUSHONKA,
)

# SKUs whose YesPOS unit is Штука -> "Dona" (all other Ombor Rulet items are "Kg")
DONA_SKUS = frozenset(
    {
        "10027",  # Qo'y til vakuum
        "10033",  # Tovuq tandir butun dona "oybek"
        "10048",  # Holodes ot go'sht plastik stakan
        "10049",  # Tushonka mol til 1L
        "10050",  # Tushonka mol til 700ml
        "10052",  # Tushonka mol til 400ml
        "10053",  # Tushonka qo'y til 700ml
        "10054",  # Tushonka qo'y til 400ml
        "10055",  # Tushonka mol 700ml
        "10056",  # Tushonka mol 400ml
        "10057",  # Tushonka quyon 400ml
        "10577",  # BBQ Sosiska
        "10717",  # Holodes mol go'sht "ummun" plastik stakan
        "10732",  # Kolbasa Mol + Ot yoli dona
        "10782",  # Tushonka jiz 400ml
        "12707",  # Oka BBQ sosiska 700 g
        "12865",  # Tovuq tushonka shisha banka 0.4 ml
        "13030",  # Bedana tandir
        "13033",  # Ot tushonka shisha banka 0.4 ml
    }
)

# Extra SKUs outside the 6 categories that appear on OKA Ombor invoices
EXTRA_ALLOWED_SKUS = frozenset({"10048", "10717"})

# Verified YesPOS catalog snapshot (sku -> (name, category_name, unit, default_sale_price))
# Live selling prices & newly created products in the 6 categories override this from yespos_catalog_cache.json.
DEFAULT_YESPOS_OMBOR_CATALOG: Dict[str, Tuple[str, str, str, float]] = {
    # --- Ot go'sht mahsulotlar (18) ---
    "10004": ('Qazi ichakli "xom" | Казы в кишке, сырой', CAT_OT, "Kg", 220_000.0),
    "10005": ('Qazi ichakli "pishgan" | Казы в кишке, варёный', CAT_OT, "Kg", 320_000.0),
    "10006": ("Qazi marmar | Мраморный казы", CAT_OT, "Kg", 340_000.0),
    "10007": ("Qazi qobiqli | Казы в оболочке", CAT_OT, "Kg", 295_000.0),
    "10008": ('Qazi sur "pishgan" | Казы сур, варёный', CAT_OT, "Kg", 355_000.0),
    "10010": ("Qarta go‘shtli | Мясная карта", CAT_OT, "Kg", 245_000.0),
    "10011": ("Qarta yog'li | Жирная карта", CAT_OT, "Kg", 110_000.0),
    "9": ("Ot kachalka/bo'yin rulet | Рулет из конской шеи", CAT_OT, "Kg", 240_000.0),
    "10013": ("Toy tarash rulet | Рулет из конины «Той тараш»", CAT_OT, "Kg", 305_000.0),
    "10164": ("Pay rulet | Рулет из сухожилий", CAT_OT, "Kg", 130_000.0),
    "10435": ("Ot + qo‘y rulet | Рулет из конины и баранины", CAT_OT, "Kg", 240_000.0),
    "10584": ("Assarti vakum", CAT_OT, "Kg", 350_000.0),
    "10725": ("Qazi biqin virezka yog'siz", CAT_OT, "Kg", 340_000.0),
    "10863": ("Qazi qovurg'a | Казы из рёбер", CAT_OT, "Kg", 340_000.0),
    "11159": ('Qarta go‘shtli "dudlangan" | Мясная карта, копчёная', CAT_OT, "Kg", 255_000.0),
    "12487": ('Qazi Qozoq "dudlangan" | Казахский казы, копчёный', CAT_OT, "Kg", 340_000.0),
    "12646": ("Ot + mol rulet", CAT_OT, "Kg", 250_000.0),
    "12756": ("Ich + pay rulet", CAT_OT, "Kg", 68_000.0),
    "13229": ("Qarta ICH", CAT_OT, "Kg", 70_000.0),
    # --- Mol go'sht mahsulotlar (14) ---
    "10014": ("Mol rulet | Говяжий рулет", CAT_MOL, "Kg", 305_000.0),
    "10015": ("Mol + qo‘y rulet | Рулет из говядины и баранины", CAT_MOL, "Kg", 285_000.0),
    "10016": ("Mol archa rulet | Рулет из говядины «Арча»", CAT_MOL, "Kg", 285_000.0),
    "10017": ("Mol press | Прессованная говядина", CAT_MOL, "Kg", 305_000.0),
    "10018": ("Mol tandir rulet | Тандыровый рулет из говядины", CAT_MOL, "Kg", 310_000.0),
    "10019": ("Mol yangilik rulet | Рулет из говядины «Янгилик»", CAT_MOL, "Kg", 310_000.0),
    "10020": ("Mol + pishloq rulet | Рулет из говядины с сыром", CAT_MOL, "Kg", 285_000.0),
    "10021": ("Mol til rulet | Рулет из говяжьего языка", CAT_MOL, "Kg", 215_000.0),
    "10022": ("Mol til press | Прессованный говяжий язык", CAT_MOL, "Kg", 205_000.0),
    "10023": ("Mol til vakuum | Говяжий язык в вакуумной упаковке", CAT_MOL, "Kg", 195_000.0),
    "10797": ("Bekon | Бекон", CAT_MOL, "Kg", 270_000.0),
    "10799": ("Basturma mol go'shti", CAT_MOL, "Kg", 300_000.0),
    "11693": ("Mortadella fistashka | Мортаделла с фисташками", CAT_MOL, "Kg", 128_000.0),
    "11929": ("Mol tarash rulet", CAT_MOL, "Kg", 295_000.0),
    # --- Qo'y go'sht mahsulotlar (7) ---
    "10024": ("Qo‘y to‘sh rulet | Рулет из бараньей грудинки", CAT_QOY, "Kg", 265_000.0),
    "10025": ('Qo\'y tandir "oybek"', CAT_QOY, "Kg", 330_000.0),
    "10026": ('Dumba "dudlangan" | Копчёный курдюк', CAT_QOY, "Kg", 220_000.0),
    "10027": ("Qo‘y til vakuum | Бараний язык в вакуумной упаковке", CAT_QOY, "Dona", 95_000.0),
    "10890": ("Qo'y tandir laxm", CAT_QOY, "Kg", 435_000.0),
    "12548": ("Qo‘y tandir rulet | Тандыровый рулет из баранины", CAT_QOY, "Kg", 435_000.0),
    "13188": ("Dudlangan qo'y to'sh", CAT_QOY, "Kg", 265_000.0),
    # --- Tovuq go'sht mahsulotlar (11) ---
    "10028": ("Tovuq tandir rulet | Тандыровый рулет из курицы", CAT_TOVUQ, "Kg", 120_000.0),
    "10029": ("Tovuq qazi | Казы из курицы", CAT_TOVUQ, "Kg", 97_000.0),
    "10030": ('Tovuq semiz "dudlangan" | Копчёная жирная курица', CAT_TOVUQ, "Kg", 97_000.0),
    "10031": ('Tovuq slitka "dudlangan" | Копчёная куриная слитка', CAT_TOVUQ, "Kg", 97_000.0),
    "10032": ('Tovuq qobiqliy "dudlangan" | Копчёная курица в оболочке', CAT_TOVUQ, "Kg", 90_000.0),
    "10033": ('Tovuq tandir butun dona "oybek"', CAT_TOVUQ, "Dona", 75_000.0),
    "10034": ('Kurka "dudlangan" | Копчёная индейка', CAT_TOVUQ, "Kg", 150_000.0),
    "10035": ('Kurka file "dudlangan" | Копчёное филе индейки', CAT_TOVUQ, "Kg", 180_000.0),
    "10446": ("Sharik kurka + tovuq (80/20)", CAT_TOVUQ, "Kg", 130_000.0),
    "13030": ("Bedana tandir", CAT_TOVUQ, "Dona", 45_000.0),
    "13087": ("Okorochka dudlangan", CAT_TOVUQ, "Kg", 85_000.0),
    # --- Kolbasa mahsulotlar (24) ---
    "10036": ('Kolbasa dumba "dudlangan" | Копчёная колбаса с курдюком', CAT_KOLBASA, "Kg", 155_000.0),
    "10038": ('Kolbasa mol+kurka "dudlangan" | Копчёная колбаса из говядины и индейки', CAT_KOLBASA, "Kg", 150_000.0),
    "10039": ('Kolbasa assorti "dudlangan" | Копчёное колбасное ассорти', CAT_KOLBASA, "Kg", 175_000.0),
    "10040": ("Kolbasa qaynatma | Варёная колбаса", CAT_KOLBASA, "Kg", 120_000.0),
    "10041": ('Kolbasa qaynatma "saryog‘li" | Варёная колбаса со сливочным маслом', CAT_KOLBASA, "Kg", 140_000.0),
    "10042": ("Sosiska | Сосиски", CAT_KOLBASA, "Kg", 120_000.0),
    "10043": ("Sosiska pishloqli | Сосиски с сыром", CAT_KOLBASA, "Kg", 130_000.0),
    "10044": ('Sosiska "saryog‘li" | Сосиски со сливочным маслом', CAT_KOLBASA, "Kg", 140_000.0),
    "10045": ('Sosiska "ovchi" | Охотничьи сосиски', CAT_KOLBASA, "Kg", 140_000.0),
    "10046": ("Oxota krakrskiy", CAT_KOLBASA, "Kg", 140_000.0),
    "10047": ('Qizil go\'sht "dudlangan" | Копчёное красное мясо', CAT_KOLBASA, "Kg", 170_000.0),
    "10577": ("BBQ Sosiska", CAT_KOLBASA, "Dona", 120_000.0),
    "10636": ('Sosiska tovuq "sirli" | Сосиски с сыром', CAT_KOLBASA, "Kg", 75_000.0),
    "10637": ("Sosiska tovuq saryogli", CAT_KOLBASA, "Kg", 75_000.0),
    "10638": ("Sosiska sardelka", CAT_KOLBASA, "Kg", 80_000.0),
    "10710": ("Servelat dudlangan Yarim kolbasa", CAT_KOLBASA, "Kg", 80_000.0),
    "10732": ("Kolbasa Mol + Ot yoli dona", CAT_KOLBASA, "Dona", 145_000.0),
    "10796": ("Busido kurka + tovuq + mol go'sht | Бусидо", CAT_KOLBASA, "Kg", 127_000.0),
    "11456": ("Qaynatma sutli kolbasa", CAT_KOLBASA, "Kg", 75_000.0),
    "12580": ("Krakoskiy kolbasa sur", CAT_KOLBASA, "Kg", 180_000.0),
    "12643": ("Tabarruk qaynatma kolbasa oddiy", CAT_KOLBASA, "Kg", 110_000.0),
    "12667": ("Mol + Tovuq kolbasa", CAT_KOLBASA, "Kg", 140_000.0),
    "12707": ("Oka BBQ sosiska 700 g", CAT_KOLBASA, "Dona", 110_000.0),
    "12823": ("Sardelka mol go'shti saryog'li", CAT_KOLBASA, "Kg", 140_000.0),
    # --- Oka tushonka (11) ---
    "10049": ("Tushonka mol til 1L | Тушёнка из говяжьего языка 1 л", CAT_TUSHONKA, "Dona", 140_000.0),
    "10050": ("Tushonka mol til 700ml | Тушёнка из говяжьего языка 700 мл", CAT_TUSHONKA, "Dona", 110_000.0),
    "10052": ("Tushonka mol til 400ml | Тушёнка из говяжьего языка 400 мл", CAT_TUSHONKA, "Dona", 75_000.0),
    "10053": ("Tushonka qo‘y til 700ml | Тушёнка из бараньего языка 700 мл", CAT_TUSHONKA, "Dona", 105_000.0),
    "10054": ("Tushonka qo‘y til 400ml | Тушёнка из бараньего языка 400 мл", CAT_TUSHONKA, "Dona", 65_000.0),
    "10055": ("Tushonka mol 700ml | Говяжья тушёнка 700 мл", CAT_TUSHONKA, "Dona", 95_000.0),
    "10056": ("Tushonka mol 400ml | Говяжья тушёнка 400 мл", CAT_TUSHONKA, "Dona", 80_000.0),
    "10057": ("Tushonka quyon 400ml | Тушёнка из кролика 400 мл", CAT_TUSHONKA, "Dona", 90_000.0),
    "10782": ("Tushonka jiz 400ml | Жиз (жареное мясо) 400 мл", CAT_TUSHONKA, "Dona", 90_000.0),
    "12865": ("Tovuq tushonka shisha banka 0.4 ml", CAT_TUSHONKA, "Dona", 35_000.0),
    "13033": ("Ot tushonka shisha banka 0.4 ml", CAT_TUSHONKA, "Dona", 100_000.0),
    # --- OKA Holodes (sold in Dona on OKA Ombor invoices) ---
    "10048": ("Holodes ot go'sht plastik stakan", CAT_HOLODES, "Dona", 20_000.0),
    "10717": ('Holodes mol go\'sht "ummun" plastik stakan', CAT_HOLODES, "Dona", 25_000.0),
}


OMBOR_OCR_PROMPT = """You are an ultra-accurate Uzbek warehouse invoice (OKA OMBOR RULET nakladnoy) OCR extractor.
You are looking at an image of a printed or photographed OKA warehouse delivery invoice (e.g. "OKA", "№ NAK-953", "IFTIXOR", columns: Mahsulot | Miqdori | Narxi | Jami, footer: Summa).

CRITICAL RULES:
1. If the image is NOT a warehouse/OKA meat-products delivery invoice (no Mahsulot / Miqdori / Narxi / Jami product table with rulet, qazi, kolbasa, sosiska, tovuq, tushonka, holodes, etc.), set "is_ombor_invoice": false and return empty rows.
2. Read EVERY SINGLE product row in the table from top to bottom without skipping any line!
3. Extract:
   - invoice_number: e.g. "NAK-953" (without "№")
   - report_date: exact date printed on invoice (e.g. "2026-12-08" or "08.12.2026")
   - supplier_name: header brand/supplier (e.g. "OKA")
   - branch_name: recipient/branch name (e.g. "IFTIXOR")
   - grand_total_sum: the big bottom "Summa:" total as a plain number (e.g. 68206550)
   - rows: EVERY line item with:
     * raw_name: exact product name as printed (preserve quotes, numbers like "0.850", "+", "/")
     * qty: Miqdori as a decimal number (convert comma decimal like "9,85" -> 9.85, "14,14" -> 14.14, "72" -> 72)
     * unit_cost: Narxi as a plain number (strip spaces, commas, "so'm"; e.g. "170,000 so'm" -> 170000)
     * line_total: Jami as a plain number (e.g. "1,819,000 so'm" -> 1819000)
4. DOUBLE-CHECK YOUR MATH on every single row: qty * unit_cost MUST equal line_total! If your first reading of qty or unit_cost doesn't multiply to line_total, re-read the pixels carefully until qty * unit_cost == line_total.
5. Also double-check that the sum of all line_totals matches grand_total_sum.
6. Return ONLY valid JSON matching the schema."""

OMBOR_OCR_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "is_ombor_invoice": {"type": "BOOLEAN"},
        "invoice_number": {"type": "STRING"},
        "report_date": {"type": "STRING"},
        "supplier_name": {"type": "STRING"},
        "branch_name": {"type": "STRING"},
        "grand_total_sum": {"type": "NUMBER"},
        "rows": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "raw_name": {"type": "STRING"},
                    "qty": {"type": "NUMBER"},
                    "unit_cost": {"type": "NUMBER"},
                    "line_total": {"type": "NUMBER"},
                },
                "required": ["raw_name", "qty", "unit_cost", "line_total"],
            },
        },
    },
    "required": ["is_ombor_invoice", "rows"],
}


@dataclass
class OmborItem:
    sku: str
    name: str
    category_name: str
    unit: str  # "Kg" or "Dona"
    qty: float
    unit_cost: float
    cost_sum: float
    sale_price: float
    sale_sum: float
    sources: List[str] = field(default_factory=list)


@dataclass
class OmborPrixodResult:
    report_date: str  # YYYY-MM-DD
    invoice_number: str
    supplier_name: str
    branch_name: str
    items: List[OmborItem]
    total_kg: float
    total_dona: float
    total_cost_sum: float
    total_sale_sum: float
    grand_total_printed: Optional[float]
    is_math_exact: bool
    warnings: List[str] = field(default_factory=list)


def _norm_key(text: str) -> str:
    s = _cyr_to_lat(text or "").lower()
    s = s.replace("o'", "o").replace("o‘", "o").replace("o`", "o").replace("o’", "o")
    s = s.replace("g'", "g").replace("g‘", "g").replace("g`", "g").replace("g’", "g")
    s = s.replace("'", "").replace("‘", "").replace("’", "").replace("`", "")
    s = s.replace('"', " ").replace("«", " ").replace("»", " ")
    s = s.replace("+", " + ").replace("/", " ")
    s = re.sub(r"[^a-z0-9+]+", " ", s)
    return " ".join(s.split())


def _is_ombor_category(cat_name: str) -> bool:
    nk = _norm_key(cat_name)
    return any(
        key in nk
        for key in (
            "mol gosht mahsulot",
            "kolbasa mahsulot",
            "oka tushonka",
            "qoy gosht mahsulot",
            "ot gosht mahsulot",
            "tovuq gosht",
        )
    )


def load_yespos_ombor_catalog(
    cache_path=None,
) -> Dict[str, Tuple[str, str, str, float]]:
    """Load live YesPOS Ombor Rulet products (6 categories + Holodes) from cache merged with verified defaults."""
    catalog: Dict[str, Tuple[str, str, str, float]] = dict(DEFAULT_YESPOS_OMBOR_CATALOG)
    path = cache_path or (BASE_DIR / "data" / "yespos_catalog_cache.json")
    try:
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            for p in raw.get("products", []):
                sku = str(p.get("sku") or "").strip()
                cat = str(p.get("category_name") or "").strip()
                if not sku:
                    continue
                if not (_is_ombor_category(cat) or sku in EXTRA_ALLOWED_SKUS):
                    continue
                name = str(p.get("name") or "").strip()
                price_raw = p.get("price")
                price = float(price_raw) if price_raw is not None else 0.0
                if sku in catalog:
                    def_name, def_cat, def_unit, def_price = catalog[sku]
                    catalog[sku] = (
                        name or def_name,
                        cat or def_cat,
                        def_unit,
                        price if price > 0 else def_price,
                    )
                else:
                    unit = (
                        "Dona"
                        if (
                            sku in DONA_SKUS
                            or "dona" in name.lower()
                            or "tushonka" in cat.lower()
                            or "banka" in name.lower()
                            or "stakan" in name.lower()
                        )
                        else "Kg"
                    )
                    catalog[sku] = (name, cat, unit, price)
    except Exception as exc:
        logger.debug("YesPOS Ombor cache load fallback: %s", exc)
    return catalog


def resolve_ombor_sku(
    raw_name: str,
    unit_cost: float,
    catalog: Dict[str, Tuple[str, str, str, float]],
) -> Tuple[str, str, str, str, float]:
    """Deterministically resolve an OKA Ombor invoice line to (sku, name, category, unit, sale_price)."""
    nk = _norm_key(raw_name)
    sku: Optional[str] = None

    # --- Explicit high-precision rules for all OKA Ombor invoice naming conventions ---
    if "holodes" in nk or "xolodes" in nk:
        sku = "10717" if "mol" in nk else "10048"
    elif "tushonka" in nk:
        if "jiz" in nk:
            sku = "10782"
        elif "quyon" in nk:
            sku = "10057"
        elif "tovuq" in nk:
            sku = "12865"
        elif "ot" in nk:
            sku = "13033"
        elif "qoy" in nk and "til" in nk:
            sku = "10053" if "700" in nk else "10054"
        elif "mol" in nk and "til" in nk:
            if "1l" in nk or "1 l" in nk or "1000" in nk:
                sku = "10049"
            elif "700" in nk:
                sku = "10050"
            else:
                sku = "10052"
        elif "mol" in nk:
            sku = "10055" if "700" in nk else "10056"
    elif "sharik" in nk:
        sku = "10446"
    elif "mortadella" in nk or "fistashka" in nk:
        sku = "11693"
    elif "servelat" in nk:
        sku = "10710"
    elif "busido" in nk:
        sku = "10796"
    elif "basturma" in nk:
        sku = "10799"
    elif "bekon" in nk:
        sku = "10797"
    elif "oxota" in nk or "krakr" in nk:
        sku = "10046"
    elif "krakos" in nk or "krakov" in nk:
        sku = "12580"
    elif "tabarruk" in nk:
        sku = "12643"
    elif "okorochka" in nk:
        sku = "13087"
    elif "bedana" in nk:
        sku = "13030"
    elif "assarti" in nk or "assorti" in nk:
        sku = "10039" if "kolbasa" in nk else "10584"
    elif "qizil" in nk and "gosht" in nk:
        sku = "10047"
    elif "dumba" in nk and "kolbasa" not in nk:
        sku = "10026"
    elif "sardelka" in nk:
        sku = "12823" if ("mol" in nk or "saryog" in nk) else "10638"
    elif "sosiska" in nk:
        if "bbq" in nk:
            sku = "12707" if "700" in nk or "oka" in nk else "10577"
        elif "tovuq" in nk:
            sku = "10637" if "saryog" in nk else "10636"
        elif "ovchi" in nk:
            sku = "10045"
        elif "saryog" in nk:
            sku = "10044"
        elif "sirli" in nk or "pishloq" in nk:
            sku = "10043"
        else:
            sku = "10042"
    elif "kolbasa" in nk:
        if "mol" in nk and "ot" in nk:
            sku = "10732"
        elif "mol" in nk and "kurka" in nk:
            sku = "10038"
        elif "mol" in nk and "tovuq" in nk:
            sku = "12667"
        elif "dumba" in nk:
            sku = "10036"
        elif "assorti" in nk:
            sku = "10039"
        elif "sutli" in nk:
            sku = "11456"
        elif "qaynatma" in nk and "saryog" in nk:
            sku = "10041"
        elif "qaynatma" in nk:
            sku = "10040"
    elif "qazi" in nk:
        if "tovuq" in nk:
            sku = "10029"
        elif "biqin" in nk or "virezka" in nk:
            sku = "10725"
        elif "marmar" in nk:
            sku = "10006"
        elif "qobiq" in nk:
            sku = "10007"
        elif "sur" in nk:
            sku = "10008"
        elif "qovurga" in nk:
            sku = "10863"
        elif "qozoq" in nk:
            sku = "12487"
        elif "xom" in nk:
            sku = "10004"
        elif "ichak" in nk or "pishgan" in nk:
            sku = "10005"
    elif "qarta" in nk:
        if "ich" in nk:
            sku = "13229"
        elif "dud" in nk:
            sku = "11159"
        elif "yog" in nk:
            sku = "10011"
        else:
            sku = "10010"
    elif "kurka" in nk:
        sku = "10035" if "file" in nk else "10034"
    elif "tovuq" in nk:
        if "tandir" in nk and ("butun" in nk or "dona" in nk or "oybek" in nk):
            sku = "10033"
        elif "tandir" in nk:
            sku = "10028"
        elif "slitka" in nk:
            sku = "10031"
        elif "semiz" in nk:
            sku = "10030"
        elif "qobiq" in nk:
            sku = "10032"
        elif "qazi" in nk:
            sku = "10029"
    elif "toy" in nk and "tarash" in nk:
        sku = "10013"
    elif "kachalka" in nk or ("ot" in nk and "boyin" in nk):
        sku = "9"
    elif "ich" in nk and "pay" in nk:
        sku = "12756"
    elif "pay" in nk and "rulet" in nk:
        sku = "10164"
    elif "ot" in nk and "qoy" in nk:
        sku = "10435"
    elif "ot" in nk and "mol" in nk:
        sku = "12646"
    elif "qoy" in nk:
        if "til" in nk:
            sku = "10027"
        elif "dud" in nk and "tosh" in nk:
            sku = "13188"
        elif "tosh" in nk:
            sku = "10024"
        elif "tandir" in nk and "oybek" in nk:
            sku = "10025"
        elif "tandir" in nk and "laxm" in nk:
            sku = "10890"
        elif "tandir" in nk:
            sku = "12548"
    elif "mol" in nk:
        if "til" in nk and ("vakum" in nk or "vakuum" in nk):
            sku = "10023"
        elif "til" in nk and "press" in nk:
            sku = "10022"
        elif "til" in nk and "rulet" in nk:
            sku = "10021"
        elif "pishloq" in nk or "sir" in nk:
            sku = "10020"
        elif "yangilik" in nk:
            sku = "10019"
        elif "tandir" in nk:
            sku = "10018"
        elif "press" in nk:
            sku = "10017"
        elif "archa" in nk:
            sku = "10016"
        elif "qoy" in nk:
            sku = "10015"
        elif "tarash" in nk:
            sku = "11929"
        elif "rulet" in nk:
            sku = "10014"

    if sku and sku in catalog:
        name, cat, unit, sale_price = catalog[sku]
        if sale_price <= 0:
            sale_price = round(unit_cost * 1.15, -3) if unit_cost > 0 else 0.0
        return sku, name, cat, unit, sale_price

    # Dynamic token-overlap fallback strictly inside the Ombor catalog
    tokens = set(t for t in nk.split() if len(t) >= 2 and t != "+")
    best_sku = ""
    best_score = 0.0
    for c_sku, (c_name, _c_cat, _c_unit, _c_price) in catalog.items():
        # Match against the Uzbek side before "|" first for precision
        uz_part = c_name.split("|")[0]
        c_tokens = set(t for t in _norm_key(uz_part).split() if len(t) >= 2 and t != "+")
        if not c_tokens:
            continue
        inter = len(tokens & c_tokens)
        if inter == 0:
            continue
        score = inter / (len(tokens | c_tokens) ** 0.5)
        if score > best_score:
            best_score = score
            best_sku = c_sku

    if best_sku and best_score >= 0.8:
        name, cat, unit, sale_price = catalog[best_sku]
        return best_sku, name, cat, unit, (sale_price if sale_price > 0 else unit_cost)

    clean_name = raw_name.strip()
    return "—", clean_name, CAT_MOL, "Kg", unit_cost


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


def _fmt_qty(val: float) -> str:
    if abs(val - round(val)) < 1e-6:
        return str(int(round(val)))
    return f"{val:.3f}".rstrip("0").rstrip(".")


def _num_or_int(val: float):
    if abs(val - round(val)) < 1e-6:
        return int(round(val))
    return round(float(val), 3)


def _barcode_cell_value(code: str):
    clean = (code or "").strip()
    if clean.isdigit() and len(clean) <= 11:
        return int(clean)
    return clean


def build_ombor_result_from_payload(
    payload: Dict[str, Any],
    catalog: Optional[Dict[str, Tuple[str, str, str, float]]] = None,
) -> OmborPrixodResult:
    """Validate OCR payload, verify line & invoice math, resolve YesPOS SKUs, and merge duplicates."""
    cat_map = catalog if catalog is not None else load_yespos_ombor_catalog()
    report_date = _normalize_date_str(payload.get("report_date"))
    invoice_number = str(payload.get("invoice_number") or "").strip().lstrip("№# ")
    supplier_name = str(payload.get("supplier_name") or "OMBOR").strip() or "OMBOR"
    branch_name = str(payload.get("branch_name") or "IFTIQOR 80").strip() or "IFTIQOR 80"
    warnings: List[str] = []

    raw_rows = payload.get("rows") or []
    grouped: Dict[Tuple[str, float], OmborItem] = {}
    order_keys: List[Tuple[str, float]] = []

    for row in raw_rows:
        try:
            qty = round(float(row.get("qty") or 0), 3)
            unit_cost = round(float(row.get("unit_cost") or 0), 2)
            line_total = round(float(row.get("line_total") or 0), 2)
        except (TypeError, ValueError):
            continue
        if qty <= 0:
            continue

        raw_name = str(row.get("raw_name") or "").strip()
        if not raw_name:
            continue

        # Math verification & self-healing against printed line_total
        calc_total = round(qty * unit_cost, 2)
        if line_total > 0 and unit_cost > 0 and abs(calc_total - line_total) > 100.0:
            implied_qty = round(line_total / unit_cost, 3)
            if 0 < implied_qty < 5000 and abs(round(implied_qty * unit_cost, 2) - line_total) <= 5.0:
                warnings.append(
                    f"«{raw_name}»: miqdor {qty:g} o'rniga jadval jami ({format_uzs(line_total)}) "
                    f"bo'yicha {implied_qty:g} ga tuzatildi"
                )
                qty = implied_qty
                calc_total = line_total
            else:
                warnings.append(
                    f"«{raw_name}»: {qty:g} × {format_uzs(unit_cost)} = {format_uzs(calc_total)} "
                    f"(rasmda: {format_uzs(line_total)})"
                )
        elif line_total > 0 and unit_cost <= 0:
            unit_cost = round(line_total / qty, 2)
            calc_total = line_total

        sku, official_name, category_name, unit, sale_price = resolve_ombor_sku(
            raw_name, unit_cost, cat_map
        )
        if sku == "—":
            warnings.append(f"«{raw_name}» uchun YesPOS artikul topilmadi")

        key = (sku if sku != "—" else f"UNMAPPED:{_norm_key(raw_name)}", unit_cost)
        if key not in grouped:
            grouped[key] = OmborItem(
                sku=sku,
                name=official_name,
                category_name=category_name,
                unit=unit,
                qty=qty,
                unit_cost=unit_cost,
                cost_sum=round(qty * unit_cost, 2),
                sale_price=sale_price,
                sale_sum=round(qty * sale_price, 2),
                sources=[f"{raw_name} ({_fmt_qty(qty)})"],
            )
            order_keys.append(key)
        else:
            existing = grouped[key]
            existing.qty = round(existing.qty + qty, 3)
            existing.cost_sum = round(existing.qty * existing.unit_cost, 2)
            existing.sale_sum = round(existing.qty * existing.sale_price, 2)
            existing.sources.append(f"{raw_name} ({_fmt_qty(qty)})")

    items = [grouped[k] for k in order_keys]
    total_kg = round(sum(it.qty for it in items if it.unit == "Kg"), 3)
    total_dona = round(sum(it.qty for it in items if it.unit != "Kg"), 3)
    total_cost_sum = round(sum(it.cost_sum for it in items), 2)
    total_sale_sum = round(sum(it.sale_sum for it in items), 2)

    printed_grand = None
    if payload.get("grand_total_sum") is not None:
        try:
            printed_grand = float(payload["grand_total_sum"])
        except (TypeError, ValueError):
            printed_grand = None

    is_exact = True
    if printed_grand and printed_grand > 0 and abs(total_cost_sum - printed_grand) > 500.0:
        is_exact = False
        warnings.append(
            f"Umumiy summa farqi: hisoblangan {format_uzs(total_cost_sum)} ≠ rasmda {format_uzs(printed_grand)}"
        )

    return OmborPrixodResult(
        report_date=report_date,
        invoice_number=invoice_number,
        supplier_name=supplier_name,
        branch_name=branch_name,
        items=items,
        total_kg=total_kg,
        total_dona=total_dona,
        total_cost_sum=total_cost_sum,
        total_sale_sum=total_sale_sum,
        grand_total_printed=printed_grand,
        is_math_exact=is_exact,
        warnings=warnings,
    )


async def extract_ombor_prixod_from_image(
    image_bytes: bytes,
    catalog: Optional[Dict[str, Tuple[str, str, str, float]]] = None,
) -> Tuple[bool, Optional[OmborPrixodResult]]:
    """Run Gemini Vision OCR on an OKA Ombor Rulet invoice photo."""
    compressed, mime = compress_image_for_ocr(image_bytes, max_side=2000, quality=92)
    b64 = base64.b64encode(compressed).decode("ascii")
    parts = [
        {"inline_data": {"mime_type": mime, "data": b64}},
        {"text": OMBOR_OCR_PROMPT},
    ]
    data, usage, used_model = await _call_gemini(
        parts, response_schema=OMBOR_OCR_SCHEMA, max_output_tokens=4096
    )
    await _log_ai_usage_safe("ombor_ocr", used_model, usage)

    if not data or not data.get("is_ombor_invoice"):
        return False, None

    res = build_ombor_result_from_payload(data, catalog=catalog)
    if not res.items:
        return False, None
    return True, res


# ---------------------------------------------------------------------------
# Written Report Formatter
# ---------------------------------------------------------------------------


def _fmt_date_uz(iso_date: str) -> str:
    parts = iso_date.split("-")
    if len(parts) == 3:
        return f"{parts[2]}.{parts[1]}.{parts[0]}"
    return iso_date


_CAT_ORDER = [
    (CAT_OT, "🐴"),
    (CAT_MOL, "🐂"),
    (CAT_QOY, "🐏"),
    (CAT_KOLBASA, "🌭"),
    (CAT_TOVUQ, "🍗"),
    (CAT_TUSHONKA, "🥫"),
    (CAT_HOLODES, "🍲"),
]


def format_ombor_written_report(
    result: OmborPrixodResult, html_mode: bool = True
) -> str:
    """Format clean written OKA Ombor Rulet report grouped by YesPOS category."""
    date_uz = _fmt_date_uz(result.report_date)
    inv_suffix = f" ({result.invoice_number})" if result.invoice_number else ""
    margin = round(result.total_sale_sum - result.total_cost_sum, 2)

    qty_parts: List[str] = []
    if result.total_kg > 0:
        qty_parts.append(f"{_fmt_qty(result.total_kg)} kg")
    if result.total_dona > 0:
        qty_parts.append(f"{_fmt_qty(result.total_dona)} dona")
    qty_summary = " + ".join(qty_parts) or "0"

    # Build ordered category buckets
    seen_cats = [c for c, _ in _CAT_ORDER]
    extra_cats = sorted({it.category_name for it in result.items if it.category_name not in seen_cats})
    cat_sequence = list(_CAT_ORDER) + [(c, "📦") for c in extra_cats]

    if not html_mode:
        lines: List[str] = [
            f"📦 OMBOR RULET PRIXOD — {date_uz}{inv_suffix}",
            f"🏢 Поставщик: {result.supplier_name}  |  Филиал: {result.branch_name}",
            "",
        ]
        for cat_name, emoji in cat_sequence:
            grp = [it for it in result.items if it.category_name == cat_name]
            if not grp:
                continue
            grp_sum = round(sum(x.cost_sum for x in grp), 2)
            lines.append(f"{emoji} {cat_name} ({len(grp)} ta • {format_uzs(grp_sum)} so'm):")
            for it in grp:
                short_name = it.name.split("|")[0].strip()
                u = "dona" if it.unit == "Dona" else "kg"
                lines.append(
                    f"  {it.sku:<5} | {short_name} — {_fmt_qty(it.qty)} {u} × {format_uzs(it.unit_cost)} = {format_uzs(it.cost_sum)}"
                )
            lines.append("")
        lines.append(
            f"JAMI: {len(result.items)} pozitsiya | {qty_summary} | "
            f"Tannarx: {format_uzs(result.total_cost_sum)} so'm | "
            f"Sotuvda: {format_uzs(result.total_sale_sum)} so'm"
        )
        if result.warnings:
            lines.append("")
            lines.append("⚠️ Eslatmalar:")
            for w in result.warnings:
                lines.append(f"  - {w}")
        return "\n".join(lines)

    out: List[str] = [
        f"📦 <b>OMBOR RULET PRIXOD — {html.escape(date_uz)}{html.escape(inv_suffix)}</b>",
        f"🏢 Поставщик: <b>{html.escape(result.supplier_name)}</b>  •  Филиал: <b>{html.escape(result.branch_name)}</b>",
    ]
    for cat_name, emoji in cat_sequence:
        grp = [it for it in result.items if it.category_name == cat_name]
        if not grp:
            continue
        grp_sum = round(sum(x.cost_sum for x in grp), 2)
        out.append("")
        out.append(
            f"{emoji} <b>{html.escape(cat_name)}</b> "
            f"(<b>{len(grp)} ta</b> • <b>{format_uzs(grp_sum)}</b> so'm):"
        )
        block_lines: List[str] = []
        for it in grp:
            short_name = it.name.split("|")[0].strip()
            u = "dona" if it.unit == "Dona" else "kg"
            block_lines.append(
                f"{it.sku:<5} | {short_name} — {_fmt_qty(it.qty)} {u} × {format_uzs(it.unit_cost)} = {format_uzs(it.cost_sum)}"
            )
        out.append(f"<pre>{html.escape(chr(10).join(block_lines))}</pre>")

    out.append("")
    out.append(
        f"📦 Pozitsiyalar: <b>{len(result.items)} ta</b>  •  Miqdor: <b>{html.escape(qty_summary)}</b>\n"
        f"💰 Tannarx (Kelish): <b>{format_uzs(result.total_cost_sum)} so'm</b>\n"
        f"🏷 Sotuvda (Narxi): <b>{format_uzs(result.total_sale_sum)} so'm</b> "
        f"(<i>ustama: +{format_uzs(margin)} so'm</i>)"
    )

    if result.warnings:
        out.append("")
        out.append("⚠️ <b>Tekshiruv eslatmalari:</b>")
        for w in result.warnings[:6]:
            out.append(f"• {html.escape(w)}")

    return "\n".join(out)


# ---------------------------------------------------------------------------
# Excel (.xlsx) Generator — 1-to-1 Single-Sheet YesPOS Import Template
# ---------------------------------------------------------------------------


# Exact YesPOS Barcode (ШК from Inventory Excel "Артикул*ШК" & scale.txt) for every Ombor SKU.
# SKUs without a separate scale barcode default to their own SKU string (e.g. "10048", "9").
OMBOR_SKU_BARCODES: Dict[str, str] = {
    "10004": "0001",
    "10005": "0002",
    "10006": "0003",
    "10007": "0004",
    "10008": "0005",
    "12487": "0006",
    "10010": "0007",
    "10011": "0008",
    "9": "9",
    "10013": "0010",
    "10014": "0011",
    "10015": "0012",
    "10016": "0013",
    "10017": "0014",
    "10018": "0015",
    "10019": "0016",
    "10020": "0017",
    "10021": "0018",
    "10022": "0019",
    "10023": "0020",
    "10024": "0021",
    "10025": "0022",
    "10026": "0023",
    "10435": "0024",
    "10028": "0025",
    "10029": "0026",
    "10030": "0027",
    "10031": "0028",
    "10032": "0029",
    "10863": "0030",
    "10034": "0031",
    "10035": "0032",
    "10036": "0033",
    "10038": "0034",
    "10039": "0035",
    "10040": "0036",
    "10041": "0037",
    "10042": "0038",
    "10043": "0039",
    "10044": "0040",
    "10045": "0041",
    "10046": "0042",
    "10047": "0043",
    "11929": "0044",
    "10446": "0045",
    "10164": "0046",
    "10636": "0047",
    "10637": "0048",
    "10638": "0049",
    "10584": "0050",
    "10725": "0051",
    "10796": "0052",
    "11159": "0053",
    "11693": "0055",
    "12667": "0069",
    "10710": "0074",
    "11456": "0075",
    "12646": "0111",
    "10799": "0112",
    "12580": "0113",
    "12643": "0114",
    "13229": "0116",
    "10577": "1124",
}


def build_ombor_prixod_excel(result: OmborPrixodResult) -> bytes:
    """Build 1-to-1 single-sheet YesPOS import .xlsx (Nomi | SKU | O'lchovBirlik | Barcode | Narxi | KelishNarxi | Soni | Category)."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"

    font_hdr = Font(name="Calibri", size=11, bold=True)
    font_cell = Font(name="Calibri", size=11, bold=False)

    ws_widths = {
        "A": 38,
        "B": 10,
        "C": 15,
        "D": 14,
        "E": 12,
        "F": 13,
        "G": 10,
        "H": 24,
    }
    for col_letter, width in ws_widths.items():
        ws.column_dimensions[col_letter].width = width

    import_headers = [
        "Nomi",
        "SKU",
        "O'lchovBirlik",
        "Barcode",
        "Narxi",
        "KelishNarxi",
        "Soni",
        "Category",
    ]
    for col_i, h_text in enumerate(import_headers, start=1):
        ws.cell(1, col_i, h_text).font = font_hdr

    for row_idx, it in enumerate(result.items, start=2):
        ws.cell(row_idx, 1, it.name.strip()).font = font_cell

        c_sku = ws.cell(row_idx, 2, _barcode_cell_value(it.sku))
        c_sku.font = font_cell
        c_sku.number_format = "0"

        ws.cell(row_idx, 3, "Dona" if it.unit == "Dona" else "Kg").font = font_cell

        bc_str = OMBOR_SKU_BARCODES.get(it.sku.strip(), it.sku.strip())
        c_bc = ws.cell(row_idx, 4, bc_str)
        c_bc.font = font_cell
        c_bc.number_format = "@"

        c_price = ws.cell(row_idx, 5, _num_or_int(it.sale_price))
        c_price.font = font_cell
        c_price.number_format = "0"

        c_cost = ws.cell(row_idx, 6, _num_or_int(it.unit_cost))
        c_cost.font = font_cell
        c_cost.number_format = "0"

        c_qty = ws.cell(row_idx, 7, _num_or_int(it.qty))
        c_qty.font = font_cell

        ws.cell(row_idx, 8, it.category_name.strip()).font = font_cell

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
