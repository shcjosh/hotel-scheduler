"""PT（兼職）角色完整測試。

涵蓋：
1. 角色預設與驗證（禁止 D 班、min <= max、weekday_shifts 聯集同步 available_shifts）
2. 自動 PT 依星期可上班次（H7）
3. 自動 PT 每週上班天數上下限（H16：完整週、跨月週累計、月底不完整週、請假/指定不來日自動放寬）
4. 正職規則豁免（H2/H3/H9/H12/S6/S9）與安全規則保留（H4/H5/H8）
5. S11 少排優先（平日不缺人不排 PT；缺人或會讓店長卡班時優先排 PT）
6. H11 D 班備援排除 PT 與 H15 見習同行（PT 可單獨卡班，但不能帶見習）
7. PT 休假頁指定不來日無 2 天與連休次數上限
8. solve 路由存檔：PT 沒上班日不寫 OFF（維持 EMPTY）；upsert_cell 禁止 PT 排 D 或 OFF
9. 手動 PT 模式（H13 固定、計入 H1 覆蓋、豁免個人規則）
10. validator（整月/單格）、adjust_service（EMPTY 保留）與 cross_month_service 自動載入
"""

import os
import sys
import tempfile
from datetime import date

tmp = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(tmp, "test.db")
os.environ["DATA_DIR"] = tmp
os.environ["SCHEDULER_DISABLE_LIFECYCLE"] = "1"

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import delete, select

from app.api.routes.solve import solve as solve_route
from app.database.connection import SessionLocal, init_db
from app.database.models import (
    DBackupRequest,
    DesignatedOffDay,
    Employee,
    PreviousMonthLink,
    ScheduleEntry,
    SpecialLeave,
)
from app.scheduler import data_loader, diagnostics, engine, validator
from app.schemas.employee import EmployeeCreate, EmployeeUpdate, ROLE_DEFAULTS
from app.schemas.solve import SolveRequest
from app.services import (
    adjust_service,
    cross_month_service,
    employee_service,
    off_day_service,
    schedule_service,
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
        Employee,
    ):
        db.execute(delete(tbl))
    db.commit()


def add_general(name: str, shifts=None, pref=None, mode="auto"):
    return employee_service.create_employee(
        db,
        EmployeeCreate(
            name=name,
            role="general",
            available_shifts=shifts or ["A", "B", "C"],
            preferred_shift=pref,
            scheduling_mode=mode,
        ),
    )


def add_pt(
    name: str,
    *,
    mode="auto",
    w_min=None,
    w_max=None,
    weekday_shifts=None,
    pref=None,
    shifts=None,
    is_trainee=False,
):
    return employee_service.create_employee(
        db,
        EmployeeCreate(
            name=name,
            role="pt",
            available_shifts=shifts,
            preferred_shift=pref,
            scheduling_mode=mode,
            weekly_work_days_min=w_min,
            weekly_work_days_max=w_max,
            weekday_shifts=weekday_shifts,
            is_trainee=is_trainee,
        ),
    )


# --- 1. 角色預設與驗證 ---
print("1. 角色預設與驗證")
check(ROLE_DEFAULTS["pt"]["available_shifts"] == ["A", "B", "C"], "PT 預設可用班次 A/B/C")
check(ROLE_DEFAULTS["pt"]["scheduling_mode"] == "auto", "PT 預設自動排班")

try:
    add_pt("PT錯誤D", shifts=["A", "D"])
    check(False, "PT 建立時不可包含 D 班")
except ValueError:
    check(True, "PT 建立時不可包含 D 班")

try:
    add_pt("PT錯誤區間", w_min=4, w_max=2)
    check(False, "PT min > max 應被拒絕")
except ValueError:
    check(True, "PT min > max 應被拒絕")

ws_weekend = {
    "0": [],
    "1": [],
    "2": [],
    "3": [],
    "4": ["C"],
    "5": ["A", "C"],
    "6": ["A"],
}
pt1 = add_pt("PT假日", w_min=1, w_max=2, weekday_shifts=ws_weekend, pref="A")
out1 = employee_service.to_out(pt1)
check(out1["available_shifts"] == ["A", "C"], "weekday_shifts 聯集自動同步 available_shifts")
check(out1["weekly_work_days_min"] == 1 and out1["weekly_work_days_max"] == 2, "儲存並讀出每週最少/最多天數")
check(out1["weekday_shifts"]["4"] == ["C"] and out1["weekday_shifts"]["0"] == [], "儲存並讀出星期班次表")

