"""Comprehensive automated tests for Hisobot Bot."""

from __future__ import annotations

import asyncio
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from database.crud import (
    add_cash_transaction,
    close_cash_session,
    compute_session_summary,
    confirm_nakladnoy,
    create_pending_nakladnoy,
    delete_nakladnoy,
    get_group_config,
    get_or_create_open_session,
    list_suppliers,
    reopen_cash_session,
    save_prixod_report,
    set_group_config,
    set_nakladnoy_group_message,
    update_nakladnoy,
)
from database.session import create_engine_and_session, init_db
from services.excel_export import build_history_excel, build_prixod_excel, build_session_excel
from services.gemini_ai import format_uzs, parse_uzbek_amount, parse_voice_or_text
from services.prixod_parser import parse_manual_itog_text, parse_yespos_table


USER_YESPOS_CSV = """,,,,,,,,,
,Документы о приемке товара,,,,,,,,
,Период 18.11.2026 - 18.11.2026,,,,,,,,
,,,,,,,,,
,№,Статус,Дата создания,Автор,Примечание,Поставщик,Филиал,Стоимость,Цена
,1,Выполненный,2026-11-18 22:25:34,Sunnatilla Yoqubov,,QASSOB,IFTIQOR 80,18985900,19552400
,2,Выполненный,2026-11-18 20:44:25,Sunnatilla Yoqubov,,S4 dan kelgan mahsulot,IFTIQOR 80,382130,413440
,3,Выполненный,2026-11-18 20:40:48,Sunnatilla Yoqubov,,ISMAT AKA KEPAK NON,IFTIQOR 80,325000,425000
,4,Выполненный,2026-11-18 20:06:24,Sunnatilla Yoqubov,,Mirsaid aka shokolad,IFTIQOR 80,350000,385000
,5,Выполненный,2026-11-18 18:58:55,Olimjon Mansurov,,Non Oka,IFTIQOR 80,1657000,1955000
,6,Выполненный,2026-11-18 17:43:33,Olimjon Mansurov,,NAFIS,IFTIQOR 80,450000,525000
,7,Выполненный,2026-11-18 16:29:59,Olimjon Mansurov,,ASADBEK (норин),IFTIQOR 80,1307350,1485625
,8,Выполненный,2026-11-18 16:24:38,Olimjon Mansurov,,BALIQ RM MART,IFTIQOR 80,8700000,9600000
,9,Выполненный,2026-11-18 15:55:04,Olimjon Mansurov,,NAFIS,IFTIQOR 80,208000,240000
,10,Выполненный,2026-11-18 15:54:35,Olimjon Mansurov,,PORT DE KALLEH,IFTIQOR 80,932000,1140000
,11,Выполненный,2026-11-18 15:50:53,Olimjon Mansurov,,LURPAK (сут махсулотлари),IFTIQOR 80,1735100,2350000
,12,Выполненный,2026-11-18 15:49:35,Olimjon Mansurov,,OMBOR,IFTIQOR 80,2109750,2910000
,13,Выполненный,2026-11-18 15:04:08,Sunnatilla Yoqubov,,OMBOR,IFTIQOR 80,12895000,15466500
,14,Выполненный,2026-11-18 14:14:13,Olimjon Mansurov,,NIGORA OPA  (тухум),IFTIQOR 80,330000,440000
,15,Выполненный,2026-11-18 14:13:11,Olimjon Mansurov,,TRAYFEL,IFTIQOR 80,180000,230000
,16,Выполненный,2026-11-18 13:55:49,Olimjon Mansurov,,ACTIVE,IFTIQOR 80,378400,540000
,17,Выполненный,2026-11-18 13:53:19,Olimjon Mansurov,,UMMUN SOMSA,IFTIQOR 80,3030000,3935000
,18,Выполненный,2026-11-18 12:51:54,Olimjon Mansurov,,DILSHOD (товук),IFTIQOR 80,935000,1124000
,19,Выполненный,2026-11-18 12:43:27,Olimjon Mansurov,16.11.2026,HOCHLAND,IFTIQOR 80,409400,491000
,20,Выполненный,2026-11-18 12:40:59,Olimjon Mansurov,,SAID AND PARTNERS GRUP ( масло),IFTIQOR 80,11560732,13313300
,21,Выполненный,2026-11-18 12:39:28,Olimjon Mansurov,,RUSTAM SIR,IFTIQOR 80,420000,480000
,22,Выполненный,2026-11-18 12:05:20,Olimjon Mansurov,,NAFIS,IFTIQOR 80,1500000,1630000
,23,Выполненный,2026-11-18 12:04:16,Olimjon Mansurov,,NIGORA OPA  (тухум),IFTIQOR 80,175000,280000
,24,Выполненный,2026-11-18 12:03:45,Olimjon Mansurov,,IBRAGIMOV NARIMON,IFTIQOR 80,406000,522000
,25,Выполненный,2026-11-18 11:13:43,Olimjon Mansurov,,JUVA TRADE (майонез),IFTIQOR 80,298290,378000
,26,Выполненный,2026-11-18 11:09:56,Olimjon Mansurov,,MOLOCHNIY KRAY,IFTIQOR 80,560000,800000
,27,Выполненный,2026-11-18 08:31:56,Olimjon Mansurov,,By Malika,IFTIQOR 80,525000,575000
,28,Выполненный,2026-11-18 08:07:37,Olimjon Mansurov,,IZZAT BARAKA (нон),IFTIQOR 80,148300,186000
,29,Выполненный,2026-11-18 08:05:44,Olimjon Mansurov,,PUREMILKY ,IFTIQOR 80,161899.98,198000
,Жами,,,,,,,,
"""


async def _run_with_db(tmp_path: Path, fn) -> None:
    """Run an async coroutine with a fresh isolated SQLite database."""
    db_file = tmp_path / "test_hisobot.db"
    eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    try:
        await init_db(engine_override=eng, session_maker_override=maker)
        async with maker() as session:
            await fn(session)
    finally:
        await eng.dispose()


def test_parse_uzbek_amounts():
    assert parse_uzbek_amount("21 000 000") == 21_000_000
    assert parse_uzbek_amount("12 895 000 + 2 109 750") == 15_004_750
    assert parse_uzbek_amount("21 million so'm") == 21_000_000
    assert parse_uzbek_amount("1.5 mln") == 1_500_000
    assert parse_uzbek_amount("450 ming") == 450_000
    assert parse_uzbek_amount("30 mln") == 30_000_000
    assert format_uzs(71_055_251.98) == "71 055 252"


def test_yespos_csv_itog_exact_match(tmp_path: Path):
    async def scenario(db_session: AsyncSession) -> None:
        suppliers = await list_suppliers(db_session)
        result = parse_yespos_table(
            USER_YESPOS_CSV.encode("utf-8"),
            "prixod_18_11.csv",
            suppliers,
        )

        assert result.report_date == "18.11.26"
        assert len(result.rows) == 29
        assert round(result.total_cost) == 71_055_252
        assert round(result.total_price) == 81_570_265

        text = result.formatted_text
        assert "ITOG 👑18.11.26" in text
        assert "1) OMBOR 12 895 000 + 2 109 750" in text
        assert "2) QASSOB  18 985 900" in text
        assert "3) FOZIL MARINAD (шашлик)" in text
        assert "4) ASADBEK (норин) 1 307 350" in text
        assert "5) Alisa / SAID GROUP 11 560 732" in text
        assert "6) Abdulbosid" in text
        assert "Nakladnoy 23 262 120" in text
        assert "karta: 525 000" in text
        assert "16.11: 409 400" in text
        assert "Umumiy 71 055 252" in text

        saved = await save_prixod_report(
            db_session,
            report_date=result.report_date,
            total_cost=result.total_cost,
            total_price=result.total_price,
            formatted_text=result.formatted_text,
            rows_data=[
                {
                    "row_num": r.row_num,
                    "supplier_raw": r.supplier_raw,
                    "supplier_display": r.supplier_display,
                    "note_raw": r.note_raw,
                    "cost": r.cost,
                    "price": r.price,
                    "category": r.category,
                    "old_date_label": r.old_date_label,
                    "created_at_str": r.created_at_str,
                }
                for r in result.rows
            ],
        )
        xlsx_bytes = build_prixod_excel(saved)
        assert len(xlsx_bytes) > 1000

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_manual_itog_text_parsing(tmp_path: Path):
    async def scenario(db_session: AsyncSession) -> None:
        suppliers = await list_suppliers(db_session)
        manual = """
        ITOG 👑18.11.26
        ===============================
        Qarz
        1) OMBOR 12 895 000 + 2 109 750
        2) QASSOB  18 985 900
        3) FOZIL MARINAD (шашлик)
        4) ASADBEK (норин) 1 307 350
        5) Alisa Pereches: 11 560 732
        ===============================
        Nakladnoy 23 263 000
        karta: 525 000
        16.11: 409 400
        """
        parsed = parse_manual_itog_text(manual, suppliers)
        assert parsed.report_date == "18.11.26"
        assert round(parsed.total_cost) == 71_056_132
        assert "1) OMBOR 12 895 000 + 2 109 750" in parsed.formatted_text
        assert "karta: 525 000" in parsed.formatted_text
        assert "16.11: 409 400" in parsed.formatted_text

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_wallet_lifecycle_edit_confirmed_and_carry_over(tmp_path: Path):
    async def scenario(db_session: AsyncSession) -> None:
        # 1. Bind groups
        await set_group_config(db_session, "nakladnoy", -100111, "Nakladnoy Guruh")
        await set_group_config(db_session, "prixod", -100222, "Prixod Guruh")
        await set_group_config(db_session, "kassa", -100333, "Kassa Guruh")
        assert (await get_group_config(db_session, "nakladnoy")).chat_id == -100111

        # 2. Day 1 starts with 0 opening balance; take 21,000,000 main + 3,000,000 kassa debt
        sess1 = await get_or_create_open_session(db_session, report_date="2026-11-18")
        assert sess1.opening_balance == 0.0

        await add_cash_transaction(
            db_session, 21_000_000, source_type="main", note="Pul oldim 21 mln", session_id=sess1.id
        )
        await add_cash_transaction(
            db_session, 3_000_000, source_type="kassa_debt", note="Kassadan", session_id=sess1.id
        )

        # 3. Add two nakladnoy payments, confirm them and attach group message IDs
        n1 = await create_pending_nakladnoy(
            db_session, "Non Oka", 1_657_000, photo_file_id="file_1", session_id=sess1.id
        )
        n2 = await create_pending_nakladnoy(
            db_session, "QASSOB", 18_985_900, photo_file_id="file_2", session_id=sess1.id
        )
        await confirm_nakladnoy(db_session, n1.id, group_chat_id=-100111, group_message_id=501)
        await confirm_nakladnoy(db_session, n2.id, group_chat_id=-100111, group_message_id=502)

        summary = await compute_session_summary(db_session, sess1.id)
        assert summary.total_available_inflow == 24_000_000
        assert summary.total_nakladnoy_spent == 20_642_900
        assert summary.expected_cash == 3_357_100
        assert summary.total_kassa_debt_outstanding == 3_000_000

        # 4. Edit an ALREADY CONFIRMED nakladnoy (e.g. Non Oka was actually 1,857,000 -> +200,000)
        updated_n1 = await update_nakladnoy(db_session, n1.id, amount=1_857_000)
        assert updated_n1.group_message_id == 501
        summary_after_edit = await compute_session_summary(db_session, sess1.id)
        assert summary_after_edit.expected_cash == 3_157_100

        # 5. Delete a confirmed nakladnoy
        n3 = await create_pending_nakladnoy(db_session, "Temp", 500_000, session_id=sess1.id)
        await confirm_nakladnoy(db_session, n3.id)
        await set_nakladnoy_group_message(db_session, n3.id, -100111, 503)
        await delete_nakladnoy(db_session, n3.id)

        summary_before_close = await compute_session_summary(db_session, sess1.id)
        assert summary_before_close.expected_cash == 3_157_100

        # Close with discrepancy, verify Excel exports, reopen, fix, and re-close with 0 diff
        closed1 = await close_cash_session(db_session, sess1.id, actual_counted_cash=1_500_000)
        assert closed1.session.difference == 1_500_000 - 3_157_100
        assert len(build_session_excel(closed1)) > 1000
        assert len(build_history_excel([closed1.session])) > 1000

        await reopen_cash_session(db_session, sess1.id)
        n4 = await create_pending_nakladnoy(db_session, "BALIQ", 1_657_100, session_id=sess1.id)
        await confirm_nakladnoy(db_session, n4.id)
        closed1_fixed = await close_cash_session(db_session, sess1.id, actual_counted_cash=1_500_000)
        assert closed1_fixed.session.difference == 0.0

        # 6. Day 2 starts automatically with 1,500,000 opening balance and 0 nakladnoys!
        sess2 = await get_or_create_open_session(db_session, report_date="2026-11-19")
        assert sess2.id != sess1.id
        assert sess2.opening_balance == 1_500_000

        await add_cash_transaction(db_session, 30_000_000, source_type="main", session_id=sess2.id)
        summary2 = await compute_session_summary(db_session, sess2.id)
        assert len(summary2.confirmed_nakladnoys) == 0
        assert summary2.expected_cash == 31_500_000

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_heuristic_text_intents():
    async def scenario() -> None:
        res1 = await parse_voice_or_text(text="Pul oldim 21 000 000")
        assert res1["intent"] == "cash_in"
        assert res1["amount"] == 21_000_000

        res2 = await parse_voice_or_text(text="Kassadan 3 million oldim")
        assert res2["intent"] == "kassa_debt"
        assert res2["amount"] == 3_000_000

        res3 = await parse_voice_or_text(text="Kassaga 3 mln qaytardim")
        assert res3["intent"] == "kassa_repay"
        assert res3["amount"] == 3_000_000

        res4 = await parse_voice_or_text(text="Status")
        assert res4["intent"] == "status"

        res5 = await parse_voice_or_text(text="Marimalako ga 820 000 berdim")
        assert res5["intent"] == "pay_supplier"
        assert res5["supplier_name"] == "Marimalako"
        assert res5["amount"] == 820_000

    asyncio.run(scenario())


def test_group_admin_deeplinks_and_quick_bind_kb():
    from bot.keyboards import GROUP_ADMIN_RIGHTS, groups_config_kb, quick_bind_group_kb

    kb = groups_config_kb("hisobchi_my_bot")
    urls = [row[0].url for row in kb.inline_keyboard[:6]]
    assert urls[0] == f"https://t.me/hisobchi_my_bot?startgroup=bind_nakladnoy&admin={GROUP_ADMIN_RIGHTS}"
    assert urls[1] == f"https://t.me/hisobchi_my_bot?startgroup=bind_prixod&admin={GROUP_ADMIN_RIGHTS}"
    assert urls[2] == f"https://t.me/hisobchi_my_bot?startgroup=bind_kassa&admin={GROUP_ADMIN_RIGHTS}"
    assert urls[3] == f"https://t.me/hisobchi_my_bot?startgroup=bind_qassob&admin={GROUP_ADMIN_RIGHTS}"
    assert urls[4] == f"https://t.me/hisobchi_my_bot?startgroup=bind_norin&admin={GROUP_ADMIN_RIGHTS}"
    assert urls[5] == f"https://t.me/hisobchi_my_bot?startgroup=bind_ombor&admin={GROUP_ADMIN_RIGHTS}"

    qkb = quick_bind_group_kb(-100999)
    cbs = [row[0].callback_data for row in qkb.inline_keyboard]
    assert cbs == [
        "grp:qbind:nakladnoy:-100999",
        "grp:qbind:prixod:-100999",
        "grp:qbind:kassa:-100999",
        "grp:qbind:qassob:-100999",
        "grp:qbind:norin:-100999",
        "grp:qbind:ombor:-100999",
    ]


def test_utc_to_tashkent_local_formatting():
    from datetime import datetime, timezone
    from database.crud import format_local_dt

    utc_dt = datetime(2026, 11, 19, 6, 29, tzinfo=timezone.utc)
    assert format_local_dt(utc_dt, "%d.%m.%Y %H:%M") == "19.11.2026 11:29"

    naive_utc_dt = datetime(2026, 11, 19, 6, 29)
    assert format_local_dt(naive_utc_dt, "%d.%m.%Y %H:%M") == "19.11.2026 11:29"


def test_nakladnoy_confirm_keyboard_has_skip_group_button():
    from bot.keyboards import auto_confirmed_nakladnoy_kb, nakladnoy_confirm_kb

    kb = nakladnoy_confirm_kb(42)
    callbacks = [btn.callback_data for row in kb.inline_keyboard for btn in row]
    assert "nak:confirm:42" in callbacks
    assert "nak:save_only:42" in callbacks

    akb = auto_confirmed_nakladnoy_kb(42, sent_to_group=True)
    acbs = [btn.callback_data for row in akb.inline_keyboard for btn in row]
    assert "nak:unpost_group:42" in acbs
    assert "nak:delete_conf:42" in acbs


def test_nakladnoy_amount_rounding_and_app_settings(tmp_path: Path):
    from database.crud import get_app_setting, round_nakladnoy_amount, set_app_setting

    assert round_nakladnoy_amount(192_620, "floor_1000") == 192_000
    assert round_nakladnoy_amount(192_000, "floor_1000") == 192_000
    assert round_nakladnoy_amount(192_620, "nearest_1000") == 193_000
    assert round_nakladnoy_amount(192_620, "none") == 192_620

    async def scenario(db_session: AsyncSession) -> None:
        from bot.handlers.wallet_nakladnoy import render_status_text
        from database.crud import (
            get_kassa_debt_stats,
            list_all_sessions,
            list_recent_cash_transactions,
            list_recent_nakladnoys,
        )

        assert await get_app_setting(db_session, "auto_confirm", "on") == "on"
        await set_app_setting(db_session, "auto_confirm", "off")
        assert await get_app_setting(db_session, "auto_confirm", "on") == "off"

        sess = await get_or_create_open_session(db_session, report_date="2026-11-19")
        await add_cash_transaction(db_session, 1_000_000, source_type="main", note="Test", session_id=sess.id)
        await add_cash_transaction(db_session, 500_000, source_type="kassa_debt", note="Kassa", session_id=sess.id)
        await add_cash_transaction(db_session, 200_000, source_type="kassa_repay", note="Qaytar", session_id=sess.id)
        p = await create_pending_nakladnoy(db_session, "Nafis", 330_000, session_id=sess.id)
        await confirm_nakladnoy(db_session, p.id)

        assert len(await list_all_sessions(db_session)) == 1
        assert len(await list_recent_nakladnoys(db_session)) == 1
        assert len(await list_recent_cash_transactions(db_session)) == 3

        kstats = await get_kassa_debt_stats(db_session)
        assert kstats["total_borrowed"] == 500_000
        assert kstats["total_repaid"] == 200_000
        assert kstats["outstanding"] == 300_000

        summary = await compute_session_summary(db_session, sess.id)
        st_text = render_status_text(summary)
        assert "Kassadan olingan:" in st_text
        assert "Kassaga berilgan (qaytarilgan):" in st_text
        assert "Statistika:" in st_text
        assert "Nafis" in st_text
        assert "(" in st_text  # timestamp at end of payment row

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_database_fsm_storage_persistence(tmp_path: Path):
    from aiogram.fsm.storage.base import StorageKey
    from bot.storage import DatabaseFSMStorage
    from bot.states import WalletStates

    db_file = tmp_path / "fsm_test.db"
    eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")

    async def scenario() -> None:
        await init_db(engine_override=eng, session_maker_override=maker)
        key = StorageKey(bot_id=1, chat_id=100, user_id=100)
        s1 = DatabaseFSMStorage(maker)
        await s1.set_state(key, WalletStates.waiting_cash_in_amount)
        await s1.set_data(key, {"supplier": "Nafis", "step": 2})

        # Simulate process restart with a brand new storage instance
        s2 = DatabaseFSMStorage(maker)
        assert await s2.get_state(key) == WalletStates.waiting_cash_in_amount.state
        assert await s2.get_data(key) == {"supplier": "Nafis", "step": 2}

    try:
        asyncio.run(scenario())
    finally:
        asyncio.run(eng.dispose())


def test_role_auth_fail_closed_and_roles(tmp_path: Path, monkeypatch):
    from bot.auth import (
        ROLE_ADMIN,
        ROLE_KASSIR,
        ROLE_VIEWER,
        can_write_role,
        clear_role_cache,
        get_user_role,
        is_admin_role,
        is_authorized,
        refresh_role_cache,
    )
    from config import get_settings
    from database.crud import delete_user_role, set_user_role

    monkeypatch.setenv("ADMIN_IDS", "")
    get_settings.cache_clear()
    clear_role_cache()

    async def scenario(db_session: AsyncSession) -> None:
        # Fail-closed when ADMIN_IDS is empty and DB roles empty
        assert is_authorized(999999) is False
        assert get_user_role(999999) is None

        await set_user_role(db_session, 1001, ROLE_KASSIR, "Ali")
        await set_user_role(db_session, 1002, ROLE_VIEWER, "Vali")
        await refresh_role_cache(db_session)

        assert is_authorized(1001) is True
        assert can_write_role(1001) is True
        assert is_admin_role(1001) is False

        assert is_authorized(1002) is True
        assert can_write_role(1002) is False
        assert is_admin_role(1002) is False

        assert await delete_user_role(db_session, 1002) is True
        await refresh_role_cache(db_session)
        assert is_authorized(1002) is False

    try:
        asyncio.run(_run_with_db(tmp_path, scenario))
    finally:
        clear_role_cache()
        get_settings.cache_clear()


def test_text_never_calls_gemini_and_parses_without_verb(monkeypatch):
    import services.gemini_ai as ai_mod

    async def _boom(*args, **kwargs):
        raise AssertionError("Gemini AI must never be called for text messages")

    monkeypatch.setattr(ai_mod, "_call_gemini", _boom)

    async def scenario() -> None:
        r1 = await parse_voice_or_text(text="pure milky 354 000")
        assert r1["intent"] == "pay_supplier"
        assert r1["supplier_name"] == "pure milky"
        assert r1["amount"] == 354_000

        r2 = await parse_voice_or_text(text="Nafis 1.5 mln")
        assert r2["intent"] == "pay_supplier"
        assert r2["supplier_name"] == "Nafis"
        assert r2["amount"] == 1_500_000

        r3 = await parse_voice_or_text(text="450k")
        assert r3["intent"] == "number_only"
        assert r3["amount"] == 450_000

        r4 = await parse_voice_or_text(text="Salom qalesiz")
        assert r4["intent"] == "unknown"

    asyncio.run(scenario())


