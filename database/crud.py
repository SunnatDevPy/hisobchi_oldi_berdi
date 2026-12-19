"""Async CRUD operations for wallet sessions, nakladnoy payments, groups, suppliers, and prixod reports."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import difflib
import json
import re
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import desc, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from config import get_settings
from database.models import (
    AIUsageLog,
    AppSetting,
    AuditLog,
    CashReconciliation,
    CashTransaction,
    DailyCashSession,
    GroupConfig,
    NakladnoyPayment,
    PrixodReport,
    PrixodRow,
    SupplierConfig,
    SupplierDebt,
    SupplierMergeLog,
    SupplierReturn,
    UserRole,
    StaffProfile,
)


def now_local() -> datetime:
    """Return current datetime in configured local timezone."""
    tz = ZoneInfo(get_settings().TIMEZONE)
    return datetime.now(tz)


def to_local_dt(dt: Optional[datetime]) -> datetime:
    """Convert any UTC/naive/aware datetime into configured local timezone."""
    tz = ZoneInfo(get_settings().TIMEZONE)
    if dt is None:
        return datetime.now(tz)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz)


def format_local_dt(dt: Optional[datetime], fmt: str = "%d.%m.%Y %H:%M") -> str:
    """Format a datetime in local timezone."""
    return to_local_dt(dt).strftime(fmt)


def today_iso() -> str:
    """Return today's date as YYYY-MM-DD in local timezone."""
    return now_local().strftime("%Y-%m-%d")


VALID_PAYMENT_METHODS = ("cash", "card", "transfer", "kassa")
VALID_RETURN_MODES = ("cash_refund", "nakladnoy")
VALID_REFUND_METHODS = ("cash", "card", "transfer", "offset")


def normalize_payment_method(payment_method: Optional[str]) -> str:
    """Normalize payment_method to one of cash | card | transfer | kassa (defaults to cash)."""
    val = (payment_method or "cash").strip().lower()
    return val if val in VALID_PAYMENT_METHODS else "cash"


def normalize_return_mode(return_mode: Optional[str]) -> str:
    val = (return_mode or "cash_refund").strip().lower()
    return val if val in VALID_RETURN_MODES else "cash_refund"


def normalize_refund_method(refund_method: Optional[str]) -> str:
    val = (refund_method or "cash").strip().lower()
    return val if val in VALID_REFUND_METHODS else "cash"


@dataclass
class SessionSummary:
    """Calculated balances and line items for a DailyCashSession."""

    session: DailyCashSession
    opening_balance: float
    main_cash_in: float
    kassa_debt_today: float
    kassa_repay_today: float
    total_available_inflow: float
    total_nakladnoy_spent: float
    expected_cash: float
    total_kassa_debt_outstanding: float
    cash_transactions: List[CashTransaction]
    confirmed_nakladnoys: List[NakladnoyPayment]
    debt_nakladnoys: List[NakladnoyPayment] = field(default_factory=list)
    total_debt_nakladnoy: float = 0.0
    all_unpaid_debt_count: int = 0
    all_unpaid_debt_total: float = 0.0
    noncash_nakladnoys: List[NakladnoyPayment] = field(default_factory=list)
    total_card_spent: float = 0.0
    total_transfer_spent: float = 0.0
    total_kassa_spent: float = 0.0
    expense_today: float = 0.0
    main_return_today: float = 0.0
    reconciliations: List[CashReconciliation] = field(default_factory=list)
    # Where today's money went, split by the nakladnoy's ORIGINAL day (see build_payment_breakdown).
    payment_breakdown: dict = field(default_factory=dict)
    # {payment_id: origin report_date} for paid nakladnoys that came from an earlier day's debt.
    payment_origin: Dict[int, str] = field(default_factory=dict)
    # Debts originally received in THIS session that were later paid in a subsequent session.
    settled_later_nakladnoys: List[NakladnoyPayment] = field(default_factory=list)
    # {payment_id: paid_on report_date} for settled_later_nakladnoys.
    settled_later_paid_dates: Dict[int, str] = field(default_factory=dict)
    # Supplier returns (vozvrat) recorded during this session.
    supplier_returns: List[SupplierReturn] = field(default_factory=list)
    supplier_return_cash_today: float = 0.0
    supplier_return_card_today: float = 0.0
    supplier_return_transfer_today: float = 0.0
    supplier_return_offset_today: float = 0.0
    supplier_return_total_today: float = 0.0


_DEBT_PAID_TAG_RE = re.compile(r"Qarz \((\d{4}-\d{2}-\d{2})\) to'landi")
_PARTIAL_PAY_RE = re.compile(r"Qisman to'lov \(#(\d+) qarzidan\)")


def _nakladnoy_origin_date(
    n: NakladnoyPayment,
    report_date: str,
    parent_dates: Dict[int, str],
    origin_session_dates: Optional[Dict[int, str]] = None,
) -> str:
    """Return the report_date of the day this nakladnoy (debt) was originally received."""
    osid = getattr(n, "origin_session_id", None)
    if osid is not None and origin_session_dates and int(osid) in origin_session_dates:
        return origin_session_dates[int(osid)]
    note = n.note or ""
    m = _DEBT_PAID_TAG_RE.search(note)
    if m:
        return m.group(1)
    m = _PARTIAL_PAY_RE.search(note)
    if m and int(m.group(1)) in parent_dates:
        return parent_dates[int(m.group(1))]
    return report_date


def build_payment_breakdown(
    report_date: str,
    cash_naks: List[NakladnoyPayment],
    noncash_naks: List[NakladnoyPayment],
    debt_naks: List[NakladnoyPayment],
    expense_today: float,
    parent_dates: Optional[Dict[int, str]] = None,
    origin_session_dates: Optional[Dict[int, str]] = None,
    settled_later_naks: Optional[List[NakladnoyPayment]] = None,
    settled_later_paid_dates: Optional[Dict[int, str]] = None,
) -> Tuple[dict, Dict[int, str]]:
    """Split a session's payments into today's nakladnoys vs. earlier days' debts paid today.

    Cash identity kept exact: today_cash.total + old_debts.cash_total + expense == total cash given.
    Returns ``(breakdown, origin_map)`` where origin_map lists only old-debt payment ids.
    """
    parent_dates = parent_dates or {}
    origin_session_dates = origin_session_dates or {}
    settled_later_naks = settled_later_naks or []
    settled_later_paid_dates = settled_later_paid_dates or {}
    origin_map: Dict[int, str] = {}
    today_cash = {"count": 0, "total": 0.0}
    today_noncash = {"count": 0, "total": 0.0}
    groups: Dict[str, dict] = {}
    old_cash_total = old_noncash_total = 0.0

    for n, is_cash in [(x, True) for x in cash_naks] + [(x, False) for x in noncash_naks]:
        origin = _nakladnoy_origin_date(n, report_date, parent_dates, origin_session_dates)
        osid = getattr(n, "origin_session_id", None)
        sid = getattr(n, "session_id", None)
        is_from_prev_session = origin < report_date or (
            osid is not None and sid is not None and int(osid) != int(sid)
        )
        amt = float(n.amount or 0)
        if is_from_prev_session:
            origin_map[int(n.id)] = origin
            g = groups.setdefault(
                origin, {"date": origin, "count": 0, "total": 0.0, "cash_total": 0.0, "items": []}
            )
            g["count"] += 1
            g["total"] += amt
            if is_cash:
                g["cash_total"] += amt
                old_cash_total += amt
            else:
                old_noncash_total += amt
            g["items"].append(
                {
                    "id": int(n.id),
                    "supplier": n.supplier_name,
                    "amount": amt,
                    "method": normalize_payment_method(getattr(n, "payment_method", "cash")),
                    "partial": bool(_PARTIAL_PAY_RE.search(n.note or "")),
                }
            )
        else:
            bucket = today_cash if is_cash else today_noncash
            bucket["count"] += 1
            bucket["total"] += amt

    settled_groups_map: Dict[str, dict] = {}
    settled_total = 0.0
    for sn in settled_later_naks:
        paid_dt = settled_later_paid_dates.get(int(sn.id), "")
        amt = float(sn.amount or 0)
        settled_total += amt
        sg = settled_groups_map.setdefault(
            paid_dt,
            {"date": paid_dt, "count": 0, "total": 0.0, "items": []},
        )
        sg["count"] += 1
        sg["total"] += amt
        sg["items"].append(
            {
                "id": int(sn.id),
                "supplier": sn.supplier_name,
                "amount": amt,
                "method": normalize_payment_method(getattr(sn, "payment_method", "cash")),
                "partial": bool(_PARTIAL_PAY_RE.search(sn.note or "")),
            }
        )
    settled_groups = sorted(settled_groups_map.values(), key=lambda g: g["date"])

    old_groups = sorted(groups.values(), key=lambda g: g["date"], reverse=True)
    old_count = sum(g["count"] for g in old_groups)
    new_debt_total = sum(float(n.amount or 0) for n in debt_naks)
    cash_out_total = today_cash["total"] + old_cash_total + float(expense_today or 0)
    breakdown = {
        "today_cash": today_cash,
        "today_noncash": today_noncash,
        "old_debts": {
            "count": old_count,
            "total": old_cash_total + old_noncash_total,
            "cash_total": old_cash_total,
            "noncash_total": old_noncash_total,
            "groups": old_groups,
        },
        "new_debts": {"count": len(debt_naks), "total": new_debt_total},
        "settled_later": {
            "count": len(settled_later_naks),
            "total": settled_total,
            "groups": settled_groups,
        },
        "expense": float(expense_today or 0),
        "cash_out_total": cash_out_total,
    }
    return breakdown, origin_map


# ---------------------------------------------------------------------------
# Group configuration
# ---------------------------------------------------------------------------


async def set_group_config(
    db: AsyncSession, role: str, chat_id: int, title: str
) -> GroupConfig:
    """Bind or update a Telegram group chat_id for a given role."""
    stmt = select(GroupConfig).where(GroupConfig.role == role)
    obj = await db.scalar(stmt)
    if obj is None:
        obj = GroupConfig(role=role, chat_id=chat_id, title=title)
        db.add(obj)
    else:
        obj.chat_id = chat_id
        obj.title = title
    await db.commit()
    await db.refresh(obj)
    return obj


async def get_group_config(db: AsyncSession, role: str) -> Optional[GroupConfig]:
    """Return configured group for a role."""
    return await db.scalar(select(GroupConfig).where(GroupConfig.role == role))


async def get_all_group_configs(db: AsyncSession) -> Dict[str, GroupConfig]:
    """Return all configured groups keyed by role."""
    rows = (await db.scalars(select(GroupConfig))).all()
    return {row.role: row for row in rows}


async def delete_group_config(db: AsyncSession, role: str) -> bool:
    """Remove a configured Telegram group binding for a role."""
    obj = await db.scalar(select(GroupConfig).where(GroupConfig.role == role))
    if obj is None:
        return False
    await db.delete(obj)
    await db.commit()
    return True


# ---------------------------------------------------------------------------
# Supplier configuration
# ---------------------------------------------------------------------------


async def list_suppliers(db: AsyncSession, active_only: bool = True) -> List[SupplierConfig]:
    """List configured suppliers ordered by order_num and id."""
    stmt = select(SupplierConfig)
    if active_only:
        stmt = stmt.where(SupplierConfig.is_active.is_(True))
    stmt = stmt.order_by(SupplierConfig.order_num, SupplierConfig.id)
    return list((await db.scalars(stmt)).all())


async def add_or_update_supplier(
    db: AsyncSession,
    display_name: str,
    aliases: str = "",
    default_category: str = "nakladnoy",
    order_num: Optional[int] = None,
) -> SupplierConfig:
    """Add a new supplier config or update an existing one by display_name."""
    clean_cat = (default_category or "nakladnoy").strip().lower()
    if clean_cat not in ("qarz", "karta", "nakladnoy"):
        clean_cat = "nakladnoy"
    existing = await db.scalar(
        select(SupplierConfig).where(SupplierConfig.display_name == display_name)
    )
    if existing is None:
        if order_num is None:
            current = await list_suppliers(db, active_only=False)
            order_num = max((s.order_num for s in current), default=0) + 1
        alias_str = aliases.strip() or display_name.upper()
        existing = SupplierConfig(
            order_num=order_num,
            display_name=display_name.strip(),
            aliases=alias_str,
            default_category=clean_cat,
            is_active=True,
        )
        db.add(existing)
    else:
        if aliases.strip():
            existing.aliases = aliases.strip()
        existing.default_category = clean_cat
        if order_num is not None:
            existing.order_num = order_num
        existing.is_active = True
    await db.commit()
    await db.refresh(existing)
    return existing


async def append_supplier_alias(
    db: AsyncSession, supplier_id: int, new_alias: str
) -> Optional[SupplierConfig]:
    """Append an uppercase alias to an existing supplier configuration."""
    supplier = await db.get(SupplierConfig, supplier_id)
    if supplier is None:
        return None
    alias_clean = new_alias.strip().upper()
    if not alias_clean:
        return supplier
    parts = [p.strip() for p in supplier.aliases.split(",") if p.strip()]
    if alias_clean not in [p.upper() for p in parts]:
        parts.append(alias_clean)
    supplier.aliases = ",".join(parts)
    await db.commit()
    await db.refresh(supplier)
    return supplier


async def delete_supplier(db: AsyncSession, supplier_id: int) -> bool:
    """Deactivate/remove a supplier config."""
    supplier = await db.get(SupplierConfig, supplier_id)
    if supplier is None:
        return False
    await db.delete(supplier)
    await db.commit()
    return True


# ---------------------------------------------------------------------------
# Daily cash wallet sessions & transactions
# ---------------------------------------------------------------------------


async def get_open_session(db: AsyncSession) -> Optional[DailyCashSession]:
    """Fetch the most recent open DailyCashSession."""
    stmt = (
        select(DailyCashSession)
        .where(DailyCashSession.status == "open")
        .order_by(desc(DailyCashSession.id))
        .limit(1)
    )
    return await db.scalar(stmt)


async def get_last_closed_session(db: AsyncSession) -> Optional[DailyCashSession]:
    """Fetch the most recent closed DailyCashSession."""
    stmt = (
        select(DailyCashSession)
        .where(DailyCashSession.status == "closed")
        .order_by(desc(DailyCashSession.id))
        .limit(1)
    )
    return await db.scalar(stmt)


async def get_or_create_open_session(
    db: AsyncSession, report_date: str | None = None
) -> DailyCashSession:
    """Return active open session or create one carrying over last closed counted cash."""
    open_sess = await get_open_session(db)
    if open_sess is not None:
        today_str = today_iso()
        if report_date is None and open_sess.report_date != today_str:
            has_tx = await db.scalar(
                select(func.count(CashTransaction.id)).where(
                    CashTransaction.session_id == open_sess.id,
                    CashTransaction.is_deleted.is_(False),
                )
            )
            has_nak = await db.scalar(
                select(func.count(NakladnoyPayment.id)).where(
                    NakladnoyPayment.session_id == open_sess.id,
                    NakladnoyPayment.status != "deleted",
                )
            )
            if not has_tx and not has_nak:
                open_sess.report_date = today_str
                open_sess.created_at = now_local()
                await db.commit()
                await db.refresh(open_sess)
        return open_sess

    last_closed = await get_last_closed_session(db)
    opening_balance = float(last_closed.actual_counted_cash or 0.0) if last_closed else 0.0

    new_sess = DailyCashSession(
        report_date=report_date or today_iso(),
        status="open",
        opening_balance=opening_balance,
        expected_cash=opening_balance,
        created_at=now_local(),
    )
    db.add(new_sess)
    await db.commit()
    await db.refresh(new_sess)
    return new_sess


def effective_tx_local_date(
    tx_dt: Optional[datetime], session: DailyCashSession
) -> str:
    """Return true local YYYY-MM-DD of a transaction, preserving synthetic report_date in tests."""
    sess_created = (
        format_local_dt(session.created_at, "%Y-%m-%d")
        if getattr(session, "created_at", None)
        else ""
    )
    if sess_created and sess_created != session.report_date:
        return session.report_date
    tx_date = format_local_dt(tx_dt, "%Y-%m-%d") if tx_dt else ""
    return tx_date or session.report_date


async def get_outstanding_kassa_debt(db: AsyncSession) -> float:
    """Compute cumulative unpaid debt borrowed from Kassa (manual kassa_debt + kassa-paid nakladnoys - repayments)."""
    txs = (
        await db.scalars(
            select(CashTransaction).where(
                CashTransaction.is_deleted.is_(False),
                CashTransaction.source_type.in_(["kassa_debt", "kassa_repay"]),
            )
        )
    ).all()
    nak_kassa_sum = float(
        await db.scalar(
            select(func.coalesce(func.sum(NakladnoyPayment.amount), 0)).where(
                NakladnoyPayment.status == "confirmed",
                NakladnoyPayment.is_debt.is_(False),
                NakladnoyPayment.payment_method == "kassa",
            )
        )
        or 0.0
    )
    debt = sum(float(t.amount) for t in txs if t.source_type == "kassa_debt") + nak_kassa_sum
    repaid = sum(float(t.amount) for t in txs if t.source_type == "kassa_repay")
    return debt - repaid


async def get_kassa_debt_stats(db: AsyncSession, limit: int = 10) -> dict:
    """Return total borrowed from Kassa (including kassa-paid nakladnoys), total repaid, balance, and recent history."""
    txs = list(
        (
            await db.scalars(
                select(CashTransaction)
                .where(
                    CashTransaction.is_deleted.is_(False),
                    CashTransaction.source_type.in_(["kassa_debt", "kassa_repay"]),
                )
                .order_by(desc(CashTransaction.id))
            )
        ).all()
    )
    kassa_naks = list(
        (
            await db.scalars(
                select(NakladnoyPayment)
                .where(
                    NakladnoyPayment.status == "confirmed",
                    NakladnoyPayment.is_debt.is_(False),
                    NakladnoyPayment.payment_method == "kassa",
                )
                .order_by(desc(NakladnoyPayment.id))
            )
        ).all()
    )
    nak_kassa_total = sum(float(n.amount) for n in kassa_naks)
    total_borrowed = sum(float(t.amount) for t in txs if t.source_type == "kassa_debt") + nak_kassa_total
    total_repaid = sum(float(t.amount) for t in txs if t.source_type == "kassa_repay")
    return {
        "total_borrowed": total_borrowed,
        "total_repaid": total_repaid,
        "outstanding": total_borrowed - total_repaid,
        "recent_txs": txs[:limit],
        "nakladnoy_kassa_total": nak_kassa_total,
        "nakladnoy_kassa_count": len(kassa_naks),
    }