pt_upd = employee_service.update_employee(
    db,
    pt1,
    EmployeeUpdate(weekday_shifts={"0": ["B"], "1": [], "2": [], "3": [], "4": [], "5": [], "6": []}),
)
check(employee_service.to_out(pt_upd)["available_shifts"] == ["B"], "更新 weekday_shifts 同步更新 available_shifts")
check(pt_upd.preferred_shift is None, "原偏好不在新聯集內時自動清除")
reset_all()


# --- 2. 星期班次與每週上班天數（含跨月與月底不完整週） ---
print("2. 星期班次與每週上班天數（2026-08：8/1 週六、8/31 週一）")
# 2026-08: 8/1 = Sat(5), 8/2 = Sun(6) -> 跨月首週 w0=[0,1] (上月週一~週五 7/27~7/31 對應 day_5..day_1)
# 8/31 = Mon(0) -> 月末不完整週 w5=[30]
for i in range(4):
    add_general(f"正職{i+1}", shifts=["A", "C"])

# PT 只上週六(5) A、週日(6) C，每週最少 1 天、最多 2 天
pt_wk = add_pt(
    "PT測試",
    w_min=1,
    w_max=2,
    weekday_shifts={
        "0": [], "1": [], "2": [], "3": [], "4": [],
        "5": ["A"],
        "6": ["C"],
    },
)
# 上月週一~週五（7/27~7/31）PT 已上 1 天（7/29 C），所以 8/1~8/2 跨月週最多還能上 2-1=1 天
db.add(
    PreviousMonthLink(
        employee_id=pt_wk.id,
        year=2026,
        month=8,
        day_6_shift="OFF",
        day_5_shift="OFF",
        day_4_shift="OFF",
        day_3_shift="C",
        day_2_shift="OFF",
        day_1_shift="OFF",
        source="auto",
    )
)
db.commit()

data = data_loader.load(db, 2026, 8)
res = engine.solve(data, max_time=15.0)
check(res.success, "含 PT 求解 2026-08 成功")
if res.success and res.schedule:
    row = res.schedule["PT測試"]
    weekday_ok = True
    for d_idx, s in enumerate(row):
        wd = date(2026, 8, d_idx + 1).weekday()
        if wd == 5 and s not in ("A", "OFF"):
            weekday_ok = False
        elif wd == 6 and s not in ("C", "OFF"):
            weekday_ok = False
        elif wd not in (5, 6) and s != "OFF":
            weekday_ok = False
    check(weekday_ok, "PT 僅在允許的星期與班次上班，其餘日皆為 OFF")
    w0_work = sum(1 for d in data.weeks[0] if row[d] in ("A", "B", "C", "M"))
    check(w0_work <= 1, f"跨月首週累計上月 1 天後，本月首週上限 <=1（實際 {w0_work}）")
    full_weeks_ok = all(
        1 <= sum(1 for d in w if row[d] in ("A", "B", "C", "M")) <= 2
        for w in data.weeks[1:-1]
    )
    check(full_weeks_ok, "完整週皆滿足 1 <= 上班天數 <= 2")
    sched_by_id = {data_emp.id: res.schedule[data_emp.name] for data_emp in data.employees}
    hard_v = validator.validate(data, sched_by_id)
    check(len(hard_v) == 0, f"整月硬性規則驗證 0 違規（實際 {hard_v}）")
reset_all()


# --- 3. 月末不完整週與指定不來日放寬 ---
print("3. 月末不完整週下限 & 指定不來日自動放寬")
# 2026-06: 6/1 週一, 6/29 週一, 6/30 週二 -> 最後一週只有週一、週二
for i in range(5):
    add_general(f"正職{i+1}", shifts=["A", "B", "C"])
# PT 只上週一(0) 週二(1)，且設每週最少 2 天：最後一週週三~日不能上，應在 6/29, 6/30 排滿 2 天
pt_mon_tue = add_pt(
    "PT一二",
    w_min=2,
    w_max=2,
    weekday_shifts={
        "0": ["A"], "1": ["C"],
        "2": [], "3": [], "4": [], "5": [], "6": [],
    },
)
# 在 6/8(週一) 設為指定不來日 -> 該週只剩 6/9 週二可上，應自動放寬為 >=1 不致無解
off_day_service.add_designated_off(db, pt_mon_tue.id, 2026, 6, 8)
# 測試 PT 指定不來日無 2 天與連休限制：再加 6/15, 6/22（共 3 天且分散多段）
off_day_service.add_designated_off(db, pt_mon_tue.id, 2026, 6, 15)
off_day_service.add_designated_off(db, pt_mon_tue.id, 2026, 6, 22)
check(True, "PT 指定不來日允許超過 2 天")

