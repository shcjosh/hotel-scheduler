import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Role = Literal[
    "general", "night", "cd_backup", "manager", "housekeeping", "trainee", "pt"
]
Shift = Literal["A", "B", "C", "D", "M"]
SchedulingMode = Literal["auto", "manual"]

ROLES = ("general", "night", "cd_backup", "manager", "housekeeping", "trainee", "pt")
SHIFTS = ("A", "B", "C", "D", "M")
VALID_WEEKDAY_KEYS = {"0", "1", "2", "3", "4", "5", "6"}

ROLE_DEFAULTS: dict[str, dict] = {
    "general": {
        "available_shifts": ["A", "B", "C"],
        "preferred_shift": None,
        "scheduling_mode": "auto",
    },
    "night": {
        "available_shifts": ["D"],
        "preferred_shift": "D",
        "scheduling_mode": "manual",
    },
    "cd_backup": {
        "available_shifts": ["C", "D"],
        "preferred_shift": "C",
        "scheduling_mode": "auto",
    },
    "manager": {
        "available_shifts": ["M", "A", "B", "C", "D"],
        "preferred_shift": "M",
        "scheduling_mode": "auto",
    },
    # 房務：只上 A（09:00-18:00，含 1 小時用餐），完全手動、不進求解器，
    # 與櫃台班表互不干涉（見 SPEC.md §3）。
    "housekeeping": {
        "available_shifts": ["A"],
        "preferred_shift": "A",
        "scheduling_mode": "manual",
    },
    # 見習生：日班櫃台 A/B/C，但無法單獨卡班，需有非見習人員同行（H15）。
    # 全職排班，休假規則與一般櫃台相同；預設自動排班，仍可手動改格。
    "trainee": {
        "available_shifts": ["A", "B", "C"],
        "preferred_shift": None,
        "scheduling_mode": "auto",
    },
    # PT（兼職）：支援自動與手動；不可排 D、不可帶見習、可設定每週天數與星期可上班次。
    "pt": {
        "available_shifts": ["A", "B", "C"],
        "preferred_shift": None,
        "scheduling_mode": "auto",
    },
}


def _validate_available_shifts(v: list[str] | None) -> list[str] | None:
    if v is None:
        return v
    if len(v) == 0:
        raise ValueError("available_shifts must not be empty")
    if len(set(v)) != len(v):
        raise ValueError("available_shifts must not contain duplicates")
    return v


def _validate_weekday_shifts(
    v: dict[str, list[str]] | None,
) -> dict[str, list[str]] | None:
    if v is None:
        return v
    for k, shifts in v.items():
        if k not in VALID_WEEKDAY_KEYS:
            raise ValueError(f"weekday_shifts key '{k}' must be '0'..'6'")
        if len(set(shifts)) != len(shifts):
            raise ValueError(f"weekday_shifts['{k}'] must not contain duplicates")
    return v


def _validate_resign_date(v: str | None) -> str | None:
    if v is None or v == "":
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        raise ValueError("resign_date 格式須為 YYYY-MM-DD")
    return v


def _validate_hire_date(v: str | None) -> str | None:
    if v is None or v == "":
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        raise ValueError("hire_date 格式須為 YYYY-MM-DD")
    return v


def _validate_trainee_end_date(v: str | None) -> str | None:
    if v is None or v == "":
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        raise ValueError("trainee_end_date 格式須為 YYYY-MM-DD")
    try:
        date.fromisoformat(v)
    except ValueError as exc:
        raise ValueError("trainee_end_date 格式須為 YYYY-MM-DD") from exc
    return v


class EmployeeCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    nickname: str | None = Field(default=None, max_length=255)
    tag: str | None = Field(default=None, max_length=50)
    resign_date: str | None = None
    hire_date: str | None = None
    sort_order: int | None = Field(default=None)
    role: Role
    available_shifts: list[Shift] | None = None
    preferred_shift: Shift | None = None
    scheduling_mode: SchedulingMode | None = None
    weekly_work_days_min: int | None = Field(default=None, ge=0, le=7)
    weekly_work_days_max: int | None = Field(default=None, ge=0, le=7)
    weekday_shifts: dict[str, list[Shift]] | None = None
    is_trainee: bool = False
    trainee_end_date: str | None = None

    _validate_available_shifts = field_validator("available_shifts")(
        _validate_available_shifts
    )
    _validate_weekday_shifts = field_validator("weekday_shifts")(
        _validate_weekday_shifts
    )
    _validate_resign_date = field_validator("resign_date")(_validate_resign_date)
    _validate_hire_date = field_validator("hire_date")(_validate_hire_date)
    _validate_trainee_end_date = field_validator("trainee_end_date")(
        _validate_trainee_end_date
    )


class EmployeeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    nickname: str | None = Field(default=None, max_length=255)
    tag: str | None = Field(default=None, max_length=50)
    resign_date: str | None = None
    hire_date: str | None = None
    sort_order: int | None = None
    role: Role | None = None
    available_shifts: list[Shift] | None = None
    preferred_shift: Shift | None = None
    scheduling_mode: SchedulingMode | None = None
    weekly_work_days_min: int | None = Field(default=None, ge=0, le=7)
    weekly_work_days_max: int | None = Field(default=None, ge=0, le=7)
    weekday_shifts: dict[str, list[Shift]] | None = None
    is_trainee: bool | None = None
    trainee_end_date: str | None = None
    is_active: int | None = Field(default=None, ge=0, le=1)

    _validate_available_shifts = field_validator("available_shifts")(
        _validate_available_shifts
    )
    _validate_weekday_shifts = field_validator("weekday_shifts")(
        _validate_weekday_shifts
    )
    _validate_resign_date = field_validator("resign_date")(_validate_resign_date)
    _validate_hire_date = field_validator("hire_date")(_validate_hire_date)
    _validate_trainee_end_date = field_validator("trainee_end_date")(
        _validate_trainee_end_date
    )


class EmployeeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    nickname: str | None
    tag: str | None
    resign_date: str | None = None
    hire_date: str | None = None
    sort_order: int
    role: str
    available_shifts: list[str]
    preferred_shift: str | None
    scheduling_mode: str
    weekly_work_days_min: int | None = None
    weekly_work_days_max: int | None = None
    weekday_shifts: dict[str, list[str]] | None = None
    is_trainee: bool = False
    trainee_end_date: str | None = None
    is_active: int
    created_at: str
    updated_at: str