async def _sync_session_expected_cash(db: AsyncSession, session_id: int) -> None:
    """Lightweight recalculation of DailyCashSession.expected_cash without extra debt/history queries."""
    sess = await db.get(DailyCashSession, session_id)
    if sess is None:
        return
    tx_sums = dict(
        (
            await db.execute(
                select(
                    CashTransaction.source_type,
                    func.coalesce(func.sum(CashTransaction.amount), 0),
                )
                .where(
                    CashTransaction.session_id == session_id,
                    CashTransaction.is_deleted.is_(False),
                )
                .group_by(CashTransaction.source_type)
            )
        ).all()
    )
    cash_spent = float(
        await db.scalar(
            select(func.coalesce(func.sum(NakladnoyPayment.amount), 0)).where(
                NakladnoyPayment.session_id == session_id,
                NakladnoyPayment.status == "confirmed",
                NakladnoyPayment.is_debt.is_(False),
                or_(
                    NakladnoyPayment.payment_method == "cash",
                    NakladnoyPayment.payment_method.is_(None),
                ),
            )
        )
        or 0.0
    )
    ret_cash = float(
        await db.scalar(
            select(func.coalesce(func.sum(SupplierReturn.amount), 0)).where(
                SupplierReturn.session_id == session_id,
                SupplierReturn.is_deleted.is_(False),
                SupplierReturn.refund_method == "cash",
            )
        )
        or 0.0
    )
    opening = float(sess.opening_balance or 0.0)
    main_in = float(tx_sums.get("main") or 0.0)
    main_return = float(tx_sums.get("main_return") or 0.0)
    kassa_debt = float(tx_sums.get("kassa_debt") or 0.0)
    kassa_repay = float(tx_sums.get("kassa_repay") or 0.0)
    expense_out = float(tx_sums.get("expense") or 0.0)
    expected_cash = (
        opening + main_in - main_return + kassa_debt - kassa_repay + ret_cash - expense_out - cash_spent
    )

    if abs(float(sess.expected_cash or 0.0) - expected_cash) > 0.001:
        sess.expected_cash = expected_cash
        if sess.actual_counted_cash is not None:
            sess.difference = float(sess.actual_counted_cash) - expected_cash
        await db.commit()
        await db.refresh(sess)


async def compute_session_summary(
    db: AsyncSession, session_id: Optional[int] = None
) -> SessionSummary:
    """Compute full live balance, transactions, and confirmed nakladnoy payments for a session."""
    if session_id is None:
        sess = await get_or_create_open_session(db)
        session_id = sess.id
    else:
        sess = await db.get(DailyCashSession, session_id)
        if sess is None:
            raise ValueError(f"Session {session_id} not found")

    txs = list(
        (
            await db.scalars(
                select(CashTransaction)
                .where(
                    CashTransaction.session_id == session_id,
                    CashTransaction.is_deleted.is_(False),
                )
                .order_by(CashTransaction.id)
            )
        ).all()
    )

    all_confirmed = list(
        (
            await db.scalars(
                select(NakladnoyPayment)
                .where(
                    NakladnoyPayment.session_id == session_id,
                    NakladnoyPayment.status == "confirmed",
                )
                .order_by(NakladnoyPayment.id)
            )
        ).all()
    )
    nakladnoys = [
        n
        for n in all_confirmed
        if not n.is_debt and normalize_payment_method(getattr(n, "payment_method", "cash")) == "cash"
    ]
    noncash_nakladnoys = [
        n
        for n in all_confirmed
        if not n.is_debt
        and normalize_payment_method(getattr(n, "payment_method", "cash")) in ("card", "transfer", "kassa")
    ]
    debt_nakladnoys = [n for n in all_confirmed if n.is_debt]

    sup_returns = list(
        (
            await db.scalars(
                select(SupplierReturn)
                .where(
                    SupplierReturn.session_id == session_id,
                    SupplierReturn.is_deleted.is_(False),
                )
                .order_by(SupplierReturn.id)
            )
        ).all()
    )
    sup_ret_cash = sum(
        float(r.amount) for r in sup_returns if normalize_refund_method(r.refund_method) == "cash"
    )
    sup_ret_card = sum(
        float(r.amount) for r in sup_returns if normalize_refund_method(r.refund_method) == "card"
    )
    sup_ret_transfer = sum(
        float(r.amount) for r in sup_returns if normalize_refund_method(r.refund_method) == "transfer"
    )
    sup_ret_offset = sum(
        float(r.amount) for r in sup_returns if normalize_refund_method(r.refund_method) == "offset"
    )
    sup_ret_total = sup_ret_cash + sup_ret_card + sup_ret_transfer + sup_ret_offset

    opening = float(sess.opening_balance or 0.0)
    main_in = sum(t.amount for t in txs if t.source_type == "main")
    main_return_today = sum(t.amount for t in txs if t.source_type == "main_return")
    kassa_debt_today = sum(t.amount for t in txs if t.source_type == "kassa_debt")
    kassa_repay_today = sum(t.amount for t in txs if t.source_type == "kassa_repay")
    expense_today = sum(t.amount for t in txs if t.source_type == "expense")
    total_available_inflow = (
        opening + main_in - main_return_today + kassa_debt_today - kassa_repay_today + sup_ret_cash
    )
    total_nakladnoy_spent = sum(n.amount for n in nakladnoys)
    total_card_spent = sum(
        n.amount
        for n in noncash_nakladnoys
        if normalize_payment_method(getattr(n, "payment_method", "cash")) == "card"
    )
    total_transfer_spent = sum(
        n.amount
        for n in noncash_nakladnoys
        if normalize_payment_method(getattr(n, "payment_method", "cash")) == "transfer"
    )
    total_kassa_spent = sum(
        n.amount
        for n in noncash_nakladnoys
        if normalize_payment_method(getattr(n, "payment_method", "cash")) == "kassa"
    )
    total_debt_nakladnoy = sum(n.amount for n in debt_nakladnoys)
    expected_cash = total_available_inflow - total_nakladnoy_spent - expense_today

    if abs(sess.expected_cash - expected_cash) > 0.001:
        sess.expected_cash = expected_cash
        if sess.actual_counted_cash is not None:
            sess.difference = sess.actual_counted_cash - expected_cash
        await db.commit()
        await db.refresh(sess)

    outstanding_debt = await get_outstanding_kassa_debt(db)
    unpaid_cnt, unpaid_tot = (
        await db.execute(
            select(
                func.count(NakladnoyPayment.id),
                func.coalesce(func.sum(NakladnoyPayment.amount), 0),
            ).where(
                NakladnoyPayment.status == "confirmed",
                NakladnoyPayment.is_debt.is_(True),
            )
        )
    ).one()

    recs = list(
        (
            await db.scalars(
                select(CashReconciliation)
                .where(CashReconciliation.session_id == session_id)
                .order_by(CashReconciliation.created_at, CashReconciliation.id)
            )
        ).all()
    )

    parent_ids = {
        int(m.group(1))
        for n in [*nakladnoys, *noncash_nakladnoys]
        if (m := _PARTIAL_PAY_RE.search(n.note or ""))
    }
    parent_dates: Dict[int, str] = {}
    if parent_ids:
        rows = (
            await db.execute(
                select(
                    NakladnoyPayment.id,
                    NakladnoyPayment.origin_session_id,
                    DailyCashSession.report_date,
                )
                .join(DailyCashSession, DailyCashSession.id == NakladnoyPayment.session_id)
                .where(NakladnoyPayment.id.in_(parent_ids))
            )
        ).all()
        extra_orig_sids = {int(osid) for _, osid, _ in rows if osid is not None}
        extra_orig_dates: Dict[int, str] = {}
        if extra_orig_sids:
            extra_rows = (
                await db.execute(
                    select(DailyCashSession.id, DailyCashSession.report_date).where(
                        DailyCashSession.id.in_(extra_orig_sids)
                    )
                )
            ).all()
            extra_orig_dates = {int(sid): str(rd) for sid, rd in extra_rows}
        for pid, posid, rd in rows:
            parent_dates[int(pid)] = (
                extra_orig_dates.get(int(posid), str(rd)) if posid is not None else str(rd)
            )

    origin_sids = {
        int(n.origin_session_id)
        for n in [*nakladnoys, *noncash_nakladnoys]
        if getattr(n, "origin_session_id", None) is not None
    }
    origin_session_dates: Dict[int, str] = {}
    if origin_sids:
        os_rows = (
            await db.execute(
                select(DailyCashSession.id, DailyCashSession.report_date).where(
                    DailyCashSession.id.in_(origin_sids)
                )
            )
        ).all()
        origin_session_dates = {int(sid): str(rd) for sid, rd in os_rows}

    settled_rows = (
        await db.execute(
            select(NakladnoyPayment, DailyCashSession.report_date)
            .join(DailyCashSession, DailyCashSession.id == NakladnoyPayment.session_id)
            .where(
                NakladnoyPayment.origin_session_id == session_id,
                NakladnoyPayment.session_id != session_id,
                NakladnoyPayment.status == "confirmed",
                NakladnoyPayment.is_debt.is_(False),
            )
            .order_by(NakladnoyPayment.id)
        )
    ).all()
    settled_later_naks = [row[0] for row in settled_rows]
    settled_later_paid_dates = {int(row[0].id): str(row[1]) for row in settled_rows}

    breakdown, origin_map = build_payment_breakdown(
        sess.report_date,
        nakladnoys,
        noncash_nakladnoys,
        debt_nakladnoys,
        expense_today,
        parent_dates,
        origin_session_dates=origin_session_dates,
        settled_later_naks=settled_later_naks,
        settled_later_paid_dates=settled_later_paid_dates,
    )

    return SessionSummary(
        session=sess,
        opening_balance=opening,
        main_cash_in=main_in,
        kassa_debt_today=kassa_debt_today,
        kassa_repay_today=kassa_repay_today,
        total_available_inflow=total_available_inflow,
        total_nakladnoy_spent=total_nakladnoy_spent,
        expected_cash=expected_cash,
        total_kassa_debt_outstanding=outstanding_debt,
        cash_transactions=txs,
        confirmed_nakladnoys=nakladnoys,
        debt_nakladnoys=debt_nakladnoys,
        total_debt_nakladnoy=total_debt_nakladnoy,
        all_unpaid_debt_count=int(unpaid_cnt or 0),
        all_unpaid_debt_total=float(unpaid_tot or 0),
        noncash_nakladnoys=noncash_nakladnoys,
        total_card_spent=total_card_spent,
        total_transfer_spent=total_transfer_spent,
        total_kassa_spent=total_kassa_spent,
        expense_today=expense_today,
        main_return_today=main_return_today,
        reconciliations=recs,
        payment_breakdown=breakdown,
        payment_origin=origin_map,
        settled_later_nakladnoys=settled_later_naks,
        settled_later_paid_dates=settled_later_paid_dates,
        supplier_returns=sup_returns,
        supplier_return_cash_today=sup_ret_cash,
        supplier_return_card_today=sup_ret_card,
        supplier_return_transfer_today=sup_ret_transfer,
        supplier_return_offset_today=sup_ret_offset,
        supplier_return_total_today=sup_ret_total,
    )


async def add_cash_transaction(
    db: AsyncSession,
    amount: float,
    source_type: str = "main",
    note: str = "",
    session_id: Optional[int] = None,
    created_by: Optional[int] = None,
    created_by_name: Optional[str] = None,
) -> CashTransaction:
    """Record a cash-in, kassa debt, or kassa repayment transaction in the active session.

    When ``source_type == 'kassa_repay'``, any outstanding nakladnoys paid via ``kassa``
    that fit within the repayment amount are automatically converted to ``cash`` (Naqd)
    and deducted from the repayment transaction so balances never double-deduct.
    """
    if session_id is None:
        sess = await get_or_create_open_session(db)
        session_id = sess.id
    else:
        sess = await db.get(DailyCashSession, session_id)
    staff_name = (
        await resolve_staff_name(db, created_by, created_by_name) if created_by else None
    )

    remaining_amount = float(amount)
    converted_naks: List[NakladnoyPayment] = []
    converted_total = 0.0
    touched_sessions: set[int] = {int(session_id)}

    if source_type == "kassa_repay" and remaining_amount > 0.5:
        kassa_naks = list(
            (
                await db.scalars(
                    select(NakladnoyPayment)
                    .where(
                        NakladnoyPayment.status == "confirmed",
                        NakladnoyPayment.is_debt.is_(False),
                        NakladnoyPayment.payment_method == "kassa",
                    )
                    .order_by(NakladnoyPayment.id)
                )
            ).all()
        )
        now_utc_ts = datetime.now(timezone.utc)
        for nak in kassa_naks:
            nak_amt = float(nak.amount or 0.0)
            if nak_amt <= 0 or nak_amt > remaining_amount + 0.5:
                continue
            orig_sid = int(nak.session_id)
            if orig_sid != int(session_id):
                orig_sess = await db.get(DailyCashSession, orig_sid)
                if orig_sess is not None and orig_sess.status == "closed":
                    nak.session_id = int(session_id)
                    tag_note = f"Kassa ({orig_sess.report_date}) qaytarildi"
                    cur_note = (nak.note or "").strip()
                    if tag_note not in cur_note:
                        nak.note = f"{cur_note} | {tag_note}".strip(" |")
                touched_sessions.add(orig_sid)
            nak.payment_method = "cash"
            nak.paid_at = now_utc_ts
            remaining_amount -= nak_amt
            converted_total += nak_amt
            converted_naks.append(nak)

        if converted_naks:
            await log_action(
                db,
                "kassa_repay_convert",
                "cash",
                int(session_id),
                f"{len(converted_naks)} ta kassa nakladnoy ({converted_total:.0f} so'm) Naqd ga o'tkazildi",
                user_id=created_by,
            )

        if remaining_amount < 0.5:
            await db.commit()
            for sid in touched_sessions:
                await _sync_session_expected_cash(db, sid)
            conv_note = (
                f"{note.strip()} | {len(converted_naks)} ta kassa nakladnoy Naqd ga o'tdi"
                if note.strip()
                else f"{len(converted_naks)} ta kassa nakladnoy Naqd ga o'tdi"
            )
            virtual_tx = CashTransaction(
                id=0,
                session_id=int(session_id),
                amount=float(amount),
                source_type=source_type,
                note=conv_note,
                is_deleted=False,
                created_at=datetime.now(timezone.utc),
                created_by=int(created_by) if created_by else None,
                created_by_name=staff_name,
            )
            virtual_tx._converted_nakladnoys = converted_naks  # type: ignore[attr-defined]
            return virtual_tx

    tx = CashTransaction(
        session_id=session_id,
        amount=round(remaining_amount, 2),
        source_type=source_type,
        note=note.strip(),
        is_deleted=False,
        created_by=int(created_by) if created_by else None,
        created_by_name=staff_name,
    )
    db.add(tx)
    await db.commit()
    await db.refresh(tx)
    for sid in touched_sessions:
        await _sync_session_expected_cash(db, sid)
    tx._converted_nakladnoys = converted_naks  # type: ignore[attr-defined]
    return tx


async def update_cash_transaction(
    db: AsyncSession,
    tx_id: int,
    new_amount: Optional[float] = None,
    new_note: Optional[str] = None,
    user_id: Optional[int] = None,
) -> Optional[CashTransaction]:
    """Edit an existing cash transaction and recalculate session balance."""
    tx = await db.get(CashTransaction, tx_id)
    if tx is None or tx.is_deleted:
        return None
    old = f"summa={tx.amount:.0f}, izoh={tx.note}"
    if new_amount is not None:
        tx.amount = float(new_amount)
    if new_note is not None:
        tx.note = new_note.strip()
    await db.commit()
    await db.refresh(tx)
    await log_action(db, "edit", "cash", tx.id, f"{old} -> summa={tx.amount:.0f}, izoh={tx.note}", user_id=user_id)
    await _sync_session_expected_cash(db, tx.session_id)
    return tx


async def delete_cash_transaction(
    db: AsyncSession, tx_id: int, user_id: Optional[int] = None
) -> Optional[CashTransaction]:
    """Soft-delete a cash transaction and recalculate session balance."""
    tx = await db.get(CashTransaction, tx_id)
    if tx is None or tx.is_deleted:
        return None
    tx.is_deleted = True
    await db.commit()
    await db.refresh(tx)
    await log_action(db, "delete", "cash", tx.id, f"summa={tx.amount:.0f}, izoh={tx.note}", user_id=user_id)
    await _sync_session_expected_cash(db, tx.session_id)
    return tx


async def restore_cash_transaction(
    db: AsyncSession, tx_id: int, user_id: Optional[int] = None
) -> Optional[CashTransaction]:
    """Undo soft-delete on a CashTransaction and recalculate session balance."""
    tx = await db.get(CashTransaction, tx_id)
    if tx is None:
        return None
    if tx.is_deleted:
        tx.is_deleted = False
        await db.commit()
        await db.refresh(tx)
        await log_action(db, "restore", "cash", tx.id, f"summa={tx.amount:.0f}", user_id=user_id)
        await _sync_session_expected_cash(db, tx.session_id)
    return tx


# ---------------------------------------------------------------------------
# Nakladnoy payments (pending, confirmed, editing confirmed)
# ---------------------------------------------------------------------------


async def create_pending_nakladnoy(
    db: AsyncSession,
    supplier_name: str = "",
    amount: float = 0.0,
    photo_file_id: Optional[str] = None,
    note: Optional[str] = None,
    session_id: Optional[int] = None,
    photo_unique_id: Optional[str] = None,
    original_amount: Optional[float] = None,
    created_by: Optional[int] = None,
    created_by_name: Optional[str] = None,
) -> NakladnoyPayment:
    """Create a pending nakladnoy awaiting user confirmation."""
    if session_id is None:
        sess = await get_or_create_open_session(db)
        session_id = sess.id
    payment = NakladnoyPayment(
        session_id=session_id,
        supplier_name=supplier_name.strip(),
        amount=float(amount),
        original_amount=float(original_amount) if original_amount is not None else None,
        photo_file_id=photo_file_id,
        photo_unique_id=photo_unique_id,
        note=note,
        status="pending",
        created_by=int(created_by) if created_by else None,
        created_by_name=(created_by_name or "").strip()[:128] or None,
    )
    db.add(payment)
    await db.commit()
    await db.refresh(payment)
    return payment


