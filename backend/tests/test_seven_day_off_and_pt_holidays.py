"""H17 七休一（硬性）與台灣國定假日 + S12 PT 避開國定假日（軟性）完整測試。

涵蓋：
1. H17 求解：月內請假（特休／事假／病假／公假／自訂假別）不可替代 OFF
2. H17 衝突：連續 7 天請假導致求解 INFEASIBLE + diagnostics 回報 seven_day_off_conflict
3. H17 跨月：PreviousMonthLink 6 天無 OFF（含 SPECIAL）強制本月 1 日為 OFF
4. H17 跨月衝突：上月 6 天無 OFF + 本月 1 日固定請假 → INFEASIBLE + diagnostics + cross_month_preview
5. H17 跨月缺資料（day_6_shift=None）：略過 start=-6，強制第 1 或第 2 日休 OFF
6. H17 適用自動 PT、豁免手動模式與月中到離職員工
7. validator.validate 檢查 A,A,A,SPECIAL,A,A,A 報 H17（不報 H4），及跨月 H17
8. schedule_service.validate_cell 檢查月內與跨月（含 day_6_shift）H17 違規
9. holiday_service 2026 預設 16 天、2028/4/4 合併「兒童節／清明節」、自訂空清單不回退預設、還原預設、無效日期阻擋
10. API route（GET/PUT/DELETE /holidays/{y}/{m}）基本契約與 400 錯誤處理
11. S12 優先於店長卡班（6/19 端午節，店長無上限時代班，PT 不上且 s12_pt_holiday_count==0）
12. S12 軟性退讓（manager_backup_cap=0 時仍求解成功，PT 上 6/19，s12_pt_holiday_count==1 且 validate_soft 報 S12）
13. S12 同週選班避開國定假日（PT w_min=1, w_max=1 可選 6/18 或 6/19 → 選 6/18）
14. 自訂國定假日覆寫會改變 S12 避開日期（清空 6/19、改設 6/10）
15. validate_cell 對 PT 排在國定假日回傳 S12 軟性警告；非假日或非 PT 不警告
"""

import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(tmp, "test.db")
os.environ["DATA_DIR"] = tmp
os.environ["SCHEDULER_DISABLE_LIFECYCLE"] = "1"

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi import HTTPException
from sqlalchemy import delete

from app.api.routes import holidays as holidays_route
from app.api.routes import meetings as meetings_route
from app.database.connection import SessionLocal, init_db
from app.database.models import (
    DBackupRequest,
    DesignatedOffDay,
    Employee,
    PreviousMonthLink,
    ScheduleEntry,
    Setting,
    SpecialLeave,
)
from app.scheduler import data_loader, diagnostics, engine, validator
from app.schemas.employee import EmployeeCreate
from app.schemas.holidays import MonthHolidaysUpdateRequest
from app.schemas.meetings import MonthMeetingsUpdateRequest
from app.services import (
    cross_month_service,
    employee_service,
    holiday_service,
    leave_type_service,
    meeting_service,
    schedule_service,
    settings_service,
)

init_db()
db = SessionLocal()

fails: list[str] = []


def check(cond: bool, label: str):
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        fails.append(label)


def reset_all():
    for tbl in (
        ScheduleEntry,
        DesignatedOffDay,
        SpecialLeave,
        PreviousMonthLink,
        DBackupRequest,
        Setting,
        Employee,
    ):
        db.execute(delete(tbl))
    db.commit()


def add_general(name: str, shifts=None, pref=None, mode="auto", hire_date=None):
    return employee_service.create_employee(
        db,
        EmployeeCreate(
            name=name,
            role="general",
            available_shifts=shifts or ["A", "B", "C"],
            preferred_shift=pref,
            scheduling_mode=mode,
            hire_date=hire_date,
        ),
    )


def add_manager(name: str, shifts=None, pref="M", mode="auto"):
    return employee_service.create_employee(
        db,
        EmployeeCreate(
            name=name,
            role="manager",
            available_shifts=shifts or ["M", "A", "B", "C"],
            preferred_shift=pref,
            scheduling_mode=mode,
        ),
    )


def add_pt(name: str, *, mode="auto", w_min=None, w_max=None, weekday_shifts=None):
    return employee_service.create_employee(
        db,
        EmployeeCreate(
            name=name,
            role="pt",
            scheduling_mode=mode,
            weekly_work_days_min=w_min,
            weekly_work_days_max=w_max,
            weekday_shifts=weekday_shifts,
        ),
    )