def test_image_resize_dedup_and_ai_usage_counter(tmp_path: Path):
    import io
    from PIL import Image
    from database.crud import find_nakladnoy_by_photo_unique_id, get_ai_usage_stats, record_ai_usage
    from services.gemini_ai import compress_image_for_ocr

    img = Image.new("RGB", (2600, 1800), color=(240, 240, 240))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=95)
    resized, mime = compress_image_for_ocr(buf.getvalue(), max_side=1280)
    assert mime == "image/jpeg"
    with Image.open(io.BytesIO(resized)) as out_im:
        assert max(out_im.size) == 1280

    async def scenario(db_session: AsyncSession) -> None:
        sess = await get_or_create_open_session(db_session, report_date="2026-11-20")
        p = await create_pending_nakladnoy(
            db_session,
            "Nafis",
            330_000,
            photo_file_id="f1",
            photo_unique_id="uniq_img_123",
            original_amount=330_620,
            session_id=sess.id,
        )
        await confirm_nakladnoy(db_session, p.id)
        found = await find_nakladnoy_by_photo_unique_id(db_session, "uniq_img_123")
        assert found is not None and found.id == p.id

        await record_ai_usage(db_session, "photo", "gemini-flash-lite-latest", 300, 40, 340, usage_date="2026-11-20")
        await record_ai_usage(db_session, "cache_hit", "cache", 0, 0, 0, usage_date="2026-11-20")
        stats = await get_ai_usage_stats(db_session, date_iso="2026-11-20")
        assert stats["calls"] == 1
        assert stats["cache_hits"] == 1
        assert stats["total_tokens"] == 340

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_navigation_router_overrides_active_fsm_state(tmp_path: Path, monkeypatch):
    from datetime import datetime, timezone
    from unittest.mock import AsyncMock
    from aiogram import Bot, Dispatcher
    from aiogram.fsm.storage.base import StorageKey
    from aiogram.types import Chat, Message, Update, User
    from bot.auth import clear_role_cache
    from bot.handlers import get_main_router
    from bot.keyboards import BTN_STATUS
    from bot.states import WalletStates
    from bot.storage import DatabaseFSMStorage
    from config import get_settings

    monkeypatch.setenv("ADMIN_IDS", "555111")
    get_settings.cache_clear()
    clear_role_cache()

    db_file = tmp_path / "nav_test.db"
    eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")

    async def scenario() -> None:
        import bot.handlers.wallet_nakladnoy as wn
        import bot.handlers.navigation as nav
        from database.session import init_db as _init

        await _init(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(wn, "async_session_maker", maker)

        storage = DatabaseFSMStorage(maker)
        dp = Dispatcher(storage=storage)
        dp.include_router(get_main_router())

        key = StorageKey(bot_id=123, chat_id=555111, user_id=555111)
        await storage.set_state(key, WalletStates.waiting_cash_in_amount)

        called = {"status": False, "cancel": False}
        orig_status = wn.handle_status_button

        async def spy_status(msg, state, actor_id=None):
            called["status"] = True
            await state.clear()

        monkeypatch.setattr(nav, "handle_status_button", spy_status)

        bot = AsyncMock(spec=Bot)
        bot.id = 123
        user = User(id=555111, is_bot=False, first_name="Admin")
        chat = Chat(id=555111, type="private")
        msg = Message(message_id=10, date=datetime.now(timezone.utc), chat=chat, from_user=user, text=BTN_STATUS)
        await dp.feed_update(bot, Update(update_id=1, message=msg))

        assert called["status"] is True
        assert await storage.get_state(key) is None

        # Verify "❌ Bekor qilish" also clears active state without getting swallowed
        await storage.set_state(key, WalletStates.waiting_cash_in_amount)
        monkeypatch.setattr(Message, "answer", AsyncMock())
        cancel_msg = Message(
            message_id=11, date=datetime.now(timezone.utc), chat=chat, from_user=user, text="❌ Bekor qilish"
        )
        await dp.feed_update(bot, Update(update_id=2, message=cancel_msg))
        assert await storage.get_state(key) is None
        monkeypatch.setattr(nav, "handle_status_button", orig_status)

    try:
        asyncio.run(scenario())
    finally:
        asyncio.run(eng.dispose())


def test_supplier_normalization_fuzzy_and_recent_suggestions(tmp_path: Path):
    from database.crud import (
        get_recent_amounts_for_supplier,
        get_recent_suppliers,
        get_supplier_sverka,
        resolve_supplier_name,
    )

    async def scenario(db_session: AsyncSession) -> None:
        # Alias mapping from seed defaults
        canon, sug = await resolve_supplier_name(db_session, "SAID AND PARTNERS")
        assert canon == "Alisa / SAID GROUP" and sug is None

        sess = await get_or_create_open_session(db_session, report_date="2026-11-20")
        p1 = await create_pending_nakladnoy(db_session, "Nafis", 330_000, session_id=sess.id)
        p2 = await create_pending_nakladnoy(db_session, "Nafis", 450_000, session_id=sess.id)
        await confirm_nakladnoy(db_session, p1.id)
        await confirm_nakladnoy(db_session, p2.id)

        # Case normalization
        c2, s2 = await resolve_supplier_name(db_session, "nafis")
        assert c2 == "Nafis" and s2 is None

        # Fuzzy suggestion for close typo
        c3, s3 = await resolve_supplier_name(db_session, "Nafiss")
        assert c3 == "Nafiss" and s3 == "Nafis"

        recents = await get_recent_suppliers(db_session, 6)
        assert "Nafis" in recents
        amts = await get_recent_amounts_for_supplier(db_session, "nafis", 3)
        assert amts == [450_000.0, 330_000.0]

        sv = await get_supplier_sverka(db_session, "2026-11")
        assert len(sv) == 2

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_supplier_debt_nasiya_and_statistics_and_search(tmp_path: Path):
    from database.crud import (
        add_supplier_debt,
        delete_supplier_debt,
        get_period_statistics,
        get_supplier_debt_balances,
        search_nakladnoys,
    )

    async def scenario(db_session: AsyncSession) -> None:
        sess = await get_or_create_open_session(db_session, report_date="2026-11-20")
        p1 = await create_pending_nakladnoy(db_session, "Non Oka", 1_000_000, session_id=sess.id)
        await confirm_nakladnoy(db_session, p1.id)

        found_name = await search_nakladnoys(db_session, "non")
        assert len(found_name) == 1
        found_date = await search_nakladnoys(db_session, "20.11.2026")
        assert len(found_date) == 1

        st = await get_period_statistics(db_session, "2026-11-01", "2026-11-30")
        assert st["total_spent"] == 1_000_000
        assert st["active_days"] == 1

        d1 = await add_supplier_debt(db_session, "OMBOR", "debt", 5_000_000, "Yog'")
        await add_supplier_debt(db_session, "ombor", "payment", 2_000_000, "Karta")
        d3 = await add_supplier_debt(db_session, "Nafis", "debt", 500_000)
        await delete_supplier_debt(db_session, d3.id)

        bals = await get_supplier_debt_balances(db_session)
        assert len(bals) == 1
        assert bals[0]["balance"] == 3_000_000
        assert d1.id > 0

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_excel_xulosa_range_and_sverka_pivot_chart(tmp_path: Path):
    import io
    from openpyxl import load_workbook
    from database.crud import get_range_report_data, get_supplier_sverka
    from services.excel_export import build_range_excel, build_sverka_excel

    async def scenario(db_session: AsyncSession) -> None:
        sess = await get_or_create_open_session(db_session, report_date="2026-11-20")
        await add_cash_transaction(db_session, 2_000_000, source_type="main", session_id=sess.id)
        p = await create_pending_nakladnoy(
            db_session, "Nafis", 192_000, original_amount=192_640, photo_file_id="pf1", session_id=sess.id
        )
        await confirm_nakladnoy(db_session, p.id, group_chat_id=-100123456, group_message_id=77)
        summary = await compute_session_summary(db_session, sess.id)

        wb1 = load_workbook(io.BytesIO(build_session_excel(summary)))
        assert wb1.sheetnames == ["Xulosa", "Nakladnoylar", "Kirim va Qarzlar"]
        assert wb1["Nakladnoylar"].cell(4, 4).value == 192640
        assert wb1["Nakladnoylar"].cell(4, 5).value == "Ha"
        assert wb1["Nakladnoylar"].cell(4, 6).hyperlink.target == "https://t.me/c/123456/77"

        rdata = await get_range_report_data(db_session, "2026-11-01", "2026-11-30")
        wb2 = load_workbook(io.BytesIO(build_range_excel("2026-11-01", "2026-11-30", rdata)))
        assert wb2.sheetnames == ["Xulosa", "Nakladnoylar", "Kirim va Qarzlar", "Postavshiklar"]

        sv_rows = await get_supplier_sverka(db_session, "2026-11")
        wb3 = load_workbook(io.BytesIO(build_sverka_excel("2026-11", sv_rows)))
        assert wb3.sheetnames == ["Postavshiklar", "Kunlar x Postavshiklar", "Barcha to'lovlar"]
        assert len(wb3["Postavshiklar"]._charts) == 1

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_backup_encryption_roundtrip():
    from services.backup import decrypt_backup_bytes, encrypt_backup_bytes

    plain = b"hisobot-backup-payload-123"
    enc = encrypt_backup_bytes(plain, "strong-parol-99")
    assert enc != plain
    assert decrypt_backup_bytes(enc, "strong-parol-99") == plain

    try:
        decrypt_backup_bytes(enc, "wrong-parol")
        raise AssertionError("Wrong password should raise InvalidToken")
    except Exception:
        pass


def test_backup_slots_four_times_a_day():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from services.backup import _slots_around

    tz = ZoneInfo("Asia/Tashkent")

    def around(h, m, s=0):
        prev, nxt = _slots_around(datetime(2026, 12, 23, h, m, s, tzinfo=tz))
        return prev.strftime("%d %H:%M"), nxt.strftime("%d %H:%M")

    assert around(3, 0) == ("22 23:30", "23 12:00")
    assert around(11, 59, 59) == ("22 23:30", "23 12:00")
    assert around(12, 0) == ("23 12:00", "23 16:00")
    assert around(19, 0) == ("23 16:00", "23 20:00")
    assert around(23, 45) == ("23 23:30", "24 12:00")


def test_scheduled_backup_retries_alerts_and_catches_up(tmp_path: Path, monkeypatch):
    import types
    from datetime import datetime
    from zoneinfo import ZoneInfo

    import services.backup as bk

    tz = ZoneInfo("Asia/Tashkent")
    eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{(tmp_path / 'bk.db').as_posix()}")
    monkeypatch.setattr(bk, "async_session_maker", maker)
    monkeypatch.setattr(
        bk, "get_settings",
        lambda: types.SimpleNamespace(TIMEZONE="Asia/Tashkent", BACKUP_PASSWORD="", admin_id_list=[7]),
    )
    sleeps: list = []

    class Stop(Exception):
        pass

    async def fake_sleep(sec):
        sleeps.append(sec)
        if stop_on_sleep:
            raise Stop

    monkeypatch.setattr(bk.asyncio, "sleep", fake_sleep)
    stop_on_sleep = False

    class FakeBot:
        def __init__(self, fail_times):
            self.fail, self.docs, self.msgs = fail_times, [], []

        async def send_document(self, cid, doc, **kw):
            if self.fail:
                self.fail -= 1
                raise RuntimeError("network")
            self.docs.append(kw["disable_notification"])

        async def send_message(self, cid, text):
            self.msgs.append(text)

    async def scenario():
        nonlocal stop_on_sleep
        await init_db(engine_override=eng, session_maker_override=maker)
        noon = datetime(2026, 12, 23, 12, 0, tzinfo=tz)

        # two network errors, then delivered silently, no alert
        bot = FakeBot(2)
        assert await bk.run_scheduled_backup(bot, noon) is True
        assert bot.docs == [True] and bot.msgs == [] and sleeps == [120, 300]
        assert await bk._slot_already_sent(noon)
        assert not await bk._slot_already_sent(noon.replace(hour=16))

        # never delivered -> exactly one alert, slot stays unsent
        sleeps.clear()
        bot = FakeBot(99)
        assert await bk.run_scheduled_backup(bot, noon.replace(hour=16)) is False
        assert len(sleeps) == len(bk.RETRY_DELAYS_SEC) and len(bot.msgs) == 1 and "16:00" in bot.msgs[0]
        assert not await bk._slot_already_sent(noon.replace(hour=16))

        # restart with a missed slot: sends once right away, then waits for the next slot
        async with maker() as db:
            await bk.set_app_setting(db, bk.LAST_SLOT_KEY, "")
        for expected in (1, 0):
            sleeps.clear()
            bot, stop_on_sleep = FakeBot(0), True
            try:
                await bk.backup_scheduler(bot)
            except Stop:
                pass
            assert len(bot.docs) == expected and 0 < sleeps[0] <= 12.5 * 3600
        await eng.dispose()

    asyncio.run(scenario())


def test_idempotent_schema_upgrade_from_legacy_db(tmp_path: Path):
    import sqlite3
    from sqlalchemy import inspect

    db_file = tmp_path / "legacy.db"
    con = sqlite3.connect(db_file)
    con.executescript(
        """
        CREATE TABLE daily_cash_sessions (id INTEGER PRIMARY KEY, report_date VARCHAR(16), status VARCHAR(16), opening_balance FLOAT, actual_counted_cash FLOAT, expected_cash FLOAT, difference FLOAT, created_at DATETIME, closed_at DATETIME);
        CREATE TABLE nakladnoy_payments (id INTEGER PRIMARY KEY, session_id INTEGER, supplier_name VARCHAR(255), amount FLOAT, photo_file_id VARCHAR(512), note TEXT, status VARCHAR(16), group_chat_id BIGINT, group_message_id INTEGER, created_at DATETIME, updated_at DATETIME);
        CREATE TABLE audit_logs (id INTEGER PRIMARY KEY, action VARCHAR(32), entity VARCHAR(32), entity_id INTEGER, details TEXT, created_at DATETIME);
        INSERT INTO daily_cash_sessions VALUES (1, '2026-11-01', 'open', 0, NULL, 0, NULL, NULL, NULL);
        INSERT INTO nakladnoy_payments VALUES (1, 1, 'OMBOR', 500000, NULL, '', 'confirmed', NULL, NULL, NULL, NULL);
        """
    )
    con.close()

    eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")

    async def scenario() -> None:
        await init_db(engine_override=eng, session_maker_override=maker)
        async with eng.connect() as conn:
            def _check(sync_conn):
                insp = inspect(sync_conn)
                nak_cols = {c["name"] for c in insp.get_columns("nakladnoy_payments")}
                audit_cols = {c["name"] for c in insp.get_columns("audit_logs")}
                tables = set(insp.get_table_names())
                return nak_cols, audit_cols, tables

            nak_cols, audit_cols, tables = await conn.run_sync(_check)
            assert "photo_unique_id" in nak_cols
            assert "original_amount" in nak_cols
            assert "user_id" in audit_cols
            assert {"fsm_states", "ai_usage_logs", "user_roles", "supplier_debts"}.issubset(tables)

    try:
        asyncio.run(scenario())
    finally:
        asyncio.run(eng.dispose())


def test_photo_caption_overrides_ocr_supplier_and_zero_token_shortcut(monkeypatch):
    from config import get_settings
    import services.gemini_ai as ai_mod

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    get_settings.cache_clear()

    assert ai_mod.parse_photo_caption("Nafis") == ("Nafis", None)
    assert ai_mod.parse_photo_caption("Dilshod Tovuq") == ("Dilshod Tovuq", None)
    assert ai_mod.parse_photo_caption("S4 dan kelgan") == ("S4 dan kelgan", None)
    assert ai_mod.parse_photo_caption("500 000 Nafis") == ("Nafis", 500_000.0)
    assert ai_mod.parse_photo_caption("Nafis 330 000") == ("Nafis", 330_000.0)
    assert ai_mod.parse_photo_caption("330 000") == (None, 330_000.0)

    async def scenario() -> None:
        # 1. Caption supplier strictly overrides wrong/unclear OCR supplier and sets is_clear=True
        async def fake_gemini(parts, response_schema=None):
            return (
                {"supplier_name": "Wrong Co", "amount": 450000, "is_clear": False, "notes": ""},
                {"promptTokenCount": 10, "candidatesTokenCount": 5, "totalTokenCount": 15},
                "gemini-flash-lite-latest",
            )

        monkeypatch.setattr(ai_mod, "_call_gemini", fake_gemini)
        res1 = await ai_mod.extract_nakladnoy_from_image(b"img", caption="Nafis")
        assert res1["supplier_name"] == "Nafis"
        assert res1["amount"] == 450_000.0
        assert res1["is_clear"] is True

        # 2. Zero-token fast path when caption has both supplier and amount
        async def boom_gemini(*args, **kwargs):
            raise AssertionError("Gemini must not be called when caption provides both supplier and amount")

        monkeypatch.setattr(ai_mod, "_call_gemini", boom_gemini)
        res2 = await ai_mod.extract_nakladnoy_from_image(b"img", caption="Nafis 330 000")
        assert res2["supplier_name"] == "Nafis"
        assert res2["amount"] == 330_000.0
        assert res2["is_clear"] is True

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()


def test_nakladnoy_debt_and_mark_paid_same_day_and_next_day(tmp_path: Path):
    from bot.handlers.wallet_nakladnoy import render_nakladnoy_group_caption, render_status_text
    from bot.keyboards import auto_confirmed_nakladnoy_kb, nakladnoy_confirm_kb
    from database.crud import (
        list_unpaid_debt_nakladnoys,
        mark_nakladnoy_as_debt,
        mark_nakladnoy_as_paid,
    )

    assert any(
        "nak:save_debt:1" in (b.callback_data or "")
        for row in nakladnoy_confirm_kb(1).inline_keyboard
        for b in row
    )
    assert any(
        "nak:mark_debt:1" in (b.callback_data or "")
        for row in auto_confirmed_nakladnoy_kb(1, is_debt=False).inline_keyboard
        for b in row
    )
    assert any(
        "nak:mark_paid:1" in (b.callback_data or "")
        for row in auto_confirmed_nakladnoy_kb(1, is_debt=True).inline_keyboard
        for b in row
    )

    async def scenario(db_session: AsyncSession) -> None:
        sess1 = await get_or_create_open_session(db_session, report_date="2026-11-20")
        await add_cash_transaction(db_session, 10_000_000, source_type="main", session_id=sess1.id)

        p1 = await create_pending_nakladnoy(
            db_session, "Иброхимов В. Х.", 1_300_000, session_id=sess1.id
        )
        await confirm_nakladnoy(db_session, p1.id, group_chat_id=-1001, group_message_id=10)

        sum_paid = await compute_session_summary(db_session, sess1.id)
        assert sum_paid.expected_cash == 8_700_000

        # Toggle paid nakladnoy -> Qarzga: cash-on-hand restored, group caption marked QARZGA
        debt_pay = await mark_nakladnoy_as_debt(db_session, p1.id, user_id=555)
        assert debt_pay is not None and debt_pay.is_debt is True
        assert "QARZGA" in render_nakladnoy_group_caption(debt_pay)

        sum_debt = await compute_session_summary(db_session, sess1.id)
        assert sum_debt.expected_cash == 10_000_000
        assert sum_debt.total_nakladnoy_spent == 0.0
        assert len(sum_debt.debt_nakladnoys) == 1
        assert sum_debt.all_unpaid_debt_count == 1
        assert "Qarzga olingan" in render_status_text(sum_debt)
        assert len(await list_unpaid_debt_nakladnoys(db_session)) == 1

        # Close Day 1 cleanly (10,000,000 counted -> diff 0), then open Day 2
        closed1 = await close_cash_session(db_session, sess1.id, actual_counted_cash=10_000_000)
        assert closed1.session.difference == 0.0

        sess2 = await get_or_create_open_session(db_session, report_date="2026-11-21")
        assert sess2.id != sess1.id

        # Pay yesterday's debt on Day 2 -> moves payout into Day 2, leaves Day 1 untouched!
        paid_res = await mark_nakladnoy_as_paid(db_session, p1.id, user_id=555)
        assert paid_res is not None
        paid_pay, moved = paid_res
        assert moved is True
        assert paid_pay.is_debt is False
        assert paid_pay.session_id == sess2.id
        assert "TO'LANDI" in render_nakladnoy_group_caption(paid_pay, tag="✅ [QARZ TO'LANDI]")

        day2_sum = await compute_session_summary(db_session, sess2.id)
        assert day2_sum.expected_cash == 8_700_000
        assert day2_sum.all_unpaid_debt_count == 0
        assert len(await list_unpaid_debt_nakladnoys(db_session)) == 0

        day1_check = await db_session.get(type(sess1), sess1.id)
        assert day1_check.expected_cash == 10_000_000
        assert day1_check.difference == 0.0

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_nakladnoy_card_and_transfer_do_not_deduct_cash_and_show_in_stats(tmp_path: Path):
    import io
    from openpyxl import load_workbook
    from bot.handlers.admin_tools import _render_period_stats_text
    from bot.handlers.wallet_nakladnoy import render_nakladnoy_group_caption, render_status_text
    from bot.keyboards import (
        auto_confirmed_nakladnoy_kb,
        confirmed_nakladnoy_edit_kb,
        nakladnoy_confirm_kb,
    )
    from database.crud import (
        get_period_statistics,
        get_supplier_sverka,
        set_nakladnoy_payment_method,
    )
    from services.excel_export import build_session_excel, build_sverka_excel

    confirm_cbs = [b.callback_data for row in nakladnoy_confirm_kb(1).inline_keyboard for b in row]
    assert "nak:confirm:1" in confirm_cbs
    assert "nak:save_pm:1:card" in confirm_cbs
    assert "nak:save_pm:1:transfer" in confirm_cbs
    assert "nak:save_debt:1" in confirm_cbs

    auto_cbs = [
        b.callback_data
        for row in auto_confirmed_nakladnoy_kb(1, is_debt=False, payment_method="cash").inline_keyboard
        for b in row
    ]
    assert "nak:set_pm:1:card" in auto_cbs
    assert "nak:set_pm:1:transfer" in auto_cbs
    assert "nak:set_pm:1:cash" in auto_cbs

    debt_edit_cbs = [
        b.callback_data
        for row in confirmed_nakladnoy_edit_kb(1, is_debt=True, is_admin=False).inline_keyboard
        for b in row
    ]
    assert "nak:mark_paid:1" in debt_edit_cbs
    assert "nak:set_pm:1:card" in debt_edit_cbs
    assert "nak:set_pm:1:transfer" in debt_edit_cbs

    async def scenario(db_session: AsyncSession) -> None:
        sess1 = await get_or_create_open_session(db_session, report_date="2026-11-22")
        await add_cash_transaction(db_session, 10_000_000, source_type="main", session_id=sess1.id)

        p_cash = await create_pending_nakladnoy(db_session, "Naqd Supplier", 1_000_000, session_id=sess1.id)
        p_card = await create_pending_nakladnoy(db_session, "Karta Supplier", 2_000_000, session_id=sess1.id)
        p_xfer = await create_pending_nakladnoy(db_session, "Otkazma Supplier", 3_000_000, session_id=sess1.id)
        p_debt = await create_pending_nakladnoy(db_session, "Qarz Supplier", 500_000, session_id=sess1.id)

        # Default payment_method is cash
        confirmed_cash = await confirm_nakladnoy(db_session, p_cash.id)
        assert confirmed_cash.payment_method == "cash"
        confirmed_card = await confirm_nakladnoy(db_session, p_card.id, payment_method="card")
        confirmed_xfer = await confirm_nakladnoy(db_session, p_xfer.id, payment_method="transfer")
        await confirm_nakladnoy(db_session, p_debt.id, is_debt=True)

        assert "KARTA" in render_nakladnoy_group_caption(confirmed_card)
        assert "PERECHESLENIYA" in render_nakladnoy_group_caption(confirmed_xfer)

        # Only cash nakladnoy (1,000,000) deducts from expected_cash (9,000,000)!
        s1 = await compute_session_summary(db_session, sess1.id)
        assert s1.total_nakladnoy_spent == 1_000_000.0
        assert s1.total_card_spent == 2_000_000.0
        assert s1.total_transfer_spent == 3_000_000.0
        assert s1.expected_cash == 9_000_000.0
        assert len(s1.confirmed_nakladnoys) == 1
        assert len(s1.noncash_nakladnoys) == 2

        status_txt = render_status_text(s1)
        assert "Karta / Perechesleniya" in status_txt
        assert "9 000 000" in status_txt

        # Switch cash -> card restores cash-on-hand to 10,000,000; switch back restores 9,000,000
        await set_nakladnoy_payment_method(db_session, p_cash.id, "card", user_id=777)
        s_after_switch = await compute_session_summary(db_session, sess1.id)
        assert s_after_switch.expected_cash == 10_000_000.0
        assert s_after_switch.total_card_spent == 3_000_000.0

        await set_nakladnoy_payment_method(db_session, p_cash.id, "cash", user_id=777)
        s_restored = await compute_session_summary(db_session, sess1.id)
        assert s_restored.expected_cash == 9_000_000.0

        # Period statistics breakdown & hourly single-day series + Sverka + Session Excel
        st = await get_period_statistics(db_session, "2026-11-22", "2026-11-22")
        assert st["cash_spent"] == 1_000_000.0
        assert st["card_spent"] == 2_000_000.0
        assert st["transfer_spent"] == 3_000_000.0
        assert st["total_spent"] == 6_000_000.0
        assert st["granularity"] == "hourly"
        assert len(st["daily_series"]) >= 6
        assert all(":" in pt["date"] and "–" in pt["label"] for pt in st["daily_series"])
        assert abs(sum(pt["spent"] for pt in st["daily_series"]) - 6_000_000.0) < 0.01
        stats_txt = _render_period_stats_text("Statistika", st)
        assert "Karta" in stats_txt and "Perechesleniya" in stats_txt

        sverka_rows = await get_supplier_sverka(db_session, "2026-11")
        pm_by_sup = {r["supplier"]: r["payment_method"] for r in sverka_rows}
        assert pm_by_sup["Naqd Supplier"] == "cash"
        assert pm_by_sup["Karta Supplier"] == "card"
        assert pm_by_sup["Otkazma Supplier"] == "transfer"

        wb_sess = load_workbook(io.BytesIO(build_session_excel(s_restored)))
        assert "Karta va Perechesleniya" in wb_sess.sheetnames
        assert wb_sess["Nakladnoylar"].cell(4, 3).value == 1_000_000

        wb_sv = load_workbook(io.BytesIO(build_sverka_excel("2026-11", sverka_rows)))
        assert wb_sv["Barcha to'lovlar"].cell(3, 8).value == "To'lov turi"
        methods_col = [
            wb_sv["Barcha to'lovlar"].cell(r, 8).value
            for r in range(4, 4 + len(sverka_rows))
        ]
        assert {"Naqd", "Karta", "Perechesleniya"}.issubset(set(methods_col))

        # Close Day 1 and pay unpaid debt using transfer on Day 2 -> moves to Day 2 without deducting cash!
        await close_cash_session(db_session, sess1.id, actual_counted_cash=9_000_000)
        sess2 = await get_or_create_open_session(db_session, report_date="2026-11-23")
        await add_cash_transaction(db_session, 1_000_000, source_type="main", session_id=sess2.id)

        paid_debt, moved = await set_nakladnoy_payment_method(db_session, p_debt.id, "transfer", user_id=777)
        assert moved is True
        assert paid_debt.is_debt is False
        assert paid_debt.payment_method == "transfer"
        assert paid_debt.session_id == sess2.id
        cap = render_nakladnoy_group_caption(paid_debt, tag="✅ [QARZ TO'LANDI — O'TKAZMA]")
        assert "QARZ TO'LANDI" in cap and "PERECHESLENIYA" in cap

        s2 = await compute_session_summary(db_session, sess2.id)
        assert s2.opening_balance == 9_000_000.0
        assert s2.expected_cash == 10_000_000.0
        assert s2.total_nakladnoy_spent == 0.0
        assert s2.total_transfer_spent == 500_000.0

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_quick_amount_direct_input_and_benign_error_filter(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.methods import AnswerCallbackQuery
    from bot.handlers import admin_tools as admin_mod
    from bot.handlers import wallet_nakladnoy as wallet_mod
    from bot.keyboards import nakladnoy_quick_amount_kb
    from bot.states import WalletStates
    from config import get_settings

    # 1. Quick-amount keyboard removes redundant manual button & retains adjustments + back
    kb = nakladnoy_quick_amount_kb(27, is_confirmed=True)
    cbs = [b.callback_data for row in kb.inline_keyboard for b in row]
    assert cbs == [
        "nak:adj:27:-10000",
        "nak:adj:27:-1000",
        "nak:adj:27:1000",
        "nak:adj:27:10000",
        "nak:adj_round:27",
        "nak_view:27",
    ]
    assert "nak:edit_amt_manual:27" not in cbs

    # 2. Global error handler ignores stale Telegram callback timeout errors, alerts on real ones
    monkeypatch.setenv("BOT_TOKEN", "test-token")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("ADMIN_IDS", "111")
    get_settings.cache_clear()

    sent_alerts: list[str] = []

    class DummyBot:
        def __init__(self) -> None:
            self.cleared_markups: list[tuple[int, int]] = []

        async def send_message(self, chat_id: int, text: str, **kwargs) -> None:
            sent_alerts.append(text)

        async def edit_message_reply_markup(self, chat_id: int, message_id: int, reply_markup=None) -> None:
            self.cleared_markups.append((chat_id, message_id))

    class FakeState:
        def __init__(self) -> None:
            self.cur_state = None
            self.data: dict = {}

        async def get_state(self):
            return self.cur_state

        async def set_state(self, st) -> None:
            self.cur_state = st.state if hasattr(st, "state") else st

        async def update_data(self, **kwargs) -> None:
            self.data.update(kwargs)

        async def get_data(self) -> dict:
            return dict(self.data)

        async def clear(self) -> None:
            self.cur_state = None
            self.data.clear()

    async def scenario() -> None:
        dummy_bot = DummyBot()
        stale_exc = TelegramBadRequest(
            method=AnswerCallbackQuery(callback_query_id="1"),
            message="Bad Request: query is too old and response timeout expired or query ID is invalid",
        )
        assert await admin_mod.on_error(SimpleNamespace(exception=stale_exc), dummy_bot) is True
        assert sent_alerts == []

        assert await admin_mod.on_error(SimpleNamespace(exception=RuntimeError("boom")), dummy_bot) is True
        assert len(sent_alerts) == 1 and "boom" in sent_alerts[0]

        # 3. Direct amount typing works immediately after clicking nak:edit_amt:<id> without extra button
        db_file = tmp_path / "direct_amt.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        monkeypatch.setattr(wallet_mod, "async_session_maker", maker)
        try:
            await init_db(engine_override=eng, session_maker_override=maker)
            async with maker() as db:
                sess = await get_or_create_open_session(db, report_date="2026-11-24")
                p = await create_pending_nakladnoy(db, "ISMAT KEPAK NON", 130_000, session_id=sess.id)
                await confirm_nakladnoy(db, p.id, user_id=111)

            state = FakeState()
            user = SimpleNamespace(id=111, full_name="Admin")
            chat = SimpleNamespace(id=111, type="private")
            replies: list[str] = []

            class FakeMsg:
                def __init__(self, msg_id: int = 50, text: str = "") -> None:
                    self.message_id = msg_id
                    self.chat = chat
                    self.from_user = user
                    self.text = text
                    self.voice = None
                    self.audio = None
                    self.bot = dummy_bot

                async def edit_text(self, text: str, **kwargs) -> None:
                    replies.append(text)

                async def answer(self, text: str, **kwargs) -> None:
                    replies.append(text)

            class FakeCb:
                def __init__(self, data: str, msg: FakeMsg) -> None:
                    self.data = data
                    self.from_user = user
                    self.message = msg
                    self.bot = dummy_bot

                async def answer(self, *args, **kwargs) -> None:
                    return None

            prompt_msg = FakeMsg(msg_id=50)
            await wallet_mod.cb_nakladnoy_edit_amt_prompt(FakeCb(f"nak:edit_amt:{p.id}", prompt_msg), state)
            assert state.cur_state == WalletStates.waiting_edit_nakladnoy_amount.state
            assert state.data["payment_id"] == p.id
            assert state.data["edit_msg_id"] == 50

            # User types "260000" directly below without tapping another button
            await wallet_mod.process_edit_nakladnoy_amount(FakeMsg(msg_id=51, text="260000"), state)
            assert state.cur_state is None
            assert (111, 50) in dummy_bot.cleared_markups
            assert any("260 000" in r for r in replies)

            async with maker() as db:
                updated = await db.get(type(p), p.id)
                assert float(updated.amount) == 260_000.0

            # Opening quick-adjust then pressing Back clears FSM state
            await wallet_mod.cb_nakladnoy_edit_amt_prompt(FakeCb(f"nak:edit_amt:{p.id}", prompt_msg), state)
            assert state.cur_state == WalletStates.waiting_edit_nakladnoy_amount.state
            await wallet_mod.cb_nakladnoy_edit_view(FakeCb(f"nak_view:{p.id}", prompt_msg), state)
            assert state.cur_state is None
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()


def test_all_known_suppliers_pagination_and_inline_supplier_edit(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace
    from bot.handlers import wallet_nakladnoy as wallet_mod
    from bot.keyboards import SUPPLIERS_PAGE_SIZE, edit_supplier_pick_kb, quick_suppliers_kb
    from bot.states import WalletStates
    from config import get_settings
    from database.crud import (
        add_or_update_supplier,
        add_supplier_debt,
        delete_supplier_debt,
        get_all_known_suppliers,
    )

    monkeypatch.setenv("BOT_TOKEN", "test-token")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("ADMIN_IDS", "111")
    get_settings.cache_clear()

    class DummyBot:
        def __init__(self) -> None:
            self.cleared_markups: list[tuple[int, int]] = []

        async def edit_message_reply_markup(self, chat_id: int, message_id: int, reply_markup=None) -> None:
            self.cleared_markups.append((chat_id, message_id))

    class FakeState:
        def __init__(self) -> None:
            self.cur_state = None
            self.data: dict = {}

        async def get_state(self):
            return self.cur_state

        async def set_state(self, st) -> None:
            self.cur_state = st.state if hasattr(st, "state") else st

        async def update_data(self, **kwargs) -> None:
            self.data.update(kwargs)

        async def get_data(self) -> dict:
            return dict(self.data)

        async def clear(self) -> None:
            self.cur_state = None
            self.data.clear()

    async def scenario() -> None:
        db_file = tmp_path / "all_suppliers.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        monkeypatch.setattr(wallet_mod, "async_session_maker", maker)
        try:
            await init_db(engine_override=eng, session_maker_override=maker)
            async with maker() as db:
                seeded_cfgs = await list_suppliers(db)
                expected_total = len(seeded_cfgs) + 22
                sess = await get_or_create_open_session(db, report_date="2026-11-25")
                await add_or_update_supplier(db, "Config Only Brand", aliases="confalias")
                for i in range(1, 21):
                    p = await create_pending_nakladnoy(db, f"Supplier {i:02d}", 100_000, session_id=sess.id)
                    await confirm_nakladnoy(db, p.id, user_id=111)
                # Duplicate via alias resolves cleanly to canonical name
                p_alias = await create_pending_nakladnoy(db, "confalias", 150_000, session_id=sess.id)
                await confirm_nakladnoy(db, p_alias.id, user_id=111)

                await add_supplier_debt(db, "Debt Only Vendor", "debt", 200_000, user_id=111)
                del_debt = await add_supplier_debt(db, "Deleted Debt Vendor", "debt", 50_000, user_id=111)
                await delete_supplier_debt(db, del_debt.id, user_id=111)

                all_sups = await get_all_known_suppliers(db)
                assert len(all_sups) == expected_total
                assert all_sups[0] == "Config Only Brand"
                assert all_sups[1] == "Supplier 20"
                assert "Debt Only Vendor" in all_sups
                assert "Deleted Debt Vendor" not in all_sups
                assert "confalias" not in all_sups

            # Pagination keyboard checks
            assert SUPPLIERS_PAGE_SIZE == 16
            q0 = quick_suppliers_kb(all_sups, page=0)
            q0_cbs = [b.callback_data for row in q0.inline_keyboard for b in row]
            assert "qsup:0" in q0_cbs and "qsup:15" in q0_cbs and "qsup:16" not in q0_cbs
            assert "qsup:page:1" in q0_cbs and "noop" in q0_cbs and "qsup:cancel" in q0_cbs

            q1 = quick_suppliers_kb(all_sups, page=1)
            q1_cbs = [b.callback_data for row in q1.inline_keyboard for b in row]
            assert "qsup:16" in q1_cbs and f"qsup:{expected_total - 1}" in q1_cbs and "qsup:page:0" in q1_cbs

            e0 = edit_supplier_pick_kb(p_alias.id, all_sups, is_confirmed=True, page=0)
            e0_cbs = [b.callback_data for row in e0.inline_keyboard for b in row]
            assert f"nak:pick_sup:{p_alias.id}:0" in e0_cbs
            assert f"nak:pick_sup:{p_alias.id}:15" in e0_cbs
            assert f"nak:sup_page:{p_alias.id}:1" in e0_cbs
            assert f"nak_view:{p_alias.id}" in e0_cbs

            e1_pend = edit_supplier_pick_kb(p_alias.id, all_sups, is_confirmed=False, page=1)
            e1_cbs = [b.callback_data for row in e1_pend.inline_keyboard for b in row]
            assert f"nak:pick_sup:{p_alias.id}:16" in e1_cbs
            assert f"nak:sup_page:{p_alias.id}:0" in e1_cbs
            assert f"nak:back_card:{p_alias.id}" in e1_cbs

            # End-to-end handlers: Add Nakladnoy pagination + Edit Supplier pick + Direct type
            dummy_bot = DummyBot()
            user = SimpleNamespace(id=111, full_name="Admin")
            chat = SimpleNamespace(id=111, type="private")
            markups_log = []
            texts_log = []

            class FakeMsg:
                def __init__(self, msg_id: int = 80, text: str = "") -> None:
                    self.message_id = msg_id
                    self.chat = chat
                    self.from_user = user
                    self.text = text
                    self.voice = None
                    self.audio = None
                    self.bot = dummy_bot

                async def answer(self, text: str, reply_markup=None, **kwargs) -> None:
                    texts_log.append(text)
                    markups_log.append(reply_markup)

                async def edit_text(self, text: str, reply_markup=None, **kwargs) -> None:
                    texts_log.append(text)
                    markups_log.append(reply_markup)

                async def edit_reply_markup(self, reply_markup=None, **kwargs) -> None:
                    markups_log.append(reply_markup)

            class FakeCb:
                def __init__(self, data: str, msg: FakeMsg) -> None:
                    self.data = data
                    self.from_user = user
                    self.message = msg
                    self.bot = dummy_bot

                async def answer(self, *args, **kwargs) -> None:
                    return None

            state = FakeState()
            msg = FakeMsg(msg_id=80)
            await wallet_mod.handle_add_nakladnoy_btn(msg, state, actor_id=111)
            assert len(state.data["quick_suppliers"]) == expected_total
            assert any("qsup:page:1" in (b.callback_data or "") for r in markups_log[-1].inline_keyboard for b in r)

            await wallet_mod.cb_quick_supplier_page(FakeCb("qsup:page:1", msg), state)
            assert any("qsup:16" in (b.callback_data or "") for r in markups_log[-1].inline_keyboard for b in r)

            # Open Edit Supplier picker -> flips to page 1 -> clicks item 17
            await wallet_mod.cb_nakladnoy_edit_sup_prompt(FakeCb(f"nak:edit_sup:{p_alias.id}", msg), state)
            assert state.cur_state == WalletStates.waiting_edit_nakladnoy_supplier.state
            assert any(f"nak:sup_page:{p_alias.id}:1" in (b.callback_data or "") for r in markups_log[-1].inline_keyboard for b in r)

            await wallet_mod.cb_nakladnoy_edit_sup_page(FakeCb(f"nak:sup_page:{p_alias.id}:1", msg), state)
            assert any(f"nak:pick_sup:{p_alias.id}:17" in (b.callback_data or "") for r in markups_log[-1].inline_keyboard for b in r)

            await wallet_mod.cb_nakladnoy_pick_supplier(FakeCb(f"nak:pick_sup:{p_alias.id}:17", msg), state)
            assert state.cur_state is None
            async with maker() as db:
                updated1 = await db.get(type(p_alias), p_alias.id)
                assert updated1.supplier_name == all_sups[17]

            # Re-open Edit Supplier picker and type a new name directly below
            await wallet_mod.cb_nakladnoy_edit_sup_prompt(FakeCb(f"nak:edit_sup:{p_alias.id}", msg), state)
            await wallet_mod.process_edit_nakladnoy_supplier(FakeMsg(msg_id=81, text="Manual Custom Oka"), state)
            assert state.cur_state is None
            assert (111, 80) in dummy_bot.cleared_markups
            async with maker() as db:
                updated2 = await db.get(type(p_alias), p_alias.id)
                assert updated2.supplier_name == "Manual Custom Oka"
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()


def test_nakladnoy_session_seq_numbering_and_daily_reset(tmp_path: Path):
    from bot.handlers.wallet_nakladnoy import render_nakladnoy_group_caption
    from database.crud import get_nakladnoy_session_seq

    async def scenario(db_session: AsyncSession) -> None:
        s1 = await get_or_create_open_session(db_session, report_date="2026-11-26")
        await add_cash_transaction(db_session, 5_000_000, source_type="main", session_id=s1.id)

        p1 = await create_pending_nakladnoy(db_session, "RDB Yunusobod 1", 1_554_000, session_id=s1.id)
        # Pending draft has no confirmed session sequence yet
        assert await get_nakladnoy_session_seq(db_session, p1) is None
        await confirm_nakladnoy(db_session, p1.id)

        # Deleted draft between confirmed payments must not consume sequence numbers
        p_del = await create_pending_nakladnoy(db_session, "Deleted Draft", 100_000, session_id=s1.id)
        await delete_nakladnoy(db_session, p_del.id)

        p2 = await create_pending_nakladnoy(db_session, "Karta Vendor", 400_000, session_id=s1.id)
        await confirm_nakladnoy(db_session, p2.id, payment_method="card")

        p3 = await create_pending_nakladnoy(db_session, "Qarz Vendor", 250_000, session_id=s1.id)
        await confirm_nakladnoy(db_session, p3.id, is_debt=True)

        assert await get_nakladnoy_session_seq(db_session, p_del) is None
        assert await get_nakladnoy_session_seq(db_session, p1) == 1
        assert await get_nakladnoy_session_seq(db_session, p2) == 2
        assert await get_nakladnoy_session_seq(db_session, p3) == 3

        assert f"Nakladnoy #{p1.id} / 1" in render_nakladnoy_group_caption(p1, session_seq=1)
        assert f"Nakladnoy #{p2.id} / 2" in render_nakladnoy_group_caption(p2, session_seq=2)
        assert f"Nakladnoy #{p3.id} / 3" in render_nakladnoy_group_caption(p3, session_seq=3)

        # Close Day 1 -> Open Day 2 -> daily ordinal resets cleanly to 1
        await close_cash_session(db_session, s1.id, actual_counted_cash=3_446_000)
        s2 = await get_or_create_open_session(db_session, report_date="2026-11-27")
        p4 = await create_pending_nakladnoy(db_session, "Next Day Supplier", 300_000, session_id=s2.id)
        await confirm_nakladnoy(db_session, p4.id)

        assert p4.id > p3.id
        assert await get_nakladnoy_session_seq(db_session, p4) == 1
        assert f"Nakladnoy #{p4.id} / 1" in render_nakladnoy_group_caption(p4, session_seq=1)

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_fsm_storage_cache_and_fast_expected_cash_sync(tmp_path: Path, monkeypatch):
    from aiogram.fsm.state import State
    from aiogram.fsm.storage.base import StorageKey
    from bot.handlers import wallet_nakladnoy as wallet_mod
    from bot.storage import DatabaseFSMStorage
    from database.crud import _sync_session_expected_cash, set_nakladnoy_payment_method

    async def scenario() -> None:
        db_file = tmp_path / "perf_test.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        monkeypatch.setattr(wallet_mod, "async_session_maker", maker)
        try:
            await init_db(engine_override=eng, session_maker_override=maker)

            # 1. FSM storage write-through RAM cache + DB persistence across instances
            st1 = DatabaseFSMStorage(maker)
            key = StorageKey(bot_id=1, chat_id=22, user_id=22)
            sample_state = State(state="edit_amt", group_name="Wallet")

            await st1.set_state(key, sample_state)
            await st1.set_data(key, {"payment_id": 99, "items": ["a", "b"]})
            assert await st1.get_state(key) == "Wallet:edit_amt"

            cached_view = await st1.get_data(key)
            cached_view["mutated"] = True
            assert "mutated" not in await st1.get_data(key)

            # Identical repeat writes are skipped cleanly & fresh instance reads persisted state
            await st1.set_state(key, sample_state)
            await st1.set_data(key, {"payment_id": 99, "items": ["a", "b"]})
            st2 = DatabaseFSMStorage(maker)
            assert await st2.get_state(key) == "Wallet:edit_amt"
            assert await st2.get_data(key) == {"payment_id": 99, "items": ["a", "b"]}

            # 2. Fast _sync_session_expected_cash stays 100% consistent with compute_session_summary
            async with maker() as db:
                sess = await get_or_create_open_session(db, report_date="2026-11-28")
                await add_cash_transaction(db, 5_000_000, source_type="main", session_id=sess.id)
                await add_cash_transaction(db, 1_000_000, source_type="kassa_debt", session_id=sess.id)
                await add_cash_transaction(db, 500_000, source_type="kassa_repay", session_id=sess.id)

                p_cash = await create_pending_nakladnoy(
                    db, "Cash Co", 1_200_000, photo_file_id="fake-photo-id", session_id=sess.id
                )
                await confirm_nakladnoy(
                    db, p_cash.id, group_chat_id=-1009, group_message_id=77, payment_method="cash"
                )
                p_card = await create_pending_nakladnoy(db, "Card Co", 800_000, session_id=sess.id)
                await confirm_nakladnoy(db, p_card.id, payment_method="card")
                p_debt = await create_pending_nakladnoy(db, "Debt Co", 400_000, session_id=sess.id)
                await confirm_nakladnoy(db, p_debt.id, is_debt=True)

                await db.refresh(sess)
                full = await compute_session_summary(db, sess.id)
                assert sess.expected_cash == full.expected_cash == 4_300_000.0

                await update_nakladnoy(db, p_cash.id, amount=777_000)
                await set_nakladnoy_payment_method(db, p_card.id, "transfer")
                await _sync_session_expected_cash(db, sess.id)
                await db.refresh(sess)
                full2 = await compute_session_summary(db, sess.id)
                assert sess.expected_cash == full2.expected_cash == 4_723_000.0

            # 3. Coalesced background group sync triggers only 1 edit after rapid burst
            edited_captions: list[str] = []

            class FakeGroupBot:
                async def edit_message_caption(self, chat_id: int, message_id: int, caption: str, **kwargs) -> None:
                    edited_captions.append(caption)

            fake_bot = FakeGroupBot()
            async with maker() as db:
                fresh = await db.get(type(p_cash), p_cash.id)

            wallet_mod._schedule_group_sync(fake_bot, fresh, tag="✏️ [SUMMA TAHRIRLANDI]", delay=0.05)
            wallet_mod._schedule_group_sync(fake_bot, fresh, tag="✏️ [SUMMA TAHRIRLANDI]", delay=0.05)
            wallet_mod._schedule_group_sync(fake_bot, fresh, tag="✏️ [SUMMA TAHRIRLANDI]", delay=0.05)
            pending = wallet_mod._PENDING_GROUP_SYNCS.get(fresh.id)
            assert pending is not None
            await pending
            assert len(edited_captions) == 1
            assert "777 000" in edited_captions[0]
        finally:
            await eng.dispose()

    asyncio.run(scenario())


def test_mobile_apk_rest_api_and_group_posting(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace
    import httpx
    from api import app as api_app_mod
    from api import auth as api_auth_mod
    from api import deps as api_deps_mod
    from config import get_settings
    from database.crud import set_group_config

    monkeypatch.setenv("BOT_TOKEN", "test-token")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("ADMIN_IDS", "111")
    get_settings.cache_clear()
    api_auth_mod.clear_auth_memory_state()
    monkeypatch.setattr(api_deps_mod, "APK_PHOTOS_DIR", tmp_path / "apk_photos")

    class FakeGroupBot:
        def __init__(self) -> None:
            self.sent_messages: list[tuple[int, str, bool]] = []
            self.edited_messages: list[tuple[int, int, str]] = []
            self.sent_documents: list[tuple[int, str, str]] = []

        async def send_photo(self, chat_id: int, photo, caption: str, **kwargs):
            self.sent_messages.append((chat_id, caption, True))
            return SimpleNamespace(
                message_id=901,
                photo=[SimpleNamespace(file_id="tg-apk-photo-901")],
            )

        async def send_message(self, chat_id: int, text: str, **kwargs):
            self.sent_messages.append((chat_id, text, False))
            return SimpleNamespace(message_id=902, photo=None)

        async def edit_message_caption(self, chat_id: int, message_id: int, caption: str, **kwargs):
            self.edited_messages.append((chat_id, message_id, caption))

        async def edit_message_text(self, chat_id: int, message_id: int, text: str, **kwargs):
            self.edited_messages.append((chat_id, message_id, text))

        async def send_document(self, chat_id: int, document, caption: str = "", **kwargs):
            fname = getattr(document, "filename", "report.xlsx")
            self.sent_documents.append((chat_id, fname, caption))
            return SimpleNamespace(message_id=903)

        async def get_me(self):
            return SimpleNamespace(username="hisobchi_test_bot")

        async def get_chat(self, chat_id: int):
            return SimpleNamespace(id=chat_id, title=f"Resolved Group {chat_id}")

    async def scenario():
        db_file = tmp_path / "test_apk_api.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_deps_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)

        fake_bot = FakeGroupBot()
        api_deps_mod.set_bot(fake_bot)
        try:
            async with maker() as db:
                await set_group_config(db, "nakladnoy", -100777888, "Test Nakladnoy Group")

            app = api_app_mod.create_api_app()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                # 1. Health check
                r_health = await client.get("/health")
                assert r_health.status_code == 200
                assert r_health.json()["status"] == "ok"

                # 2. One-time code login
                code = api_auth_mod.create_login_code(111)
                r_login = await client.post(
                    "/auth/login",
                    json={"code": code, "device_name": "Samsung S24"},
                )
                assert r_login.status_code == 200
                token = r_login.json()["access_token"]
                assert r_login.json()["role"] == "admin"

                # Reusing one-time code fails
                r_reuse = await client.post("/auth/login", json={"code": code})
                assert r_reuse.status_code == 401

                headers = {"Authorization": f"Bearer {token}"}

                # 3. Cash transaction
                r_cash = await client.post(
                    "/cash",
                    headers=headers,
                    json={"amount": 5_000_000, "source_type": "main", "note": "Seyfdan"},
                )
                assert r_cash.status_code == 200
                tx_id = r_cash.json()["id"]

                # 4. Create cash nakladnoy with photo -> posts to bound Telegram group
                r_nak1 = await client.post(
                    "/nakladnoy",
                    headers=headers,
                    data={
                        "supplier_name": "Coca Cola",
                        "amount": "1200000",
                        "payment_mode": "cash",
                        "send_to_group": "true",
                    },
                    files={"photo": ("check.jpg", b"\xff\xd8\xff\xe0fakejpeg", "image/jpeg")},
                )
                assert r_nak1.status_code == 200
                nak1 = r_nak1.json()["nakladnoy"]
                assert r_nak1.json()["group_posted"] is True
                assert nak1["display_num"] == f"#{nak1['id']} / 1"
                assert len(fake_bot.sent_messages) == 1
                assert "Coca Cola" in fake_bot.sent_messages[0][1]

                # 5. Create card & debt nakladnoys (card/debt do not reduce expected_cash)
                r_nak2 = await client.post(
                    "/nakladnoy",
                    headers=headers,
                    data={
                        "supplier_name": "Card Supplier",
                        "amount": "800000",
                        "payment_mode": "card",
                        "send_to_group": "false",
                    },
                )
                assert r_nak2.status_code == 200

                r_nak3 = await client.post(
                    "/nakladnoy",
                    headers=headers,
                    data={
                        "supplier_name": "Debt Supplier",
                        "amount": "500000",
                        "payment_mode": "debt",
                        "send_to_group": "false",
                    },
                )
                assert r_nak3.status_code == 200
                debt_id = r_nak3.json()["nakladnoy"]["id"]

                # 6. Check /status balance
                r_status = await client.get("/status", headers=headers)
                assert r_status.status_code == 200
                st = r_status.json()
                assert st["expected_cash"] == 3_800_000.0
                assert st["total_card_spent"] == 800_000.0
                assert st["total_debt_nakladnoy"] == 500_000.0
                assert len(st["nakladnoys"]) == 3

                # 7. Pay debt nakladnoy via transfer -> does not reduce cash
                r_pay = await client.post(
                    f"/nakladnoy/{debt_id}/paid",
                    headers=headers,
                    json={"payment_method": "transfer"},
                )
                assert r_pay.status_code == 200
                assert r_pay.json()["is_debt"] is False
                assert r_pay.json()["payment_method"] == "transfer"

                # 8. Excel export
                r_xlsx = await client.get("/export/session", headers=headers)
                assert r_xlsx.status_code == 200
                assert len(r_xlsx.content) > 1000

                # 8b. AI photo extraction resolves canonical supplier, rounds amount & attaches math_check
                async def fake_extract(raw, mime_type="image/jpeg", caption=None):
                    return {
                        "supplier_name": "coca cola",
                        "amount": 192_640.0,
                        "is_clear": True,
                        "notes": "",
                        "error_code": None,
                    }

                monkeypatch.setattr(api_app_mod, "extract_nakladnoy_from_image", fake_extract)
                r_ai = await client.post(
                    "/ai/extract",
                    headers=headers,
                    files={"photo": ("n.jpg", b"\xff\xd8\xff\xe0fake", "image/jpeg")},
                )
                assert r_ai.status_code == 200
                ai = r_ai.json()
                assert ai["ok"] is True
                assert ai["supplier_name"] == "Coca Cola"
                assert ai["amount"] == 192_000.0
                assert ai["original_amount"] == 192_640.0
                assert ai["math_check"]["status"] == "skipped"
                assert 1_200_000.0 in ai["recent_amounts"]

                async def fake_extract_mismatch(raw, mime_type="image/jpeg", caption=None):
                    return {
                        "supplier_name": "coca cola",
                        "amount": 192_640.0,
                        "is_clear": False,
                        "notes": "",
                        "error_code": None,
                        "math_check": {
                            "status": "mismatch",
                            "items_count": 3,
                            "written_total": 192_640.0,
                            "calculated_total": 180_640.0,
                            "difference": 12_000.0,
                            "line_errors": [
                                {
                                    "name": "Cola 1.5L",
                                    "qty": 10.0,
                                    "unit_price": 10_000.0,
                                    "expected": 100_000.0,
                                    "written": 112_000.0,
                                    "difference": 12_000.0,
                                }
                            ],
                            "warning_text": "Hisob-kitobda xatolik!",
                        },
                    }

                monkeypatch.setattr(api_app_mod, "extract_nakladnoy_from_image", fake_extract_mismatch)
                r_ai_mm = await client.post(
                    "/ai/extract",
                    headers=headers,
                    files={"photo": ("n2.jpg", b"\xff\xd8\xff\xe0fake2", "image/jpeg")},
                )
                assert r_ai_mm.status_code == 200
                mm = r_ai_mm.json()["math_check"]
                assert mm["status"] == "mismatch"
                assert mm["difference"] == 12_000.0
                assert mm["calculated_total"] == 180_640.0
                assert mm["rounded_calculated_total"] == 180_000.0
                assert len(mm["line_errors"]) == 1

                # 8c. Round amount via PATCH (sync rounding helper)
                r_edit = await client.patch(
                    f"/nakladnoy/{nak1['id']}", headers=headers, json={"amount": 1_200_640}
                )
                assert r_edit.status_code == 200
                r_round = await client.patch(
                    f"/nakladnoy/{nak1['id']}", headers=headers, json={"round_amount": True}
                )
                assert r_round.status_code == 200
                assert r_round.json()["amount"] == 1_200_000.0

                # 8d. Cross-script Cyrillic/Latin & cursive lookalike ("Иттин" / "Ittin" -> "Ummun")
                r_ummun = await client.post(
                    "/nakladnoy",
                    headers=headers,
                    data={
                        "supplier_name": "Ummun",
                        "amount": "350000",
                        "payment_mode": "card",
                        "send_to_group": "false",
                    },
                )
                assert r_ummun.status_code == 200

                async def fake_extract_cursive(raw, mime_type="image/jpeg", caption=None):
                    return {
                        "supplier_name": "Иттин",
                        "amount": 350_000.0,
                        "is_clear": True,
                        "notes": "",
                        "error_code": None,
                    }

                monkeypatch.setattr(api_app_mod, "extract_nakladnoy_from_image", fake_extract_cursive)
                r_ai_cur = await client.post(
                    "/ai/extract",
                    headers=headers,
                    files={"photo": ("ummun.jpg", b"\xff\xd8\xff\xe0fake", "image/jpeg")},
                )
                assert r_ai_cur.status_code == 200
                ai_cur = r_ai_cur.json()
                assert ai_cur["supplier_name"] == "Иттин"
                assert ai_cur["supplier_suggestion"] == "Ummun"
                assert "Ummun" in ai_cur["similar_suppliers"]

                # 8e. Attach/update photo on existing nakladnoy (Stage 3)
                r_up_photo = await client.post(
                    f"/nakladnoy/{debt_id}/photo",
                    headers=headers,
                    files={"photo": ("late_photo.jpg", b"\xff\xd8\xff\xe0fake", "image/jpeg")},
                )
                assert r_up_photo.status_code == 200
                assert r_up_photo.json()["has_photo"] is True

                # 8f. Period stats (daily vs 1-day hourly presets) & Live Sverka + Sverka Excel export (Stage 2)
                r_pstats = await client.get("/stats/period?days=7", headers=headers)
                assert r_pstats.status_code == 200
                assert r_pstats.json()["total_spent"] > 0
                assert r_pstats.json()["granularity"] == "daily"
                assert len(r_pstats.json()["daily_series"]) >= 7

                r_today = await client.get("/stats/period?preset=today", headers=headers)
                assert r_today.status_code == 200
                assert r_today.json()["granularity"] == "hourly"
                assert len(r_today.json()["daily_series"]) >= 6
                assert ":" in r_today.json()["daily_series"][0]["date"]

                r_yday = await client.get("/stats/period?preset=yesterday", headers=headers)
                assert r_yday.status_code == 200
                assert r_yday.json()["granularity"] == "hourly"
                assert len(r_yday.json()["daily_series"]) >= 6

                r_oneday = await client.get(
                    "/stats/period?date_from=2026-11-22&date_to=2026-11-22",
                    headers=headers,
                )
                assert r_oneday.status_code == 200
                assert r_oneday.json()["granularity"] == "hourly"
                assert len(r_oneday.json()["daily_series"]) >= 6

                # 8f2. Supplier configs & round-mode settings
                r_sup_save = await client.post(
                    "/settings/suppliers",
                    headers=headers,
                    json={"display_name": "Ummun", "aliases": "UMMUN,ITTIN,ИТТИН"},
                )
                assert r_sup_save.status_code == 200
                r_sup_list = await client.get("/settings/suppliers", headers=headers)
                assert r_sup_list.status_code == 200
                assert any(c["display_name"] == "Ummun" for c in r_sup_list.json()["configs"])

                # 8f3. Suppliers Directory, Supplier Profile (with date filter) & 1-tap Send Excel to Telegram
                r_dir = await client.get("/suppliers/directory", headers=headers)
                assert r_dir.status_code == 200
                dir_data = r_dir.json()
                assert dir_data["suppliers_count"] >= 3
                assert dir_data["grand_total"] > 0
                assert any(s["supplier_name"] == "Coca Cola" for s in dir_data["suppliers"])

                r_prof = await client.get(
                    "/suppliers/profile",
                    headers=headers,
                    params={"supplier": "Coca Cola"},
                )
                assert r_prof.status_code == 200
                prof = r_prof.json()
                assert prof["supplier_name"] == "Coca Cola"
                assert prof["total_count"] >= 1
                assert len(prof["items"]) >= 1

                r_prof_empty = await client.get(
                    "/suppliers/profile",
                    headers=headers,
                    params={
                        "supplier": "Coca Cola",
                        "date_from": "2020-01-01",
                        "date_to": "2020-01-31",
                    },
                )
                assert r_prof_empty.status_code == 200
                assert r_prof_empty.json()["total_count"] == 0
                assert r_prof_empty.json()["date_from"] == "2020-01-01"

                r_tg_sess = await client.post(
                    "/export/send-telegram",
                    headers=headers,
                    json={"report_type": "session"},
                )
                assert r_tg_sess.status_code == 200
                assert r_tg_sess.json()["ok"] is True

                r_tg_sverka = await client.post(
                    "/export/send-telegram",
                    headers=headers,
                    json={"report_type": "sverka"},
                )
                assert r_tg_sverka.status_code == 200
                assert r_tg_sverka.json()["ok"] is True
                assert len(fake_bot.sent_documents) == 2

                r_rm_set = await client.post(
                    "/settings/round-mode",
                    headers=headers,
                    json={"round_mode": "floor_1000"},
                )
                assert r_rm_set.status_code == 200
                r_rm_get = await client.get("/settings/round-mode", headers=headers)
                assert r_rm_get.status_code == 200
                assert r_rm_get.json()["round_mode"] == "floor_1000"

                # 8f4. Telegram Groups, Bot Prefs, RBAC Roles & Manual Backup Hub
                from bot.auth import clear_role_cache
                from bot.keyboards import more_menu_kb, settings_menu_kb

                more_cbs = [
                    b.callback_data
                    for r in more_menu_kb("admin", show_webapp=True).inline_keyboard
                    for b in r
                    if b.callback_data
                ]
                assert "more:prixod" in more_cbs
                assert "more:settings" in more_cbs
                assert "more:kassa_debt" not in more_cbs
                set_cbs = [
                    b.callback_data
                    for r in settings_menu_kb().inline_keyboard
                    for b in r
                    if b.callback_data
                ]
                assert set_cbs == [
                    "set:groups",
                    "set:prixod_history",
                    "set:suppliers",
                    "set:roles",
                    "set:backup",
                    "more:open",
                ]

                r_hub1 = await client.get("/settings/telegram-hub", headers=headers)
                assert r_hub1.status_code == 200
                hub1 = r_hub1.json()
                assert hub1["bot_username"] == "hisobchi_test_bot"
                assert len(hub1["groups"]) == 6
                assert "startgroup=bind_prixod" in hub1["groups"][1]["bind_url"]
                assert "startgroup=bind_qassob" in hub1["groups"][3]["bind_url"]
                assert "startgroup=bind_norin" in hub1["groups"][4]["bind_url"]
                assert "startgroup=bind_ombor" in hub1["groups"][5]["bind_url"]

                r_bind_kassa = await client.post(
                    "/settings/groups",
                    headers=headers,
                    json={"role": "kassa", "chat_id": -100555444},
                )
                assert r_bind_kassa.status_code == 200
                assert "Resolved Group -100555444" in r_bind_kassa.json()["title"]

                sent_before_test = len(fake_bot.sent_messages)
                r_test_kassa = await client.post(
                    "/settings/groups/kassa/test",
                    headers=headers,
                )
                assert r_test_kassa.status_code == 200
                assert len(fake_bot.sent_messages) == sent_before_test + 1
                assert fake_bot.sent_messages[-1][0] == -100555444

                r_unbind_kassa = await client.delete(
                    "/settings/groups/kassa",
                    headers=headers,
                )
                assert r_unbind_kassa.status_code == 200

                r_prefs = await client.post(
                    "/settings/bot-prefs",
                    headers=headers,
                    json={
                        "apk_post_to_group": False,
                        "auto_confirm": False,
                        "auto_report_enabled": False,
                        "auto_report_time": "22:00",
                    },
                )
                assert r_prefs.status_code == 200

                r_role_add = await client.post(
                    "/settings/roles",
                    headers=headers,
                    json={"user_id": 222001, "role": "kassir", "label": "Ali Kassir"},
                )
                assert r_role_add.status_code == 200

                r_hub2 = await client.get("/settings/telegram-hub", headers=headers)
                assert r_hub2.status_code == 200
                hub2 = r_hub2.json()
                assert hub2["prefs"]["apk_post_to_group"] is False
                assert hub2["prefs"]["auto_confirm"] is False
                assert hub2["prefs"]["auto_report_enabled"] is False
                assert hub2["prefs"]["auto_report_time"] == "22:00"
                assert any(u["user_id"] == 222001 and u["role"] == "kassir" for u in hub2["users"])

                r_role_del = await client.delete("/settings/roles/222001", headers=headers)
                assert r_role_del.status_code == 200
                clear_role_cache()

                docs_before_backup = len(fake_bot.sent_documents)
                r_bak = await client.post("/settings/backup-now", headers=headers)
                assert r_bak.status_code == 200
                assert len(fake_bot.sent_documents) == docs_before_backup + 1
                assert "hisobchi_backup_" in fake_bot.sent_documents[-1][1]

                r_sv = await client.get("/sverka", headers=headers)
                assert r_sv.status_code == 200
                assert r_sv.json()["grand_total"] > 0
                assert len(r_sv.json()["suppliers"]) >= 3

                r_sv_xlsx = await client.get("/export/sverka", headers=headers)
                assert r_sv_xlsx.status_code == 200
                assert len(r_sv_xlsx.content) > 1000

                # 8g. Nasiya ledger & Prixod ITOG endpoints (Stage 4)
                r_nas_add = await client.post(
                    "/nasiya",
                    headers=headers,
                    json={
                        "supplier_name": "Nafis",
                        "entry_type": "debt",
                        "amount": 2_500_000,
                        "note": "Un qop",
                    },
                )
                assert r_nas_add.status_code == 200
                nas_id = r_nas_add.json()["id"]

                r_nas_list = await client.get("/nasiya", headers=headers)
                assert r_nas_list.status_code == 200
                assert r_nas_list.json()["total_balance"] == 2_500_000.0
                assert len(r_nas_list.json()["balances"]) == 1

                r_nas_del = await client.delete(f"/nasiya/{nas_id}", headers=headers)
                assert r_nas_del.status_code == 200

                r_prx = await client.post(
                    "/prixod/text",
                    headers=headers,
                    json={
                        "text": "Nafis 150 000\nCoca Cola 100 000",
                        "publish_to_group": False,
                    },
                )
                assert r_prx.status_code == 200
                assert r_prx.json()["report"]["total_cost"] == 250_000.0
                assert "ITOG" in r_prx.json()["report"]["formatted_text"]

                r_prx_list = await client.get("/prixod", headers=headers)
                assert r_prx_list.status_code == 200
                assert len(r_prx_list.json()["items"]) == 1

                # 9. Close day
                r_close = await client.post(
                    "/day/close",
                    headers=headers,
                    json={"actual_counted_cash": 3_800_000},
                )
                assert r_close.status_code == 200
                closed_sid = r_close.json()["closed_session_id"]
                assert r_close.json()["difference"] == 0.0
                assert r_close.json()["next_opening_balance"] == 3_800_000.0

                # 9b. History sessions, session detail, reopen, and global search (Stage 1)
                r_hist = await client.get("/history/sessions", headers=headers)
                assert r_hist.status_code == 200
                assert len(r_hist.json()["sessions"]) >= 1

                r_hdet = await client.get(f"/history/sessions/{closed_sid}", headers=headers)
                assert r_hdet.status_code == 200
                assert r_hdet.json()["session_status"] == "closed"
                assert r_hdet.json()["nakladnoys"][0]["session_status"] == "closed"

                # Closed session nakladnoys & cash txs cannot be edited or deleted
                r_locked_patch = await client.patch(
                    f"/nakladnoy/{nak1['id']}",
                    headers=headers,
                    json={"amount": 999_000},
                )
                assert r_locked_patch.status_code == 400

                r_locked_del = await client.delete(
                    f"/nakladnoy/{nak1['id']}",
                    headers=headers,
                )
                assert r_locked_del.status_code == 400

                r_locked_cash = await client.delete(
                    f"/cash/{tx_id}",
                    headers=headers,
                )
                assert r_locked_cash.status_code == 400

                r_search = await client.get("/history/search?q=Coca", headers=headers)
                assert r_search.status_code == 200
                assert len(r_search.json()["items"]) == 1
                assert r_search.json()["items"][0]["session_status"] == "closed"

                r_reopen = await client.post(f"/history/sessions/{closed_sid}/reopen", headers=headers)
                assert r_reopen.status_code == 200
                assert r_reopen.json()["status"] == "open"

                # 10. Logout revokes token
                r_out = await client.post("/auth/logout", headers=headers)
                assert r_out.status_code == 200
                r_after = await client.get("/me", headers=headers)
                assert r_after.status_code == 401
        finally:
            api_deps_mod.set_bot(None)
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()


def test_verify_nakladnoy_math_and_json_salvage():
    import services.gemini_ai as ai_mod

    v = ai_mod.verify_nakladnoy_math

    # 1. Exact match & <=100 so'm rounding tolerance -> ok
    r_ok = v(
        written_total=100_000,
        items=[
            {"name": "Un", "qty": 5, "unit_price": 12_000, "line_total": 60_000},
            {"name": "Shakar", "qty": 2, "unit_price": 20_000, "line_total": 40_000},
        ],
        items_complete=True,
    )
    assert r_ok["status"] == "ok" and r_ok["difference"] == 0.0 and r_ok["line_errors"] == []

    r_tol = v(
        written_total=100_050,
        items=[
            {"name": "Un", "qty": 1, "unit_price": 60_000, "line_total": 60_000},
            {"name": "Yog'", "qty": 1, "unit_price": 40_000, "line_total": 40_000},
        ],
        items_complete=True,
    )
    assert r_tol["status"] == "ok"

    # 2. Overcharge (+20 000 ortiqcha) and undercharge (-20 000 kam)
    r_over = v(
        written_total=120_000,
        items=[
            {"name": "A", "qty": 2, "unit_price": 25_000, "line_total": 50_000},
            {"name": "B", "qty": 2, "unit_price": 25_000, "line_total": 50_000},
        ],
        items_complete=True,
    )
    assert r_over["status"] == "mismatch"
    assert r_over["difference"] == 20_000.0
    assert r_over["calculated_total"] == 100_000.0
    assert "ortiqcha" in r_over["warning_text"]

    r_under = v(
        written_total=80_000,
        items=[
            {"name": "A", "qty": 2, "unit_price": 25_000, "line_total": 50_000},
            {"name": "B", "qty": 2, "unit_price": 25_000, "line_total": 50_000},
        ],
        items_complete=True,
    )
    assert r_under["status"] == "mismatch"
    assert r_under["difference"] == -20_000.0
    assert "kam" in r_under["warning_text"]

    # 3. Row multiplication error (10 * 5000 = 55000) multi-row & single-row
    r_row_err = v(
        written_total=75_000,
        items=[
            {"name": "Sut", "qty": 10, "unit_price": 5_000, "line_total": 55_000},
            {"name": "Qaymoq", "qty": 2, "unit_price": 10_000, "line_total": 20_000},
        ],
        items_complete=True,
    )
    assert r_row_err["status"] == "mismatch"
    assert r_row_err["calculated_total"] == 70_000.0
    assert r_row_err["difference"] == 5_000.0
    assert len(r_row_err["line_errors"]) == 1
    assert r_row_err["line_errors"][0]["expected"] == 50_000.0

    r_single_err = v(
        written_total=55_000,
        items=[{"name": "Sut", "qty": 10, "unit_price": 5_000, "line_total": 55_000}],
        items_complete=False,
    )
    assert r_single_err["status"] == "mismatch"
    assert r_single_err["calculated_total"] == 50_000.0
    assert len(r_single_err["line_errors"]) == 1

    # 4. OCR-misread guard (sum_expected == written_total -> ok, no false alarm)
    r_misread = v(
        written_total=50_000,
        items=[{"name": "Sut", "qty": 10, "unit_price": 5_000, "line_total": 55_000}],
        items_complete=True,
    )
    assert r_misread["status"] == "ok" and r_misread["line_errors"] == []

    # 5. Shorthand thousands guard (5 * 12 = 60000 -> ok)
    r_short = v(
        written_total=60_000,
        items=[
            {"name": "Choy", "qty": 5, "unit_price": 12, "line_total": 60_000},
        ],
        items_complete=True,
    )
    assert r_short["status"] == "ok" and r_short["line_errors"] == []

    # 6. Summary row & duplicate total safeguard filtered cleanly
    r_sum_filter = v(
        written_total=100_000,
        items=[
            {"name": "Tovar 1", "qty": 2, "unit_price": 30_000, "line_total": 60_000},
            {"name": "Tovar 2", "qty": 2, "unit_price": 20_000, "line_total": 40_000},
            {"name": "Итого к оплате", "qty": None, "unit_price": None, "line_total": 100_000},
            {"name": "Hammasi", "qty": None, "unit_price": None, "line_total": 100_000},
        ],
        items_complete=True,
    )
    assert r_sum_filter["status"] == "ok" and r_sum_filter["items_count"] == 2

    # 7. 12% VAT (QQS) check
    r_vat = v(
        written_total=112_000,
        items=[
            {"name": "A", "qty": 1, "unit_price": 60_000, "line_total": 60_000},
            {"name": "B", "qty": 1, "unit_price": 40_000, "line_total": 40_000},
        ],
        items_complete=True,
    )
    assert r_vat["status"] == "vat_ok"

    # 8. Adjustments (discount/return/prior debt) -> adjusted
    r_adj = v(
        written_total=90_000,
        items=[
            {"name": "A", "qty": 1, "unit_price": 60_000, "line_total": 60_000},
            {"name": "B", "qty": 1, "unit_price": 40_000, "line_total": 40_000},
        ],
        items_complete=True,
        has_adjustments=True,
    )
    assert r_adj["status"] == "adjusted"

    # 9. Cropped/incomplete multi-row photo -> skipped (no false alarm)
    r_inc = v(
        written_total=150_000,
        items=[
            {"name": "A", "qty": 1, "unit_price": 25_000, "line_total": 25_000},
            {"name": "B", "qty": 1, "unit_price": 25_000, "line_total": 25_000},
        ],
        items_complete=False,
    )
    assert r_inc["status"] == "skipped"

    # 10. Missing written_total -> computed from complete rows
    r_comp = v(
        written_total=None,
        items=[
            {"name": "A", "qty": 2, "unit_price": 15_000, "line_total": 30_000},
            {"name": "B", "qty": 1, "unit_price": 20_000, "line_total": 20_000},
        ],
        items_complete=True,
    )
    assert r_comp["status"] == "computed" and r_comp["calculated_total"] == 50_000.0

    # 11. Truncated JSON salvage preserves core OCR fields
    trunc = (
        '{"supplier_name": "Nafis", "amount": 250000, "is_clear": true, '
        '"notes": "Mahsulotlar", "items": [{"name": "A", "qty": 1'
    )
    salv = ai_mod._extract_json_object(trunc)
    assert salv["supplier_name"] == "Nafis"
    assert salv["amount"] == 250000.0
    assert salv["is_clear"] is True
    assert salv["items_complete"] is False
    assert salv["items"] == []


def test_nakladnoy_math_mismatch_disables_autoconfirm_and_use_calc_button(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace
    from bot.handlers import wallet_nakladnoy as wallet_mod
    from bot.keyboards import nakladnoy_confirm_kb
    from config import get_settings
    from database.crud import get_nakladnoy, get_or_create_open_session, set_app_setting
    import services.gemini_ai as ai_mod

    monkeypatch.setenv("BOT_TOKEN", "test-token")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("ADMIN_IDS", "111")
    get_settings.cache_clear()

    # 1. Keyboard button verification
    kb = nakladnoy_confirm_kb(42, suggested_calc_amount=100_000)
    cbs = [b.callback_data for row in kb.inline_keyboard for b in row]
    assert "nak:use_calc:42:100000" in cbs
    assert "nak:set_calc:42:100000" in cbs

    async def fake_gemini_mismatch(parts, response_schema=None):
        return (
            {
                "supplier_name": "Nafis",
                "amount": 120_000,
                "is_clear": True,
                "notes": "Sut va non",
                "items_complete": True,
                "has_adjustments": False,
                "items": [
                    {"name": "Sut", "qty": 5, "unit_price": 12_000, "line_total": 60_000},
                    {"name": "Non", "qty": 10, "unit_price": 4_000, "line_total": 40_000},
                ],
            },
            {"promptTokenCount": 10, "candidatesTokenCount": 50, "totalTokenCount": 60},
            "gemini-flash-lite-latest",
        )

    monkeypatch.setattr(ai_mod, "_call_gemini", fake_gemini_mismatch)

    class FakeState:
        def __init__(self) -> None:
            self.cur_state = None
            self.data: dict = {}

        async def get_state(self):
            return self.cur_state

        async def clear(self) -> None:
            self.cur_state = None
            self.data.clear()

    class DummyBot:
        async def get_me(self):
            return SimpleNamespace(username="hisobchi_test_bot")

        async def send_message(self, *args, **kwargs):
            return SimpleNamespace(message_id=99)

    sent_cards: list[tuple[str, object]] = []
    edited_cards: list[tuple[str, object]] = []
    cb_alerts: list[str] = []

    async def scenario() -> None:
        # 2. extract_nakladnoy_from_image forces is_clear=False on mismatch even if Gemini returned is_clear=True
        extracted = await ai_mod.extract_nakladnoy_from_image(b"img")
        assert extracted["math_check"]["status"] == "mismatch"
        assert extracted["is_clear"] is False

        db_file = tmp_path / "math_mismatch.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        monkeypatch.setattr(wallet_mod, "async_session_maker", maker)
        try:
            await init_db(engine_override=eng, session_maker_override=maker)
            async with maker() as db:
                await set_app_setting(db, "auto_confirm", "on")
                await set_app_setting(db, "round_mode", "floor_1000")
                await get_or_create_open_session(db, report_date="2026-11-22")

            user = SimpleNamespace(id=111, full_name="Admin")
            chat = SimpleNamespace(id=111, type="private")
            dummy_bot = DummyBot()

            class FakeMsg:
                def __init__(self) -> None:
                    self.message_id = 10
                    self.chat = chat
                    self.from_user = user
                    self.text = ""
                    self.bot = dummy_bot

                async def answer(self, text: str, reply_markup=None, **kwargs) -> None:
                    sent_cards.append((text, reply_markup))

                async def edit_text(self, text: str, reply_markup=None, **kwargs) -> None:
                    edited_cards.append((text, reply_markup))

            class FakeCb:
                def __init__(self, data: str, msg: FakeMsg) -> None:
                    self.data = data
                    self.from_user = user
                    self.message = msg
                    self.bot = dummy_bot

                async def answer(self, text: str = "", **kwargs) -> None:
                    if text:
                        cb_alerts.append(text)

            state = FakeState()
            msg = FakeMsg()
            # 3. _process_ready_nakladnoy disables auto-confirm even if is_confident=True when math_check is mismatch
            await wallet_mod._process_ready_nakladnoy(
                message=msg,
                state=state,
                supplier_name="Nafis",
                raw_amount=120_000,
                photo_file_id=None,
                notes="Sut va non",
                is_confident=True,
                math_check=extracted["math_check"],
                actor_id=111,
            )
            assert len(sent_cards) == 1
            card_text, card_kb = sent_cards[0]
            assert "HISOB-KITOBDA XATOLIK" in card_text
            card_cbs = [b.callback_data for row in card_kb.inline_keyboard for b in row]
            use_cb = next(c for c in card_cbs if c.startswith("nak:use_calc:"))
            set_cb = next(c for c in card_cbs if c.startswith("nak:set_calc:"))
            payment_id = int(use_cb.split(":")[2])

            async with maker() as db:
                p_pending = await get_nakladnoy(db, payment_id)
                assert p_pending is not None
                assert p_pending.status == "pending"
                assert float(p_pending.amount) == 120_000.0

            # 4. Tap "Summani almashtirish" (nak:set_calc) updates pending amount without confirming
            await wallet_mod.cb_nakladnoy_set_calculated(FakeCb(set_cb, msg), state)
            async with maker() as db:
                p_swapped = await get_nakladnoy(db, payment_id)
                assert p_swapped.status == "pending"
                assert float(p_swapped.amount) == 100_000.0

            # 5. Reset back to 120_000 and tap "To'g'ri summa bilan tasdiqlash" (nak:use_calc)
            from database.crud import update_nakladnoy as _upd_nak
            async with maker() as db:
                await _upd_nak(db, payment_id, amount=120_000.0)
            await wallet_mod.cb_nakladnoy_use_calculated(FakeCb(use_cb, msg), state)
            async with maker() as db:
                p_done = await get_nakladnoy(db, payment_id)
                assert p_done.status == "confirmed"
                assert float(p_done.amount) == 100_000.0
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()


def test_telegram_webapp_auth_owner_only_and_static_routes(tmp_path: Path, monkeypatch):
    import hashlib
    import hmac
    import json
    import time
    from urllib.parse import urlencode

    import httpx
    import api.app as api_app_mod
    import api.auth as api_auth_mod
    from bot.auth import clear_role_cache, is_webapp_allowed, set_cached_role
    from bot.handlers.apk_link import _apk_panel_kb
    from bot.keyboards import more_menu_kb
    from config import get_settings

    bot_token = "987654:TEST_BOT_TOKEN_FOR_WEBAPP"
    monkeypatch.setenv("BOT_TOKEN", bot_token)
    monkeypatch.setenv("ADMIN_IDS", "111")
    monkeypatch.setenv("API_PUBLIC_URL", "https://hisobchi.okaposai.uz")
    get_settings.cache_clear()
    clear_role_cache()
    set_cached_role(222, "kassir")

    def build_init_data(user_id: int, auth_date: int, tamper_hash: bool = False) -> str:
        params = {
            "auth_date": str(auth_date),
            "query_id": "AAEAAAE",
            "user": json.dumps({"id": user_id, "first_name": "Admin"}, separators=(",", ":")),
        }
        dcs = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
        secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
        sig = hmac.new(secret, dcs.encode("utf-8"), hashlib.sha256).hexdigest()
        if tamper_hash:
            sig = "0" * 64
        params["hash"] = sig
        return urlencode(params)

    assert is_webapp_allowed(111) is True
    assert is_webapp_allowed(222) is False
    assert is_webapp_allowed(None) is False

    # Bot keyboards hide Mini App button unless show_webapp=True (owner-only)
    more_hidden = [b for row in more_menu_kb("admin", show_webapp=False).inline_keyboard for b in row]
    more_shown = [b for row in more_menu_kb("admin", show_webapp=True).inline_keyboard for b in row]
    assert not any(getattr(b, "web_app", None) for b in more_hidden)
    assert any(
        getattr(b, "web_app", None) and b.web_app.url == "https://hisobchi.okaposai.uz/webapp/"
        for b in more_shown
    )
    apk_hidden = [b for row in _apk_panel_kb(True, 0, True, show_webapp=False).inline_keyboard for b in row]
    apk_shown = [b for row in _apk_panel_kb(True, 0, True, show_webapp=True).inline_keyboard for b in row]
    assert not any(getattr(b, "web_app", None) for b in apk_hidden)
    assert any(getattr(b, "web_app", None) for b in apk_shown)

    async def scenario() -> None:
        db_file = tmp_path / "webapp_auth.db"
        tmp_webapp = tmp_path / "webapp"
        tmp_webapp.mkdir(parents=True, exist_ok=True)
        (tmp_webapp / "index.html").write_text(
            "<html><head>"
            '<script src="https://telegram.org/js/telegram-web-app.js"></script>'
            '<script src="flutter_bootstrap.js" async></script>'
            "</head><body>Hisobchi</body></html>",
            encoding="utf-8",
        )
        (tmp_webapp / "flutter_bootstrap.js").write_text(
            "console.log('flutter bootstrap ok');",
            encoding="utf-8",
        )
        monkeypatch.setattr(api_app_mod, "WEBAPP_DIR", tmp_webapp)
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        api_auth_mod.clear_auth_memory_state()
        try:
            await init_db(engine_override=eng, session_maker_override=maker)
            fastapi_app = api_app_mod.create_api_app()
            transport = httpx.ASGITransport(app=fastapi_app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                now_ts = int(time.time())

                # 1. Static Flutter Web assets served + /webapp redirects cleanly
                r_redir = await client.get("/webapp", follow_redirects=False)
                assert r_redir.status_code == 302
                assert r_redir.headers["location"] == "/webapp/"

                r_html = await client.get("/webapp/")
                assert r_html.status_code == 200 and "text/html" in r_html.headers["content-type"]
                assert "telegram-web-app.js" in r_html.text
                assert "flutter_bootstrap.js" in r_html.text

                r_boot = await client.get("/webapp/flutter_bootstrap.js")
                assert r_boot.status_code == 200 and "javascript" in r_boot.headers["content-type"]

                r_trav = await client.get("/webapp/%2e%2e/config.py")
                assert r_trav.status_code == 404

                # 2. Tampered hash & expired auth_date -> 401
                r_bad = await client.post(
                    "/auth/telegram-webapp",
                    json={"init_data": build_init_data(111, now_ts, tamper_hash=True)},
                )
                assert r_bad.status_code == 401
                r_old = await client.post(
                    "/auth/telegram-webapp",
                    json={"init_data": build_init_data(111, now_ts - 200_000)},
                )
                assert r_old.status_code == 401

                # 3. Valid HMAC for non-owner kassir (222) -> 403
                r_non_owner = await client.post(
                    "/auth/telegram-webapp",
                    json={"init_data": build_init_data(222, now_ts)},
                )
                assert r_non_owner.status_code == 403

                # 4. Owner (111) logs in -> 200, token works on /status & /me
                r_ok1 = await client.post(
                    "/auth/telegram-webapp",
                    json={"init_data": build_init_data(111, now_ts)},
                )
                assert r_ok1.status_code == 200
                tok1 = r_ok1.json()["access_token"]
                assert r_ok1.json()["is_admin"] is True

                r_st = await client.get("/status", headers={"Authorization": f"Bearer {tok1}"})
                assert r_st.status_code == 200

                # 5. Re-opening Mini App revokes prior Mini App token (keeps only 1 active)
                r_ok2 = await client.post(
                    "/auth/telegram-webapp",
                    json={"init_data": build_init_data(111, now_ts)},
                )
                assert r_ok2.status_code == 200
                tok2 = r_ok2.json()["access_token"]
                assert tok2 != tok1

                async with maker() as db:
                    toks = await api_auth_mod.list_active_tokens(db, user_id=111)
                    assert len(toks) == 1
        finally:
            clear_role_cache()
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        clear_role_cache()
        get_settings.cache_clear()


def test_telegram_apk_login_deeplink_and_health_bot_username(tmp_path: Path, monkeypatch):
    import re
    from types import SimpleNamespace

    import httpx
    from aiogram.filters import CommandObject
    import api.app as api_app_mod
    import api.auth as api_auth_mod
    import bot.handlers.apk_link as apk_link_mod
    from bot.auth import clear_role_cache
    from bot.handlers.navigation import nav_start
    from config import get_settings

    monkeypatch.setenv("BOT_TOKEN", "987654:TEST_BOT_TOKEN_DEEPLINK")
    monkeypatch.setenv("ADMIN_IDS", "111")
    monkeypatch.setenv("API_PUBLIC_URL", "https://hisobchi.okaposai.uz")
    get_settings.cache_clear()
    clear_role_cache()

    class FakeBot:
        async def get_me(self):
            return SimpleNamespace(username="test_hisobchi_bot")

    class FakeState:
        def __init__(self) -> None:
            self.cleared = 0

        async def clear(self) -> None:
            self.cleared += 1

    class FakeMsg:
        def __init__(self, uid: int) -> None:
            self.from_user = SimpleNamespace(id=uid)
            self.bot = None
            self.replies: list[tuple[str, object]] = []

        async def answer(self, text: str, parse_mode: str = "", reply_markup=None):
            self.replies.append((text, reply_markup))

    async def scenario() -> None:
        db_file = tmp_path / "deeplink_login.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        monkeypatch.setattr(apk_link_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        api_auth_mod.clear_auth_memory_state()
        try:
            await init_db(engine_override=eng, session_maker_override=maker)

            # 1. /health returns fallback bot_username when bot isn't initialized yet
            monkeypatch.setattr(api_app_mod, "get_bot", lambda: None)
            app_no_bot = api_app_mod.create_api_app()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_no_bot), base_url="http://test"
            ) as client:
                r0 = await client.get("/health")
                assert r0.status_code == 200
                assert r0.json()["bot_username"] == "hisobchi_my_own_bot"

            # 2. /health exposes live bot_username from bot.get_me()
            monkeypatch.setattr(api_app_mod, "get_bot", lambda: FakeBot())
            app_with_bot = api_app_mod.create_api_app()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_with_bot), base_url="http://test"
            ) as client:
                r1 = await client.get("/health")
                assert r1.status_code == 200
                assert r1.json()["bot_username"] == "test_hisobchi_bot"

            # 3. /start apk_login for authorized owner emits 8-digit code + inline keyboard
            state = FakeState()
            auth_msg = FakeMsg(111)
            await nav_start(
                auth_msg,
                state,
                command=CommandObject(prefix="/", command="start", args="apk_login"),
            )
            assert state.cleared == 1
            assert len(auth_msg.replies) == 1
            reply_text, reply_kb = auth_msg.replies[0]
            assert re.search(r"<code>\d{8}</code>", reply_text)
            assert reply_kb is not None

            # 4. Unauthorized user tapping /start apk_login gets denied without code
            unauth_msg = FakeMsg(999)
            await nav_start(
                unauth_msg,
                state,
                command=CommandObject(prefix="/", command="start", args="apk_login"),
            )
            assert len(unauth_msg.replies) == 1
            assert "huquqi yo'q" in unauth_msg.replies[0][0]
            assert not re.search(r"<code>\d{8}</code>", unauth_msg.replies[0][0])
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        clear_role_cache()
        get_settings.cache_clear()


def test_voice_command_anomaly_check_and_supplier_sverka_pdf(tmp_path: Path, monkeypatch):
    import httpx
    import api.app as api_app_mod
    import api.auth as api_auth_mod
    from bot.auth import clear_role_cache
    from config import get_settings

    monkeypatch.setenv("BOT_TOKEN", "987654:TEST_BOT_TOKEN_VOICE_PDF")
    monkeypatch.setenv("ADMIN_IDS", "111")
    monkeypatch.setenv("API_PUBLIC_URL", "https://hisobchi.okaposai.uz")
    get_settings.cache_clear()
    clear_role_cache()

    # 1. Supplier spike anomaly detector
    assert api_app_mod._compute_supplier_anomaly(420_000, [380_000, 400_000]) is None
    warn = api_app_mod._compute_supplier_anomaly(1_200_000, [380_000, 420_000])
    assert warn is not None and "+200%" in warn

    async def scenario() -> None:
        db_file = tmp_path / "voice_pdf.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_app_mod, "get_bot", lambda: None)
        api_auth_mod.clear_auth_memory_state()
        try:
            await init_db(engine_override=eng, session_maker_override=maker)
            async with maker() as db:
                raw_token, _ = await api_auth_mod.issue_api_token(
                    db, user_id=111, device_name="Pytest APK"
                )
            headers = {"Authorization": f"Bearer {raw_token}"}

            app = api_app_mod.create_api_app()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                # 2. Voice/text command parsing endpoint (zero-token deterministic text)
                r_cash = await client.post(
                    "/ai/voice",
                    data={"text": "Kassaga 2 million oldim"},
                    headers=headers,
                )
                assert r_cash.status_code == 200
                j_cash = r_cash.json()
                assert j_cash["ok"] is True
                assert j_cash["intent"] == "cash_in"
                assert j_cash["amount"] == 2_000_000.0

                r_sup = await client.post(
                    "/ai/voice",
                    data={"text": "Coca Cola ga 450 ming berdim"},
                    headers=headers,
                )
                assert r_sup.status_code == 200
                j_sup = r_sup.json()
                assert j_sup["ok"] is True
                assert j_sup["intent"] == "pay_supplier"
                assert j_sup["amount"] == 450_000.0
                assert "coca" in (j_sup["supplier_name"] or "").lower()

                # Create a nakladnoy and verify 1-page PDF Akt-Sverka export
                r_nak = await client.post(
                    "/nakladnoy",
                    data={
                        "supplier_name": "Coca Cola",
                        "amount": "450000",
                        "payment_mode": "debt",
                        "send_to_group": "false",
                    },
                    headers=headers,
                )
                assert r_nak.status_code == 200

                r_pdf = await client.get(
                    "/suppliers/sverka-pdf",
                    params={"supplier": "Coca Cola"},
                    headers=headers,
                )
                assert r_pdf.status_code == 200
                assert r_pdf.headers["content-type"].startswith("application/pdf")
                assert r_pdf.content.startswith(b"%PDF-")
                assert len(r_pdf.content) > 1000
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        clear_role_cache()
        get_settings.cache_clear()


def test_multi_smena_timestamps_24h_date_filter_partial_debt_and_undo(
    tmp_path: Path, monkeypatch
):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    import httpx
    import api.app as api_app_mod
    import api.auth as api_auth_mod
    from bot.auth import clear_role_cache
    from config import get_settings
    from database.models import DailyCashSession, NakladnoyPayment

    monkeypatch.setenv("BOT_TOKEN", "987654:TEST_BOT_SMENA_PARTIAL")
    monkeypatch.setenv("ADMIN_IDS", "111")
    monkeypatch.setenv("API_PUBLIC_URL", "https://hisobchi.okaposai.uz")
    get_settings.cache_clear()
    clear_role_cache()
    tz = ZoneInfo("Asia/Tashkent")

    async def scenario() -> None:
        db_file = tmp_path / "multi_smena_partial.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_app_mod, "get_bot", lambda: None)
        api_auth_mod.clear_auth_memory_state()
        try:
            await init_db(engine_override=eng, session_maker_override=maker)
            async with maker() as db:
                raw_token, _ = await api_auth_mod.issue_api_token(
                    db, user_id=111, device_name="Pytest Smena APK"
                )
            headers = {"Authorization": f"Bearer {raw_token}"}
            app = api_app_mod.create_api_app()

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                # 1. Smena #1: owner cash + kassa borrow, then close at evening -> opens Smena #2 same day
                r_c1 = await client.post(
                    "/cash",
                    json={"amount": 2_000_000, "source_type": "main", "note": "Egadan"},
                    headers=headers,
                )
                assert r_c1.status_code == 200
                r_kd = await client.post(
                    "/cash",
                    json={"amount": 500_000, "source_type": "kassa_debt", "note": "Vaqtincha"},
                    headers=headers,
                )
                assert r_kd.status_code == 200

                r_close = await client.post(
                    "/day/close",
                    json={"actual_counted_cash": 2_500_000},
                    headers=headers,
                )
                assert r_close.status_code == 200

                # Smena #2 same day: debt nakladnoy 1,000,000 -> partial pay 600,000 cash
                r_debt = await client.post(
                    "/nakladnoy",
                    data={
                        "supplier_name": "Pepsi Bottlers",
                        "amount": "1000000",
                        "payment_mode": "debt",
                        "send_to_group": "false",
                    },
                    headers=headers,
                )
                assert r_debt.status_code == 200
                debt_id = r_debt.json()["nakladnoy"]["id"]

                r_hist = await client.get("/history/sessions", headers=headers)
                assert r_hist.status_code == 200
                sess_items = r_hist.json()["sessions"]
                assert len(sess_items) >= 2
                assert sess_items[0]["shift_total"] == 2
                assert sess_items[0]["shift_seq"] == 2
                assert sess_items[0]["created_at"] != ""
                assert sess_items[1]["closed_at"] != ""

                # Partial pay 600,000 -> 400,000 remains in debt, 600,000 deducted from cash
                r_part = await client.post(
                    f"/nakladnoy/{debt_id}/paid",
                    json={"payment_method": "cash", "amount": 600_000},
                    headers=headers,
                )
                assert r_part.status_code == 200
                assert r_part.json()["is_debt"] is True
                assert r_part.json()["amount"] == 400_000.0

                r_st = await client.get("/status", headers=headers)
                st_json = r_st.json()
                assert st_json["opened_at"] != ""
                assert st_json["total_nakladnoy_spent"] == 600_000.0
                assert st_json["expected_cash"] == 1_900_000.0
                assert st_json["all_unpaid_debt_total"] == 400_000.0

                r_prof = await client.get(
                    "/suppliers/profile",
                    params={"supplier": "Pepsi Bottlers"},
                    headers=headers,
                )
                prof = r_prof.json()
                assert prof["total_amount"] == 1_000_000.0
                assert prof["cash_amount"] == 600_000.0
                assert prof["unpaid_debt_amount"] == 400_000.0

                # Kassa debt history + Undo cash delete
                r_kh = await client.get("/kassa-debt/history", headers=headers)
                assert r_kh.status_code == 200
                assert r_kh.json()["outstanding"] == 500_000.0
                assert len(r_kh.json()["items"]) == 1

                r_c2 = await client.post(
                    "/cash",
                    json={"amount": 100_000, "source_type": "main", "note": "Test undo"},
                    headers=headers,
                )
                tx2_id = r_c2.json()["id"]
                assert (await client.delete(f"/cash/{tx2_id}", headers=headers)).status_code == 200
                assert (await client.get("/status", headers=headers)).json()["expected_cash"] == 1_900_000.0
                assert (await client.post(f"/cash/{tx2_id}/restore", headers=headers)).status_code == 200
                assert (await client.get("/status", headers=headers)).json()["expected_cash"] == 2_000_000.0

                # 2. 24-hour (1-sutka) cross-midnight session: opened 2026-10-10 09:00, closed 2026-10-11 13:00
                async with maker() as db:
                    s24 = DailyCashSession(
                        report_date="2026-10-10",
                        status="closed",
                        opening_balance=0.0,
                        expected_cash=0.0,
                        created_at=datetime(2026, 10, 10, 9, 0, tzinfo=tz),
                        closed_at=datetime(2026, 10, 11, 13, 0, tzinfo=tz),
                    )
                    db.add(s24)
                    await db.flush()
                    db.add_all(
                        [
                            NakladnoyPayment(
                                session_id=s24.id,
                                supplier_name="Sutka Sup",
                                amount=300_000.0,
                                status="confirmed",
                                is_debt=False,
                                payment_method="cash",
                                created_at=datetime(2026, 10, 10, 14, 0, tzinfo=tz),
                                paid_at=datetime(2026, 10, 10, 14, 0, tzinfo=tz),
                            ),
                            NakladnoyPayment(
                                session_id=s24.id,
                                supplier_name="Sutka Sup",
                                amount=700_000.0,
                                status="confirmed",
                                is_debt=False,
                                payment_method="cash",
                                created_at=datetime(2026, 10, 11, 11, 30, tzinfo=tz),
                                paid_at=datetime(2026, 10, 11, 11, 30, tzinfo=tz),
                            ),
                        ]
                    )
                    await db.commit()

                r_day2 = await client.get(
                    "/stats/period",
                    params={"date_from": "2026-10-11", "date_to": "2026-10-11"},
                    headers=headers,
                )
                assert r_day2.status_code == 200
                assert r_day2.json()["total_spent"] == 700_000.0

                r_sup_day2 = await client.get(
                    "/suppliers/profile",
                    params={
                        "supplier": "Sutka Sup",
                        "date_from": "2026-10-11",
                        "date_to": "2026-10-11",
                    },
                    headers=headers,
                )
                assert r_sup_day2.status_code == 200
                assert r_sup_day2.json()["total_amount"] == 700_000.0
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        clear_role_cache()
        get_settings.cache_clear()


def test_sync_revision_tracker_and_endpoint(tmp_path: Path, monkeypatch):
    import httpx
    import api.app as api_app_mod
    import api.auth as api_auth_mod
    from bot.auth import clear_role_cache
    from config import get_settings
    from database.models import ApiToken
    from database.sync_state import get_sync_snapshot

    monkeypatch.setenv("BOT_TOKEN", "987654:TEST_BOT_SYNC")
    monkeypatch.setenv("ADMIN_IDS", "111")
    get_settings.cache_clear()
    clear_role_cache()

    async def scenario() -> None:
        db_file = tmp_path / "sync_rev.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_app_mod, "get_bot", lambda: None)
        api_auth_mod.clear_auth_memory_state()
        try:
            await init_db(engine_override=eng, session_maker_override=maker)
            async with maker() as db:
                raw_token, _ = await api_auth_mod.issue_api_token(
                    db, user_id=111, device_name="Pytest Sync APK"
                )
            headers = {"Authorization": f"Bearer {raw_token}"}
            app = api_app_mod.create_api_app()

            snap0 = get_sync_snapshot()
            # Auth-only token touch (noise table) must NOT bump revision
            async with maker() as db:
                tok = await db.get(ApiToken, 1)
                assert tok is not None
                tok.device_name = "Pytest Sync APK Renamed"
                await db.commit()
            assert get_sync_snapshot()["rev"] == snap0["rev"]

            # Rolled-back business write must NOT bump revision
            from database.models import DailyCashSession

            async with maker() as db:
                db.add(
                    DailyCashSession(
                        report_date="2026-11-24",
                        status="open",
                        opening_balance=0.0,
                        expected_cash=0.0,
                    )
                )
                await db.flush()
                await db.rollback()
            assert get_sync_snapshot()["rev"] == snap0["rev"]

            # Committed business write MUST bump revision
            async with maker() as db:
                sess = await get_or_create_open_session(db, report_date="2026-11-25")
                await add_cash_transaction(db, 500_000, source_type="main", session_id=sess.id)
            snap1 = get_sync_snapshot()
            assert snap1["seq"] > snap0["seq"]
            assert snap1["rev"] != snap0["rev"]

            # Pending nakladnoy creation MUST bump revision again
            async with maker() as db:
                await create_pending_nakladnoy(
                    db, "Sync Test Supplier", 250_000, session_id=sess.id
                )
            snap2 = get_sync_snapshot()
            assert snap2["seq"] > snap1["seq"]
            assert "nakladnoy_payments" in snap2["last_event"]

            # /sync/version endpoint requires auth and returns no-cache JSON
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                r_unauth = await client.get("/sync/version")
                assert r_unauth.status_code == 401

                r_ver = await client.get("/sync/version", headers=headers)
                assert r_ver.status_code == 200
                assert "no-cache" in r_ver.headers.get("cache-control", "").lower()
                body = r_ver.json()
                assert body["rev"] == snap2["rev"]
                assert body["seq"] == snap2["seq"]
                assert "apk_version" in body
                assert "apk_build" in body
                assert "web_version" in body

                # API write updates rev even further via the same endpoint
                r_cash = await client.post(
                    "/cash",
                    json={"amount": 100_000, "source_type": "main", "note": "Sync api"},
                    headers=headers,
                )
                assert r_cash.status_code == 200
                r_ver2 = await client.get("/sync/version", headers=headers)
                assert r_ver2.status_code == 200
                assert r_ver2.json()["seq"] > body["seq"]
                assert r_ver2.json()["rev"] != body["rev"]
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        clear_role_cache()
        get_settings.cache_clear()



def test_cash_expense_deducts_expected_cash_and_parses_deterministic(
    tmp_path: Path, monkeypatch
):
    import io
    import httpx
    from openpyxl import load_workbook
    import api.app as api_app_mod
    import api.auth as api_auth_mod
    from bot.auth import clear_role_cache
    from config import get_settings
    from services.gemini_ai import parse_text_deterministic

    det = parse_text_deterministic("Yo'lkiraga 35 000 xarajat")
    assert det["intent"] == "expense"
    assert det["amount"] == 35_000.0

    monkeypatch.setenv("BOT_TOKEN", "987654:TEST_BOT_EXPENSE")
    monkeypatch.setenv("ADMIN_IDS", "111")
    get_settings.cache_clear()
    clear_role_cache()

    async def scenario() -> None:
        db_file = tmp_path / "expense_test.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_app_mod, "get_bot", lambda: None)
        api_auth_mod.clear_auth_memory_state()
        try:
            await init_db(engine_override=eng, session_maker_override=maker)
            async with maker() as db:
                raw_token, _ = await api_auth_mod.issue_api_token(
                    db, user_id=111, device_name="Pytest Expense APK"
                )
            headers = {"Authorization": f"Bearer {raw_token}"}
            app = api_app_mod.create_api_app()

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                r_in = await client.post(
                    "/cash",
                    json={"amount": 1_000_000, "source_type": "main", "note": "Kassaga pul"},
                    headers=headers,
                )
                assert r_in.status_code == 200

                r_exp = await client.post(
                    "/cash",
                    json={"amount": 75_000, "source_type": "expense", "note": "Yo'lkira va tushlik"},
                    headers=headers,
                )
                assert r_exp.status_code == 200
                assert r_exp.json()["source_type"] == "expense"

                st = (await client.get("/status", headers=headers)).json()
                assert st["main_cash_in"] == 1_000_000.0
                assert st["expense_today"] == 75_000.0
                assert st["expected_cash"] == 925_000.0

                s_exp = (await client.get("/history/search", params={"q": "xarajat"}, headers=headers)).json()
                assert len(s_exp["cash_items"]) == 1
                assert s_exp["cash_items"][0]["source_type"] == "expense"

                s_main = (await client.get("/history/search", params={"q": "pul oldim"}, headers=headers)).json()
                assert len(s_main["cash_items"]) == 1
                assert s_main["cash_items"][0]["source_type"] == "main"

            async with maker() as db:
                summary = await compute_session_summary(db)
                wb = load_workbook(io.BytesIO(build_session_excel(summary)))
                labels_col = [
                    wb["Xulosa"].cell(r, 1).value for r in range(1, wb["Xulosa"].max_row + 1)
                ]
                assert "Pul oldim (kirim)" in labels_col
                assert "Boshqa xarajatlar (bugun)" in labels_col
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        clear_role_cache()
        get_settings.cache_clear()


def test_interim_and_closing_cash_reconciliation_api_and_sync(
    tmp_path: Path, monkeypatch
):
    import httpx
    import api.app as api_app_mod
    import api.auth as api_auth_mod
    from bot.auth import clear_role_cache
    from config import get_settings
    from database.sync_state import get_sync_snapshot

    monkeypatch.setenv("BOT_TOKEN", "987654:TEST_BOT_SVERKA")
    monkeypatch.setenv("ADMIN_IDS", "111")
    get_settings.cache_clear()
    clear_role_cache()

    async def scenario() -> None:
        db_file = tmp_path / "reconcile_test.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_app_mod, "get_bot", lambda: None)
        api_auth_mod.clear_auth_memory_state()
        try:
            await init_db(engine_override=eng, session_maker_override=maker)
            async with maker() as db:
                raw_token, _ = await api_auth_mod.issue_api_token(
                    db, user_id=111, device_name="Pytest Sverka APK"
                )
            headers = {"Authorization": f"Bearer {raw_token}"}
            app = api_app_mod.create_api_app()

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                # 1. Seed cash + nakladnoy so expected_cash = 700,000
                r_in = await client.post(
                    "/cash",
                    json={"amount": 1_000_000, "source_type": "main", "note": "Kirim"},
                    headers=headers,
                )
                assert r_in.status_code == 200
                r_nak = await client.post(
                    "/nakladnoy",
                    data={
                        "supplier_name": "Coca Cola",
                        "amount": "300000",
                        "payment_mode": "cash",
                        "send_to_group": "false",
                    },
                    headers=headers,
                )
                assert r_nak.status_code == 200

                snap_before = get_sync_snapshot()["seq"]

                # 2. Save interim (vaqtinchalik) sverka — MUST NOT alter expected_cash or close session
                r_interim = await client.post(
                    "/cash/reconciliations",
                    json={"counted_cash": 680_000, "note": "Tushlik sverkasi"},
                    headers=headers,
                )
                assert r_interim.status_code == 200
                interim = r_interim.json()
                assert interim["kind"] == "interim"
                assert interim["expected_cash"] == 700_000.0
                assert interim["counted_cash"] == 680_000.0
                assert interim["difference"] == -20_000.0
                assert interim["note"] == "Tushlik sverkasi"
                assert len(interim["time_hm"]) == 5

                assert get_sync_snapshot()["seq"] > snap_before

                st = (await client.get("/status", headers=headers)).json()
                assert st["expected_cash"] == 700_000.0
                assert st["session_status"] == "open"

                # 3. Close day -> saves main closing sverka automatically alongside interim
                r_close = await client.post(
                    "/day/close",
                    json={"actual_counted_cash": 705_000, "note": "Kechki yopish"},
                    headers=headers,
                )
                assert r_close.status_code == 200
                assert r_close.json()["difference"] == 5_000.0

                r_all = await client.get("/cash/reconciliations", headers=headers)
                assert r_all.status_code == 200
                items = r_all.json()["items"]
                assert len(items) == 2
                kinds = {i["kind"] for i in items}
                assert kinds == {"interim", "closing"}

                closing_item = (
                    await client.get(
                        "/cash/reconciliations", params={"kind": "closing"}, headers=headers
                    )
                ).json()["items"]
                assert len(closing_item) == 1
                assert closing_item[0]["counted_cash"] == 705_000.0
                assert closing_item[0]["difference"] == 5_000.0
                assert closing_item[0]["note"] == "Kechki yopish"

                interim_only = (
                    await client.get(
                        "/cash/reconciliations", params={"kind": "interim"}, headers=headers
                    )
                ).json()["items"]
                assert len(interim_only) == 1
                assert interim_only[0]["id"] == interim["id"]

                # 4. Closing sverka is protected against delete; interim can be deleted cleanly
                r_del_close = await client.delete(
                    f"/cash/reconciliations/{closing_item[0]['id']}", headers=headers
                )
                assert r_del_close.status_code == 400

                r_del_int = await client.delete(
                    f"/cash/reconciliations/{interim['id']}", headers=headers
                )
                assert r_del_int.status_code == 200

                remaining = (await client.get("/cash/reconciliations", headers=headers)).json()["items"]
                assert len(remaining) == 1
                assert remaining[0]["kind"] == "closing"
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        clear_role_cache()
        get_settings.cache_clear()


def test_cash_reconciliations_in_session_and_range_excel_and_bot(
    tmp_path: Path, monkeypatch
):
    import io
    from types import SimpleNamespace
    from openpyxl import load_workbook
    from bot.auth import clear_role_cache
    from bot.handlers import wallet_nakladnoy as wallet_mod
    from bot.keyboards import close_day_confirm_kb, more_menu_kb
    from config import get_settings
    from database.crud import create_cash_reconciliation, get_range_report_data
    from services.excel_export import build_range_excel, build_session_excel

    monkeypatch.setenv("BOT_TOKEN", "987654:TEST_BOT_SVERKA_2")
    monkeypatch.setenv("ADMIN_IDS", "111")
    get_settings.cache_clear()
    clear_role_cache()

    # Check inline keyboards expose interim sverka actions
    confirm_cbs = [
        b.callback_data
        for row in close_day_confirm_kb(5, 700_000).inline_keyboard
        for b in row
    ]
    assert "close_day:confirm:5:700000" in confirm_cbs
    assert "close_day:interim:5:700000" in confirm_cbs
    more_cbs = [b.callback_data for row in more_menu_kb("admin").inline_keyboard for b in row]
    assert "more:kassa_sverka" in more_cbs

    async def scenario() -> None:
        db_file = tmp_path / "excel_bot_sverka.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        monkeypatch.setattr(wallet_mod, "async_session_maker", maker)
        try:
            await init_db(engine_override=eng, session_maker_override=maker)
            async with maker() as db:
                sess = await get_or_create_open_session(db, report_date="2026-11-26")
                await add_cash_transaction(db, 1_000_000, source_type="main", session_id=sess.id)

            # 1. Telegram cb_close_day_interim saves interim without closing session
            edited_msgs: list[str] = []
            answered: list[str] = []
            user = SimpleNamespace(id=111, full_name="Admin")
            chat = SimpleNamespace(id=111, type="private")

            class FakeMsg:
                def __init__(self) -> None:
                    self.chat = chat
                    self.from_user = user

                async def edit_text(self, text: str, **kwargs) -> None:
                    edited_msgs.append(text)

                async def answer(self, text: str, **kwargs) -> None:
                    edited_msgs.append(text)

            class FakeCb:
                def __init__(self, data: str) -> None:
                    self.data = data
                    self.from_user = user
                    self.message = FakeMsg()

                async def answer(self, text: str = "", **kwargs) -> None:
                    answered.append(text)

            await wallet_mod.cb_close_day_interim(FakeCb(f"close_day:interim:{sess.id}:980000"))
            assert any("ORALIQ SVERKA SAQLANDI" in m for m in edited_msgs)
            assert any("Oraliq sverka saqlandi" in a for a in answered)

            async with maker() as db:
                summary_open = await compute_session_summary(db, sess.id)
                assert summary_open.session.status == "open"
                assert summary_open.expected_cash == 1_000_000.0
                assert len(summary_open.reconciliations) == 1
                assert summary_open.reconciliations[0].kind == "interim"
                assert summary_open.reconciliations[0].difference == -20_000.0

                # Close day -> persists closing reconciliation too
                closed_sum = await close_cash_session(
                    db, sess.id, 1_005_000.0, note="Kechki", user_id=111
                )
                assert len(closed_sum.reconciliations) == 2

                # 2. Session Excel contains Kassa sverkalari sheet + Xulosa count
                wb_sess = load_workbook(io.BytesIO(build_session_excel(closed_sum)))
                assert "Kassa sverkalari" in wb_sess.sheetnames
                ws_rec = wb_sess["Kassa sverkalari"]
                assert ws_rec.cell(4, 2).value == "Oraliq (vaqtinchalik)"
                assert ws_rec.cell(4, 6).value == -20_000
                assert ws_rec.cell(5, 2).value == "Asosiy (kun yopish)"
                assert ws_rec.cell(5, 6).value == 5_000
                xulosa_vals = [
                    wb_sess["Xulosa"].cell(r, 1).value
                    for r in range(1, wb_sess["Xulosa"].max_row + 1)
                ]
                assert "Saqlangan kassa sverkalari" in xulosa_vals

                # 3. Range Excel contains Kassa sverkalari sheet with Date column
                range_data = await get_range_report_data(db, "2026-11-26", "2026-11-26")
                assert len(range_data["reconciliations"]) == 2
                wb_rng = load_workbook(
                    io.BytesIO(build_range_excel("2026-11-26", "2026-11-26", range_data))
                )
                assert "Kassa sverkalari" in wb_rng.sheetnames
                ws_rng_rec = wb_rng["Kassa sverkalari"]
                assert ws_rng_rec.cell(4, 2).value == "2026-11-26"
                assert ws_rng_rec.cell(4, 4).value == "Oraliq (vaqtinchalik)"
                assert ws_rng_rec.cell(5, 4).value == "Asosiy (kun yopish)"

            # 4. /kassa_sverka command renders both saved sverkas
            edited_msgs.clear()
            await wallet_mod.cmd_kassa_sverka(FakeMsg())
            assert any("KASSA SVERKALARI" in m and "Oraliq" in m and "Asosiy" in m for m in edited_msgs)
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        clear_role_cache()
        get_settings.cache_clear()


def test_api_security_hardening_headers_query_token_and_rate_limits(tmp_path: Path, monkeypatch):
    import httpx
    from api import app as api_app_mod
    from api import auth as api_auth_mod
    from api import deps as api_deps_mod
    from bot.auth import clear_role_cache
    from config import get_settings

    monkeypatch.setenv("BOT_TOKEN", "test-token")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("ADMIN_IDS", "111")
    get_settings.cache_clear()
    api_auth_mod.clear_auth_memory_state()

    async def scenario() -> None:
        db_file = tmp_path / "test_security.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_deps_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)
        try:
            app = api_app_mod.create_api_app()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                # 1. OpenAPI schema & Swagger disabled + security headers present
                r_openapi = await client.get("/openapi.json")
                assert r_openapi.status_code == 404
                assert r_openapi.headers.get("x-content-type-options") == "nosniff"
                assert r_openapi.headers.get("x-frame-options") == "DENY"
                assert "max-age=31536000" in (r_openapi.headers.get("strict-transport-security") or "")

                # 2. Issue valid token
                code = api_auth_mod.create_login_code(111)
                r_login = await client.post("/auth/login", json={"code": code, "device_name": "SecTest"})
                assert r_login.status_code == 200
                token = r_login.json()["access_token"]

                # 3. Query ?token= rejected on JSON endpoints, allowed on /export/
                r_bad_query = await client.get(f"/status?token={token}")
                assert r_bad_query.status_code == 401

                r_good_header = await client.get("/status", headers={"Authorization": f"Bearer {token}"})
                assert r_good_header.status_code == 200

                r_export_query = await client.get(f"/export/session?token={token}")
                assert r_export_query.status_code == 200

                # 4. Global brute-force circuit breaker blocks distributed guessing after 30 failures
                for i in range(30):
                    r_fail = await client.post(
                        "/auth/login",
                        headers={"X-Real-IP": f"10.0.0.{i + 1}"},
                        json={"code": "00000000"},
                    )
                    assert r_fail.status_code == 401
                r_locked = await client.post(
                    "/auth/login",
                    headers={"X-Real-IP": "10.0.1.99"},
                    json={"code": "00000000"},
                )
                assert r_locked.status_code == 429
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        api_auth_mod.clear_auth_memory_state()
        clear_role_cache()
        get_settings.cache_clear()


def test_idempotent_requests_and_group_post_dedup(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace
    import httpx
    from api import app as api_app_mod
    from api import auth as api_auth_mod
    from api import deps as api_deps_mod
    from bot.auth import clear_role_cache
    from config import get_settings
    from database.crud import get_or_create_open_session, set_group_config

    monkeypatch.setenv("BOT_TOKEN", "test-token")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("ADMIN_IDS", "111")
    get_settings.cache_clear()
    api_auth_mod.clear_auth_memory_state()
    monkeypatch.setattr(api_deps_mod, "APK_PHOTOS_DIR", tmp_path / "apk_photos")

    class SlowDedupBot:
        def __init__(self) -> None:
            self.sent_count = 0
            self.edit_count = 0

        async def send_message(self, chat_id: int, text: str, **kwargs):
            await asyncio.sleep(0.05)
            self.sent_count += 1
            return SimpleNamespace(message_id=500 + self.sent_count, photo=None)

        async def edit_message_text(self, chat_id: int, message_id: int, text: str, **kwargs):
            self.edit_count += 1

    async def scenario() -> None:
        db_file = tmp_path / "test_idem.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_deps_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)

        fake_bot = SlowDedupBot()
        api_deps_mod.set_bot(fake_bot)
        try:
            async with maker() as db:
                await set_group_config(db, "nakladnoy", -100999111, "Dedup Group")
                await get_or_create_open_session(db, report_date="2026-11-26")

            app = api_app_mod.create_api_app()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                code = api_auth_mod.create_login_code(111)
                r_login = await client.post("/auth/login", json={"code": code, "device_name": "DedupDev"})
                token = r_login.json()["access_token"]
                headers = {"Authorization": f"Bearer {token}"}

                # 1. Concurrent + sequential POST /nakladnoy with same X-Idempotency-Key -> 1 row, 1 Telegram message
                idem_headers = {**headers, "X-Idempotency-Key": "nak_offline_retry_001"}
                form_data = {
                    "supplier_name": "OMBOR",
                    "amount": "450000",
                    "payment_mode": "cash",
                    "note": "Flaky wifi retry",
                    "send_to_group": "true",
                }
                r1, r2 = await asyncio.gather(
                    client.post("/nakladnoy", headers=idem_headers, data=form_data),
                    client.post("/nakladnoy", headers=idem_headers, data=form_data),
                )
                assert r1.status_code == 200 and r2.status_code == 200
                assert r1.json()["nakladnoy"]["id"] == r2.json()["nakladnoy"]["id"]
                assert fake_bot.sent_count == 1
                pid = r1.json()["nakladnoy"]["id"]

                # 2. Rapid duplicate POST /nakladnoy WITHOUT idempotency key within 12s -> blocked & reused
                r_no_key_1 = await client.post(
                    "/nakladnoy",
                    headers=headers,
                    data={
                        "supplier_name": "QASSOB",
                        "amount": "200000",
                        "payment_mode": "cash",
                        "send_to_group": "true",
                    },
                )
                r_no_key_2 = await client.post(
                    "/nakladnoy",
                    headers=headers,
                    data={
                        "supplier_name": "QASSOB",
                        "amount": "200000",
                        "payment_mode": "cash",
                        "send_to_group": "true",
                    },
                )
                assert r_no_key_1.status_code == 200 and r_no_key_2.status_code == 200
                assert r_no_key_1.json()["nakladnoy"]["id"] == r_no_key_2.json()["nakladnoy"]["id"]
                assert fake_bot.sent_count == 2

                # 3. Concurrent post_nakladnoy_to_telegram_group -> second call edits rather than sending duplicate
                await asyncio.gather(
                    api_deps_mod.post_nakladnoy_to_telegram_group(pid, force=True),
                    api_deps_mod.post_nakladnoy_to_telegram_group(pid, force=True),
                )
                assert fake_bot.sent_count == 2
                assert fake_bot.edit_count >= 2

                # 4. Duplicate POST /cash with same X-Idempotency-Key -> same tx id
                cash_headers = {**headers, "X-Idempotency-Key": "cash_retry_001"}
                c1 = await client.post(
                    "/cash",
                    headers=cash_headers,
                    json={"amount": 1000000, "source_type": "main", "note": "Kassa"},
                )
                c2 = await client.post(
                    "/cash",
                    headers=cash_headers,
                    json={"amount": 1000000, "source_type": "main", "note": "Kassa"},
                )
                assert c1.status_code == 200 and c2.status_code == 200
                assert c1.json()["id"] == c2.json()["id"]

                # 5. Rapid duplicate POST /cash WITHOUT X-Idempotency-Key -> 30M stays 30M (never 60M)
                r_no_idem_1 = await client.post(
                    "/cash",
                    headers=headers,
                    json={"amount": 30_000_000, "source_type": "main", "note": "Seyfdan 30M"},
                )
                r_no_idem_2 = await client.post(
                    "/cash",
                    headers=headers,
                    json={"amount": 30_000_000, "source_type": "main", "note": "Seyfdan 30M"},
                )
                assert r_no_idem_1.status_code == 200 and r_no_idem_2.status_code == 200
                assert r_no_idem_1.json()["id"] == r_no_idem_2.json()["id"]

                # 6. Returning part of Pul oldim (main_return = 10M) reduces expected_cash without touching kassa_debt
                r_ret = await client.post(
                    "/cash",
                    headers=headers,
                    json={"amount": 10_000_000, "source_type": "main_return", "note": "Ortiqcha qaytdi"},
                )
                assert r_ret.status_code == 200
                assert r_ret.json()["source_type"] == "main_return"

                r_st_after = await client.get("/status", headers=headers)
                assert r_st_after.status_code == 200
                st_after = r_st_after.json()
                assert st_after["main_cash_in"] == 31_000_000.0
                assert st_after["main_return_today"] == 10_000_000.0
                assert st_after["total_kassa_debt_outstanding"] == 0.0
        finally:
            api_deps_mod.set_bot(None)
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        api_auth_mod.clear_auth_memory_state()
        clear_role_cache()
        get_settings.cache_clear()


def test_main_return_accounting_excel_and_status(tmp_path: Path) -> None:
    """Pul oldimni qaytarish reduces inflow & expected_cash cleanly across DB, Excel and Bot text."""
    from io import BytesIO
    from openpyxl import load_workbook
    from bot.handlers.wallet_nakladnoy import render_status_text

    async def scenario() -> None:
        db_file = tmp_path / "test_main_return.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        try:
            async with maker() as db:
                await get_or_create_open_session(db, report_date="2026-11-26")
                await add_cash_transaction(db, amount=30_000_000, source_type="main", note="Pul oldim")
                await add_cash_transaction(db, amount=10_000_000, source_type="main_return", note="Ortiqchasi")
                summary = await compute_session_summary(db)

                assert summary.main_cash_in == 30_000_000.0
                assert summary.main_return_today == 10_000_000.0
                assert summary.total_available_inflow == 20_000_000.0
                assert summary.expected_cash == 20_000_000.0
                assert summary.total_kassa_debt_outstanding == 0.0

                status_txt = render_status_text(summary)
                assert "Pul oldimdan qaytarilgan" in status_txt
                assert "-10 000 000" in status_txt

                xlsx_bytes = build_session_excel(summary)
                wb = load_workbook(BytesIO(xlsx_bytes), data_only=True)
                ws_kirim = wb["Kirim va Qarzlar"]
                types_col = [ws_kirim.cell(row=r, column=2).value for r in range(4, 7)]
                assert "Pul oldim qaytarish" in types_col
        finally:
            await eng.dispose()

    asyncio.run(scenario())


def test_supplier_merge_duplicates_and_aliases(tmp_path: Path, monkeypatch) -> None:
    """Detect Nafis/nafis/нафис duplicates, merge history + debts, save aliases & auto-resolve new rows."""
    import httpx
    from types import SimpleNamespace
    import api.app as api_app_mod
    import api.auth as api_auth_mod
    import api.deps as api_deps_mod
    from bot.auth import clear_role_cache
    from config import get_settings
    from database.models import NakladnoyPayment, SupplierDebt

    monkeypatch.setenv("ADMIN_IDS", "111")
    monkeypatch.setenv("ALLOWED_USERS", "111")
    get_settings.cache_clear()
    clear_role_cache()
    api_auth_mod.clear_auth_memory_state()

    async def scenario() -> None:
        db_file = tmp_path / "test_merge_sup.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_deps_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)

        try:
            async with maker() as db:
                sess = await get_or_create_open_session(db, report_date="2026-11-27")
                # Seed legacy unmerged variants directly in DB
                db.add_all(
                    [
                        NakladnoyPayment(
                            session_id=sess.id,
                            supplier_name="Nafis",
                            amount=200_000,
                            status="confirmed",
                            payment_method="cash",
                            is_debt=False,
                        ),
                        NakladnoyPayment(
                            session_id=sess.id,
                            supplier_name="nafis",
                            amount=300_000,
                            status="confirmed",
                            payment_method="cash",
                            is_debt=True,
                        ),
                        NakladnoyPayment(
                            session_id=sess.id,
                            supplier_name="нафис",
                            amount=400_000,
                            status="confirmed",
                            payment_method="cash",
                            is_debt=False,
                        ),
                        NakladnoyPayment(
                            session_id=sess.id,
                            supplier_name="Coca Cola",
                            amount=500_000,
                            status="confirmed",
                            payment_method="cash",
                            is_debt=False,
                        ),
                        SupplierDebt(
                            supplier_name="нафис",
                            amount=150_000,
                            entry_type="debt",
                            note="eski nasiya",
                            is_deleted=False,
                        ),
                    ]
                )
                await db.commit()

            app = api_app_mod.create_api_app()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                code = api_auth_mod.create_login_code(111)
                tok = (await client.post("/auth/login", json={"code": code})).json()["access_token"]
                headers = {"Authorization": f"Bearer {tok}"}

                # 1. Duplicate detector catches Nafis / nafis / нафис
                r_dup = await client.get("/suppliers/duplicates", headers=headers)
                assert r_dup.status_code == 200
                dup_groups = r_dup.json()["groups"]
                assert len(dup_groups) == 1
                names_in_grp = {v["name"] for v in dup_groups[0]["variants"]}
                assert names_in_grp == {"Nafis", "nafis", "нафис"}

                # 2. Merge all 3 into canonical "Nafis" + extra alias "Нафис савдо"
                r_merge = await client.post(
                    "/suppliers/merge",
                    headers=headers,
                    json={
                        "target_name": "Nafis",
                        "source_names": ["Nafis", "nafis", "нафис"],
                        "extra_aliases": ["Нафис савдо"],
                    },
                )
                assert r_merge.status_code == 200
                m = r_merge.json()
                assert m["target_name"] == "Nafis"
                assert m["updated_nakladnoys"] == 2
                assert m["updated_debts"] == 1
                assert "нафис" in m["aliases"]
                assert "Нафис савдо" in m["aliases"]

                # 3. Duplicates are now 0 & directory consolidates into 1 Nafis bucket
                r_dup2 = await client.get("/suppliers/duplicates", headers=headers)
                assert r_dup2.json()["count"] == 0

                r_dir = await client.get("/suppliers/directory", headers=headers)
                assert r_dir.status_code == 200
                dir_sups = {s["supplier_name"]: s for s in r_dir.json()["suppliers"]}
                assert "Nafis" in dir_sups
                assert "нафис" not in dir_sups
                assert dir_sups["Nafis"]["total_count"] == 3
                assert dir_sups["Nafis"]["total_amount"] == 900_000.0
                assert dir_sups["Nafis"]["nasiya_balance"] == 150_000.0

                # 4. Future nakladnoy typed in Cyrillic or alias auto-resolves to "Nafis"
                r_new = await client.post(
                    "/nakladnoy",
                    headers=headers,
                    data={
                        "supplier_name": "Нафис савдо",
                        "amount": "100000",
                        "payment_mode": "cash",
                        "send_to_group": "false",
                    },
                )
                assert r_new.status_code == 200
                assert r_new.json()["nakladnoy"]["supplier_name"] == "Nafis"

                # 5. Update aliases via /suppliers/aliases & verify on /suppliers/profile
                r_al = await client.post(
                    "/suppliers/aliases",
                    headers=headers,
                    json={"supplier_name": "Nafis", "aliases": ["нафис", "Nafis Plus"]},
                )
                assert r_al.status_code == 200
                assert r_al.json()["aliases"] == ["нафис", "Nafis Plus"]

                r_prof = await client.get(
                    "/suppliers/profile",
                    headers=headers,
                    params={"supplier": "Nafis"},
                )
                assert r_prof.status_code == 200
                prof = r_prof.json()
                assert prof["supplier_name"] == "Nafis"
                assert prof["total_count"] == 4
                assert prof["aliases"] == ["нафис", "Nafis Plus"]
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        api_auth_mod.clear_auth_memory_state()
        clear_role_cache()
        get_settings.cache_clear()


def test_reconciliation_history_totals_and_cashflow_snapshots(tmp_path: Path, monkeypatch) -> None:
    """Reconciliation history aggregates closing plus/minus totals and returns pul olindi/rasxod/qoldi/farq."""
    import httpx
    import api.app as api_app_mod
    import api.auth as api_auth_mod
    import api.deps as api_deps_mod
    from bot.auth import clear_role_cache
    from config import get_settings

    monkeypatch.setenv("ADMIN_IDS", "111")
    monkeypatch.setenv("ALLOWED_USERS", "111")
    get_settings.cache_clear()
    clear_role_cache()
    api_auth_mod.clear_auth_memory_state()

    async def scenario() -> None:
        db_file = tmp_path / "test_rec_totals.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_deps_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)

        try:
            async with maker() as db:
                s1 = await get_or_create_open_session(db, report_date="2026-11-25")
                await add_cash_transaction(db, amount=5_000_000, source_type="main", note="Day 1")
                p1 = await create_pending_nakladnoy(db, supplier_name="Nafis", amount=3_000_000)
                await confirm_nakladnoy(db, p1.id)
                # Day 1 expected = 2_000_000, counted = 1_900_000 -> -100_000 (zarar)
                await close_cash_session(db, s1.id, actual_counted_cash=1_900_000, note="Kun 1")

                s2 = await get_or_create_open_session(db, report_date="2026-11-26")
                await add_cash_transaction(db, amount=4_000_000, source_type="main", note="Day 2")
                p2 = await create_pending_nakladnoy(db, supplier_name="Nafis", amount=2_500_000)
                await confirm_nakladnoy(db, p2.id)
                # Day 2 expected = 1_900_000 + 4_000_000 - 2_500_000 = 3_400_000; counted = 3_460_000 -> +60_000 (plyus)
                await close_cash_session(db, s2.id, actual_counted_cash=3_460_000, note="Kun 2")

            app = api_app_mod.create_api_app()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                code = api_auth_mod.create_login_code(111)
                tok = (await client.post("/auth/login", json={"code": code})).json()["access_token"]
                headers = {"Authorization": f"Bearer {tok}"}

                r = await client.get("/cash/reconciliations", headers=headers)
                assert r.status_code == 200
                data = r.json()
                summary = data["summary"]
                assert summary["closing_count"] == 2
                assert summary["closing_total_plus"] == 60_000.0
                assert summary["closing_total_minus"] == -100_000.0
                assert summary["closing_net_diff"] == -40_000.0

                items = data["items"]
                assert len(items) == 2
                by_note = {i["note"]: i for i in items}
                assert by_note["Kun 1"]["cash_in_total"] == 5_000_000.0
                assert by_note["Kun 1"]["cash_out_total"] == 3_000_000.0
                assert by_note["Kun 1"]["expected_cash"] == 2_000_000.0
                assert by_note["Kun 1"]["counted_cash"] == 1_900_000.0
                assert by_note["Kun 1"]["difference"] == -100_000.0

                assert by_note["Kun 2"]["opening_balance"] == 1_900_000.0
                assert by_note["Kun 2"]["cash_in_total"] == 4_000_000.0
                assert by_note["Kun 2"]["cash_out_total"] == 2_500_000.0
                assert by_note["Kun 2"]["expected_cash"] == 3_400_000.0
                assert by_note["Kun 2"]["counted_cash"] == 3_460_000.0
                assert by_note["Kun 2"]["difference"] == 60_000.0
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        api_auth_mod.clear_auth_memory_state()
        clear_role_cache()
        get_settings.cache_clear()



def test_supplier_merge_undo_and_split(tmp_path: Path, monkeypatch) -> None:
    """Accidental supplier merges can be undone 1-tap OR manually split back out cleanly."""
    import httpx
    import api.app as api_app_mod
    import api.auth as api_auth_mod
    import api.deps as api_deps_mod
    from bot.auth import clear_role_cache
    from config import get_settings
    from database.crud import add_supplier_debt, resolve_supplier_name

    monkeypatch.setenv("ADMIN_IDS", "111")
    monkeypatch.setenv("ALLOWED_USERS", "111")
    get_settings.cache_clear()
    clear_role_cache()
    api_auth_mod.clear_auth_memory_state()

    async def scenario() -> None:
        db_file = tmp_path / "test_merge_undo_split.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_deps_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)

        try:
            async with maker() as db:
                await get_or_create_open_session(db, report_date="2026-11-27")
                p_nafis = await create_pending_nakladnoy(db, supplier_name="Nafis", amount=500_000)
                await confirm_nakladnoy(db, p_nafis.id)
                p_alisher = await create_pending_nakladnoy(db, supplier_name="Alisher", amount=320_000)
                await confirm_nakladnoy(db, p_alisher.id)
                d_alisher = await add_supplier_debt(
                    db, supplier_name="Alisher", entry_type="debt", amount=150_000, note="Qarz"
                )
                nafis_id, alisher_id, debt_id = int(p_nafis.id), int(p_alisher.id), int(d_alisher.id)

            app = api_app_mod.create_api_app()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                code = api_auth_mod.create_login_code(111)
                tok = (await client.post("/auth/login", json={"code": code})).json()["access_token"]
                headers = {"Authorization": f"Bearer {tok}"}

                # 1. Accidentally merge Alisher into Nafis
                r_merge = await client.post(
                    "/suppliers/merge",
                    json={"target_name": "Nafis", "source_names": ["Nafis", "Alisher"]},
                    headers=headers,
                )
                assert r_merge.status_code == 200
                mj = r_merge.json()
                assert mj["merge_id"] > 0
                assert mj["updated_nakladnoys"] == 1
                assert mj["updated_debts"] == 1
                assert "Alisher" in mj["aliases"]

                # 2. Merge history lists this merge
                r_hist = await client.get("/suppliers/merge-history", headers=headers)
                assert r_hist.status_code == 200
                hist = r_hist.json()["items"]
                assert len(hist) == 1
                assert hist[0]["id"] == mj["merge_id"]
                assert hist[0]["target_name"] == "Nafis"

                # 3. 1-tap Undo restores Alisher's check, debt, and removes alias
                r_undo = await client.post(
                    f"/suppliers/merge/{mj['merge_id']}/undo",
                    headers=headers,
                )
                assert r_undo.status_code == 200
                uj = r_undo.json()
                assert uj["restored_nakladnoys"] == 1
                assert uj["restored_debts"] == 1

                # Merge history is now empty
                r_hist2 = await client.get("/suppliers/merge-history", headers=headers)
                assert r_hist2.json()["items"] == []

                # Verify Alisher & Nafis are separated again
                r_prof_a = await client.get(
                    "/suppliers/profile", params={"supplier": "Alisher"}, headers=headers
                )
                assert r_prof_a.status_code == 200
                assert r_prof_a.json()["total_count"] == 1
                assert len(r_prof_a.json()["nasiya_entries"]) == 1

                # 4. Now test manual SPLIT (for merges that happened before merge history existed)
                r_merge2 = await client.post(
                    "/suppliers/merge",
                    json={"target_name": "Nafis", "source_names": ["Nafis", "Alisher"]},
                    headers=headers,
                )
                assert r_merge2.status_code == 200

                r_prof_n = await client.get(
                    "/suppliers/profile", params={"supplier": "Nafis"}, headers=headers
                )
                prof_n = r_prof_n.json()
                assert prof_n["total_count"] == 2
                assert len(prof_n["nasiya_entries"]) == 1
                assert "Alisher" in prof_n["aliases"]

                # Extract Alisher's check + debt back out of Nafis and remove alias
                r_split = await client.post(
                    "/suppliers/split",
                    json={
                        "from_supplier": "Nafis",
                        "new_supplier_name": "Alisher",
                        "payment_ids": [alisher_id],
                        "debt_ids": [debt_id],
                        "remove_aliases": ["Alisher"],
                    },
                    headers=headers,
                )
                assert r_split.status_code == 200
                sj = r_split.json()
                assert sj["moved_nakladnoys"] == 1
                assert sj["moved_debts"] == 1
                assert "Alisher" not in sj["remaining_aliases"]

                # Nafis keeps only its own 1 check (500k) and 0 nasiya entries
                r_prof_n2 = await client.get(
                    "/suppliers/profile", params={"supplier": "Nafis"}, headers=headers
                )
                assert r_prof_n2.json()["total_count"] == 1
                assert r_prof_n2.json()["total_amount"] == 500_000.0
                assert r_prof_n2.json()["nasiya_entries"] == []

                # Alisher now has its 1 check (320k) + 1 nasiya entry (150k)
                r_prof_a2 = await client.get(
                    "/suppliers/profile", params={"supplier": "Alisher"}, headers=headers
                )
                assert r_prof_a2.json()["total_count"] == 1
                assert r_prof_a2.json()["total_amount"] == 320_000.0
                assert len(r_prof_a2.json()["nasiya_entries"]) == 1

                # Future entry named "Alisher" must NOT auto-resolve back to "Nafis"
                async with maker() as db:
                    resolved, _ = await resolve_supplier_name(db, "Alisher")
                    assert resolved == "Alisher"
                    resolved_n, _ = await resolve_supplier_name(db, "Nafis")
                    assert resolved_n == "Nafis"
                    assert nafis_id != alisher_id
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        api_auth_mod.clear_auth_memory_state()
        clear_role_cache()
        get_settings.cache_clear()


def test_yespos_catalog_search_categories_and_api(tmp_path, monkeypatch):
    """YesPOS read-only catalog: caching, Cyrillic<->Latin search, SKU/barcode/MXIK, categories, and API endpoints."""
    import api.app as api_app_mod
    import api.auth as api_auth_mod
    import database.session as db_sess
    import httpx
    from bot.auth import clear_role_cache
    from config import get_settings
    from services.yespos_client import YesPOSCatalogService

    db_file = tmp_path / "yespos_test.db"
    cache_file = tmp_path / "yespos_cache.json"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("BOT_TOKEN", "123456:TESTTOKEN")
    monkeypatch.setenv("ADMIN_IDS", "9009")
    monkeypatch.setenv("ALLOWED_USERS", "9009")
    monkeypatch.setenv("YESPOS_API_KEY", "fake-yespos-key")
    monkeypatch.setenv("YESPOS_BASE_URL", "https://marketplace.yestask.uz")
    get_settings.cache_clear()
    api_auth_mod.clear_auth_memory_state()
    clear_role_cache()

    class FakeYesPOSClient:
        base_url = "https://marketplace.yestask.uz"
        api_key = "fake-yespos-key"

        async def get_marketplace_products(self):
            return {
                "code": 0,
                "message": "OK",
                "data": [
                    {
                        "id": 10,
                        "parent": 0,
                        "name": "Ichimliklar",
                        "products": [
                            {
                                "id": 101,
                                "category": 10,
                                "name": "Mikado ананас 850ml",
                                "sku": "10990",
                                "barcode": "4780012345678",
                                "classcode": "02008001001000001",
                                "package_code": "1495086",
                                "description": "Shirin ananas sharbati",
                                "image": "temp-images/ananas.jpg",
                            },
                            {
                                "id": 102,
                                "category": 10,
                                "name": "Coca Cola 1.5L",
                                "sku": "20450",
                                "barcode": "5449000000996",
                                "classcode": "02202001001000002",
                                "package_code": "1234567",
                                "description": "Gazli ichimlik",
                                "image": "",
                            },
                        ],
                    },
                    {
                        "id": 11,
                        "parent": 10,
                        "name": "Energetiklar",
                        "products": [
                            {
                                "id": 103,
                                "category": 11,
                                "name": "Gorilla Energy 450ml",
                                "sku": "30111",
                                "classcode": "02202009001000003",
                                "package_code": "7654321",
                                "description": "Energetik ichimlik",
                                "image": "",
                            },
                        ],
                    },
                    {
                        "id": 20,
                        "parent": 0,
                        "name": "Oziq-ovqat",
                        "products": [
                            {
                                "id": 201,
                                "category": 20,
                                "name": "Qazi ichak kg",
                                "sku": "10005",
                                "classcode": "01902001001080001",
                                "package_code": "1381128",
                                "description": "Yangi qazi",
                                "image": "",
                            },
                        ],
                    },
                ],
            }

        async def get_products_info(self, *, page: int = 1, limit: int = 500):
            return {
                "code": 0,
                "data": [
                    {"product_id": 101, "price": 24000, "stock": 18, "low_stock": 5},
                    {"product_id": 102, "price": 15000, "stock": 0, "low_stock": 5},
                    {"product_id": 103, "price": 12500, "stock": 3, "low_stock": 5},
                    {"product_id": 201, "price": 180000, "stock": 12.5, "low_stock": 2},
                ],
                "pagination": {
                    "page": 1,
                    "limit": limit,
                    "total_items": 4,
                    "total_pages": 1,
                },
            }

    svc = YesPOSCatalogService(cache_path=cache_file, client_factory=FakeYesPOSClient)
    monkeypatch.setattr(api_app_mod, "get_yespos_catalog_service", lambda: svc)

    async def scenario():
        import api.deps as api_deps_mod

        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_deps_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)

        try:
            # 1. Load catalog + wait for prices and verify disk cache written
            await svc.ensure_loaded(force=True, wait_for_prices=True)
            assert cache_file.exists()

            # 2. Cross-script search (Latin "ananas" finds Cyrillic "Mikado ананас 850ml")
            q_ananas = svc.query_products(q="ananas")
            assert q_ananas["matched_count"] == 1
            assert q_ananas["items"][0]["sku"] == "10990"
            assert q_ananas["items"][0]["price"] == 24000.0

            # 3. Barcode search
            q_barcode = svc.query_products(q="5449000000996")
            assert q_barcode["matched_count"] == 1
            assert q_barcode["items"][0]["id"] == 102

            # 4. Exact SKU & MXIK search
            q_sku = svc.query_products(q="10005")
            assert q_sku["matched_count"] == 1
            assert q_sku["items"][0]["name"] == "Qazi ichak kg"

            q_mxik = svc.query_products(q="01902001001080001")
            assert q_mxik["matched_count"] == 1
            assert q_mxik["items"][0]["id"] == 201

            # 5. Parent category includes child category products (10 + child 11 -> 3 products)
            q_parent = svc.query_products(category_id=10)
            assert q_parent["matched_count"] == 3

            # 6. Stock filters
            assert svc.query_products(stock_filter="in_stock")["matched_count"] == 3
            assert svc.query_products(stock_filter="out_of_stock")["matched_count"] == 1
            assert svc.query_products(stock_filter="low_stock")["matched_count"] == 1

            # 7. Reloading from disk cache works without hitting API
            svc_disk = YesPOSCatalogService(
                cache_path=cache_file,
                client_factory=FakeYesPOSClient,
            )
            disk_res = svc_disk.query_products(q="Gorilla")
            assert disk_res["matched_count"] == 1
            assert disk_res["prices_ready"] is True

            # 8. FastAPI endpoints GET /yespos/products and POST /yespos/products/sync
            app = api_app_mod.create_api_app()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                code = api_auth_mod.create_login_code(9009)
                tok = (await client.post("/auth/login", json={"code": code})).json()["access_token"]
                headers = {"Authorization": f"Bearer {tok}"}
                r_get = await client.get(
                    "/yespos/products",
                    params={"q": "ananas", "sort": "price_desc"},
                    headers=headers,
                )
                assert r_get.status_code == 200
                j_get = r_get.json()
                assert j_get["configured"] is True
                assert j_get["matched_count"] == 1
                assert j_get["items"][0]["sku"] == "10990"
                assert len(j_get["categories"]) == 3

                r_sync = await client.post(
                    "/yespos/products/sync",
                    params={"wait_for_prices": "true"},
                    headers=headers,
                )
                assert r_sync.status_code == 200
                j_sync = r_sync.json()
                assert j_sync["ok"] is True
                assert j_sync["prices_ready"] is True
                assert j_sync["total_catalog_products"] == 4
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        api_auth_mod.clear_auth_memory_state()
        clear_role_cache()
        get_settings.cache_clear()


def test_history_sessions_and_reconciliations_pagination(tmp_path, monkeypatch):
    """History sessions and cash reconciliations support offset/limit pagination and date filtering."""
    import api.app as api_app_mod
    import api.auth as api_auth_mod
    import api.deps as api_deps_mod
    import httpx
    from bot.auth import clear_role_cache
    from config import get_settings
    from database.crud import create_cash_reconciliation

    db_file = tmp_path / "paginated_smena.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("BOT_TOKEN", "123456:TESTTOKEN")
    monkeypatch.setenv("ADMIN_IDS", "7777")
    monkeypatch.setenv("ALLOWED_USERS", "7777")
    get_settings.cache_clear()
    api_auth_mod.clear_auth_memory_state()
    clear_role_cache()

    async def scenario():
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_deps_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)

        try:
            async with maker() as db:
                dates = ["2026-11-20", "2026-11-21", "2026-11-22", "2026-11-23", "2026-11-24"]
                for idx, d in enumerate(dates):
                    sess = await get_or_create_open_session(db, report_date=d)
                    if idx < 4:
                        await close_cash_session(
                            db,
                            sess.id,
                            actual_counted_cash=100_000 * (idx + 1),
                            note=f"Close {d}",
                            user_id=7777,
                        )
                    else:
                        await create_cash_reconciliation(
                            db,
                            counted_cash=550_000,
                            kind="interim",
                            note="Oraliq check",
                            user_id=7777,
                        )

            app = api_app_mod.create_api_app()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                code = api_auth_mod.create_login_code(7777)
                tok = (await client.post("/auth/login", json={"code": code})).json()["access_token"]
                headers = {"Authorization": f"Bearer {tok}"}

                # 1. History sessions pagination (5 total, limit=2 -> 3 pages)
                p1 = (await client.get("/history/sessions", params={"limit": 2, "offset": 0}, headers=headers)).json()
                p2 = (await client.get("/history/sessions", params={"limit": 2, "offset": 2}, headers=headers)).json()
                p3 = (await client.get("/history/sessions", params={"limit": 2, "offset": 4}, headers=headers)).json()
                assert p1["total"] == 5 and p1["total_pages"] == 3 and p1["page"] == 1 and p1["has_more"] is True
                assert p2["page"] == 2 and p2["has_more"] is True and len(p2["sessions"]) == 2
                assert p3["page"] == 3 and p3["has_more"] is False and len(p3["sessions"]) == 1
                all_ids = [s["id"] for s in p1["sessions"] + p2["sessions"] + p3["sessions"]]
                assert len(set(all_ids)) == 5

                # 2. Server-side date filter finds older shift cleanly
                f_old = (
                    await client.get("/history/sessions", params={"limit": 12, "date": "2026-11-20"}, headers=headers)
                ).json()
                assert f_old["total"] == 1
                assert f_old["sessions"][0]["report_date"] == "2026-11-20"

                # 3. Cash reconciliations pagination (4 closing + 1 interim = 5 total)
                r1 = (await client.get("/cash/reconciliations", params={"limit": 2, "offset": 0}, headers=headers)).json()
                r2 = (await client.get("/cash/reconciliations", params={"limit": 2, "offset": 2}, headers=headers)).json()
                r3 = (await client.get("/cash/reconciliations", params={"limit": 2, "offset": 4}, headers=headers)).json()
                assert r1["total_count"] == 5 and r1["has_more"] is True and len(r1["items"]) == 2
                assert r2["total_count"] == 5 and r2["has_more"] is True and len(r2["items"]) == 2
                assert r3["total_count"] == 5 and r3["has_more"] is False and len(r3["items"]) == 1
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        api_auth_mod.clear_auth_memory_state()
        clear_role_cache()
        get_settings.cache_clear()


def test_itog_strict_qarz_only_six_permanent_suppliers(tmp_path: Path):
    """Merging/aliasing/splitting suppliers must default to nakladnoy; ITOG Qarz keeps only the 6 permanent suppliers."""
    from database.crud import merge_suppliers, split_supplier, update_supplier_aliases

    async def scenario(db_session: AsyncSession) -> None:
        # Simulate merging/aliasing/splitting normal suppliers like Nafis, Rustam, Dilshod Tovuq, Bozor qassob, Narimon aka
        await update_supplier_aliases(db_session, "Rustam", ["Рустам"])
        await update_supplier_aliases(db_session, "Dilshod Tovuq", ["Дилшод Товуқ"])
        await merge_suppliers(db_session, target_name="Narimon aka", source_names=["Narimon aka", "Mansur aka"])
        await split_supplier(
            db_session,
            from_supplier="Narimon aka",
            new_supplier_name="Bozor qassob",
            payment_ids=[],
            debt_ids=[],
        )
        await update_supplier_aliases(db_session, "Nafis", [])

        suppliers = await list_suppliers(db_session, active_only=True)
        qarz_names = [s.display_name for s in suppliers if s.default_category == "qarz"]
        assert qarz_names == [
            "OMBOR",
            "QASSOB",
            "FOZIL MARINAD (шашлик)",
            "ASADBEK (норин)",
            "Alisa / SAID GROUP",
            "Abdulbosid",
        ]

        csv_sample = """Документы о приемке товара
Период 30.11.2026 - 30.11.2026
№,Статус,Дата создания,Примечание,Поставщик,Стоимость,Цена
1,Выполненный,2026-11-30 10:00:00,,OMBOR,23916250,26000000
2,Выполненный,2026-11-30 10:05:00,,QASSOB,21318900,23000000
3,Выполненный,2026-11-30 10:10:00,,FOZIL MARINAD (шашлик),1515000,1800000
4,Выполненный,2026-11-30 10:15:00,,ABDULBOSID PISHLOQ,1200000,1400000
5,Выполненный,2026-11-30 10:20:00,,SAID AND PARTNERS GRUP ( масло),3500000,4000000
6,Выполненный,2026-11-30 10:25:00,,Nafis,500000,600000
7,Выполненный,2026-11-30 10:30:00,,Рустам,700000,800000
8,Выполненный,2026-11-30 10:35:00,,Дилшод Товуқ,800000,900000
9,Выполненный,2026-11-30 10:40:00,,Bozor qassob,900000,1000000
10,Выполненный,2026-11-30 10:45:00,,Narimon aka,1000000,1200000
11,Выполненный,2026-11-30 10:50:00,,Mirsaid aka shokolad,600000,700000
12,Выполненный,2026-11-30 10:55:00,,By Malika,400000,500000
13,Выполненный,2026-11-30 11:00:00,,Yangi bozor qassob,100000,120000
"""
        parsed = parse_yespos_table(csv_sample.encode("utf-8"), "test_30_11.csv", suppliers)
        txt = parsed.formatted_text
        assert "1) OMBOR 23 916 250" in txt
        assert "2) QASSOB  21 318 900" in txt
        assert "3) FOZIL MARINAD (шашлик) 1 515 000" in txt
        assert "4) ASADBEK (норин) " in txt
        assert "5) Alisa / SAID GROUP 3 500 000" in txt
        assert "6) Abdulbosid 1 200 000" in txt
        # None of the non-qarz suppliers may appear in Qarz section!
        for forbidden in ("Nafis", "Rustam", "Dilshod", "Bozor qassob", "Narimon", "Mirsaid"):
            assert forbidden not in txt
        # All 7 non-qarz suppliers sum into Nakladnoy: 500k + 700k + 800k + 900k + 1000k + 600k + 100k = 4 600 000
        assert "Nakladnoy 4 600 000" in txt
        assert "karta: 400 000" in txt

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_nakladnoy_kassa_payment_preserves_balance_and_adds_kassa_debt(tmp_path, monkeypatch):
    """Paying nakladnoy via 'kassa' keeps hand balance unchanged while increasing Kassa debt, and syncs on edit/switch/repay."""
    import api.app as api_app_mod
    import api.auth as api_auth_mod
    import api.deps as api_deps_mod
    import httpx
    from bot.auth import clear_role_cache
    from config import get_settings
    from services.excel_export import build_session_excel

    db_file = tmp_path / "kassa_pay_test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("BOT_TOKEN", "123456:TESTTOKEN")
    monkeypatch.setenv("ADMIN_IDS", "8888")
    monkeypatch.setenv("ALLOWED_USERS", "8888")
    get_settings.cache_clear()
    api_auth_mod.clear_auth_memory_state()
    clear_role_cache()

    async def scenario():
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_deps_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)

        try:
            app = api_app_mod.create_api_app()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                code = api_auth_mod.create_login_code(8888)
                tok = (await client.post("/auth/login", json={"code": code})).json()["access_token"]
                headers = {"Authorization": f"Bearer {tok}"}

                # 1. Add 1,000,000 main cash in hand
                r_in = await client.post(
                    "/cash",
                    json={"amount": 1_000_000, "source_type": "main", "note": "Boshlangich"},
                    headers=headers,
                )
                assert r_in.status_code == 200

                # 2. Create nakladnoy paid via Kassa (400,000)
                r_k = await client.post(
                    "/nakladnoy",
                    data={
                        "supplier_name": "Nafis",
                        "amount": "400000",
                        "payment_mode": "kassa",
                        "send_to_group": "false",
                    },
                    headers=headers,
                )
                assert r_k.status_code == 200
                nafis_id = r_k.json()["nakladnoy"]["id"]
                assert r_k.json()["nakladnoy"]["payment_method"] == "kassa"
                assert r_k.json()["nakladnoy"]["is_debt"] is False

                st1 = (await client.get("/status", headers=headers)).json()
                assert st1["expected_cash"] == 1_000_000.0
                assert st1["total_kassa_spent"] == 400_000.0
                assert st1["total_kassa_debt_outstanding"] == 400_000.0

                # 3. Create supplier debt (300,000) and partially pay 150,000 via Kassa
                r_d = await client.post(
                    "/nakladnoy",
                    data={
                        "supplier_name": "Rustam",
                        "amount": "300000",
                        "payment_mode": "debt",
                        "send_to_group": "false",
                    },
                    headers=headers,
                )
                assert r_d.status_code == 200
                rustam_id = r_d.json()["nakladnoy"]["id"]

                r_pp = await client.post(
                    f"/nakladnoy/{rustam_id}/paid",
                    json={"payment_method": "kassa", "amount": 150_000},
                    headers=headers,
                )
                assert r_pp.status_code == 200
                st2 = (await client.get("/status", headers=headers)).json()
                assert st2["expected_cash"] == 1_000_000.0
                assert st2["total_kassa_spent"] == 550_000.0
                assert st2["total_kassa_debt_outstanding"] == 550_000.0

                # 4. Edit Nafis kassa nakladnoy from 400k -> 450k => Kassa debt auto-updates to 600k
                r_ed = await client.patch(
                    f"/nakladnoy/{nafis_id}",
                    json={"amount": 450_000},
                    headers=headers,
                )
                assert r_ed.status_code == 200
                st3 = (await client.get("/status", headers=headers)).json()
                assert st3["expected_cash"] == 1_000_000.0
                assert st3["total_kassa_spent"] == 600_000.0
                assert st3["total_kassa_debt_outstanding"] == 600_000.0

                # 5. Export daily Excel cleanly includes kassa payment
                async with maker() as db:
                    summ = await compute_session_summary(db)
                    xls = build_session_excel(summ)
                    assert len(xls) > 1000

                # 6. Also borrow 100,000 manual kassa_debt (total Kassa debt = 700,000; expected_cash = 1,100,000)
                r_kd = await client.post(
                    "/cash",
                    json={"amount": 100_000, "source_type": "kassa_debt", "note": "Mayda pul"},
                    headers=headers,
                )
                assert r_kd.status_code == 200
                st3b = (await client.get("/status", headers=headers)).json()
                assert st3b["expected_cash"] == 1_100_000.0
                assert st3b["total_kassa_debt_outstanding"] == 700_000.0

                # 7. Repay full 700,000 to Kassa => both kassa nakladnoys (450k + 150k) auto-convert to 'cash',
                # remaining 100,000 settles manual kassa_debt, expected_cash drops to 400,000, kassa debt becomes 0!
                r_rep = await client.post(
                    "/cash",
                    json={"amount": 700_000, "source_type": "kassa_repay", "note": "Kassaga qaytarildi"},
                    headers=headers,
                )
                assert r_rep.status_code == 200
                st4 = (await client.get("/status", headers=headers)).json()
                assert st4["expected_cash"] == 400_000.0
                assert st4["total_kassa_debt_outstanding"] == 0.0
                assert st4["total_kassa_spent"] == 0.0
                assert st4["total_nakladnoy_spent"] == 600_000.0
                assert st4["kassa_repay_today"] == 100_000.0
                nafis_after = next(n for n in st4["nakladnoys"] if n["id"] == nafis_id)
                assert nafis_after["payment_method"] == "cash"

                # 8. Switch Nafis (450k) from cash to card => total_nakladnoy_spent=150k, total_card_spent=450k
                r_sw = await client.post(
                    f"/nakladnoy/{nafis_id}/payment-method",
                    json={"payment_method": "card"},
                    headers=headers,
                )
                assert r_sw.status_code == 200
                st5 = (await client.get("/status", headers=headers)).json()
                assert st5["total_nakladnoy_spent"] == 150_000.0
                assert st5["total_card_spent"] == 450_000.0
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        api_auth_mod.clear_auth_memory_state()
        clear_role_cache()
        get_settings.cache_clear()


