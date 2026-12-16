import json

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.database.models import (
    AnnualLeaveAdjustment,
    AnnualLeaveManualEntry,
    DBackupRequest,
    DesignatedOffDay,
    Employee,
    NightRuleOverride,
    PreviousMonthLink,
    ScheduleEntry,
    SpecialLeave,
    now_iso,
)
from app.schemas.employee import (
    ROLE_DEFAULTS,
    EmployeeCreate,
    EmployeeUpdate,
)


HOUSEKEEPING_ROLE = "housekeeping"
TRAINEE_ROLE = "trainee"
PT_ROLE = "pt"
TRAINEE_SHIFTS = {"A", "B", "C"}
PT_ALLOWED_SHIFTS = {"A", "B", "C", "M"}
SHIFT_ORDER = ["A", "B", "C", "D", "M"]


def validate_role_shifts(role: str, shifts: list[str], mode: str | None = None) -> None:
    """角色與可上班班次／排班方式的相容性檢查。

    v1.4.0 起櫃台身分與可上班班次／自動手動模式完全脫鉤：
    所有櫃台角色皆可自由勾選 A/B/C/D/M 與切換自動/手動。
    房務仍固定只上 A 且為手動排班。
    PT 不可排 D 班。
    """
    if role == HOUSEKEEPING_ROLE:
        invalid = [s for s in shifts if s != "A"]
        if invalid:
            raise ValueError("房務人員只能排 A 班")
        if mode is not None and mode != "manual":
            raise ValueError("房務人員僅支援手動排班")
    elif role == PT_ROLE:
        if "D" in shifts:
            raise ValueError("PT 人員不可排 D 班")