# --- 1. H17 月內請假不可替代 OFF + 求解器通過 ---
print("1. H17 月內請假不可替代 OFF")
public_lt = leave_type_service.create_leave_type(db, "公假", "#bbdefb", "#0d47a1")
emps = [add_general(f"正職{i+1}") for i in range(5)]
# 正職1 在 6/10 特休、6/11 公假、6/12 病假
db.add_all([
    SpecialLeave(employee_id=emps[0].id, year=2026, month=6, day=10, leave_type="SPECIAL"),
    SpecialLeave(employee_id=emps[0].id, year=2026, month=6, day=11, leave_type=public_lt.code),
    SpecialLeave(employee_id=emps[0].id, year=2026, month=6, day=12, leave_type="SICK"),
])
db.commit()

data = data_loader.load(db, 2026, 6)
res = engine.solve(data, max_time=15.0)
check(res.success, "含特休／公假／病假求解 2026-06 成功")
if res.success and res.schedule:
    sched_by_id = {e.id: res.schedule[e.name] for e in data.employees}
    all_v = validator.validate(data, sched_by_id)
    h4_v = [v for v in all_v if v["rule"] == "H4"]
    h17_v = [v for v in all_v if v["rule"] == "H17"]
    check(len(h4_v) == 0, f"H4 0 違規（實際 {h4_v}）")
    check(len(h17_v) == 0, f"H17 0 違規（實際 {h17_v}）")
    emp0_row = res.schedule["正職1"]
    check(
        all(any(emp0_row[d + k] == "OFF" for k in range(7)) for d in range(data.num_days - 6)),
        "正職1 任意連續 7 天至少有 1 天 OFF",
    )
reset_all()


# --- 2. H17 月內連續 7 天請假衝突 ---
print("2. H17 連續 7 天請假衝突 & 診斷")
emps = [add_general(f"正職{i+1}") for i in range(5)]
# 2026-06: 6/4(四)~6/10(三) 跨兩週，避免只觸發整週 weekly_off_shortage
for day in range(4, 11):
    db.add(SpecialLeave(employee_id=emps[0].id, year=2026, month=6, day=day, leave_type="SPECIAL"))
db.commit()

data = data_loader.load(db, 2026, 6)
res = engine.solve(data, max_time=15.0)
check(not res.success and res.status == "INFEASIBLE", f"連續 7 天請假求解應 INFEASIBLE（實際 {res.status}）")
diag = diagnostics.diagnose_detailed(data)
check(
    any(c["type"] == "seven_day_off_conflict" for c in diag["likely_causes"]),
    f"診斷包含 seven_day_off_conflict（實際 {[c['type'] for c in diag['likely_causes']]}）",
)
reset_all()


# --- 3. H17 跨月：6 天非 OFF 含 SPECIAL 強制第 1 日 OFF ---
print("3. H17 跨月視窗強制本月 1 日休 OFF")
emps = [add_general(f"正職{i+1}") for i in range(5)]
# day_6..day_1 = ["A","B","SPECIAL","A","B","C"]：H4 視窗不會擋 6/1 休，但 H17 強制 6/1 必為 OFF
db.add(
    PreviousMonthLink(
        employee_id=emps[0].id,
        year=2026,
        month=6,
        day_6_shift="A",
        day_5_shift="B",
        day_4_shift="SPECIAL",
        day_3_shift="A",
        day_2_shift="B",
        day_1_shift="C",
        source="manual",
    )
)
db.commit()

data = data_loader.load(db, 2026, 6)
res = engine.solve(data, max_time=15.0)
check(res.success, "跨月 6 天非 OFF（含 SPECIAL）求解成功")
if res.success and res.schedule:
    check(
        res.schedule["正職1"][0] == "OFF",
        f"H17 強制正職1 本月 1 日為 OFF（實際 {res.schedule['正職1'][0]}）",
    )

