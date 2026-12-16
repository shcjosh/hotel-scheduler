from datetime import datetime, timezone

from sqlalchemy import ForeignKey, Index, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Employee(Base):
    __tablename__ = "employees"
    __table_args__ = (
        Index("idx_employee_name", "name"),
        Index("idx_employee_role", "role"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    nickname: Mapped[str | None] = mapped_column(Text, nullable=True)
    tag: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 最後上班日（YYYY-MM-DD）；有值 = 已離職。離職月之後不再顯示/排班。
    resign_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 到職日（YYYY-MM-DD）；用於計算特休週年期間與額度。
    hire_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    available_shifts: Mapped[str] = mapped_column(Text, nullable=False)
    preferred_shift: Mapped[str | None] = mapped_column(Text, nullable=True)
    scheduling_mode: Mapped[str] = mapped_column(Text, nullable=False)
    # PT 每週上班天數上下限（NULL = 不限）與依星期幾可用班次 JSON（"0"~"6"，NULL = 沿用 available_shifts）
    weekly_work_days_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    weekly_work_days_max: Mapped[int | None] = mapped_column(Integer, nullable=True)
    weekday_shifts: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 見習中旗標（0=否, 1=是）；可搭配一般櫃台或 PT 等角色使用（受 H15 見習同行約束、排除 D 班備援）。
    is_trainee: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # 見習結束日（最後一天見習，YYYY-MM-DD；NULL = 不限期見習直到手動取消勾選）。
    trainee_end_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)


class ScheduleEntry(Base):
    __tablename__ = "schedule_entries"
    __table_args__ = (
        UniqueConstraint(
            "employee_id", "year", "month", "day", name="uq_schedule_entry"
        ),
        Index("idx_schedule_ym", "year", "month"),
        Index("idx_schedule_emp_ym", "employee_id", "year", "month"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    day: Mapped[int] = mapped_column(Integer, nullable=False)
    shift: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)

    employee: Mapped["Employee"] = relationship()


class DesignatedOffDay(Base):
    __tablename__ = "designated_off_days"
    __table_args__ = (
        UniqueConstraint(
            "employee_id", "year", "month", "day", name="uq_designated_off_day"
        ),
        Index("idx_designated_ym", "year", "month"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    day: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)

    employee: Mapped["Employee"] = relationship()


class SpecialLeave(Base):
    __tablename__ = "special_leaves"
    __table_args__ = (
        UniqueConstraint(
            "employee_id", "year", "month", "day", name="uq_special_leave"
        ),
        Index("idx_special_ym", "year", "month"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    day: Mapped[int] = mapped_column(Integer, nullable=False)
    leave_type: Mapped[str] = mapped_column(Text, nullable=False, default="SPECIAL")
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)

    employee: Mapped["Employee"] = relationship()


class LeaveType(Base):
    __tablename__ = "leave_types"

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    color_bg: Mapped[str] = mapped_column(Text, nullable=False)
    color_text: Mapped[str] = mapped_column(Text, nullable=False)
    is_builtin: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)


class ScheduleStatus(Base):
    __tablename__ = "schedule_statuses"

    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    month: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="draft")
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)


class ScheduleSnapshot(Base):
    __tablename__ = "schedule_snapshots"
    __table_args__ = (Index("idx_snapshot_ym", "year", "month"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    version_number: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    schedule_data: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)


class ScheduleChangeLog(Base):
    __tablename__ = "schedule_change_logs"
    __table_args__ = (Index("idx_changelog_ym", "year", "month"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    day: Mapped[int] = mapped_column(Integer, nullable=False)
    old_shift: Mapped[str] = mapped_column(Text, nullable=False)
    new_shift: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)

    employee: Mapped["Employee"] = relationship()


class DBackupRequest(Base):
    __tablename__ = "d_backup_requests"
    __table_args__ = (
        UniqueConstraint("year", "month", "day", name="uq_d_backup_request"),
        Index("idx_backup_ym", "year", "month"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    day: Mapped[int] = mapped_column(Integer, nullable=False)
    assigned_employee_id: Mapped[int | None] = mapped_column(
        ForeignKey("employees.id"), nullable=True
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)


class PreviousMonthLink(Base):
    __tablename__ = "previous_month_links"
    __table_args__ = (
        UniqueConstraint("employee_id", "year", "month", name="uq_previous_month_link"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    # 上月最後 6 天（day_6 = 最舊）。需要 6 天才能在「本月 1 日為週日」時，
    # 正確計算跨月週（週一制）屬於上月的 6 天休假狀況（見 §4 H9）。
    day_6_shift: Mapped[str | None] = mapped_column(Text, nullable=True)
    day_5_shift: Mapped[str | None] = mapped_column(Text, nullable=True)
    day_4_shift: Mapped[str | None] = mapped_column(Text, nullable=True)
    day_3_shift: Mapped[str | None] = mapped_column(Text, nullable=True)
    day_2_shift: Mapped[str | None] = mapped_column(Text, nullable=True)
    day_1_shift: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="auto")
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)

    employee: Mapped["Employee"] = relationship()


class NightRuleOverride(Base):
    __tablename__ = "night_rule_overrides"
    __table_args__ = (
        UniqueConstraint("employee_id", "rule_name", name="uq_night_rule_override"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    rule_name: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)


class SupportRequest(Base):
    __tablename__ = "support_requests"
    __table_args__ = (
        UniqueConstraint("year", "month", "day", "shift", name="uq_support_request"),
        Index("idx_support_ym", "year", "month"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    day: Mapped[int] = mapped_column(Integer, nullable=False)
    shift: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="open")
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="manual")
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)
    resolved_at: Mapped[str | None] = mapped_column(Text, nullable=True)


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)


class AnnualLeaveAdjustment(Base):
    """特休週年期間的期初已用天數與額度覆寫（每員工每期間一筆）。

    period_start = 該週年期間首日（YYYY-MM-DD）。首段為到職 +6 個月，
    其後為各到職週年日（見 annual_leave_service）。
    """

    __tablename__ = "annual_leave_adjustments"
    __table_args__ = (
        UniqueConstraint(
            "employee_id", "period_start", name="uq_annual_leave_adjustment"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    period_start: Mapped[str] = mapped_column(Text, nullable=False)
    # 系統外（導入前）已使用天數，可含 0.5。
    opening_used_days: Mapped[float] = mapped_column(nullable=False, default=0.0)
    # 手動覆寫的額度天數；NULL = 依勞基法階梯自動計算。
    entitlement_override: Mapped[float | None] = mapped_column(nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)


class AnnualLeaveManualEntry(Base):
    """半天等手動補登的特休紀錄（不寫入班表、不影響排班）。"""

    __tablename__ = "annual_leave_manual_entries"
    __table_args__ = (Index("idx_annual_leave_manual_emp", "employee_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    entry_date: Mapped[str] = mapped_column(Text, nullable=False)
    days: Mapped[float] = mapped_column(nullable=False, default=0.5)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)
