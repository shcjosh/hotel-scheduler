from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.database.models import (
    DesignatedOffDay,
    Employee,
    NightRuleOverride,
    PreviousMonthLink,
    ScheduleEntry,
    SpecialLeave,
    SupportRequest,
    now_iso,
)
from app.schemas.schedule import ScheduleEntryCreate, ScheduleEntryUpdate
from app.scheduler.off_count import count_off_blocks
from app.services import holiday_service, meeting_service
from app.services.employee_service import (
    HOUSEKEEPING_ROLE,
    PT_ROLE,
    _from_json,
    _from_weekday_shifts_json,
    employment_window_error,
    group_clause,
    is_schedulable_on,
    is_trainee_on,
    visible_in_month_clause,
)

import calendar
from datetime import date
import json

VALID_CELL_SHIFTS = {"A", "B", "C", "D", "M", "OFF", "SPECIAL", "A1", "C1", "D1", "EMPTY"}
WORK_SHIFTS_SET = {"A", "B", "C", "D", "M", "A1", "C1", "D1"}


def list_entries(
    db: Session,
    *,
    employee_id: int | None = None,
    year: int | None = None,
    month: int | None = None,
    day: int | None = None,
) -> list[ScheduleEntry]:
    stmt = select(ScheduleEntry)
    if employee_id is not None:
        stmt = stmt.where(ScheduleEntry.employee_id == employee_id)
    if year is not None:
        stmt = stmt.where(ScheduleEntry.year == year)
    if month is not None:
        stmt = stmt.where(ScheduleEntry.month == month)
    if day is not None:
        stmt = stmt.where(ScheduleEntry.day == day)
    return list(db.scalars(stmt.order_by(ScheduleEntry.employee_id, ScheduleEntry.day)))


def get_month_view(
    db: Session, year: int, month: int, num_days: int, group: str = "front"
) -> dict[str, list[str]]:
    """Return {employee_name: [shift per day]} for the month (empty days -> 'OFF').

    group='front'（預設）只回櫃台群（排除房務）；group='housekeeping' 只回房務。
    """
    employees = list(
        db.scalars(
            select(Employee)
            .where(
                Employee.is_active == 1,
                group_clause(group),
                visible_in_month_clause(year, month),
            )
            .order_by(Employee.sort_order.asc(), Employee.id.asc())
        )
    )
    entries = list_entries(db, year=year, month=month)

    by_emp: dict[int, dict[int, str]] = {e.id: {} for e in employees}
    src_by_emp: dict[int, dict[int, str]] = {e.id: {} for e in employees}
    for entry in entries:
        if entry.employee_id in by_emp:
            by_emp[entry.employee_id][entry.day] = entry.shift
            src_by_emp[entry.employee_id][entry.day] = entry.source

    leave_by_emp: dict[int, dict[int, str]] = {}
    for lv in db.scalars(
        select(SpecialLeave).where(
            SpecialLeave.year == year, SpecialLeave.month == month
        )
    ):
        leave_by_emp.setdefault(lv.employee_id, {})[lv.day] = lv.leave_type

    schedule: dict[str, list[str]] = {}
    sources: dict[str, list[str]] = {}
    leave_details: dict[str, dict[int, str]] = {}
    for emp in employees:
        schedule[emp.name] = [by_emp[emp.id].get(d, "EMPTY") for d in range(1, num_days + 1)]
        sources[emp.name] = [src_by_emp[emp.id].get(d, "auto") for d in range(1, num_days + 1)]
        leave_details[emp.name] = leave_by_emp.get(emp.id, {})

    from app.services import annual_leave_service

    leave_info = annual_leave_service.month_leave_info(
        db, employees, year, month, num_days
    )
    leave_sequence = {name: info["sequence"] for name, info in leave_info.items()}
    leave_base = {name: info["base"] for name, info in leave_info.items()}
    return {
        "schedule": schedule,
        "sources": sources,
        "leave_details": leave_details,
        "leave_sequence": leave_sequence,
        "leave_base": leave_base,
    }


