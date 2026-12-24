import calendar
import json

from sqlalchemy.orm import Session

from app.database.models import Setting, now_iso

# 固定國曆國定假日：(month, day) -> 名稱
FIXED_SOLAR_HOLIDAYS: dict[tuple[int, int], str] = {
    (1, 1): "元旦",
    (2, 28): "和平紀念日",
    (4, 4): "兒童節",
    (5, 1): "勞動節",
    (10, 10): "國慶日",
}

# 2025 年 5 月修法《紀念日及節日實施條例》新增之固定國曆假日
FIXED_SOLAR_HOLIDAYS_FROM_2025: dict[tuple[int, int], str] = {
    (9, 28): "教師節",
    (10, 25): "光復節",
    (12, 25): "行憲紀念日",
}

# 2025–2030 農曆／節氣國定假日（含小年夜、除夕、春節初一～三、清明、端午、中秋）
TW_LUNAR_HOLIDAYS: dict[int, list[tuple[int, int, str]]] = {
    2025: [
        (1, 27, "小年夜"),
        (1, 28, "除夕"),
        (1, 29, "春節初一"),
        (1, 30, "春節初二"),
        (1, 31, "春節初三"),
        (4, 4, "清明節"),
        (5, 31, "端午節"),
        (10, 6, "中秋節"),
    ],
    2026: [
        (2, 15, "小年夜"),
        (2, 16, "除夕"),
        (2, 17, "春節初一"),
        (2, 18, "春節初二"),
        (2, 19, "春節初三"),
        (4, 5, "清明節"),
        (6, 19, "端午節"),
        (9, 25, "中秋節"),
    ],
    2027: [
        (2, 4, "小年夜"),
        (2, 5, "除夕"),
        (2, 6, "春節初一"),
        (2, 7, "春節初二"),
        (2, 8, "春節初三"),
        (4, 5, "清明節"),
        (6, 9, "端午節"),
        (9, 15, "中秋節"),
    ],
    2028: [
        (1, 24, "小年夜"),
        (1, 25, "除夕"),
        (1, 26, "春節初一"),
        (1, 27, "春節初二"),
        (1, 28, "春節初三"),
        (4, 4, "清明節"),
        (5, 28, "端午節"),
        (10, 3, "中秋節"),
    ],
    2029: [
        (2, 11, "小年夜"),
        (2, 12, "除夕"),
        (2, 13, "春節初一"),
        (2, 14, "春節初二"),
        (2, 15, "春節初三"),
        (4, 4, "清明節"),
        (6, 16, "端午節"),
        (9, 22, "中秋節"),
    ],
    2030: [
        (2, 1, "小年夜"),
        (2, 2, "除夕"),
        (2, 3, "春節初一"),
        (2, 4, "春節初二"),
        (2, 5, "春節初三"),
        (4, 5, "清明節"),
        (6, 5, "端午節"),
        (9, 12, "中秋節"),
    ],
}


def _setting_key(year: int, month: int) -> str:
    return f"national_holidays:{year}:{month}"


def _append_label(target: dict[int, str], day: int, label: str) -> None:
    if day in target:
        existing_parts = target[day].split("／")
        if label not in existing_parts:
            target[day] = f"{target[day]}／{label}"
    else:
        target[day] = label


def get_default_month_holidays(year: int, month: int) -> dict[int, str]:
    """回傳指定年月的台灣預設國定假日（{day: 名稱}，依日期排序）。"""
    if not (1 <= month <= 12):
        raise ValueError(f"無效月份：{month}")
    num_days = calendar.monthrange(year, month)[1]
    result: dict[int, str] = {}

    for (m, d), label in FIXED_SOLAR_HOLIDAYS.items():
        if m == month and 1 <= d <= num_days:
            _append_label(result, d, label)
    if year >= 2025:
        for (m, d), label in FIXED_SOLAR_HOLIDAYS_FROM_2025.items():
            if m == month and 1 <= d <= num_days:
                _append_label(result, d, label)
    for m, d, label in TW_LUNAR_HOLIDAYS.get(year, []):
        if m == month and 1 <= d <= num_days:
            _append_label(result, d, label)

    return dict(sorted(result.items()))


def _parse_stored_holidays(raw_value: str, num_days: int) -> dict[int, str]:
    try:
        parsed = json.loads(raw_value)
    except (ValueError, TypeError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    out: dict[int, str] = {}
    for k, v in parsed.items():
        try:
            d = int(str(k).strip())
        except ValueError:
            continue
        if 1 <= d <= num_days:
            label = str(v).strip() if v is not None else ""
            out[d] = label or "國定假日"
    return dict(sorted(out.items()))


def get_month_holidays(db: Session, year: int, month: int) -> dict[int, str]:
    """回傳指定年月生效中的國定假日。

    若資料庫未建立自訂覆寫紀錄（Setting row 不存在），回傳台灣預設國定假日；
    若已有紀錄（即使為空字典 "{}"），則尊重使用者設定不回退預設值。
    """
    if not (1 <= month <= 12):
        raise ValueError(f"無效月份：{month}")
    rec = db.get(Setting, _setting_key(year, month))
    if rec is None:
        return get_default_month_holidays(year, month)
    num_days = calendar.monthrange(year, month)[1]
    return _parse_stored_holidays(rec.value, num_days)


def get_month_holidays_info(db: Session, year: int, month: int) -> dict:
    if not (1 <= month <= 12):
        raise ValueError(f"無效月份：{month}")
    rec = db.get(Setting, _setting_key(year, month))
    defaults = get_default_month_holidays(year, month)
    num_days = calendar.monthrange(year, month)[1]
    active = _parse_stored_holidays(rec.value, num_days) if rec is not None else defaults
    return {
        "year": year,
        "month": month,
        "holidays": {str(d): name for d, name in sorted(active.items())},
        "default_holidays": {str(d): name for d, name in sorted(defaults.items())},
        "is_custom": rec is not None,
        "has_lunar_defaults": year in TW_LUNAR_HOLIDAYS,
    }


def save_month_holidays(
    db: Session, year: int, month: int, holidays: dict[int | str, str]
) -> dict:
    if not (1 <= month <= 12):
        raise ValueError(f"無效月份：{month}")
    num_days = calendar.monthrange(year, month)[1]
    cleaned: dict[int, str] = {}
    for k, v in holidays.items():
        try:
            d = int(str(k).strip())
        except ValueError:
            raise ValueError(f"無效日期：{k}")
        if not (1 <= d <= num_days):
            raise ValueError(f"日期超出該月範圍（1~{num_days}）：{d}")
        label = str(v).strip() if v is not None else ""
        cleaned[d] = label or "國定假日"

    serialized = json.dumps(
        {str(d): name for d, name in sorted(cleaned.items())},
        ensure_ascii=False,
    )
    key = _setting_key(year, month)
    rec = db.get(Setting, key)
    if rec is None:
        db.add(Setting(key=key, value=serialized))
    else:
        rec.value = serialized
        rec.updated_at = now_iso()
    db.commit()
    return get_month_holidays_info(db, year, month)


def reset_month_holidays(db: Session, year: int, month: int) -> dict:
    if not (1 <= month <= 12):
        raise ValueError(f"無效月份：{month}")
    rec = db.get(Setting, _setting_key(year, month))
    if rec is not None:
        db.delete(rec)
        db.commit()
    return get_month_holidays_info(db, year, month)