data = data_loader.load(db, 2026, 6)
res = engine.solve(data, max_time=15.0)
check(res.success, "PT 某週可上班日不足下限時自動放寬仍成功求解")
if res.success and res.schedule:
    row = res.schedule["PT一二"]
    last_w = data.weeks[-1]
    last_w_work = sum(1 for d in last_w if row[d] in ("A", "B", "C", "M"))
    check(last_w_work == 2, f"月末不完整週且週三~日不可上時，當月排滿 2 天（實際 {last_w_work}）")
    check(row[7] == "OFF" and row[14] == "OFF" and row[21] == "OFF", "指定不來日固定為 OFF")
    sched_by_id = {e.id: res.schedule[e.name] for e in data.employees}
    check(len(validator.validate(data, sched_by_id)) == 0, "放寬後整月驗證 0 違規")
reset_all()


# --- 4. S11 少排優先 vs S8 避免店長卡班 ---
print("4. S11 少排優先 & 優先於店長卡班")
# 4 位正職已可涵蓋平日 A/C（5人*5=25 >= 14班/週，但若其中1位是管理職只上 M/A/C 呢？）
# 情境 A：5 位全職一般櫃台（足夠覆蓋 A/C，週一~日無缺口，但週末只有 4 位？測試平日不缺人）
# 用 6 位全職一般櫃台 + 1 位只上週二/週三的 PT（w_min=0, w_max=2）：平日完全不缺人，PT 應被排 0 天
for i in range(6):
    add_general(f"全職{i+1}", shifts=["A", "B", "C"])
add_pt(
    "PT支援",
    w_min=0,
    w_max=2,
    weekday_shifts={
        "0": [], "1": ["A", "B", "C"], "2": ["A", "B", "C"],
        "3": [], "4": [], "5": [], "6": [],
    },
    pref="B",
)
data = data_loader.load(db, 2026, 6)
res = engine.solve(data, max_time=15.0)
check(res.success, "人力充足時含 PT 求解成功")
if res.success and res.schedule:
    pt_days = sum(1 for s in res.schedule["PT支援"] if s in ("A", "B", "C", "M"))
    check(pt_days == 0, f"人力充足時平日不硬塞 PT（實際 {pt_days} 天）")
reset_all()

# 情境 B：3 位全職（A/C）+ 1 位管理職（偏好 M，可 A/B/C）+ 1 位 PT（w_min=0, w_max=4，全週可 A/C）
# 3 位全職每週只貢獻 15 個 A/C 班，離每週 14 個最低覆蓋很近且遇休假必缺；管理職應優先上 M，由 PT 補 A/C
for i in range(3):
    add_general(f"全職{i+1}", shifts=["A", "C"])
mgr = employee_service.create_employee(
    db,
    EmployeeCreate(
        name="店長",
        role="manager",
        available_shifts=["M", "A", "B", "C"],
        preferred_shift="M",
        scheduling_mode="auto",
    ),
)
add_pt(
    "PT補位",
    w_min=0,
    w_max=4,
    weekday_shifts={str(wd): ["A", "C"] for wd in range(7)},
)
data = data_loader.load(db, 2026, 6)
res = engine.solve(data, max_time=15.0)
check(res.success, "人力緊繃時含店長與 PT 求解成功")
if res.success and res.schedule:
    pt_days = sum(1 for s in res.schedule["PT補位"] if s in ("A", "C"))
    mgr_backup = sum(1 for s in res.schedule["店長"] if s in ("A", "B", "C", "D"))
    check(pt_days > 0, f"缺人時會啟用 PT 補位（PT 上 {pt_days} 天）")
    check(mgr_backup == 0, f"PT 可上時不會讓店長卡班（店長備援 {mgr_backup} 次）")
reset_all()


# --- 5. H11 D班備援排除 PT & H15 PT 不可帶見習 ---
print("5. H11 排除 PT & H15 PT 不可帶見習")
for i in range(3):
    add_general(f"正職{i+1}", shifts=["A", "C"])
trainee = employee_service.create_employee(
    db, EmployeeCreate(name="見習生", role="trainee")
)
pt_no_mentor = add_pt(
    "PT不可帶人",
    w_min=2,
    w_max=3,
    weekday_shifts={str(wd): ["A", "C"] for wd in range(7)},
)
# H11: 測試只有 PT 與見習生時不會把 PT 指派為 D 班備援
db.add(DBackupRequest(year=2026, month=6, day=10, status="pending"))
db.commit()
d_check = data_loader.load(db, 2026, 6)
check(10 not in d_check.d_backup_assignments and 10 in d_check.d_backup_unfillable, "D 班備援指派鏈排除 PT")
db.execute(delete(DBackupRequest))
db.commit()