def replace_month_schedule(
    db: Session,
    year: int,
    month: int,
    entries: list[dict],
    employee_ids: list[int] | None = None,
) -> None:
    """Replace schedule entries for the month.

    When `employee_ids` is provided, only deletes & replaces entries for those
    employees (preserving manual-mode staff, housekeeping, and support entries).
    """
    if employee_ids is None:
        db.execute(
            delete(ScheduleEntry).where(
                ScheduleEntry.year == year, ScheduleEntry.month == month
            )
        )
    elif employee_ids:
        db.execute(
            delete(ScheduleEntry).where(
                ScheduleEntry.year == year,
                ScheduleEntry.month == month,
                ScheduleEntry.employee_id.in_(employee_ids),
            )
        )
    for e in entries:
        db.add(
            ScheduleEntry(
                employee_id=e["employee_id"],
                year=year,
                month=month,
                day=e["day"],
                shift=e["shift"],
                source=e["source"],
            )
        )
    db.commit()


def clear_month_schedule(db: Session, year: int, month: int, group: str = "front") -> int:
    """Delete schedule entries for the month.

    group='front'（預設）：清櫃台群，保留大夜手動輸入（source='night_input'）。
    group='housekeeping'：只清房務群，不動櫃台任何格位。

    兩種清空一併：
    - 借用/請假紀錄（房務群 clear 會連同房務假別清掉；櫃台的指定休/請假保留）
    - 支援請求（source 不限；下次排班由診斷重新產生）
    - 月狀態回「draft」（鎖定月份須先解鎖；由呼叫端先行檢查）
    """
    from app.services import status_service

    emp_ids = list(db.scalars(select(Employee.id).where(group_clause(group))))
    if not emp_ids:
        return 0
    if status_service.get_status(db, year, month) == "locked":
        raise PermissionError("班表已鎖定，請先解鎖才能清空")
    stmt = delete(ScheduleEntry).where(
        ScheduleEntry.year == year,
        ScheduleEntry.month == month,
        ScheduleEntry.employee_id.in_(emp_ids),
    )
    if group != "housekeeping":
        stmt = stmt.where(ScheduleEntry.source != "night_input")
    result = db.execute(stmt)
    # 房務的假別只透過房務班表格位建立，清空房務班表時一併清除，
    # 避免留下孤兒特休紀錄持續計入特休已用。
    if group == "housekeeping":
        db.execute(
            delete(SpecialLeave).where(
                SpecialLeave.year == year,
                SpecialLeave.month == month,
                SpecialLeave.employee_id.in_(emp_ids),
            )
        )
    else:
        # 支援請求屬首台/求解互動資料；殘留會讓下次排班把該日該班視為已覆蓋
        # （B 班異常的來源），清空班表時全部清除（手動/自動皆含）。
        db.execute(
            delete(SupportRequest).where(
                SupportRequest.year == year,
                SupportRequest.month == month,
            )
        )
    # 狀態回草稿
    status_service.set_status(db, year, month, "draft")
    db.commit()
    return result.rowcount or 0


def get_entry(db: Session, entry_id: int) -> ScheduleEntry | None:
    return db.get(ScheduleEntry, entry_id)


