import calendar
from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.database.models import Employee, PreviousMonthLink, ScheduleEntry
from app.services.employee_service import (
    HOUSEKEEPING_ROLE,
    PT_ROLE,
    is_schedulable_on,
    not_housekeeping_clause,
    visible_in_month_clause,
)

VALID_SHIFTS = {"A", "B", "C", "D", "M", "OFF", "SPECIAL", None}
WORK_SHIFTS = {"A", "B", "C", "D", "M"}

# 跨月銜接儲存上月最後 N 天。需要 6 天：本月 1 日為週日時，
# 跨月週（週一制）含上月 6 天（週一~週六），第 6 天即上月的週一。
PREV_DAYS = 6
SHIFT_KEYS = [
    "day_6_shift",
    "day_5_shift",
    "day_4_shift",
    "day_3_shift",
    "day_2_shift",
    "day_1_shift",
]  # 舊→新


def _prev_day_numbers(prev_num_days: int) -> list[int]:
    """上月最後 PREV_DAYS 天（舊→新）。"""
    return list(range(prev_num_days - PREV_DAYS + 1, prev_num_days + 1))


def _not_support():
    """二館支援（帶 tag）為外部手動排班、豁免所有規則，不納入跨月銜接。

    房務與櫃台互不干涉，同樣不納入跨月銜接（另由 not_housekeeping_clause 排除）。
    """
    return (Employee.tag.is_(None)) | (Employee.tag == "")


def _prev_month(year: int, month: int) -> tuple[int, int]:
    if month == 1:
        return year - 1, 12
    return year, month - 1


def get_cross_month_links(
    db: Session, year: int, month: int, reload: bool = False
) -> dict:
    if reload:
        auto_load_from_prev_month(db, year, month)

    links = list(
        db.scalars(
            select(PreviousMonthLink)
            .join(Employee, Employee.id == PreviousMonthLink.employee_id)
            .where(
                PreviousMonthLink.year == year,
                PreviousMonthLink.month == month,
                _not_support(),
            )
        )
    )
    result: dict[str, dict] = {}
    for link in links:
        result[str(link.employee_id)] = {
            "employee_id": link.employee_id,
            "day_6_shift": link.day_6_shift,
            "day_5_shift": link.day_5_shift,
            "day_4_shift": link.day_4_shift,
            "day_3_shift": link.day_3_shift,
            "day_2_shift": link.day_2_shift,
            "day_1_shift": link.day_1_shift,
            "source": link.source,
        }

    prev_year, prev_month = _prev_month(year, month)
    prev_num_days = calendar.monthrange(prev_year, prev_month)[1]
    last_days = _prev_day_numbers(prev_num_days)
    dates = [f"{prev_month}/{d}" for d in last_days]

    return {
        "previous_month_links": result,
        "prev_month_name": f"{prev_year}年{prev_month}月",
        "prev_last_dates": dates,
    }


def auto_load_from_prev_month(db: Session, year: int, month: int) -> bool:
    prev_year, prev_month = _prev_month(year, month)
    prev_num_days = calendar.monthrange(prev_year, prev_month)[1]
    last_days = _prev_day_numbers(prev_num_days)

    entries = list(
        db.scalars(
            select(ScheduleEntry).where(
                ScheduleEntry.year == prev_year,
                ScheduleEntry.month == prev_month,
                ScheduleEntry.day.in_(last_days),
            )
        )
    )
    by_emp_day: dict[tuple[int, int], str] = {
        (e.employee_id, e.day): e.shift for e in entries
    }
    has_any = len(entries) > 0

    db.execute(
        delete(PreviousMonthLink).where(
            PreviousMonthLink.year == year, PreviousMonthLink.month == month
        )
    )

    if has_any:
        employees = list(
            db.scalars(
                select(Employee)
                .where(
                    Employee.is_active == 1,
                    _not_support(),
                    not_housekeeping_clause(),
                    visible_in_month_clause(year, month),
                )
                .order_by(Employee.id)
            )
        )
        for emp in employees:
            shifts = [
                (
                    by_emp_day.get((emp.id, d), "OFF")
                    if (emp.role == PT_ROLE and is_schedulable_on(emp, prev_year, prev_month, d))
                    else by_emp_day.get((emp.id, d))
                )
                for d in last_days
            ]
            db.add(
                PreviousMonthLink(
                    employee_id=emp.id,
                    year=year,
                    month=month,
                    day_6_shift=shifts[0],
                    day_5_shift=shifts[1],
                    day_4_shift=shifts[2],
                    day_3_shift=shifts[3],
                    day_2_shift=shifts[4],
                    day_1_shift=shifts[5],
                    source="auto",
                )
            )
    db.commit()
    return has_any


def save_cross_month_links(
    db: Session, year: int, month: int, links: list[dict]
) -> None:
    valid_links: list[dict] = []
    for link in links:
        emp = db.get(Employee, link["employee_id"])
        if emp is None:
            raise ValueError(f"員工不存在：{link['employee_id']}")
        if emp.tag:
            continue
        if emp.role == HOUSEKEEPING_ROLE:
            continue
        shifts = [link.get(k) for k in SHIFT_KEYS]
        for s in shifts:
            if s not in VALID_SHIFTS:
                raise ValueError(f"無效班次：{s}")
        valid_links.append(link)

    db.execute(
        delete(PreviousMonthLink).where(
            PreviousMonthLink.year == year, PreviousMonthLink.month == month
        )
    )
    for link in valid_links:
        db.add(
            PreviousMonthLink(
                employee_id=link["employee_id"],
                year=year,
                month=month,
                day_6_shift=link.get("day_6_shift"),
                day_5_shift=link.get("day_5_shift"),
                day_4_shift=link.get("day_4_shift"),
                day_3_shift=link.get("day_3_shift"),
                day_2_shift=link.get("day_2_shift"),
                day_1_shift=link.get("day_1_shift"),
                source="manual",
            )
        )
    db.commit()