async def resolve_staff_name(
    db: AsyncSession, user_id: Optional[int], telegram_name: Optional[str] = None
) -> Optional[str]:
    """Name to show for a staff member: admin-given role label, else Telegram name, else ID.

    A Telegram name passed in is remembered in staff_profiles, so later actions that only
    know the user id (debt payments, reports) still show a real name.
    """
    if not user_id:
        return (telegram_name or "").strip() or None
    tg = (telegram_name or "").strip()[:128]
    if tg:
        await remember_staff_name(db, int(user_id), tg)
    role = await db.get(UserRole, int(user_id))
    label = (role.label or "").strip() if role is not None else ""
    if label:
        return label[:128]
    if tg:
        return tg
    prof = await db.get(StaffProfile, int(user_id))
    if prof is not None and (prof.full_name or "").strip():
        return prof.full_name.strip()
    return f"ID {user_id}"


_STAFF_NAME_SEEN: Dict[int, str] = {}


async def remember_staff_name(db: AsyncSession, user_id: int, full_name: str) -> None:
    """Upsert a staff member's Telegram name (skips the write when unchanged)."""
    name = (full_name or "").strip()[:128]
    if not user_id or not name or _STAFF_NAME_SEEN.get(int(user_id)) == name:
        return
    prof = await db.get(StaffProfile, int(user_id))
    if prof is None:
        db.add(StaffProfile(user_id=int(user_id), full_name=name))
    elif prof.full_name != name:
        prof.full_name = name
    # Older rows recovered from the audit log only know the user id: give them a name.
    uid = int(user_id)
    await db.execute(
        update(NakladnoyPayment)
        .where(NakladnoyPayment.created_by == uid, NakladnoyPayment.created_by_name.is_(None))
        .values(created_by_name=name)
    )
    await db.execute(
        update(NakladnoyPayment)
        .where(NakladnoyPayment.paid_by == uid, NakladnoyPayment.paid_by_name.is_(None))
        .values(paid_by_name=name)
    )
    await db.commit()
    _STAFF_NAME_SEEN[uid] = name


async def get_nakladnoy(db: AsyncSession, payment_id: int) -> Optional[NakladnoyPayment]:
    """Fetch a single NakladnoyPayment by id."""
    return await db.get(NakladnoyPayment, payment_id)


async def get_nakladnoy_session_seq(
    db: AsyncSession, payment: Optional[NakladnoyPayment]
) -> Optional[int]:
    """Return 1-based ordinal of a confirmed nakladnoy within its daily session."""
    if payment is None or payment.status != "confirmed":
        return None
    cnt = await db.scalar(
        select(func.count(NakladnoyPayment.id)).where(
            NakladnoyPayment.session_id == payment.session_id,
            NakladnoyPayment.status == "confirmed",
            NakladnoyPayment.id <= payment.id,
        )
    )
    return int(cnt) if cnt else 1


async def find_nakladnoy_by_photo_unique_id(
    db: AsyncSession, photo_unique_id: str
) -> Optional[NakladnoyPayment]:
    """Find latest non-deleted nakladnoy sharing a Telegram photo_unique_id (confirmed preferred)."""
    if not photo_unique_id:
        return None
    stmt = (
        select(NakladnoyPayment)
        .where(
            NakladnoyPayment.photo_unique_id == photo_unique_id,
            NakladnoyPayment.status != "deleted",
        )
        .order_by(desc(NakladnoyPayment.id))
        .limit(10)
    )
    rows = list((await db.scalars(stmt)).all())
    for row in rows:
        if row.status == "confirmed":
            return row
    return rows[0] if rows else None


async def find_duplicate_confirmed_nakladnoy(
    db: AsyncSession, session_id: int, supplier_name: str, amount: float, exclude_id: Optional[int] = None
) -> Optional[NakladnoyPayment]:
    """Check if a confirmed nakladnoy with same supplier and amount already exists in this session."""
    stmt = select(NakladnoyPayment).where(
        NakladnoyPayment.session_id == session_id,
        NakladnoyPayment.status == "confirmed",
        NakladnoyPayment.amount == float(amount),
    )
    rows = (await db.scalars(stmt)).all()
    target = supplier_name.strip().lower()
    for row in rows:
        if exclude_id is not None and row.id == exclude_id:
            continue
        if row.supplier_name.strip().lower() == target:
            return row
    return None


async def confirm_nakladnoy(
    db: AsyncSession,
    payment_id: int,
    group_chat_id: Optional[int] = None,
    group_message_id: Optional[int] = None,
    user_id: Optional[int] = None,
    is_debt: bool = False,
    payment_method: str = "cash",
) -> Optional[NakladnoyPayment]:
    """Confirm a pending nakladnoy payment (cash/card/transfer or debt) and attach group metadata."""
    payment = await db.get(NakladnoyPayment, payment_id)
    if payment is None or payment.status == "deleted":
        return None
    pm = "cash" if is_debt else normalize_payment_method(payment_method)
    payment.status = "confirmed"
    payment.is_debt = bool(is_debt)
    payment.payment_method = pm
    payment.paid_at = None if is_debt else datetime.now(timezone.utc)
    if group_chat_id is not None:
        payment.group_chat_id = group_chat_id
    if group_message_id is not None:
        payment.group_message_id = group_message_id
    await db.commit()
    await db.refresh(payment)
    if is_debt:
        action = "confirm_debt"
        tag = " [QARZ]"
    elif pm == "card":
        action = "confirm_card"
        tag = " [KARTA]"
    elif pm == "transfer":
        action = "confirm_transfer"
        tag = " [O'TKAZMA]"
    elif pm == "kassa":
        action = "confirm_kassa"
        tag = " [KASSA]"
    else:
        action = "confirm"
        tag = ""
    await log_action(
        db,
        action,
        "nakladnoy",
        payment.id,
        f"{payment.supplier_name} / {payment.amount:.0f}" + tag,
        user_id=user_id,
    )
    await _sync_session_expected_cash(db, payment.session_id)
    return payment


async def list_unpaid_debt_nakladnoys(
    db: AsyncSession,
) -> List[Tuple[NakladnoyPayment, str]]:
    """Return all confirmed unpaid credit nakladnoys (newest first) across all sessions."""
    stmt = (
        select(NakladnoyPayment, DailyCashSession.report_date)
        .join(DailyCashSession, DailyCashSession.id == NakladnoyPayment.session_id)
        .where(
            NakladnoyPayment.status == "confirmed",
            NakladnoyPayment.is_debt.is_(True),
        )
        .order_by(desc(NakladnoyPayment.id))
    )
    return list((await db.execute(stmt)).all())


async def mark_nakladnoy_as_debt(
    db: AsyncSession, payment_id: int, user_id: Optional[int] = None
) -> Optional[NakladnoyPayment]:
    """Convert a confirmed paid nakladnoy into unpaid debt and restore cash-on-hand."""
    payment = await db.get(NakladnoyPayment, payment_id)
    if payment is None or payment.status == "deleted":
        return None
    prev_sid = int(payment.session_id)
    orig_sid = getattr(payment, "origin_session_id", None)
    if orig_sid is not None and int(orig_sid) != prev_sid:
        payment.session_id = int(orig_sid)
        payment.origin_session_id = None
        if payment.note:
            cleaned = re.sub(r"\s*\|\s*Qarz \(\d{4}-\d{2}-\d{2}\) to'landi", "", payment.note)
            cleaned = re.sub(r"^Qarz \(\d{4}-\d{2}-\d{2}\) to'landi\s*\|?\s*", "", cleaned)
            payment.note = cleaned.strip(" |")
    payment.status = "confirmed"
    payment.is_debt = True
    payment.payment_method = "cash"
    payment.paid_at = None
    payment.paid_by = None
    payment.paid_by_name = None
    await db.commit()
    await db.refresh(payment)
    await log_action(
        db,
        "mark_debt",
        "nakladnoy",
        payment.id,
        f"{payment.supplier_name} / {payment.amount:.0f}",
        user_id=user_id,
    )
    await _sync_session_expected_cash(db, prev_sid)
    if int(payment.session_id) != prev_sid:
        await _sync_session_expected_cash(db, int(payment.session_id))
    return payment


async def mark_nakladnoy_as_paid(
    db: AsyncSession,
    payment_id: int,
    user_id: Optional[int] = None,
    payment_method: str = "cash",
    partial_amount: Optional[float] = None,
) -> Optional[Tuple[NakladnoyPayment, bool]]:
    """Mark an unpaid debt nakladnoy as paid in full or partially (cash/card/transfer)."""
    payment = await db.get(NakladnoyPayment, payment_id)
    if payment is None or payment.status == "deleted":
        return None
    pm = normalize_payment_method(payment_method)
    payer_name = await resolve_staff_name(db, user_id) if user_id else None

    if (
        payment.is_debt
        and partial_amount is not None
        and 0 < float(partial_amount) < float(payment.amount) - 0.01
    ):
        pay_amt = round(float(partial_amount), 2)
        rem_amt = round(float(payment.amount) - pay_amt, 2)
        if payment.original_amount is None:
            payment.original_amount = float(payment.amount)
        payment.amount = rem_amt
        stamp = format_local_dt(now_local(), "%d.%m %H:%M")
        part_tag = f"Qisman to'landi: {pay_amt:,.0f} ({stamp})".replace(",", " ")
        cur_note = (payment.note or "").strip()
        payment.note = f"{cur_note} | {part_tag}".strip(" |")

        active_sess = await get_or_create_open_session(db)
        parent_orig_sid = (
            int(payment.origin_session_id)
            if getattr(payment, "origin_session_id", None) is not None
            else int(payment.session_id)
        )
        paid_entry = NakladnoyPayment(
            session_id=active_sess.id,
            origin_session_id=parent_orig_sid if parent_orig_sid != int(active_sess.id) else None,
            supplier_name=payment.supplier_name,
            amount=pay_amt,
            original_amount=pay_amt,
            note=f"Qisman to'lov (#{payment.id} qarzidan)",
            status="confirmed",
            is_debt=False,
            payment_method=pm,
            paid_at=datetime.now(timezone.utc),
            created_at=now_local(),
            created_by=int(user_id) if user_id else None,
            created_by_name=payer_name,
            paid_by=int(user_id) if user_id else None,
            paid_by_name=payer_name,
        )
        db.add(paid_entry)
        await db.commit()
        await db.refresh(payment)
        await db.refresh(paid_entry)
        await log_action(
            db,
            "partial_pay",
            "nakladnoy",
            payment.id,
            f"{payment.supplier_name}: -{pay_amt:.0f}, qoldiq={rem_amt:.0f} [{pm.upper()}]",
            user_id=user_id,
        )
        await _sync_session_expected_cash(db, active_sess.id)
        if payment.session_id != active_sess.id:
            await _sync_session_expected_cash(db, payment.session_id)
        return payment, True

    orig_sess = await db.get(DailyCashSession, payment.session_id)
    moved_to_today = False
    if orig_sess is not None and orig_sess.status == "closed":
        active_sess = await get_or_create_open_session(db)
        if active_sess.id != payment.session_id:
            if getattr(payment, "origin_session_id", None) is None:
                payment.origin_session_id = int(payment.session_id)
            payment.session_id = active_sess.id
            tag_note = f"Qarz ({orig_sess.report_date}) to'landi"
            cur_note = (payment.note or "").strip()
            if tag_note not in cur_note:
                payment.note = f"{cur_note} | {tag_note}".strip(" |")
            moved_to_today = True

    was_debt = bool(payment.is_debt)
    payment.status = "confirmed"
    payment.is_debt = False
    payment.payment_method = pm
    payment.paid_at = datetime.now(timezone.utc)
    if was_debt and user_id:
        payment.paid_by = int(user_id)
        payment.paid_by_name = payer_name
    await db.commit()
    await db.refresh(payment)
    pm_suffix = (
        " [KARTA]"
        if pm == "card"
        else (" [O'TKAZMA]" if pm == "transfer" else (" [KASSA]" if pm == "kassa" else ""))
    )
    await log_action(
        db,
        "mark_paid",
        "nakladnoy",
        payment.id,
        f"{payment.supplier_name} / {payment.amount:.0f}"
        + pm_suffix
        + (" (bugunga o'tkazildi)" if moved_to_today else ""),
        user_id=user_id,
    )
    await _sync_session_expected_cash(db, payment.session_id)
    return payment, moved_to_today


async def set_nakladnoy_payment_method(
    db: AsyncSession,
    payment_id: int,
    payment_method: str,
    user_id: Optional[int] = None,
) -> Optional[Tuple[NakladnoyPayment, bool]]:
    """Switch a confirmed nakladnoy's payment method (cash | card | transfer).

    If it was currently an unpaid debt, delegates to ``mark_nakladnoy_as_paid`` so
    closed-day debts roll into today's open session. Returns ``(payment, moved_to_today)``.
    """
    pm = normalize_payment_method(payment_method)
    payment = await db.get(NakladnoyPayment, payment_id)
    if payment is None or payment.status == "deleted":
        return None
    if payment.is_debt:
        return await mark_nakladnoy_as_paid(db, payment_id, user_id=user_id, payment_method=pm)

    old_pm = normalize_payment_method(getattr(payment, "payment_method", "cash"))
    payment.status = "confirmed"
    payment.payment_method = pm
    if payment.paid_at is None:
        payment.paid_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(payment)
    if old_pm != pm:
        pm_tags = {"cash": "NAQD", "card": "KARTA", "transfer": "O'TKAZMA", "kassa": "KASSA"}
        await log_action(
            db,
            f"confirm_{pm}" if pm != "cash" else "confirm_cash",
            "nakladnoy",
            payment.id,
            f"{payment.supplier_name} / {payment.amount:.0f} [{pm_tags.get(pm, pm.upper())}]",
            user_id=user_id,
        )
    await _sync_session_expected_cash(db, payment.session_id)
    return payment, False


async def set_nakladnoy_group_message(
    db: AsyncSession, payment_id: int, group_chat_id: Optional[int], group_message_id: Optional[int]
) -> Optional[NakladnoyPayment]:
    """Store or clear Telegram group chat_id and message_id after posting nakladnoy."""
    payment = await db.get(NakladnoyPayment, payment_id)
    if payment is None:
        return None
    payment.group_chat_id = group_chat_id
    payment.group_message_id = group_message_id
    await db.commit()
    await db.refresh(payment)
    return payment


async def update_nakladnoy(
    db: AsyncSession,
    payment_id: int,
    supplier_name: Optional[str] = None,
    amount: Optional[float] = None,
    note: Optional[str] = None,
    user_id: Optional[int] = None,
    original_amount: Optional[float] = None,
) -> Optional[NakladnoyPayment]:
    """Update a pending or confirmed nakladnoy payment and recalculate session balance."""
    payment = await db.get(NakladnoyPayment, payment_id)
    if payment is None or payment.status == "deleted":
        return None
    old = f"{payment.supplier_name} / {payment.amount:.0f}"
    if supplier_name is not None:
        payment.supplier_name = supplier_name.strip()
    if amount is not None:
        payment.amount = float(amount)
    if original_amount is not None:
        payment.original_amount = float(original_amount)
    if note is not None:
        payment.note = note
    await db.commit()
    await db.refresh(payment)
    await log_action(
        db, "edit", "nakladnoy", payment.id, f"{old} -> {payment.supplier_name} / {payment.amount:.0f}", user_id=user_id
    )
    if payment.status == "confirmed":
        await _sync_session_expected_cash(db, payment.session_id)
    return payment


async def delete_nakladnoy(
    db: AsyncSession, payment_id: int, user_id: Optional[int] = None
) -> Optional[NakladnoyPayment]:
    """Soft-delete a pending or confirmed nakladnoy payment and recalculate session balance."""
    payment = await db.get(NakladnoyPayment, payment_id)
    if payment is None or payment.status == "deleted":
        return None
    was_confirmed = payment.status == "confirmed"
    payment.status = "deleted"
    await db.commit()
    await db.refresh(payment)
    await log_action(
        db, "delete", "nakladnoy", payment.id, f"{payment.supplier_name} / {payment.amount:.0f}", user_id=user_id
    )
    if was_confirmed:
        await _sync_session_expected_cash(db, payment.session_id)
    return payment


async def restore_nakladnoy(
    db: AsyncSession, payment_id: int, user_id: Optional[int] = None
) -> Optional[NakladnoyPayment]:
    """Undo soft-delete on a NakladnoyPayment and recalculate session balance."""
    payment = await db.get(NakladnoyPayment, payment_id)
    if payment is None:
        return None
    if payment.status == "deleted":
        payment.status = "confirmed"
        await db.commit()
        await db.refresh(payment)
        await log_action(
            db, "restore", "nakladnoy", payment.id, f"{payment.supplier_name} / {payment.amount:.0f}", user_id=user_id
        )
        await _sync_session_expected_cash(db, payment.session_id)
    return payment


VALID_RECONCILIATION_KINDS = ("interim", "closing")


async def create_cash_reconciliation(
    db: AsyncSession,
    counted_cash: float,
    *,
    kind: str = "interim",
    note: str = "",
    session_id: Optional[int] = None,
    user_id: Optional[int] = None,
) -> Tuple[CashReconciliation, str]:
    """Save an interim (non-mutating) or closing cash count snapshot for audit history."""
    summary = await compute_session_summary(db, session_id=session_id)
    norm_kind = "closing" if (kind or "").strip().lower() == "closing" else "interim"
    opening = float(summary.opening_balance)
    cash_in = float(
        summary.main_cash_in
        - summary.main_return_today
        + summary.kassa_debt_today
        - summary.kassa_repay_today
        + summary.supplier_return_cash_today
    )
    cash_out = float(summary.total_nakladnoy_spent + summary.expense_today)
    expected = float(summary.expected_cash)
    counted = float(counted_cash)
    rec = CashReconciliation(
        session_id=summary.session.id,
        kind=norm_kind,
        opening_balance=opening,
        cash_in_total=cash_in,
        cash_out_total=cash_out,
        expected_cash=expected,
        counted_cash=counted,
        difference=counted - expected,
        note=(note or "").strip()[:500],
        created_by=user_id,
        created_at=now_local(),
    )
    db.add(rec)
    await db.commit()
    await db.refresh(rec)
    return rec, summary.session.report_date


