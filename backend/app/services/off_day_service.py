import calendar

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import (
    DesignatedOffDay,
    Employee,
    ScheduleEntry,
    SpecialLeave,
    now_iso,
)
from app.scheduler.off_count import count_off_blocks
from app.services.employee_service import (
    employment_window_error,
    is_schedulable_on,
    not_housekeeping_clause,
    visible_in_month_clause,
)


def _num_days(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def _day_status(
    day: int,
    designated: set[int],
    special: set[int],
    sched: dict[int, str],
) -> str | None:
    if day in special:
        return "SPECIAL"
    if day in designated:
        return "OFF"
    return sched.get(day)


def _load_sets(
    db: Session, emp_id: int, year: int, month: int
) -> tuple[set[int], set[int], dict[int, str]]:
    designated = set(
        db.scalars(
            select(DesignatedOffDay.day).where(
                DesignatedOffDay.employee_id == emp_id,
                DesignatedOffDay.year == year,
                DesignatedOffDay.month == month,
            )
        )
    )
    special = set(
        db.scalars(
            select(SpecialLeave.day).where(
                SpecialLeave.employee_id == emp_id,
                SpecialLeave.year == year,
                SpecialLeave.month == month,
            )
        )
    )
    sched = {
        e.day: e.shift
        for e in db.scalars(
            select(ScheduleEntry).where(
                ScheduleEntry.employee_id == emp_id,
                ScheduleEntry.year == year,
                ScheduleEntry.month == month,
            )
        )
    }
    return designated, special, sched


def count_consecutive_off(
    db: Session, emp_id: int, year: int, month: int
) -> tuple[int, list[int]]:
    """Return (run_count, run_days) where run_days are days in counted 連休 blocks.

    連休 = 連續非上班日（OFF + SPECIAL）長度 >=2 且含至少 1 天 OFF。
    員工到職日之前與離職日之後不計入連休。
    """
    num_days = _num_days(year, month)
    emp = db.get(Employee, emp_id)
    designated, special, sched = _load_sets(db, emp_id, year, month)
    shifts = [
        (
            _day_status(d, designated, special, sched)
            if (emp is None or is_schedulable_on(emp, year, month, d))
            else None
        )
        for d in range(1, num_days + 1)
    ]
    count, run_days = count_off_blocks(shifts)
    return count, [d + 1 for d in run_days]


def get_off_days(db: Session, year: int, month: int) -> dict:
    designated: dict[int, list[int]] = {}
    for row in db.scalars(
        select(DesignatedOffDay).where(
            DesignatedOffDay.year == year, DesignatedOffDay.month == month
        )
    ):
        designated.setdefault(row.employee_id, []).append(row.day)

    special: dict[int, list[int]] = {}
    leave_details: dict[int, dict[int, str]] = {}
    for row in db.scalars(
        select(SpecialLeave).where(
            SpecialLeave.year == year, SpecialLeave.month == month
        )
    ):
        special.setdefault(row.employee_id, []).append(row.day)
        leave_details.setdefault(row.employee_id, {})[row.day] = row.leave_type

    return {
        "designated_off_days": {
            str(k): sorted(v) for k, v in designated.items()
        },
        "special_leaves": {str(k): sorted(v) for k, v in special.items()},
        "leave_details": {
            str(k): {str(d): t for d, t in v.items()}
            for k, v in leave_details.items()
        },
    }


def get_off_day_summary(db: Session, year: int, month: int) -> dict:
    employees = list(
        db.scalars(
            select(Employee)
            .where(
                Employee.is_active == 1,
                not_housekeeping_clause(),
                visible_in_month_clause(year, month),
            )
            .order_by(Employee.id)
        )
    )
    emp_by_id = {e.id: e for e in employees}
    leave_by_emp: dict[int, dict[str, int]] = {}
    for row in db.scalars(
        select(SpecialLeave).where(
            SpecialLeave.year == year, SpecialLeave.month == month
        )
    ):
        emp_obj = emp_by_id.get(row.employee_id)
        if emp_obj is not None and not is_schedulable_on(emp_obj, year, month, row.day):
            continue
        leave_by_emp.setdefault(row.employee_id, {}).setdefault(row.leave_type, 0)
        leave_by_emp[row.employee_id][row.leave_type] += 1

    summary: dict[str, dict] = {}
    for emp in employees:
        designated, special, _ = _load_sets(db, emp.id, year, month)
        designated = {d for d in designated if is_schedulable_on(emp, year, month, d)}
        special = {d for d in special if is_schedulable_on(emp, year, month, d)}
        count, run_days = count_consecutive_off(db, emp.id, year, month)
        leave_counts = leave_by_emp.get(emp.id, {})
        summary[str(emp.id)] = {
            "consecutive_off_count": count,
            "consecutive_off_days": run_days,
            "designated_count": len(designated),
            "special_count": len(special),
            "leave_type_counts": leave_counts,
            "total_leave_days": sum(leave_counts.values()),
        }
    return summary


def add_designated_off(
    db: Session, emp_id: int, year: int, month: int, day: int
) -> DesignatedOffDay:
    emp = db.get(Employee, emp_id)
    if emp is None:
        raise ValueError("員工不存在")
    if day < 1 or day > _num_days(year, month):
        raise ValueError("日期無效")
    emp_err = employment_window_error(emp, year, month, day)
    if emp_err is not None:
        raise ValueError(emp_err)

    existing = list(
        db.scalars(
            select(DesignatedOffDay).where(
                DesignatedOffDay.employee_id == emp_id,
                DesignatedOffDay.year == year,
                DesignatedOffDay.month == month,
            )
        )
    )
    if any(d.day == day for d in existing):
        raise ValueError("該日已為指定休假")
    is_pt = emp.role == "pt"
    if not is_pt and len(existing) >= 2:
        raise ValueError("指定休假每月最多 2 天")
    if (
        db.scalars(
            select(SpecialLeave).where(
                SpecialLeave.employee_id == emp_id,
                SpecialLeave.year == year,
                SpecialLeave.month == month,
                SpecialLeave.day == day,
            )
        ).first()
        is not None
    ):
        raise ValueError("該日已為特休，無法設為指定休假")

    rec = DesignatedOffDay(
        employee_id=emp_id, year=year, month=month, day=day
    )
    db.add(rec)
    db.flush()
    if not is_pt:
        count, _ = count_consecutive_off(db, emp_id, year, month)
        if count > 2:
            db.rollback()
            raise ValueError(f"連休每月最多 2 次（將造成 {count} 次）")
    db.commit()
    db.refresh(rec)
    return rec


def remove_designated_off(
    db: Session, emp_id: int, year: int, month: int, day: int
) -> None:
    rec = db.scalars(
        select(DesignatedOffDay).where(
            DesignatedOffDay.employee_id == emp_id,
            DesignatedOffDay.year == year,
            DesignatedOffDay.month == month,
            DesignatedOffDay.day == day,
        )
    ).first()
    if rec is None:
        raise ValueError("該日無指定休假")
    db.delete(rec)
    db.commit()


def _sync_night_schedule(
    db: Session, emp: Employee, year: int, month: int, day: int, shift: str
) -> None:
    """手動模式員工（含大夜專職）假別與班表格位同步。

    自動排班員工的假別是排班輸入資料，求解後才反映到格位；
    手動模式員工格位不會經求解覆蓋，因此休假管理新增/移除假別時直接同步該日格位。
    大夜專職維持 source=night_input（清空班表時保留），其他手動員工使用 source=manual。
    """
    if emp.scheduling_mode != "manual":
        return
    # 二館支援（tag）維持 A1/C1/D1 手動支援班，不寫入 D/OFF/假別格位。
    if emp.tag:
        return

    from app.services import status_service

    if status_service.get_status(db, year, month) == "locked":
        raise PermissionError("班表已鎖定，請先解鎖才能調整手動排班假別")

    entry_source = "night_input" if emp.role == "night" else "manual"
    existing = db.scalars(
        select(ScheduleEntry).where(
            ScheduleEntry.employee_id == emp.id,
            ScheduleEntry.year == year,
            ScheduleEntry.month == month,
            ScheduleEntry.day == day,
        )
    ).first()
    if existing is None:
        db.add(
            ScheduleEntry(
                employee_id=emp.id,
                year=year,
                month=month,
                day=day,
                shift=shift,
                source=entry_source,
            )
        )
    else:
        existing.shift = shift
        existing.source = entry_source
        existing.updated_at = now_iso()


def add_special_leave(
    db: Session, emp_id: int, year: int, month: int, day: int, leave_type: str = "SPECIAL"
) -> SpecialLeave:
    emp = db.get(Employee, emp_id)
    if emp is None:
        raise ValueError("員工不存在")
    if day < 1 or day > _num_days(year, month):
        raise ValueError("日期無效")
    emp_err = employment_window_error(emp, year, month, day)
    if emp_err is not None:
        raise ValueError(emp_err)
    from app.database.models import LeaveType

    if db.get(LeaveType, leave_type) is None:
        raise ValueError("假別不存在")
    if (
        db.scalars(
            select(SpecialLeave).where(
                SpecialLeave.employee_id == emp_id,
                SpecialLeave.year == year,
                SpecialLeave.month == month,
                SpecialLeave.day == day,
            )
        ).first()
        is not None
    ):
        raise ValueError("該日已有請假記錄")
    if (
        db.scalars(
            select(DesignatedOffDay).where(
                DesignatedOffDay.employee_id == emp_id,
                DesignatedOffDay.year == year,
                DesignatedOffDay.month == month,
                DesignatedOffDay.day == day,
            )
        ).first()
        is not None
    ):
        raise ValueError("該日已為指定休假，無法設為請假")

    rec = SpecialLeave(
        employee_id=emp_id, year=year, month=month, day=day, leave_type=leave_type
    )
    db.add(rec)
    _sync_night_schedule(db, emp, year, month, day, "SPECIAL")
    db.commit()
    db.refresh(rec)
    return rec


def remove_special_leave(
    db: Session, emp_id: int, year: int, month: int, day: int
) -> None:
    rec = db.scalars(
        select(SpecialLeave).where(
            SpecialLeave.employee_id == emp_id,
            SpecialLeave.year == year,
            SpecialLeave.month == month,
            SpecialLeave.day == day,
        )
    ).first()
    if rec is None:
        raise ValueError("該日無特休")
    emp = db.get(Employee, emp_id)
    db.delete(rec)
    if emp is not None:
        _sync_night_schedule(db, emp, year, month, day, "OFF")
    db.commit()