def month_key(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


def not_housekeeping_clause():
    """SQL filter：排除房務員工（櫃台班表/求解/統計/休假等預設只看櫃台群）。"""
    return Employee.role != HOUSEKEEPING_ROLE


def housekeeping_clause():
    """SQL filter：只取房務員工。"""
    return Employee.role == HOUSEKEEPING_ROLE


def group_clause(group: str):
    """依群組回傳員工 SQL filter。group='housekeeping' → 只看房務；其餘 → 排除房務。"""
    return housekeeping_clause() if group == "housekeeping" else not_housekeeping_clause()


def visible_in_month_clause(year: int, month: int):
    """SQL filter：查詢該月份時可見的員工。

    - 已離職員工（resign_date 有值）在「最後上班月」及之前仍可見，該月之後不再出現。
    - 有到職日（hire_date 有值）的員工在「到職月」及之後可見，到職月之前不出現。
    搭配 Employee.is_active == 1 使用。
    """
    mk = month_key(year, month)
    return and_(
        or_(
            Employee.resign_date.is_(None),
            func.substr(Employee.resign_date, 1, 7) >= mk,
        ),
        or_(
            Employee.hire_date.is_(None),
            func.substr(Employee.hire_date, 1, 7) <= mk,
        ),
    )


def is_visible_in_month(emp: Employee, year: int, month: int) -> bool:
    mk = month_key(year, month)
    if emp.resign_date and emp.resign_date[:7] < mk:
        return False
    if emp.hire_date and emp.hire_date[:7] > mk:
        return False
    return True


def is_schedulable_on(emp: Employee, year: int, month: int, day: int) -> bool:
    """員工在指定日期是否在職（hire_date <= date <= resign_date）。"""
    iso = f"{month_key(year, month)}-{day:02d}"
    if emp.hire_date and iso < emp.hire_date:
        return False
    if emp.resign_date and iso > emp.resign_date:
        return False
    return True


def employment_window_error(emp: Employee, year: int, month: int, day: int) -> str | None:
    """若該日期超出員工在職期間，回傳中文原因；在職則回傳 None。"""
    iso = f"{month_key(year, month)}-{day:02d}"
    if emp.hire_date and iso < emp.hire_date:
        return "該員工尚未到職，無法排班"
    if emp.resign_date and iso > emp.resign_date:
        return "該員工已離職，無法排班"
    return None


def is_trainee_on(emp, year: int, month: int, day: int) -> bool:
    """員工在指定日期（1-based）是否仍處於見習中（含 trainee_end_date 當天）。"""
    if not (bool(getattr(emp, "is_trainee", False)) or getattr(emp, "role", None) == TRAINEE_ROLE):
        return False
    end = getattr(emp, "trainee_end_date", None)
    if not end:
        return True
    iso = f"{month_key(year, month)}-{day:02d}"
    return iso <= end


def is_trainee_in_month(emp, year: int, month: int) -> bool:
    """員工在指定月份是否至少有一天處於見習中（用於月統計與介面顯示）。"""
    if not (bool(getattr(emp, "is_trainee", False)) or getattr(emp, "role", None) == TRAINEE_ROLE):
        return False
    end = getattr(emp, "trainee_end_date", None)
    if not end:
        return True
    return end >= f"{month_key(year, month)}-01"


def _to_json(shifts: list[str] | None) -> str:
    return json.dumps(shifts or [], ensure_ascii=False)


def _from_json(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _to_weekday_shifts_json(ws: dict[str, list[str]] | None) -> str | None:
    if ws is None:
        return None
    return json.dumps(ws, ensure_ascii=False)


def _from_weekday_shifts_json(raw: str | None) -> dict[str, list[str]] | None:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(value, dict):
        return None
    return {str(k): list(v) for k, v in value.items() if isinstance(v, list)}


def _validate_and_sync_pt(
    role: str,
    shifts: list[str],
    pref: str | None,
    weekly_min: int | None,
    weekly_max: int | None,
    weekday_shifts: dict[str, list[str]] | None,
    *,
    pref_explicit: bool = False,
) -> tuple[list[str], str | None, int | None, int | None, dict[str, list[str]] | None]:
    if role != PT_ROLE:
        return shifts, pref, None, None, None

    if weekly_min is not None and weekly_max is not None and weekly_min > weekly_max:
        raise ValueError("每週最少上班天數不可大於最多天數")

    if weekday_shifts is not None:
        norm: dict[str, list[str]] = {}
        for wd in range(7):
            key = str(wd)
            day_list = list(weekday_shifts.get(key, []))
            if "D" in day_list:
                raise ValueError("PT 人員不可排 D 班")
            norm[key] = [s for s in SHIFT_ORDER if s in day_list]
        union = [
            s for s in SHIFT_ORDER if any(s in norm[str(wd)] for wd in range(7))
        ]
        if not union:
            raise ValueError("星期可上班班次至少須勾選 1 個班別")
        shifts = union
        weekday_shifts = norm
        if pref is not None and pref not in shifts:
            if pref_explicit:
                raise ValueError(f"preferred_shift '{pref}' not in available_shifts")
            pref = None
    else:
        if "D" in shifts:
            raise ValueError("PT 人員不可排 D 班")

    return shifts, pref, weekly_min, weekly_max, weekday_shifts


def _apply_defaults(
    *,
    role: str,
    available_shifts: list[str] | None,
    preferred_shift: str | None,
    scheduling_mode: str | None,
    weekly_work_days_min: int | None = None,
    weekly_work_days_max: int | None = None,
    weekday_shifts: dict[str, list[str]] | None = None,
) -> tuple[list[str], str | None, str, int | None, int | None, dict[str, list[str]] | None]:
    defaults = ROLE_DEFAULTS.get(role, ROLE_DEFAULTS["general"])
    shifts = available_shifts if available_shifts is not None else defaults["available_shifts"]
    pref = preferred_shift if preferred_shift is not None else defaults["preferred_shift"]
    mode = scheduling_mode or defaults["scheduling_mode"]
    shifts, pref, w_min, w_max, ws = _validate_and_sync_pt(
        role,
        shifts,
        pref,
        weekly_work_days_min,
        weekly_work_days_max,
        weekday_shifts,
        pref_explicit=preferred_shift is not None,
    )
    if pref is not None and pref not in shifts:
        raise ValueError(f"preferred_shift '{pref}' not in available_shifts")
    validate_role_shifts(role, shifts, mode)
    return shifts, pref, mode, w_min, w_max, ws


def list_employees(db: Session, *, include_inactive: bool = False) -> list[Employee]:
    stmt = select(Employee)
    if not include_inactive:
        stmt = stmt.where(Employee.is_active == 1)
    return list(db.scalars(stmt.order_by(Employee.sort_order.asc(), Employee.id.asc())))


def get_employee(db: Session, employee_id: int) -> Employee | None:
    return db.get(Employee, employee_id)


def create_employee(db: Session, data: EmployeeCreate) -> Employee:
    role = data.role
    is_trainee = bool(data.is_trainee)
    if role == TRAINEE_ROLE:
        # 舊版 role='trainee' 相容轉為 general + is_trainee=True
        role = "general"
        is_trainee = True

    shifts, pref, mode, w_min, w_max, ws = _apply_defaults(
        role=role,
        available_shifts=data.available_shifts,
        preferred_shift=data.preferred_shift,
        scheduling_mode=data.scheduling_mode,
        weekly_work_days_min=data.weekly_work_days_min,
        weekly_work_days_max=data.weekly_work_days_max,
        weekday_shifts=data.weekday_shifts,
    )
    if data.sort_order is None:
        max_order = db.scalar(
            select(Employee.sort_order).order_by(Employee.sort_order.desc()).limit(1)
        ) or 0
        sort_order = max_order + 1
    else:
        sort_order = data.sort_order
    hire = data.hire_date or None
    resign = data.resign_date or None
    if hire and resign and hire > resign:
        raise ValueError("離職日不可早於到職日")
    tag = data.tag or None
    if role == HOUSEKEEPING_ROLE or tag:
        is_trainee = False
    trainee_end = (data.trainee_end_date or None) if is_trainee else None
    if hire and trainee_end and trainee_end < hire:
        raise ValueError("見習結束日不可早於到職日")
    employee = Employee(
        name=data.name,
        nickname=data.nickname or None,
        tag=tag,
        resign_date=resign,
        hire_date=hire,
        sort_order=sort_order,
        role=role,
        available_shifts=_to_json(shifts),
        preferred_shift=pref,
        scheduling_mode=mode,
        weekly_work_days_min=w_min,
        weekly_work_days_max=w_max,
        weekday_shifts=_to_weekday_shifts_json(ws),
        is_trainee=1 if is_trainee else 0,
        trainee_end_date=trainee_end,
    )
    db.add(employee)
    db.commit()
    db.refresh(employee)
    return employee


def update_employee(db: Session, employee: Employee, data: EmployeeUpdate) -> Employee:
    payload = data.model_dump(exclude_unset=True)

    legacy_trainee_role = payload.get("role") == TRAINEE_ROLE
    if "role" in payload:
        employee.role = "general" if legacy_trainee_role else payload["role"]

    defaults = ROLE_DEFAULTS.get(employee.role, ROLE_DEFAULTS["general"])

    if "available_shifts" in payload:
        shifts = payload["available_shifts"]
    elif "role" in payload:
        shifts = defaults["available_shifts"]
    else:
        shifts = _from_json(employee.available_shifts)

    if "preferred_shift" in payload:
        pref = payload["preferred_shift"]
    elif "role" in payload:
        pref = defaults["preferred_shift"]
    else:
        pref = employee.preferred_shift

    if "scheduling_mode" in payload:
        mode = payload["scheduling_mode"]
    elif "role" in payload:
        mode = defaults["scheduling_mode"]
    else:
        mode = employee.scheduling_mode

    w_min = (
        payload["weekly_work_days_min"]
        if "weekly_work_days_min" in payload
        else employee.weekly_work_days_min
    )
    w_max = (
        payload["weekly_work_days_max"]
        if "weekly_work_days_max" in payload
        else employee.weekly_work_days_max
    )
    ws = (
        payload["weekday_shifts"]
        if "weekday_shifts" in payload
        else _from_weekday_shifts_json(employee.weekday_shifts)
    )

    shifts, pref, w_min, w_max, ws = _validate_and_sync_pt(
        employee.role,
        shifts,
        pref,
        w_min,
        w_max,
        ws,
        pref_explicit="preferred_shift" in payload,
    )

    if pref is not None and pref not in shifts:
        raise ValueError(f"preferred_shift '{pref}' not in available_shifts")

    validate_role_shifts(employee.role, shifts, mode)

    if "name" in payload:
        employee.name = payload["name"]
    if "nickname" in payload:
        employee.nickname = payload["nickname"] or None
    if "tag" in payload:
        employee.tag = payload["tag"] or None

    if legacy_trainee_role:
        next_is_trainee = False if payload.get("is_trainee") is False else True
    elif "is_trainee" in payload:
        next_is_trainee = bool(payload["is_trainee"])
    else:
        next_is_trainee = bool(employee.is_trainee)
    if employee.role == HOUSEKEEPING_ROLE or employee.tag:
        next_is_trainee = False
    employee.is_trainee = 1 if next_is_trainee else 0
    next_hire = (payload["hire_date"] or None) if "hire_date" in payload else employee.hire_date
    next_resign = (payload["resign_date"] or None) if "resign_date" in payload else employee.resign_date
    if next_hire and next_resign and next_hire > next_resign:
        raise ValueError("離職日不可早於到職日")
    next_trainee_end = (
        (payload["trainee_end_date"] or None)
        if "trainee_end_date" in payload
        else employee.trainee_end_date
    )
    if not next_is_trainee:
        next_trainee_end = None
    if next_hire and next_trainee_end and next_trainee_end < next_hire:
        raise ValueError("見習結束日不可早於到職日")
    employee.trainee_end_date = next_trainee_end

    if "hire_date" in payload:
        employee.hire_date = next_hire
    if "resign_date" in payload:
        employee.resign_date = next_resign
        # 設定/取消離職即代表要保留並管理此員工；若之前是軟刪除狀態則一併復原，
        # 讓歷史班表重新可見。
        if "is_active" not in payload:
            employee.is_active = 1
    if "sort_order" in payload and payload["sort_order"] is not None:
        employee.sort_order = payload["sort_order"]
    if "is_active" in payload:
        employee.is_active = payload["is_active"]

    employee.available_shifts = _to_json(shifts)
    employee.preferred_shift = pref
    employee.scheduling_mode = mode
    employee.weekly_work_days_min = w_min
    employee.weekly_work_days_max = w_max
    employee.weekday_shifts = _to_weekday_shifts_json(ws)
    employee.updated_at = now_iso()
    db.commit()
    db.refresh(employee)
    return employee


def reorder_employees(db: Session, employee_ids: list[int]) -> list[Employee]:
    for idx, eid in enumerate(employee_ids):
        emp = db.get(Employee, eid)
        if emp:
            emp.sort_order = idx + 1
            emp.updated_at = now_iso()
    db.commit()
    return list_employees(db)


def soft_delete_employee(db: Session, employee: Employee) -> Employee:
    employee.is_active = 0
    employee.updated_at = now_iso()
    db.commit()
    db.refresh(employee)
    return employee


def has_history(db: Session, employee_id: int) -> bool:
    """是否有任何班表/休假/跨月/大夜規則等歷史資料。"""
    checks = [
        select(ScheduleEntry.id).where(ScheduleEntry.employee_id == employee_id).limit(1),
        select(DesignatedOffDay.id).where(DesignatedOffDay.employee_id == employee_id).limit(1),
        select(SpecialLeave.id).where(SpecialLeave.employee_id == employee_id).limit(1),
        select(PreviousMonthLink.id).where(PreviousMonthLink.employee_id == employee_id).limit(1),
        select(NightRuleOverride.id).where(NightRuleOverride.employee_id == employee_id).limit(1),
        select(DBackupRequest.id).where(DBackupRequest.assigned_employee_id == employee_id).limit(1),
        select(AnnualLeaveAdjustment.id).where(AnnualLeaveAdjustment.employee_id == employee_id).limit(1),
        select(AnnualLeaveManualEntry.id).where(AnnualLeaveManualEntry.employee_id == employee_id).limit(1),
    ]
    return any(db.scalars(stmt).first() is not None for stmt in checks)


def hard_delete_employee(db: Session, employee: Employee) -> None:
    """真正刪除員工。僅限沒有任何歷史資料者，避免砍掉歷史班表。"""
    if has_history(db, employee.id):
        raise ValueError("此員工已有班表/休假等歷史資料，請改用「設離職」保留歷史")
    db.delete(employee)
    db.commit()


def to_out(employee: Employee) -> dict:
    return {
        "id": employee.id,
        "name": employee.name,
        "nickname": employee.nickname,
        "tag": employee.tag,
        "resign_date": employee.resign_date,
        "hire_date": employee.hire_date,
        "sort_order": employee.sort_order,
        "role": employee.role,
        "available_shifts": _from_json(employee.available_shifts),
        "preferred_shift": employee.preferred_shift,
        "scheduling_mode": employee.scheduling_mode,
        "weekly_work_days_min": employee.weekly_work_days_min,
        "weekly_work_days_max": employee.weekly_work_days_max,
        "weekday_shifts": _from_weekday_shifts_json(employee.weekday_shifts),
        "is_trainee": bool(employee.is_trainee),
        "trainee_end_date": employee.trainee_end_date,
        "is_active": employee.is_active,
        "created_at": employee.created_at,
        "updated_at": employee.updated_at,
    }