async def _session_cash_flow_snapshot(
    db: AsyncSession, session_id: int
) -> Tuple[float, float, float]:
    """Compute (opening_balance, cash_in_total, cash_out_total) for a DailyCashSession."""
    sess = await db.get(DailyCashSession, session_id)
    if sess is None:
        return 0.0, 0.0, 0.0
    opening = float(sess.opening_balance or 0.0)
    txs = (
        await db.scalars(
            select(CashTransaction).where(
                CashTransaction.session_id == session_id,
                CashTransaction.is_deleted.is_(False),
            )
        )
    ).all()
    main_in = sum(float(t.amount) for t in txs if t.source_type == "main")
    main_ret = sum(float(t.amount) for t in txs if t.source_type == "main_return")
    k_debt = sum(float(t.amount) for t in txs if t.source_type == "kassa_debt")
    k_repay = sum(float(t.amount) for t in txs if t.source_type == "kassa_repay")
    expense = sum(float(t.amount) for t in txs if t.source_type == "expense")
    cash_spent = float(
        (
            await db.scalar(
                select(func.coalesce(func.sum(NakladnoyPayment.amount), 0.0)).where(
                    NakladnoyPayment.session_id == session_id,
                    NakladnoyPayment.status == "confirmed",
                    NakladnoyPayment.is_debt.is_(False),
                    or_(
                        NakladnoyPayment.payment_method == "cash",
                        NakladnoyPayment.payment_method.is_(None),
                    ),
                )
            )
        )
        or 0.0
    )
    ret_cash = float(
        (
            await db.scalar(
                select(func.coalesce(func.sum(SupplierReturn.amount), 0.0)).where(
                    SupplierReturn.session_id == session_id,
                    SupplierReturn.is_deleted.is_(False),
                    SupplierReturn.refund_method == "cash",
                )
            )
        )
        or 0.0
    )
    return opening, main_in - main_ret + k_debt - k_repay + ret_cash, cash_spent + expense


async def get_cash_reconciliations_report(
    db: AsyncSession,
    *,
    session_id: Optional[int] = None,
    kind: Optional[str] = None,
    limit: int = 80,
    offset: int = 0,
) -> dict:
    """Return enriched reconciliation history (including legacy closed sessions) + overall plus/minus totals."""
    stmt = (
        select(CashReconciliation, DailyCashSession.report_date)
        .join(DailyCashSession, DailyCashSession.id == CashReconciliation.session_id)
        .order_by(desc(CashReconciliation.created_at), desc(CashReconciliation.id))
    )
    if session_id is not None:
        stmt = stmt.where(CashReconciliation.session_id == session_id)
    all_rows = (await db.execute(stmt)).all()

    # Backfill legacy closed sessions that predate the CashReconciliation table
    closing_session_ids = {
        int(rec.session_id) for rec, _ in all_rows if rec.kind == "closing"
    }
    legacy_stmt = (
        select(DailyCashSession)
        .where(
            DailyCashSession.status == "closed",
            DailyCashSession.actual_counted_cash.is_not(None),
        )
        .order_by(desc(DailyCashSession.closed_at), desc(DailyCashSession.id))
    )
    if session_id is not None:
        legacy_stmt = legacy_stmt.where(DailyCashSession.id == session_id)
    legacy_sessions = [
        s for s in (await db.scalars(legacy_stmt)).all()
        if int(s.id) not in closing_session_ids
    ]

    snap_cache: Dict[int, Tuple[float, float, float]] = {}

    async def _get_snap(sid: int) -> Tuple[float, float, float]:
        if sid not in snap_cache:
            snap_cache[sid] = await _session_cash_flow_snapshot(db, sid)
        return snap_cache[sid]

    enriched_all: List[dict] = []
    for rec, r_date in all_rows:
        opening = float(getattr(rec, "opening_balance", 0.0) or 0.0)
        c_in = float(getattr(rec, "cash_in_total", 0.0) or 0.0)
        c_out = float(getattr(rec, "cash_out_total", 0.0) or 0.0)
        if abs(opening) < 0.01 and abs(c_in) < 0.01 and abs(c_out) < 0.01:
            opening, c_in, c_out = await _get_snap(int(rec.session_id))
        enriched_all.append(
            {
                "id": int(rec.id),
                "session_id": int(rec.session_id),
                "report_date": str(r_date or ""),
                "kind": rec.kind,
                "opening_balance": opening,
                "cash_in_total": c_in,
                "cash_out_total": c_out,
                "expected_cash": float(rec.expected_cash),
                "counted_cash": float(rec.counted_cash),
                "difference": float(rec.difference),
                "note": rec.note or "",
                "created_at": format_local_dt(rec.created_at, "%Y-%m-%d %H:%M"),
                "time_hm": format_local_dt(rec.created_at, "%H:%M"),
                "_sort_key": (format_local_dt(rec.created_at, "%Y-%m-%d %H:%M:%S"), int(rec.id)),
            }
        )

    for sess in legacy_sessions:
        opening, c_in, c_out = await _get_snap(int(sess.id))
        expected = float(sess.expected_cash or 0.0)
        counted = float(sess.actual_counted_cash or 0.0)
        diff = float(sess.difference if sess.difference is not None else (counted - expected))
        ts = sess.closed_at or sess.created_at
        enriched_all.append(
            {
                "id": -int(sess.id),
                "session_id": int(sess.id),
                "report_date": str(sess.report_date or ""),
                "kind": "closing",
                "opening_balance": opening,
                "cash_in_total": c_in,
                "cash_out_total": c_out,
                "expected_cash": expected,
                "counted_cash": counted,
                "difference": diff,
                "note": "Yopilgan smena",
                "created_at": format_local_dt(ts, "%Y-%m-%d %H:%M") if ts else str(sess.report_date or ""),
                "time_hm": format_local_dt(ts, "%H:%M") if ts else "—",
                "_sort_key": (
                    format_local_dt(ts, "%Y-%m-%d %H:%M:%S") if ts else str(sess.report_date or ""),
                    -int(sess.id),
                ),
            }
        )

    enriched_all.sort(key=lambda x: x["_sort_key"], reverse=True)

    def _agg(rows_subset: List[dict]) -> dict:
        plus = sum(r["difference"] for r in rows_subset if r["difference"] > 0.5)
        minus = sum(r["difference"] for r in rows_subset if r["difference"] < -0.5)
        exact = sum(1 for r in rows_subset if abs(r["difference"]) <= 0.5)
        return {
            "count": len(rows_subset),
            "total_plus": round(plus, 2),
            "total_minus": round(minus, 2),
            "net_diff": round(plus + minus, 2),
            "exact_count": exact,
            "total_cash_in": round(sum(r["cash_in_total"] for r in rows_subset), 2),
            "total_cash_out": round(sum(r["cash_out_total"] for r in rows_subset), 2),
        }

    closing_rows = [r for r in enriched_all if r["kind"] == "closing"]
    interim_rows = [r for r in enriched_all if r["kind"] != "closing"]
    closing_agg = _agg(closing_rows)
    interim_agg = _agg(interim_rows)

    clean_kind = (kind or "").strip().lower()
    if clean_kind in VALID_RECONCILIATION_KINDS:
        filtered = [r for r in enriched_all if r["kind"] == clean_kind]
    else:
        filtered = enriched_all

    total_count = len(filtered)
    safe_limit = max(1, min(int(limit), 200))
    safe_offset = max(0, int(offset))
    limited = []
    for r in filtered[safe_offset : safe_offset + safe_limit]:
        item = dict(r)
        item.pop("_sort_key", None)
        limited.append(item)

    return {
        "count": len(limited),
        "total_count": total_count,
        "offset": safe_offset,
        "limit": safe_limit,
        "has_more": (safe_offset + len(limited)) < total_count,
        "summary": {
            "closing_count": closing_agg["count"],
            "closing_total_plus": closing_agg["total_plus"],
            "closing_total_minus": closing_agg["total_minus"],
            "closing_net_diff": closing_agg["net_diff"],
            "closing_exact_count": closing_agg["exact_count"],
            "closing_total_cash_in": closing_agg["total_cash_in"],
            "closing_total_cash_out": closing_agg["total_cash_out"],
            "interim_count": interim_agg["count"],
            "interim_total_plus": interim_agg["total_plus"],
            "interim_total_minus": interim_agg["total_minus"],
            "interim_net_diff": interim_agg["net_diff"],
            "interim_exact_count": interim_agg["exact_count"],
        },
        "items": limited,
    }


async def list_cash_reconciliations(
    db: AsyncSession,
    *,
    session_id: Optional[int] = None,
    kind: Optional[str] = None,
    limit: int = 60,
) -> List[Tuple[CashReconciliation, str]]:
    """Return cash reconciliation snapshots ordered newest-first alongside session report_date."""
    stmt = (
        select(CashReconciliation, DailyCashSession.report_date)
        .join(DailyCashSession, DailyCashSession.id == CashReconciliation.session_id)
        .order_by(desc(CashReconciliation.created_at), desc(CashReconciliation.id))
        .limit(max(1, min(limit, 200)))
    )
    if session_id is not None:
        stmt = stmt.where(CashReconciliation.session_id == session_id)
    clean_kind = (kind or "").strip().lower()
    if clean_kind in VALID_RECONCILIATION_KINDS:
        stmt = stmt.where(CashReconciliation.kind == clean_kind)
    rows = (await db.execute(stmt)).all()
    return [(rec, str(report_date or "")) for rec, report_date in rows]


async def delete_cash_reconciliation(
    db: AsyncSession, rec_id: int
) -> Tuple[bool, str]:
    """Delete a temporary interim reconciliation; closing snapshots are protected."""
    rec = await db.get(CashReconciliation, rec_id)
    if rec is None:
        return False, "not_found"
    if rec.kind != "interim":
        return False, "closing_protected"
    await db.delete(rec)
    await db.commit()
    return True, "deleted"


async def close_cash_session(
    db: AsyncSession,
    session_id: int,
    actual_counted_cash: float,
    *,
    note: str = "",
    user_id: Optional[int] = None,
) -> SessionSummary:
    """Close a cash session with actual counted cash and persist the closing sverka."""
    summary = await compute_session_summary(db, session_id)
    sess = summary.session
    closed_ts = now_local()
    opening = float(summary.opening_balance)
    cash_in = float(
        summary.main_cash_in
        - summary.main_return_today
        + summary.kassa_debt_today
        - summary.kassa_repay_today
        + summary.supplier_return_cash_today
    )
    cash_out = float(summary.total_nakladnoy_spent + summary.expense_today)
    expected = float(summary.expected_cash)
    counted = float(actual_counted_cash)
    diff = counted - expected
    sess.actual_counted_cash = counted
    sess.expected_cash = expected
    sess.difference = diff
    sess.status = "closed"
    sess.closed_at = closed_ts
    db.add(
        CashReconciliation(
            session_id=sess.id,
            kind="closing",
            opening_balance=opening,
            cash_in_total=cash_in,
            cash_out_total=cash_out,
            expected_cash=expected,
            counted_cash=counted,
            difference=diff,
            note=(note or "").strip()[:500],
            created_by=user_id,
            created_at=closed_ts,
        )
    )
    await db.commit()
    await db.refresh(sess)
    return await compute_session_summary(db, session_id)


async def reopen_cash_session(db: AsyncSession, session_id: int) -> Optional[DailyCashSession]:
    """Reopen a closed session if user notices a mistake later and wants to edit."""
    current_open = await get_open_session(db)
    if current_open is not None and current_open.id != session_id:
        # Only reopen if current open session has no transactions yet, or keep open session intact
        current_summary = await compute_session_summary(db, current_open.id)
        if not current_summary.cash_transactions and not current_summary.confirmed_nakladnoys:
            await db.delete(current_open)
            await db.commit()
    sess = await db.get(DailyCashSession, session_id)
    if sess is None:
        return None
    sess.status = "open"
    sess.closed_at = None
    await db.commit()
    await db.refresh(sess)
    return sess


async def list_closed_sessions(db: AsyncSession, limit: int = 10) -> List[DailyCashSession]:
    """Return recent closed sessions for history viewing."""
    stmt = (
        select(DailyCashSession)
        .where(DailyCashSession.status == "closed")
        .order_by(desc(DailyCashSession.id))
        .limit(limit)
    )
    return list((await db.scalars(stmt)).all())


async def list_all_sessions(
    db: AsyncSession,
    limit: int = 15,
    offset: int = 0,
    date_filter: Optional[str] = None,
) -> List[DailyCashSession]:
    """Return recent open and closed daily sessions ordered newest first with optional pagination/date filter."""
    clean_date = (date_filter or "").strip()[:10]
    safe_limit = max(1, min(int(limit), 200))
    safe_offset = max(0, int(offset))
    if clean_date:
        all_rows = list(
            (await db.scalars(select(DailyCashSession).order_by(desc(DailyCashSession.id)))).all()
        )
        matched = [
            s
            for s in all_rows
            if str(s.report_date or "").startswith(clean_date)
            or (s.created_at and format_local_dt(s.created_at, "%Y-%m-%d") == clean_date)
            or (s.closed_at and format_local_dt(s.closed_at, "%Y-%m-%d") == clean_date)
        ]
        return matched[safe_offset : safe_offset + safe_limit]

    stmt = (
        select(DailyCashSession)
        .order_by(desc(DailyCashSession.id))
        .offset(safe_offset)
        .limit(safe_limit)
    )
    return list((await db.scalars(stmt)).all())


async def count_all_sessions(
    db: AsyncSession,
    date_filter: Optional[str] = None,
) -> int:
    """Count total daily sessions (optionally matching a specific YYYY-MM-DD date)."""
    clean_date = (date_filter or "").strip()[:10]
    if clean_date:
        all_rows = list(
            (await db.scalars(select(DailyCashSession).order_by(desc(DailyCashSession.id)))).all()
        )
        return sum(
            1
            for s in all_rows
            if str(s.report_date or "").startswith(clean_date)
            or (s.created_at and format_local_dt(s.created_at, "%Y-%m-%d") == clean_date)
            or (s.closed_at and format_local_dt(s.closed_at, "%Y-%m-%d") == clean_date)
        )
    cnt = await db.scalar(select(func.count(DailyCashSession.id)))
    return int(cnt or 0)


async def list_recent_nakladnoys(
    db: AsyncSession, limit: int = 50, offset: int = 0
) -> List[NakladnoyPayment]:
    """Return recent confirmed nakladnoy payments across all days."""
    stmt = (
        select(NakladnoyPayment)
        .where(NakladnoyPayment.status == "confirmed")
        .order_by(desc(NakladnoyPayment.id))
        .offset(offset)
        .limit(limit)
    )
    return list((await db.scalars(stmt)).all())


async def list_recent_cash_transactions(
    db: AsyncSession, limit: int = 50, offset: int = 0
) -> List[CashTransaction]:
    """Return recent non-deleted cash-in and kassa-debt transactions across all days."""
    stmt = (
        select(CashTransaction)
        .where(CashTransaction.is_deleted.is_(False))
        .order_by(desc(CashTransaction.id))
        .offset(offset)
        .limit(limit)
    )
    return list((await db.scalars(stmt)).all())


# ---------------------------------------------------------------------------
# Prixod (ITOG) Reports
# ---------------------------------------------------------------------------


async def save_prixod_report(
    db: AsyncSession,
    report_date: str,
    total_cost: float,
    total_price: float,
    formatted_text: str,
    rows_data: List[dict],
) -> PrixodReport:
    """Persist a draft PrixodReport and its parsed line items."""
    report = PrixodReport(
        report_date=report_date,
        total_cost=float(total_cost),
        total_price=float(total_price),
        formatted_text=formatted_text,
        status="draft",
    )
    db.add(report)
    await db.flush()

    for idx, r in enumerate(rows_data, start=1):
        db.add(
            PrixodRow(
                report_id=report.id,
                row_num=r.get("row_num", idx),
                supplier_raw=r.get("supplier_raw", ""),
                supplier_display=r.get("supplier_display", ""),
                note_raw=r.get("note_raw", ""),
                cost=float(r.get("cost", 0.0)),
                price=float(r.get("price", 0.0)),
                category=r.get("category", "nakladnoy"),
                old_date_label=r.get("old_date_label"),
                created_at_str=r.get("created_at_str", ""),
            )
        )
    await db.commit()
    return await get_prixod_report(db, report.id)  # type: ignore[return-value]


async def get_prixod_report(db: AsyncSession, report_id: int) -> Optional[PrixodReport]:
    """Fetch PrixodReport eager-loading its rows."""
    stmt = (
        select(PrixodReport)
        .options(selectinload(PrixodReport.rows))
        .where(PrixodReport.id == report_id)
    )
    return await db.scalar(stmt)


async def list_prixod_reports(db: AsyncSession, limit: int = 10) -> List[PrixodReport]:
    """Fetch recent PrixodReports."""
    stmt = (
        select(PrixodReport)
        .options(selectinload(PrixodReport.rows))
        .order_by(desc(PrixodReport.id))
        .limit(limit)
    )
    return list((await db.scalars(stmt)).all())


async def mark_prixod_published(
    db: AsyncSession,
    report_id: int,
    formatted_text: str,
    group_chat_id: Optional[int] = None,
    group_message_id: Optional[int] = None,
) -> Optional[PrixodReport]:
    """Mark PrixodReport as published and save group message reference."""
    report = await get_prixod_report(db, report_id)
    if report is None:
        return None
    report.status = "published"
    report.formatted_text = formatted_text
    if group_chat_id is not None:
        report.group_chat_id = group_chat_id
    if group_message_id is not None:
        report.group_message_id = group_message_id
    await db.commit()
    return await get_prixod_report(db, report_id)


# ---------------------------------------------------------------------------
# App Preferences & Amount Rounding
# ---------------------------------------------------------------------------


async def get_app_setting(db: AsyncSession, key: str, default: str = "") -> str:
    """Read a bot preference value from app_settings."""
    obj = await db.get(AppSetting, key)
    return obj.value if obj is not None else default


async def set_app_setting(db: AsyncSession, key: str, value: str) -> AppSetting:
    """Persist a bot preference value in app_settings."""
    obj = await db.get(AppSetting, key)
    if obj is None:
        obj = AppSetting(key=key, value=value)
        db.add(obj)
    else:
        obj.value = value
    await db.commit()
    await db.refresh(obj)
    return obj