# --- 4. H17 跨月衝突 + cross_month_preview ---
print("4. H17 跨月衝突 & cross_month_preview")
db.add(SpecialLeave(employee_id=emps[0].id, year=2026, month=6, day=1, leave_type="SPECIAL"))
db.commit()
data_bad = data_loader.load(db, 2026, 6)
res_bad = engine.solve(data_bad, max_time=15.0)
check(not res_bad.success and res_bad.status == "INFEASIBLE", "上月 6 天無 OFF + 本月 1 日請假應 INFEASIBLE")
diag_bad = diagnostics.diagnose_detailed(data_bad)
check(
    any(c["type"] == "seven_day_off_conflict" for c in diag_bad["likely_causes"]),
    "跨月 H17 衝突診斷回報 seven_day_off_conflict",
)
preview_unfilled = cross_month_service.get_cross_month_preview(db, 2026, 6)
check(
    any(v["rule"] == "H17" and v["employee_id"] == emps[0].id for v in preview_unfilled["violations"]),
    "cross_month_preview（本月 1 日未填）提示 H17",
)
db.add(ScheduleEntry(employee_id=emps[0].id, year=2026, month=6, day=1, shift="SPECIAL", source="manual"))
db.commit()
preview_filled = cross_month_service.get_cross_month_preview(db, 2026, 6)
check(
    any(v["rule"] == "H17" and v["employee_id"] == emps[0].id for v in preview_filled["violations"]),
    "cross_month_preview（本月 1 日已排 SPECIAL）回報 H17 違規",
)
reset_all()


# --- 5. H17 跨月缺 day_6_shift ---
print("5. H17 跨月缺少 day_6_shift 容錯")
emps = [add_general(f"正職{i+1}") for i in range(5)]
db.add(
    PreviousMonthLink(
        employee_id=emps[0].id,
        year=2026,
        month=6,
        day_6_shift=None,
        day_5_shift="A",
        day_4_shift="B",
        day_3_shift="SPECIAL",
        day_2_shift="A",
        day_1_shift="B",
        source="manual",
    )
)
db.commit()
data = data_loader.load(db, 2026, 6)
res = engine.solve(data, max_time=15.0)
check(res.success, "缺少 day_6_shift 時求解成功（略過 start=-6）")
if res.success and res.schedule:
    check(
        res.schedule["正職1"][0] == "OFF" or res.schedule["正職1"][1] == "OFF",
        f"start=-5 仍強制 6/1 或 6/2 至少 1 天 OFF（實際 {res.schedule['正職1'][:2]}）",
    )
reset_all()


# --- 6. H17 適用自動 PT、豁免手動與月中到離職 ---
print("6. H17 對象範圍（自動 PT 適用，手動／月中到離職豁免）")
emps = [add_general(f"正職{i+1}") for i in range(4)]
pt_auto = add_pt(
    "PT自動",
    w_min=0,
    w_max=4,
    weekday_shifts={str(wd): ["A", "C"] for wd in range(7)},
)
manual_emp = add_general("手動人員", mode="manual")
mid_emp = add_general("月中到職", hire_date="2026-06-15")
db.commit()

data = data_loader.load(db, 2026, 6)
sched = {e.id: ["OFF"] * data.num_days for e in data.employees}
# 自動 PT 排 7 天 A/A/A/SPECIAL/A/A/A -> 應報 H17
for d in range(7):
    sched[pt_auto.id][d] = "SPECIAL" if d == 3 else "A"
# 手動人員排 7 天 A -> 豁免 H17
for d in range(7):
    sched[manual_emp.id][d] = "A"
# 月中到職從 6/15 起連排 7 天 A -> 豁免 H17
for d in range(14, 21):
    sched[mid_emp.id][d] = "A"

viols = validator.validate(data, sched)
check(
    any(v["rule"] == "H17" and v["employee_id"] == pt_auto.id for v in viols),
    "自動 PT 連續 7 天無 OFF 報 H17",
)
check(
    not any(v["rule"] == "H17" and v["employee_id"] == manual_emp.id for v in viols),
    "手動模式員工豁免 H17",
)
check(
    not any(v["rule"] == "H17" and v["employee_id"] == mid_emp.id for v in viols),
    "月中到職員工豁免 H17",
)
# PT 沒排班的空白日視為 OFF，不觸發 H17
sched[pt_auto.id] = ["A", "A", "A", "OFF", "A", "A", "A"] + ["OFF"] * (data.num_days - 7)
viols_ok = validator.validate(data, sched)
check(
    not any(v["rule"] == "H17" and v["employee_id"] == pt_auto.id for v in viols_ok),
    "自動 PT 含 OFF 中斷時不報 H17",
)
reset_all()