# H15: 驗證同班只有 PT + 見習生時 validator 應報 H15
d_check = data_loader.load(db, 2026, 6)
bad_sched = {e.id: ["OFF"] * d_check.num_days for e in d_check.employees}
for d in range(d_check.num_days):
    bad_sched[d_check.employees[0].id][d] = "A"
    bad_sched[d_check.employees[1].id][d] = "C"
bad_sched[pt_no_mentor.id][0] = "A"
bad_sched[trainee.id][0] = "A"
# 移除正職在 day 0 的 A 班以模擬只有 PT + 見習生同 A 班
bad_sched[d_check.employees[0].id][0] = "OFF"
v_h15 = validator.validate(d_check, bad_sched)
check(any(v["rule"] == "H15" for v in v_h15), "同班只有 PT 與見習生時觸發 H15 違規")
reset_all()


# --- 6. solve 路由不存 OFF + upsert_cell / 手動 PT / adjust_service / cross_month ---
print("6. solve 持久化、格位編輯、手動 PT、臨時異動與跨月載入")
FUTURE_Y = max(2027, date.today().year + 1)
for i in range(4):
    add_general(f"正職{i+1}", shifts=["A", "B", "C"])
pt_auto = add_pt(
    "PT自動",
    w_min=1,
    w_max=2,
    weekday_shifts={"0": [], "1": [], "2": [], "3": [], "4": ["A"], "5": ["A", "C"], "6": ["C"]},
)
pt_manual = add_pt("PT手動模式", mode="manual")
schedule_service.upsert_cell(db, pt_manual.id, FUTURE_Y, 6, 5, "A")

# PT 禁止手動排 D 或 OFF
for bad_s in ("D", "OFF"):
    try:
        schedule_service.upsert_cell(db, pt_auto.id, FUTURE_Y, 6, 1, bad_s)
        check(False, f"upsert_cell 應拒絕 PT 排 {bad_s}")
    except ValueError:
        check(True, f"upsert_cell 拒絕 PT 排 {bad_s}")

resp = solve_route(SolveRequest(year=FUTURE_Y, month=6, max_solve_time=15.0), db)
check(resp.success, "solve 路由執行成功")
pt_entries = list(
    db.scalars(
        select(ScheduleEntry).where(
            ScheduleEntry.employee_id == pt_auto.id,
            ScheduleEntry.year == FUTURE_Y,
            ScheduleEntry.month == 6,
        )
    )
)
check(all(e.shift != "OFF" for e in pt_entries), "DB 中 PT 不寫入 OFF 列")
check(
    resp.schedule is not None and all(s != "OFF" for s in resp.schedule["PT自動"]),
    "SolveResponse 中 PT 未上班日轉為 EMPTY",
)
view = schedule_service.get_month_view(db, FUTURE_Y, 6, 30)
check(
    all(s != "OFF" for s in view["schedule"]["PT自動"]) and "EMPTY" in view["schedule"]["PT自動"],
    "月班表視圖中 PT 未上班日呈現 EMPTY",
)
check(view["schedule"]["PT手動模式"][4] == "A", "手動 PT 既有班次於自動求解後保留")

# 整月驗證報告：PT 空白日不致誤報 H2/H3/H12，0 硬性違規
report = schedule_service.get_validation_report(db, FUTURE_Y, 6)
check(report["summary"]["hard_violations"] == 0, f"整月驗證報告 0 硬性違規（{report['violations']}）")

# validate_cell：週一排 A 應有 H7 軟性警告，排 D 有硬違規，不會有 H12 違規
mon_day = next(d for d in range(1, 31) if date(FUTURE_Y, 6, d).weekday() == 0)
cell_res_a = schedule_service.validate_cell(db, pt_auto.id, FUTURE_Y, 6, mon_day, "A")
check(any(w["rule"] == "H7" for w in cell_res_a["warnings"]), "PT 在未勾選星期排班時 validate_cell 回傳 H7 警告")
check(not any(v["rule"] == "H12" for v in cell_res_a["violations"]), "PT validate_cell 不檢查 H12 連休")
cell_res_d = schedule_service.validate_cell(db, pt_auto.id, FUTURE_Y, 6, mon_day, "D")
check(any(v["rule"] == "H7" for v in cell_res_d["violations"]), "PT validate_cell 排 D 報 H7 硬違規")

