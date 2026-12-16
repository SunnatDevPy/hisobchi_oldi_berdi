"""Async SQLAlchemy engine, sessionmaker, idempotent schema upgrade, and initialization."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Tuple

from sqlalchemy import Numeric, inspect, select, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from config import get_settings
from database.models import Base, SupplierConfig
from database.sync_state import attach_sync_listeners

attach_sync_listeners()


DEFAULT_SUPPLIERS = [
    {
        "order_num": 1,
        "display_name": "OMBOR",
        "aliases": "OMBOR",
        "default_category": "qarz",
    },
    {
        "order_num": 2,
        "display_name": "QASSOB",
        "aliases": "QASSOB",
        "default_category": "qarz",
    },
    {
        "order_num": 3,
        "display_name": "FOZIL MARINAD (шашлик)",
        "aliases": "FOZIL MARINAD,FOZIL MARINAD (ШАШЛИК),FOZIL",
        "default_category": "qarz",
    },
    {
        "order_num": 4,
        "display_name": "ASADBEK (норин)",
        "aliases": "ASADBEK (НОРИН),ASADBEK",
        "default_category": "qarz",
    },
    {
        "order_num": 5,
        "display_name": "Alisa / SAID GROUP",
        "aliases": "SAID AND PARTNERS GRUP ( МАСЛО),SAID AND PARTNERS GRUP,SAID AND PARTNERS,SAID GROUP,ALISA PERECHES,ALISA,АЛИСА",
        "default_category": "qarz",
    },
    {
        "order_num": 6,
        "display_name": "Abdulbosid",
        "aliases": "ABDULBOSID,ABDULBOSID PISHLOQ,АБДУЛБОСИД,АБДУЛБОСИД ПИШЛОК,ABDULBOSIT",
        "default_category": "qarz",
    },
    {
        "order_num": 7,
        "display_name": "By Malika",
        "aliases": "BY MALIKA",
        "default_category": "karta",
    },
]

_PG_MONEY_COLUMNS = (
    ("daily_cash_sessions", ("opening_balance", "actual_counted_cash", "expected_cash", "difference")),
    ("cash_reconciliations", ("expected_cash", "counted_cash", "difference")),
    ("cash_transactions", ("amount",)),
    ("nakladnoy_payments", ("amount", "original_amount")),
    ("prixod_reports", ("total_cost", "total_price")),
    ("prixod_rows", ("cost", "price")),
    ("supplier_debts", ("amount",)),
)


def upgrade_existing_schema(sync_conn: Connection) -> None:
    """Safely upgrade existing SQLite/PostgreSQL tables without dropping data."""
    inspector = inspect(sync_conn)
    tables = set(inspector.get_table_names())

    if "nakladnoy_payments" in tables:
        cols = {c["name"] for c in inspector.get_columns("nakladnoy_payments")}
        if "original_amount" not in cols:
            sync_conn.execute(
                text("ALTER TABLE nakladnoy_payments ADD COLUMN original_amount NUMERIC(15, 2)")
            )
        if "photo_unique_id" not in cols:
            sync_conn.execute(
                text("ALTER TABLE nakladnoy_payments ADD COLUMN photo_unique_id VARCHAR(128)")
            )
        if "is_debt" not in cols:
            sync_conn.execute(
                text("ALTER TABLE nakladnoy_payments ADD COLUMN is_debt BOOLEAN NOT NULL DEFAULT FALSE")
            )
        if "paid_at" not in cols:
            col_type = "TIMESTAMPTZ" if sync_conn.dialect.name == "postgresql" else "DATETIME"
            sync_conn.execute(
                text(f"ALTER TABLE nakladnoy_payments ADD COLUMN paid_at {col_type}")
            )
        if "payment_method" not in cols:
            sync_conn.execute(
                text("ALTER TABLE nakladnoy_payments ADD COLUMN payment_method VARCHAR(16) NOT NULL DEFAULT 'cash'")
            )
        if "created_by" not in cols:
            sync_conn.execute(text("ALTER TABLE nakladnoy_payments ADD COLUMN created_by BIGINT"))
        if "created_by_name" not in cols:
            sync_conn.execute(
                text("ALTER TABLE nakladnoy_payments ADD COLUMN created_by_name VARCHAR(128)")
            )
        if "paid_by" not in cols:
            sync_conn.execute(text("ALTER TABLE nakladnoy_payments ADD COLUMN paid_by BIGINT"))
        if "paid_by_name" not in cols:
            sync_conn.execute(
                text("ALTER TABLE nakladnoy_payments ADD COLUMN paid_by_name VARCHAR(128)")
            )
        if "origin_session_id" not in cols:
            sync_conn.execute(
                text("ALTER TABLE nakladnoy_payments ADD COLUMN origin_session_id INTEGER")
            )
        indexes = {ix["name"] for ix in inspector.get_indexes("nakladnoy_payments")}
        if "ix_nakladnoy_payments_photo_unique_id" not in indexes:
            sync_conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_nakladnoy_payments_photo_unique_id "
                    "ON nakladnoy_payments (photo_unique_id)"
                )
            )
        if "ix_nakladnoy_payments_is_debt" not in indexes:
            sync_conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_nakladnoy_payments_is_debt "
                    "ON nakladnoy_payments (is_debt)"
                )
            )
        if "ix_nakladnoy_payments_payment_method" not in indexes:
            sync_conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_nakladnoy_payments_payment_method "
                    "ON nakladnoy_payments (payment_method)"
                )
            )
        if "ix_nakladnoy_payments_origin_session_id" not in indexes:
            sync_conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_nakladnoy_payments_origin_session_id "
                    "ON nakladnoy_payments (origin_session_id)"
                )
            )

    if "cash_transactions" in tables:
        cols = {c["name"] for c in inspector.get_columns("cash_transactions")}
        if "created_by" not in cols:
            sync_conn.execute(text("ALTER TABLE cash_transactions ADD COLUMN created_by BIGINT"))
        if "created_by_name" not in cols:
            sync_conn.execute(
                text("ALTER TABLE cash_transactions ADD COLUMN created_by_name VARCHAR(128)")
            )

    if "audit_logs" in tables:
        cols = {c["name"] for c in inspector.get_columns("audit_logs")}
        if "user_id" not in cols:
            sync_conn.execute(text("ALTER TABLE audit_logs ADD COLUMN user_id BIGINT"))

    if "print_jobs" in tables:
        cols = {c["name"] for c in inspector.get_columns("print_jobs")}
        if "layout_config_json" not in cols:
            sync_conn.execute(
                text("ALTER TABLE print_jobs ADD COLUMN layout_config_json TEXT NOT NULL DEFAULT ''")
            )

    if "cash_reconciliations" in tables:
        cols = {c["name"] for c in inspector.get_columns("cash_reconciliations")}
        for col_name in ("opening_balance", "cash_in_total", "cash_out_total"):
            if col_name not in cols:
                sync_conn.execute(
                    text(
                        f"ALTER TABLE cash_reconciliations "
                        f"ADD COLUMN {col_name} NUMERIC(15, 2) NOT NULL DEFAULT 0"
                    )
                )

    if sync_conn.dialect.name == "postgresql":
        for tbl, money_cols in _PG_MONEY_COLUMNS:
            if tbl not in tables:
                continue
            col_map = {c["name"]: c for c in inspector.get_columns(tbl)}
            for col_name in money_cols:
                col_info = col_map.get(col_name)
                if col_info is None:
                    continue
                if not isinstance(col_info["type"], Numeric):
                    sync_conn.execute(
                        text(
                            f"ALTER TABLE {tbl} ALTER COLUMN {col_name} "
                            f"TYPE NUMERIC(15, 2) USING ROUND({col_name}::numeric, 2)"
                        )
                    )

    if "nakladnoy_payments" in tables and "audit_logs" in tables:
        # Recover who submitted / who paid older nakladnoys from the audit trail
        # (runs after audit_logs.user_id is guaranteed to exist).
        sync_conn.execute(
            text(
                "UPDATE nakladnoy_payments SET created_by = ("
                "SELECT a.user_id FROM audit_logs a WHERE a.entity = 'nakladnoy' "
                "AND a.entity_id = nakladnoy_payments.id AND a.action LIKE 'confirm%' "
                "AND a.user_id IS NOT NULL ORDER BY a.id LIMIT 1) "
                "WHERE created_by IS NULL"
            )
        )
        sync_conn.execute(
            text(
                "UPDATE nakladnoy_payments SET paid_by = ("
                "SELECT a.user_id FROM audit_logs a WHERE a.entity = 'nakladnoy' "
                "AND a.entity_id = nakladnoy_payments.id AND a.action = 'mark_paid' "
                "AND a.user_id IS NOT NULL ORDER BY a.id DESC LIMIT 1) "
                "WHERE paid_by IS NULL AND is_debt = FALSE"
            )
        )

    if "nakladnoy_payments" in tables and "daily_cash_sessions" in tables:
        _backfill_origin_session_ids(sync_conn)


_BACKFILL_DEBT_TAG_RE = re.compile(r"Qarz \((\d{4}-\d{2}-\d{2})\) to'landi")
_BACKFILL_PARTIAL_RE = re.compile(r"Qisman to'lov \(#(\d+) qarzidan\)")


def _as_utc_comparable(val: object) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, str):
        try:
            dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        except ValueError:
            return None
    elif isinstance(val, datetime):
        dt = val
    else:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _backfill_origin_session_ids(sync_conn: Connection) -> None:
    """Backfill origin_session_id for historical cross-day debt payments."""
    candidates = sync_conn.execute(
        text(
            "SELECT id, session_id, note, created_at FROM nakladnoy_payments "
            "WHERE origin_session_id IS NULL AND note IS NOT NULL "
            "AND (note LIKE '%Qarz (%' OR note LIKE '%qarzidan)%')"
        )
    ).fetchall()
    if not candidates:
        return

    sessions = sync_conn.execute(
        text("SELECT id, report_date, created_at, closed_at FROM daily_cash_sessions ORDER BY id")
    ).fetchall()
    by_date: dict[str, list[tuple[int, datetime | None, datetime | None]]] = {}
    for sid, rdate, c_at, cl_at in sessions:
        by_date.setdefault(str(rdate), []).append(
            (int(sid), _as_utc_comparable(c_at), _as_utc_comparable(cl_at))
        )

    updates: list[dict[str, int]] = []
    for nid, cur_sid, note_val, created_val in candidates:
        note_str = str(note_val or "")
        cur_sid_int = int(cur_sid)
        m = _BACKFILL_DEBT_TAG_RE.search(note_str)
        if m:
            orig_date = m.group(1)
            opts = [s for s in by_date.get(orig_date, []) if s[0] != cur_sid_int]
            if not opts:
                continue
            nak_ts = _as_utc_comparable(created_val)
            chosen_sid: int | None = None
            if nak_ts is not None:
                for sid_opt, s_open, s_close in opts:
                    if s_open is not None and nak_ts >= s_open:
                        if s_close is None or nak_ts <= s_close:
                            chosen_sid = sid_opt
                            break
            if chosen_sid is None:
                earlier = [s[0] for s in opts if s[0] < cur_sid_int]
                chosen_sid = earlier[-1] if earlier else opts[-1][0]
            updates.append({"nid": int(nid), "osid": int(chosen_sid)})
            continue

        mp = _BACKFILL_PARTIAL_RE.search(note_str)
        if mp:
            parent_id = int(mp.group(1))
            prow = sync_conn.execute(
                text("SELECT session_id, origin_session_id FROM nakladnoy_payments WHERE id = :pid"),
                {"pid": parent_id},
            ).fetchone()
            if prow is not None:
                parent_orig = int(prow[1]) if prow[1] is not None else int(prow[0])
                if parent_orig != cur_sid_int:
                    updates.append({"nid": int(nid), "osid": parent_orig})

    for upd in updates:
        sync_conn.execute(
            text("UPDATE nakladnoy_payments SET origin_session_id = :osid WHERE id = :nid"),
            upd,
        )


def create_engine_and_session(
    database_url: str | None = None,
) -> Tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Create an AsyncEngine and async_sessionmaker for the given URL."""
    url = database_url or get_settings().DATABASE_URL
    kwargs: dict = {"echo": False, "future": True, "pool_pre_ping": True}
    if not url.startswith("sqlite"):
        kwargs.update({"pool_size": 10, "max_overflow": 10, "pool_recycle": 1800})
    eng = create_async_engine(url, **kwargs)
    maker = async_sessionmaker(eng, expire_on_commit=False, class_=AsyncSession)
    return eng, maker


engine, async_session_maker = create_engine_and_session()


async def seed_default_suppliers(session: AsyncSession) -> None:
    """Populate initial supplier configs if table is empty."""
    existing = await session.scalar(select(SupplierConfig.id).limit(1))
    if existing is not None:
        return
    for item in DEFAULT_SUPPLIERS:
        session.add(SupplierConfig(**item, is_active=True))
    await session.commit()


async def init_db(
    engine_override: AsyncEngine | None = None,
    session_maker_override: async_sessionmaker[AsyncSession] | None = None,
) -> None:
    """Create all tables, apply idempotent column upgrades, and seed defaults."""
    target_engine = engine_override or engine
    target_maker = session_maker_override or async_session_maker
    async with target_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(upgrade_existing_schema)
    async with target_maker() as session:
        await seed_default_suppliers(session)