# --- 7. validator 區分 H4 vs H17 ---
print("7. validator 區分 H4 與 H17（月內與跨月）")
emp = add_general("檢驗員")
data = data_loader.load(db, 2026, 6)
row = ["A", "A", "A", "SPECIAL", "A", "A", "A"] + ["OFF"] * (data.num_days - 7)
viols = validator.validate(data, {emp.id: row})
check(not any(v["rule"] == "H4" for v in viols), "A,A,A,SPECIAL,A,A,A 不觸發 H4")
check(any(v["rule"] == "H17" for v in viols), "A,A,A,SPECIAL,A,A,A 觸發 H17")

db.add(
    PreviousMonthLink(
        employee_id=emp.id,
        year=2026,
        month=6,
        day_6_shift="A",
        day_5_shift="A",
        day_4_shift="SPECIAL",
        day_3_shift="A",
        day_2_shift="A",
        day_1_shift="A",
        source="manual",
    )
)
db.commit()
data_cm = data_loader.load(db, 2026, 6)
row_cm = ["A"] + ["OFF"] * (data_cm.num_days - 1)
viols_cm = validator.validate(data_cm, {emp.id: row_cm})
check(any(v["rule"] == "H17" and v["day"] == 1 for v in viols_cm), "跨月 6 天無 OFF + 本月 1 日上班觸發 H17")
reset_all()


# --- 8. validate_cell 檢查月內與跨月 H17 ---
print("8. schedule_service.validate_cell 月內與跨月 H17")
emp = add_general("單格員")
for d in (1, 2, 3, 5, 6):
    db.add(ScheduleEntry(employee_id=emp.id, year=2026, month=6, day=d, shift="A", source="manual"))
db.add(ScheduleEntry(employee_id=emp.id, year=2026, month=6, day=4, shift="SPECIAL", source="manual"))
db.commit()
vc_in = schedule_service.validate_cell(db, emp.id, 2026, 6, 7, "A")
check(any(v["rule"] == "H17" for v in vc_in["violations"]), "validate_cell 月內第 7 天排 A 報 H17")
check(not any(v["rule"] == "H4" for v in vc_in["violations"]), "validate_cell 月內 A,A,A,SPECIAL,A,A,A 不報 H4")

db.execute(delete(ScheduleEntry))
db.add(
    PreviousMonthLink(
        employee_id=emp.id,
        year=2026,
        month=6,
        day_6_shift="A",
        day_5_shift="A",
        day_4_shift="SPECIAL",
        day_3_shift="A",
        day_2_shift="A",
        day_1_shift="A",
        source="manual",
    )
)
db.commit()
vc_cm = schedule_service.validate_cell(db, emp.id, 2026, 6, 1, "A")
check(any(v["rule"] == "H17" for v in vc_cm["violations"]), "validate_cell 跨月含 day_6_shift 報 H17")
reset_all()


# --- 9 & 10. holiday_service 與 API route ---
print("9. 台灣國定假日預設、合併、自訂與 API route")
total_2026 = sum(len(holiday_service.get_default_month_holidays(2026, m)) for m in range(1, 13))
check(total_2026 == 16, f"2026 年台灣預設國定假日共 16 天（實際 {total_2026}）")
feb_2026 = holiday_service.get_default_month_holidays(2026, 2)
jun_2026 = holiday_service.get_default_month_holidays(2026, 6)
sep_2026 = holiday_service.get_default_month_holidays(2026, 9)
oct_2026 = holiday_service.get_default_month_holidays(2026, 10)
dec_2026 = holiday_service.get_default_month_holidays(2026, 12)
check(15 in feb_2026 and feb_2026[15] == "小年夜", "2026/2/15 含小年夜")
check(jun_2026.get(19) == "端午節", "2026/6/19 含端午節")
check(sep_2026.get(25) == "中秋節" and sep_2026.get(28) == "教師節", "2026/9 含中秋節與教師節")
check(oct_2026.get(25) == "光復節", "2026/10/25 含光復節")
check(dec_2026.get(25) == "行憲紀念日", "2026/12/25 含行憲紀念日")

apr_2028 = holiday_service.get_default_month_holidays(2028, 4)
check(apr_2028.get(4) == "兒童節／清明節", f"2028/4/4 合併標籤為 兒童節／清明節（實際 {apr_2028.get(4)}）")