# 跨月載入：自動載入 6 月最後 6 天，PT 空白日應轉為 OFF
loaded = cross_month_service.auto_load_from_prev_month(db, FUTURE_Y, 7)
check(loaded, "跨月自動載入成功")
pt_link = db.scalars(
    select(PreviousMonthLink).where(
        PreviousMonthLink.employee_id == pt_auto.id,
        PreviousMonthLink.year == FUTURE_Y,
        PreviousMonthLink.month == 7,
    )
).first()
check(pt_link is not None and pt_link.day_1_shift is not None, "PT 跨月銜接空白日自動補為 OFF")

# 臨時異動 adjust_service：PT 未上班日保持 EMPTY，不會產生轉為 OFF 的 diff
adj = adjust_service.preview(db, FUTURE_Y, 6, data_loader.load(db, FUTURE_Y, 6).employees[0].id, [28], "SPECIAL")
check(adj["success"], "含 PT 月份的臨時異動預覽成功")
check(
    not any(c["employee_id"] == pt_auto.id and c["new_shift"] == "OFF" for c in adj["changes"]),
    "臨時異動 diff 不會把 PT 空白日變成 OFF",
)

# 診斷 over_capacity：6 正職 + 2 位 min=0 PT 總需 30 班 <= 35，不應誤報 over_capacity
add_pt("PT二號", w_min=0, w_max=2)
diag = diagnostics.diagnose_detailed(data_loader.load(db, FUTURE_Y, 6))
check(
    not any(c["type"] == "over_capacity" for c in diag["likely_causes"]),
    "正職加低天數 PT 不誤報 over_capacity",
)
reset_all()


# --- 7. PT + 見習組合（role="pt", is_trainee=True） ---
print("7. PT + 見習組合（role='pt', is_trainee=True）")
for i in range(4):
    add_general(f"正職{i+1}", shifts=["A", "B", "C"])
pt_trainee = add_pt(
    "PT見習",
    w_min=1,
    w_max=2,
    weekday_shifts={
        "0": ["A", "C"], "1": ["A", "C"], "2": ["A", "C"],
        "3": ["A", "C"], "4": ["A", "C"], "5": ["A", "C"], "6": ["A", "C"],
    },
    is_trainee=True,
)
check(pt_trainee.role == "pt" and pt_trainee.is_trainee == 1, "成功建立 role=pt + is_trainee=True")

resp_pt_tr = solve_route(SolveRequest(year=FUTURE_Y, month=6, max_solve_time=15.0), db)
check(resp_pt_tr.success, "PT + 見習組合求解成功")
if resp_pt_tr.success and resp_pt_tr.schedule:
    data_pt_tr = data_loader.load(db, FUTURE_Y, 6)
    mentor_names = [e.name for e in data_pt_tr.employees if not e.is_trainee and e.role != "pt"]
    pt_row = resp_pt_tr.schedule["PT見習"]
    h15_ok = True
    for d_idx, sh in enumerate(pt_row):
        if sh in ("A", "C"):
            if not any(resp_pt_tr.schedule[mn][d_idx] == sh for mn in mentor_names):
                h15_ok = False
                break
        elif sh == "B":
            has_a = any(resp_pt_tr.schedule[mn][d_idx] == "A" for mn in mentor_names)
            has_c = any(resp_pt_tr.schedule[mn][d_idx] == "C" for mn in mentor_names)
            if not (has_a and has_c):
                h15_ok = False
                break
    check(h15_ok, "PT 見習每個上班日皆有非見習正職同班（H15）")
    check(all(s != "OFF" for s in pt_row), "PT 見習未上班日於回應中保持 EMPTY")
    rep_pt_tr = schedule_service.get_validation_report(db, FUTURE_Y, 6)
    check(rep_pt_tr["summary"]["hard_violations"] == 0, f"PT 見習整月驗證 0 硬性違規（{rep_pt_tr['violations']}）")

# 驗證器：PT 見習單獨卡 A 班應觸發 H15（一般非見習 PT 則可單獨卡班）
data_pt_tr = data_loader.load(db, FUTURE_Y, 6)
solo_bad = {e.id: ["OFF"] * data_pt_tr.num_days for e in data_pt_tr.employees}
solo_bad[pt_trainee.id][0] = "A"
solo_bad[data_pt_tr.employees[0].id][0] = "C"
check(
    any(v["rule"] == "H15" and v["employee_id"] == pt_trainee.id for v in validator.validate(data_pt_tr, solo_bad)),
    "PT 見習單獨卡 A 班觸發 H15 違規",
)

if fails:
    print(f"\nFAILED ({len(fails)}): {fails}")
    sys.exit(1)
print("\nALL PT TESTS PASSED!")