def get_cross_month_preview(db: Session, year: int, month: int) -> dict:
    links = {
        link.employee_id: link
        for link in db.scalars(
            select(PreviousMonthLink).where(
                PreviousMonthLink.year == year, PreviousMonthLink.month == month
            )
        )
    }
    employees = list(
        db.scalars(
            select(Employee)
            .where(
                Employee.is_active == 1,
                _not_support(),
                not_housekeeping_clause(),
                visible_in_month_clause(year, month),
            )
            .order_by(Employee.id)
        )
    )
    emp_by_id = {e.id: e for e in employees}

    curr_day1 = {
        e.employee_id: e.shift
        for e in db.scalars(
            select(ScheduleEntry).where(
                ScheduleEntry.year == year,
                ScheduleEntry.month == month,
                ScheduleEntry.day == 1,
            )
        )
    }

    weekday_day1 = date(year, month, 1).weekday()
    prev_year, prev_month = _prev_month(year, month)
    last_date_str = f"{prev_month}/{calendar.monthrange(prev_year, prev_month)[1]}"

    violations: list[dict] = []
    week_summary: list[dict] = []

    for emp in employees:
        link = links.get(emp.id)
        if link is None:
            continue
        prev_shifts = [
            link.day_6_shift,
            link.day_5_shift,
            link.day_4_shift,
            link.day_3_shift,
            link.day_2_shift,
            link.day_1_shift,
        ]
        c1 = curr_day1.get(emp.id)
        is_manual = emp.scheduling_mode == "manual"

        prev_day1 = link.day_1_shift
        if not is_manual and prev_day1 == "C":
            if c1 == "A":
                violations.append(_v(emp, "shift_transition", "H5",
                    f"{last_date_str} C → {month}/1 A 違規：C 班隔天不可接 A 班"))
            elif c1 is None:
                violations.append(_v(emp, "shift_transition", "H5",
                    f"{last_date_str} 為 C 班，{month}/1 不可排 A 班"))
        elif not is_manual and prev_day1 == "D":
            if c1 == "A":
                violations.append(_v(emp, "shift_transition", "H5",
                    f"{last_date_str} D → {month}/1 A 違規：D 班隔天不可接 A 班"))
            elif c1 == "C":
                violations.append(_v(emp, "shift_transition", "H5",
                    f"{last_date_str} D → {month}/1 C 違規：D 班隔天不可接 C 班"))
            elif c1 == "M":
                violations.append(_v(emp, "shift_transition", "H5",
                    f"{last_date_str} D → {month}/1 M 違規：D 班隔天不可接 M 班"))
            elif c1 is None:
                violations.append(_v(emp, "shift_transition", "H5",
                    f"{last_date_str} 為 D 班，{month}/1 不可排 A、C、M 班"))

        consec = 0
        for s in reversed(prev_shifts):
            if s in WORK_SHIFTS:
                consec += 1
            else:
                break
        if not is_manual and consec >= 5:
            if c1 in WORK_SHIFTS:
                violations.append(_v(emp, "consecutive_work", "H4",
                    f"上月最後 {consec} 天連續上班，{month}/1 必須休假"))
            elif c1 is None:
                violations.append(_v(emp, "consecutive_work", "H4",
                    f"上月最後 {consec} 天連續上班，{month}/1 必須休假"))

        non_off = 0
        for s in reversed(prev_shifts):
            eff_s = "OFF" if (s is None and emp.role == PT_ROLE) else s
            if eff_s is not None and eff_s != "OFF":
                non_off += 1
            else:
                break
        if not is_manual and non_off >= 6:
            if c1 is not None and c1 != "OFF":
                violations.append(_v(emp, "seven_day_off", "H17",
                    f"上月最後 {non_off} 天無休假 OFF（請假不計入），{month}/1 排 {c1} 違反七休一"))
            elif c1 is None:
                violations.append(_v(emp, "seven_day_off", "H17",
                    f"上月最後 {non_off} 天無休假 OFF（請假不計入），{month}/1 必須排休假 OFF（七休一）"))

        prev_off = 0
        unknown = False
        for j in range(1, min(weekday_day1, PREV_DAYS) + 1):
            s = prev_shifts[-j]
            if s is None:
                unknown = True
                break
            if s == "OFF":
                prev_off += 1
        remaining = max(0, 2 - prev_off) if not unknown else None
        week_summary.append(
            {
                "employee_id": emp.id,
                "employee_name": emp.name,
                "prev_week_off_count": prev_off,
                "curr_week_off_count": None,
                "remaining_off": remaining,
                "at_limit": (not unknown) and prev_off >= 2,
            }
        )

    return {"violations": violations, "cross_month_week_summary": week_summary}


def _v(emp: Employee, vtype: str, rule: str, message: str) -> dict:
    return {
        "employee_id": emp.id,
        "employee_name": emp.name,
        "type": vtype,
        "rule": rule,
        "message": message,
    }
