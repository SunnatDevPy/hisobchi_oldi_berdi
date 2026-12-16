"""Remote thermal label printing REST API (Stations + Pairing + OkaPOS Preview + Print Queue + Agent Poll)."""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import secrets
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select

from api.auth import (
    AuthenticatedUser,
    check_rate_limit,
    extract_client_ip,
    get_current_user,
    require_write_user,
)
from config import BASE_DIR, get_settings
from database.crud import format_local_dt
from database.models import PrintJob, PrintLabelTemplate, PrintPairCode, PrintStation
import database.session as db_session_mod
from services.label_renderer import (
    LABEL_FONTS,
    LABEL_TEMPLATES,
    build_tspl_job_payload,
    normalize_layout_config,
    render_price_label_png,
    resolve_template_dims,
)

logger = logging.getLogger("hisobot_api.print")

# Agent heartbeats every 10s; 45s tolerates a few slow/failed requests on a flaky link
_STATION_ONLINE_TTL_SEC = 45
_PAIR_CODE_TTL_MIN = 15
AGENT_EXE_PATH = BASE_DIR / "data" / "HisobchiPrintAgent.exe"
AGENT_VERSION_PATH = BASE_DIR / "data" / "print_agent_version.json"
# Agents older than this have a broken self-updater (1.2.1's cmd.exe swap fails on
# Cyrillic/space paths, flashes console windows and leaves the agent stopped), so they
# are never offered an auto-update; they must be reinstalled by hand once.
MIN_AUTO_UPDATE_FROM = "1.2.2"