def test_group_photo_retry_auto_upgrade_and_kassa_period_stats(tmp_path, monkeypatch):
    """send_photo retries transient SSL resets, re-send upgrades text-only message to photo, and period stats handles 'kassa'."""
    from types import SimpleNamespace
    import io
    from PIL import Image
    import api.deps as api_deps_mod
    from database.crud import get_period_statistics
    from database.models import NakladnoyPayment

    buf = io.BytesIO()
    Image.new("RGB", (120, 90), color=(20, 180, 90)).save(buf, format="JPEG")
    sample_jpg = buf.getvalue()

    async def scenario():
        db_file = tmp_path / "photo_retry.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(api_deps_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_deps_mod, "APK_PHOTOS_DIR", tmp_path / "apk_photos")

        class FlakyBot:
            def __init__(self, fail_times: int = 1):
                self.fail_times = fail_times
                self.photo_attempts = 0
                self.sent_photos = []
                self.sent_texts = []
                self.deleted = []

            async def send_photo(self, chat_id, photo, caption="", parse_mode=None):
                self.photo_attempts += 1
                if self.photo_attempts <= self.fail_times:
                    raise ConnectionResetError("Connection reset by peer")
                msg_id = 2000 + len(self.sent_photos)
                self.sent_photos.append((chat_id, msg_id, caption))
                return SimpleNamespace(
                    message_id=msg_id,
                    photo=[SimpleNamespace(file_id=f"tg_file_{msg_id}")],
                )

            async def send_message(self, chat_id, text, parse_mode=None):
                msg_id = 3000 + len(self.sent_texts)
                self.sent_texts.append((chat_id, msg_id, text))
                return SimpleNamespace(message_id=msg_id)

            async def delete_message(self, chat_id, message_id):
                self.deleted.append((chat_id, message_id))

        try:
            async with maker() as db:
                await set_group_config(db, "nakladnoy", -100999, "Nakladnoy Guruh")
                sess = await get_or_create_open_session(db, report_date="2026-12-03")
                p1 = await create_pending_nakladnoy(db, "NEW TEAM MCHJ", 1_585_000, session_id=sess.id)
                c1 = await confirm_nakladnoy(db, p1.id, payment_method="kassa")
                p2 = await create_pending_nakladnoy(db, "RETRY TEST", 250_000, session_id=sess.id)
                c2 = await confirm_nakladnoy(db, p2.id, payment_method="kassa")
                # Simulate #359 exact state: text-only msg posted (no photo_file_id) while local JPEG exists on disk
                c1.group_chat_id = -100999
                c1.group_message_id = 1032
                c1.photo_file_id = None
                await db.commit()

                # Period stats must NOT raise KeyError: 'kassa'
                pstats = await get_period_statistics(db, "2026-12-03", "2026-12-03")
                assert pstats["kassa_spent"] == 1_835_000.0
                assert pstats["kassa_count"] == 2

            api_deps_mod.save_local_photo(c1.id, sample_jpg)
            api_deps_mod.save_local_photo(c2.id, sample_jpg)

            # 1. Transient connection reset on attempt 1 retries and succeeds with photo on attempt 2!
            bot_retry = FlakyBot(fail_times=1)
            api_deps_mod.set_bot(bot_retry)
            ok2, _ = await api_deps_mod.post_nakladnoy_to_telegram_group(c2.id, force=True)
            assert ok2 is True
            assert bot_retry.photo_attempts == 2
            assert len(bot_retry.sent_photos) == 1
            assert len(bot_retry.sent_texts) == 0

            # 2. Text-only existing message (#359 scenario) auto-upgrades to photo on re-send and deletes old msg #1032!
            bot_upg = FlakyBot(fail_times=0)
            api_deps_mod.set_bot(bot_upg)
            ok1, _ = await api_deps_mod.post_nakladnoy_to_telegram_group(c1.id, force=True)
            assert ok1 is True
            assert len(bot_upg.sent_photos) == 1
            assert (-100999, 1032) in bot_upg.deleted
            async with maker() as db:
                refreshed = await db.get(NakladnoyPayment, c1.id)
                assert refreshed.group_message_id == 2000
                assert refreshed.photo_file_id == "tg_file_2000"
        finally:
            api_deps_mod.set_bot(None)
            await eng.dispose()

    asyncio.run(scenario())