info_default = holidays_route.get_month_holidays(2026, 6, db)
check(not info_default["is_custom"] and info_default["has_lunar_defaults"], "2026/6 預設 is_custom=False, has_lunar_defaults=True")
check(info_default["holidays"] == {"19": "端午節"}, f"2026/6 預設假日為 6/19 端午節（實際 {info_default['holidays']}）")

# 儲存空清單 {}，不可回退預設
info_empty = holidays_route.update_month_holidays(2026, 6, MonthHolidaysUpdateRequest(holidays={}), db)
check(info_empty["is_custom"] and info_empty["holidays"] == {}, "儲存空國定假日清單後維持空清單且 is_custom=True")
check(holiday_service.get_month_holidays(db, 2026, 6) == {}, "get_month_holidays 讀取空覆寫不回退預設")

# 還原預設
info_reset = holidays_route.reset_month_holidays(2026, 6, db)
check(not info_reset["is_custom"] and info_reset["holidays"] == {"19": "端午節"}, "reset 恢復台灣預設")

# 無效日期應丟 ValueError / HTTP 400
bad_raised = False
try:
    holidays_route.update_month_holidays(2026, 6, MonthHolidaysUpdateRequest(holidays={"31": "無效"}), db)
except HTTPException as exc:
    bad_raised = exc.status_code == 400
check(bad_raised, "6 月填入 31 日回傳 400")
reset_all()


# --- 11 & 12. S12 優先於店長卡班 & MCAP=0 時軟性退讓 ---
print("10. S12 優先於店長卡班 & MCAP=0 軟性退讓")
g1 = add_general("正職1", shifts=["A", "C"])
g2 = add_general("正職2", shifts=["A", "C"])
g3 = add_general("正職3", shifts=["A", "C"])
mgr = add_manager("店長")
pt_h = add_pt(
    "PT假日員",
    w_min=0,
    w_max=2,
    weekday_shifts={"0": [], "1": [], "2": [], "3": [], "4": ["A", "C"], "5": [], "6": []},
)
# 6/19（週五，端午節）兩位正職指定休假 -> 剩正職3 一人無法同時覆蓋 A 與 C，必須店長或 PT 補 1 班
db.add(DesignatedOffDay(employee_id=g1.id, year=2026, month=6, day=19))
db.add(DesignatedOffDay(employee_id=g2.id, year=2026, month=6, day=19))
db.commit()

data_s12 = data_loader.load(db, 2026, 6)
res_s12 = engine.solve(data_s12, max_time=15.0)
check(res_s12.success, "端午節二選一（店長無上限）求解成功")
if res_s12.success and res_s12.schedule:
    pt_shift_19 = res_s12.schedule["PT假日員"][18]
    mgr_shift_19 = res_s12.schedule["店長"][18]
    check(pt_shift_19 == "OFF", f"S12 優先避開 PT 上端午節 6/19（實際 {pt_shift_19}）")
    check(mgr_shift_19 in ("A", "C"), f"店長代班覆蓋 6/19（實際 {mgr_shift_19}）")
    check(
        res_s12.soft_constraint_stats is not None
        and res_s12.soft_constraint_stats.get("s12_pt_holiday_count") == 0,
        f"s12_pt_holiday_count == 0（實際 {res_s12.soft_constraint_stats}）",
    )

# 設店長卡班上限為 0 -> 改由 PT 上 6/19，且軟性仍可解並產生 S12 警告
settings_service.set_setting(db, "manager_backup_cap:2026:6", "0")
data_cap = data_loader.load(db, 2026, 6)
res_cap = engine.solve(data_cap, max_time=15.0)
check(res_cap.success, "MCAP=0 時 S12 維持軟性仍可求解成功")
if res_cap.success and res_cap.schedule:
    pt_shift_19_cap = res_cap.schedule["PT假日員"][18]
    check(pt_shift_19_cap in ("A", "C"), f"MCAP=0 時 PT 補上 6/19（實際 {pt_shift_19_cap}）")
    check(
        res_cap.soft_constraint_stats is not None
        and res_cap.soft_constraint_stats.get("s12_pt_holiday_count") == 1,
        f"MCAP=0 時 s12_pt_holiday_count == 1（實際 {res_cap.soft_constraint_stats.get('s12_pt_holiday_count') if res_cap.soft_constraint_stats else None}）",
    )
    sched_by_id = {e.id: res_cap.schedule[e.name] for e in data_cap.employees}
    soft_w = validator.validate_soft(data_cap, sched_by_id)
    check(
        any(w["rule"] == "S12" and w["day"] == 19 and w["employee_id"] == pt_h.id for w in soft_w),
        "validator.validate_soft 對 PT 上端午節報 S12 警告",
    )
