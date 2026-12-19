"""SQLAlchemy 2.0 ORM models for Hisobot Bot."""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


# Store UZS money accurately with Numeric(15, 2) while returning Python floats
# so existing arithmetic remains seamless without Decimal/float mismatches.
MONEY = Numeric(15, 2, asdecimal=False)


class Base(DeclarativeBase):
    """Base declarative class."""


class GroupConfig(Base):
    """Telegram group binding by role (nakladnoy, prixod, kassa)."""

    __tablename__ = "group_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class SupplierConfig(Base):
    """Configured suppliers for Qarz / Karta / Nakladnoy mapping and aliases."""

    __tablename__ = "supplier_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_num: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    display_name: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    aliases: Mapped[str] = mapped_column(Text, nullable=False, default="")
    default_category: Mapped[str] = mapped_column(String(32), nullable=False, default="nakladnoy")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class DailyCashSession(Base):
    """Daily cash wallet session tracking opening balance, expenses, and reconciliation."""

    __tablename__ = "daily_cash_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_date: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open", index=True)
    opening_balance: Mapped[float] = mapped_column(MONEY, nullable=False, default=0.0)
    actual_counted_cash: Mapped[Optional[float]] = mapped_column(MONEY, nullable=True)
    expected_cash: Mapped[float] = mapped_column(MONEY, nullable=False, default=0.0)
    difference: Mapped[Optional[float]] = mapped_column(MONEY, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    cash_transactions: Mapped[List["CashTransaction"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    nakladnoy_payments: Mapped[List["NakladnoyPayment"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        foreign_keys="NakladnoyPayment.session_id",
    )
    reconciliations: Mapped[List["CashReconciliation"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    supplier_returns: Mapped[List["SupplierReturn"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )


class CashReconciliation(Base):
    """Interim or end-of-day cash reconciliation snapshot without mutating cash balance."""

    __tablename__ = "cash_reconciliations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("daily_cash_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="interim", index=True)
    opening_balance: Mapped[float] = mapped_column(MONEY, nullable=False, default=0.0)
    cash_in_total: Mapped[float] = mapped_column(MONEY, nullable=False, default=0.0)
    cash_out_total: Mapped[float] = mapped_column(MONEY, nullable=False, default=0.0)
    expected_cash: Mapped[float] = mapped_column(MONEY, nullable=False)
    counted_cash: Mapped[float] = mapped_column(MONEY, nullable=False)
    difference: Mapped[float] = mapped_column(MONEY, nullable=False)
    note: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    created_by: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    session: Mapped["DailyCashSession"] = relationship(back_populates="reconciliations")


class CashTransaction(Base):
    """Cash-in and kassa debt/repayment movements within a daily session."""

    __tablename__ = "cash_transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("daily_cash_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    amount: Mapped[float] = mapped_column(MONEY, nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="main")
    note: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_by: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    created_by_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    session: Mapped["DailyCashSession"] = relationship(back_populates="cash_transactions")


class NakladnoyPayment(Base):
    """Supplier invoice (nakladnoy) payments made during a daily session."""

    __tablename__ = "nakladnoy_payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("daily_cash_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Original session where this nakladnoy arrived as debt before being paid in a later session.
    origin_session_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("daily_cash_sessions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    supplier_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    amount: Mapped[float] = mapped_column(MONEY, nullable=False, default=0.0)
    original_amount: Mapped[Optional[float]] = mapped_column(MONEY, nullable=True)
    photo_file_id: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    photo_unique_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True)
    is_debt: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_method: Mapped[str] = mapped_column(String(16), nullable=False, default="cash", index=True)
    # Staff member who submitted the nakladnoy (Telegram user id + display name at that time).
    created_by: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    created_by_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    # Staff member who paid this nakladnoy's debt (set only when an unpaid debt is paid).
    paid_by: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    paid_by_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    group_chat_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    group_message_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    session: Mapped["DailyCashSession"] = relationship(
        back_populates="nakladnoy_payments", foreign_keys=[session_id]
    )


class SupplierReturn(Base):
    """Goods returned to a supplier (vozvrat) via cash/card/transfer refund or nakladnoy offset."""

    __tablename__ = "supplier_returns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("daily_cash_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    supplier_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    amount: Mapped[float] = mapped_column(MONEY, nullable=False, default=0.0)
    # "cash_refund" (pul qaytarildi) | "nakladnoy" (nakladnoy bilan qaytarish)
    return_mode: Mapped[str] = mapped_column(String(24), nullable=False, default="cash_refund", index=True)
    # "cash" (increases expected_cash) | "card" | "transfer" | "offset" (deducted from debt/nakladnoy)
    refund_method: Mapped[str] = mapped_column(String(16), nullable=False, default="cash", index=True)
    linked_nakladnoy_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("nakladnoy_payments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    debt_deducted_amount: Mapped[float] = mapped_column(MONEY, nullable=False, default=0.0)
    photo_file_id: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    group_chat_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    group_message_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_by: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    created_by_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    session: Mapped["DailyCashSession"] = relationship(back_populates="supplier_returns")


class PrixodReport(Base):
    """Daily ITOG prixod report parsed from YesPOS CSV/XLSX or manual text."""

    __tablename__ = "prixod_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_date: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    total_cost: Mapped[float] = mapped_column(MONEY, nullable=False, default=0.0)
    total_price: Mapped[float] = mapped_column(MONEY, nullable=False, default=0.0)
    formatted_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    group_chat_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    group_message_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    rows: Mapped[List["PrixodRow"]] = relationship(
        back_populates="report", cascade="all, delete-orphan", order_by="PrixodRow.row_num"
    )


class PrixodRow(Base):
    """Individual line item belonging to a PrixodReport."""

    __tablename__ = "prixod_rows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_id: Mapped[int] = mapped_column(
        ForeignKey("prixod_reports.id", ondelete="CASCADE"), nullable=False, index=True
    )
    row_num: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    supplier_raw: Mapped[str] = mapped_column(String(255), nullable=False)
    supplier_display: Mapped[str] = mapped_column(String(255), nullable=False)
    note_raw: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    cost: Mapped[float] = mapped_column(MONEY, nullable=False, default=0.0)
    price: Mapped[float] = mapped_column(MONEY, nullable=False, default=0.0)
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="nakladnoy")
    old_date_label: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    created_at_str: Mapped[str] = mapped_column(String(64), nullable=False, default="")

    report: Mapped["PrixodReport"] = relationship(back_populates="rows")


class AppSetting(Base):
    """Key-value bot behavior settings (auto_confirm, round_mode, auto_report, etc.)."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), nullable=False, default="")


class AuditLog(Base):
    """Immutable log of edits/deletes/confirmations for money-related records."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    entity: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    user_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    details: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class FSMState(Base):
    """Persistent Aiogram FSM state and context data surviving bot restarts."""

    __tablename__ = "fsm_states"

    storage_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    state: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    data_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AIUsageLog(Base):
    """Daily tracking of Gemini AI calls, cache hits, and token consumption."""

    __tablename__ = "ai_usage_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    usage_date: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # photo | audio | cache_hit
    model_name: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class UserRole(Base):
    """Telegram user access roles (admin, kassir, viewer)."""

    __tablename__ = "user_roles"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="viewer")
    label: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class StaffProfile(Base):
    """Last known Telegram display name of each staff member (for reports and captions)."""

    __tablename__ = "staff_profiles"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    full_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class SupplierDebt(Base):
    """Supplier credit/nasiya ledger tracking goods taken on credit and repayments."""

    __tablename__ = "supplier_debts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    supplier_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    entry_type: Mapped[str] = mapped_column(String(16), nullable=False)  # debt | payment
    amount: Mapped[float] = mapped_column(MONEY, nullable=False)
    note: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ApiToken(Base):
    """Mobile APK bearer tokens hashed with SHA-256."""

    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    device_name: Mapped[str] = mapped_column(String(128), nullable=False, default="Android")
    revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_used_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ApiIdempotencyRecord(Base):
    """Cached responses for idempotent mutating REST calls (prevents duplicate sends on retries)."""

    __tablename__ = "api_idempotency_records"

    key: Mapped[str] = mapped_column(String(160), primary_key=True)
    endpoint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    response_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class SupplierMergeLog(Base):
    """Reversible snapshot of a supplier merge so accidental merges can be undone cleanly."""

    __tablename__ = "supplier_merge_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    target_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    merged_sources_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    updated_nakladnoys: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_debts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_reverted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    created_by: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class NorinStickerEntry(Base):
    """Per-sticker weight log extracted from Norin scale label photos (isolated from cash sessions)."""

    __tablename__ = "norin_sticker_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    report_date: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # ot | mol
    plu: Mapped[str] = mapped_column(String(16), nullable=False, default="")  # 77 | 78
    weight_kg: Mapped[float] = mapped_column(Numeric(12, 3, asdecimal=False), nullable=False)
    photo_unique_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class PrintStation(Base):
    """Registered Windows/Linux PC print agent connected to local USB thermal printers (e.g. Xprinter XP-365B)."""

    __tablename__ = "print_stations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, default="Kassa PC")
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    printers_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    selected_printer: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    default_template: Mapped[str] = mapped_column(String(32), nullable=False, default="58x40")
    os_info: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    agent_version: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PrintPairCode(Base):
    """Short-lived 6-digit pairing code to link a Windows Print Agent to Hisobchi cleanly."""

    __tablename__ = "print_pair_codes"

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    station_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    created_by: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PrintJob(Base):
    """Queued remote thermal label print job dispatched from Phone/Web to a PrintStation USB printer."""

    __tablename__ = "print_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    station_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("print_stations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    printer_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    template_slug: Mapped[str] = mapped_column(String(32), nullable=False, default="58x40")
    width_mm: Mapped[float] = mapped_column(Numeric(6, 2, asdecimal=False), nullable=False, default=58.0)
    height_mm: Mapped[float] = mapped_column(Numeric(6, 2, asdecimal=False), nullable=False, default=40.0)
    rotation: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    gap_mm: Mapped[float] = mapped_column(Numeric(5, 2, asdecimal=False), nullable=False, default=2.0)
    layout_config_json: Mapped[str] = mapped_column(Text, nullable=False, default="")
    items_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    total_labels: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True)
    error_message: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    created_by: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    created_by_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class PrintLabelTemplate(Base):
    """User-created custom thermal label template (dimensions + OkaPOS-style layout options)."""

    __tablename__ = "print_label_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    width_mm: Mapped[float] = mapped_column(Numeric(6, 2, asdecimal=False), nullable=False, default=58.0)
    height_mm: Mapped[float] = mapped_column(Numeric(6, 2, asdecimal=False), nullable=False, default=40.0)
    rotation: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    gap_mm: Mapped[float] = mapped_column(Numeric(5, 2, asdecimal=False), nullable=False, default=2.0)
    config_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_by: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