def test_cleanup_old_local_photos_keeps_unbacked_and_recent(tmp_path, monkeypatch):
    """Smart local photo cleanup deletes only old Telegram-backed (or deleted) photos, preserving local-only and recent ones."""
    import os
    import time
    import api.deps as api_deps_mod
    from database.models import NakladnoyPayment

    async def scenario():
        db_file = tmp_path / "photo_cleanup.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(api_deps_mod, "async_session_maker", maker)
        photos_dir = tmp_path / "apk_photos"
        photos_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(api_deps_mod, "APK_PHOTOS_DIR", photos_dir)

        try:
            async with maker() as db:
                sess = await get_or_create_open_session(db, report_date="2026-10-01")
                p_old_backed = await confirm_nakladnoy(
                    db, (await create_pending_nakladnoy(db, "Old Backed", 100_000, session_id=sess.id)).id
                )
                p_old_unbacked = await confirm_nakladnoy(
                    db, (await create_pending_nakladnoy(db, "Old Local Only", 200_000, session_id=sess.id)).id
                )
                p_recent_backed = await confirm_nakladnoy(
                    db, (await create_pending_nakladnoy(db, "Recent Backed", 300_000, session_id=sess.id)).id
                )
                p_old_backed.photo_file_id = "tg_backed_1"
                p_old_unbacked.photo_file_id = None
                p_recent_backed.photo_file_id = "tg_backed_3"
                await db.commit()
                ids = (int(p_old_backed.id), int(p_old_unbacked.id), int(p_recent_backed.id))

            f_old_backed = photos_dir / f"nak_{ids[0]}.jpg"
            f_old_unbacked = photos_dir / f"nak_{ids[1]}.jpg"
            f_recent_backed = photos_dir / f"nak_{ids[2]}.jpg"
            for f in (f_old_backed, f_old_unbacked, f_recent_backed):
                f.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 512)

            old_ts = time.time() - (45 * 86400)
            recent_ts = time.time() - (5 * 86400)
            os.utime(f_old_backed, (old_ts, old_ts))
            os.utime(f_old_unbacked, (old_ts, old_ts))
            os.utime(f_recent_backed, (recent_ts, recent_ts))

            stats = await api_deps_mod.cleanup_old_local_photos(max_age_days=30)
            assert stats["deleted"] == 1
            assert stats["kept_recent"] == 1
            assert stats["kept_unbacked"] == 1
            assert stats["freed_bytes"] > 0
            assert not f_old_backed.exists()
            assert f_old_unbacked.exists()
            assert f_recent_backed.exists()
        finally:
            await eng.dispose()

    asyncio.run(scenario())


