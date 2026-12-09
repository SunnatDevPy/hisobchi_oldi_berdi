"""Handlers for Norin scale-sticker photo OCR -> configurable purchase cost + Excel & written report.

Supports:
- Direct private-chat mode (``🍜 Norin Prixod`` or ``/norin``) with editable Ot/Mol purchase costs
- Bound ``norin`` Telegram group auto-read mode with 1-tap ON/OFF toggle
- Multi-sticker photos (glass/table/notebook pages) AND multi-photo Telegram albums (debounced)
- Per-date cumulative weight/cost ledger so separate morning/afternoon photos for the same day
  automatically sum into one clean daily total + ``.xlsx`` without double-counting duplicates.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
import html
import io
import logging
from typing import Dict, List, Optional, Tuple

from aiogram import F, Router
from aiogram.filters import BaseFilter, Command
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from bot.auth import can_write_role, deny_if_unauthorized, is_admin_role
from bot.handlers.settings_groups import get_bot_username
from bot.keyboards import (
    cancel_reply_keyboard,
    main_menu_keyboard,
    norin_home_kb,
    norin_result_kb,
)
from bot.states import NorinStates
from database.crud import get_app_setting, get_group_config, set_app_setting
from database.session import async_session_maker
from services.gemini_ai import GeminiRateLimitError, format_uzs, parse_uzbek_amount
from services.norin_prixod import (
    NorinPrixodResult,
    NorinStickerItem,
    build_norin_prixod_excel,
    build_norin_result,
    clear_norin_day_entries,
    extract_norin_stickers_from_image,
    format_norin_written_report,
    get_norin_cost_prices,
    save_norin_stickers_and_load_day,
    set_norin_cost_price,
)

router = Router(name="norin_prixod")
logger = logging.getLogger("hisobot_bot.norin_handler")

_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
# Buffer multi-photo Telegram albums (media_group_id) for 1.6s before running OCR together
_ALBUM_BUFFERS: Dict[str, List[Message]] = {}
_ALBUM_TASKS: Dict[str, asyncio.Task] = {}


async def _load_norin_state() -> Tuple[Optional[str], bool, bool, float, float, bool, bool]:
    async with async_session_maker() as db:
        cfg = await get_group_config(db, "norin")
        auto_val = await get_app_setting(db, "norin_group_auto_read", "on")
        excel_val = await get_app_setting(db, "norin_excel_enabled", "off")
        text_val = await get_app_setting(db, "norin_text_enabled", "on")
        ot_cost, mol_cost = await get_norin_cost_prices(db)
    bound = bool(cfg and cfg.chat_id)
    title = (cfg.title or str(cfg.chat_id)) if bound else None
    auto_on = (auto_val or "on").strip().lower() != "off"
    excel_on = (excel_val or "off").strip().lower() == "on"
    text_on = (text_val or "on").strip().lower() != "off"
    return title, bound, auto_on, ot_cost, mol_cost, excel_on, text_on


def _render_norin_prompt_text(
    group_title: Optional[str],
    bound: bool,
    auto_on: bool,
    ot_cost: float,
    mol_cost: float,
    excel_on: bool = False,
    text_on: bool = True,
) -> str:
    grp_line = (
        f"🔗 Norin guruhi: <b>{html.escape(group_title or '')}</b> "
        f"({'🟢 Avto-o‘qish YOQILGAN' if auto_on else '🔴 Avto-o‘qish O‘CHIQ'})"
        if bound
        else "🔗 Norin guruhi: <i>Hali ulanmagan</i>"
    )
    out_line = (
        f"📝 Matn: <b>{'🟢 YOQILGAN' if text_on else '🔴 O‘CHIQ'}</b>  •  "
        f"📊 Excel (.xlsx): <b>{'🟢 YOQILGAN' if excel_on else '🔴 O‘CHIQ'}</b>"
    )
    return (
        "🍜 <b>Norin Prixod (Tarozi cheki → Kelish hisob + Excel)</b>\n\n"
        "📸 Norin tarozi cheklari rasmini (1 ta, bir nechta yoki daftarga yopishtirilgan holda) shu yerga tashlang!\n"
        "• 🐴 <b>Norin ot go'shti</b> (<code>PLU 77</code> • Artikul <code>10783</code>) — "
        f"Kelish tani: <b>{format_uzs(ot_cost)} so'm/kg</b>\n"
        "• 🐂 <b>Norin mol go'shti</b> (<code>PLU 78</code> • Artikul <code>11045</code>) — "
        f"Kelish tani: <b>{format_uzs(mol_cost)} so'm/kg</b>\n"
        "<i>(Kassa balansiga ta'sir qilmaydi.)</i>\n\n"
        f"{grp_line}\n"
        f"{out_line}"
    )


async def start_norin_flow(
    message: Message, state: FSMContext, actor_id: Optional[int] = None
) -> None:
    """Open 🍜 Norin Prixod photo-reading & cost-config flow in private DM."""
    uid = actor_id if actor_id is not None else (message.from_user.id if message.from_user else None)
    if not can_write_role(uid):
        await message.answer("🔒 Bu bo'lim faqat admin va kassir uchun.")
        return
    await state.set_state(NorinStates.waiting_norin_photo)
    grp_title, bound, auto_on, ot_cost, mol_cost, excel_on, text_on = await _load_norin_state()
    username = await get_bot_username(message.bot)
    await message.answer(
        _render_norin_prompt_text(grp_title, bound, auto_on, ot_cost, mol_cost, excel_on, text_on),
        parse_mode="HTML",
        reply_markup=norin_home_kb(
            is_admin=is_admin_role(uid),
            group_bound=bound,
            auto_read_on=auto_on,
            ot_cost=ot_cost,
            mol_cost=mol_cost,
            bot_username=username,
            excel_enabled=excel_on,
            text_enabled=text_on,
        ),
    )
    await message.answer(
        "👇 Norin cheklari rasmini yuboring (yoki bir nechta rasmni albom qilib tashlang):",
        reply_markup=cancel_reply_keyboard(),
    )


@router.message(Command("norin"), F.chat.type == "private")
async def cmd_norin(message: Message, state: FSMContext) -> None:
    await start_norin_flow(message, state)


@router.callback_query(F.data == "norin:toggle_auto")
async def cb_norin_toggle_auto(cb: CallbackQuery) -> None:
    if await deny_if_unauthorized(cb, ("admin",)):
        return
    async with async_session_maker() as db:
        cur = await get_app_setting(db, "norin_group_auto_read", "on")
        cur_on = (cur or "on").strip().lower() != "off"
        await set_app_setting(db, "norin_group_auto_read", "off" if cur_on else "on")
    grp_title, bound, auto_on, ot_cost, mol_cost, excel_on, text_on = await _load_norin_state()
    username = await get_bot_username(cb.bot)
    with suppress(Exception):
        await cb.message.edit_text(
            _render_norin_prompt_text(grp_title, bound, auto_on, ot_cost, mol_cost, excel_on, text_on),
            parse_mode="HTML",
            reply_markup=norin_home_kb(
                is_admin=True,
                group_bound=bound,
                auto_read_on=auto_on,
                ot_cost=ot_cost,
                mol_cost=mol_cost,
                bot_username=username,
                excel_enabled=excel_on,
                text_enabled=text_on,
            ),
        )
    await cb.answer(
        "🟢 Norin guruhdan avto-o'qish YOQILDI!"
        if auto_on
        else "🔴 Norin guruhdan avto-o'qish O'CHIRILDI!"
    )


@router.callback_query(F.data == "norin:toggle_text")
async def cb_norin_toggle_text(cb: CallbackQuery) -> None:
    if await deny_if_unauthorized(cb, ("admin",)):
        return
    async with async_session_maker() as db:
        cur_txt = (await get_app_setting(db, "norin_text_enabled", "on") or "on").strip().lower() != "off"
        cur_xls = (await get_app_setting(db, "norin_excel_enabled", "off") or "off").strip().lower() == "on"
        if cur_txt and not cur_xls:
            await cb.answer(
                "⚠️ Kamida bittasi (Matn yoki Excel) yoqilgan bo'lishi kerak!",
                show_alert=True,
            )
            return
        await set_app_setting(db, "norin_text_enabled", "off" if cur_txt else "on")
    grp_title, bound, auto_on, ot_cost, mol_cost, excel_on, text_on = await _load_norin_state()
    username = await get_bot_username(cb.bot)
    with suppress(Exception):
        await cb.message.edit_text(
            _render_norin_prompt_text(grp_title, bound, auto_on, ot_cost, mol_cost, excel_on, text_on),
            parse_mode="HTML",
            reply_markup=norin_home_kb(
                is_admin=True,
                group_bound=bound,
                auto_read_on=auto_on,
                ot_cost=ot_cost,
                mol_cost=mol_cost,
                bot_username=username,
                excel_enabled=excel_on,
                text_enabled=text_on,
            ),
        )
    await cb.answer(
        "🟢 Norin Matn hisob YOQILDI!"
        if text_on
        else "🔴 Norin Matn hisob O'CHIRILDI (faqat Excel)!"
    )


@router.callback_query(F.data == "norin:toggle_excel")
async def cb_norin_toggle_excel(cb: CallbackQuery) -> None:
    if await deny_if_unauthorized(cb, ("admin",)):
        return
    async with async_session_maker() as db:
        cur_xls = (await get_app_setting(db, "norin_excel_enabled", "off") or "off").strip().lower() == "on"
        cur_txt = (await get_app_setting(db, "norin_text_enabled", "on") or "on").strip().lower() != "off"
        if cur_xls and not cur_txt:
            await cb.answer(
                "⚠️ Kamida bittasi (Matn yoki Excel) yoqilgan bo'lishi kerak!",
                show_alert=True,
            )
            return
        await set_app_setting(db, "norin_excel_enabled", "off" if cur_xls else "on")
    grp_title, bound, auto_on, ot_cost, mol_cost, excel_on, text_on = await _load_norin_state()
    username = await get_bot_username(cb.bot)
    with suppress(Exception):
        await cb.message.edit_text(
            _render_norin_prompt_text(grp_title, bound, auto_on, ot_cost, mol_cost, excel_on, text_on),
            parse_mode="HTML",
            reply_markup=norin_home_kb(
                is_admin=True,
                group_bound=bound,
                auto_read_on=auto_on,
                ot_cost=ot_cost,
                mol_cost=mol_cost,
                bot_username=username,
                excel_enabled=excel_on,
                text_enabled=text_on,
            ),
        )
    await cb.answer(
        "🟢 Norin Excel (.xlsx) YOQILDI!"
        if excel_on
        else "🔴 Norin Excel (.xlsx) O'CHIRILDI (faqat Matn)!"
    )


@router.callback_query(F.data.startswith("norin:edit_cost:"))
async def cb_norin_edit_cost(cb: CallbackQuery, state: FSMContext) -> None:
    if await deny_if_unauthorized(cb, ("admin",)):
        return
    kind = cb.data.split(":")[-1]
    if kind == "ot":
        await state.set_state(NorinStates.waiting_norin_ot_cost)
        lbl = "🐴 <b>Norin ot go'shti (PLU 77)</b> uchun yangi kelish tanini (1 kg) kiriting"
    else:
        await state.set_state(NorinStates.waiting_norin_mol_cost)
        lbl = "🐂 <b>Norin mol go'shti (PLU 78)</b> uchun yangi kelish tanini (1 kg) kiriting"
    await cb.message.answer(
        f"{lbl}\n<i>(Masalan: <code>115000</code> yoki <code>130 ming</code>)</i>:",
        parse_mode="HTML",
        reply_markup=cancel_reply_keyboard(),
    )
    await cb.answer()


@router.message(NorinStates.waiting_norin_ot_cost, F.chat.type == "private", F.text)
@router.message(NorinStates.waiting_norin_mol_cost, F.chat.type == "private", F.text)
async def process_norin_cost_input(message: Message, state: FSMContext) -> None:
    if await deny_if_unauthorized(message, ("admin",)):
        return
    cur_state = await state.get_state()
    kind = "ot" if cur_state == NorinStates.waiting_norin_ot_cost.state else "mol"
    parsed = parse_uzbek_amount(message.text or "")
    if parsed is None or parsed <= 0:
        await message.answer("⚠️ Summani to'g'ri kiriting (masalan: <code>115000</code>).", parse_mode="HTML")
        return

    async with async_session_maker() as db:
        ot_cost, mol_cost = await set_norin_cost_price(db, kind, parsed)

    await state.set_state(NorinStates.waiting_norin_photo)
    grp_title, bound, auto_on, _, _, excel_on, text_on = await _load_norin_state()
    username = await get_bot_username(message.bot)
    lbl = "Norin ot go'shti" if kind == "ot" else "Norin mol go'shti"
    await message.answer(
        f"✅ <b>{lbl}</b> kelish tani <b>{format_uzs(parsed)} so'm/kg</b> qilib saqlandi!\n\n"
        + _render_norin_prompt_text(grp_title, bound, auto_on, ot_cost, mol_cost, excel_on, text_on),
        parse_mode="HTML",
        reply_markup=norin_home_kb(
            is_admin=True,
            group_bound=bound,
            auto_read_on=auto_on,
            ot_cost=ot_cost,
            mol_cost=mol_cost,
            bot_username=username,
            excel_enabled=excel_on,
            text_enabled=text_on,
        ),
    )


@router.callback_query(F.data.startswith("norin:clear_day:"))
async def cb_norin_clear_day(cb: CallbackQuery) -> None:
    if await deny_if_unauthorized(cb, ("admin", "kassir")):
        return
    parts = cb.data.split(":")
    if len(parts) < 4:
        await cb.answer()
        return
    target_chat_id = int(parts[2])
    report_date = parts[3]
    async with async_session_maker() as db:
        removed = await clear_norin_day_entries(db, target_chat_id, report_date)
    await cb.answer(
        f"🗑 {report_date} uchun {removed} ta chek tozalandi!"
        if removed
        else f"{report_date} allaqachon bo'sh.",
        show_alert=True,
    )


async def _download_image_with_uid(message: Message) -> Tuple[Optional[bytes], Optional[str]]:
    buf = io.BytesIO()
    if message.photo:
        best = message.photo[-1]
        await message.bot.download(best, destination=buf)
        return buf.getvalue(), best.file_unique_id
    if message.document:
        doc = message.document
        mime = (doc.mime_type or "").lower()
        fname = (doc.file_name or "").lower()
        if mime.startswith("image/") or fname.endswith(_IMAGE_EXTS):
            await message.bot.download(doc, destination=buf)
            return buf.getvalue(), doc.file_unique_id
    return None, None


async def _process_norin_messages(
    messages: List[Message],
    *,
    is_group: bool,
    state: Optional[FSMContext] = None,
) -> None:
    """Process one or more Norin sticker photos (single photo or media_group album) together."""
    anchor = messages[0]
    wait_msg: Optional[Message] = None
    if is_group:
        status_txt = (
            f"⏳ <b>{len(messages)} ta rasm qabul qilindi, jarayonda...</b>"
            if len(messages) > 1
            else "⏳ <b>Rasm qabul qilindi, jarayonda...</b>"
        )
        with suppress(Exception):
            wait_msg = await anchor.reply(status_txt, parse_mode="HTML")
    else:
        wait_msg = await anchor.answer(
            f"⏳ <b>Norin cheklari AI orqali o'qilmoqda ({len(messages)} ta rasm)...</b>",
            parse_mode="HTML",
        )

    batch_stickers: List[NorinStickerItem] = []
    all_warnings: List[str] = []
    any_dup = False
    daily_stickers: List[NorinStickerItem] = []

    excel_on = False
    text_on = True
    try:
        async with async_session_maker() as db:
            ot_cost, mol_cost = await get_norin_cost_prices(db)
            excel_val = await get_app_setting(db, "norin_excel_enabled", "off")
            text_val = await get_app_setting(db, "norin_text_enabled", "on")
            excel_on = (excel_val or "off").strip().lower() == "on"
            text_on = (text_val or "on").strip().lower() != "off"

        for msg in messages:
            img_bytes, uniq_id = await _download_image_with_uid(msg)
            if not img_bytes:
                continue
            ok, stickers, warns = await extract_norin_stickers_from_image(img_bytes)
            if not ok or not stickers:
                continue
            batch_stickers.extend(stickers)
            all_warnings.extend(warns)
            if is_group:
                async with async_session_maker() as db:
                    day_items, was_dup = await save_norin_stickers_and_load_day(
                        db, msg.chat.id, stickers, photo_unique_id=uniq_id
                    )
                if was_dup:
                    any_dup = True
                daily_stickers = day_items
    except GeminiRateLimitError:
        if is_group:
            if wait_msg:
                with suppress(Exception):
                    await wait_msg.edit_text(
                        "⚠️ AI vaqtincha band (rate limit). Bir necha soniyadan so'ng qayta yuboring.",
                        parse_mode="HTML",
                    )
        else:
            if wait_msg:
                with suppress(Exception):
                    await wait_msg.delete()
            await anchor.answer("⚠️ AI band (rate limit). 5 soniyadan so'ng qayta urinib ko'ring.")
        return
    except Exception as exc:
        logger.warning("Norin OCR error in chat %s: %s", anchor.chat.id, exc)
        if wait_msg:
            with suppress(Exception):
                await wait_msg.delete()
        if not is_group:
            await anchor.answer(f"⚠️ Rasmni o'qishda xatolik: {html.escape(str(exc))}", parse_mode="HTML")
        return

    if wait_msg:
        with suppress(Exception):
            await wait_msg.delete()

    if not batch_stickers:
        if not is_group:
            await anchor.answer(
                "⚠️ Rasmda <b>Norin tarozi cheki</b> (<code>PLU 77</code> / <code>PLU 78</code>) aniqlanmadi.\n"
                "Iltimos, chekdagi og'irlik aniq ko'ringan rasmni yuboring.",
                parse_mode="HTML",
            )
        return

    batch_res = build_norin_result(
        batch_stickers,
        ot_cost_per_kg=ot_cost,
        mol_cost_per_kg=mol_cost,
        warnings=all_warnings,
    )
    daily_res: Optional[NorinPrixodResult] = None
    if is_group and daily_stickers:
        daily_res = build_norin_result(
            daily_stickers,
            ot_cost_per_kg=ot_cost,
            mol_cost_per_kg=mol_cost,
        )

    if not text_on and not excel_on:
        text_on = True
    export_res = daily_res if (daily_res and daily_res.total_stickers >= batch_res.total_stickers) else batch_res
    written_html = (
        format_norin_written_report(
            batch_res,
            daily_result=daily_res,
            html_mode=True,
            duplicate_photo=any_dup,
        )
        if text_on
        else ""
    )
    doc = None
    caption = ""
    if excel_on:
        xlsx_bytes = await asyncio.to_thread(build_norin_prixod_excel, export_res)
        fname = f"Norin_Prixod_{export_res.report_date}.xlsx"
        doc = BufferedInputFile(xlsx_bytes, filename=fname)
        caption = (
            f"📥 <b>{fname}</b>\n"
            f"🍜 {export_res.total_stickers} ta chek • <b>{export_res.total_kg:.3f} kg</b> • "
            f"<b>{format_uzs(export_res.total_cost_sum)} so'm</b>"
        )

    if is_group:
        if text_on:
            await anchor.reply(
                written_html,
                parse_mode="HTML",
                reply_markup=norin_result_kb(anchor.chat.id, export_res.report_date),
            )
        if doc is not None:
            await anchor.reply_document(
                doc,
                caption=caption,
                parse_mode="HTML",
                reply_markup=norin_result_kb(anchor.chat.id, export_res.report_date) if not text_on else None,
            )
    else:
        if state is not None:
            await state.clear()
        if text_on:
            await anchor.answer(written_html, parse_mode="HTML", reply_markup=main_menu_keyboard())
        if doc is not None:
            await anchor.answer_document(
                doc,
                caption=caption,
                parse_mode="HTML",
                reply_markup=main_menu_keyboard() if not text_on else None,
            )


def _schedule_album_flush(
    media_group_id: str,
    message: Message,
    *,
    is_group: bool,
    state: Optional[FSMContext] = None,
) -> None:
    key = f"{message.chat.id}:{media_group_id}"
    _ALBUM_BUFFERS.setdefault(key, []).append(message)
    prev_task = _ALBUM_TASKS.get(key)
    if prev_task and not prev_task.done():
        prev_task.cancel()

    async def _flush() -> None:
        await asyncio.sleep(1.6)
        msgs = _ALBUM_BUFFERS.pop(key, [])
        _ALBUM_TASKS.pop(key, None)
        if msgs:
            await _process_norin_messages(msgs, is_group=is_group, state=state)

    _ALBUM_TASKS[key] = asyncio.create_task(_flush())


@router.message(
    NorinStates.waiting_norin_photo,
    F.chat.type == "private",
    F.photo | F.document,
)
async def handle_private_norin_photo(message: Message, state: FSMContext) -> None:
    """Process single or album Norin sticker photo(s) in private 🍜 Norin Prixod mode."""
    if await deny_if_unauthorized(message, ("admin", "kassir")):
        return
    if message.document:
        mime = (message.document.mime_type or "").lower()
        fname = (message.document.file_name or "").lower()
        if not (mime.startswith("image/") or fname.endswith(_IMAGE_EXTS)):
            await message.answer("⚠️ Iltimos, Norin cheklarining <b>rasmini</b> yuboring.", parse_mode="HTML")
            return

    if message.media_group_id:
        _schedule_album_flush(message.media_group_id, message, is_group=False, state=state)
        return
    await _process_norin_messages([message], is_group=False, state=state)


class _IsBoundNorinGroup(BaseFilter):
    """Match only photos posted inside the bound Norin group so other group routers are never shadowed."""

    async def __call__(self, message: Message) -> bool:
        if message.chat.type not in ("group", "supergroup"):
            return False
        async with async_session_maker() as db:
            cfg = await get_group_config(db, "norin")
        return bool(cfg is not None and int(cfg.chat_id) == int(message.chat.id))


@router.message(
    _IsBoundNorinGroup(),
    F.photo | F.document,
)
async def handle_norin_group_photo(message: Message) -> None:
    """Auto-read Norin sticker photos posted inside the bound Norin group when enabled."""
    if message.document:
        mime = (message.document.mime_type or "").lower()
        fname = (message.document.file_name or "").lower()
        if not (mime.startswith("image/") or fname.endswith(_IMAGE_EXTS)):
            return

    async with async_session_maker() as db:
        cfg = await get_group_config(db, "norin")
        if cfg is None or int(cfg.chat_id) != int(message.chat.id):
            return
        auto_val = await get_app_setting(db, "norin_group_auto_read", "on")
        if (auto_val or "on").strip().lower() == "off":
            return

    if message.media_group_id:
        _schedule_album_flush(message.media_group_id, message, is_group=True)
        return
    await _process_norin_messages([message], is_group=True)
