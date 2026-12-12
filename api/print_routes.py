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
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select

from api.auth import (
    AuthenticatedUser,
    check_rate_limit,
    extract_client_ip,
    get_current_user,
    require_write_user,
)
from config import get_settings
from database.crud import format_local_dt
from database.models import PrintJob, PrintPairCode, PrintStation
import database.session as db_session_mod
from services.label_renderer import (
    LABEL_TEMPLATES,
    build_tspl_job_payload,
    render_price_label_png,
    resolve_template_dims,
)

logger = logging.getLogger("hisobot_api.print")

_STATION_ONLINE_TTL_SEC = 30
_PAIR_CODE_TTL_MIN = 15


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
    template_slug: str = Field(default="58x40", max_length=32)
    width_mm: Optional[float] = Field(default=None, ge=20, le=100)
    height_mm: Optional[float] = Field(default=None, ge=15, le=120)
    rotation: Optional[int] = Field(default=None)


class PrintJobCreateRequest(BaseModel):
    station_id: int = Field(..., gt=0)
    printer_name: str = Field(default="", max_length=250)
    template_slug: str = Field(default="58x40", max_length=32)
    width_mm: Optional[float] = Field(default=None, ge=20, le=100)
    height_mm: Optional[float] = Field(default=None, ge=15, le=120)
    rotation: Optional[int] = Field(default=None)
    gap_mm: float = Field(default=2.0, ge=0.0, le=10.0)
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
        return {"templates": [t.to_dict() for t in LABEL_TEMPLATES]}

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

    @router.post("/preview")
    async def preview_price_label(
        payload: LabelPreviewRequest,
        _user: AuthenticatedUser = Depends(get_current_user),
    ) -> Response:
        png = await asyncio.to_thread(
            render_price_label_png,
            name=payload.name,
            price=payload.price,
            barcode=payload.barcode,
            sku=payload.sku,
            template_slug=payload.template_slug,
            width_mm=payload.width_mm,
            height_mm=payload.height_mm,
            rotation=payload.rotation,
        )
        return Response(content=png, media_type="image/png")

    @router.post("/jobs")
    async def create_print_job(
        payload: PrintJobCreateRequest,
        user: AuthenticatedUser = Depends(require_write_user),
    ) -> dict:
        slug, w_mm, h_mm, rot, _ = resolve_template_dims(
            payload.template_slug, payload.width_mm, payload.height_mm, payload.rotation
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
                gap_mm=float(payload.gap_mm),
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
            tspl_bytes = await asyncio.to_thread(
                build_tspl_job_payload,
                items,
                template_slug=job.template_slug,
                width_mm=float(job.width_mm),
                height_mm=float(job.height_mm),
                rotation=int(job.rotation or 0),
                gap_mm=float(job.gap_mm or 2.0),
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

    return router