def test_anonymous_admin_cannot_hijack_unbound_group(tmp_path: Path) -> None:
    """GroupAnonymousBot is shared by all Telegram groups: it may only rebind already-bound chats."""
    from bot.auth import ANONYMOUS_ADMIN_BOT_ID, ROLE_ADMIN, ROLE_KASSIR, clear_role_cache, set_cached_role
    from bot.handlers.settings_groups import is_group_bind_allowed

    trusted_chat = -1001111111111
    stranger_chat = -1009999999999

    async def scenario(db: AsyncSession) -> None:
        clear_role_cache()
        try:
            set_cached_role(501, ROLE_ADMIN)
            set_cached_role(502, ROLE_KASSIR)

            # Nothing bound yet: anonymous admin of any group is rejected.
            assert not await is_group_bind_allowed(db, ANONYMOUS_ADMIN_BOT_ID, trusted_chat)

            await set_group_config(db, role="kassa", chat_id=trusted_chat, title="Kassa")

            # Anonymous admin inside our own bound group is trusted, but not in a stranger's group.
            assert await is_group_bind_allowed(db, ANONYMOUS_ADMIN_BOT_ID, trusted_chat)
            assert not await is_group_bind_allowed(db, ANONYMOUS_ADMIN_BOT_ID, stranger_chat)

            # Real users: only admins may bind, anywhere.
            assert await is_group_bind_allowed(db, 501, stranger_chat)
            assert not await is_group_bind_allowed(db, 502, stranger_chat)
            assert not await is_group_bind_allowed(db, 777, stranger_chat)
            assert not await is_group_bind_allowed(db, None, trusted_chat)
        finally:
            clear_role_cache()

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_payment_breakdown_splits_old_debts_by_origin_day(tmp_path: Path) -> None:
    """Shift stats must say exactly how much cash went to today's nakladnoys vs. each older day's debts."""
    from bot.handlers.wallet_nakladnoy import render_status_text
    from database.crud import mark_nakladnoy_as_paid

    async def debt(db, sess_id: int, name: str, amount: float) -> int:
        p = await create_pending_nakladnoy(db, name, amount, session_id=sess_id)
        await confirm_nakladnoy(db, p.id, is_debt=True)
        return p.id

    async def scenario(db: AsyncSession) -> None:
        s19 = await get_or_create_open_session(db, report_date="2026-11-19")
        d = await debt(db, s19.id, "DILSHOD", 300_000)
        await close_cash_session(db, s19.id, actual_counted_cash=0)

        s20 = await get_or_create_open_session(db, report_date="2026-11-20")
        a = await debt(db, s20.id, "NAFIS", 1_000_000)
        b = await debt(db, s20.id, "QASSOB", 2_000_000)
        c = await debt(db, s20.id, "LURPAK", 700_000)
        await close_cash_session(db, s20.id, actual_counted_cash=0)

        s21 = await get_or_create_open_session(db, report_date="2026-11-21")
        await add_cash_transaction(db, 5_000_000, source_type="main", session_id=s21.id)
        await add_cash_transaction(db, 50_000, source_type="expense", session_id=s21.id)
        e = await create_pending_nakladnoy(db, "OMBOR", 400_000, session_id=s21.id)
        await confirm_nakladnoy(db, e.id)
        await debt(db, s21.id, "ACTIVE", 250_000)

        await mark_nakladnoy_as_paid(db, a)
        await mark_nakladnoy_as_paid(db, b, partial_amount=500_000)
        await mark_nakladnoy_as_paid(db, c, payment_method="card")
        await mark_nakladnoy_as_paid(db, d)

        s = await compute_session_summary(db, s21.id)
        bd = s.payment_breakdown
        assert bd["today_cash"] == {"count": 1, "total": 400_000}
        old = bd["old_debts"]
        assert old["count"] == 4
        assert old["cash_total"] == 1_800_000
        assert old["noncash_total"] == 700_000
        assert [g["date"] for g in old["groups"]] == ["2026-11-20", "2026-11-19"]
        g20, g19 = old["groups"]
        assert (g20["count"], g20["total"], g20["cash_total"]) == (3, 2_200_000, 1_500_000)
        assert (g19["count"], g19["total"]) == (1, 300_000)
        assert any(it["partial"] for it in g20["items"])
        assert bd["new_debts"] == {"count": 1, "total": 250_000}
        assert bd["expense"] == 50_000
        assert bd["cash_out_total"] == 2_250_000
        # Exact identity the cashier checks by hand: inflow - cash given == cash that must remain.
        assert s.total_available_inflow - bd["cash_out_total"] == s.expected_cash
        assert s.payment_origin[a] == "2026-11-20"
        assert s.payment_origin[d] == "2026-11-19"
        assert e.id not in s.payment_origin

        text = render_status_text(s)
        assert "Eski qarzlar to'landi" in text
        assert "20.11 kecha nakladnoylari: 3 ta" in text
        assert "[20.11 kecha qarzi]" in text

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_group_caption_shows_which_staff_member_sent_nakladnoy(tmp_path: Path) -> None:
    """Group nakladnoy posts are signed with the sender: role label first, Telegram name as fallback."""
    from bot.handlers.wallet_nakladnoy import render_nakladnoy_group_caption
    from database.crud import resolve_staff_name, set_user_role

    async def scenario(db: AsyncSession) -> None:
        await set_user_role(db, 701, "kassir", label="Olimjon kassir")
        assert await resolve_staff_name(db, 701, "Olimjon Mansurov") == "Olimjon kassir"
        assert await resolve_staff_name(db, 702, "Sunnatilla") == "Sunnatilla"
        assert await resolve_staff_name(db, 703, None) == "ID 703"

        p = await create_pending_nakladnoy(
            db, "NAFIS", 1_500_000, created_by=701,
            created_by_name=await resolve_staff_name(db, 701, "Olimjon Mansurov"),
        )
        await confirm_nakladnoy(db, p.id)
        assert p.created_by == 701
        assert "👤 Yubordi: <b>Olimjon kassir</b>" in render_nakladnoy_group_caption(p)

        await confirm_nakladnoy(db, p.id, is_debt=True)
        assert "Yubordi: <b>Olimjon kassir</b>" in render_nakladnoy_group_caption(p)

        old = await create_pending_nakladnoy(db, "OMBOR", 300_000)
        assert "Yubordi" not in render_nakladnoy_group_caption(old)

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_staff_report_tracks_payers_and_cash_operators(tmp_path: Path) -> None:
    """Who sent nakladnoys, who paid off debts and who entered cash ops — per staff member."""
    from bot.handlers.admin_tools import render_staff_report_text
    from bot.handlers.wallet_nakladnoy import render_nakladnoy_group_caption, render_status_text
    from database.crud import (
        get_staff_report,
        mark_nakladnoy_as_paid,
        remember_staff_name,
        set_user_role,
        today_iso,
    )

    async def scenario(db: AsyncSession) -> None:
        await set_user_role(db, 801, "kassir", label="Olimjon kassir")
        await remember_staff_name(db, 802, "Sardor Aliyev")
        sess = await get_or_create_open_session(db, report_date=today_iso())

        p1 = await create_pending_nakladnoy(db, "NAFIS", 1_000_000, session_id=sess.id, created_by=801)
        await confirm_nakladnoy(db, p1.id)
        p2 = await create_pending_nakladnoy(db, "QASSOB", 600_000, session_id=sess.id, created_by=801)
        await confirm_nakladnoy(db, p2.id, is_debt=True)
        p3 = await create_pending_nakladnoy(db, "OMBOR", 200_000, session_id=sess.id)
        await confirm_nakladnoy(db, p3.id)

        await mark_nakladnoy_as_paid(db, p2.id, user_id=802)
        await db.refresh(p2)
        assert (p2.paid_by, p2.paid_by_name) == (802, "Sardor Aliyev")
        assert "💵 Qarzni to'ladi: <b>Sardor Aliyev</b>" in render_nakladnoy_group_caption(p2)

        tx = await add_cash_transaction(
            db, 3_000_000, source_type="main", session_id=sess.id,
            created_by=802, created_by_name="Sardor A.",
        )
        assert tx.created_by == 802 and tx.created_by_name == "Sardor A."
        await add_cash_transaction(db, 40_000, source_type="expense", session_id=sess.id, created_by=801)

        rep = await get_staff_report(db, today_iso(), today_iso())
        by_id = {r["user_id"]: r for r in rep["staff"]}
        olim, sardor, unknown = by_id[801], by_id[802], by_id[None]
        assert olim["name"] == "Olimjon kassir" and olim["role"] == "kassir"
        assert (olim["nakladnoy_count"], olim["nakladnoy_total"]) == (2, 1_600_000)
        assert olim["by_method"]["cash"]["count"] == 2  # debt was paid -> no longer counted as debt
        assert olim["cash_ops"]["expense"] == {"count": 1, "total": 40_000}
        assert sardor["name"] == "Sardor A."  # latest Telegram name wins
        assert (sardor["debts_paid_count"], sardor["debts_paid_total"]) == (1, 600_000)
        assert sardor["cash_ops"]["main"] == {"count": 1, "total": 3_000_000}
        assert unknown["nakladnoy_count"] == 1
        assert rep["staff"][-1]["user_id"] is None
        assert rep["totals"]["nakladnoy_count"] == 3

        text = render_staff_report_text("Bugun", rep)
        assert "Olimjon kassir" in text and "Qarz to'ladi: <b>1 ta</b>" in text

        s = await compute_session_summary(db, sess.id)
        assert "— Sardor A." in render_status_text(s)

        # Turning a paid nakladnoy back into debt clears the payer.
        from database.crud import mark_nakladnoy_as_debt
        await mark_nakladnoy_as_debt(db, p2.id)
        await db.refresh(p2)
        assert p2.paid_by is None and p2.paid_by_name is None

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_session_excel_has_origin_day_and_staff_columns(tmp_path: Path) -> None:
    """Shift Excel: which day an old debt came from, who sent / paid it, who entered cash ops."""
    import io

    from openpyxl import load_workbook

    from database.crud import mark_nakladnoy_as_paid
    from services.excel_export import build_session_excel

    async def scenario(db: AsyncSession) -> None:
        s1 = await get_or_create_open_session(db, report_date="2026-11-20")
        old = await create_pending_nakladnoy(
            db, "NAFIS", 1_000_000, session_id=s1.id, created_by=901, created_by_name="Olimjon"
        )
        await confirm_nakladnoy(db, old.id, is_debt=True)
        await close_cash_session(db, s1.id, actual_counted_cash=0)

        s2 = await get_or_create_open_session(db, report_date="2026-11-21")
        await add_cash_transaction(
            db, 2_000_000, source_type="main", session_id=s2.id, created_by=902, created_by_name="Sardor"
        )
        new = await create_pending_nakladnoy(
            db, "OMBOR", 300_000, session_id=s2.id, created_by=902, created_by_name="Sardor"
        )
        await confirm_nakladnoy(db, new.id)
        await mark_nakladnoy_as_paid(db, old.id, user_id=902)

        wb = load_workbook(io.BytesIO(build_session_excel(await compute_session_summary(db, s2.id))))
        nak = wb["Nakladnoylar"]
        hdr = [c.value for c in nak[3]]
        assert hdr[-3:] == ["Qaysi kun uchun", "Yubordi", "Qarzni to'ladi"]
        rows = {r[1]: r for r in nak.iter_rows(min_row=4, values_only=True) if r[0]}
        assert rows["NAFIS"][-3:] == ("20.11.2026 qarzi", "Olimjon", "Sardor")
        assert rows["OMBOR"][-3:] == ("Bugungi", "Sardor", None)
        cash = wb["Kirim va Qarzlar"]
        assert cash.cell(row=3, column=6).value == "Kiritdi"
        assert cash.cell(row=4, column=6).value == "Sardor"
        labels = [c.value for c in wb["Xulosa"]["A"] if c.value]
        assert "Pul qayerga ketdi" in labels
        assert any(str(v).strip().startswith("20.11.2026 kungi qarzlar (1 ta)") for v in labels)

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_remember_staff_name_fills_names_on_backfilled_rows(tmp_path: Path) -> None:
    """Rows recovered from the audit log carry only an id; the name appears once the user is seen."""
    from database.crud import _STAFF_NAME_SEEN, remember_staff_name

    async def scenario(db: AsyncSession) -> None:
        _STAFF_NAME_SEEN.pop(951, None)
        p = await create_pending_nakladnoy(db, "NAFIS", 500_000)
        await confirm_nakladnoy(db, p.id)
        p.created_by = 951
        p.paid_by = 951
        await db.commit()
        await remember_staff_name(db, 951, "Jasur Karimov")
        await db.refresh(p)
        assert (p.created_by_name, p.paid_by_name) == ("Jasur Karimov", "Jasur Karimov")

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_close_risk_rules_and_shift_staff_activity(tmp_path: Path) -> None:
    """Negative expected cash and big / round differences are flagged; staff list says who moved cash."""
    from bot.handlers.wallet_nakladnoy import render_shift_staff_lines
    from database.crud import assess_close_risk, mark_nakladnoy_as_paid, session_staff_activity

    async def scenario(db: AsyncSession) -> None:
        s1 = await get_or_create_open_session(db, report_date="2026-11-20")
        old = await create_pending_nakladnoy(db, "NAFIS", 400_000, session_id=s1.id, created_by=1, created_by_name="Olim")
        await confirm_nakladnoy(db, old.id, is_debt=True)
        await close_cash_session(db, s1.id, actual_counted_cash=0)

        s2 = await get_or_create_open_session(db, report_date="2026-11-21")
        p = await create_pending_nakladnoy(db, "OMBOR", 1_000_000, session_id=s2.id, created_by=2, created_by_name="Sardor")
        await confirm_nakladnoy(db, p.id)
        await mark_nakladnoy_as_paid(db, old.id, user_id=3)
        app_n = await create_pending_nakladnoy(
            db, "LURPAK", 0, session_id=s2.id, created_by=2, created_by_name="Sardor (ilova)"
        )
        await confirm_nakladnoy(db, app_n.id)
        sm = await compute_session_summary(db, s2.id)
        assert sm.expected_cash == -1_400_000  # no "Pul oldim" entered yet
        w = assess_close_risk(sm, 0)
        assert any("manfiy" in x for x in w) and any("Farq katta" in x for x in w)

        await add_cash_transaction(db, 2_000_000, source_type="main", session_id=s2.id, created_by=2, created_by_name="Sardor")
        sm = await compute_session_summary(db, s2.id)
        assert sm.expected_cash == 600_000
        assert assess_close_risk(sm, 600_000) == []
        assert assess_close_risk(sm, 560_000) == []  # small shortage: no second confirmation
        w = assess_close_risk(sm, 1_600_000)  # +1 000 000 exactly: big and round
        assert len(w) == 2 and "yumaloq" in w[1]

        staff = {r["name"]: r for r in session_staff_activity(sm)}
        assert staff["Sardor"]["nakladnoy_count"] == 2 and staff["Sardor"]["cash_in"] == 2_000_000
        assert "Sardor (ilova)" not in staff  # app and bot entries are one person
        # Old debt paid today is attributed to whoever paid it, not the original sender.
        assert "Olim" not in staff
        payer = next(n for n in staff if n not in ("Sardor",))
        assert staff[payer]["nakladnoy_total"] == 400_000
        assert any("Sardor" in ln for ln in render_shift_staff_lines(sm))

    asyncio.run(_run_with_db(tmp_path, scenario))