def round_nakladnoy_amount(amount: float, mode: str = "floor_1000") -> float:
    """
    Round AI-extracted nakladnoy amount according to user preference.

    Modes:
    - "floor_1000": 192 620 -> 192 000 (default, drops odd hundreds/so'm)
    - "nearest_1000": 192 620 -> 193 000
    - "none": 192 620 -> 192 620
    """
    val = float(amount)
    if val <= 0:
        return 0.0
    if mode == "floor_1000" and val >= 1000:
        return float((int(val) // 1000) * 1000)
    if mode == "nearest_1000" and val >= 1000:
        return float(round(val / 1000.0) * 1000)
    return float(round(val))


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------


async def log_action(
    db: AsyncSession,
    action: str,
    entity: str,
    entity_id: int,
    details: str = "",
    user_id: Optional[int] = None,
) -> None:
    """Persist an audit record (own commit; failures never break the main flow)."""
    try:
        db.add(
            AuditLog(
                action=action,
                entity=entity,
                entity_id=int(entity_id),
                user_id=user_id,
                details=details[:2000],
            )
        )
        await db.commit()
    except Exception:
        await db.rollback()


async def list_audit_logs(db: AsyncSession, limit: int = 20) -> List[AuditLog]:
    """Return the most recent audit records."""
    stmt = select(AuditLog).order_by(desc(AuditLog.id)).limit(limit)
    return list((await db.scalars(stmt)).all())


# ---------------------------------------------------------------------------
# Supplier normalization, suggestions & reconciliation (sverka)
# ---------------------------------------------------------------------------


def _norm_key(name: str) -> str:
    return " ".join(name.strip().lower().split())


_CYR_TO_LAT_MAP: dict[str, str] = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "g",
    "ғ": "g",
    "д": "d",
    "е": "e",
    "ё": "yo",
    "ж": "j",
    "з": "z",
    "и": "i",
    "й": "y",
    "к": "k",
    "қ": "q",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ў": "o",
    "ф": "f",
    "х": "x",
    "ҳ": "h",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "sh",
    "ъ": "",
    "ы": "i",
    "ь": "",
    "э": "e",
    "ю": "yu",
    "я": "ya",
}

# Cursive handwritten lookalikes between Cyrillic & Latin (e.g. handwritten "Ummun" -> "Иттин" / "Ittin")
_CURSIVE_CHAR_MAP: dict[str, str] = {
    # Cyrillic cursive lookalikes -> Latin stroke class
    "и": "u",
    "й": "u",
    "у": "u",
    "ы": "u",
    "ю": "u",
    "т": "m",
    "м": "m",
    "п": "m",
    "н": "m",
    "ш": "m",
    "щ": "m",
    "а": "a",
    "о": "a",
    "ў": "a",
    "я": "a",
    "е": "e",
    "э": "e",
    "ё": "e",
    "р": "p",
    "с": "c",
    "х": "x",
    "ҳ": "x",
    "в": "b",
    "б": "b",
    "к": "k",
    "қ": "k",
    "г": "g",
    "ғ": "g",
    "д": "g",
    "л": "l",
    "з": "z",
    "ж": "j",
    "ч": "r",
    "ф": "f",
    "ц": "u",
    "ъ": "",
    "ь": "",
    # Latin cursive lookalikes -> unified stroke class
    "i": "u",
    "u": "u",
    "y": "u",
    "t": "m",
    "m": "m",
    "n": "m",
    "o": "a",
    "a": "a",
    "s": "c",
    "c": "c",
    "r": "p",
    "p": "p",
    "v": "b",
    "b": "b",
    "q": "k",
    "k": "k",
    "d": "g",
    "g": "g",
    "h": "x",
    "x": "x",
}


def _cyr_to_lat(text: str) -> str:
    """Transliterate Uzbek/Russian Cyrillic string into normalized Latin lowercase."""
    low = _norm_key(text)
    out: list[str] = []
    for ch in low:
        if ch in _CYR_TO_LAT_MAP:
            out.append(_CYR_TO_LAT_MAP[ch])
        elif ch.isalnum() or ch == " ":
            out.append(ch)
    return " ".join("".join(out).split())


def _cursive_skeleton(text: str) -> str:
    """Normalize Cyrillic/Latin text into a handwritten cursive stroke skeleton.

    Example: 'Ummun', 'Уммун', 'Иттин', and 'Ittin' all map to 'ummum'.
    """
    low = _norm_key(text)
    out: list[str] = []
    for ch in low:
        if ch in _CURSIVE_CHAR_MAP:
            out.append(_CURSIVE_CHAR_MAP[ch])
        elif ch.isalnum() or ch == " ":
            out.append(ch)
    return " ".join("".join(out).split())


def _cross_script_similarity(a: str, b: str) -> float:
    """Compute similarity score [0.0..1.0] across raw, Cyrillic<->Latin phonetic, and cursive handwriting."""
    a_low = _norm_key(a)
    b_low = _norm_key(b)
    if not a_low or not b_low:
        return 0.0
    if a_low == b_low:
        return 1.0

    direct = difflib.SequenceMatcher(None, a_low, b_low).ratio()

    a_lat = _cyr_to_lat(a_low)
    b_lat = _cyr_to_lat(b_low)
    phonetic = (
        0.99
        if (a_lat and a_lat == b_lat)
        else difflib.SequenceMatcher(None, a_lat, b_lat).ratio()
    )

    a_cur = _cursive_skeleton(a_low)
    b_cur = _cursive_skeleton(b_low)
    cursive = 0.0
    if len(a_cur) >= 3 and len(b_cur) >= 3:
        raw_cur = difflib.SequenceMatcher(None, a_cur, b_cur).ratio()
        # Penalize if length differs sharply so tiny words don't match long ones
        len_ratio = min(len(a_cur), len(b_cur)) / max(len(a_cur), len(b_cur))
        cursive = raw_cur * (0.75 + 0.21 * len_ratio)

    return max(direct, phonetic, cursive)


def parse_supplier_aliases(raw: str) -> List[str]:
    """Split comma/semicolon/newline-separated supplier aliases into clean unique strings."""
    if not raw:
        return []
    parts = re.split(r"[,;\n]+", raw)
    seen: set[str] = set()
    out: List[str] = []
    for p in parts:
        clean = " ".join(p.strip().split())
        key = _norm_key(clean)
        if clean and key and key not in seen:
            seen.add(key)
            out.append(clean)
    return out


async def _supplier_alias_lookup(db: AsyncSession) -> Dict[str, str]:
    """Map normalized lowercase & Cyrillic->Latin display names and aliases -> canonical display_name."""
    cfgs = await list_suppliers(db, active_only=True)
    mapping: Dict[str, str] = {}
    lat_mapping: Dict[str, str] = {}
    for cfg in cfgs:
        disp = " ".join((cfg.display_name or "").strip().split())
        if disp:
            dk = _norm_key(disp)
            mapping[dk] = disp
            dlat = _cyr_to_lat(disp)
            if len(dlat) >= 2:
                lat_mapping.setdefault(dlat, disp)
        for alias in parse_supplier_aliases(cfg.aliases or ""):
            ak = _norm_key(alias)
            if ak:
                mapping[ak] = disp
            alat = _cyr_to_lat(alias)
            if len(alat) >= 2:
                lat_mapping.setdefault(alat, disp)
    for k, v in lat_mapping.items():
        mapping.setdefault(k, v)
    return mapping


async def get_supplier_aliases_map(db: AsyncSession) -> Dict[str, List[str]]:
    """Return {_norm_key(display_name): [alias, ...]} for all active SupplierConfig records."""
    cfgs = await list_suppliers(db, active_only=True)
    result: Dict[str, List[str]] = {}
    for cfg in cfgs:
        disp = " ".join((cfg.display_name or "").strip().split())
        if not disp:
            continue
        dk = _norm_key(disp)
        aliases = [
            a for a in parse_supplier_aliases(cfg.aliases or "")
            if _norm_key(a) != dk
        ]
        result[dk] = aliases
    return result


async def update_supplier_aliases(
    db: AsyncSession,
    supplier_name: str,
    aliases: List[str],
    user_id: Optional[int] = None,
) -> dict:
    """Set the full list of alternative names (aliases) for a supplier."""
    clean_name = " ".join((supplier_name or "").strip().split())
    if not clean_name:
        raise ValueError("Postavshik nomini kiriting")
    target_key = _norm_key(clean_name)

    cfgs = await list_suppliers(db, active_only=False)
    target_cfg = next(
        (c for c in cfgs if _norm_key(c.display_name) == target_key),
        None,
    )
    cleaned_aliases: List[str] = []
    seen_keys: set[str] = {target_key}
    for raw_a in aliases:
        for part in parse_supplier_aliases(raw_a):
            pk = _norm_key(part)
            if pk and pk not in seen_keys:
                seen_keys.add(pk)
                cleaned_aliases.append(part)

    alias_str = ", ".join(cleaned_aliases)
    if target_cfg is None:
        order_num = max((c.order_num for c in cfgs), default=0) + 1
        target_cfg = SupplierConfig(
            order_num=order_num,
            display_name=clean_name,
            aliases=alias_str,
            default_category="nakladnoy",
            is_active=True,
        )
        db.add(target_cfg)
    else:
        target_cfg.aliases = alias_str
        target_cfg.is_active = True

    await db.commit()
    await db.refresh(target_cfg)
    await log_action(
        db,
        "edit",
        "supplier_aliases",
        target_cfg.id,
        f"{target_cfg.display_name}: [{alias_str}]",
        user_id=user_id,
    )
    return {
        "id": int(target_cfg.id),
        "supplier_name": target_cfg.display_name,
        "aliases": cleaned_aliases,
        "aliases_str": alias_str,
    }


async def find_duplicate_supplier_groups(db: AsyncSession) -> List[dict]:
    """Detect unmerged supplier name duplicates (case & Cyrillic<->Latin variants like Nafis/nafis/нафис)."""
    raw_counts: Counter[str] = Counter()

    nak_names = (
        await db.scalars(
            select(NakladnoyPayment.supplier_name).where(
                NakladnoyPayment.status == "confirmed"
            )
        )
    ).all()
    for s in nak_names:
        clean = " ".join((s or "").strip().split())
        if clean:
            raw_counts[clean] += 1

    debt_names = (
        await db.scalars(
            select(SupplierDebt.supplier_name).where(
                SupplierDebt.is_deleted.is_(False)
            )
        )
    ).all()
    for s in debt_names:
        clean = " ".join((s or "").strip().split())
        if clean:
            raw_counts[clean] += 1

    cfgs = await list_suppliers(db, active_only=True)
    cfg_display_by_norm: Dict[str, str] = {}
    alias_to_cfg_lat: Dict[str, str] = {}
    for c in cfgs:
        disp = " ".join((c.display_name or "").strip().split())
        if not disp:
            continue
        raw_counts.setdefault(disp, 0)
        cfg_display_by_norm[_norm_key(disp)] = disp
        dlat = _cyr_to_lat(disp) or _norm_key(disp)
        for a in parse_supplier_aliases(c.aliases or ""):
            alat = _cyr_to_lat(a) or _norm_key(a)
            if alat:
                alias_to_cfg_lat[alat] = dlat

    groups: Dict[str, List[str]] = {}
    for raw_name in raw_counts:
        lat_key = _cyr_to_lat(raw_name) or _norm_key(raw_name)
        cluster_key = alias_to_cfg_lat.get(lat_key, lat_key)
        groups.setdefault(cluster_key, []).append(raw_name)

    def _is_latin_preferred(name: str) -> int:
        has_cyr = any("а" <= ch.lower() <= "я" or ch.lower() in "ёўқғҳ" for ch in name)
        has_upper = any(ch.isupper() for ch in name)
        return (0 if has_cyr else 2) + (1 if has_upper else 0)

    out: List[dict] = []
    for variants in groups.values():
        if len(variants) < 2:
            continue
        # Pick best suggested canonical name
        cfg_match = next(
            (cfg_display_by_norm[_norm_key(v)] for v in variants if _norm_key(v) in cfg_display_by_norm),
            None,
        )
        ranked = sorted(
            variants,
            key=lambda v: (-raw_counts[v], -_is_latin_preferred(v), v.lower()),
        )
        suggested = cfg_match or ranked[0]
        total_cnt = sum(raw_counts[v] for v in variants)
        out.append(
            {
                "suggested_target": suggested,
                "variants": [{"name": v, "count": int(raw_counts[v])} for v in ranked],
                "total_count": int(total_cnt),
            }
        )

    out.sort(key=lambda g: (-g["total_count"], g["suggested_target"].lower()))
    return out


async def merge_suppliers(
    db: AsyncSession,
    target_name: str,
    source_names: List[str],
    extra_aliases: Optional[List[str]] = None,
    user_id: Optional[int] = None,
) -> dict:
    """Merge multiple supplier names into one canonical target, rewriting history & saving aliases."""
    target = " ".join((target_name or "").strip().split())
    if not target:
        raise ValueError("Asosiy postavshik nomini kiriting")
    target_key = _norm_key(target)

    cleaned_sources: List[str] = []
    merge_keys: set[str] = {target_key}
    for s in source_names:
        cs = " ".join((s or "").strip().split())
        sk = _norm_key(cs)
        if cs and sk:
            merge_keys.add(sk)
            if cs != target and cs not in cleaned_sources:
                cleaned_sources.append(cs)

    # 1. Consolidate SupplierConfig records and collect all aliases
    all_cfgs = await list_suppliers(db, active_only=False)
    matched_cfgs = [c for c in all_cfgs if _norm_key(c.display_name) in merge_keys]

    alias_candidates: List[str] = []
    for c in matched_cfgs:
        if c.display_name:
            alias_candidates.append(c.display_name)
        alias_candidates.extend(parse_supplier_aliases(c.aliases or ""))
    alias_candidates.extend(cleaned_sources)
    for ea in extra_aliases or []:
        alias_candidates.extend(parse_supplier_aliases(ea))

    final_aliases: List[str] = []
    seen_alias_keys: set[str] = {target_key}
    for cand in alias_candidates:
        cc = " ".join(cand.strip().split())
        ck = _norm_key(cc)
        if cc and ck and ck not in seen_alias_keys:
            seen_alias_keys.add(ck)
            final_aliases.append(cc)

    target_cfg: Optional[SupplierConfig] = next(
        (c for c in matched_cfgs if c.display_name == target),
        None,
    )
    if target_cfg is None:
        target_cfg = next(
            (c for c in matched_cfgs if _norm_key(c.display_name) == target_key),
            matched_cfgs[0] if matched_cfgs else None,
        )

    target_cfg_before = (
        {
            "display_name": target_cfg.display_name,
            "aliases": target_cfg.aliases or "",
            "default_category": target_cfg.default_category or "nakladnoy",
            "order_num": int(target_cfg.order_num),
        }
        if target_cfg is not None
        else None
    )
    removed_cfgs_snapshot: List[dict] = []

    removed_cfg_count = 0
    for c in matched_cfgs:
        if target_cfg is not None and c.id != target_cfg.id:
            removed_cfgs_snapshot.append(
                {
                    "display_name": c.display_name,
                    "aliases": c.aliases or "",
                    "default_category": c.default_category or "nakladnoy",
                    "order_num": int(c.order_num),
                }
            )
            await db.delete(c)
            removed_cfg_count += 1
    if removed_cfg_count > 0:
        await db.flush()

    alias_str = ", ".join(final_aliases)
    created_new_target_cfg = target_cfg is None
    if target_cfg is None:
        order_num = max((c.order_num for c in all_cfgs), default=0) + 1
        target_cfg = SupplierConfig(
            order_num=order_num,
            display_name=target,
            aliases=alias_str,
            default_category="nakladnoy",
            is_active=True,
        )
        db.add(target_cfg)
        await db.flush()
    else:
        target_cfg.display_name = target
        target_cfg.aliases = alias_str
        target_cfg.is_active = True

    # 2. Rewrite NakladnoyPayment rows matching any merged key to target_name
    nak_rows = (
        await db.scalars(
            select(NakladnoyPayment).where(
                NakladnoyPayment.status.in_(["confirmed", "pending"])
            )
        )
    ).all()
    updated_nak = 0
    nak_prev_snapshot: List[dict] = []
    for pay in nak_rows:
        if _norm_key(pay.supplier_name or "") in merge_keys and pay.supplier_name != target:
            nak_prev_snapshot.append({"id": int(pay.id), "supplier_name": pay.supplier_name})
            pay.supplier_name = target
            updated_nak += 1

    # 3. Rewrite SupplierDebt rows matching any merged key to target_name
    debt_rows = (
        await db.scalars(
            select(SupplierDebt).where(SupplierDebt.is_deleted.is_(False))
        )
    ).all()
    updated_debts = 0
    debt_prev_snapshot: List[dict] = []
    for debt in debt_rows:
        if _norm_key(debt.supplier_name or "") in merge_keys and debt.supplier_name != target:
            debt_prev_snapshot.append({"id": int(debt.id), "supplier_name": debt.supplier_name})
            debt.supplier_name = target
            updated_debts += 1

    # 4. Save reversible merge snapshot so accidental merges can be undone in 1 tap
    merge_snapshot = {
        "target_name": target,
        "created_new_target_cfg": created_new_target_cfg,
        "target_cfg_id": int(target_cfg.id),
        "target_cfg_before": target_cfg_before,
        "removed_cfgs": removed_cfgs_snapshot,
        "nakladnoy_prev": nak_prev_snapshot,
        "debt_prev": debt_prev_snapshot,
    }
    merge_log = SupplierMergeLog(
        target_name=target,
        merged_sources_json=json.dumps(cleaned_sources, ensure_ascii=False),
        snapshot_json=json.dumps(merge_snapshot, ensure_ascii=False),
        updated_nakladnoys=updated_nak,
        updated_debts=updated_debts,
        is_reverted=False,
        created_by=user_id,
        created_at=now_local(),
    )
    db.add(merge_log)

    await db.commit()
    await db.refresh(target_cfg)
    await db.refresh(merge_log)
    await log_action(
        db,
        "merge",
        "supplier",
        target_cfg.id,
        f"{cleaned_sources} -> {target} (nak={updated_nak}, debts={updated_debts})",
        user_id=user_id,
    )
    return {
        "ok": True,
        "merge_id": int(merge_log.id),
        "target_name": target_cfg.display_name,
        "aliases": final_aliases,
        "aliases_str": alias_str,
        "merged_sources": cleaned_sources,
        "updated_nakladnoys": updated_nak,
        "updated_debts": updated_debts,
        "removed_configs": removed_cfg_count,
    }


async def list_supplier_merge_logs(db: AsyncSession, limit: int = 20) -> List[dict]:
    """Return recent supplier merges (newest first) for 1-tap undo."""
    rows = (
        await db.scalars(
            select(SupplierMergeLog)
            .where(SupplierMergeLog.is_reverted.is_(False))
            .order_by(desc(SupplierMergeLog.id))
            .limit(max(1, min(limit, 50)))
        )
    ).all()
    out: List[dict] = []
    for row in rows:
        try:
            sources = json.loads(row.merged_sources_json or "[]")
            if not isinstance(sources, list):
                sources = []
        except Exception:
            sources = []
        out.append(
            {
                "id": int(row.id),
                "target_name": row.target_name,
                "merged_sources": [str(s) for s in sources],
                "updated_nakladnoys": int(row.updated_nakladnoys or 0),
                "updated_debts": int(row.updated_debts or 0),
                "is_reverted": bool(row.is_reverted),
                "created_at": format_local_dt(row.created_at, "%Y-%m-%d %H:%M"),
            }
        )
    return out


async def undo_supplier_merge(
    db: AsyncSession,
    merge_id: int,
    user_id: Optional[int] = None,
) -> dict:
    """Revert a recorded supplier merge, restoring all checks, debts, and supplier configs."""
    mlog = await db.get(SupplierMergeLog, merge_id)
    if mlog is None:
        raise ValueError("Birlashtirish yozuvi topilmadi")
    if mlog.is_reverted:
        raise ValueError("Bu birlashtirish allaqachon bekor qilingan")

    snap = json.loads(mlog.snapshot_json or "{}")
    restored_nak = 0
    for item in snap.get("nakladnoy_prev") or []:
        pay = await db.get(NakladnoyPayment, int(item["id"]))
        if pay is not None:
            pay.supplier_name = str(item["supplier_name"])
            restored_nak += 1

    restored_debts = 0
    for item in snap.get("debt_prev") or []:
        debt = await db.get(SupplierDebt, int(item["id"]))
        if debt is not None:
            debt.supplier_name = str(item["supplier_name"])
            restored_debts += 1

    # Restore SupplierConfig state
    target_cfg_id = snap.get("target_cfg_id")
    target_cfg = await db.get(SupplierConfig, int(target_cfg_id)) if target_cfg_id else None
    if snap.get("created_new_target_cfg"):
        if target_cfg is not None:
            await db.delete(target_cfg)
            await db.flush()
    elif snap.get("target_cfg_before") and target_cfg is not None:
        before = snap["target_cfg_before"]
        target_cfg.display_name = str(before.get("display_name") or target_cfg.display_name)
        target_cfg.aliases = str(before.get("aliases") or "")
        target_cfg.default_category = str(before.get("default_category") or "nakladnoy")
        await db.flush()

    existing_cfgs = await list_suppliers(db, active_only=False)
    existing_keys = {_norm_key(c.display_name) for c in existing_cfgs}
    for rem in snap.get("removed_cfgs") or []:
        r_disp = str(rem.get("display_name") or "").strip()
        if not r_disp or _norm_key(r_disp) in existing_keys:
            continue
        existing_keys.add(_norm_key(r_disp))
        db.add(
            SupplierConfig(
                order_num=int(rem.get("order_num") or 100),
                display_name=r_disp,
                aliases=str(rem.get("aliases") or ""),
                default_category=str(rem.get("default_category") or "nakladnoy"),
                is_active=True,
            )
        )

    mlog.is_reverted = True
    await db.commit()
    await log_action(
        db,
        "undo_merge",
        "supplier",
        mlog.id,
        f"reverted merge -> {mlog.target_name} (nak={restored_nak}, debts={restored_debts})",
        user_id=user_id,
    )
    return {
        "ok": True,
        "merge_id": int(mlog.id),
        "target_name": mlog.target_name,
        "restored_nakladnoys": restored_nak,
        "restored_debts": restored_debts,
    }


async def split_supplier(
    db: AsyncSession,
    from_supplier: str,
    new_supplier_name: str,
    payment_ids: List[int],
    debt_ids: List[int],
    remove_aliases: Optional[List[str]] = None,
    user_id: Optional[int] = None,
) -> dict:
    """Extract selected checks/debts (and remove alias) out of a supplier into a separate supplier."""
    from_clean = " ".join((from_supplier or "").strip().split())
    new_clean = " ".join((new_supplier_name or "").strip().split())
    if not from_clean or not new_clean:
        raise ValueError("Ta'minotchi nomlarini to'liq kiriting")
    from_key = _norm_key(from_clean)
    new_key = _norm_key(new_clean)
    if from_key == new_key:
        raise ValueError("Yangi nom joriy ta'minotchi nomidan farq qilishi kerak")

    moved_nak = 0
    for pid in {int(x) for x in payment_ids if x is not None}:
        pay = await db.get(NakladnoyPayment, pid)
        if pay is not None and pay.supplier_name != new_clean:
            pay.supplier_name = new_clean
            moved_nak += 1

    moved_debts = 0
    for did in {int(x) for x in debt_ids if x is not None}:
        debt = await db.get(SupplierDebt, did)
        if debt is not None and not debt.is_deleted and debt.supplier_name != new_clean:
            debt.supplier_name = new_clean
            moved_debts += 1

    # Remove extracted name & requested aliases from source SupplierConfig so future writes don't auto-merge back
    rm_keys = {new_key}
    for ra in remove_aliases or []:
        for part in parse_supplier_aliases(ra):
            rk = _norm_key(part)
            if rk:
                rm_keys.add(rk)

    all_cfgs = await list_suppliers(db, active_only=False)
    remaining_aliases: List[str] = []
    from_cfg = next((c for c in all_cfgs if _norm_key(c.display_name) == from_key), None)
    if from_cfg is not None:
        cur_aliases = parse_supplier_aliases(from_cfg.aliases or "")
        remaining_aliases = [
            a for a in cur_aliases
            if _norm_key(a) not in rm_keys and _norm_key(a) != from_key
        ]
        from_cfg.aliases = ", ".join(remaining_aliases)

    # Ensure separated supplier has its own clean SupplierConfig if not already configured
    new_cfg = next((c for c in all_cfgs if _norm_key(c.display_name) == new_key), None)
    if new_cfg is None:
        order_num = max((c.order_num for c in all_cfgs), default=0) + 1
        db.add(
            SupplierConfig(
                order_num=order_num,
                display_name=new_clean,
                aliases="",
                default_category="nakladnoy",
                is_active=True,
            )
        )
    else:
        new_cfg.is_active = True

    await db.commit()
    await log_action(
        db,
        "split",
        "supplier",
        from_cfg.id if from_cfg is not None else 0,
        f"{from_clean} -/-> {new_clean} (nak={moved_nak}, debts={moved_debts})",
        user_id=user_id,
    )
    return {
        "ok": True,
        "from_supplier": from_clean,
        "new_supplier_name": new_clean,
        "moved_nakladnoys": moved_nak,
        "moved_debts": moved_debts,
        "remaining_aliases": remaining_aliases,
    }


async def find_similar_suppliers(
    db: AsyncSession,
    raw_name: str,
    limit: int = 4,
    cutoff: float = 0.64,
) -> List[str]:
    """Find top similar suppliers in DB using Cyrillic<->Latin phonetic + cursive handwriting matching."""
    cleaned = " ".join((raw_name or "").strip().split())
    if not cleaned:
        return []
    low = cleaned.lower()

    alias_map = await _supplier_alias_lookup(db)
    known = await get_all_known_suppliers(db)

    # Candidate key -> canonical display name
    all_lookup: Dict[str, str] = {}
    for k in reversed(known):
        all_lookup[_norm_key(k)] = k
    all_lookup.update(alias_map)

    scored_by_canon: Dict[str, float] = {}
    for cand_key, canon_name in all_lookup.items():
        if canon_name.lower() == low:
            continue
        score = _cross_script_similarity(low, cand_key)
        # Also check first word similarity for multi-word supplier names
        first_word = cand_key.split()[0] if cand_key.split() else ""
        if len(first_word) >= 4 and len(low.split()) == 1:
            score = max(score, _cross_script_similarity(low, first_word) * 0.93)
        if score >= cutoff:
            prev = scored_by_canon.get(canon_name, 0.0)
            if score > prev:
                scored_by_canon[canon_name] = score

    ranked = sorted(scored_by_canon.items(), key=lambda kv: (-kv[1], kv[0]))
    return [name for name, _ in ranked[:limit]]


async def resolve_supplier_name(
    db: AsyncSession, raw_name: str
) -> Tuple[str, Optional[str]]:
    """Normalize supplier name via SupplierConfig aliases & history, returning (canonical, fuzzy_suggestion)."""
    cleaned = " ".join(raw_name.strip().split())
    if not cleaned:
        return "", None
    low = cleaned.lower()

    alias_map = await _supplier_alias_lookup(db)
    if low in alias_map:
        return alias_map[low], None
    lat = _cyr_to_lat(cleaned)
    if len(lat) >= 2 and lat in alias_map:
        return alias_map[lat], None

    hist_rows = (
        await db.scalars(
            select(NakladnoyPayment.supplier_name).where(
                NakladnoyPayment.status == "confirmed"
            )
        )
    ).all()
    casing_counts: Dict[str, Counter[str]] = {}
    lat_counts: Dict[str, Counter[str]] = {}
    for s in hist_rows:
        s_clean = " ".join(s.strip().split())
        if s_clean:
            casing_counts.setdefault(s_clean.lower(), Counter())[s_clean] += 1
            s_lat = _cyr_to_lat(s_clean)
            if len(s_lat) >= 2:
                lat_counts.setdefault(s_lat, Counter())[s_clean] += 1
    hist_canonical = {k: cnt.most_common(1)[0][0] for k, cnt in casing_counts.items()}

    if low in hist_canonical:
        return hist_canonical[low], None

    if len(lat) >= 2 and lat in lat_counts:
        return lat_counts[lat].most_common(1)[0][0], None

    similar = await find_similar_suppliers(db, cleaned, limit=1, cutoff=0.68)
    if similar:
        return cleaned, similar[0]
    return cleaned, None


async def get_recent_suppliers(db: AsyncSession, limit: int = 6) -> List[str]:
    """Return distinct recently paid suppliers ordered most recent first."""
    stmt = (
        select(NakladnoyPayment.supplier_name)
        .where(NakladnoyPayment.status == "confirmed")
        .order_by(desc(NakladnoyPayment.id))
        .limit(limit * 8)
    )
    seen: set[str] = set()
    result: List[str] = []
    for raw in (await db.scalars(stmt)).all():
        name = " ".join(raw.strip().split())
        if name and name.lower() not in seen:
            seen.add(name.lower())
            result.append(name)
            if len(result) >= limit:
                break
    return result


async def get_all_known_suppliers(
    db: AsyncSession, limit: Optional[int] = None
) -> List[str]:
    """Return all distinct canonical suppliers (confirmed history, configs, debts), most recent first."""
    alias_map = await _supplier_alias_lookup(db)
    seen: set[str] = set()
    result: List[str] = []

    def _add(raw_name: str) -> None:
        cleaned = " ".join((raw_name or "").strip().split())
        if not cleaned:
            return
        canon = alias_map.get(_norm_key(cleaned), cleaned)
        key = _norm_key(canon)
        if key and key not in seen:
            seen.add(key)
            result.append(canon)

    paid_rows = (
        await db.scalars(
            select(NakladnoyPayment.supplier_name)
            .where(NakladnoyPayment.status == "confirmed")
            .order_by(desc(NakladnoyPayment.id))
        )
    ).all()
    for sup in paid_rows:
        _add(sup)

    for cfg in await list_suppliers(db, active_only=True):
        _add(cfg.display_name)

    debt_rows = (
        await db.scalars(
            select(SupplierDebt.supplier_name)
            .where(SupplierDebt.is_deleted.is_(False))
            .order_by(desc(SupplierDebt.id))
        )
    ).all()
    for sup in debt_rows:
        _add(sup)

    return result[:limit] if limit is not None else result


async def get_recent_amounts_for_supplier(
    db: AsyncSession, supplier_name: str, limit: int = 3
) -> List[float]:
    """Return last ``limit`` distinct confirmed amounts paid to ``supplier_name``."""
    target = _norm_key(supplier_name)
    if not target:
        return []
    stmt = (
        select(NakladnoyPayment.supplier_name, NakladnoyPayment.amount)
        .where(NakladnoyPayment.status == "confirmed")
        .order_by(desc(NakladnoyPayment.id))
        .limit(120)
    )
    seen: set[int] = set()
    amounts: List[float] = []
    for sup, amt in (await db.execute(stmt)).all():
        if _norm_key(sup) != target:
            continue
        rounded = round(float(amt))
        if rounded > 0 and rounded not in seen:
            seen.add(rounded)
            amounts.append(float(rounded))
            if len(amounts) >= limit:
                break
    return amounts


async def get_supplier_sverka(
    db: AsyncSession, month: str, supplier: Optional[str] = None
) -> List[dict]:
    """Confirmed nakladnoys for ``month`` (YYYY-MM), optionally filtered by supplier."""
    stmt = (
        select(NakladnoyPayment, DailyCashSession.report_date)
        .join(DailyCashSession, DailyCashSession.id == NakladnoyPayment.session_id)
        .where(
            NakladnoyPayment.status == "confirmed",
            NakladnoyPayment.is_debt.is_(False),
            DailyCashSession.report_date.like(f"{month}-%"),
        )
        .order_by(DailyCashSession.report_date, NakladnoyPayment.id)
    )
    rows = (await db.execute(stmt)).all()
    alias_map = await _supplier_alias_lookup(db)
    target = _norm_key(supplier) if supplier else None
    target_canon = alias_map.get(target, target) if target else None

    result: List[dict] = []
    for pay, report_date in rows:
        raw_name = " ".join(pay.supplier_name.strip().split())
        canon_name = alias_map.get(raw_name.lower(), raw_name)
        if target and _norm_key(canon_name) != _norm_key(target_canon or target) and _norm_key(raw_name) != target:
            continue
        result.append(
            {
                "supplier": canon_name,
                "amount": float(pay.amount),
                "original_amount": float(pay.original_amount) if pay.original_amount is not None else None,
                "payment_method": normalize_payment_method(getattr(pay, "payment_method", "cash")),
                "in_group": bool(pay.group_message_id),
                "photo_file_id": pay.photo_file_id,
                "group_chat_id": pay.group_chat_id,
                "group_message_id": pay.group_message_id,
                "date": report_date,
                "time": format_local_dt(pay.created_at, "%H:%M") if pay.created_at else "",
                "note": pay.note or "",
            }
        )
    return result


# ---------------------------------------------------------------------------
# History Search, Range Queries & Period Statistics
# ---------------------------------------------------------------------------


async def search_nakladnoys(
    db: AsyncSession, query: str, limit: int = 25
) -> List[Tuple[NakladnoyPayment, str]]:
    """Search confirmed nakladnoys by date (YYYY-MM-DD / YYYY-MM / DD.MM.YYYY) or supplier/note substring."""
    q = query.strip()
    if not q:
        return []

    date_iso_prefix: Optional[str] = None
    m_dmy = re.fullmatch(r"(\d{2})\.(\d{2})\.(\d{4})", q)
    if m_dmy:
        date_iso_prefix = f"{m_dmy.group(3)}-{m_dmy.group(2)}-{m_dmy.group(1)}"
    elif re.fullmatch(r"\d{4}-\d{2}(?:-\d{2})?", q):
        date_iso_prefix = q

    stmt = (
        select(NakladnoyPayment, DailyCashSession.report_date)
        .join(DailyCashSession, DailyCashSession.id == NakladnoyPayment.session_id)
        .where(NakladnoyPayment.status == "confirmed")
        .order_by(desc(NakladnoyPayment.id))
    )
    if date_iso_prefix:
        stmt = stmt.where(DailyCashSession.report_date.like(f"{date_iso_prefix}%")).limit(limit)
        return list((await db.execute(stmt)).all())

    low = q.lower()
    all_rows = (await db.execute(stmt.limit(500))).all()
    matched: List[Tuple[NakladnoyPayment, str]] = []
    for pay, r_date in all_rows:
        if low in (pay.supplier_name or "").lower() or low in (pay.note or "").lower():
            matched.append((pay, r_date))
            if len(matched) >= limit:
                break
    return matched


async def get_range_report_data(
    db: AsyncSession, date_from: str, date_to: str
) -> dict:
    """Collect sessions, confirmed nakladnoys, cash transactions, and kassa debt across [date_from, date_to]."""
    try:
        lower_bound = (
            datetime.strptime(date_from, "%Y-%m-%d").date() - timedelta(days=7)
        ).strftime("%Y-%m-%d")
    except Exception:
        lower_bound = date_from

    cand_sessions = list(
        (
            await db.scalars(
                select(DailyCashSession)
                .where(
                    DailyCashSession.report_date >= lower_bound,
                    DailyCashSession.report_date <= date_to,
                )
                .order_by(DailyCashSession.report_date, DailyCashSession.id)
            )
        ).all()
    )

    cand_naks = list(
        (
            await db.execute(
                select(NakladnoyPayment, DailyCashSession)
                .join(DailyCashSession, DailyCashSession.id == NakladnoyPayment.session_id)
                .where(
                    NakladnoyPayment.status == "confirmed",
                    NakladnoyPayment.is_debt.is_(False),
                    DailyCashSession.report_date >= lower_bound,
                    DailyCashSession.report_date <= date_to,
                )
                .order_by(NakladnoyPayment.id)
            )
        ).all()
    )
    nak_rows: List[Tuple[NakladnoyPayment, str]] = []
    active_sess_ids: set[int] = set()
    for pay, sess in cand_naks:
        eff_date = effective_tx_local_date(pay.paid_at or pay.created_at, sess)
        if date_from <= eff_date <= date_to:
            nak_rows.append((pay, eff_date))
            active_sess_ids.add(int(sess.id))

    cand_cash = list(
        (
            await db.execute(
                select(CashTransaction, DailyCashSession)
                .join(DailyCashSession, DailyCashSession.id == CashTransaction.session_id)
                .where(
                    CashTransaction.is_deleted.is_(False),
                    DailyCashSession.report_date >= lower_bound,
                    DailyCashSession.report_date <= date_to,
                )
                .order_by(CashTransaction.id)
            )
        ).all()
    )
    cash_rows: List[Tuple[CashTransaction, str]] = []
    for tx, sess in cand_cash:
        eff_date = effective_tx_local_date(tx.created_at, sess)
        if date_from <= eff_date <= date_to:
            cash_rows.append((tx, eff_date))
            active_sess_ids.add(int(sess.id))

    cand_recs = list(
        (
            await db.execute(
                select(CashReconciliation, DailyCashSession)
                .join(DailyCashSession, DailyCashSession.id == CashReconciliation.session_id)
                .where(
                    DailyCashSession.report_date >= lower_bound,
                    DailyCashSession.report_date <= date_to,
                )
                .order_by(CashReconciliation.created_at, CashReconciliation.id)
            )
        ).all()
    )
    rec_rows: List[Tuple[CashReconciliation, str]] = []
    for rec, sess in cand_recs:
        eff_date = effective_tx_local_date(rec.created_at, sess)
        if date_from <= eff_date <= date_to:
            rec_rows.append((rec, eff_date))
            active_sess_ids.add(int(sess.id))

    cand_rets = list(
        (
            await db.execute(
                select(SupplierReturn, DailyCashSession)
                .join(DailyCashSession, DailyCashSession.id == SupplierReturn.session_id)
                .where(
                    SupplierReturn.is_deleted.is_(False),
                    DailyCashSession.report_date >= lower_bound,
                    DailyCashSession.report_date <= date_to,
                )
                .order_by(SupplierReturn.id)
            )
        ).all()
    )
    ret_rows: List[Tuple[SupplierReturn, str]] = []
    for sr, sess in cand_rets:
        eff_date = effective_tx_local_date(sr.created_at, sess)
        if date_from <= eff_date <= date_to:
            ret_rows.append((sr, eff_date))
            active_sess_ids.add(int(sess.id))

    sessions = [
        s
        for s in cand_sessions
        if (date_from <= s.report_date <= date_to) or (int(s.id) in active_sess_ids)
    ]

    kassa_stats = await get_kassa_debt_stats(db, limit=10)
    return {
        "sessions": sessions,
        "nakladnoys": nak_rows,
        "cash_txs": cash_rows,
        "supplier_returns": ret_rows,
        "reconciliations": rec_rows,
        "kassa_stats": kassa_stats,
    }


async def get_period_statistics(db: AsyncSession, date_from: str, date_to: str) -> dict:
    """Compute aggregated spending, supplier returns & top suppliers statistics for [date_from, date_to]."""
    data = await get_range_report_data(db, date_from, date_to)
    nak_rows: List[Tuple[NakladnoyPayment, str]] = data["nakladnoys"]
    cash_rows: List[Tuple[CashTransaction, str]] = data["cash_txs"]
    ret_rows: List[Tuple[SupplierReturn, str]] = data.get("supplier_returns", [])
    alias_map = await _supplier_alias_lookup(db)

    total_spent = sum(float(n.amount) for n, _ in nak_rows)
    count = len(nak_rows)
    pm_totals = {"cash": 0.0, "card": 0.0, "transfer": 0.0, "kassa": 0.0}
    pm_counts = {"cash": 0, "card": 0, "transfer": 0, "kassa": 0}
    by_day: Dict[str, float] = {}
    by_day_count: Dict[str, int] = {}
    by_day_cash_in: Dict[str, float] = {}
    by_day_returns: Dict[str, float] = {}
    by_sup: Dict[str, list] = {}
    by_ret_sup: Dict[str, list] = {}

    for pay, r_date in nak_rows:
        pm = normalize_payment_method(getattr(pay, "payment_method", "cash"))
        pm_totals[pm] = pm_totals.get(pm, 0.0) + float(pay.amount)
        pm_counts[pm] = pm_counts.get(pm, 0) + 1
        by_day[r_date] = by_day.get(r_date, 0.0) + float(pay.amount)
        by_day_count[r_date] = by_day_count.get(r_date, 0) + 1
        raw_name = " ".join(pay.supplier_name.strip().split())
        canon = alias_map.get(raw_name.lower(), raw_name)
        entry = by_sup.setdefault(canon.lower(), [canon, 0, 0.0])
        entry[1] += 1
        entry[2] += float(pay.amount)

    ret_cash = ret_card = ret_transfer = ret_offset = 0.0
    ret_nak_count = 0
    for sr, r_date in ret_rows:
        amt = float(sr.amount or 0.0)
        rm = normalize_refund_method(sr.refund_method)
        if rm == "cash":
            ret_cash += amt
            by_day_cash_in[r_date] = by_day_cash_in.get(r_date, 0.0) + amt
        elif rm == "card":
            ret_card += amt
        elif rm == "transfer":
            ret_transfer += amt
        else:
            ret_offset += amt
        if normalize_return_mode(sr.return_mode) == "nakladnoy":
            ret_nak_count += 1
        by_day_returns[r_date] = by_day_returns.get(r_date, 0.0) + amt
        raw_name = " ".join((sr.supplier_name or "").strip().split()) or "Noma'lum"
        canon = alias_map.get(raw_name.lower(), raw_name)
        r_entry = by_ret_sup.setdefault(canon.lower(), [canon, 0, 0.0])
        r_entry[1] += 1
        r_entry[2] += amt

    ret_total = ret_cash + ret_card + ret_transfer + ret_offset
    ret_count = len(ret_rows)

    expense_spent = 0.0
    for tx, r_date in cash_rows:
        if tx.source_type == "main":
            by_day_cash_in[r_date] = by_day_cash_in.get(r_date, 0.0) + float(tx.amount)
        elif tx.source_type == "main_return":
            by_day_cash_in[r_date] = by_day_cash_in.get(r_date, 0.0) - float(tx.amount)
        elif tx.source_type == "expense":
            expense_spent += float(tx.amount)
            by_day[r_date] = by_day.get(r_date, 0.0) + float(tx.amount)

    is_single_day = date_from == date_to
    if is_single_day:
        by_hour_spent: Dict[int, float] = {}
        by_hour_count: Dict[int, int] = {}
        by_hour_cash_in: Dict[int, float] = {}
        by_hour_returns: Dict[int, float] = {}
        for pay, _ in nak_rows:
            hr_str = format_local_dt(pay.created_at, "%H")
            hr = int(hr_str) if hr_str.isdigit() else 12
            by_hour_spent[hr] = by_hour_spent.get(hr, 0.0) + float(pay.amount)
            by_hour_count[hr] = by_hour_count.get(hr, 0) + 1
        for tx, _ in cash_rows:
            hr_str = format_local_dt(tx.created_at, "%H")
            hr = int(hr_str) if hr_str.isdigit() else 12
            if tx.source_type == "main":
                by_hour_cash_in[hr] = by_hour_cash_in.get(hr, 0.0) + float(tx.amount)
            elif tx.source_type == "main_return":
                by_hour_cash_in[hr] = by_hour_cash_in.get(hr, 0.0) - float(tx.amount)
            elif tx.source_type == "expense":
                by_hour_spent[hr] = by_hour_spent.get(hr, 0.0) + float(tx.amount)
        for sr, _ in ret_rows:
            hr_str = format_local_dt(sr.created_at, "%H")
            hr = int(hr_str) if hr_str.isdigit() else 12
            by_hour_returns[hr] = by_hour_returns.get(hr, 0.0) + float(sr.amount or 0.0)
            if normalize_refund_method(sr.refund_method) == "cash":
                by_hour_cash_in[hr] = by_hour_cash_in.get(hr, 0.0) + float(sr.amount or 0.0)

        active_hours = set(by_hour_spent.keys()) | set(by_hour_cash_in.keys()) | set(by_hour_returns.keys())
        is_today = date_from == today_iso()
        if active_hours:
            start_hr = max(0, min(8, min(active_hours)))
            end_hr = (
                min(23, max(max(active_hours), now_local().hour))
                if is_today
                else min(23, max(max(active_hours), 20))
            )
            if end_hr - start_hr < 5:
                end_hr = min(23, start_hr + 5)
            if end_hr - start_hr < 5:
                start_hr = max(0, end_hr - 5)
        else:
            start_hr = 8
            end_hr = max(14, min(20, now_local().hour)) if is_today else 20

        daily_series = [
            {
                "date": f"{h:02d}:00",
                "label": f"{h:02d}:00–{h:02d}:59",
                "full_date": date_from,
                "spent": float(by_hour_spent.get(h, 0.0)),
                "cash_in": round(max(0.0, float(by_hour_cash_in.get(h, 0.0))), 2),
                "returns": float(by_hour_returns.get(h, 0.0)),
                "count": int(by_hour_count.get(h, 0)),
            }
            for h in range(start_hr, end_hr + 1)
        ]
        granularity = "hourly"
    else:
        cal_keys: set[str] = set(by_day.keys()) | set(by_day_cash_in.keys()) | set(by_day_returns.keys())
        try:
            d_start = datetime.strptime(date_from, "%Y-%m-%d").date()
            d_end = datetime.strptime(date_to, "%Y-%m-%d").date()
            span = (d_end - d_start).days
            if 0 <= span <= 90:
                for offset in range(span + 1):
                    cal_keys.add((d_start + timedelta(days=offset)).strftime("%Y-%m-%d"))
        except Exception:
            pass
        all_day_keys = sorted(cal_keys)
        daily_series = [
            {
                "date": d,
                "spent": float(by_day.get(d, 0.0)),
                "cash_in": round(max(0.0, float(by_day_cash_in.get(d, 0.0))), 2),
                "returns": float(by_day_returns.get(d, 0.0)),
                "count": int(by_day_count.get(d, 0)),
            }
            for d in all_day_keys
        ]
        granularity = "daily"

    active_days = len(by_day)
    avg_daily = (total_spent / active_days) if active_days else 0.0
    avg_payment = (total_spent / count) if count else 0.0
    busiest_day = max(by_day.items(), key=lambda kv: kv[1]) if by_day else None

    top_suppliers = []
    for name, cnt, tot in sorted(by_sup.values(), key=lambda x: -x[2])[:10]:
        pct = (tot / total_spent * 100.0) if total_spent > 0 else 0.0
        top_suppliers.append((name, cnt, tot, pct))

    top_return_suppliers = []
    for name, cnt, tot in sorted(by_ret_sup.values(), key=lambda x: -x[2])[:10]:
        pct = (tot / ret_total * 100.0) if ret_total > 0 else 0.0
        top_return_suppliers.append((name, cnt, tot, pct))

    return {
        "date_from": date_from,
        "date_to": date_to,
        "granularity": granularity,
        "total_spent": total_spent,
        "net_spent": max(0.0, total_spent - ret_total),
        "expense_spent": expense_spent,
        "cash_spent": pm_totals["cash"],
        "card_spent": pm_totals["card"],
        "transfer_spent": pm_totals["transfer"],
        "kassa_spent": pm_totals["kassa"],
        "cash_count": pm_counts["cash"],
        "card_count": pm_counts["card"],
        "transfer_count": pm_counts["transfer"],
        "kassa_count": pm_counts["kassa"],
        "payment_count": count,
        "supplier_return_total": ret_total,
        "supplier_return_count": ret_count,
        "supplier_return_cash": ret_cash,
        "supplier_return_card": ret_card,
        "supplier_return_transfer": ret_transfer,
        "supplier_return_offset": ret_offset,
        "supplier_return_nakladnoy_count": ret_nak_count,
        "top_return_suppliers": top_return_suppliers,
        "active_days": active_days,
        "avg_daily_spend": avg_daily,
        "avg_payment": avg_payment,
        "total_cash_in": (
            sum(float(t.amount) for t, _ in cash_rows if t.source_type == "main")
            - sum(float(t.amount) for t, _ in cash_rows if t.source_type == "main_return")
        ),
        "main_returned": sum(float(t.amount) for t, _ in cash_rows if t.source_type == "main_return"),
        "kassa_borrowed": sum(float(t.amount) for t, _ in cash_rows if t.source_type == "kassa_debt"),
        "kassa_repaid": sum(float(t.amount) for t, _ in cash_rows if t.source_type == "kassa_repay"),
        "top_suppliers": top_suppliers,
        "busiest_day": busiest_day,
        "daily_series": daily_series,
    }


# ---------------------------------------------------------------------------
# AI Usage Tracking
# ---------------------------------------------------------------------------


async def record_ai_usage(
    db: AsyncSession,
    kind: str,
    model_name: str = "",
    prompt_tokens: int = 0,
    output_tokens: int = 0,
    total_tokens: int = 0,
    usage_date: Optional[str] = None,
) -> None:
    """Persist one Gemini call or cache hit for daily/monthly cost monitoring."""
    db.add(
        AIUsageLog(
            usage_date=usage_date or today_iso(),
            kind=kind,
            model_name=model_name[:64],
            prompt_tokens=int(prompt_tokens),
            output_tokens=int(output_tokens),
            total_tokens=int(total_tokens),
        )
    )
    await db.commit()


async def get_ai_usage_stats(db: AsyncSession, date_iso: Optional[str] = None) -> dict:
    """Return today's and current month's Gemini call counts and token usage."""
    target = date_iso or today_iso()
    month_prefix = target[:7]

    month_rows = list(
        (
            await db.scalars(
                select(AIUsageLog).where(AIUsageLog.usage_date.like(f"{month_prefix}-%"))
            )
        ).all()
    )
    day_rows = [r for r in month_rows if r.usage_date == target]

    return {
        "date": target,
        "calls": sum(1 for r in day_rows if r.kind in ("photo", "audio")),
        "photo_calls": sum(1 for r in day_rows if r.kind == "photo"),
        "audio_calls": sum(1 for r in day_rows if r.kind == "audio"),
        "cache_hits": sum(1 for r in day_rows if r.kind == "cache_hit"),
        "prompt_tokens": sum(r.prompt_tokens for r in day_rows),
        "output_tokens": sum(r.output_tokens for r in day_rows),
        "total_tokens": sum(r.total_tokens for r in day_rows),
        "month_calls": sum(1 for r in month_rows if r.kind in ("photo", "audio")),
        "month_cache_hits": sum(1 for r in month_rows if r.kind == "cache_hit"),
        "month_tokens": sum(r.total_tokens for r in month_rows),
    }


# ---------------------------------------------------------------------------
# User Roles (RBAC)
# ---------------------------------------------------------------------------


async def list_user_roles(db: AsyncSession) -> List[UserRole]:
    """List dynamically configured user roles."""
    return list((await db.scalars(select(UserRole).order_by(UserRole.created_at))).all())


async def set_user_role(
    db: AsyncSession, user_id: int, role: str, label: str = ""
) -> UserRole:
    """Create or update a Telegram user's role."""
    obj = await db.get(UserRole, int(user_id))
    if obj is None:
        obj = UserRole(user_id=int(user_id), role=role, label=label.strip()[:128])
        db.add(obj)
    else:
        obj.role = role
        if label.strip():
            obj.label = label.strip()[:128]
    await db.commit()
    await db.refresh(obj)
    return obj


async def delete_user_role(db: AsyncSession, user_id: int) -> bool:
    """Remove a dynamically assigned user role."""
    obj = await db.get(UserRole, int(user_id))
    if obj is None:
        return False
    await db.delete(obj)
    await db.commit()
    return True


# ---------------------------------------------------------------------------
# Supplier Debts (Nasiya)
# ---------------------------------------------------------------------------


async def add_supplier_debt(
    db: AsyncSession,
    supplier_name: str,
    entry_type: str,
    amount: float,
    note: str = "",
    user_id: Optional[int] = None,
) -> SupplierDebt:
    """Record goods taken on credit ('debt') or debt repayment ('payment')."""
    canon, _ = await resolve_supplier_name(db, supplier_name)
    entry = SupplierDebt(
        supplier_name=canon or supplier_name.strip(),
        entry_type=entry_type,
        amount=float(amount),
        note=note.strip()[:500],
        is_deleted=False,
    )
    db.add(entry)
    await db.commit()
    await db.refresh(entry)
    await log_action(
        db,
        entry_type,
        "nasiya",
        entry.id,
        f"{entry.supplier_name} / {entry.amount:.0f} ({entry.note})",
        user_id=user_id,
    )
    return entry


async def delete_supplier_debt(
    db: AsyncSession, entry_id: int, user_id: Optional[int] = None
) -> Optional[SupplierDebt]:
    """Soft-delete a supplier debt/payment entry."""
    entry = await db.get(SupplierDebt, entry_id)
    if entry is None or entry.is_deleted:
        return None
    entry.is_deleted = True
    await db.commit()
    await db.refresh(entry)
    await log_action(
        db,
        "delete",
        "nasiya",
        entry.id,
        f"{entry.supplier_name} / {entry.amount:.0f}",
        user_id=user_id,
    )
    return entry


async def get_supplier_debt_balances(db: AsyncSession) -> List[dict]:
    """Compute net nasiya balance (debt - payment) per supplier ordered by highest balance."""
    rows = (
        await db.scalars(
            select(SupplierDebt).where(SupplierDebt.is_deleted.is_(False)).order_by(SupplierDebt.id)
        )
    ).all()
    buckets: Dict[str, dict] = {}
    for row in rows:
        key = _norm_key(row.supplier_name)
        item = buckets.setdefault(
            key, {"supplier": row.supplier_name.strip(), "debt": 0.0, "paid": 0.0, "balance": 0.0}
        )
        if row.entry_type == "debt":
            item["debt"] += float(row.amount)
        else:
            item["paid"] += float(row.amount)
        item["balance"] = item["debt"] - item["paid"]
    return sorted(buckets.values(), key=lambda b: -b["balance"])


async def list_supplier_debt_entries(
    db: AsyncSession, supplier_name: Optional[str] = None, limit: int = 20
) -> List[SupplierDebt]:
    """List recent non-deleted supplier debt/payment entries."""
    stmt = (
        select(SupplierDebt)
        .where(SupplierDebt.is_deleted.is_(False))
        .order_by(desc(SupplierDebt.id))
        .limit(limit * 4 if supplier_name else limit)
    )
    rows = list((await db.scalars(stmt)).all())
    if not supplier_name:
        return rows[:limit]
    target = _norm_key(supplier_name)
    return [r for r in rows if _norm_key(r.supplier_name) == target][:limit]


# ---------------------------------------------------------------------------
# Staff (hodimlar) activity report
# ---------------------------------------------------------------------------

_CASH_TX_KEYS = ("main", "main_return", "kassa_debt", "kassa_repay", "expense")


async def get_staff_report(db: AsyncSession, date_from: str, date_to: str) -> dict:
    """Per staff member over [date_from, date_to] (local dates): nakladnoys submitted (by method),
    debts paid, and cash operations entered. Unknown senders (old rows) go to user_id None."""
    try:
        lower = (datetime.strptime(date_from, "%Y-%m-%d").date() - timedelta(days=7)).isoformat()
    except ValueError:
        lower = date_from

    def in_range(dt: Optional[datetime]) -> bool:
        if dt is None:
            return False
        d = to_local_dt(dt).strftime("%Y-%m-%d")
        return date_from <= d <= date_to

    staff: Dict[Optional[int], dict] = {}

    def row(uid: Optional[int]) -> dict:
        key = int(uid) if uid else None
        if key not in staff:
            staff[key] = {
                "user_id": key,
                "name": "",
                "role": None,
                "nakladnoy_count": 0,
                "nakladnoy_total": 0.0,
                "by_method": {m: {"count": 0, "total": 0.0} for m in (*VALID_PAYMENT_METHODS, "debt")},
                "debts_paid_count": 0,
                "debts_paid_total": 0.0,
                "cash_ops": {k: {"count": 0, "total": 0.0} for k in _CASH_TX_KEYS},
                "last_activity": None,
            }
        return staff[key]

    def touch(r: dict, dt: Optional[datetime]) -> None:
        if dt is None:
            return
        cur = r["last_activity"]
        loc = to_local_dt(dt)
        if cur is None or loc > cur:
            r["last_activity"] = loc

    naks = (
        await db.execute(
            select(NakladnoyPayment)
            .join(DailyCashSession, DailyCashSession.id == NakladnoyPayment.session_id)
            .where(
                NakladnoyPayment.status == "confirmed",
                DailyCashSession.report_date >= lower,
            )
        )
    ).scalars().all()
    for n in naks:
        is_partial_entry = bool(_PARTIAL_PAY_RE.search(n.note or ""))
        if in_range(n.created_at) and not is_partial_entry:
            r = row(n.created_by)
            key = "debt" if n.is_debt else normalize_payment_method(n.payment_method)
            r["nakladnoy_count"] += 1
            r["nakladnoy_total"] += float(n.amount or 0)
            r["by_method"][key]["count"] += 1
            r["by_method"][key]["total"] += float(n.amount or 0)
            touch(r, n.created_at)
        if n.paid_by and not n.is_debt and in_range(n.paid_at):
            r = row(n.paid_by)
            r["debts_paid_count"] += 1
            r["debts_paid_total"] += float(n.amount or 0)
            touch(r, n.paid_at)

    txs = (
        await db.execute(
            select(CashTransaction)
            .join(DailyCashSession, DailyCashSession.id == CashTransaction.session_id)
            .where(CashTransaction.is_deleted.is_(False), DailyCashSession.report_date >= lower)
        )
    ).scalars().all()
    for t in txs:
        if not in_range(t.created_at):
            continue
        r = row(t.created_by)
        op = r["cash_ops"].setdefault(t.source_type, {"count": 0, "total": 0.0})
        op["count"] += 1
        op["total"] += float(t.amount or 0)
        touch(r, t.created_at)

    ids = [uid for uid in staff if uid]
    roles = {
        int(r.user_id): r
        for r in (await db.scalars(select(UserRole).where(UserRole.user_id.in_(ids)))).all()
    } if ids else {}
    profiles = {
        int(p.user_id): p
        for p in (await db.scalars(select(StaffProfile).where(StaffProfile.user_id.in_(ids)))).all()
    } if ids else {}
    admin_ids = set(get_settings().admin_id_list)
    for uid, r in staff.items():
        if uid is None:
            r["name"] = "Noma'lum (eski yozuvlar)"
            continue
        role = roles.get(uid)
        prof = profiles.get(uid)
        r["name"] = (
            (role.label.strip() if role is not None and (role.label or "").strip() else "")
            or (prof.full_name.strip() if prof is not None else "")
            or f"ID {uid}"
        )
        r["role"] = "admin" if uid in admin_ids else (role.role if role is not None else None)

    items = sorted(
        staff.values(),
        key=lambda r: (r["user_id"] is None, -(r["nakladnoy_total"] + r["debts_paid_total"])),
    )
    for r in items:
        r["last_activity"] = (
            r["last_activity"].strftime("%Y-%m-%d %H:%M") if r["last_activity"] else None
        )
    return {
        "date_from": date_from,
        "date_to": date_to,
        "staff": items,
        "totals": {
            "nakladnoy_count": sum(r["nakladnoy_count"] for r in items),
            "nakladnoy_total": sum(r["nakladnoy_total"] for r in items),
            "debts_paid_count": sum(r["debts_paid_count"] for r in items),
            "debts_paid_total": sum(r["debts_paid_total"] for r in items),
        },
    }


# --- Shift close safety check ----------------------------------------------

CLOSE_DIFF_WARN = 100_000  # |counted - expected| at or above this needs a second confirmation
CLOSE_ROUND_DIFF = 500_000  # big round differences usually mean a forgotten entry


def _fmt_sum(v: float) -> str:
    return f"{round(v):,}".replace(",", " ")


def assess_close_risk(summary: "SessionSummary", counted: float) -> List[str]:
    """Plain-text warnings that should stop a shift from being closed with one tap."""
    warnings: List[str] = []
    expected = float(summary.expected_cash or 0)
    diff = float(counted) - expected
    if expected < -0.5:
        warnings.append(
            f"Qo'lda qolishi kerak summa manfiy (−{_fmt_sum(abs(expected))} so'm). "
            "Odatda bu «Pul oldim» yoki kassadan olingan pul kiritilmaganini bildiradi."
        )
    if abs(diff) >= CLOSE_DIFF_WARN:
        kind = "Kamomad" if diff < 0 else "Ortiqcha"
        sign = "−" if diff < 0 else "+"
        warnings.append(f"Farq katta: {kind} {sign}{_fmt_sum(abs(diff))} so'm.")
        if abs(diff) >= CLOSE_ROUND_DIFF and round(abs(diff)) % 50_000 == 0:
            warnings.append(
                "Farq yumaloq summa — biror kirim, kassa amali yoki nakladnoy kiritilmay qolgan bo'lishi mumkin."
            )
    return warnings


def session_staff_activity(summary: "SessionSummary") -> List[dict]:
    """Who moved cash in this shift: nakladnoys paid in cash (today's by sender, old debts by payer)
    and cash operations entered. Unknown authors are grouped as "Noma'lum"."""
    origin = summary.payment_origin or {}
    acc: Dict[str, dict] = {}

    def row(name: Optional[str]) -> dict:
        key = re.sub(r"\s*\(ilova\)$", "", (name or "").strip()) or "Noma'lum"
        return acc.setdefault(
            key,
            {"name": key, "nakladnoy_count": 0, "nakladnoy_total": 0.0, "cash_count": 0, "cash_in": 0.0, "cash_out": 0.0},
        )

    for n in summary.confirmed_nakladnoys:
        who = (n.paid_by_name or n.created_by_name) if n.id in origin else (n.created_by_name or n.paid_by_name)
        r = row(who)
        r["nakladnoy_count"] += 1
        r["nakladnoy_total"] += float(n.amount or 0)
    for t in summary.cash_transactions:
        r = row(t.created_by_name)
        r["cash_count"] += 1
        if t.source_type in ("main", "kassa_debt"):
            r["cash_in"] += float(t.amount or 0)
        else:
            r["cash_out"] += float(t.amount or 0)
    for sr in getattr(summary, "supplier_returns", []) or []:
        if normalize_refund_method(sr.refund_method) == "cash":
            r = row(sr.created_by_name)
            r["cash_count"] += 1
            r["cash_in"] += float(sr.amount or 0)
    return sorted(acc.values(), key=lambda r: (r["name"] == "Noma'lum", -(r["nakladnoy_total"] + r["cash_in"])))


# ---------------------------------------------------------------------------
# Supplier Returns (Postavshikka vozvrat)
# ---------------------------------------------------------------------------


async def add_supplier_return(
    db: AsyncSession,
    *,
    supplier_name: str,
    amount: float,
    return_mode: str = "cash_refund",
    refund_method: str = "cash",
    linked_nakladnoy_id: Optional[int] = None,
    note: str = "",
    photo_file_id: Optional[str] = None,
    session_id: Optional[int] = None,
    created_by: Optional[int] = None,
    created_by_name: Optional[str] = None,
) -> SupplierReturn:
    """Record a supplier return (vozvrat) via cash/card/transfer refund or nakladnoy offset."""
    if session_id is None:
        sess = await get_or_create_open_session(db)
        session_id = sess.id
    else:
        sess = await db.get(DailyCashSession, session_id)
        if sess is None:
            raise ValueError(f"Session {session_id} not found")

    clean_sup, _ = await resolve_supplier_name(db, supplier_name)
    clean_sup = (clean_sup or supplier_name).strip()
    norm_mode = normalize_return_mode(return_mode)
    norm_method = normalize_refund_method(refund_method)
    amt = float(amount)
    staff_name = (
        await resolve_staff_name(db, created_by, created_by_name) if created_by else created_by_name
    )

    deducted = 0.0
    touched_sessions: set[int] = {int(session_id)}
    linked_id: Optional[int] = int(linked_nakladnoy_id) if linked_nakladnoy_id else None

    if linked_id is not None:
        linked = await db.get(NakladnoyPayment, linked_id)
        if linked is None:
            linked_id = None
        elif norm_method == "offset" and linked.status == "confirmed" and linked.is_debt:
            cur_debt = float(linked.amount or 0.0)
            if cur_debt > 0.5:
                deducted = min(amt, cur_debt)
                rem = cur_debt - deducted
                tag = f"Vozvrat (-{int(round(deducted)):,})".replace(",", " ")
                linked.note = f"{linked.note} | {tag}".strip(" |") if linked.note else tag
                if rem <= 0.5:
                    # Full debt cancelled by return (no cash/card outflow)
                    linked.is_debt = False
                    linked.status = "cancelled"
                else:
                    linked.amount = rem
                touched_sessions.add(int(linked.session_id))

    ret = SupplierReturn(
        session_id=int(session_id),
        supplier_name=clean_sup,
        amount=amt,
        return_mode=norm_mode,
        refund_method=norm_method,
        linked_nakladnoy_id=linked_id,
        debt_deducted_amount=deducted,
        photo_file_id=photo_file_id,
        note=(note or "").strip()[:500],
        is_deleted=False,
        created_by=created_by,
        created_by_name=staff_name,
    )
    db.add(ret)
    await db.commit()
    await db.refresh(ret)

    for sid in touched_sessions:
        await _sync_session_expected_cash(db, sid)

    await log_action(
        db,
        action="supplier_return_add",
        entity="supplier_return",
        entity_id=ret.id,
        user_id=created_by,
        details=f"{ret.supplier_name} | {amt:.0f} | {norm_mode}/{norm_method}",
    )
    return ret


async def get_supplier_return(db: AsyncSession, return_id: int) -> Optional[SupplierReturn]:
    return await db.get(SupplierReturn, int(return_id))


async def set_supplier_return_group_message(
    db: AsyncSession,
    return_id: int,
    chat_id: int,
    message_id: int,
    photo_file_id: Optional[str] = None,
) -> Optional[SupplierReturn]:
    ret = await db.get(SupplierReturn, int(return_id))
    if ret is None:
        return None
    ret.group_chat_id = int(chat_id)
    ret.group_message_id = int(message_id)
    if photo_file_id:
        ret.photo_file_id = photo_file_id
    await db.commit()
    await db.refresh(ret)
    return ret


async def update_supplier_return(
    db: AsyncSession,
    return_id: int,
    *,
    supplier_name: Optional[str] = None,
    amount: Optional[float] = None,
    return_mode: Optional[str] = None,
    refund_method: Optional[str] = None,
    note: Optional[str] = None,
    user_id: Optional[int] = None,
) -> Optional[SupplierReturn]:
    ret = await db.get(SupplierReturn, int(return_id))
    if ret is None or ret.is_deleted:
        return None
    if supplier_name is not None and supplier_name.strip():
        resolved_sup, _ = await resolve_supplier_name(db, supplier_name)
        ret.supplier_name = (resolved_sup or supplier_name).strip()
    if amount is not None and float(amount) > 0:
        ret.amount = float(amount)
    if return_mode is not None:
        ret.return_mode = normalize_return_mode(return_mode)
    if refund_method is not None:
        ret.refund_method = normalize_refund_method(refund_method)
    if note is not None:
        ret.note = note.strip()[:500]
    await db.commit()
    await db.refresh(ret)
    await _sync_session_expected_cash(db, int(ret.session_id))
    await log_action(
        db,
        action="supplier_return_update",
        entity="supplier_return",
        entity_id=ret.id,
        user_id=user_id,
        details=f"{ret.supplier_name} | {ret.amount:.0f} | {ret.return_mode}/{ret.refund_method}",
    )
    return ret


async def delete_supplier_return(
    db: AsyncSession, return_id: int, *, user_id: Optional[int] = None
) -> Optional[SupplierReturn]:
    ret = await db.get(SupplierReturn, int(return_id))
    if ret is None or ret.is_deleted:
        return None
    ret.is_deleted = True
    touched: set[int] = {int(ret.session_id)}
    if ret.linked_nakladnoy_id and float(ret.debt_deducted_amount or 0.0) > 0.5:
        linked = await db.get(NakladnoyPayment, int(ret.linked_nakladnoy_id))
        if linked is not None:
            if linked.status == "cancelled":
                linked.status = "confirmed"
                linked.is_debt = True
            else:
                linked.amount = float(linked.amount or 0.0) + float(ret.debt_deducted_amount)
            touched.add(int(linked.session_id))
    await db.commit()
    await db.refresh(ret)
    for sid in touched:
        await _sync_session_expected_cash(db, sid)
    await log_action(
        db,
        action="supplier_return_delete",
        entity="supplier_return",
        entity_id=ret.id,
        user_id=user_id,
        details=f"{ret.supplier_name} | {ret.amount:.0f}",
    )
    return ret


async def restore_supplier_return(
    db: AsyncSession, return_id: int, *, user_id: Optional[int] = None
) -> Optional[SupplierReturn]:
    ret = await db.get(SupplierReturn, int(return_id))
    if ret is None or not ret.is_deleted:
        return None
    ret.is_deleted = False
    touched: set[int] = {int(ret.session_id)}
    if ret.linked_nakladnoy_id and float(ret.debt_deducted_amount or 0.0) > 0.5:
        linked = await db.get(NakladnoyPayment, int(ret.linked_nakladnoy_id))
        if linked is not None and linked.status == "confirmed" and linked.is_debt:
            rem = float(linked.amount or 0.0) - float(ret.debt_deducted_amount)
            if rem <= 0.5:
                linked.is_debt = False
                linked.status = "cancelled"
            else:
                linked.amount = rem
            touched.add(int(linked.session_id))
    await db.commit()
    await db.refresh(ret)
    for sid in touched:
        await _sync_session_expected_cash(db, sid)
    await log_action(
        db,
        action="supplier_return_restore",
        entity="supplier_return",
        entity_id=ret.id,
        user_id=user_id,
        details=f"{ret.supplier_name} | {ret.amount:.0f}",
    )
    return ret


async def list_supplier_returns(
    db: AsyncSession,
    *,
    session_id: Optional[int] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    supplier: Optional[str] = None,
    limit: int = 100,
) -> List[Tuple[SupplierReturn, str]]:
    stmt = (
        select(SupplierReturn, DailyCashSession.report_date)
        .join(DailyCashSession, DailyCashSession.id == SupplierReturn.session_id)
        .where(SupplierReturn.is_deleted.is_(False))
        .order_by(desc(SupplierReturn.id))
        .limit(max(1, min(500, int(limit))))
    )
    if session_id is not None:
        stmt = stmt.where(SupplierReturn.session_id == int(session_id))
    if date_from:
        stmt = stmt.where(DailyCashSession.report_date >= date_from)
    if date_to:
        stmt = stmt.where(DailyCashSession.report_date <= date_to)
    rows = (await db.execute(stmt)).all()
    if supplier:
        alias_map = await _supplier_alias_lookup(db)
        target = _norm_key(supplier)
        target_canon = _norm_key(alias_map.get(target, supplier))
        filtered: List[Tuple[SupplierReturn, str]] = []
        for sr, rd in rows:
            raw_k = _norm_key(sr.supplier_name)
            canon_k = _norm_key(alias_map.get(raw_k, sr.supplier_name))
            if raw_k == target or canon_k == target_canon:
                filtered.append((sr, str(rd)))
        return filtered
    return [(sr, str(rd)) for sr, rd in rows]


async def get_supplier_returns_for_month(
    db: AsyncSession, month: str, supplier: Optional[str] = None
) -> List[dict]:
    """Non-deleted supplier returns for ``month`` (YYYY-MM), optionally filtered by supplier."""
    stmt = (
        select(SupplierReturn, DailyCashSession.report_date)
        .join(DailyCashSession, DailyCashSession.id == SupplierReturn.session_id)
        .where(
            SupplierReturn.is_deleted.is_(False),
            DailyCashSession.report_date.like(f"{month}-%"),
        )
        .order_by(DailyCashSession.report_date, SupplierReturn.id)
    )
    rows = (await db.execute(stmt)).all()
    alias_map = await _supplier_alias_lookup(db)
    target = _norm_key(supplier) if supplier else None
    target_canon = alias_map.get(target, target) if target else None

    result: List[dict] = []
    for sr, report_date in rows:
        raw_name = " ".join((sr.supplier_name or "").strip().split())
        canon_name = alias_map.get(raw_name.lower(), raw_name)
        if target and _norm_key(canon_name) != _norm_key(target_canon or target) and _norm_key(raw_name) != target:
            continue
        result.append(
            {
                "id": int(sr.id),
                "supplier": canon_name,
                "amount": float(sr.amount or 0.0),
                "return_mode": normalize_return_mode(sr.return_mode),
                "refund_method": normalize_refund_method(sr.refund_method),
                "date": str(report_date),
                "time": format_local_dt(sr.created_at, "%H:%M") if sr.created_at else "",
                "note": sr.note or "",
            }
        )
    return result