reset_all()


# --- 13. 同週選班避開國定假日（w_min=1, w_max=1） ---
print("11. S12 同週選班避開國定假日（6/18 vs 6/19）")
for i in range(4):
    add_general(f"正職{i+1}")
pt_choice = add_pt(
    "PT二選一",
    w_min=1,
    w_max=1,
    weekday_shifts={
        "0": [], "1": [], "2": [],
        "3": ["A"],  # 週四 6/18
        "4": ["A"],  # 週五 6/19（端午節）
        "5": [], "6": [],
    },
)
data_ch = data_loader.load(db, 2026, 6)
res_ch = engine.solve(data_ch, max_time=15.0)
check(res_ch.success, "PT 同週 6/18 vs 6/19 求解成功")
if res_ch.success and res_ch.schedule:
    row_p = res_ch.schedule["PT二選一"]
    check(
        row_p[17] == "A" and row_p[18] == "OFF",
        f"PT 避開國定假日 6/19 改排 6/18（6/18={row_p[17]}, 6/19={row_p[18]}）",
    )
reset_all()


# --- 14. 自訂國定假日改寫 S12 目標日期 ---
print("12. 自訂國定假日覆寫 S12")
for i in range(4):
    add_general(f"正職{i+1}")
pt_ov = add_pt(
    "PT自訂",
    w_min=1,
    w_max=1,
    weekday_shifts={
        "0": [], "1": [],
        "2": ["A"],  # 週三 6/10
        "3": ["A"],  # 週四 6/11
        "4": [], "5": [], "6": [],
    },
)
holiday_service.save_month_holidays(db, 2026, 6, {10: "自訂國定日"})
data_ov = data_loader.load(db, 2026, 6)
check(data_ov.national_holidays == {10: "自訂國定日"}, "data_loader 載入自訂國定假日覆寫 6/19")
res_ov = engine.solve(data_ov, max_time=15.0)
check(res_ov.success, "自訂國定假日求解成功")
if res_ov.success and res_ov.schedule:
    row_ov = res_ov.schedule["PT自訂"]
    check(
        row_ov[9] == "OFF" and row_ov[10] == "A",
        f"PT 避開自訂假日 6/10 改排 6/11（6/10={row_ov[9]}, 6/11={row_ov[10]}）",
    )
reset_all()


# --- 15. validate_cell S12 警告 ---
print("13. validate_cell S12 軟性警告")
g_vc = add_general("正職VC")
pt_vc = add_pt(
    "PTVC",
    weekday_shifts={str(wd): ["A", "C"] for wd in range(7)},
)
vc_hol = schedule_service.validate_cell(db, pt_vc.id, 2026, 6, 19, "A")
check(any(w["rule"] == "S12" for w in vc_hol["warnings"]), "PT 在 2026/6/19 排 A 回傳 S12 警告")
vc_non_hol = schedule_service.validate_cell(db, pt_vc.id, 2026, 6, 18, "A")
check(not any(w["rule"] == "S12" for w in vc_non_hol["warnings"]), "PT 在非假日 2026/6/18 排 A 不報 S12")
vc_general = schedule_service.validate_cell(db, g_vc.id, 2026, 6, 19, "A")
check(not any(w["rule"] == "S12" for w in vc_general["warnings"]), "非 PT 在 2026/6/19 排 A 不報 S12")
reset_all()


# --- 14. 主會日期預設、API route（GET/PUT/DELETE） ---
print("14. 2027 主會日期預設、自訂空清單、還原與 400 檢查")
expected_2027 = {
    1: [6], 2: [3], 3: [3], 4: [7], 5: [5], 6: [3],
    7: [7], 8: [4], 9: [7], 10: [5], 11: [3], 12: [7],
}
all_2027_ok = all(
    meeting_service.get_default_month_meetings(2027, m) == days
    for m, days in expected_2027.items()
)
check(all_2027_ok, "2027 全年 12 個主會預設日期正確")
check(meeting_service.get_default_month_meetings(2026, 1) == [], "2026 無內建預設主會日期")