def test_api_close_day_preview_and_risk_confirmation(tmp_path: Path, monkeypatch) -> None:
    """The app previews the close; a risky close is refused (409) unless confirm_risk=true."""
    import httpx
    import api.app as api_app_mod
    import api.auth as api_auth_mod
    from bot.auth import clear_role_cache
    from config import get_settings

    monkeypatch.setenv("BOT_TOKEN", "987654:TEST_BOT_CLOSE_RISK")
    monkeypatch.setenv("ADMIN_IDS", "111")
    get_settings.cache_clear()
    clear_role_cache()

    async def scenario() -> None:
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{(tmp_path / 'close_risk.db').as_posix()}")
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_app_mod, "get_bot", lambda: None)
        api_auth_mod.clear_auth_memory_state()
        try:
            await init_db(engine_override=eng, session_maker_override=maker)
            async with maker() as db:
                tok, _ = await api_auth_mod.issue_api_token(db, user_id=111, device_name="Pytest close")
            h = {"Authorization": f"Bearer {tok}"}
            app = api_app_mod.create_api_app()
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
                r = await c.post("/cash", json={"amount": 1_000_000, "source_type": "main"}, headers=h)
                assert r.status_code == 200

                pv = (await c.post("/day/close/preview", json={"actual_counted_cash": 1_000_000}, headers=h)).json()
                assert pv["expected_cash"] == 1_000_000 and pv["difference"] == 0 and pv["warnings"] == []
                assert pv["staff"] and pv["staff"][0]["cash_in"] == 1_000_000

                pv = (await c.post("/day/close/preview", json={"actual_counted_cash": 3_000_000}, headers=h)).json()
                assert pv["difference"] == 2_000_000 and len(pv["warnings"]) == 2

                r = await c.post("/day/close", json={"actual_counted_cash": 3_000_000}, headers=h)
                assert r.status_code == 409 and "Farq katta" in r.json()["detail"]

                r = await c.post(
                    "/day/close", json={"actual_counted_cash": 3_000_000, "confirm_risk": True}, headers=h
                )
                assert r.status_code == 200 and r.json()["difference"] == 2_000_000
        finally:
            await eng.dispose()

    try:
        asyncio.run(scenario())
    finally:
        clear_role_cache()
        get_settings.cache_clear()


def test_webhook_pinned_ip_is_sent_and_restored_by_watchdog(monkeypatch) -> None:
    """Stale DNS must not misroute updates: the IP is pinned and the watchdog re-pins it."""
    import types

    import pytest

    import main as main_mod

    url = "https://hisobchi.example.uz/tg/webhook"
    calls: list = []

    class FakeBot:
        info_ip = "203.0.113.9"

        async def set_webhook(self, u, **kw):
            calls.append((u, kw))

        async def get_webhook_info(self):
            return types.SimpleNamespace(
                url=url, ip_address=self.info_ip, last_error_date=None,
                last_error_message=None, pending_update_count=0,
            )

    settings = types.SimpleNamespace(TELEGRAM_WEBHOOK_IP=" 203.0.113.5 ")
    monkeypatch.setattr(main_mod, "get_settings", lambda: settings)

    async def one_watchdog_pass(bot) -> None:
        naps = 0

        async def fake_sleep(_sec):
            nonlocal naps
            naps += 1
            if naps > 1:
                raise asyncio.CancelledError

        with monkeypatch.context() as m:
            m.setattr(main_mod.asyncio, "sleep", fake_sleep)
            with pytest.raises(asyncio.CancelledError):
                await main_mod._webhook_watchdog(bot, url, ["message"])

    bot = FakeBot()
    asyncio.run(one_watchdog_pass(bot))
    assert [(u, kw["ip_address"], kw["drop_pending_updates"]) for u, kw in calls] == [(url, "203.0.113.5", False)]

    calls.clear()
    bot.info_ip = "203.0.113.5"
    asyncio.run(one_watchdog_pass(bot))
    assert calls == []

    settings.TELEGRAM_WEBHOOK_IP = ""
    bot.info_ip = "203.0.113.9"
    asyncio.run(one_watchdog_pass(bot))
    assert calls == []
    asyncio.run(main_mod._set_webhook_with_retry(bot, url, ["message"]))
    assert calls[0][1]["ip_address"] is None


def test_telegram_webhook_endpoint_checks_secret_and_feeds_dispatcher(tmp_path: Path, monkeypatch) -> None:
    """Webhook mode: only Telegram (with the secret header) can push updates; they reach the dispatcher."""
    import httpx
    import api.app as api_app_mod
    import api.deps as deps
    from aiogram import Bot, Dispatcher, Router
    from aiogram.types import Message
    from bot.auth import clear_role_cache
    from config import get_settings

    monkeypatch.setenv("BOT_TOKEN", "123456:TEST_WEBHOOK_TOKEN")
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "")
    get_settings.cache_clear()
    clear_role_cache()

    async def scenario() -> None:
        seen: list[str] = []
        done = asyncio.Event()
        dp = Dispatcher()
        r = Router()

        @r.message()
        async def _echo(message: Message) -> None:
            seen.append(message.text or "")
            done.set()

        dp.include_router(r)
        bot = Bot("123456:TEST_WEBHOOK_TOKEN")
        app = api_app_mod.create_api_app()
        upd = {
            "update_id": 1,
            "message": {
                "message_id": 5,
                "date": 1764900000,
                "chat": {"id": 42, "type": "private"},
                "from": {"id": 42, "is_bot": False, "first_name": "Ali"},
                "text": "salom",
            },
        }
        secret = deps.telegram_webhook_secret()
        assert len(secret) == 64 and secret == deps.telegram_webhook_secret()
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
                deps.set_bot(None)
                deps.set_dispatcher(None)
                r1 = await c.post("/tg/webhook", json=upd, headers={"X-Telegram-Bot-Api-Secret-Token": secret})
                assert r1.status_code == 503  # bot not started yet -> Telegram retries later

                deps.set_bot(bot)
                deps.set_dispatcher(dp)
                assert (await c.post("/tg/webhook", json=upd)).status_code == 403
                bad = {"X-Telegram-Bot-Api-Secret-Token": "wrong"}
                assert (await c.post("/tg/webhook", json=upd, headers=bad)).status_code == 403

                ok = await c.post("/tg/webhook", json=upd, headers={"X-Telegram-Bot-Api-Secret-Token": secret})
                assert ok.status_code == 200 and ok.json() == {"ok": True}
                await asyncio.wait_for(done.wait(), 5)
                assert seen == ["salom"]

                junk = await c.post(
                    "/tg/webhook", content=b"not json", headers={"X-Telegram-Bot-Api-Secret-Token": secret}
                )
                assert junk.status_code == 200
        finally:
            deps.set_bot(None)
            deps.set_dispatcher(None)
            await bot.session.close()

    try:
        asyncio.run(scenario())
    finally:
        clear_role_cache()
        get_settings.cache_clear()


