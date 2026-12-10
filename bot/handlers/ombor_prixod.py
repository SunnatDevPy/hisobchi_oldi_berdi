"""Handlers for OKA Ombor Rulet invoice photo OCR -> YesPOS Artikul written report + 1-to-1 YesPOS import Excel.

Supports TWO modes:
1. Direct private-chat mode (``📦 Ombor Rulet`` button in More menu or ``/ombor`` command): drop any
   OKA warehouse delivery invoice photo directly into the bot and receive formatted text + ``.xlsx``.
2. Bound Ombor Rulet Telegram group auto-read mode (with 1-tap ON/OFF toggle + Excel ON/OFF toggle):
   whenever enabled and an invoice photo is posted in the bound ``ombor`` group, the bot replies with
   «⏳ Rasm qabul qilindi, jarayonda...», reads all items across the 6 Ombor categories + Holodes,
   deletes the temporary status reply, and sends the categorized written report + 1-to-1 YesPOS import ``.xlsx``
   without modifying daily cash sessions or supplier debts.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
import html
import io
import logging
from typing import Optional

from aiogram import F, Router
from aiogram.filters import BaseFilter, Command
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from bot.auth import can_write_role, deny_if_unauthorized, is_admin_role
from bot.handlers.settings_groups import get_bot_username
from bot.keyboards import (
    cancel_reply_keyboard,
    main_menu_keyboard,
    ombor_home_kb,
    prixod_recalc_kb,
)
from bot.states import OmborStates
from database.crud import get_app_setting, get_group_config, set_app_setting
from database.session import async_session_maker
from services.gemini_ai import GeminiRateLimitError, format_uzs
from services.ombor_prixod import (
    OmborPrixodResult,
    build_ombor_prixod_excel,
    extract_ombor_prixod_from_image,
    format_ombor_written_report,
)

router = Router(name="ombor_prixod")
logger = logging.getLogger("hisobot_bot.ombor_handler")

_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
_OMBOR_RECALC_ACTIVE: set[tuple[int, int]] = set()


async def _load_ombor_group_state() -> tuple[Optional[str], bool, bool, bool, bool, bool]:
    """Return ``(group_title_or_none, is_bound, auto_read_on, excel_on, text_on, barcode_on)``."""
    async with async_session_maker() as db:
        cfg = await get_group_config(db, "ombor")
        auto_val = await get_app_setting(db, "ombor_group_auto_read", "on")
        excel_val = await get_app_setting(db, "ombor_excel_enabled", "on")
        text_val = await get_app_setting(db, "ombor_text_enabled", "on")
        bc_val = await get_app_setting(db, "ombor_barcode_enabled", "off")
    bound = bool(cfg and cfg.chat_id)
    title = (cfg.title or str(cfg.chat_id)) if bound else None
    auto_on = (auto_val or "on").strip().lower() != "off"
    excel_on = (excel_val or "on").strip().lower() != "off"
    text_on = (text_val or "on").strip().lower() != "off"
    barcode_on = (bc_val or "off").strip().lower() == "on"
    return title, bound, auto_on, excel_on, text_on, barcode_on


def _render_ombor_prompt_text(
    group_title: Optional[str],
    bound: bool,
    auto_on: bool,
    excel_on: bool = True,
    text_on: bool = True,
    barcode_on: bool = False,
) -> str:
    grp_line = (
        f"🔗 Ombor Rulet guruhi: <b>{html.escape(group_title or '')}</b> "
        f"({'🟢 Avto-o‘qish YOQILGAN' if auto_on else '🔴 Avto-o‘qish O‘CHIQ'})"
        if bound
        else "🔗 Ombor Rulet guruhi: <i>Hali ulanmagan</i>"
    )
    out_line = (
        f"📝 Matn: <b>{'🟢 YOQILGAN' if text_on else '🔴 O‘CHIQ'}</b>  •  "
        f"📊 Excel (.xlsx): <b>{'🟢 YOQILGAN' if excel_on else '🔴 O‘CHIQ'}</b>  •  "
        f"🏷 Barcode: <b>{'🟢 YOQ' if barcode_on else '⚪ BO‘SH'}</b>"
    )
    return (
        "📦 <b>Ombor Rulet Prixod (OKA Nakladnoy → Artikul + Excel)</b>\n\n"
        "📸 OKA ombor nakladnoy rasmini shu yerga tashlang!\n"
        "AI jadvalni o'qib, <b>Mol / Qo'y / Ot / Tovuq go'sht mahsulotlar, Kolbasa, Oka tushonka va Holodes</b> "
        "kategoriyalaridagi YesPOS artikullari bilan:\n"
        "1️⃣ Kategoriya bo'yicha yozma ro'yxat (artikul, kg/dona, kelish va sotuv narxi)\n"
        "2️⃣ YesPOS importga 1 ga 1 tayyor <b>.xlsx</b> Excel faylini chiqarib beradi.\n"
        "<i>(Kassa va hisob-kitob balansiga ta'sir qilmaydi)</i>\n\n"
        f"{grp_line}\n"
        f"{out_line}"
    )


async def start_ombor_flow(
    message: Message, state: FSMContext, actor_id: Optional[int] = None
) -> None:
    """Enter waiting state for an OKA Ombor Rulet invoice photo in private chat."""
    uid = actor_id if actor_id is not None else (message.from_user.id if message.from_user else None)
    if not can_write_role(uid):
        await message.answer("🔒 Bu bo'lim faqat admin va kassir uchun.")
        return
    await state.set_state(OmborStates.waiting_ombor_photo)
    grp_title, bound, auto_on, excel_on, text_on, barcode_on = await _load_ombor_group_state()
    username = await get_bot_username(message.bot)
    await message.answer(
        _render_ombor_prompt_text(grp_title, bound, auto_on, excel_on, text_on, barcode_on),
        parse_mode="HTML",
        reply_markup=ombor_home_kb(
            is_admin=is_admin_role(uid),
            group_bound=bound,
            auto_read_on=auto_on,
            bot_username=username,
            excel_enabled=excel_on,
            text_enabled=text_on,
            barcode_enabled=barcode_on,
        ),
    )
    await message.answer(
        "👇 Ombor nakladnoy rasmini yuboring (yoki bekor qilish uchun pastdagi tugmani bosing):",
        reply_markup=cancel_reply_keyboard(),
    )


@router.message(Command("ombor"), F.chat.type == "private")
async def cmd_ombor(message: Message, state: FSMContext) -> None:
    await start_ombor_flow(message, state)


@router.callback_query(F.data == "ombor:toggle_auto")
async def cb_ombor_toggle_auto(cb: CallbackQuery) -> None:
    if await deny_if_unauthorized(cb, ("admin",)):
        return
    async with async_session_maker() as db:
        cur = await get_app_setting(db, "ombor_group_auto_read", "on")
        cur_on = (cur or "on").strip().lower() != "off"
        await set_app_setting(db, "ombor_group_auto_read", "off" if cur_on else "on")
    grp_title, bound, auto_on, excel_on, text_on, barcode_on = await _load_ombor_group_state()
    username = await get_bot_username(cb.bot)
    with suppress(Exception):
        await cb.message.edit_text(
            _render_ombor_prompt_text(grp_title, bound, auto_on, excel_on, text_on, barcode_on),
            parse_mode="HTML",
            reply_markup=ombor_home_kb(
                is_admin=True,
                group_bound=bound,
                auto_read_on=auto_on,
                bot_username=username,
                excel_enabled=excel_on,
                text_enabled=text_on,
                barcode_enabled=barcode_on,
            ),
        )
    await cb.answer(
        "🟢 Ombor guruhdan avto-o'qish YOQILDI!"
        if auto_on
        else "🔴 Ombor guruhdan avto-o'qish O'CHIRILDI!"
    )


@router.callback_query(F.data == "ombor:toggle_text")
async def cb_ombor_toggle_text(cb: CallbackQuery) -> None:
    if await deny_if_unauthorized(cb, ("admin",)):
        return
    async with async_session_maker() as db:
        cur_txt = (await get_app_setting(db, "ombor_text_enabled", "on") or "on").strip().lower() != "off"
        cur_xls = (await get_app_setting(db, "ombor_excel_enabled", "on") or "on").strip().lower() != "off"
        if cur_txt and not cur_xls:
            await cb.answer(
                "⚠️ Kamida bittasi (Matn yoki Excel) yoqilgan bo'lishi kerak!",
                show_alert=True,
            )
            return
        await set_app_setting(db, "ombor_text_enabled", "off" if cur_txt else "on")
    grp_title, bound, auto_on, excel_on, text_on, barcode_on = await _load_ombor_group_state()
    username = await get_bot_username(cb.bot)
    with suppress(Exception):
        await cb.message.edit_text(
            _render_ombor_prompt_text(grp_title, bound, auto_on, excel_on, text_on, barcode_on),
            parse_mode="HTML",
            reply_markup=ombor_home_kb(
                is_admin=True,
                group_bound=bound,
                auto_read_on=auto_on,
                bot_username=username,
                excel_enabled=excel_on,
                text_enabled=text_on,
                barcode_enabled=barcode_on,
            ),
        )
    await cb.answer(
        "🟢 Ombor Matn hisob YOQILDI!"
        if text_on
        else "🔴 Ombor Matn hisob O'CHIRILDI (faqat Excel)!"
    )


@router.callback_query(F.data == "ombor:toggle_excel")
async def cb_ombor_toggle_excel(cb: CallbackQuery) -> None:
    if await deny_if_unauthorized(cb, ("admin",)):
        return
    async with async_session_maker() as db:
        cur_xls = (await get_app_setting(db, "ombor_excel_enabled", "on") or "on").strip().lower() != "off"
        cur_txt = (await get_app_setting(db, "ombor_text_enabled", "on") or "on").strip().lower() != "off"
        if cur_xls and not cur_txt:
            await cb.answer(
                "⚠️ Kamida bittasi (Matn yoki Excel) yoqilgan bo'lishi kerak!",
                show_alert=True,
            )
            return
        await set_app_setting(db, "ombor_excel_enabled", "off" if cur_xls else "on")
    grp_title, bound, auto_on, excel_on, text_on, barcode_on = await _load_ombor_group_state()
    username = await get_bot_username(cb.bot)
    with suppress(Exception):
        await cb.message.edit_text(
            _render_ombor_prompt_text(grp_title, bound, auto_on, excel_on, text_on, barcode_on),
            parse_mode="HTML",
            reply_markup=ombor_home_kb(
                is_admin=True,
                group_bound=bound,
                auto_read_on=auto_on,
                bot_username=username,
                excel_enabled=excel_on,
                text_enabled=text_on,
                barcode_enabled=barcode_on,
            ),
        )
    await cb.answer(
        "🟢 Ombor Excel (.xlsx) YOQILDI!"
        if excel_on
        else "🔴 Ombor Excel (.xlsx) O'CHIRILDI (faqat Matn)!"
    )


@router.callback_query(F.data == "ombor:toggle_barcode")
async def cb_ombor_toggle_barcode(cb: CallbackQuery) -> None:
    if await deny_if_unauthorized(cb, ("admin",)):
        return
    async with async_session_maker() as db:
        cur_bc = (await get_app_setting(db, "ombor_barcode_enabled", "off") or "off").strip().lower() == "on"
        await set_app_setting(db, "ombor_barcode_enabled", "off" if cur_bc else "on")
    grp_title, bound, auto_on, excel_on, text_on, barcode_on = await _load_ombor_group_state()
    username = await get_bot_username(cb.bot)
    with suppress(Exception):
        await cb.message.edit_text(
            _render_ombor_prompt_text(grp_title, bound, auto_on, excel_on, text_on, barcode_on),
            parse_mode="HTML",
            reply_markup=ombor_home_kb(
                is_admin=True,
                group_bound=bound,
                auto_read_on=auto_on,
                bot_username=username,
                excel_enabled=excel_on,
                text_enabled=text_on,
                barcode_enabled=barcode_on,
            ),
        )
    await cb.answer(
        "🟢 Ombor Excel Barcode YOQILDI (to'ldiriladi)!"
        if barcode_on
        else "⚪ Ombor Excel Barcode O'CHIRILDI (bo'sh chiqadi)!"
    )


async def _download_message_image_bytes(message: Message) -> Optional[bytes]:
    """Download photo or uncompressed image document bytes from a Telegram message."""
    buf = io.BytesIO()
    if message.photo:
        best = message.photo[-1]
        await message.bot.download(best, destination=buf)
        return buf.getvalue()
    if message.document:
        doc = message.document
        mime = (doc.mime_type or "").lower()
        fname = (doc.file_name or "").lower()
        if mime.startswith("image/") or fname.endswith(_IMAGE_EXTS):
            await message.bot.download(doc, destination=buf)
            return buf.getvalue()
    return None


async def _deliver_ombor_outputs(
    target_msg: Message,
    result: OmborPrixodResult,
    reply_in_thread: bool = False,
    restore_main_menu: bool = False,
    send_excel: bool = True,
    send_text: bool = True,
    include_barcode: bool = False,
) -> None:
    """Send the formatted HTML written report and/or the 1-to-1 YesPOS import .xlsx."""
    if not send_text and not send_excel:
        send_text = True
    written_html = format_ombor_written_report(result, html_mode=True) if send_text else ""
    doc = None
    caption = ""
    if send_excel:
        xlsx_bytes = await asyncio.to_thread(
            build_ombor_prixod_excel, result, include_barcode=include_barcode
        )
        inv_tag = f"_{result.invoice_number}" if result.invoice_number else ""
        safe_tag = "".join(c for c in inv_tag if c.isalnum() or c in ("-", "_"))
        fname = f"Ombor_Prixod_{result.report_date}{safe_tag}.xlsx"
        doc = BufferedInputFile(xlsx_bytes, filename=fname)
        caption = (
            f"📥 <b>Ombor {result.report_date}</b> • {len(result.items)} ta • "
            f"<b>{format_uzs(result.total_cost_sum)} so'm</b>"
        )

    if reply_in_thread:
        recalc_kb = prixod_recalc_kb("ombor")
        if send_text:
            await target_msg.reply(written_html, parse_mode="HTML", reply_markup=recalc_kb)
        if doc is not None:
            await target_msg.reply_document(
                doc,
                caption=caption,
                parse_mode="HTML",
                reply_markup=recalc_kb if not send_text else None,
            )
    else:
        if send_text:
            await target_msg.answer(
                written_html,
                parse_mode="HTML",
                reply_markup=main_menu_keyboard() if restore_main_menu else None,
            )
        if doc is not None:
            await target_msg.answer_document(
                doc,
                caption=caption,
                parse_mode="HTML",
                reply_markup=main_menu_keyboard() if (restore_main_menu and not send_text) else None,
            )


@router.message(
    OmborStates.waiting_ombor_photo,
    F.chat.type == "private",
    F.photo | F.document,
)
async def handle_private_ombor_photo(message: Message, state: FSMContext) -> None:
    """Process OKA Ombor Rulet invoice image sent inside private 📦 Ombor Rulet mode."""
    if await deny_if_unauthorized(message, ("admin", "kassir")):
        return

    img_bytes = await _download_message_image_bytes(message)
    if not img_bytes:
        await message.answer("⚠️ Iltimos, OKA ombor nakladnoyining <b>rasmini</b> yuboring.", parse_mode="HTML")
        return

    wait_msg = await message.answer("⏳ <b>Ombor nakladnoyi AI orqali o'qilmoqda...</b>", parse_mode="HTML")
    try:
        is_inv, result = await extract_ombor_prixod_from_image(img_bytes)
    except GeminiRateLimitError:
        with suppress(Exception):
            await wait_msg.delete()
        await message.answer("⚠️ AI band (rate limit). 5 soniyadan so'ng qayta urinib ko'ring.")
        return
    except Exception as exc:
        logger.exception("Private Ombor OCR failed: %s", exc)
        with suppress(Exception):
            await wait_msg.delete()
        await message.answer(f"⚠️ Rasmni o'qishda xatolik yuz berdi: {html.escape(str(exc))}", parse_mode="HTML")
        return

    with suppress(Exception):
        await wait_msg.delete()

    if not is_inv or result is None:
        await message.answer(
            "⚠️ Rasmda <b>OKA Ombor Rulet nakladnoyi</b> aniqlanmadi.\n"
            "Iltimos, mahsulotlar jadvali aniq ko'ringan rasmni qayta yuboring yoki ❌ Bekor qilish tugmasini bosing.",
            parse_mode="HTML",
        )
        return

    await state.clear()
    async with async_session_maker() as db:
        excel_val = await get_app_setting(db, "ombor_excel_enabled", "on")
        text_val = await get_app_setting(db, "ombor_text_enabled", "on")
        bc_val = await get_app_setting(db, "ombor_barcode_enabled", "off")
    excel_on = (excel_val or "on").strip().lower() != "off"
    text_on = (text_val or "on").strip().lower() != "off"
    barcode_on = (bc_val or "off").strip().lower() == "on"
    await _deliver_ombor_outputs(
        message,
        result,
        reply_in_thread=False,
        restore_main_menu=True,
        send_excel=excel_on,
        send_text=text_on,
        include_barcode=barcode_on,
    )


class _IsBoundOmborGroup(BaseFilter):
    """Match only photos posted inside the bound Ombor Rulet group so sibling group routers are never shadowed."""

    async def __call__(self, message: Message) -> bool:
        if message.chat.type not in ("group", "supergroup"):
            return False
        async with async_session_maker() as db:
            cfg = await get_group_config(db, "ombor")
        return bool(cfg is not None and int(cfg.chat_id) == int(message.chat.id))


@router.message(
    _IsBoundOmborGroup(),
    F.photo | F.document,
)
async def handle_ombor_group_photo(message: Message) -> None:
    """Auto-read OKA Ombor Rulet invoice photos posted inside the bound Ombor group when enabled."""
    if message.document:
        mime = (message.document.mime_type or "").lower()
        fname = (message.document.file_name or "").lower()
        if not (mime.startswith("image/") or fname.endswith(_IMAGE_EXTS)):
            return

    async with async_session_maker() as db:
        cfg = await get_group_config(db, "ombor")
        if cfg is None or int(cfg.chat_id) != int(message.chat.id):
            return
        auto_val = await get_app_setting(db, "ombor_group_auto_read", "on")
        if (auto_val or "on").strip().lower() == "off":
            return
        excel_val = await get_app_setting(db, "ombor_excel_enabled", "on")
        text_val = await get_app_setting(db, "ombor_text_enabled", "on")
        bc_val = await get_app_setting(db, "ombor_barcode_enabled", "off")
    excel_on = (excel_val or "on").strip().lower() != "off"
    text_on = (text_val or "on").strip().lower() != "off"
    barcode_on = (bc_val or "off").strip().lower() == "on"

    wait_msg: Optional[Message] = None
    with suppress(Exception):
        wait_msg = await message.reply(
            "⏳ <b>Rasm qabul qilindi, jarayonda...</b>",
            parse_mode="HTML",
        )

    img_bytes = await _download_message_image_bytes(message)
    if not img_bytes:
        if wait_msg:
            with suppress(Exception):
                await wait_msg.delete()
        return

    try:
        is_inv, result = await extract_ombor_prixod_from_image(img_bytes)
    except GeminiRateLimitError:
        if wait_msg:
            with suppress(Exception):
                await wait_msg.edit_text(
                    "⚠️ AI vaqtincha band (rate limit). Bir necha soniyadan so'ng qayta yuboring.",
                    parse_mode="HTML",
                )
        return
    except Exception as exc:
        logger.warning("Group Ombor OCR skipped on error in chat %s: %s", message.chat.id, exc)
        if wait_msg:
            with suppress(Exception):
                await wait_msg.delete()
        return

    if wait_msg:
        with suppress(Exception):
            await wait_msg.delete()

    # Silently ignore non-invoice photos in the group so normal chat images never trigger bot replies
    if not is_inv or result is None:
        return

    await _deliver_ombor_outputs(
        message,
        result,
        reply_in_thread=True,
        restore_main_menu=False,
        send_excel=excel_on,
        send_text=text_on,
        include_barcode=barcode_on,
    )


@router.callback_query(F.data == "ombor:recalc")
async def cb_ombor_recalc(callback: CallbackQuery) -> None:
    """Re-read the replied Ombor invoice photo from scratch and update the summary in place."""
    msg = callback.message
    if msg is None:
        await callback.answer()
        return

    lock_key = (int(msg.chat.id), int(msg.message_id))
    if lock_key in _OMBOR_RECALC_ACTIVE:
        await callback.answer("⏳ Qayta hisoblash jarayonda...", show_alert=False)
        return

    orig = getattr(msg, "reply_to_message", None)
    if orig is None:
        await callback.answer("⚠️ Asl rasm topilmadi. Rasmni qayta tashlang.", show_alert=True)
        return

    _OMBOR_RECALC_ACTIVE.add(lock_key)
    await callback.answer("⏳ Qayta hisoblanmoqda...")
    prev_text = msg.html_text if getattr(msg, "text", None) else None
    if prev_text is not None:
        with suppress(Exception):
            await msg.edit_text("⏳ <b>Qayta hisoblanmoqda...</b>", parse_mode="HTML")

    try:
        async with async_session_maker() as db:
            excel_val = await get_app_setting(db, "ombor_excel_enabled", "on")
            text_val = await get_app_setting(db, "ombor_text_enabled", "on")
            bc_val = await get_app_setting(db, "ombor_barcode_enabled", "off")
        excel_on = (excel_val or "on").strip().lower() != "off"
        text_on = (text_val or "on").strip().lower() != "off"
        barcode_on = (bc_val or "off").strip().lower() == "on"

        img_bytes = await _download_message_image_bytes(orig)
        if not img_bytes:
            raise ValueError("image_missing")
        is_inv, result = await extract_ombor_prixod_from_image(img_bytes)
        if not is_inv or result is None:
            raise ValueError("ocr_empty")

        recalc_kb = prixod_recalc_kb("ombor")
        if prev_text is not None:
            new_html = format_ombor_written_report(result, html_mode=True)
            with suppress(Exception):
                await msg.edit_text(new_html, parse_mode="HTML", reply_markup=recalc_kb)
        if excel_on:
            xlsx_bytes = await asyncio.to_thread(
                build_ombor_prixod_excel, result, include_barcode=barcode_on
            )
            inv_tag = f"_{result.invoice_number}" if result.invoice_number else ""
            safe_tag = "".join(c for c in inv_tag if c.isalnum() or c in ("-", "_"))
            fname = f"Ombor_Prixod_{result.report_date}{safe_tag}.xlsx"
            doc = BufferedInputFile(xlsx_bytes, filename=fname)
            caption = (
                f"📥 <b>Ombor {result.report_date}</b> • {len(result.items)} ta • "
                f"<b>{format_uzs(result.total_cost_sum)} so'm</b>"
            )
            await orig.reply_document(
                doc,
                caption=caption,
                parse_mode="HTML",
                reply_markup=recalc_kb if not text_on else None,
            )
    except Exception as exc:
        logger.warning("Ombor recalc error in chat %s: %s", msg.chat.id, exc)
        if prev_text is not None:
            with suppress(Exception):
                await msg.edit_text(
                    prev_text,
                    parse_mode="HTML",
                    reply_markup=prixod_recalc_kb("ombor"),
                )
    finally:
        _OMBOR_RECALC_ACTIVE.discard(lock_key)
