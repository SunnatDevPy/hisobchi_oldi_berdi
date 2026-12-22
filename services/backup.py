"""Database backups (JSON + gzip + optional PBKDF2-Fernet encryption) sent to admins several times a day."""

from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import io
import json
import logging
import os
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.types import BufferedInputFile
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from sqlalchemy import select

from config import get_settings
from database.crud import get_app_setting, set_app_setting
from database.models import Base
from database.session import async_session_maker

logger = logging.getLogger("hisobot_bot.backup")

# Local (settings.TIMEZONE) times: every ~4 h while the shop works, plus the end of the day.
BACKUP_TIMES = ((12, 0), (16, 0), (20, 0), (23, 30))
# Pauses between attempts when a scheduled backup could not be sent.
RETRY_DELAYS_SEC = (120, 300, 600, 600, 600)
# app_settings key: ISO time of the last slot that was delivered (lets a restart catch up).
LAST_SLOT_KEY = "backup_last_slot"
MAX_TELEGRAM_FILE = 49 * 1024 * 1024
ENC_MAGIC = b"HENC1"
SALT_LEN = 16


def _json_default(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _derive_fernet_key(password: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=390_000,
    )
    return base64.urlsafe_b64encode(kdf.derive(password.encode("utf-8")))


def encrypt_backup_bytes(raw_gz: bytes, password: str) -> bytes:
    """Encrypt gzip backup payload using PBKDF2-HMAC-SHA256 + Fernet (AES-128-CBC + HMAC)."""
    salt = os.urandom(SALT_LEN)
    token = Fernet(_derive_fernet_key(password, salt)).encrypt(raw_gz)
    return ENC_MAGIC + salt + token


def decrypt_backup_bytes(blob: bytes, password: str) -> bytes:
    """Decrypt backup bytes created by ``encrypt_backup_bytes``."""
    if not blob.startswith(ENC_MAGIC):
        return blob
    salt = blob[len(ENC_MAGIC) : len(ENC_MAGIC) + SALT_LEN]
    token = blob[len(ENC_MAGIC) + SALT_LEN :]
    return Fernet(_derive_fernet_key(password, salt)).decrypt(token)


async def build_backup_bytes(session_maker_override=None) -> bytes:
    """Dump all persistent tables (excluding transient FSM states) to gzip-compressed JSON."""
    dump: dict[str, list[dict[str, Any]]] = {}
    maker = session_maker_override or async_session_maker
    async with maker() as db:
        for table in Base.metadata.sorted_tables:
            if table.name == "fsm_states":
                continue
            result = await db.execute(select(table))
            dump[table.name] = [dict(row._mapping) for row in result]
    payload = json.dumps(
        {"created_at": datetime.now(ZoneInfo(get_settings().TIMEZONE)).isoformat(), "tables": dump},
        ensure_ascii=False,
        default=_json_default,
    ).encode("utf-8")
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as gz:
        gz.write(payload)
    return buf.getvalue()


async def send_backup(
    bot: Bot,
    chat_ids: list[int] | None = None,
    session_maker_override=None,
    silent: bool = False,
) -> bool:
    """Send a fresh (optionally encrypted) backup file to admins' private chats."""
    settings = get_settings()
    targets = chat_ids or settings.admin_id_list
    if not targets:
        logger.warning("Backup skipped: ADMIN_IDS is empty.")
        return False
    raw_gz = await build_backup_bytes(session_maker_override=session_maker_override)
    pwd = (settings.BACKUP_PASSWORD or "").strip()
    if pwd:
        data = encrypt_backup_bytes(raw_gz, pwd)
        ext = "json.gz.enc"
        caption_prefix = "🔐 Shifrlangan baza zaxirasi"
    else:
        data = raw_gz
        ext = "json.gz"
        caption_prefix = "💾 Baza zaxirasi (parolsiz)"

    if len(data) > MAX_TELEGRAM_FILE:
        for cid in targets:
            await bot.send_message(cid, "⚠️ Backup fayli Telegram limitidan katta, yuborilmadi.")
        return False

    stamp = datetime.now(ZoneInfo(settings.TIMEZONE)).strftime("%Y-%m-%d_%H%M")
    sent = False
    for cid in targets:
        try:
            await bot.send_document(
                cid,
                BufferedInputFile(data, filename=f"hisobchi_backup_{stamp}.{ext}"),
                caption=f"{caption_prefix} ({stamp}). Shaxsiy saqlang, hech kimga yubormang.",
                disable_notification=silent,
            )
            sent = True
        except Exception:
            logger.exception("Backup send failed for %s", cid)
    return sent


def _slots_around(now: datetime) -> tuple[datetime, datetime]:
    """Return (latest slot at or before ``now``, next slot after ``now``)."""
    slots = sorted(
        (now + timedelta(days=shift)).replace(hour=h, minute=m, second=0, microsecond=0)
        for shift in (-1, 0, 1)
        for h, m in BACKUP_TIMES
    )
    return max(x for x in slots if x <= now), min(x for x in slots if x > now)


async def _alert_failure(bot: Bot, slot: datetime) -> None:
    for cid in get_settings().admin_id_list:
        try:
            await bot.send_message(
                cid,
                f"❌ Baza zaxirasi yuborilmadi ({slot:%d.%m %H:%M}).\n"
                "Bir necha marta urinib ko'rildi. Hozir olish uchun: /backup",
            )
        except Exception:
            logger.exception("Backup failure alert was not delivered to %s", cid)


async def run_scheduled_backup(bot: Bot, slot: datetime) -> bool:
    """Send the backup for ``slot``, retrying; alert the admins if every attempt fails."""
    silent = (slot.hour, slot.minute) != BACKUP_TIMES[-1]
    for delay in (*RETRY_DELAYS_SEC, None):
        try:
            if await send_backup(bot, silent=silent):
                async with async_session_maker() as db:
                    await set_app_setting(db, LAST_SLOT_KEY, slot.isoformat())
                logger.info("Scheduled backup for %s sent", slot.isoformat())
                return True
        except Exception:
            logger.exception("Scheduled backup attempt failed")
        if delay is not None:
            logger.warning("Backup for %s not sent, retrying in %s s", slot.isoformat(), delay)
            await asyncio.sleep(delay)
    await _alert_failure(bot, slot)
    return False


async def _slot_already_sent(slot: datetime) -> bool:
    async with async_session_maker() as db:
        raw = await get_app_setting(db, LAST_SLOT_KEY, "")
    try:
        return datetime.fromisoformat(raw) >= slot
    except (TypeError, ValueError):
        return False


async def backup_scheduler(bot: Bot) -> None:
    """Background loop: send a backup at every BACKUP_TIMES slot, catching up after a restart."""
    tz = ZoneInfo(get_settings().TIMEZONE)
    failed_slot: datetime | None = None
    while True:
        slot, upcoming = _slots_around(datetime.now(tz))
        try:
            if slot != failed_slot and not await _slot_already_sent(slot):
                if not await run_scheduled_backup(bot, slot):
                    failed_slot = slot
                continue
        except Exception:
            logger.exception("Backup scheduler step failed")
            await asyncio.sleep(60)
            continue
        await asyncio.sleep(max(1.0, (upcoming - datetime.now(tz)).total_seconds()))