def test_settled_later_debt_preserved_on_origin_session_and_backfilled(tmp_path):
    """Debts from Dec 2 paid on Dec 3 remain visible on Dec 2 as settled-later without changing Dec 2 cash."""
    from database.crud import (
        add_cash_transaction,
        close_cash_session,
        compute_session_summary,
        confirm_nakladnoy,
        create_pending_nakladnoy,
        get_or_create_open_session,
        mark_nakladnoy_as_debt,
        mark_nakladnoy_as_paid,
    )
    from database.models import NakladnoyPayment
    from database.session import upgrade_existing_schema
    from api.app import _serialize_session_nakladnoys

    async def scenario():
        db_file = tmp_path / "settled_later.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        try:
            async with maker() as db:
                s_dec2 = await get_or_create_open_session(db, report_date="2026-12-02")
                await add_cash_transaction(db, 1_000_000, source_type="main", session_id=s_dec2.id)
                p_cash = await create_pending_nakladnoy(db, "Bugungi Naqd", 300_000, session_id=s_dec2.id)
                await confirm_nakladnoy(db, p_cash.id, payment_method="cash")
                p_debt1 = await create_pending_nakladnoy(db, "Mirzaolim", 1_375_000, session_id=s_dec2.id)
                c_debt1 = await confirm_nakladnoy(db, p_debt1.id, is_debt=True)
                p_debt2 = await create_pending_nakladnoy(db, "Legacy Backfill", 500_000, session_id=s_dec2.id)
                c_debt2 = await confirm_nakladnoy(db, p_debt2.id, is_debt=True)

                await close_cash_session(db, actual_counted_cash=700_000, session_id=s_dec2.id)

                # Day 2: 2026-12-03
                s_dec3 = await get_or_create_open_session(db, report_date="2026-12-03")
                await add_cash_transaction(db, 3_000_000, source_type="main", session_id=s_dec3.id)
                paid1, moved1 = await mark_nakladnoy_as_paid(db, c_debt1.id, payment_method="cash")
                assert moved1 is True
                assert paid1.origin_session_id == s_dec2.id
                assert paid1.session_id == s_dec3.id

                # Simulate pre-migration row where origin_session_id was NULL and only note had Qarz (...) to'landi
                legacy = await db.get(NakladnoyPayment, c_debt2.id)
                legacy.session_id = s_dec3.id
                legacy.origin_session_id = None
                legacy.is_debt = False
                legacy.payment_method = "cash"
                legacy.note = "Qarz (2026-12-02) to'landi"
                await db.commit()

            # Run idempotent schema upgrade + backfill
            async with eng.begin() as conn:
                await conn.run_sync(upgrade_existing_schema)

            async with maker() as db:
                sum_dec2 = await compute_session_summary(db, session_id=s_dec2.id)
                assert sum_dec2.expected_cash == 700_000.0
                assert len(sum_dec2.settled_later_nakladnoys) == 2
                assert sum_dec2.payment_breakdown["settled_later"]["count"] == 2
                assert sum_dec2.payment_breakdown["settled_later"]["total"] == 1_875_000.0
                ser_dec2 = _serialize_session_nakladnoys(sum_dec2)
                settled_outs = [x for x in ser_dec2 if x.is_settled_later_debt]
                assert len(settled_outs) == 2
                assert all(x.paid_on_date == "2026-12-03" for x in settled_outs)
                assert all(x.origin_date is None for x in settled_outs)

                sum_dec3 = await compute_session_summary(db, session_id=s_dec3.id)
                ser_dec3 = _serialize_session_nakladnoys(sum_dec3)
                old_outs = [x for x in ser_dec3 if x.origin_date == "2026-12-02"]
                assert len(old_outs) == 2
                assert all(x.paid_on_date == "2026-12-03" and not x.is_settled_later_debt for x in old_outs)

                # Reverting paid1 back to unpaid debt restores it to Dec 2's session
                reverted = await mark_nakladnoy_as_debt(db, c_debt1.id)
                assert reverted.session_id == s_dec2.id
                assert reverted.origin_session_id is None
                assert reverted.is_debt is True
        finally:
            await eng.dispose()

    asyncio.run(scenario())


def test_qassob_prixod_exact_dec6_mapping_excel_and_group_toggle(tmp_path, monkeypatch):
    """Verify 1-to-1 YesPOS SKU consolidation, Russian words, .xlsx output, and group auto-read ON/OFF."""
    import io
    import openpyxl
    from types import SimpleNamespace
    from services.qassob_prixod import (
        DEFAULT_YESPOS_RAW_MEAT,
        build_qassob_prixod_excel,
        build_qassob_result_from_payload,
        format_qassob_written_report,
        int_to_russian_words,
    )
    import bot.handlers.qassob_prixod as qassob_handler
    from database.crud import get_app_setting, set_app_setting, set_group_config

    # 1. Exact Dec 6, 2026 raw spreadsheet rows (25 active cells -> 21 consolidated YesPOS SKUs)
    dec6_payload = {
        "is_butcher_table": True,
        "report_date": "06.12.2026",
        "mol_total_kg": 138.7,
        "mol_total_sum": 21_755_200,
        "qoy_total_kg": 100.3,
        "qoy_total_sum": 16_934_500,
        "grand_total_sum": 38_689_700,
        "rows": [
            {"animal": "mol", "section": "qovurga", "raw_name": "sarpanja laxm", "qty_kg": 25.8, "unit_cost": 183000, "line_total": 4721400},
            {"animal": "mol", "section": "qovurga", "raw_name": "sarpanja suyakli", "qty_kg": 15.3, "unit_cost": 150000, "line_total": 2295000},
            {"animal": "mol", "section": "qovurga", "raw_name": "atxot qiymaga", "qty_kg": 3.5, "unit_cost": 160000, "line_total": 560000},
            {"animal": "mol", "section": "qovurga", "raw_name": "ragu", "qty_kg": 2.5, "unit_cost": 20000, "line_total": 50000},
            {"animal": "mol", "section": "qol", "raw_name": "laxm", "qty_kg": 25.0, "unit_cost": 183000, "line_total": 4575000},
            {"animal": "mol", "section": "qol", "raw_name": "kachalka", "qty_kg": 5.7, "unit_cost": 160000, "line_total": 912000},
            {"animal": "mol", "section": "qol", "raw_name": "matalshka", "qty_kg": 3.8, "unit_cost": 95000, "line_total": 361000},
            {"animal": "mol", "section": "qol", "raw_name": "suyak ilik", "qty_kg": 4.5, "unit_cost": 30000, "line_total": 135000},
            {"animal": "mol", "section": "son", "raw_name": "ichki son", "qty_kg": 8.7, "unit_cost": 183000, "line_total": 1592100},
            {"animal": "mol", "section": "son", "raw_name": "tashqi son", "qty_kg": 11.5, "unit_cost": 183000, "line_total": 2104500},
            {"animal": "mol", "section": "son", "raw_name": "kors", "qty_kg": 4.8, "unit_cost": 183000, "line_total": 878400},
            {"animal": "mol", "section": "son", "raw_name": "yablochka", "qty_kg": 7.1, "unit_cost": 183000, "line_total": 1299300},
            {"animal": "mol", "section": "son", "raw_name": "kachalka", "qty_kg": 6.8, "unit_cost": 160000, "line_total": 1088000},
            {"animal": "mol", "section": "son", "raw_name": "matalishka", "qty_kg": 2.6, "unit_cost": 95000, "line_total": 247000},
            {"animal": "mol", "section": "son", "raw_name": "suyak ilik", "qty_kg": 3.2, "unit_cost": 30000, "line_total": 96000},
            {"animal": "mol", "section": "son", "raw_name": "dum", "qty_kg": 1.5, "unit_cost": 155000, "line_total": 232500},
            {"animal": "mol", "section": "son", "raw_name": "jigar", "qty_kg": 6.4, "unit_cost": 95000, "line_total": 608000},
            {"animal": "qoy", "section": "qoy", "raw_name": "dumba", "qty_kg": 20.7, "unit_cost": 135000, "line_total": 2794500},
            {"animal": "qoy", "section": "qoy", "raw_name": "qo'l", "qty_kg": 14.5, "unit_cost": 180000, "line_total": 2610000},
            {"animal": "qoy", "section": "qoy", "raw_name": "son", "qty_kg": 30.3, "unit_cost": 180000, "line_total": 5454000},
            {"animal": "qoy", "section": "qoy", "raw_name": "biqin", "qty_kg": 6.5, "unit_cost": 180000, "line_total": 1170000},
            {"animal": "qoy", "section": "qoy", "raw_name": "bo'yin", "qty_kg": 10.2, "unit_cost": 180000, "line_total": 1836000},
            {"animal": "qoy", "section": "qoy", "raw_name": "kareyka", "qty_kg": 9.7, "unit_cost": 180000, "line_total": 1746000},
            {"animal": "qoy", "section": "qoy", "raw_name": "lenta", "qty_kg": 7.6, "unit_cost": 160000, "line_total": 1216000},
            {"animal": "qoy", "section": "qoy", "raw_name": "jigar", "qty_kg": 0.8, "unit_cost": 135000, "line_total": 108000},
        ],
    }

    res = build_qassob_result_from_payload(dec6_payload, catalog=dict(DEFAULT_YESPOS_RAW_MEAT))
    assert res.report_date == "2026-12-06"
    assert res.is_math_exact is True
    assert len(res.items) == 21
    assert res.total_kg == 239.0
    assert res.total_cost_sum == 38_689_700.0
    assert res.total_sale_sum == 39_872_200.0

    by_sku = {it.sku: it for it in res.items}
    assert by_sku["10560"].qty_kg == 16.0  # 3.5 + 5.7 + 6.8
    assert by_sku["10536"].qty_kg == 6.4   # 3.8 + 2.6
    assert by_sku["10184"].qty_kg == 7.7   # 4.5 + 3.2

    assert (
        int_to_russian_words(38_689_700)
        == "Тридцать Восемь Миллионов Шестьсот Восемьдесят Девять Тысяч Семьсот"
    )

    txt = format_qassob_written_report(res, html_mode=False)
    assert "10562" in txt and "10560" in txt and "38 689 700" in txt

    xlsx_bytes = build_qassob_prixod_excel(res, order_number="15017")
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    assert wb.sheetnames == ["Sheet1"]
    ws = wb["Sheet1"]
    assert [ws.cell(1, c).value for c in range(1, 7)] == [
        "Nomi",
        "O'lchovBirlik",
        "Barcode",
        "Narxi",
        "KelishNarxi",
        "Soni",
    ]
    assert ws.max_column == 6
    assert ws.max_row == 22  # 1 header + 21 consolidated SKUs
    assert ws["B2"].value == "Kg"
    assert (ws["C2"].value or "") == ""  # default barcode is empty
    wb_bc = openpyxl.load_workbook(
        io.BytesIO(build_qassob_prixod_excel(res, order_number="15017", include_barcode=True))
    )
    assert isinstance(wb_bc["Sheet1"]["C2"].value, int) and wb_bc["Sheet1"]["C2"].value > 0
    sheet_qty_sum = round(sum(float(ws.cell(r, 6).value) for r in range(2, 23)), 3)
    sheet_cost_sum = round(sum(float(ws.cell(r, 5).value) * float(ws.cell(r, 6).value) for r in range(2, 23)), 2)
    sheet_sale_sum = round(sum(float(ws.cell(r, 4).value) * float(ws.cell(r, 6).value) for r in range(2, 23)), 2)
    assert sheet_qty_sum == 239.0
    assert sheet_cost_sum == 38_689_700.0
    assert sheet_sale_sum == 39_872_200.0

    # 2. Verify group auto-read toggle ON vs OFF
    async def scenario():
        db_file = tmp_path / "qassob_toggle.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(qassob_handler, "async_session_maker", maker)
        try:
            async with maker() as db:
                await set_group_config(db, "qassob", -100777888, "Qassoblar Guruhi")
                assert await get_app_setting(db, "qassob_group_auto_read", "on") == "on"

            replies = []
            deleted_msgs = []
            docs = []

            async def fake_download(_msg):
                return b"fake_jpg_bytes"

            async def fake_extract(_bytes):
                return True, res

            monkeypatch.setattr(qassob_handler, "_download_message_image_bytes", fake_download)
            monkeypatch.setattr(qassob_handler, "extract_qassob_prixod_from_image", fake_extract)

            class FakeStatusMsg:
                def __init__(self, text):
                    self.text = text

                async def delete(self):
                    deleted_msgs.append(self.text)

            class FakeGroupMsg:
                def __init__(self, chat_id):
                    self.chat = SimpleNamespace(id=chat_id, type="supergroup")
                    self.photo = [SimpleNamespace(file_id="ph1")]
                    self.document = None

                async def reply(self, text, parse_mode=None, reply_markup=None):
                    replies.append(text)
                    return FakeStatusMsg(text)

                async def reply_document(self, doc, caption="", parse_mode=None, reply_markup=None):
                    docs.append((doc.filename, caption))

            # Auto-read ON -> replies with "qabul qilindi, jarayonda...", deletes it, then sends written list + .xlsx
            await qassob_handler.handle_qassob_group_photo(FakeGroupMsg(-100777888))
            assert len(replies) == 2 and "qabul qilindi, jarayonda" in replies[0].lower()
            assert len(deleted_msgs) == 1 and "qabul qilindi, jarayonda" in deleted_msgs[0].lower()
            assert len(docs) == 1
            assert docs[0][0] == "Qassob_Prixod_2026-12-06.xlsx"

            # Excel OFF -> replies with written list ONLY (no .xlsx)
            async with maker() as db:
                await set_app_setting(db, "qassob_excel_enabled", "off")
            await qassob_handler.handle_qassob_group_photo(FakeGroupMsg(-100777888))
            assert len(replies) == 4 and len(docs) == 1

            # Matn OFF + Excel ON -> replies with status ack (deleted) + .xlsx ONLY (no written report)
            async with maker() as db:
                await set_app_setting(db, "qassob_text_enabled", "off")
                await set_app_setting(db, "qassob_excel_enabled", "on")
            await qassob_handler.handle_qassob_group_photo(FakeGroupMsg(-100777888))
            assert len(replies) == 5 and len(docs) == 2

            # Auto-read OFF -> does nothing
            async with maker() as db:
                await set_app_setting(db, "qassob_group_auto_read", "off")
            await qassob_handler.handle_qassob_group_photo(FakeGroupMsg(-100777888))
            assert len(replies) == 5 and len(docs) == 2
        finally:
            await eng.dispose()

    asyncio.run(scenario())


def test_norin_prixod_stickers_editable_costs_ledger_and_group_toggle(tmp_path, monkeypatch):
    """Verify Norin PLU 77/78 ignores sticker retail price, applies editable kelish tani, accumulates daily stickers, and obeys ON/OFF toggle."""
    import io
    import openpyxl
    from types import SimpleNamespace
    from services.norin_prixod import (
        build_norin_prixod_excel,
        build_norin_result,
        clear_norin_day_entries,
        format_norin_written_report,
        get_norin_cost_prices,
        parse_norin_stickers_payload,
        save_norin_stickers_and_load_day,
        set_norin_cost_price,
    )
    import bot.handlers.norin_prixod as norin_handler
    from database.crud import set_app_setting, set_group_config

    # 1. Verify notebook 4-sticker batch (03.12.2026): sticker retail price 125,000 is IGNORED; kelish tani 110,000 is used!
    nb_payload = {
        "is_norin_sticker": True,
        "stickers": [
            {"kind": "ot", "plu": "77", "sticker_date": "03-12-2026", "weight_kg": 5.310, "sticker_unit_price": 125000, "sticker_total_price": 663750},
            {"kind": "ot", "plu": "77", "sticker_date": "03-12-2026", "weight_kg": 5.835, "sticker_unit_price": 125000, "sticker_total_price": 729375},
            {"kind": "ot", "plu": "77", "sticker_date": "03-12-2026", "weight_kg": 5.425, "sticker_unit_price": 125000, "sticker_total_price": 678125},
            {"kind": "ot", "plu": "77", "sticker_date": "03-12-2026", "weight_kg": 5.290, "sticker_unit_price": 125000, "sticker_total_price": 661250},
        ],
    }
    nb_stickers, nb_warns = parse_norin_stickers_payload(nb_payload)
    assert len(nb_stickers) == 4 and nb_warns == []
    nb_res = build_norin_result(nb_stickers, ot_cost_per_kg=110_000, mol_cost_per_kg=125_000)
    assert nb_res.report_date == "2026-12-03"
    assert nb_res.total_kg == 21.86
    assert nb_res.total_cost_sum == 2_404_600.0  # 21.860 * 110,000 (NOT 21.860 * 125,000!)

    xlsx_bytes = build_norin_prixod_excel(nb_res)
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    assert wb.sheetnames == ["Sheet1"]
    ws_n = wb["Sheet1"]
    assert [ws_n.cell(1, c).value for c in range(1, 7)] == [
        "Nomi",
        "O'lchovBirlik",
        "Barcode",
        "Narxi",
        "KelishNarxi",
        "Soni",
    ]
    assert ws_n.max_column == 6 and ws_n.max_row == 2
    assert ws_n["A2"].value == "Norin ot go'shti"
    assert ws_n["B2"].value == "Kg"
    assert (ws_n["C2"].value or "") == ""  # default barcode is empty
    assert ws_n["D2"].value == 125000
    assert ws_n["E2"].value == 110000
    assert ws_n["F2"].value == 21.86
    wb_nbc = openpyxl.load_workbook(io.BytesIO(build_norin_prixod_excel(nb_res, include_barcode=True)))
    assert wb_nbc["Sheet1"]["C2"].value == 10783

    # 2. Verify DB editable costs, daily multi-photo accumulation, duplicate photo dedup, and group ON/OFF toggle
    async def scenario():
        db_file = tmp_path / "norin_test.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(norin_handler, "async_session_maker", maker)
        try:
            async with maker() as db:
                ot0, mol0 = await get_norin_cost_prices(db)
                assert ot0 == 110_000.0 and mol0 == 125_000.0

                # Update purchase cost prices
                ot1, mol1 = await set_norin_cost_price(db, "ot", 115_000)
                ot2, mol2 = await set_norin_cost_price(db, "mol", 130_000)
                assert ot2 == 115_000.0 and mol2 == 130_000.0

                # Restore to 110k / 125k and test multi-photo accumulation on 2026-12-08
                await set_norin_cost_price(db, "ot", 110_000)
                await set_norin_cost_price(db, "mol", 125_000)
                await set_group_config(db, "norin", -100888999, "Norin Guruhi")

                mol_stickers, _ = parse_norin_stickers_payload({
                    "is_norin_sticker": True,
                    "stickers": [
                        {"kind": "mol", "plu": "78", "sticker_date": "08-12-2026", "weight_kg": 3.135, "sticker_unit_price": 150000, "sticker_total_price": 470250},
                        {"kind": "mol", "plu": "78", "sticker_date": "08-12-2026", "weight_kg": 4.075, "sticker_unit_price": 150000, "sticker_total_price": 611250},
                    ],
                })
                ot_stickers, _ = parse_norin_stickers_payload({
                    "is_norin_sticker": True,
                    "stickers": [
                        {"kind": "ot", "plu": "77", "sticker_date": "08-12-2026", "weight_kg": 7.710, "sticker_unit_price": 125000, "sticker_total_price": 963750},
                    ],
                })

                d1, dup1 = await save_norin_stickers_and_load_day(db, -100888999, mol_stickers, photo_unique_id="u_mol1")
                assert len(d1) == 2 and dup1 is False
                # Re-sending exact same photo_unique_id does not double-count
                d1_dup, dup2 = await save_norin_stickers_and_load_day(db, -100888999, mol_stickers, photo_unique_id="u_mol1")
                assert len(d1_dup) == 2 and dup2 is True
                # Adding second photo (Ot 7.710 kg) accumulates into 08-12-2026 daily total
                d2, dup3 = await save_norin_stickers_and_load_day(db, -100888999, ot_stickers, photo_unique_id="u_ot1")
                assert len(d2) == 3 and dup3 is False

                day_res = build_norin_result(d2, ot_cost_per_kg=110_000, mol_cost_per_kg=125_000)
                assert day_res.total_kg == 14.92
                assert day_res.total_cost_sum == 1_749_350.0  # 7.210*125000 (901250) + 7.710*110000 (848100)
                txt = format_norin_written_report(day_res, html_mode=False)
                assert "1 749 350" in txt and "10783" in txt and "11045" in txt

                removed = await clear_norin_day_entries(db, -100888999, "2026-12-08")
                assert removed == 3

                # Group auto-read toggle OFF skips handler cleanly
                await set_app_setting(db, "norin_group_auto_read", "off")

            called = []

            async def fake_process(msgs, *, is_group, state=None):
                called.append(len(msgs))

            monkeypatch.setattr(norin_handler, "_process_norin_messages", fake_process)
            fake_msg = SimpleNamespace(
                chat=SimpleNamespace(id=-100888999, type="supergroup"),
                photo=[SimpleNamespace(file_id="p1", file_unique_id="u1")],
                document=None,
                media_group_id=None,
            )
            await norin_handler.handle_norin_group_photo(fake_msg)
            assert called == []

            async with maker() as db:
                await set_app_setting(db, "norin_group_auto_read", "on")
            await norin_handler.handle_norin_group_photo(fake_msg)
            assert called == [1]

            # Verify _IsBoundQassobGroup does NOT match the Norin group (regression for router shadowing)
            import bot.handlers.qassob_prixod as qassob_handler
            monkeypatch.setattr(qassob_handler, "async_session_maker", maker)
            assert await qassob_handler._IsBoundQassobGroup()(fake_msg) is False
            assert await norin_handler._IsBoundNorinGroup()(fake_msg) is True

            # Verify group processing sends "qabul qilindi, jarayonda...", deletes it, and replies with report + .xlsx
            norin_replies = []
            norin_deleted = []
            norin_docs = []

            async def fake_norin_dl(_msg):
                return b"fake_norin_jpg", "u_norin_status_1"

            async def fake_norin_ocr(_bytes):
                return True, mol_stickers, []

            monkeypatch.setattr(norin_handler, "_download_image_with_uid", fake_norin_dl)
            monkeypatch.setattr(norin_handler, "extract_norin_stickers_from_image", fake_norin_ocr)

            class FakeNorinStatus:
                def __init__(self, text):
                    self.text = text

                async def delete(self):
                    norin_deleted.append(self.text)

            class FakeNorinGroupMsg:
                def __init__(self):
                    self.chat = SimpleNamespace(id=-100888999, type="supergroup")
                    self.photo = [SimpleNamespace(file_id="p1", file_unique_id="u_norin_status_1")]
                    self.document = None
                    self.media_group_id = None

                async def reply(self, text, parse_mode=None, reply_markup=None):
                    norin_replies.append(text)
                    return FakeNorinStatus(text)

                async def reply_document(self, doc, caption="", parse_mode=None, reply_markup=None):
                    norin_docs.append((doc.filename, caption))

            monkeypatch.undo()
            monkeypatch.setattr(norin_handler, "async_session_maker", maker)
            monkeypatch.setattr(norin_handler, "_download_image_with_uid", fake_norin_dl)
            monkeypatch.setattr(norin_handler, "extract_norin_stickers_from_image", fake_norin_ocr)
            # Default Norin Excel is OFF -> sends written report ONLY (no .xlsx)
            await norin_handler.handle_norin_group_photo(FakeNorinGroupMsg())
            assert len(norin_replies) == 2 and "qabul qilindi, jarayonda" in norin_replies[0].lower()
            assert len(norin_deleted) == 1 and "qabul qilindi, jarayonda" in norin_deleted[0].lower()
            assert len(norin_docs) == 0

            # Excel ON + Matn ON -> sends written report + .xlsx
            async with maker() as db:
                await set_app_setting(db, "norin_excel_enabled", "on")
            await norin_handler.handle_norin_group_photo(FakeNorinGroupMsg())
            assert len(norin_replies) == 4 and len(norin_docs) == 1
            assert norin_docs[0][0] == "Norin_Prixod_2026-12-08.xlsx"

            # Matn OFF + Excel ON -> sends status ack (deleted) + .xlsx ONLY
            async with maker() as db:
                await set_app_setting(db, "norin_text_enabled", "off")
            await norin_handler.handle_norin_group_photo(FakeNorinGroupMsg())
            assert len(norin_replies) == 5 and len(norin_docs) == 2

            # Verify 3-sticker Ot photo (5.820 + 5.750 + 5.655 = 17.225 kg) NEVER doubles on repeat photo
            # and attaches the "🔄 Qayta hisoblash" button which recalculates with latest kelish tani.
            async with maker() as db:
                await set_app_setting(db, "norin_text_enabled", "on")
                await set_app_setting(db, "norin_excel_enabled", "off")
                await set_norin_cost_price(db, "ot", 110_000)

            three_ot = parse_norin_stickers_payload(
                {
                    "is_norin_sticker": True,
                    "stickers": [
                        {"kind": "ot", "plu": "77", "sticker_date": "09-12-2026", "weight_kg": 5.820},
                        {"kind": "ot", "plu": "77", "sticker_date": "09-12-2026", "weight_kg": 5.750},
                        {"kind": "ot", "plu": "77", "sticker_date": "09-12-2026", "weight_kg": 5.655},
                    ],
                }
            )[0]

            async def fake_three_ot_ocr(_bytes):
                return True, three_ot, []

            monkeypatch.setattr(norin_handler, "extract_norin_stickers_from_image", fake_three_ot_ocr)
            recalc_kbs = []
            orig_reply_fn = FakeNorinGroupMsg.reply

            async def capture_reply(self, text, parse_mode=None, reply_markup=None):
                recalc_kbs.append(reply_markup)
                return await orig_reply_fn(self, text, parse_mode=parse_mode, reply_markup=reply_markup)

            monkeypatch.setattr(FakeNorinGroupMsg, "reply", capture_reply)
            await norin_handler.handle_norin_group_photo(FakeNorinGroupMsg())
            await norin_handler.handle_norin_group_photo(FakeNorinGroupMsg())
            assert "17.225 kg" in norin_replies[-1] and "1 894 750" in norin_replies[-1]
            assert "34.45" not in norin_replies[-1]
            assert recalc_kbs[-1].inline_keyboard[0][0].callback_data == "norin:recalc"

            # Tap "🔄 Qayta hisoblash" after updating Ot kelish tani to 120 000 -> edits in place to 2 067 000
            async with maker() as db:
                await set_norin_cost_price(db, "ot", 120_000)

            edited_texts = []
            cb_answers = []

            async def fake_dl_by_id(_bot, _fid):
                return b"fake_norin_jpg"

            monkeypatch.setattr(norin_handler, "_download_by_file_id", fake_dl_by_id)

            class FakeRecalcMsg:
                def __init__(self):
                    self.chat = SimpleNamespace(id=-100888999, type="supergroup")
                    self.message_id = 9001
                    self.text = norin_replies[-1]
                    self.html_text = norin_replies[-1]
                    self.bot = SimpleNamespace()
                    self.reply_to_message = FakeNorinGroupMsg()

                async def edit_text(self, text, parse_mode=None, reply_markup=None):
                    edited_texts.append((text, reply_markup))

            class FakeCb:
                def __init__(self):
                    self.data = "norin:recalc"
                    self.message = FakeRecalcMsg()

                async def answer(self, text="", show_alert=False):
                    cb_answers.append(text)

            await norin_handler.cb_norin_recalc(FakeCb())
            assert len(edited_texts) == 2
            assert "17.225 kg" in edited_texts[-1][0] and "2 067 000" in edited_texts[-1][0]
            assert edited_texts[-1][1].inline_keyboard[0][0].callback_data == "norin:recalc"
        finally:
            await eng.dispose()

    asyncio.run(scenario())


def test_ombor_prixod_exact_nak953_mapping_excel_and_group_toggle(tmp_path, monkeypatch):
    """Verify OKA Ombor Rulet NAK-953 29/29 SKU mapping, Kg/Dona units, 1-to-1 YesPOS .xlsx, and group/excel toggles."""
    import io
    import openpyxl
    from types import SimpleNamespace
    from services.ombor_prixod import (
        DEFAULT_YESPOS_OMBOR_CATALOG,
        build_ombor_prixod_excel,
        build_ombor_result_from_payload,
        format_ombor_written_report,
    )
    import bot.handlers.ombor_prixod as ombor_handler
    import bot.handlers.qassob_prixod as qassob_handler
    import bot.handlers.norin_prixod as norin_handler
    from database.crud import set_app_setting, set_group_config

    nak953_payload = {
        "is_ombor_invoice": True,
        "invoice_number": "NAK-953",
        "report_date": "2026-12-08",
        "supplier_name": "OKA",
        "branch_name": "IFTIXOR",
        "grand_total_sum": 68_206_550,
        "rows": [
            {"raw_name": "Tovuq qazi", "qty": 5.3, "unit_cost": 75000, "line_total": 397500},
            {"raw_name": "Sosiska sardelka", "qty": 12.3, "unit_cost": 75000, "line_total": 922500},
            {"raw_name": "Qarta go‘shtli", "qty": 10.7, "unit_cost": 170000, "line_total": 1819000},
            {"raw_name": "Ot kachalka/bo'yin rulet", "qty": 9.85, "unit_cost": 200000, "line_total": 1970000},
            {"raw_name": "Qo‘y to‘sh rulet", "qty": 16.5, "unit_cost": 250000, "line_total": 4125000},
            {"raw_name": "Tovuq tandir rulet", "qty": 14.95, "unit_cost": 103000, "line_total": 1539850},
            {"raw_name": 'Kurka "sharik"', "qty": 13.45, "unit_cost": 110000, "line_total": 1479500},
            {"raw_name": "Mol til press", "qty": 12.1, "unit_cost": 150000, "line_total": 1815000},
            {"raw_name": 'Qazi ichakli "pishgan"', "qty": 17.1, "unit_cost": 260000, "line_total": 4446000},
            {"raw_name": 'Holodes "OT"', "qty": 72, "unit_cost": 15000, "line_total": 1080000},
            {"raw_name": "Qazi qobiq ichakli 0.850", "qty": 14.14, "unit_cost": 260000, "line_total": 3676400},
            {"raw_name": "Qazi marmar", "qty": 12.1, "unit_cost": 280000, "line_total": 3388000},
            {"raw_name": "Qazi biqin", "qty": 14.3, "unit_cost": 280000, "line_total": 4004000},
            {"raw_name": "Mol tandir rulet", "qty": 13.4, "unit_cost": 300000, "line_total": 4020000},
            {"raw_name": "Mol + pishloq rulet", "qty": 14.8, "unit_cost": 245000, "line_total": 3626000},
            {"raw_name": "Mortadella fistashka", "qty": 4.15, "unit_cost": 117000, "line_total": 485550},
            {"raw_name": "Mol til vakum", "qty": 12.25, "unit_cost": 160000, "line_total": 1960000},
            {"raw_name": "Mol archa rulet", "qty": 11.85, "unit_cost": 240000, "line_total": 2844000},
            {"raw_name": "Mol rulet", "qty": 31.5, "unit_cost": 280000, "line_total": 8820000},
            {"raw_name": "Toy tarash rulet", "qty": 18.65, "unit_cost": 275000, "line_total": 5128750},
            {"raw_name": "Servelat dud.", "qty": 17.8, "unit_cost": 75000, "line_total": 1335000},
            {"raw_name": 'Kurka file "dudlangan"', "qty": 8.5, "unit_cost": 145000, "line_total": 1232500},
            {"raw_name": 'Kolbasa mol+kurka "dudlangan"', "qty": 12.2, "unit_cost": 125000, "line_total": 1525000},
            {"raw_name": 'Tovuq slitka "dudlangan"', "qty": 13.6, "unit_cost": 75000, "line_total": 1020000},
            {"raw_name": 'Sosiska tovuq "sirli"', "qty": 12.6, "unit_cost": 65000, "line_total": 819000},
            {"raw_name": 'Sosiska "sirli"', "qty": 5, "unit_cost": 117000, "line_total": 585000},
            {"raw_name": 'Sosiska "saryog‘li"', "qty": 12.15, "unit_cost": 117000, "line_total": 1421550},
            {"raw_name": "Sosiska", "qty": 12.75, "unit_cost": 107000, "line_total": 1364250},
            {"raw_name": 'Kolbasa qaynatma "saryog‘li"', "qty": 11.6, "unit_cost": 117000, "line_total": 1357200},
        ],
    }

    res = build_ombor_result_from_payload(nak953_payload, catalog=dict(DEFAULT_YESPOS_OMBOR_CATALOG))
    assert res.report_date == "2026-12-08"
    assert res.invoice_number == "NAK-953"
    assert res.is_math_exact is True
    assert res.warnings == []
    assert len(res.items) == 29
    assert res.total_cost_sum == 68_206_550.0
    assert res.total_dona == 72.0

    by_sku = {it.sku: it for it in res.items}
    assert by_sku["9"].qty == 9.85 and by_sku["9"].unit == "Kg"
    assert by_sku["10048"].qty == 72 and by_sku["10048"].unit == "Dona"
    assert by_sku["10446"].qty == 13.45
    assert by_sku["10710"].qty == 17.8
    assert by_sku["10043"].qty == 5

    txt = format_ombor_written_report(res, html_mode=False)
    assert "NAK-953" in txt and "68 206 550" in txt and "10048" in txt

    xlsx_bytes = build_ombor_prixod_excel(res)
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    assert wb.sheetnames == ["Sheet1"]
    ws = wb["Sheet1"]
    assert [ws.cell(1, c).value for c in range(1, 7)] == [
        "Nomi",
        "O'lchovBirlik",
        "Barcode",
        "Narxi",
        "KelishNarxi",
        "Soni",
    ]
    assert ws.max_column == 6 and ws.max_row == 30  # 1 header + 29 items
    assert all((ws.cell(r, 3).value or "") == "" for r in range(2, 31))  # default barcode is empty
    wb_obc = openpyxl.load_workbook(io.BytesIO(build_ombor_prixod_excel(res, include_barcode=True)))
    ws_obc = wb_obc["Sheet1"]
    holodes_row = [r for r in range(2, 31) if ws_obc.cell(r, 3).value == 10048][0]
    assert ws_obc.cell(holodes_row, 2).value == "Dona"
    assert ws_obc.cell(holodes_row, 3).value == 10048
    assert ws_obc.cell(holodes_row, 4).value == 20000
    assert ws_obc.cell(holodes_row, 5).value == 15000
    assert ws_obc.cell(holodes_row, 6).value == 72
    tovuq_qazi_row = [r for r in range(2, 31) if ws_obc.cell(r, 3).value == 10029][0]
    assert ws_obc.cell(tovuq_qazi_row, 2).value == "Kg"
    assert ws_obc.cell(tovuq_qazi_row, 4).value == 97000
    assert ws_obc.cell(tovuq_qazi_row, 5).value == 75000
    assert ws_obc.cell(tovuq_qazi_row, 6).value == 5.3

    async def scenario():
        db_file = tmp_path / "ombor_test.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(ombor_handler, "async_session_maker", maker)
        monkeypatch.setattr(qassob_handler, "async_session_maker", maker)
        monkeypatch.setattr(norin_handler, "async_session_maker", maker)
        try:
            async with maker() as db:
                await set_group_config(db, "ombor", -100666777, "Ombor Rulet Guruhi")

            replies = []
            deleted_msgs = []
            docs = []

            async def fake_dl(_msg):
                return b"fake_ombor_jpg"

            async def fake_ocr(_bytes):
                return True, res

            monkeypatch.setattr(ombor_handler, "_download_message_image_bytes", fake_dl)
            monkeypatch.setattr(ombor_handler, "extract_ombor_prixod_from_image", fake_ocr)

            class FakeStatus:
                def __init__(self, text):
                    self.text = text

                async def delete(self):
                    deleted_msgs.append(self.text)

            class FakeOmborMsg:
                def __init__(self):
                    self.chat = SimpleNamespace(id=-100666777, type="supergroup")
                    self.photo = [SimpleNamespace(file_id="ph_ombor")]
                    self.document = None

                async def reply(self, text, parse_mode=None, reply_markup=None):
                    replies.append(text)
                    return FakeStatus(text)

                async def reply_document(self, doc, caption="", parse_mode=None, reply_markup=None):
                    docs.append((doc.filename, caption))

            msg = FakeOmborMsg()
            # Filter isolation check
            assert await ombor_handler._IsBoundOmborGroup()(msg) is True
            assert await qassob_handler._IsBoundQassobGroup()(msg) is False
            assert await norin_handler._IsBoundNorinGroup()(msg) is False

            # Default ON + Excel ON -> ack + written report + .xlsx
            await ombor_handler.handle_ombor_group_photo(msg)
            assert len(replies) == 2 and "qabul qilindi, jarayonda" in replies[0].lower()
            assert len(deleted_msgs) == 1
            assert len(docs) == 1 and docs[0][0] == "Ombor_Prixod_2026-12-08_NAK-953.xlsx"

            # Excel OFF -> written report ONLY
            async with maker() as db:
                await set_app_setting(db, "ombor_excel_enabled", "off")
            await ombor_handler.handle_ombor_group_photo(msg)
            assert len(replies) == 4 and len(docs) == 1

            # Matn OFF + Excel ON -> status ack (deleted) + .xlsx ONLY (no written text)
            async with maker() as db:
                await set_app_setting(db, "ombor_text_enabled", "off")
                await set_app_setting(db, "ombor_excel_enabled", "on")
            await ombor_handler.handle_ombor_group_photo(msg)
            assert len(replies) == 5 and len(docs) == 2

            # Group auto-read OFF -> ignored
            async with maker() as db:
                await set_app_setting(db, "ombor_group_auto_read", "off")
            await ombor_handler.handle_ombor_group_photo(msg)
            assert len(replies) == 5 and len(docs) == 2
        finally:
            await eng.dispose()

    asyncio.run(scenario())