def _semver(v: str) -> tuple:
    parts = []
    for tok in (v or "").strip().lstrip("vV").split(".")[:3]:
        digits = "".join(ch for ch in tok if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def agent_can_self_update(agent_version: str) -> bool:
    """False for unknown or too-old agents whose updater must not be triggered."""
    return bool((agent_version or "").strip()) and _semver(agent_version) >= _semver(MIN_AUTO_UPDATE_FROM)


def _read_agent_release_meta() -> Dict[str, Any]:
    """Read print_agent_version.json and confirm HisobchiPrintAgent.exe exists."""
    meta: Dict[str, Any] = {}
    if AGENT_VERSION_PATH.is_file():
        try:
            raw = json.loads(AGENT_VERSION_PATH.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                meta = raw
        except Exception:
            meta = {}
    has_exe = AGENT_EXE_PATH.is_file()
    sha256 = str(meta.get("sha256") or "").strip().lower()
    size_bytes = int(meta.get("size_bytes") or 0)
    if has_exe:
        st = AGENT_EXE_PATH.stat()
        size_bytes = int(st.st_size)
        if not sha256:
            h = hashlib.sha256()
            with AGENT_EXE_PATH.open("rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
            sha256 = h.hexdigest()
    return {
        "available": bool(has_exe and sha256 and str(meta.get("version") or "").strip()),
        "version": str(meta.get("version") or "").strip(),
        "sha256": sha256,
        "size_bytes": size_bytes,
        "built_at": str(meta.get("built_at") or "").strip(),
    }


def _hash_token(raw: str) -> str:
    return hashlib.sha256((raw or "").encode("utf-8")).hexdigest()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_json_list(raw: str) -> List[Any]:
    try:
        val = json.loads(raw or "[]")
        return val if isinstance(val, list) else []
    except Exception:
        return []


def _pick_default_xp365b(printers: List[str], preferred: str = "") -> str:
    if preferred and preferred in printers:
        return preferred
    for p in printers:
        low = p.lower()
        if "365" in low or "xprinter" in low or "xp-" in low or "label" in low or "tsc" in low:
            return p
    return printers[0] if printers else preferred


def _parse_json_dict(raw: str) -> Dict[str, Any]:
    try:
        val = json.loads(raw or "{}")
        return val if isinstance(val, dict) else {}
    except Exception:
        return {}


def _serialize_custom_template(tpl: PrintLabelTemplate) -> Dict[str, Any]:
    cfg = normalize_layout_config(_parse_json_dict(tpl.config_json))
    return {
        "id": int(tpl.id),
        "slug": tpl.slug,
        "name": tpl.name,
        "description": f"Shaxsiy {float(tpl.width_mm):g}×{float(tpl.height_mm):g} mm",
        "width_mm": float(tpl.width_mm),
        "height_mm": float(tpl.height_mm),
        "rotation": int(tpl.rotation or 0),
        "gap_mm": float(tpl.gap_mm or 2.0),
        "show_article": bool(cfg.get("show_article", True)),
        "is_default": False,
        "is_custom": True,
        "config": cfg,
    }


def _serialize_station(st: PrintStation) -> Dict[str, Any]:
    now = _utcnow()
    last = _as_utc(st.last_seen_at)
    seen_sec = int(max(0, (now - last).total_seconds())) if last else None
    online = seen_sec is not None and seen_sec <= _STATION_ONLINE_TTL_SEC
    printers = [str(x) for x in _parse_json_list(st.printers_json) if str(x).strip()]
    return {
        "id": int(st.id),
        "name": st.name,
        "online": online,
        "last_seen_seconds": seen_sec,
        "last_seen_at": format_local_dt(st.last_seen_at, "%d.%m.%Y %H:%M:%S") if st.last_seen_at else None,
        "printers": printers,
        "selected_printer": st.selected_printer or "",
        "default_template": st.default_template or "58x40",
        "os_info": st.os_info or "",
        "agent_version": st.agent_version or "",
    }


def _serialize_job(job: PrintJob, station_name: str = "") -> Dict[str, Any]:
    items = _parse_json_list(job.items_json)
    return {
        "id": int(job.id),
        "station_id": int(job.station_id),
        "station_name": station_name,
        "printer_name": job.printer_name or "",
        "template_slug": job.template_slug or "58x40",
        "width_mm": float(job.width_mm or 58.0),
        "height_mm": float(job.height_mm or 40.0),
        "rotation": int(job.rotation or 0),
        "gap_mm": float(job.gap_mm or 2.0),
        "items": items,
        "total_labels": int(job.total_labels or 0),
        "status": job.status or "pending",
        "error_message": job.error_message or "",
        "created_by_name": job.created_by_name or "",
        "created_at": format_local_dt(job.created_at, "%d.%m.%Y %H:%M:%S") if job.created_at else "",
        "completed_at": format_local_dt(job.completed_at, "%d.%m.%Y %H:%M:%S") if job.completed_at else None,
    }


# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------


class PairCodeCreateRequest(BaseModel):
    station_name: str = Field(default="", max_length=120)


class StationUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    selected_printer: Optional[str] = Field(default=None, max_length=250)
    default_template: Optional[str] = Field(default=None, max_length=32)


class PrintItemInput(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    price: float = Field(default=0, ge=0)
    barcode: str = Field(default="", max_length=64)
    sku: str = Field(default="", max_length=64)
    qty: int = Field(default=1, ge=1, le=500)


class LabelPreviewRequest(BaseModel):
    name: str = Field(default="Tovuq qazi | Казы из курицы", max_length=200)
    price: float = Field(default=97000, ge=0)
    barcode: str = Field(default="2100026000001", max_length=64)
    sku: str = Field(default="10029", max_length=64)
    template_slug: str = Field(default="58x40", max_length=64)
    width_mm: Optional[float] = Field(default=None, ge=20, le=100)
    height_mm: Optional[float] = Field(default=None, ge=15, le=120)
    rotation: Optional[int] = Field(default=None)
    config: Optional[Dict[str, Any]] = None


class LabelTemplateCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    width_mm: float = Field(default=58.0, ge=20, le=100)
    height_mm: float = Field(default=40.0, ge=15, le=120)
    rotation: int = Field(default=0)
    gap_mm: float = Field(default=2.0, ge=0, le=10)
    config: Dict[str, Any] = Field(default_factory=dict)


class LabelTemplateUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    width_mm: Optional[float] = Field(default=None, ge=20, le=100)
    height_mm: Optional[float] = Field(default=None, ge=15, le=120)
    rotation: Optional[int] = Field(default=None)
    gap_mm: Optional[float] = Field(default=None, ge=0, le=10)
    config: Optional[Dict[str, Any]] = None


class PrintJobCreateRequest(BaseModel):
    station_id: int = Field(..., gt=0)
    printer_name: str = Field(default="", max_length=250)
    template_slug: str = Field(default="58x40", max_length=64)
    width_mm: Optional[float] = Field(default=None, ge=20, le=100)
    height_mm: Optional[float] = Field(default=None, ge=15, le=120)
    rotation: Optional[int] = Field(default=None)
    gap_mm: Optional[float] = Field(default=None, ge=0.0, le=10.0)
    config: Optional[Dict[str, Any]] = None
    items: List[PrintItemInput] = Field(..., min_length=1, max_length=100)


class AgentPairRequest(BaseModel):
    code: str = Field(..., min_length=4, max_length=16)
    pc_name: str = Field(default="Windows PC", max_length=120)
    printers: List[str] = Field(default_factory=list, max_length=64)
    selected_printer: str = Field(default="", max_length=250)
    os_info: str = Field(default="", max_length=120)
    agent_version: str = Field(default="1.0.0", max_length=32)


class AgentHeartbeatRequest(BaseModel):
    printers: List[str] = Field(default_factory=list, max_length=64)
    selected_printer: Optional[str] = Field(default=None, max_length=250)
    force_select: bool = False
    pc_name: Optional[str] = Field(default=None, max_length=120)
    os_info: Optional[str] = Field(default=None, max_length=120)
    agent_version: Optional[str] = Field(default=None, max_length=32)


class AgentCompleteRequest(BaseModel):
    job_id: int = Field(..., gt=0)
    ok: bool = True
    error_message: str = Field(default="", max_length=480)


# ---------------------------------------------------------------------------
# Router Factory
# ---------------------------------------------------------------------------


def create_print_router() -> APIRouter:
    router = APIRouter(prefix="/print", tags=["remote_print"])

    async def _get_agent_station(
        x_print_agent_token: Optional[str] = Header(default=None, alias="X-Print-Agent-Token"),
    ) -> PrintStation:
        raw = (x_print_agent_token or "").strip()
        if not raw:
            raise HTTPException(status_code=401, detail="X-Print-Agent-Token kerak")
        th = _hash_token(raw)
        async with db_session_mod.async_session_maker() as db:
            st = await db.scalar(select(PrintStation).where(PrintStation.token_hash == th))
        if st is None:
            raise HTTPException(status_code=401, detail="Agent tokeni yaroqsiz yoki o'chirilgan")
        return st

    # ── User-facing endpoints (Phone APK / Web Mini App / PC Browser) ──

    @router.get("/templates")
    async def list_print_templates(
        _user: AuthenticatedUser = Depends(get_current_user),
    ) -> dict:
        builtins = [{**t.to_dict(), "is_custom": False, "gap_mm": 2.0, "config": normalize_layout_config({}, default_show_article=t.show_article)} for t in LABEL_TEMPLATES]
        async with db_session_mod.async_session_maker() as db:
            custom_rows = list(
                (await db.scalars(select(PrintLabelTemplate).order_by(PrintLabelTemplate.id.asc()))).all()
            )
        return {
            "templates": builtins + [_serialize_custom_template(r) for r in custom_rows],
            "fonts": list(LABEL_FONTS),
        }

    @router.post("/templates")
    async def create_print_template(
        payload: LabelTemplateCreateRequest,
        user: AuthenticatedUser = Depends(require_write_user),
    ) -> dict:
        cfg = normalize_layout_config(payload.config)
        slug = f"custom-{secrets.token_hex(4)}"
        async with db_session_mod.async_session_maker() as db:
            tpl = PrintLabelTemplate(
                slug=slug,
                name=payload.name.strip(),
                width_mm=float(payload.width_mm),
                height_mm=float(payload.height_mm),
                rotation=90 if int(payload.rotation or 0) == 90 else 0,
                gap_mm=float(payload.gap_mm),
                config_json=json.dumps(cfg, ensure_ascii=False),
                created_by=user.user_id,
            )
            db.add(tpl)
            await db.commit()
            await db.refresh(tpl)
        return {"ok": True, "template": _serialize_custom_template(tpl)}

    @router.patch("/templates/{template_id}")
    async def update_print_template(
        template_id: int,
        payload: LabelTemplateUpdateRequest,
        _user: AuthenticatedUser = Depends(require_write_user),
    ) -> dict:
        async with db_session_mod.async_session_maker() as db:
            tpl = await db.get(PrintLabelTemplate, template_id)
            if tpl is None:
                raise HTTPException(status_code=404, detail="Shablon topilmadi")
            if payload.name is not None:
                tpl.name = payload.name.strip()
            if payload.width_mm is not None:
                tpl.width_mm = float(payload.width_mm)
            if payload.height_mm is not None:
                tpl.height_mm = float(payload.height_mm)
            if payload.rotation is not None:
                tpl.rotation = 90 if int(payload.rotation) == 90 else 0
            if payload.gap_mm is not None:
                tpl.gap_mm = float(payload.gap_mm)
            if payload.config is not None:
                merged = {**_parse_json_dict(tpl.config_json), **payload.config}
                tpl.config_json = json.dumps(normalize_layout_config(merged), ensure_ascii=False)
            await db.commit()
            await db.refresh(tpl)
        return {"ok": True, "template": _serialize_custom_template(tpl)}

    @router.delete("/templates/{template_id}")
    async def delete_print_template(
        template_id: int,
        _user: AuthenticatedUser = Depends(require_write_user),
    ) -> dict:
        async with db_session_mod.async_session_maker() as db:
            tpl = await db.get(PrintLabelTemplate, template_id)
            if tpl is None:
                raise HTTPException(status_code=404, detail="Shablon topilmadi")
            await db.delete(tpl)
            await db.commit()
        return {"ok": True, "deleted_id": template_id}

    @router.get("/stations")
    async def list_print_stations(
        _user: AuthenticatedUser = Depends(get_current_user),
    ) -> dict:
        async with db_session_mod.async_session_maker() as db:
            rows = list(
                (await db.scalars(select(PrintStation).order_by(PrintStation.id.asc()))).all()
            )
        return {"stations": [_serialize_station(r) for r in rows]}

    @router.post("/stations/pair-code")
    async def create_station_pair_code(
        payload: PairCodeCreateRequest,
        user: AuthenticatedUser = Depends(require_write_user),
    ) -> dict:
        now = _utcnow()
        expires = now + timedelta(minutes=_PAIR_CODE_TTL_MIN)
        code = ""
        async with db_session_mod.async_session_maker() as db:
            for _ in range(10):
                cand = f"{secrets.randbelow(900000) + 100000}"
                exists = await db.get(PrintPairCode, cand)
                if exists is None:
                    code = cand
                    break
            if not code:
                code = f"{secrets.randbelow(90000000) + 10000000}"
            db.add(
                PrintPairCode(
                    code=code,
                    station_name=payload.station_name.strip(),
                    created_by=user.user_id,
                    expires_at=expires,
                    used=False,
                )
            )
            await db.commit()
        server_url = (get_settings().API_PUBLIC_URL or "").strip().rstrip("/")
        return {
            "ok": True,
            "code": code,
            "expires_in_sec": _PAIR_CODE_TTL_MIN * 60,
            "server_url": server_url,
            "message": f"🔗 6 xonali ulash kodi tayyor: {code} ({_PAIR_CODE_TTL_MIN} daqiqa amal qiladi)",
        }

    @router.patch("/stations/{station_id}")
    async def update_print_station(
        station_id: int,
        payload: StationUpdateRequest,
        _user: AuthenticatedUser = Depends(require_write_user),
    ) -> dict:
        async with db_session_mod.async_session_maker() as db:
            st = await db.get(PrintStation, station_id)
            if st is None:
                raise HTTPException(status_code=404, detail="Printer kompyuteri topilmadi")
            if payload.name is not None:
                st.name = payload.name.strip()
            if payload.selected_printer is not None:
                st.selected_printer = payload.selected_printer.strip()
            if payload.default_template is not None:
                st.default_template = payload.default_template.strip() or "58x40"
            await db.commit()
            await db.refresh(st)
        return {"ok": True, "station": _serialize_station(st)}

    @router.delete("/stations/{station_id}")
    async def delete_print_station(
        station_id: int,
        _user: AuthenticatedUser = Depends(require_write_user),
    ) -> dict:
        async with db_session_mod.async_session_maker() as db:
            st = await db.get(PrintStation, station_id)
            if st is None:
                raise HTTPException(status_code=404, detail="Printer kompyuteri topilmadi")
            await db.delete(st)
            await db.commit()
        return {"ok": True, "deleted_id": station_id}

    async def _resolve_template_for_render(
        template_slug: str,
        width_mm: Optional[float],
        height_mm: Optional[float],
        rotation: Optional[int],
        gap_mm: Optional[float] = None,
        inline_config: Optional[Dict[str, Any]] = None,
    ) -> tuple[str, float, float, int, float, Optional[Dict[str, Any]]]:
        custom_tpl: Optional[PrintLabelTemplate] = None
        if template_slug and template_slug.startswith("custom-"):
            async with db_session_mod.async_session_maker() as db:
                custom_tpl = await db.scalar(
                    select(PrintLabelTemplate).where(PrintLabelTemplate.slug == template_slug)
                )
        if custom_tpl is not None:
            w = float(width_mm) if (width_mm and width_mm > 0) else float(custom_tpl.width_mm)
            h = float(height_mm) if (height_mm and height_mm > 0) else float(custom_tpl.height_mm)
            rot = int(rotation) if rotation is not None else int(custom_tpl.rotation or 0)
            gap = float(gap_mm) if gap_mm is not None else float(custom_tpl.gap_mm or 2.0)
            cfg = _parse_json_dict(custom_tpl.config_json)
            if inline_config:
                cfg = {**cfg, **inline_config}
            return custom_tpl.slug, w, h, (90 if rot == 90 else 0), gap, normalize_layout_config(cfg)

        slug, w, h, rot, default_show_art = resolve_template_dims(template_slug, width_mm, height_mm, rotation)
        gap = float(gap_mm) if gap_mm is not None else 2.0
        return (
            slug,
            w,
            h,
            rot,
            gap,
            (normalize_layout_config(inline_config, default_show_article=default_show_art) if inline_config else None),
        )

    @router.post("/preview")
    async def preview_price_label(
        payload: LabelPreviewRequest,
        _user: AuthenticatedUser = Depends(get_current_user),
    ) -> Response:
        slug, w_mm, h_mm, rot, _gap, cfg = await _resolve_template_for_render(
            payload.template_slug,
            payload.width_mm,
            payload.height_mm,
            payload.rotation,
            inline_config=payload.config,
        )
        png = await asyncio.to_thread(
            render_price_label_png,
            name=payload.name,
            price=payload.price,
            barcode=payload.barcode,
            sku=payload.sku,
            template_slug=slug,
            width_mm=w_mm,
            height_mm=h_mm,
            rotation=rot,
            layout_config=cfg,
        )
        return Response(content=png, media_type="image/png")

    @router.post("/jobs")
    async def create_print_job(
        payload: PrintJobCreateRequest,
        user: AuthenticatedUser = Depends(require_write_user),
    ) -> dict:
        slug, w_mm, h_mm, rot, gap_mm, resolved_cfg = await _resolve_template_for_render(
            payload.template_slug,
            payload.width_mm,
            payload.height_mm,
            payload.rotation,
            gap_mm=payload.gap_mm,
            inline_config=payload.config,
        )
        items_list = [
            {
                "name": it.name.strip(),
                "price": float(it.price),
                "barcode": it.barcode.strip(),
                "sku": it.sku.strip(),
                "qty": int(it.qty),
            }
            for it in payload.items
        ]
        total_labels = sum(it["qty"] for it in items_list)
        if total_labels > 1000:
            raise HTTPException(status_code=400, detail="Bitta buyruqda ko'pi bilan 1000 ta etiketka bo'lishi mumkin")

        async with db_session_mod.async_session_maker() as db:
            st = await db.get(PrintStation, payload.station_id)
            if st is None:
                raise HTTPException(status_code=404, detail="Tanlangan kompyuter topilmadi")
            target_printer = payload.printer_name.strip() or (st.selected_printer or "").strip()
            if not target_printer:
                printers = [str(x) for x in _parse_json_list(st.printers_json) if str(x).strip()]
                target_printer = _pick_default_xp365b(printers)
            if not target_printer:
                raise HTTPException(
                    status_code=400,
                    detail="Kompyuterda USB printer tanlanmagan. Agentda yoki sozlamada printerni tanlang.",
                )

            job = PrintJob(
                station_id=st.id,
                printer_name=target_printer,
                template_slug=slug,
                width_mm=w_mm,
                height_mm=h_mm,
                rotation=rot,
                gap_mm=gap_mm,
                layout_config_json=json.dumps(resolved_cfg, ensure_ascii=False) if resolved_cfg else "",
                items_json=json.dumps(items_list, ensure_ascii=False),
                total_labels=total_labels,
                status="pending",
                created_by=user.user_id,
                created_by_name=getattr(user, "label", "") or str(user.user_id),
            )
            db.add(job)
            await db.commit()
            await db.refresh(job)
            st_name = st.name
            st_online = _serialize_station(st)["online"]

        return {
            "ok": True,
            "station_online": st_online,
            "job": _serialize_job(job, station_name=st_name),
            "message": (
                f"🖨 {total_labels} ta etiketka «{target_printer}» ga yuborildi!"
                if st_online
                else f"⏳ {total_labels} ta etiketka navbatga qo'yildi ({st_name} yoqilishi bilan chop etiladi)"
            ),
        }

    @router.get("/jobs")
    async def list_print_jobs(
        station_id: Optional[int] = Query(default=None),
        limit: int = Query(default=25, ge=1, le=100),
        _user: AuthenticatedUser = Depends(get_current_user),
    ) -> dict:
        async with db_session_mod.async_session_maker() as db:
            stmt = select(PrintJob).order_by(desc(PrintJob.id)).limit(limit)
            if station_id:
                stmt = stmt.where(PrintJob.station_id == station_id)
            jobs = list((await db.scalars(stmt)).all())
            st_map = {
                int(s.id): s.name
                for s in (await db.scalars(select(PrintStation))).all()
            }
        return {"jobs": [_serialize_job(j, station_name=st_map.get(int(j.station_id), "")) for j in jobs]}

    @router.post("/jobs/{job_id}/retry")
    async def retry_print_job(
        job_id: int,
        _user: AuthenticatedUser = Depends(require_write_user),
    ) -> dict:
        async with db_session_mod.async_session_maker() as db:
            job = await db.get(PrintJob, job_id)
            if job is None:
                raise HTTPException(status_code=404, detail="Print buyrug'i topilmadi")
            job.status = "pending"
            job.error_message = ""
            job.claimed_at = None
            job.completed_at = None
            await db.commit()
            await db.refresh(job)
            st = await db.get(PrintStation, job.station_id)
            st_name = st.name if st else ""
        return {"ok": True, "job": _serialize_job(job, station_name=st_name)}

    # ── Windows Print Agent endpoints ──

    @router.post("/agent/pair")
    async def agent_pair_station(
        payload: AgentPairRequest,
        request: Request,
    ) -> dict:
        check_rate_limit("print_pair", extract_client_ip(request), max_hits=15, window_seconds=60)
        code_clean = payload.code.strip()
        now = _utcnow()
        async with db_session_mod.async_session_maker() as db:
            pair = await db.get(PrintPairCode, code_clean)
            if pair is None or pair.used:
                raise HTTPException(status_code=400, detail="Ulash kodi noto'g'ri yoki allaqachon ishlatilgan")
            exp = _as_utc(pair.expires_at)
            if exp is not None and exp < now:
                raise HTTPException(status_code=400, detail="Ulash kodi muddati tugagan. Yangi kod oling.")

            printers = [p.strip() for p in payload.printers if p and p.strip()]
            selected = _pick_default_xp365b(printers, payload.selected_printer.strip())
            raw_token = "hp_" + secrets.token_urlsafe(32)
            station_name = (pair.station_name or payload.pc_name or "Windows PC").strip()

            st = PrintStation(
                name=station_name,
                token_hash=_hash_token(raw_token),
                printers_json=json.dumps(printers, ensure_ascii=False),
                selected_printer=selected,
                default_template="58x40",
                os_info=payload.os_info.strip(),
                agent_version=payload.agent_version.strip(),
                last_seen_at=now,
            )
            pair.used = True
            db.add(st)
            await db.commit()
            await db.refresh(st)

        return {
            "ok": True,
            "station_id": int(st.id),
            "station_name": st.name,
            "agent_token": raw_token,
            "selected_printer": st.selected_printer,
        }

    @router.post("/agent/heartbeat")
    async def agent_heartbeat(
        payload: AgentHeartbeatRequest,
        station: PrintStation = Depends(_get_agent_station),
    ) -> dict:
        now = _utcnow()
        printers = [p.strip() for p in payload.printers if p and p.strip()]
        async with db_session_mod.async_session_maker() as db:
            st = await db.get(PrintStation, station.id)
            if st is None:
                raise HTTPException(status_code=401, detail="Station o'chirilgan")
            st.last_seen_at = now
            if printers:
                st.printers_json = json.dumps(printers, ensure_ascii=False)
            if payload.force_select and payload.selected_printer is not None:
                st.selected_printer = payload.selected_printer.strip()
            elif not st.selected_printer and printers:
                st.selected_printer = _pick_default_xp365b(
                    printers, (payload.selected_printer or "").strip()
                )
            if payload.os_info:
                st.os_info = payload.os_info.strip()
            if payload.agent_version:
                st.agent_version = payload.agent_version.strip()

            pending_count = int(
                (
                    await db.scalar(
                        select(func.count(PrintJob.id)).where(
                            PrintJob.station_id == st.id,
                            PrintJob.status == "pending",
                        )
                    )
                )
                or 0
            )
            await db.commit()
            selected = st.selected_printer or ""
            st_name = st.name

        return {
            "ok": True,
            "station_id": int(station.id),
            "station_name": st_name,
            "selected_printer": selected,
            "pending_count": pending_count,
        }

    @router.post("/agent/claim")
    async def agent_claim_next_job(
        station: PrintStation = Depends(_get_agent_station),
    ) -> dict:
        now = _utcnow()
        async with db_session_mod.async_session_maker() as db:
            st = await db.get(PrintStation, station.id)
            if st is None:
                raise HTTPException(status_code=401, detail="Station o'chirilgan")
            st.last_seen_at = now

            # Auto-recover jobs stuck in 'printing' > 120s (e.g. PC rebooted mid-print)
            stale_cutoff = now - timedelta(seconds=120)
            stale_jobs = list(
                (
                    await db.scalars(
                        select(PrintJob).where(
                            PrintJob.station_id == st.id,
                            PrintJob.status == "printing",
                            PrintJob.claimed_at.is_not(None),
                            PrintJob.claimed_at < stale_cutoff,
                        )
                    )
                ).all()
            )
            for sj in stale_jobs:
                sj.status = "error"
                sj.error_message = "Agent qayta ishga tushdi — qayta urinish tugmasini bosing"
                sj.completed_at = now

            job = await db.scalar(
                select(PrintJob)
                .where(
                    PrintJob.station_id == st.id,
                    PrintJob.status == "pending",
                )
                .order_by(PrintJob.id.asc())
                .limit(1)
            )
            if job is None:
                await db.commit()
                return {"ok": True, "job": None}

            job.status = "printing"
            job.claimed_at = now
            if not job.printer_name and st.selected_printer:
                job.printer_name = st.selected_printer
            await db.commit()
            await db.refresh(job)

            items = _parse_json_list(job.items_json)
            job_data = _serialize_job(job, station_name=st.name)
            layout_cfg = None
            job_saved_cfg = _parse_json_dict(getattr(job, "layout_config_json", "") or "")
            if job.template_slug and job.template_slug.startswith("custom-"):
                ctpl = await db.scalar(
                    select(PrintLabelTemplate).where(PrintLabelTemplate.slug == job.template_slug)
                )
                if ctpl is not None:
                    merged = {**_parse_json_dict(ctpl.config_json), **job_saved_cfg}
                    layout_cfg = normalize_layout_config(merged)
            elif job_saved_cfg:
                _, _, _, _, default_show_art = resolve_template_dims(
                    job.template_slug, float(job.width_mm), float(job.height_mm), int(job.rotation or 0)
                )
                layout_cfg = normalize_layout_config(job_saved_cfg, default_show_article=default_show_art)
            tspl_bytes = await asyncio.to_thread(
                build_tspl_job_payload,
                items,
                template_slug=job.template_slug,
                width_mm=float(job.width_mm),
                height_mm=float(job.height_mm),
                rotation=int(job.rotation or 0),
                gap_mm=float(job.gap_mm or 2.0),
                layout_config=layout_cfg,
            )
            job_data["tspl_base64"] = base64.b64encode(tspl_bytes).decode("ascii")
            return {"ok": True, "job": job_data}

    @router.post("/agent/complete")
    async def agent_complete_job(
        payload: AgentCompleteRequest,
        station: PrintStation = Depends(_get_agent_station),
    ) -> dict:
        now = _utcnow()
        async with db_session_mod.async_session_maker() as db:
            job = await db.get(PrintJob, payload.job_id)
            if job is None or int(job.station_id) != int(station.id):
                raise HTTPException(status_code=404, detail="Print buyrug'i topilmadi")
            job.status = "done" if payload.ok else "error"
            job.error_message = "" if payload.ok else (payload.error_message or "Printer xatoligi")[:480]
            job.completed_at = now
            st = await db.get(PrintStation, station.id)
            if st is not None:
                st.last_seen_at = now
            await db.commit()
        return {"ok": True, "job_id": payload.job_id, "status": "done" if payload.ok else "error"}

    @router.get("/agent/version")
    async def agent_check_version(
        station: PrintStation = Depends(_get_agent_station),
    ) -> dict:
        meta = await asyncio.to_thread(_read_agent_release_meta)
        cur = (station.agent_version or "").strip()
        if meta.get("available") and not agent_can_self_update(cur):
            newer = _semver(meta.get("version") or "") > _semver(cur)
            logger.info(
                "Print agent update withheld: station=%s version=%r (manual reinstall needed for %s)",
                station.id, cur, meta.get("version"),
            )
            return {
                "ok": True,
                **meta,
                "available": False,
                "manual_update_required": bool(newer),
                "min_auto_update_from": MIN_AUTO_UPDATE_FROM,
            }
        logger.info(
            "Print agent version check: station=%s version=%r latest=%s", station.id, cur, meta.get("version")
        )
        return {"ok": True, **meta, "manual_update_required": False, "min_auto_update_from": MIN_AUTO_UPDATE_FROM}

    @router.get("/agent/download")
    async def agent_download_exe(
        station: PrintStation = Depends(_get_agent_station),
    ) -> FileResponse:
        logger.info("Print agent download: station=%s version=%r", station.id, station.agent_version)
        if not AGENT_EXE_PATH.is_file():
            raise HTTPException(status_code=404, detail="Print Agent .exe serverda topilmadi")
        return FileResponse(
            path=AGENT_EXE_PATH,
            filename="HisobchiPrintAgent.exe",
            media_type="application/octet-stream",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @router.get("/agent/installer")
    async def user_download_agent_installer(
        _user: AuthenticatedUser = Depends(require_write_user),
    ) -> FileResponse:
        if not AGENT_EXE_PATH.is_file():
            raise HTTPException(status_code=404, detail="Print Agent .exe serverda topilmadi")
        return FileResponse(
            path=AGENT_EXE_PATH,
            filename="HisobchiPrintAgent.exe",
            media_type="application/octet-stream",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    return router
