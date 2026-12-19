"""Shared Telegram Bot reference and group posting/sync helpers for the mobile REST API."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Optional

from aiogram import Bot, Dispatcher
from aiogram.types import BufferedInputFile, Update

from config import get_settings
from bot.handlers.wallet_nakladnoy import (
    _schedule_group_sync,
    _sync_nakladnoy_group_message,
    render_nakladnoy_group_caption,
)
from database.crud import (
    get_app_setting,
    get_group_config,
    get_nakladnoy,
    get_nakladnoy_session_seq,
    set_nakladnoy_group_message,
)
from database.models import NakladnoyPayment
from database.session import async_session_maker
from services.gemini_ai import compress_image_for_ocr


logger = logging.getLogger("hisobot_bot.api.deps")

APK_PHOTOS_DIR = Path("data/apk_photos")
APK_BINARY_PATH = Path("data/hisobchi.apk")
APK_VERSION_PATH = Path("data/apk_version.json")
_ACTIVE_BOT: Optional[Bot] = None
_GROUP_POST_LOCKS: dict[int, asyncio.Lock] = {}


def _get_group_post_lock(payment_id: int) -> asyncio.Lock:
    pid = int(payment_id)
    lock = _GROUP_POST_LOCKS.get(pid)
    if lock is None:
        if len(_GROUP_POST_LOCKS) > 2048:
            _GROUP_POST_LOCKS.clear()
        lock = asyncio.Lock()
        _GROUP_POST_LOCKS[pid] = lock
    return lock


def get_apk_version_metadata() -> dict:
    """Read current deployed APK version and build number from data/apk_version.json."""
    meta = {
        "version": "1.0.0",
        "build": 1,
        "full": "1.0.0+1",
        "built_at": "",
        "size_bytes": 0,
        "available": False,
    }
    if APK_VERSION_PATH.is_file():
        try:
            loaded = json.loads(APK_VERSION_PATH.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                meta["version"] = str(loaded.get("version") or meta["version"])
                meta["build"] = int(loaded.get("build") or meta["build"])
                meta["full"] = str(loaded.get("full") or f"{meta['version']}+{meta['build']}")
                meta["built_at"] = str(loaded.get("built_at") or "")
        except Exception:
            pass
    if APK_BINARY_PATH.is_file():
        st = APK_BINARY_PATH.stat()
        meta["size_bytes"] = int(st.st_size)
        meta["available"] = True
    return meta


_ACTIVE_DISPATCHER: Optional[Dispatcher] = None
_WEBHOOK_TASKS: set[asyncio.Task] = set()


def set_dispatcher(dp: Optional[Dispatcher]) -> None:
    """Register the dispatcher that handles webhook updates (webhook mode only)."""
    global _ACTIVE_DISPATCHER
    _ACTIVE_DISPATCHER = dp


def get_dispatcher() -> Optional[Dispatcher]:
    return _ACTIVE_DISPATCHER


def telegram_webhook_secret() -> str:
    """Secret Telegram sends in X-Telegram-Bot-Api-Secret-Token with every webhook call."""
    settings = get_settings()
    explicit = (settings.TELEGRAM_WEBHOOK_SECRET or "").strip()
    if explicit:
        return explicit
    return hashlib.sha256(f"hisobchi-webhook:{settings.BOT_TOKEN}".encode()).hexdigest()


def dispatch_webhook_update(dp: Dispatcher, bot: Bot, update: Update) -> None:
    """Handle an update in the background so Telegram gets its 200 immediately
    (handlers may wait on AI or group posts for many seconds)."""

    async def _run() -> None:
        try:
            await dp.feed_update(bot, update)
        except Exception:
            logger.exception("Webhook update %s failed", update.update_id)

    task = asyncio.create_task(_run())
    _WEBHOOK_TASKS.add(task)
    task.add_done_callback(_WEBHOOK_TASKS.discard)


def set_bot(bot: Optional[Bot]) -> None:
    """Register the active aiogram Bot instance so REST endpoints can post/edit group messages."""
    global _ACTIVE_BOT
    _ACTIVE_BOT = bot


def get_bot() -> Optional[Bot]:
    """Return the active aiogram Bot instance (or None in unit tests without a live bot)."""
    return _ACTIVE_BOT


_TG_NAME_CACHE: dict[int, str] = {}


async def telegram_display_name(user_id: Optional[int]) -> Optional[str]:
    """Best-effort Telegram full name for a user id (cached; None without a live bot)."""
    if not user_id:
        return None
    if int(user_id) in _TG_NAME_CACHE:
        return _TG_NAME_CACHE[int(user_id)]
    bot = get_bot()
    if bot is None:
        return None
    try:
        chat = await asyncio.wait_for(bot.get_chat(int(user_id)), timeout=4)
        name = str(
            getattr(chat, "full_name", None)
            or getattr(chat, "first_name", None)
            or getattr(chat, "username", None)
            or ""
        ).strip()
    except Exception:
        return None
    if name:
        _TG_NAME_CACHE[int(user_id)] = name
    return name or None


def get_local_photo_path(payment_id: int) -> Path:
    """Return deterministic local path for an APK-uploaded nakladnoy photo."""
    APK_PHOTOS_DIR.mkdir(parents=True, exist_ok=True)
    return APK_PHOTOS_DIR / f"nak_{int(payment_id)}.jpg"


def save_local_photo(payment_id: int, photo_bytes: bytes) -> Path:
    """Normalize (strip broken Xiaomi/MediaTek EXIF) and persist photo bytes to data/apk_photos/nak_<id>.jpg."""
    clean_bytes, _ = compress_image_for_ocr(photo_bytes, max_side=1600, quality=88)
    path = get_local_photo_path(payment_id)
    path.write_bytes(clean_bytes)
    return path


def has_local_photo(payment_id: int) -> bool:
    """Check whether a local APK photo file exists on disk for payment_id."""
    return get_local_photo_path(payment_id).is_file()


def get_local_return_photo_path(return_id: int) -> Path:
    """Return deterministic local path for an APK-uploaded supplier return photo."""
    APK_PHOTOS_DIR.mkdir(parents=True, exist_ok=True)
    return APK_PHOTOS_DIR / f"ret_{int(return_id)}.jpg"


def save_local_return_photo(return_id: int, photo_bytes: bytes) -> Path:
    """Normalize and persist supplier return photo bytes to data/apk_photos/ret_<id>.jpg."""
    clean_bytes, _ = compress_image_for_ocr(photo_bytes, max_side=1600, quality=88)
    path = get_local_return_photo_path(return_id)
    path.write_bytes(clean_bytes)
    return path


def has_local_return_photo(return_id: int) -> bool:
    """Check whether a local APK photo file exists on disk for return_id."""
    return get_local_return_photo_path(return_id).is_file()


async def cleanup_old_local_photos(max_age_days: Optional[int] = None) -> dict:
    """Delete local APK photos older than max_age_days ONLY if backed up on Telegram (photo_file_id) or deleted.

    Never deletes local-only (unbacked) active nakladnoy photos; on-demand views re-fetch
    Telegram-backed photos via GET /nakladnoy/{id}/photo seamlessly.
    """
    from sqlalchemy import select
    from config import get_settings

    days = int(
        get_settings().PHOTO_RETENTION_DAYS if max_age_days is None else max_age_days
    )
    if days <= 0 or not APK_PHOTOS_DIR.is_dir():
        return {"deleted": 0, "freed_bytes": 0, "kept_recent": 0, "kept_unbacked": 0}

    cutoff_ts = time.time() - (days * 86400)
    candidates: list[tuple[int, Path, int]] = []
    kept_recent = 0

    for fp in APK_PHOTOS_DIR.glob("nak_*.jpg"):
        if not fp.is_file():
            continue
        stem = fp.stem
        pid_str = stem[4:] if stem.startswith("nak_") else ""
        if not pid_str.isdigit():
            continue
        try:
            st = fp.stat()
        except OSError:
            continue
        if st.st_mtime >= cutoff_ts:
            kept_recent += 1
            continue
        candidates.append((int(pid_str), fp, int(st.st_size)))

    if not candidates:
        return {
            "deleted": 0,
            "freed_bytes": 0,
            "kept_recent": kept_recent,
            "kept_unbacked": 0,
        }

    pids = [pid for pid, _, _ in candidates]
    async with async_session_maker() as db:
        rows = (
            await db.execute(
                select(
                    NakladnoyPayment.id,
                    NakladnoyPayment.status,
                    NakladnoyPayment.photo_file_id,
                ).where(NakladnoyPayment.id.in_(pids))
            )
        ).all()
    row_map = {int(r[0]): (str(r[1] or ""), str(r[2] or "").strip()) for r in rows}

    deleted = 0
    freed_bytes = 0
    kept_unbacked = 0
    for pid, fp, fsize in candidates:
        info = row_map.get(pid)
        can_delete = (
            info is None
            or info[0] == "deleted"
            or bool(info[1])
        )
        if not can_delete:
            kept_unbacked += 1
            continue
        try:
            fp.unlink(missing_ok=True)
            deleted += 1
            freed_bytes += fsize
        except OSError:
            pass

    if deleted > 0:
        logger.info(
            "Cleaned %d old local photos (%.2f MB freed, %d recent kept, %d local-only kept)",
            deleted,
            freed_bytes / (1024 * 1024),
            kept_recent,
            kept_unbacked,
        )
    return {
        "deleted": deleted,
        "freed_bytes": freed_bytes,
        "kept_recent": kept_recent,
        "kept_unbacked": kept_unbacked,
    }


async def is_apk_group_post_enabled() -> bool:
    """Return True if `/apk` setting allows posting APK nakladnoys to the bound Telegram group."""
    async with async_session_maker() as db:
        val = await get_app_setting(db, "apk_post_to_group", "on")
    return (val or "on").strip().lower() != "off"


async def post_nakladnoy_to_telegram_group(
    payment_id: int,
    photo_bytes: Optional[bytes] = None,
    force: bool = False,
    replace_photo: bool = False,
) -> tuple[bool, str]:
    """Send a confirmed nakladnoy from APK to the bound Telegram Nakladnoy group.

    Serializes concurrent sends for the same ``payment_id`` so the second call sees
    ``group_chat_id``/``group_message_id`` and edits instead of posting a duplicate.
    """
    async with _get_group_post_lock(payment_id):
        return await _post_nakladnoy_to_telegram_group_locked(
            payment_id=payment_id,
            photo_bytes=photo_bytes,
            force=force,
            replace_photo=replace_photo,
        )


async def _post_nakladnoy_to_telegram_group_locked(
    payment_id: int,
    photo_bytes: Optional[bytes] = None,
    force: bool = False,
    replace_photo: bool = False,
) -> tuple[bool, str]:
    bot = get_bot()
    async with async_session_maker() as db:
        payment = await get_nakladnoy(db, payment_id)
        if payment is None or payment.status != "confirmed":
            return False, "Nakladnoy topilmadi"
        grp = await get_group_config(db, "nakladnoy")
        apk_toggle = await get_app_setting(db, "apk_post_to_group", "on")
        session_seq = await get_nakladnoy_session_seq(db, payment)

    if not force and (apk_toggle or "on").strip().lower() == "off":
        return False, "Botda APK guruhga yuborish o'chirilgan (/apk)"

    if grp is None or not grp.chat_id:
        return False, "Nakladnoy guruhi bog'lanmagan"

    if bot is None:
        return False, "Telegram bot ulanmagan"

    if photo_bytes is None and has_local_photo(payment_id):
        try:
            photo_bytes = get_local_photo_path(payment_id).read_bytes()
        except Exception:
            photo_bytes = None

    old_chat_id = payment.group_chat_id
    old_msg_id = payment.group_message_id
    has_existing_group_msg = bool(old_chat_id and old_msg_id)
    needs_photo_upgrade = bool(
        has_existing_group_msg and not payment.photo_file_id and photo_bytes
    )

    # If already posted to group with photo (or no photo available to upgrade), just sync caption/text
    if has_existing_group_msg and not replace_photo and not needs_photo_upgrade:
        ok, msg = await _sync_nakladnoy_group_message(
            bot, payment, tag="", session_seq=session_seq
        )
        return ok, msg

    if photo_bytes:
        photo_bytes, _ = await asyncio.to_thread(
            compress_image_for_ocr, photo_bytes, 1600, 88
        )

    caption = render_nakladnoy_group_caption(payment, tag="", session_seq=session_seq)
    try:
        tg_file_id: Optional[str] = None
        sent = None
        if photo_bytes:
            last_photo_exc: Optional[Exception] = None
            for attempt, backoff_sec in enumerate((0.8, 1.8, 0.0), start=1):
                try:
                    inp = BufferedInputFile(
                        photo_bytes, filename=f"nakladnoy_{payment.id}.jpg"
                    )
                    sent = await bot.send_photo(
                        chat_id=grp.chat_id,
                        photo=inp,
                        caption=caption,
                        parse_mode="HTML",
                    )
                    if getattr(sent, "photo", None):
                        tg_file_id = sent.photo[-1].file_id
                    break
                except Exception as photo_exc:
                    last_photo_exc = photo_exc
                    logger.warning(
                        "send_photo attempt %d/3 failed for payment_id=%s: %s",
                        attempt,
                        payment.id,
                        photo_exc,
                    )
                    if backoff_sec > 0:
                        await asyncio.sleep(backoff_sec)

            if sent is None:
                if has_existing_group_msg and (replace_photo or needs_photo_upgrade):
                    return (
                        False,
                        f"Rasmni guruhga yuborib bo'lmadi ({last_photo_exc}). Qayta urinib ko'ring.",
                    )
                logger.warning(
                    "send_photo exhausted 3 attempts for payment_id=%s (%s), falling back to text message",
                    payment.id,
                    last_photo_exc,
                )
                sent = await bot.send_message(
                    chat_id=grp.chat_id,
                    text=caption,
                    parse_mode="HTML",
                )
        elif payment.photo_file_id:
            sent = await bot.send_photo(
                chat_id=grp.chat_id,
                photo=payment.photo_file_id,
                caption=caption,
                parse_mode="HTML",
            )
        else:
            sent = await bot.send_message(
                chat_id=grp.chat_id,
                text=caption,
                parse_mode="HTML",
            )

        # Delete previous group message ONLY after replacement/photo-upgrade succeeds
        if has_existing_group_msg and (replace_photo or needs_photo_upgrade):
            try:
                await bot.delete_message(chat_id=old_chat_id, message_id=old_msg_id)
            except Exception:
                pass

        async with async_session_maker() as db:
            row = await get_nakladnoy(db, payment.id)
            if row is not None:
                row.group_chat_id = grp.chat_id
                row.group_message_id = sent.message_id
                if tg_file_id and (replace_photo or needs_photo_upgrade or not row.photo_file_id):
                    row.photo_file_id = tg_file_id
                await db.commit()
        return True, f"Guruhga yuborildi ({grp.title or grp.chat_id})"
    except Exception as exc:
        logger.warning("APK group post failed payment_id=%s: %s", payment.id, exc)
        return False, f"Guruhga yuborishda xatolik: {exc}"


def sync_existing_group_message(
    payment: NakladnoyPayment, tag: str = "✏️ [TAHRIRLANDI]"
) -> Optional[str]:
    """Schedule non-blocking group message caption/text update if bot is active."""
    bot = get_bot()
    if bot is None or not payment.group_chat_id or not payment.group_message_id:
        return None
    return _schedule_group_sync(bot, payment, tag=tag)