m_info_def = meetings_route.get_month_meetings(2027, 1, db)
check(
    not m_info_def["is_custom"] and m_info_def["days"] == [6] and m_info_def["default_days"] == [6],
    f"2027/1 預設主會為 [6] 且 is_custom=False（實際 {m_info_def}）",
)

m_info_empty = meetings_route.update_month_meetings(2027, 1, MonthMeetingsUpdateRequest(days=[]), db)
check(m_info_empty["is_custom"] and m_info_empty["days"] == [], "儲存空主會清單維持 [] 且 is_custom=True")
check(meeting_service.get_month_meetings(db, 2027, 1) == [], "get_month_meetings 讀取空覆寫不回退預設")

m_info_reset = meetings_route.reset_month_meetings(2027, 1, db)
check(not m_info_reset["is_custom"] and m_info_reset["days"] == [6], "reset 主會日期恢復 [6]")

bad_m_raised = 0
for bad_d in (0, 32):
    try:
        meetings_route.update_month_meetings(2027, 1, MonthMeetingsUpdateRequest(days=[bad_d]), db)
    except HTTPException as exc:
        if exc.status_code == 400:
            bad_m_raised += 1
check(bad_m_raised == 2, f"主會無效日期 0 / 32 皆回傳 400（實際 {bad_m_raised}/2）")
reset_all()


# --- 15. S13 一般主會日（2027/1/6）店長排 M 或 A ---
print("15. S13 主會日店長優先排 M 或 A（2027-01-06）")
for i in range(4):
    add_general(f"正職{i+1}")
mgr_m = add_manager("店長")
data_m = data_loader.load(db, 2027, 1)
check(data_m.main_meetings == [6], "data_loader 載入 2027/1 主會 [6]")
res_m = engine.solve(data_m, max_time=15.0)
check(res_m.success, "2027-01 一般主會日求解成功")
if res_m.success and res_m.schedule:
    ms = res_m.schedule["店長"][5]
    check(ms in ("A", "M"), f"主會日 2027/1/6 店長排 A 或 M（實際 {ms}）")
    check(
        res_m.soft_constraint_stats is not None
        and res_m.soft_constraint_stats.get("s13_manager_meeting_miss_count") == 0,
        f"s13_manager_meeting_miss_count == 0（實際 {res_m.soft_constraint_stats.get('s13_manager_meeting_miss_count') if res_m.soft_constraint_stats else None}）",
    )
    sched_by_id = {e.id: res_m.schedule[e.name] for e in data_m.employees}
    check(
        not any(w["rule"] == "S13" for w in validator.validate_soft(data_m, sched_by_id)),
        "validator.validate_soft 無 S13 警告",
    )
reset_all()


# --- 16. S13 主會日櫃台缺人時店長選 A 而非 C ---
print("16. S13 主會日櫃台缺人時店長選 A、正職選 C")
mg1 = add_general("正職1", shifts=["A", "C"])
mg2 = add_general("正職2", shifts=["A", "C"])
mg3 = add_general("正職3", shifts=["A", "C"])
mgr_cov = add_manager("店長")
# 2027/1/6（週三）：mg1、mg2 指定休假，剩 mg3 + 店長必須共同覆蓋 A 與 C
db.add(DesignatedOffDay(employee_id=mg1.id, year=2027, month=1, day=6))
db.add(DesignatedOffDay(employee_id=mg2.id, year=2027, month=1, day=6))
db.commit()
data_cov = data_loader.load(db, 2027, 1)
res_cov = engine.solve(data_cov, max_time=15.0)
check(res_cov.success, "2027/1/6 櫃台缺人情境求解成功")
if res_cov.success and res_cov.schedule:
    mgr_s = res_cov.schedule["店長"][5]
    g3_s = res_cov.schedule["正職3"][5]
    check(mgr_s == "A" and g3_s == "C", f"店長補 A、正職3 補 C（店長={mgr_s}, 正職3={g3_s}）")
reset_all()


# --- 17. S13 軟性退讓（指定休假警告 S13，請假 SPECIAL 不警告） ---
print("17. S13 軟性退讓：指定休假警告、請假不警告")
for i in range(4):
    add_general(f"正職{i+1}")
