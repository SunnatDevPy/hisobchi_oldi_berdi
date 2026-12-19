"""Pydantic request and response schemas for the Hisobot Mobile APK REST API."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    code: str = Field(..., min_length=4, max_length=24, description="8-digit one-time code from /apk")
    device_name: str = Field(default="Android", max_length=120)


class TelegramWebAppAuthRequest(BaseModel):
    init_data: str = Field(..., min_length=10, max_length=8192)


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: int
    role: str
    can_write: bool
    is_admin: bool


class UserProfileResponse(BaseModel):
    user_id: int
    role: str
    can_write: bool
    is_admin: bool


class GroupConfigInfo(BaseModel):
    bound: bool
    chat_id: Optional[int] = None
    title: str = ""
    apk_post_to_group: bool = True


class CashTxOut(BaseModel):
    id: int
    session_id: int
    amount: float
    source_type: str
    note: str
    created_at: str
    time_hm: str
    created_by_name: Optional[str] = None


class CashCreateRequest(BaseModel):
    amount: float = Field(..., gt=0)
    source_type: str = Field(
        default="main",
        pattern="^(main|main_return|kassa_debt|kassa_repay|expense)$",
    )
    note: str = Field(default="", max_length=500)


class CashUpdateRequest(BaseModel):
    amount: Optional[float] = Field(default=None, gt=0)
    note: Optional[str] = Field(default=None, max_length=500)


class SupplierReturnOut(BaseModel):
    id: int
    session_id: int
    supplier_name: str
    amount: float
    return_mode: str = "cash_refund"  # cash_refund | nakladnoy
    refund_method: str = "cash"  # cash | card | transfer | offset
    linked_nakladnoy_id: Optional[int] = None
    debt_deducted_amount: float = 0.0
    note: str = ""
    has_photo: bool = False
    in_group: bool = False
    created_at: str
    time_hm: str
    report_date: Optional[str] = None
    created_by_name: Optional[str] = None


class SupplierReturnUpdateRequest(BaseModel):
    supplier_name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    amount: Optional[float] = Field(default=None, gt=0)
    return_mode: Optional[str] = Field(default=None, pattern="^(cash_refund|nakladnoy)$")
    refund_method: Optional[str] = Field(default=None, pattern="^(cash|card|transfer|offset)$")
    note: Optional[str] = Field(default=None, max_length=500)


class NakladnoyOut(BaseModel):
    id: int
    session_id: int
    session_seq: Optional[int] = None
    display_num: str
    supplier_name: str
    amount: float
    original_amount: Optional[float] = None
    payment_method: str
    is_debt: bool
    note: str
    has_photo: bool
    in_group: bool
    group_chat_id: Optional[int] = None
    group_message_id: Optional[int] = None
    created_at: str
    time_hm: str
    report_date: Optional[str] = None
    session_status: str = "open"
    origin_date: Optional[str] = None
    # 'YYYY-MM-DD' of the day this debt was paid off (set on origin-session & payment-session views).
    paid_on_date: Optional[str] = None
    # True when viewing the ORIGINAL day where this nakladnoy arrived as debt and was later paid in another session.
    is_settled_later_debt: bool = False
    created_by_name: Optional[str] = None
    paid_by_name: Optional[str] = None
    # Local 'YYYY-MM-DD HH:MM' when a debt was paid off (None for never-debt rows).
    paid_at: Optional[str] = None


class NakladnoyUpdateRequest(BaseModel):
    supplier_name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    amount: Optional[float] = Field(default=None, gt=0)
    note: Optional[str] = Field(default=None, max_length=500)
    round_amount: bool = False


class PaymentMethodRequest(BaseModel):
    payment_method: str = Field(..., pattern="^(cash|card|transfer|kassa)$")
    amount: Optional[float] = Field(default=None, gt=0)


class StatusSummaryResponse(BaseModel):
    session_id: int
    report_date: str
    session_status: str
    opened_at: str = ""
    closed_at: str = ""
    opening_balance: float
    main_cash_in: float
    main_return_today: float = 0.0
    kassa_debt_today: float
    kassa_repay_today: float
    expense_today: float = 0.0
    total_available_inflow: float
    total_nakladnoy_spent: float
    total_card_spent: float
    total_transfer_spent: float
    total_kassa_spent: float = 0.0
    total_debt_nakladnoy: float
    expected_cash: float
    total_kassa_debt_outstanding: float
    all_unpaid_debt_count: int
    all_unpaid_debt_total: float
    group_info: GroupConfigInfo
    cash_transactions: List[CashTxOut]
    nakladnoys: List[NakladnoyOut]
    supplier_return_cash_today: float = 0.0
    supplier_return_card_today: float = 0.0
    supplier_return_transfer_today: float = 0.0
    supplier_return_offset_today: float = 0.0
    supplier_return_total_today: float = 0.0
    supplier_returns: List[SupplierReturnOut] = Field(default_factory=list)
    payment_breakdown: Dict[str, Any] = Field(default_factory=dict)


class DayCloseRequest(BaseModel):
    actual_counted_cash: float = Field(..., ge=0)
    note: str = Field(default="", max_length=500)
    # Must be true to close when the close check found problems (negative expected, big difference).
    confirm_risk: bool = False


class DayClosePreviewRequest(BaseModel):
    actual_counted_cash: float = Field(..., ge=0)


class DayClosePreviewResponse(BaseModel):
    report_date: str
    expected_cash: float
    actual_counted_cash: float
    difference: float
    warnings: List[str]
    staff: List[Dict[str, Any]]


class CashReconciliationCreateRequest(BaseModel):
    counted_cash: float = Field(..., ge=0)
    note: str = Field(default="", max_length=500)


class CashReconciliationOut(BaseModel):
    id: int
    session_id: int
    report_date: str
    kind: str
    opening_balance: float = 0.0
    cash_in_total: float = 0.0
    cash_out_total: float = 0.0
    expected_cash: float
    counted_cash: float
    difference: float
    note: str
    created_at: str
    time_hm: str


class DayCloseResponse(BaseModel):
    closed_session_id: int
    report_date: str
    expected_cash: float
    actual_counted_cash: float
    difference: float
    next_session_id: int
    next_opening_balance: float


class NasiyaCreateRequest(BaseModel):
    supplier_name: str = Field(..., min_length=1, max_length=255)
    entry_type: str = Field(..., pattern="^(debt|payment)$")
    amount: float = Field(..., gt=0)
    note: str = Field(default="", max_length=500)


class PrixodTextCreateRequest(BaseModel):
    text: str = Field(..., min_length=3)
    publish_to_group: bool = False


class SupplierConfigCreateRequest(BaseModel):
    display_name: str = Field(..., min_length=1, max_length=255)
    aliases: str = Field(default="", max_length=1000)
    default_category: str = Field(default="nakladnoy", max_length=32)


class SupplierMergeRequest(BaseModel):
    target_name: str = Field(..., min_length=1, max_length=255)
    source_names: List[str] = Field(default_factory=list, max_length=50)
    extra_aliases: List[str] = Field(default_factory=list, max_length=50)


class SupplierAliasesUpdateRequest(BaseModel):
    supplier_name: str = Field(..., min_length=1, max_length=255)
    aliases: List[str] = Field(default_factory=list, max_length=50)


class SupplierSplitRequest(BaseModel):
    from_supplier: str = Field(..., min_length=1, max_length=255)
    new_supplier_name: str = Field(..., min_length=1, max_length=255)
    payment_ids: List[int] = Field(default_factory=list, max_length=500)
    debt_ids: List[int] = Field(default_factory=list, max_length=500)
    remove_aliases: List[str] = Field(default_factory=list, max_length=50)


class RoundModeUpdateRequest(BaseModel):
    round_mode: str = Field(..., pattern="^(floor_1000|nearest_1000|none)$")


class ExcelSendTelegramRequest(BaseModel):
    report_type: str = Field(..., pattern="^(session|range|sverka)$")
    session_id: Optional[int] = None
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    month: Optional[str] = None


class GroupBindRequest(BaseModel):
    role: str = Field(..., pattern="^(nakladnoy|prixod|kassa|qassob|norin|ombor)$")
    chat_id: int
    title: str = Field(default="", max_length=255)


class BotPrefsUpdateRequest(BaseModel):
    apk_post_to_group: Optional[bool] = None
    auto_confirm: Optional[bool] = None
    auto_report_enabled: Optional[bool] = None
    auto_report_time: Optional[str] = Field(default=None, pattern="^(21:00|22:00|23:00)$")
    qassob_group_auto_read: Optional[bool] = None
    norin_group_auto_read: Optional[bool] = None
    ombor_group_auto_read: Optional[bool] = None
    qassob_excel_enabled: Optional[bool] = None
    norin_excel_enabled: Optional[bool] = None
    ombor_excel_enabled: Optional[bool] = None
    qassob_text_enabled: Optional[bool] = None
    norin_text_enabled: Optional[bool] = None
    ombor_text_enabled: Optional[bool] = None
    qassob_barcode_enabled: Optional[bool] = None
    norin_barcode_enabled: Optional[bool] = None
    ombor_barcode_enabled: Optional[bool] = None
    norin_ot_cost: Optional[float] = Field(default=None, gt=0)
    norin_mol_cost: Optional[float] = Field(default=None, gt=0)


class NorinPricesUpdateRequest(BaseModel):
    ot_cost: Optional[float] = Field(default=None, gt=0)
    mol_cost: Optional[float] = Field(default=None, gt=0)


class UserRoleSaveRequest(BaseModel):
    user_id: int = Field(..., gt=0)
    role: str = Field(..., pattern="^(admin|kassir|viewer)$")
    label: str = Field(default="", max_length=120)



