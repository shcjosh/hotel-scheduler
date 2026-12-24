import calendar
import json

from sqlalchemy.orm import Session

from app.database.models import Setting, now_iso

# 內建主會日期（(year, month) -> [day, ...]）
DEFAULT_MAIN_MEETINGS: dict[tuple[int, int], list[int]] = {
    (2027, 1): [6],
    (2027, 2): [3],
    (2027, 3): [3],
    (2027, 4): [7],
    (2027, 5): [5],
    (2027, 6): [3],
    (2027, 7): [7],
    (2027, 8): [4],
    (2027, 9): [7],
    (2027, 10): [5],
    (2027, 11): [3],
    (2027, 12): [7],
}


def _setting_key(year: int, month: int) -> str:
    return f"main_meetings:{year}:{month}"


def get_default_month_meetings(year: int, month: int) -> list[int]:
    """回傳指定年月的預設主會日期（排序後 1-based 日期陣列）。"""
    if not (1 <= month <= 12):
        raise ValueError(f"無效月份：{month}")
    num_days = calendar.monthrange(year, month)[1]
    return sorted({d for d in DEFAULT_MAIN_MEETINGS.get((year, month), []) if 1 <= d <= num_days})


def _parse_stored_meetings(raw_value: str, num_days: int) -> list[int]:
    try:
        parsed = json.loads(raw_value)
    except (ValueError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []
    out: set[int] = set()
    for item in parsed:
        if isinstance(item, bool):
            continue
        try:
            d = int(item)
        except (ValueError, TypeError):
            continue
        if 1 <= d <= num_days:
            out.add(d)
    return sorted(out)


def get_month_meetings(db: Session, year: int, month: int) -> list[int]:
    """回傳指定年月生效中的主會日期。

    若資料庫未建立自訂覆寫紀錄（Setting row 不存在），回傳內建預設主會日期；
    若已有紀錄（即使為空陣列 "[]"），則尊重使用者設定不回退預設值。
    """
    if not (1 <= month <= 12):
        raise ValueError(f"無效月份：{month}")
    rec = db.get(Setting, _setting_key(year, month))
    if rec is None:
        return get_default_month_meetings(year, month)
    num_days = calendar.monthrange(year, month)[1]
    return _parse_stored_meetings(rec.value, num_days)


def get_month_meetings_info(db: Session, year: int, month: int) -> dict:
    if not (1 <= month <= 12):
        raise ValueError(f"無效月份：{month}")
    rec = db.get(Setting, _setting_key(year, month))
    defaults = get_default_month_meetings(year, month)
    num_days = calendar.monthrange(year, month)[1]
    active = _parse_stored_meetings(rec.value, num_days) if rec is not None else defaults
    return {
        "year": year,
        "month": month,
        "days": active,
        "default_days": defaults,
        "is_custom": rec is not None,
    }


def save_month_meetings(
    db: Session, year: int, month: int, days: list[int]
) -> dict:
    if not (1 <= month <= 12):
        raise ValueError(f"無效月份：{month}")
    num_days = calendar.monthrange(year, month)[1]
    cleaned: set[int] = set()
    for raw in days:
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ValueError(f"無效日期：{raw}")
        if not (1 <= raw <= num_days):
            raise ValueError(f"日期超出該月範圍（1~{num_days}）：{raw}")
        cleaned.add(raw)

    serialized = json.dumps(sorted(cleaned))
    key = _setting_key(year, month)
    rec = db.get(Setting, key)
    if rec is None:
        db.add(Setting(key=key, value=serialized))
    else:
        rec.value = serialized
        rec.updated_at = now_iso()
    db.commit()
    return get_month_meetings_info(db, year, month)


def reset_month_meetings(db: Session, year: int, month: int) -> dict:
    if not (1 <= month <= 12):
        raise ValueError(f"無效月份：{month}")
    rec = db.get(Setting, _setting_key(year, month))
    if rec is not None:
        db.delete(rec)
        db.commit()
    return get_month_meetings_info(db, year, month)