mgr_off = add_manager("店長")
db.add(DesignatedOffDay(employee_id=mgr_off.id, year=2027, month=1, day=6))
db.commit()
data_off = data_loader.load(db, 2027, 1)
res_off = engine.solve(data_off, max_time=15.0)
check(res_off.success, "店長主會日指定休假仍可求解成功（軟性）")
if res_off.success and res_off.schedule:
    check(res_off.schedule["店長"][5] == "OFF", "店長指定休假固定為 OFF")
    check(
        res_off.soft_constraint_stats is not None
        and res_off.soft_constraint_stats.get("s13_manager_meeting_miss_count") == 1,
        "s13_manager_meeting_miss_count == 1",
    )
    sched_by_id = {e.id: res_off.schedule[e.name] for e in data_off.employees}
    check(
        any(w["rule"] == "S13" and w["day"] == 6 and w["employee_id"] == mgr_off.id for w in validator.validate_soft(data_off, sched_by_id)),
        "validator.validate_soft 對店長主會日 OFF 報 S13 警告",
    )

# 改為請假 SPECIAL -> 不扣分、不警告 S13
db.execute(delete(DesignatedOffDay))
db.add(SpecialLeave(employee_id=mgr_off.id, year=2027, month=1, day=6, leave_type="SPECIAL"))
db.commit()
data_sp = data_loader.load(db, 2027, 1)
res_sp = engine.solve(data_sp, max_time=15.0)
check(res_sp.success, "店長主會日請假求解成功")
if res_sp.success and res_sp.schedule:
    check(
        res_sp.soft_constraint_stats is not None
        and res_sp.soft_constraint_stats.get("s13_manager_meeting_miss_count") == 0,
        "店長主會日 SPECIAL 請假 s13_manager_meeting_miss_count == 0",
    )
    sched_by_id = {e.id: res_sp.schedule[e.name] for e in data_sp.employees}
    check(
        not any(w["rule"] == "S13" for w in validator.validate_soft(data_sp, sched_by_id)),
        "店長主會日 SPECIAL 請假不報 S13 警告",
    )
reset_all()


# --- 18. S13 validate_cell 與自訂主會日期覆寫 ---
print("18. S13 validate_cell 與自訂主會覆寫")
g_mc = add_general("正職MC")
mgr_mc = add_manager("店長MC")
for bad_sh in ("OFF", "B", "C"):
    vc_bad = schedule_service.validate_cell(db, mgr_mc.id, 2027, 1, 6, bad_sh)
    check(any(w["rule"] == "S13" for w in vc_bad["warnings"]), f"validate_cell 店長 2027/1/6 排 {bad_sh} 報 S13")
for ok_sh in ("A", "M", "SPECIAL"):
    vc_ok = schedule_service.validate_cell(db, mgr_mc.id, 2027, 1, 6, ok_sh)
    check(not any(w["rule"] == "S13" for w in vc_ok["warnings"]), f"validate_cell 店長 2027/1/6 排 {ok_sh} 不報 S13")
vc_non_mgr = schedule_service.validate_cell(db, g_mc.id, 2027, 1, 6, "C")
check(not any(w["rule"] == "S13" for w in vc_non_mgr["warnings"]), "validate_cell 非管理職 2027/1/6 排 C 不報 S13")
vc_non_day = schedule_service.validate_cell(db, mgr_mc.id, 2027, 1, 7, "OFF")
check(not any(w["rule"] == "S13" for w in vc_non_day["warnings"]), "validate_cell 店長非主會日 2027/1/7 排 OFF 不報 S13")

# 自訂主會覆寫為 1/15
for i in range(3):
    add_general(f"正職OV{i+1}")
meeting_service.save_month_meetings(db, 2027, 1, [15])
data_mov = data_loader.load(db, 2027, 1)
check(data_mov.main_meetings == [15], "data_loader 載入自訂主會 [15] 覆寫 [6]")
res_mov = engine.solve(data_mov, max_time=15.0)
check(res_mov.success, "自訂主會日求解成功")
if res_mov.success and res_mov.schedule:
    s15 = res_mov.schedule["店長MC"][14]
    check(s15 in ("A", "M"), f"自訂主會日 1/15 店長排 A 或 M（實際 {s15}）")

print("=" * 70)
if fails:
    print(f"FAILED ({len(fails)}): {fails}")
    sys.exit(1)
print("ALL SEVEN-DAY-OFF (H17), PT HOLIDAY (S12) & MAIN MEETING (S13) TESTS PASSED!")