def test_group_unbind_and_leave_chat_flow(tmp_path, monkeypatch):
    """Verify bot group unbind supports keep vs leave_chat and protects shared groups."""
    from types import SimpleNamespace
    import bot.handlers.settings_groups as sg
    from database.crud import get_group_config, set_group_config

    async def scenario():
        db_file = tmp_path / "unbind_leave.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(sg, "async_session_maker", maker)
        monkeypatch.setattr(sg, "deny_if_unauthorized", lambda *_a, **_kw: asyncio.sleep(0, result=False))
        monkeypatch.setattr(sg, "get_bot_username", lambda _b: asyncio.sleep(0, result="hisobchi_test_bot"))
        try:
            async with maker() as db:
                await set_group_config(db, "qassob", -100111, "Qassob Guruhi")
                await set_group_config(db, "norin", -100222, "Norin Guruhi")
                # Shared chat across 2 roles
                await set_group_config(db, "ombor", -100333, "Shared Guruh")
                await set_group_config(db, "kassa", -100333, "Shared Guruh")

            left_chats = []
            answers = []

            class FakeBot:
                async def leave_chat(self, chat_id):
                    left_chats.append(chat_id)

            class FakeMsg:
                async def edit_text(self, *_a, **_kw):
                    pass

            def make_cb(data):
                async def _ans(text="", **_kw):
                    answers.append(text)
                return SimpleNamespace(
                    data=data,
                    bot=FakeBot(),
                    message=FakeMsg(),
                    from_user=SimpleNamespace(id=1),
                    answer=_ans,
                )

            # 1. keep -> removes qassob from DB without calling leave_chat
            await sg.cb_group_do_unbind(make_cb("grp:do_unbind:qassob:keep"))
            assert left_chats == []
            async with maker() as db:
                assert await get_group_config(db, "qassob") is None

            # 2. leave -> removes norin from DB AND calls leave_chat(-100222)
            await sg.cb_group_do_unbind(make_cb("grp:do_unbind:norin:leave"))
            assert left_chats == [-100222]
            async with maker() as db:
                assert await get_group_config(db, "norin") is None

            # 3. leave on shared chat -> removes ombor from DB but does NOT leave -100333 (kassa still bound)
            await sg.cb_group_do_unbind(make_cb("grp:do_unbind:ombor:leave"))
            assert left_chats == [-100222]
            async with maker() as db:
                assert await get_group_config(db, "ombor") is None
                assert await get_group_config(db, "kassa") is not None

            # 4. Manual bot add (even by anonymous admin) sends private DM picker to main admin(s), nothing in group
            dm_sent = []

            class FakeDmBot:
                async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None):
                    dm_sent.append((chat_id, text, reply_markup))

            async def _noop_sleep(*_a, **_kw):
                return None

            monkeypatch.setattr(sg.asyncio, "sleep", _noop_sleep)
            monkeypatch.setattr(sg, "get_settings", lambda: SimpleNamespace(admin_id_list=[999001]))
            sg._recently_bound_chats.clear()
            anon_evt = SimpleNamespace(
                chat=SimpleNamespace(id=-100444555, type="supergroup", title="Yangi Ombor Guruh"),
                from_user=SimpleNamespace(id=sg.ANONYMOUS_ADMIN_BOT_ID),
                old_chat_member=SimpleNamespace(status="left"),
                new_chat_member=SimpleNamespace(status="administrator"),
                bot=FakeDmBot(),
            )
            await sg.on_bot_added_to_group(anon_evt)
            assert len(dm_sent) == 1
            assert dm_sent[0][0] == 999001
            assert "-100444555" in dm_sent[0][1]
            kb_cbs = [row[0].callback_data for row in dm_sent[0][2].inline_keyboard]
            assert "grp:qbind:ombor:-100444555" in kb_cbs
            assert "grp:qbind:qassob:-100444555" in kb_cbs
            assert "grp:qbind_leave:-100444555" in kb_cbs
        finally:
            await eng.dispose()

    asyncio.run(scenario())


def test_remote_print_agent_pairing_tspl_and_jobs(tmp_path, monkeypatch):
    """Verify OkaPOS 203 DPI label renderer (58x40, 38x58 rotated, custom) + remote print API pairing/claim/complete."""
    import base64
    import httpx
    import api.app as api_app_mod
    import api.auth as api_auth_mod
    import database.session as db_sess
    from bot.auth import clear_role_cache
    from config import get_settings
    from services.label_renderer import (
        build_tspl_job_payload,
        encode_code128,
        render_price_label_png,
    )

    # 1. Code128 + PNG + TSPL2 payload verification (OkaPOS 58x40 & 38x58 90 deg)
    assert len(encode_code128("2100026000001")) > 50
    png = render_price_label_png(
        name="Tovuq qazi | Казы из курицы",
        price=97000,
        barcode="2100026000001",
        sku="10029",
        template_slug="58x40",
    )
    assert png.startswith(b"\x89PNG") and len(png) > 1000

    tspl_58 = build_tspl_job_payload(
        [{"name": "Tovuq qazi", "price": 97000, "barcode": "10029", "sku": "10029", "qty": 2}],
        template_slug="58x40",
    )
    assert tspl_58.startswith(b"SIZE 58 mm,40 mm\r\nGAP 2 mm,0 mm\r\n")
    assert b"BITMAP 0,0," in tspl_58 and tspl_58.endswith(b"\r\nPRINT 2,1\r\n")

    tspl_38 = build_tspl_job_payload(
        [{"name": "Mol go'sht", "price": 185000, "barcode": "10562", "sku": "10562", "qty": 1}],
        template_slug="38x58",
    )
    assert tspl_38.startswith(b"SIZE 38 mm,58 mm\r\n")

    # 2. Full REST API flow: pair-code -> agent/pair -> heartbeat -> preview -> jobs -> claim -> complete
    monkeypatch.setenv("BOT_TOKEN", "987654:TEST_BOT_REMOTE_PRINT")
    monkeypatch.setenv("ADMIN_IDS", "111")
    get_settings.cache_clear()
    clear_role_cache()

    async def scenario():
        db_file = tmp_path / "remote_print.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        monkeypatch.setattr(db_sess, "async_session_maker", maker)

        try:
            async with maker() as db:
                raw_user_token, _ = await api_auth_mod.issue_api_token(
                    db, user_id=111, device_name="Pytest Phone"
                )
            user_hdrs = {"Authorization": f"Bearer {raw_user_token}"}
            app = api_app_mod.create_api_app()

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                # Templates list + available label fonts
                r_tpl = await client.get("/print/templates", headers=user_hdrs)
                assert r_tpl.status_code == 200
                slugs = [t["slug"] for t in r_tpl.json()["templates"]]
                assert "58x40" in slugs and "38x58" in slugs and "58x40-oddiy" in slugs
                font_ids = [f["id"] for f in r_tpl.json().get("fonts", [])]
                assert {"sans", "condensed", "roboto", "serif", "mono", "italic"}.issubset(set(font_ids))

                # Generate 6-digit pairing code
                r_code = await client.post(
                    "/print/stations/pair-code",
                    headers=user_hdrs,
                    json={"station_name": "Kassa 1 PC"},
                )
                assert r_code.status_code == 200
                pair_code = r_code.json()["code"]
                assert len(pair_code) == 6 and pair_code.isdigit()

                # Windows agent exchanges pairing code & sends detected USB printers
                r_pair = await client.post(
                    "/print/agent/pair",
                    json={
                        "code": pair_code,
                        "pc_name": "DESKTOP-SHOP",
                        "printers": ["Microsoft Print to PDF", "Xprinter XP-365B"],
                        "os_info": "Windows 11",
                        "agent_version": "1.0.0",
                    },
                )
                assert r_pair.status_code == 200
                pair_data = r_pair.json()
                assert pair_data["selected_printer"] == "Xprinter XP-365B"
                station_id = pair_data["station_id"]
                agent_hdrs = {"X-Print-Agent-Token": pair_data["agent_token"]}

                # Reusing pair code fails
                r_pair2 = await client.post(
                    "/print/agent/pair",
                    json={"code": pair_code, "pc_name": "OTHER"},
                )
                assert r_pair2.status_code == 400

                # Phone sees station online with USB printers
                r_sts = await client.get("/print/stations", headers=user_hdrs)
                assert r_sts.status_code == 200
                sts = r_sts.json()["stations"]
                assert len(sts) == 1 and sts[0]["online"] is True
                assert "Xprinter XP-365B" in sts[0]["printers"]

                # Phone fetches live PNG preview
                r_prev = await client.post(
                    "/print/preview",
                    headers=user_hdrs,
                    json={
                        "name": "Tovuq qazi",
                        "price": 97000,
                        "barcode": "10029",
                        "sku": "10029",
                        "template_slug": "58x40",
                    },
                )
                assert r_prev.status_code == 200
                assert r_prev.headers["content-type"].startswith("image/png")
                assert r_prev.content.startswith(b"\x89PNG")

                # Phone queues print job (2 items = 3 labels) with custom font_family
                r_job = await client.post(
                    "/print/jobs",
                    headers=user_hdrs,
                    json={
                        "station_id": station_id,
                        "printer_name": "Xprinter XP-365B",
                        "template_slug": "58x40",
                        "config": {"font_family": "serif"},
                        "items": [
                            {"name": "Tovuq qazi", "price": 97000, "barcode": "10029", "sku": "10029", "qty": 2},
                            {"name": "Holodes OT", "price": 20000, "barcode": "10048", "sku": "10048", "qty": 1},
                        ],
                    },
                )
                assert r_job.status_code == 200
                job_id = r_job.json()["job"]["id"]
                assert r_job.json()["job"]["total_labels"] == 3

                # Agent heartbeat sees 1 pending job
                r_hb = await client.post(
                    "/print/agent/heartbeat",
                    headers=agent_hdrs,
                    json={"printers": ["Microsoft Print to PDF", "Xprinter XP-365B"]},
                )
                assert r_hb.status_code == 200 and r_hb.json()["pending_count"] == 1

                # Agent claims job and receives pre-rendered TSPL2 bytes
                r_cl = await client.post("/print/agent/claim", headers=agent_hdrs)
                assert r_cl.status_code == 200
                claimed = r_cl.json()["job"]
                assert claimed["id"] == job_id and claimed["printer_name"] == "Xprinter XP-365B"
                raw_tspl = base64.b64decode(claimed["tspl_base64"])
                assert b"SIZE 58 mm,40 mm\r\n" in raw_tspl
                assert b"PRINT 2,1\r\n" in raw_tspl and b"PRINT 1,1\r\n" in raw_tspl

                # Agent marks job done
                r_done = await client.post(
                    "/print/agent/complete",
                    headers=agent_hdrs,
                    json={"job_id": job_id, "ok": True},
                )
                assert r_done.status_code == 200 and r_done.json()["status"] == "done"

                # Phone sees job status == done
                r_jobs = await client.get("/print/jobs", headers=user_hdrs)
                assert r_jobs.status_code == 200
                assert r_jobs.json()["jobs"][0]["status"] == "done"

                # Custom user-created label template CRUD + live preview + job
                r_ctpl = await client.post(
                    "/print/templates",
                    headers=user_hdrs,
                    json={
                        "name": "Iftixor 58x40",
                        "width_mm": 58,
                        "height_mm": 40,
                        "rotation": 0,
                        "gap_mm": 2,
                        "config": {
                            "header_text": "IFTIXOR MARKET",
                            "show_currency": True,
                            "show_date": True,
                            "show_border": True,
                            "price_scale": 1.1,
                            "offset_x_mm": 0.5,
                        },
                    },
                )
                assert r_ctpl.status_code == 200
                ctpl = r_ctpl.json()["template"]
                assert ctpl["is_custom"] is True and ctpl["slug"].startswith("custom-")
                r_cprev = await client.post(
                    "/print/preview",
                    headers=user_hdrs,
                    json={
                        "name": "Mol go'sht",
                        "price": 185000,
                        "barcode": "10562",
                        "sku": "10562",
                        "template_slug": ctpl["slug"],
                    },
                )
                assert r_cprev.status_code == 200 and r_cprev.content.startswith(b"\x89PNG")
                r_cdel = await client.delete(f"/print/templates/{ctpl['id']}", headers=user_hdrs)
                assert r_cdel.status_code == 200

                # Print Agent auto-update release endpoints + SHA-256 verification
                import hashlib
                import json as _json
                import api.print_routes as print_routes_mod

                dummy_exe = tmp_path / "HisobchiPrintAgent.exe"
                dummy_meta = tmp_path / "print_agent_version.json"
                dummy_bytes = b"MZ" + b"HISOBCHI_AGENT_TEST_BINARY" * 64
                dummy_sha = hashlib.sha256(dummy_bytes).hexdigest()
                dummy_exe.write_bytes(dummy_bytes)
                dummy_meta.write_text(
                    _json.dumps({"version": "1.2.3", "sha256": dummy_sha, "built_at": "2026-12-12T00:00:00Z"}),
                    encoding="utf-8",
                )
                monkeypatch.setattr(print_routes_mod, "AGENT_EXE_PATH", dummy_exe)
                monkeypatch.setattr(print_routes_mod, "AGENT_VERSION_PATH", dummy_meta)

                # Unauthenticated rejected
                r_ver_unauth = await client.get("/print/agent/version")
                assert r_ver_unauth.status_code == 401
                r_dl_unauth = await client.get("/print/agent/download")
                assert r_dl_unauth.status_code == 401

                # Old agents (paired as 1.0.0, or 1.2.1 with the broken cmd.exe swap) are never
                # offered an auto-update: their updater loops and leaves the agent stopped.
                for old_ver in ("1.0.0", "1.2.1"):
                    r_hb_old = await client.post(
                        "/print/agent/heartbeat",
                        headers=agent_hdrs,
                        json={"printers": ["Xprinter XP-365B"], "agent_version": old_ver},
                    )
                    assert r_hb_old.status_code == 200
                    r_old = await client.get("/print/agent/version", headers=agent_hdrs)
                    assert r_old.status_code == 200
                    old_data = r_old.json()
                    assert old_data["available"] is False, old_ver
                    assert old_data["manual_update_required"] is True
                    assert old_data["min_auto_update_from"] == "1.2.2"

                # Agent-authenticated version & download verified (self-update capable agent)
                r_hb_new = await client.post(
                    "/print/agent/heartbeat",
                    headers=agent_hdrs,
                    json={"printers": ["Xprinter XP-365B"], "agent_version": "1.2.2"},
                )
                assert r_hb_new.status_code == 200
                r_ver = await client.get("/print/agent/version", headers=agent_hdrs)
                assert r_ver.status_code == 200
                ver_data = r_ver.json()
                assert ver_data["available"] is True
                assert ver_data["manual_update_required"] is False
                assert ver_data["version"] == "1.2.3"
                assert ver_data["sha256"] == dummy_sha
                assert ver_data["size_bytes"] == len(dummy_bytes)

                r_dl = await client.get("/print/agent/download", headers=agent_hdrs)
                assert r_dl.status_code == 200
                assert r_dl.content == dummy_bytes
                assert hashlib.sha256(r_dl.content).hexdigest() == dummy_sha
                assert r_dl.headers.get("x-content-type-options") == "nosniff"
                assert "no-store" in r_dl.headers.get("cache-control", "")

                # Admin installer download + direct browser download link
                r_inst = await client.get("/print/agent/installer", headers=user_hdrs)
                assert r_inst.status_code == 200
                assert r_inst.content == dummy_bytes

                r_direct = await client.get("/download/print-agent.exe")
                assert r_direct.status_code == 200
                assert r_direct.content == dummy_bytes
        finally:
            await eng.dispose()

    asyncio.run(scenario())


def test_print_agent_self_update_gate():
    from api.print_routes import agent_can_self_update

    assert not agent_can_self_update("")
    assert not agent_can_self_update("1.2.1")
    assert not agent_can_self_update("1.0.0")
    assert agent_can_self_update("1.2.2")
    assert agent_can_self_update("1.2.10")
    assert agent_can_self_update("v1.3")


def test_print_agent_update_retry_guard():
    from print_agent import hisobchi_print_agent as agent_mod

    cfg = {}
    now = 1_000_000.0
    assert not agent_mod.update_attempt_blocked(cfg, "9.9.9", now)
    agent_mod.record_update_attempt(cfg, "9.9.9", now)
    assert cfg["update_attempt"]["count"] == 1
    assert not agent_mod.update_attempt_blocked(cfg, "9.9.9", now + 60)
    agent_mod.record_update_attempt(cfg, "9.9.9", now + 1800)
    assert cfg["update_attempt"]["count"] == 2
    # Two failed swaps for the same version: pause auto-update for a day
    assert agent_mod.update_attempt_blocked(cfg, "9.9.9", now + 3600)
    assert not agent_mod.update_attempt_blocked(cfg, "9.9.9", now + 1800 + agent_mod.UPDATE_RETRY_PAUSE_SEC + 1)
    # A newer release is tried again immediately
    assert not agent_mod.update_attempt_blocked(cfg, "9.9.10", now + 3600)
    # Still on an older build -> marker kept; once at/after the target -> cleared
    assert agent_mod.clear_update_attempt_if_done(cfg) is False
    cfg["update_attempt"]["version"] = agent_mod.AGENT_VERSION
    assert agent_mod.clear_update_attempt_if_done(cfg) is True
    assert "update_attempt" not in cfg
    # Garbage in config never crashes or blocks
    assert not agent_mod.update_attempt_blocked({"update_attempt": "x"}, "1.0.0", now)
    assert not agent_mod.update_attempt_blocked({"update_attempt": {"version": "1.0.0", "count": "z"}}, "1.0.0", now)


def test_print_agent_security_helpers():
    from print_agent import hisobchi_print_agent as agent_mod

    assert agent_mod._parse_semver("1.2.0") > agent_mod._parse_semver("1.1.9")
    assert agent_mod._parse_semver("1.2.0") == (1, 2, 0)
    assert agent_mod._parse_semver("2.0") > agent_mod._parse_semver("1.9.9")

    assert agent_mod._is_safe_update_url("https://hisobot.example.com") is True
    assert agent_mod._is_safe_update_url("http://127.0.0.1:8080") is True
    assert agent_mod._is_safe_update_url("http://localhost:8080") is True
    assert agent_mod._is_safe_update_url("http://evil.example.com") is False
    assert agent_mod._is_safe_update_url("ftp://example.com") is False

    # Valid TSPL passes without error
    agent_mod._validate_tspl_payload(b"SIZE 58 mm,40 mm\r\nCLS\r\nPRINT 1,1\r\n")

    # Empty, non-TSPL, or oversized payloads raise ValueError
    import pytest as _pytest

    with _pytest.raises(ValueError):
        agent_mod._validate_tspl_payload(b"")
    with _pytest.raises(ValueError):
        agent_mod._validate_tspl_payload(b"NOT_TSPL_PAYLOAD")
    with _pytest.raises(ValueError):
        agent_mod._validate_tspl_payload(b"SIZE 58 mm,40 mm\r\n" + b"A" * (agent_mod.MAX_TSPL_BYTES + 10))

    # Built-in server URL decodes to valid https URL and is masked in error logs
    assert agent_mod.DEFAULT_SERVER_URL.startswith("https://")
    masked = agent_mod._mask_server_url(
        f"URLError connecting to {agent_mod.DEFAULT_SERVER_URL}/print/agent/claim"
    )
    assert agent_mod.DEFAULT_SERVER_URL not in masked
    assert "[Hisobchi Server]" in masked

    # Cyrillic Windows username path survives PowerShell UTF-16LE -EncodedCommand intact
    from pathlib import Path as _Path
    import base64 as _b64

    cyr_src = _Path(r"C:\Users\Касса\Downloads\Telegram Desktop\HisobchiPrintAgent.new.exe")
    cyr_dst = _Path(r"C:\Users\Касса\Downloads\Telegram Desktop\HisobchiPrintAgent.exe")
    ps_script = agent_mod._build_self_replace_ps_script(4321, cyr_src, cyr_dst)
    encoded = agent_mod._encode_ps_utf16le(ps_script)
    decoded = _b64.b64decode(encoded).decode("utf-16-le")
    assert "Касса" in decoded
    assert "Telegram Desktop" in decoded
    assert "$pidToWait = 4321" in decoded
    assert "Wait-Process -Id $pidToWait" in decoded
    assert "Start-Process -FilePath $dst -ArgumentList '--background'" in decoded


def test_label_renderer_uniform_barcode_and_default_date():
    from services.label_renderer import (
        encode_code128,
        normalize_layout_config,
        render_price_label_image,
    )

    # Default layout shows printed date
    assert normalize_layout_config()["show_date"] is True

    # Odd 13-digit numeric barcode uses compact Code 128C + Code B (123 modules, not 178)
    bits_13 = encode_code128("4780012345678")
    assert len(bits_13) == 123

    # Barcodes of 1, 5, and 13 digits all span the exact same horizontal bounds on 58x40
    spans = []
    for code in ("9", "10029", "4780012345678"):
        mono, _, _ = render_price_label_image(
            name="Test mahsulot",
            price=97000,
            barcode=code,
            sku=code,
            template_slug="58x40",
        )
        w, h = mono.size
        # Sample middle horizontal row of the barcode band (left column x < 280)
        y_mid = int(h * 0.72)
        px = mono.load()
        xs = [x for x in range(int(w * 0.6)) if px[x, y_mid] == 0]
        assert xs, f"No barcode bars drawn for {code}"
        spans.append((min(xs), max(xs)))

    for left, right in spans[1:]:
        assert abs(left - spans[0][0]) <= 1
        assert abs(right - spans[0][1]) <= 1

    # All 6 selectable retail fonts render cleanly and produce valid PNG bytes
    from services.label_renderer import LABEL_FONTS, render_price_label_png

    pngs = {}
    for f in LABEL_FONTS:
        png_bytes = render_price_label_png(
            name="Tovuq qazi | Казы",
            price=97000,
            barcode="10029",
            sku="10029",
            template_slug="58x40",
            layout_config={"font_family": f["id"]},
        )
        assert png_bytes.startswith(b"\x89PNG")
        pngs[f["id"]] = png_bytes
    # At least serif, mono, and italic render distinctly from default sans
    assert pngs["serif"] != pngs["sans"]
    assert pngs["mono"] != pngs["sans"]
    assert pngs["italic"] != pngs["sans"]


def test_gemini_fallback_chain_recovers_from_503_and_uses_header_auth(monkeypatch):
    import httpx
    import services.gemini_ai as ai_mod
    from config import get_settings

    monkeypatch.setenv("GEMINI_API_KEY", "secret-test-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-flash-lite-latest")
    get_settings.cache_clear()

    seen_calls = []

    class FakeClient:
        async def post(self, url, *, headers=None, params=None, json=None):
            seen_calls.append((url, headers or {}, params))
            req = httpx.Request("POST", url)
            if "gemini-flash-lite-latest" in url:
                return httpx.Response(503, request=req, json={"error": {"code": 503}})
            return httpx.Response(
                200,
                request=req,
                json={
                    "candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}],
                    "usageMetadata": {"totalTokenCount": 42},
                },
            )

    async def fast_sleep(_sec):
        return None

    monkeypatch.setattr(ai_mod, "_get_http_client", lambda: FakeClient())
    monkeypatch.setattr(ai_mod.asyncio, "sleep", fast_sleep)

    parsed, usage, used_model = asyncio.run(ai_mod._call_gemini([{"text": "hi"}]))
    assert parsed == {"ok": True}
    assert usage["totalTokenCount"] == 42
    assert used_model == "gemini-3.1-flash-lite"
    # API key is passed only via x-goog-api-key header, never in URL query params
    for url, hdrs, params in seen_calls:
        assert "key=" not in url
        assert params is None
        assert hdrs.get("x-goog-api-key") == "secret-test-key"


def test_supplier_returns_cash_increase_nakladnoy_offset_and_stats(tmp_path, monkeypatch):
    import httpx
    import api.app as api_app_mod
    import api.auth as api_auth_mod
    import api.deps as api_deps_mod
    import database.session as db_sess
    from bot.auth import clear_role_cache
    from config import get_settings
    from database.session import create_engine_and_session, init_db

    monkeypatch.setenv("ADMIN_IDS", "111")
    monkeypatch.setattr(api_deps_mod, "APK_PHOTOS_DIR", tmp_path / "apk_photos")
    get_settings.cache_clear()
    clear_role_cache()

    async def scenario():
        db_file = tmp_path / "supplier_returns.db"
        eng, maker = create_engine_and_session(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        await init_db(engine_override=eng, session_maker_override=maker)
        monkeypatch.setattr(api_app_mod, "async_session_maker", maker)
        monkeypatch.setattr(api_auth_mod, "async_session_maker", maker)
        monkeypatch.setattr(db_sess, "async_session_maker", maker)

        try:
            async with maker() as db:
                raw_token, _ = await api_auth_mod.issue_api_token(
                    db, user_id=111, device_name="Pytest Phone"
                )
            hdrs = {"Authorization": f"Bearer {raw_token}"}
            app = api_app_mod.create_api_app()

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                # 1. Seed 5,000,000 cash-in + 1,200,000 cash nakladnoy + 600,000 debt nakladnoy
                r_c = await client.post(
                    "/cash", headers=hdrs, json={"amount": 5_000_000, "source_type": "main", "note": "Kirim"}
                )
                assert r_c.status_code == 200
                r_n1 = await client.post(
                    "/nakladnoy",
                    headers=hdrs,
                    data={"supplier_name": "Coca Cola", "amount": "1200000", "payment_mode": "cash", "send_to_group": "false"},
                )
                assert r_n1.status_code == 200
                r_n2 = await client.post(
                    "/nakladnoy",
                    headers=hdrs,
                    data={"supplier_name": "Milk House", "amount": "600000", "payment_mode": "debt", "send_to_group": "false"},
                )
                assert r_n2.status_code == 200
                debt_id = r_n2.json()["nakladnoy"]["id"]

                st0 = (await client.get("/status", headers=hdrs)).json()
                assert st0["expected_cash"] == 3_800_000.0

                # 2. Cash refund return (Pul qaytarildi - Naqd) -> expected_cash INCREASES by +300,000
                r_ret1 = await client.post(
                    "/supplier-returns",
                    headers=hdrs,
                    data={
                        "supplier_name": "Coca Cola",
                        "amount": "300000",
                        "return_mode": "cash_refund",
                        "refund_method": "cash",
                        "note": "Sifatsiz",
                        "send_to_group": "false",
                    },
                )
                assert r_ret1.status_code == 200
                ret1_id = r_ret1.json()["supplier_return"]["id"]

                st1 = (await client.get("/status", headers=hdrs)).json()
                assert st1["expected_cash"] == 4_100_000.0
                assert st1["total_available_inflow"] == 5_300_000.0
                assert st1["supplier_return_cash_today"] == 300_000.0
                assert st1["supplier_return_total_today"] == 300_000.0
                assert len(st1["supplier_returns"]) == 1

                # 3. Nakladnoy return with photo + cash refund -> expected_cash INCREASES by +200,000
                from PIL import Image as _Img
                import io as _io

                buf = _io.BytesIO()
                _Img.new("RGB", (40, 40), (255, 255, 255)).save(buf, format="JPEG")
                r_ret2 = await client.post(
                    "/supplier-returns",
                    headers=hdrs,
                    data={
                        "supplier_name": "Coca Cola",
                        "amount": "200000",
                        "return_mode": "nakladnoy",
                        "refund_method": "cash",
                        "note": "Vozvrat nakladnoy",
                        "send_to_group": "false",
                    },
                    files={"photo": ("vozvrat.jpg", buf.getvalue(), "image/jpeg")},
                )
                assert r_ret2.status_code == 200
                ret2 = r_ret2.json()["supplier_return"]
                assert ret2["has_photo"] is True
                r_ph = await client.get(f"/supplier-returns/{ret2['id']}/photo", headers=hdrs)
                assert r_ph.status_code == 200 and len(r_ph.content) > 100

                st2 = (await client.get("/status", headers=hdrs)).json()
                assert st2["expected_cash"] == 4_300_000.0

                # 4. Nakladnoy return with debt offset -> deducts 250k from Milk House 600k debt, cash stays 4.3M
                r_ret3 = await client.post(
                    "/supplier-returns",
                    headers=hdrs,
                    data={
                        "supplier_name": "Milk House",
                        "amount": "250000",
                        "return_mode": "nakladnoy",
                        "refund_method": "offset",
                        "linked_nakladnoy_id": str(debt_id),
                        "note": "Muddati o'tgan",
                        "send_to_group": "false",
                    },
                )
                assert r_ret3.status_code == 200
                ret3_id = r_ret3.json()["supplier_return"]["id"]
                assert r_ret3.json()["supplier_return"]["debt_deducted_amount"] == 250_000.0

                st3 = (await client.get("/status", headers=hdrs)).json()
                assert st3["expected_cash"] == 4_300_000.0
                assert st3["total_debt_nakladnoy"] == 350_000.0
                assert st3["supplier_return_offset_today"] == 250_000.0
                assert st3["supplier_return_total_today"] == 750_000.0

                # 5. Period statistics, Monthly Sverka & Session Excel export
                pstats = (await client.get("/stats/period?days=7", headers=hdrs)).json()
                assert pstats["supplier_return_total"] == 750_000.0
                assert pstats["supplier_return_count"] == 3
                assert pstats["supplier_return_cash"] == 500_000.0
                assert pstats["supplier_return_offset"] == 250_000.0
                assert pstats["supplier_return_nakladnoy_count"] == 2
                assert pstats["net_spent"] == 450_000.0
                assert len(pstats["top_return_suppliers"]) == 2

                sverka = (await client.get("/sverka", headers=hdrs)).json()
                assert sverka["grand_returns"] == 750_000.0
                assert sverka["grand_net_total"] == 450_000.0

                r_xlsx = await client.get("/export/session", headers=hdrs)
                assert r_xlsx.status_code == 200 and len(r_xlsx.content) > 1000

                # 6. Edit cash return (300k -> 400k), delete & restore both cash and debt-offset returns
                r_upd = await client.patch(
                    f"/supplier-returns/{ret1_id}", headers=hdrs, json={"amount": 400_000}
                )
                assert r_upd.status_code == 200
                assert (await client.get("/status", headers=hdrs)).json()["expected_cash"] == 4_400_000.0

                r_del_off = await client.delete(f"/supplier-returns/{ret3_id}", headers=hdrs)
                assert r_del_off.status_code == 200
                assert (await client.get("/status", headers=hdrs)).json()["total_debt_nakladnoy"] == 600_000.0

                r_res_off = await client.post(f"/supplier-returns/{ret3_id}/restore", headers=hdrs)
                assert r_res_off.status_code == 200
                assert (await client.get("/status", headers=hdrs)).json()["total_debt_nakladnoy"] == 350_000.0

                r_del_cash = await client.delete(f"/supplier-returns/{ret1_id}", headers=hdrs)
                assert r_del_cash.status_code == 200
                assert (await client.get("/status", headers=hdrs)).json()["expected_cash"] == 4_000_000.0

                r_res_cash = await client.post(f"/supplier-returns/{ret1_id}/restore", headers=hdrs)
                assert r_res_cash.status_code == 200
                assert (await client.get("/status", headers=hdrs)).json()["expected_cash"] == 4_400_000.0
        finally:
            await eng.dispose()

    asyncio.run(scenario())