def create_entry(db: Session, data: ScheduleEntryCreate) -> ScheduleEntry:
    entry = ScheduleEntry(
        employee_id=data.employee_id,
        year=data.year,
        month=data.month,
        day=data.day,
        shift=data.shift,
        source=data.source,
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


def update_entry(
    db: Session, entry: ScheduleEntry, data: ScheduleEntryUpdate
) -> ScheduleEntry:
    payload = data.model_dump(exclude_unset=True)
    if "shift" in payload:
        entry.shift = payload["shift"]
    if "source" in payload:
        entry.source = payload["source"]
    entry.updated_at = now_iso()
    db.commit()
    db.refresh(entry)
    return entry


def delete_entry(db: Session, entry: ScheduleEntry) -> None:
    db.delete(entry)
    db.commit()


def upsert_cell(
    db: Session,
    emp_id: int,
    year: int,
    month: int,
    day: int,
    shift: str,
    leave_type: str | None = None,
    reason: str | None = None,
) -> ScheduleEntry:
    emp = db.get(Employee, emp_id)
    if emp is None or not emp.is_active:
        raise ValueError("員工不存在或已停用")
    if shift not in VALID_CELL_SHIFTS:
        raise ValueError(f"無效班次：{shift}")
    emp_err = employment_window_error(emp, year, month, day)
    if emp_err is not None:
        raise ValueError(emp_err)

    is_support = bool(emp.tag)
    is_night = emp.role == "night"
    is_housekeeping = emp.role == HOUSEKEEPING_ROLE
    if is_support:
        # 二館支援人員只能排 A1/C1/D1 或空（tag 優先於角色，如大夜專職的二館支援）
        if shift not in ("A1", "C1", "D1", "EMPTY"):
            raise ValueError("二館支援人員只能排 A1 / C1 / D1 / 空")
    elif shift in ("A1", "C1", "D1"):
        raise ValueError("A1 / C1 / D1 僅限二館支援人員")
    elif is_housekeeping:
        # 房務：只上 A（09:00-18:00）、假別（SPECIAL＋leave_type）或休，完全手動，
        # 不做任何規則檢測。
        if shift not in ("A", "OFF", "SPECIAL", "EMPTY"):
            raise ValueError("房務人員只能排 A、假別或休")
    elif emp.role == PT_ROLE:
        if shift in ("D", "OFF"):
            raise ValueError("PT 人員不可排 D 班或休假（沒上班請留空）")
    # v1.4.0：所有本館櫃台人員（含一般/管理職/見習/大夜）於畫筆與點格編輯皆可排 A/B/C/D/M/OFF/假別/空

    from app.services import status_service

    status = status_service.get_status(db, year, month)
    if status == "locked":
        raise PermissionError("班表已鎖定，無法修改")

    existing = db.scalars(
        select(ScheduleEntry).where(
            ScheduleEntry.employee_id == emp_id,
            ScheduleEntry.year == year,
            ScheduleEntry.month == month,
            ScheduleEntry.day == day,
        )
    ).first()

    old_shift = existing.shift if existing is not None else "OFF"

    # Sync leave/designated records with the new cell value.
    if shift == "SPECIAL":
        lt = leave_type or "SPECIAL"
        sl = db.scalars(
            select(SpecialLeave).where(
                SpecialLeave.employee_id == emp_id,
                SpecialLeave.year == year,
                SpecialLeave.month == month,
                SpecialLeave.day == day,
            )
        ).first()
        if sl is None:
            db.add(
                SpecialLeave(
                    employee_id=emp_id, year=year, month=month, day=day, leave_type=lt
                )
            )
        else:
            sl.leave_type = lt
        drec = db.scalars(
            select(DesignatedOffDay).where(
                DesignatedOffDay.employee_id == emp_id,
                DesignatedOffDay.year == year,
                DesignatedOffDay.month == month,
                DesignatedOffDay.day == day,
            )
        ).first()
        if drec is not None:
            db.delete(drec)
    else:
        sl = db.scalars(
            select(SpecialLeave).where(
                SpecialLeave.employee_id == emp_id,
                SpecialLeave.year == year,
                SpecialLeave.month == month,
                SpecialLeave.day == day,
            )
        ).first()
        if sl is not None:
            db.delete(sl)

    source = "night_input" if (is_night and emp.scheduling_mode == "manual") else "manual"
    if existing is not None:
        existing.shift = shift
        existing.source = source
        existing.updated_at = now_iso()
    else:
        existing = ScheduleEntry(
            employee_id=emp_id, year=year, month=month, day=day,
            shift=shift, source=source,
        )
        db.add(existing)

    db.flush()

    if shift == "EMPTY":
        db.delete(existing)

    if status == "published":
        from app.services import change_log_service

        change_log_service.record_change(
            db, year, month, emp_id, day, old_shift, shift, reason
        )

    db.commit()
    return existing


def validate_cell(
    db: Session, emp_id: int, year: int, month: int, day: int, new_shift: str
) -> dict:
    emp = db.get(Employee, emp_id)
    if emp is None or not emp.is_active:
        raise ValueError("員工不存在或已停用")
    if new_shift not in VALID_CELL_SHIFTS:
        raise ValueError(f"無效班次：{new_shift}")

    emp_err = employment_window_error(emp, year, month, day)
    if emp_err is not None:
        return {
            "violations": [{"rule": "EMPLOYMENT", "severity": "hard", "message": emp_err}],
            "warnings": [],
        }

    # 二館支援人員完全豁免規則檢驗
    if emp.tag:
        return {"violations": [], "warnings": []}

    # 房務完全豁免規則檢驗（純手動、與櫃台互不干涉）
    if emp.role == HOUSEKEEPING_ROLE:
        return {"violations": [], "warnings": []}

    # 手動模式員工豁免規則檢驗；大夜專職若明確關閉「無視所有規則」才依開關檢查
    disabled_night: set[str] = set()
    if emp.scheduling_mode == "manual":
        if emp.role != "night":
            return {"violations": [], "warnings": []}
        overrides = {
            r.rule_name: bool(r.enabled)
            for r in db.scalars(
                select(NightRuleOverride).where(
                    NightRuleOverride.employee_id == emp_id
                )
            )
        }
        if overrides.get("ALL", True):
            return {"violations": [], "warnings": []}
        disabled_night = {r for r in ("H4", "H12") if not overrides.get(r, False)}
        if "H4" in disabled_night:
            disabled_night.add("H17")

    num_days = calendar.monthrange(year, month)[1]
    entries = {
        e.day: (e.shift, e.source)
        for e in db.scalars(
            select(ScheduleEntry).where(
                ScheduleEntry.employee_id == emp_id,
                ScheduleEntry.year == year,
                ScheduleEntry.month == month,
            )
        )
    }
    shifts = [entries.get(d, (None, None))[0] for d in range(1, num_days + 1)]
    is_pt = emp.role == PT_ROLE
    if is_pt:
        shifts = ["OFF" if (s is None or s == "EMPTY") else s for s in shifts]
    link = db.scalars(
        select(PreviousMonthLink).where(
            PreviousMonthLink.employee_id == emp_id,
            PreviousMonthLink.year == year,
            PreviousMonthLink.month == month,
        )
    ).first()
    prev_shifts = (
        [
            link.day_6_shift, link.day_5_shift, link.day_4_shift,
            link.day_3_shift, link.day_2_shift, link.day_1_shift,
        ]
        if link else [None] * 6
    )
    if is_pt and link:
        prev_shifts = ["OFF" if s is None else s for s in prev_shifts]

    shifts[day - 1] = "OFF" if (is_pt and new_shift == "EMPTY") else new_shift
    avail = set(_from_json(emp.available_shifts))
    pt_weekday_ws = _from_weekday_shifts_json(emp.weekday_shifts) if is_pt else None
    idx = day - 1
    prev_shift = shifts[idx - 1] if day > 1 else prev_shifts[-1]
    next_shift = shifts[idx + 1] if day < num_days else None

    violations: list[dict] = []
    warnings: list[dict] = []

    def v(rule, msg):
        violations.append({"rule": rule, "severity": "hard", "message": msg})

    def w(rule, msg):
        warnings.append({"rule": rule, "severity": "soft", "message": msg})

    if is_pt and new_shift == "D":
        v("H7", "PT 人員不可排 D 班")
    if is_pt and new_shift in WORK_SHIFTS_SET:
        holidays = holiday_service.get_month_holidays(db, year, month)
        if day in holidays:
            w("S12", f"{month}/{day} 為國定假日（{holidays[day]}），PT 建議盡量避免上班")
    if emp.role == "manager" and new_shift in ("B", "C", "D", "OFF"):
        meetings = meeting_service.get_month_meetings(db, year, month)
        if day in meetings:
            label = "休" if new_shift == "OFF" else f"{new_shift} 班"
            w("S13", f"{month}/{day} 為主會日，管理職排 {label}，建議盡量排 A 或 M 班")

    # H7：手動排了未勾選的班別 → 顯示為軟性警告（可略過、不擋存檔）
    if is_pt:
        wd = date(year, month, day).weekday()
        day_avail = (
            set(pt_weekday_ws.get(str(wd), [])) - {"D"}
            if pt_weekday_ws is not None
            else (avail - {"D"})
        )
        if new_shift in WORK_SHIFTS_SET and new_shift != "D" and new_shift not in day_avail:
            w("H7", f"{new_shift} 不在 {emp.name} 該星期的可上班班次（可略過）")
    elif new_shift in WORK_SHIFTS_SET and new_shift not in avail:
        w("H7", f"{new_shift} 不在 {emp.name} 的可上班班次（可略過）")

    # H1 每日上限 + H15 見習同行：需要同日所有櫃台員工的班別。
    day_shifts = {
        row.employee_id: row.shift
        for row in db.scalars(
            select(ScheduleEntry).where(
                ScheduleEntry.year == year,
                ScheduleEntry.month == month,
                ScheduleEntry.day == day,
            )
        )
    }
    if new_shift == "EMPTY":
        day_shifts.pop(emp_id, None)
    else:
        day_shifts[emp_id] = new_shift

    a_total = c_total = b_total = d_total = 0
    mentor_a = mentor_c = 0
    for other in db.scalars(select(Employee).where(Employee.is_active == 1)):
        # 二館支援（tag）與房務不計入櫃台每日覆蓋；本館非見習人員（含手動 PT）皆計入覆蓋與同行。
        if other.tag or other.role == HOUSEKEEPING_ROLE:
            continue
        if not is_schedulable_on(other, year, month, day):
            continue
        other_shift = day_shifts.get(other.id)
        other_is_trainee = is_trainee_on(other, year, month, day)
        is_mentor = other.id != emp_id and not other_is_trainee and other.role != PT_ROLE
        if other_shift == "A":
            a_total += 1
            if is_mentor:
                mentor_a += 1
        elif other_shift == "C":
            c_total += 1
            if is_mentor:
                mentor_c += 1
        elif other_shift == "B":
            b_total += 1
        elif other_shift == "D":
            d_total += 1

    if a_total > 2:
        v("H1", f"{month}/{day} A 班超過 2 人")
    if c_total > 2:
        v("H1", f"{month}/{day} C 班超過 2 人")
    if b_total > 1:
        v("H1", f"{month}/{day} B 班超過 1 人")
    if d_total > 1:
        v("H1", f"{month}/{day} D 班超過 1 人")

    if is_trainee_on(emp, year, month, day):
        if new_shift == "A" and mentor_a < 1:
            v("H15", "A 班見習生需要同班非見習人員")
        elif new_shift == "C" and mentor_c < 1:
            v("H15", "C 班見習生需要同班非見習人員")
        elif new_shift == "B" and (mentor_a < 1 or mentor_c < 1):
            v("H15", "B 班見習生需要 A、C 班各有非見習人員")

    # H5 prev -> cell, cell -> next
    if prev_shift == "C" and new_shift == "A":
        v("H5", f"前日 C → {month}/{day} A 違規：C 班隔天不可接 A 班")
    if prev_shift == "D" and new_shift == "A":
        v("H5", f"前日 D → {month}/{day} A 違規：D 班隔天不可接 A 班")
    if prev_shift == "D" and new_shift == "C":
        v("H5", f"前日 D → {month}/{day} C 違規：D 班隔天不可接 C 班")
    if prev_shift == "D" and new_shift == "M":
        v("H5", f"前日 D → {month}/{day} M 違規：D 班隔天不可接 M 班")
    if next_shift is not None:
        if new_shift == "C" and next_shift == "A":
            v("H5", f"{month}/{day} C → 次日 A 違規：C 班隔天不可接 A 班")
        if new_shift == "D" and next_shift == "A":
            v("H5", f"{month}/{day} D → 次日 A 違規：D 班隔天不可接 A 班")
        if new_shift == "D" and next_shift == "C":
            v("H5", f"{month}/{day} D → 次日 C 違規：D 班隔天不可接 C 班")
        if new_shift == "D" and next_shift == "M":
            v("H5", f"{month}/{day} D → 次日 M 違規：D 班隔天不可接 M 班")

    # S2/S3
    def soft_trans(cur, nxt, label):
        if cur == "B" and nxt == "A":
            w("S2", f"{label} B→A 盡量避免")
        if cur == "C" and nxt == "B":
            w("S3", f"{label} C→B 盡量避免")

    if prev_shift is not None:
        soft_trans(prev_shift, new_shift, f"前日→{month}/{day}")
    if next_shift is not None:
        soft_trans(new_shift, next_shift, f"{month}/{day}→次日")

    # 月中到職或月中離職者，在職天數不完整，跳過 H4 與 H12
    mk = f"{year:04d}-{month:02d}"
    is_partial_month = (
        (emp.hire_date is not None and emp.hire_date[:7] == mk and int(emp.hire_date[8:10]) > 1)
        or (emp.resign_date is not None and emp.resign_date[:7] == mk and int(emp.resign_date[8:10]) < num_days)
    )

    if not is_partial_month:
        # H4 / H17: windows containing the cell (extended with prev 6)
        extended = prev_shifts + shifts
        cell_idx = day + 5  # index in extended
        for start in range(max(0, cell_idx - 5), min(len(extended) - 5, cell_idx) + 1):
            window = extended[start:start + 6]
            if None in window:
                continue
            if not any(s in ("OFF", "SPECIAL") for s in window):
                v("H4", f"連續 6 天上班（含跨月）含 {month}/{day}")
                break

        for start in range(max(0, cell_idx - 6), min(len(extended) - 6, cell_idx) + 1):
            window = extended[start:start + 7]
            if None in window:
                continue
            if not any(s == "OFF" for s in window):
                v("H17", f"連續 7 天無休假 OFF（違反七休一，請假不計入，含 {month}/{day}）")
                break

        if not is_pt:
            # H12: recompute 連休 blocks
            runs, _ = count_off_blocks(shifts)
            if runs != 2:
                v("H12", f"連休 {runs} 次（應為 2）")
        else:
            min_d = emp.weekly_work_days_min
            max_d = emp.weekly_work_days_max
            if min_d is not None or max_d is not None:
                wd = date(year, month, day).weekday()
                w_start = day - wd
                w_end = day + (6 - wd)
                w_days = [d_num for d_num in range(max(1, w_start), min(num_days, w_end) + 1)]
                curr_work = sum(1 for d_num in w_days if shifts[d_num - 1] in WORK_SHIFTS_SET)
                prev6 = (
                    [
                        link.day_6_shift, link.day_5_shift, link.day_4_shift,
                        link.day_3_shift, link.day_2_shift, link.day_1_shift,
                    ]
                    if link else None
                )
                crosses_prev = w_start < 1
                prev_work = 0
                if crosses_prev and prev6 is not None:
                    prev_needed = 1 - w_start
                    prev_work = sum(1 for j in range(1, prev_needed + 1) if prev6[-j] in WORK_SHIFTS_SET)
                total_work = prev_work + curr_work
                if max_d is not None and total_work > max_d:
                    v("H16", f"該週上班 {total_work} 天（PT 最多 {max_d} 天）")
                is_full_week = (w_start >= 1 and w_end <= num_days) or (crosses_prev and prev6 is not None)
                if min_d is not None and is_full_week and total_work < min_d:
                    v("H16", f"該週上班 {total_work} 天（PT 最少應 {min_d} 天）")

    if disabled_night:
        violations = [x for x in violations if x["rule"] not in disabled_night]

    return {"violations": violations, "warnings": warnings}


def get_validation_report(db: Session, year: int, month: int) -> dict:
    from app.scheduler import data_loader, validator

    data = data_loader.load(db, year, month)
    num_days = data.num_days
    entries = list_entries(db, year=year, month=month)
    by_emp: dict[int, dict[int, str]] = {e.id: {} for e in data.employees}
    for e in entries:
        if e.employee_id in by_emp:
            by_emp[e.employee_id][e.day] = e.shift
    schedule = {
        emp.id: [
            (
                (by_emp[emp.id].get(d, "OFF") if emp.role == PT_ROLE else by_emp[emp.id].get(d))
                if data.is_employed_on(emp.id, d)
                else None
            )
            for d in range(1, num_days + 1)
        ]
        for emp in data.employees
    }

    hard = validator.validate(data, schedule)
    soft = validator.validate_soft(data, schedule)
    s5_count = validator.count_preferred_unsatisfied(data, schedule)
    s6_spread = validator.compute_fairness_spread(data, schedule)

    # filter out violations for disabled night rules
    night_rules = {"H2", "H3", "H4", "H12"}
    disabled_night: dict[str, list[str]] = {}
    hard_filtered = []
    for v in hard:
        if v["rule"] in night_rules and v["employee_id"] is not None:
            emp = next((e for e in data.employees if e.id == v["employee_id"]), None)
            if emp and emp.role == "night":
                enabled = data.night_rule_overrides.get(emp.id)
                if enabled is not None and v["rule"] not in enabled:
                    continue
        elif v["rule"] == "H17" and v["employee_id"] is not None:
            emp = next((e for e in data.employees if e.id == v["employee_id"]), None)
            if emp and emp.role == "night":
                enabled = data.night_rule_overrides.get(emp.id)
                if enabled is not None and "H4" not in enabled:
                    continue
        hard_filtered.append(v)
    hard = hard_filtered

    for emp in data.employees:
        if emp.role != "night":
            continue
        if emp.id in data.night_ignore_all:
            disabled_night[str(emp.id)] = ["ALL"]
            continue
        enabled = data.night_rule_overrides.get(emp.id)
        if enabled is not None:
            disabled = [r for r in night_rules if r not in enabled]
            if disabled:
                disabled_night[str(emp.id)] = disabled

    hard_out = [{**h, "severity": "hard"} for h in hard]
    soft_out = [{**s, "severity": "soft"} for s in soft]
    if s6_spread > 2:
        soft_out.append({
            "rule": "S6", "severity": "soft", "employee_id": None,
            "employee_name": None, "day": None,
            "message": f"上班天數最大最小差 {s6_spread}（建議 <=2）",
        })

    per_rule: dict[str, dict] = {}
    for rule, desc in validator.RULE_DESCRIPTIONS.items():
        if rule == "H7":
            cnt = sum(1 for s in soft if s["rule"] == "H7")
        elif rule.startswith("H"):
            cnt = sum(1 for h in hard if h["rule"] == rule)
        elif rule == "S5":
            cnt = s5_count
        elif rule == "S6":
            cnt = 1 if s6_spread > 2 else 0
        else:
            cnt = sum(1 for s in soft if s["rule"] == rule)
        per_rule[rule] = {"violations": cnt, "description": desc}

    total_hard = len(hard_out)
    total_soft = len(soft_out)
    return {
        "summary": {
            "total_violations": total_hard + total_soft,
            "hard_violations": total_hard,
            "soft_warnings": total_soft,
            "is_valid": total_hard == 0,
        },
        "violations": hard_out,
        "warnings": soft_out,
        "per_rule_summary": per_rule,
        "disabled_night_rules": disabled_night,
    }
