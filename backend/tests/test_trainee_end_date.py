"""見習結束日（trainee_end_date）完整測試。

涵蓋：
1. 建立／更新／格式驗證（合法日期、非法日期、早於到職日、晚於離職日、取消見習自動清空、房務/標籤清空）
2. 月中出師自動求解（結束日含當天遵守 H15，隔天起可獨立卡 A/C，validator 0 違規）
3. 邊界日精準檢查（validator.validate 與 schedule_service.validate_cell）
4. 出師後可帶其他見習生（結束日當天不可帶，隔天起可帶）
5. PT 見習出師（出師後可單獨卡班，但仍不可帶其他見習生）
6. D 班備援指派鏈（結束日當天排除，隔天起可自動指派）
7. 失敗診斷與 _coverage_gaps（出師後不誤報缺導師、隔月轉為有效人力）
8. 月統計（is_trainee 與 trainee_end_date 依月份判斷）
"""

import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(tmp, "test.db")
os.environ["DATA_DIR"] = tmp

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pydantic import ValidationError

from app.api.routes import solve as solve_route
from app.database.connection import SessionLocal, init_db
from app.database.models import (
    DBackupRequest,
    DesignatedOffDay,
    Employee,
    ScheduleEntry,
    SpecialLeave,
    SupportRequest,
)
from app.scheduler import data_loader, diagnostics, engine, validator
from app.schemas.employee import EmployeeCreate, EmployeeUpdate
from app.services import employee_service, schedule_service, stats_service

init_db()
db = SessionLocal()

fails = []


def check(cond, label):
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        fails.append(label)


def reset_db():
    for model in (ScheduleEntry, SpecialLeave, DesignatedOffDay, DBackupRequest, SupportRequest, Employee):
        db.query(model).delete()
    db.commit()


# =====================================================================
# 1. 建立／更新／格式與商業規則驗證
# =====================================================================
print("1. 建立／更新／格式驗證")

emp = employee_service.create_employee(
    db,
    EmployeeCreate(
        name="見習日期甲",
        role="general",
        hire_date="2026-06-01",
        is_trainee=True,
        trainee_end_date="2026-06-15",
    ),
)
out = employee_service.to_out(emp)
check(
    emp.trainee_end_date == "2026-06-15" and out["trainee_end_date"] == "2026-06-15",
    "可建立含 trainee_end_date 的見習員工並於 to_out 輸出",
)

for bad in ("2026-02-30", "2026/06/15", "not-a-date"):
    got_err = False
    try:
        EmployeeCreate(name="錯日", role="general", is_trainee=True, trainee_end_date=bad)
    except ValidationError:
        got_err = True
    check(got_err, f"非法見習結束日 '{bad}' 被 Pydantic 擋下")

early_err = False
try:
    employee_service.create_employee(
        db,
        EmployeeCreate(
            name="早於到職",
            role="general",
            hire_date="2026-06-10",
            is_trainee=True,
            trainee_end_date="2026-06-05",
        ),
    )
except ValueError:
    early_err = True
check(early_err, "見習結束日早於到職日於建立時被擋下")

early_upd_err = False
try:
    employee_service.update_employee(
        db, emp, EmployeeUpdate(trainee_end_date="2026-05-20")
    )
except ValueError:
    early_upd_err = True
check(early_upd_err, "見習結束日早於到職日於更新時被擋下")

# 見習結束日晚於離職日應允許（例如試用期中途離職）
resigned_trainee = employee_service.create_employee(
    db,
    EmployeeCreate(
        name="試用離職",
        role="general",
        hire_date="2026-06-01",
        resign_date="2026-06-10",
        is_trainee=True,
        trainee_end_date="2026-06-30",
    ),
)
check(
    resigned_trainee.trainee_end_date == "2026-06-30",
    "見習結束日晚於離職日允許建立",
)

# 取消見習自動清空 trainee_end_date
emp = employee_service.update_employee(db, emp, EmployeeUpdate(is_trainee=False))
check(
    emp.is_trainee == 0 and emp.trainee_end_date is None,
    "取消勾選 is_trainee 時自動清空 trainee_end_date",
)

# 房務與二館標籤自動清空 is_trainee 與 trainee_end_date
hk = employee_service.create_employee(
    db,
    EmployeeCreate(
        name="房務員",
        role="housekeeping",
        available_shifts=["A"],
        scheduling_mode="manual",
        is_trainee=True,
        trainee_end_date="2026-06-15",
    ),
)
tagged = employee_service.create_employee(
    db,
    EmployeeCreate(
        name="二館支援",
        role="general",
        tag="二館",
        is_trainee=True,
        trainee_end_date="2026-06-15",
    ),
)
check(
    hk.is_trainee == 0 and hk.trainee_end_date is None
    and tagged.is_trainee == 0 and tagged.trainee_end_date is None,
    "房務與二館標籤自動清空 is_trainee 與 trainee_end_date",
)

# =====================================================================
# 2. 月中出師求解（2026-06-15 最後一天見習，6/16 起可單獨卡班）
# =====================================================================
print("2. 月中出師求解（6/15 見習結束 → 6/16 單獨卡 A）")
reset_db()

Y, M = 2026, 6
g1 = employee_service.create_employee(db, EmployeeCreate(name="正職1", role="general"))
g2 = employee_service.create_employee(db, EmployeeCreate(name="正職2", role="general"))
g3 = employee_service.create_employee(db, EmployeeCreate(name="正職3", role="general"))
g4 = employee_service.create_employee(
    db, EmployeeCreate(name="正職C", role="general", available_shifts=["C"])
)
tr = employee_service.create_employee(
    db,
    EmployeeCreate(
        name="出師見習",
        role="general",
        available_shifts=["A", "B", "C"],
        is_trainee=True,
        trainee_end_date="2026-06-15",
    ),
)

# 6/16（第 16 天）：g1/g2/g3 請特休、g4 只能上 C，迫使「出師見習」在 6/16 單獨卡 A 班
for g in (g1, g2, g3):
    db.add(SpecialLeave(employee_id=g.id, year=Y, month=M, day=16, leave_type="SPECIAL"))
db.commit()

data = data_loader.load(db, Y, M)
res = engine.solve(data, max_time=30)
check(res.success, "月中出師情境可求解成功")
if res.success and res.schedule:
    tr_row = res.schedule["出師見習"]
    check(tr_row[15] == "A", "6/16 見習結束隔天確實能單獨卡 A 班")

    # 前半月（6/1~6/15）若上班 A/B/C，必有非見習正職同行
    first_half_ok = True
    mentor_names = ["正職1", "正職2", "正職3", "正職C"]
    for d in range(15):
        s = tr_row[d]
        a_m = sum(1 for n in mentor_names if res.schedule[n][d] == "A")
        c_m = sum(1 for n in mentor_names if res.schedule[n][d] == "C")
        if s == "A" and a_m < 1:
            first_half_ok = False
        if s == "C" and c_m < 1:
            first_half_ok = False
        if s == "B" and (a_m < 1 or c_m < 1):
            first_half_ok = False
    check(first_half_ok, "見習期間（6/1~6/15）嚴格遵守 H15 見習同行")

    id_sched = {e.id: res.schedule[e.name] for e in data.employees}
    viols = validator.validate(data, id_sched)
    check(len(viols) == 0, f"整月驗證器 0 違規（實際 {len(viols)}）")

# =====================================================================
# 3. 邊界日精準檢查（validator.validate 與 validate_cell）
# =====================================================================
print("3. 邊界日精準檢查（6/15 報 H15，6/16 不報 H15）")


def blank_sched(d_obj):
    return {e.id: ["OFF"] * d_obj.num_days for e in d_obj.employees}


for shift in ("A", "B", "C"):
    s = blank_sched(data)
    s[tr.id][14] = shift  # day 15
    h15_15 = [v for v in validator.validate(data, s) if v["rule"] == "H15"]
    check(bool(h15_15), f"validator：6/15 見習最後一天單獨排 {shift} 報 H15")

    s = blank_sched(data)
    s[tr.id][15] = shift  # day 16
    h15_16 = [v for v in validator.validate(data, s) if v["rule"] == "H15"]
    check(not h15_16, f"validator：6/16 見習失效隔天單獨排 {shift} 不報 H15")

# 清空 ScheduleEntry 測 validate_cell
db.query(ScheduleEntry).delete()
db.commit()

for shift in ("A", "B", "C"):
    vc15 = schedule_service.validate_cell(db, tr.id, Y, M, 15, shift)
    check(
        any(v["rule"] == "H15" for v in vc15["violations"]),
        f"validate_cell：6/15 單獨排 {shift} 報 H15",
    )
    vc16 = schedule_service.validate_cell(db, tr.id, Y, M, 16, shift)
    check(
        not any(v["rule"] == "H15" for v in vc16["violations"]),
        f"validate_cell：6/16 單獨排 {shift} 不報 H15",
    )

# =====================================================================
# 4. 出師後可帶其他見習生
# =====================================================================
print("4. 出師後帶其他見習生")

tr2 = employee_service.create_employee(
    db, EmployeeCreate(name="無限見習乙", role="general", is_trainee=True)
)
data2 = data_loader.load(db, Y, M)

s = blank_sched(data2)
s[tr.id][14] = "A"
s[tr2.id][14] = "A"
h15_pair_15 = [v for v in validator.validate(data2, s) if v["rule"] == "H15"]
check(len(h15_pair_15) == 2, "6/15 出師前與另一見習生同上 A 班，雙方皆報 H15")

s = blank_sched(data2)
s[tr.id][15] = "A"
s[tr2.id][15] = "A"
h15_pair_16 = [v for v in validator.validate(data2, s) if v["rule"] == "H15"]
check(not h15_pair_16, "6/16 出師後帶另一見習生同上 A 班，無 H15 違規")

schedule_service.upsert_cell(db, tr.id, Y, M, 15, "A")
vc_pair_15 = schedule_service.validate_cell(db, tr2.id, Y, M, 15, "A")
check(
    any(v["rule"] == "H15" for v in vc_pair_15["violations"]),
    "validate_cell：6/15 未出師前不可帶見習乙",
)
schedule_service.upsert_cell(db, tr.id, Y, M, 16, "A")
vc_pair_16 = schedule_service.validate_cell(db, tr2.id, Y, M, 16, "A")
check(
    not any(v["rule"] == "H15" for v in vc_pair_16["violations"]),
    "validate_cell：6/16 出師後可帶見習乙",
)

# =====================================================================
# 5. PT 見習出師（可單獨卡班，但仍不可帶其他見習生）
# =====================================================================
print("5. PT 見習出師")
reset_db()

pt_tr = employee_service.create_employee(
    db,
    EmployeeCreate(
        name="PT見習",
        role="pt",
        is_trainee=True,
        trainee_end_date="2026-06-15",
        weekday_shifts={str(d): ["A", "C"] for d in range(7)},
    ),
)
other_tr = employee_service.create_employee(
    db, EmployeeCreate(name="見習乙", role="general", is_trainee=True)
)
data_pt = data_loader.load(db, Y, M)

s = blank_sched(data_pt)
s[pt_tr.id][14] = "A"
check(
    any(v["rule"] == "H15" and v["employee_id"] == pt_tr.id for v in validator.validate(data_pt, s)),
    "PT 見習於 6/15 單獨上 A 報 H15",
)

s = blank_sched(data_pt)
s[pt_tr.id][15] = "A"
check(
    not any(v["rule"] == "H15" and v["employee_id"] == pt_tr.id for v in validator.validate(data_pt, s)),
    "PT 見習於 6/16 出師後可單獨上 A（無 H15）",
)

s = blank_sched(data_pt)
s[pt_tr.id][15] = "A"
s[other_tr.id][15] = "A"
viols_pt_mentor = [v for v in validator.validate(data_pt, s) if v["rule"] == "H15"]
check(
    len(viols_pt_mentor) == 1 and viols_pt_mentor[0]["employee_id"] == other_tr.id,
    "PT 出師後仍不可帶見習乙（僅見習乙報 H15）",
)

schedule_service.upsert_cell(db, pt_tr.id, Y, M, 16, "A")
vc_pt_solo = schedule_service.validate_cell(db, pt_tr.id, Y, M, 16, "A")
vc_pt_mentor = schedule_service.validate_cell(db, other_tr.id, Y, M, 16, "A")
check(
    not any(v["rule"] == "H15" for v in vc_pt_solo["violations"])
    and any(v["rule"] == "H15" for v in vc_pt_mentor["violations"]),
    "validate_cell：PT 出師後可單獨排班、但不可當見習乙導師",
)

# =====================================================================
# 6. D 班備援指派鏈
# =====================================================================
print("6. D 班備援指派鏈")
reset_db()

d_tr = employee_service.create_employee(
    db,
    EmployeeCreate(
        name="D備援見習",
        role="general",
        available_shifts=["A", "B", "C", "D"],
        is_trainee=True,
        trainee_end_date="2026-06-15",
    ),
)
db.add(DBackupRequest(year=Y, month=M, day=15, status="pending"))
db.add(DBackupRequest(year=Y, month=M, day=16, status="pending"))
db.commit()

data_d = data_loader.load(db, Y, M)
check(
    15 in data_d.d_backup_unfillable and 15 not in data_d.d_backup_assignments,
    "6/15 見習結束日前 D 班備援無法指派給見習生",
)
check(
    data_d.d_backup_assignments.get(16) == d_tr.id and 16 not in data_d.d_backup_unfillable,
    "6/16 見習結束隔天 D 班備援自動指派給該員",
)

# =====================================================================
# 7. 失敗診斷與 _coverage_gaps
# =====================================================================
print("7. 失敗診斷與 _coverage_gaps")
reset_db()

m1 = employee_service.create_employee(db, EmployeeCreate(name="導師1", role="general"))
m2 = employee_service.create_employee(db, EmployeeCreate(name="導師2", role="general"))
grad_tr = employee_service.create_employee(
    db,
    EmployeeCreate(
        name="出師見習",
        role="general",
        available_shifts=["A", "B", "C"],
        is_trainee=True,
        trainee_end_date="2026-06-15",
    ),
)

# 7a: 導師在 6/17（出師後）全部請假 → 不報 trainee_mentor_gap
db.add(SpecialLeave(employee_id=m1.id, year=Y, month=M, day=17, leave_type="SPECIAL"))
db.add(SpecialLeave(employee_id=m2.id, year=Y, month=M, day=17, leave_type="SPECIAL"))
db.commit()
data_after = data_loader.load(db, Y, M)
causes_after = diagnostics.diagnose_detailed(data_after)["likely_causes"]
check(
    not any(c["type"] == "trainee_mentor_gap" for c in causes_after),
    "出師後日期（6/17）導師全請假不誤報 trainee_mentor_gap",
)

# 改為 6/10（見習期間）導師全請假 → 必報 trainee_mentor_gap
db.query(SpecialLeave).delete()
db.add(SpecialLeave(employee_id=m1.id, year=Y, month=M, day=10, leave_type="SPECIAL"))
db.add(SpecialLeave(employee_id=m2.id, year=Y, month=M, day=10, leave_type="SPECIAL"))
db.commit()
data_during = data_loader.load(db, Y, M)
causes_during = diagnostics.diagnose_detailed(data_during)["likely_causes"]
check(
    any(c["type"] == "trainee_mentor_gap" and "6/10" in c["message"] for c in causes_during),
    "見習期間（6/10）導師全請假正確回報 trainee_mentor_gap",
)

# 7b: 只有一位於 6/15 出師的員工：6 月因 6/16~6/30 可獨立卡班、7 月完全計入有效人力
reset_db()
solo_grad = employee_service.create_employee(
    db,
    EmployeeCreate(
        name="七月轉正",
        role="general",
        available_shifts=["A", "B", "C"],
        is_trainee=True,
        trainee_end_date="2026-06-15",
    ),
)
data_june = data_loader.load(db, 2026, 6)
gaps_june = solve_route._coverage_gaps(data_june)
check(
    not any(g["day"] == 0 for g in gaps_june),
    "6 月月中出師者不觸發 day=0 全月無獨立人力缺口",
)

data_july = data_loader.load(db, 2026, 7)
diag_july = diagnostics.diagnose_detailed(data_july)
gaps_july = solve_route._coverage_gaps(data_july)
check(
    diag_july["constraint_analysis"]["trainee_count"] == 0
    and diag_july["constraint_analysis"]["a_capable"] == 1
    and diag_july["constraint_analysis"]["c_capable"] == 1
    and not any(g["day"] == 0 for g in gaps_july),
    "7 月隔月診斷 trainee_count=0、a/c_capable=1 且無結構性缺口",
)

# =====================================================================
# 8. 月統計（is_trainee 與 trainee_end_date 依月份判斷）
# =====================================================================
print("8. 月統計依月份回傳 is_trainee 與 trainee_end_date")

s_may = stats_service.get_month_stats(db, 2026, 5)
s_june = stats_service.get_month_stats(db, 2026, 6)
s_july = stats_service.get_month_stats(db, 2026, 7)

row_may = next(r for r in s_may["per_employee"] if r["employee_id"] == solo_grad.id)
row_june = next(r for r in s_june["per_employee"] if r["employee_id"] == solo_grad.id)
row_july = next(r for r in s_july["per_employee"] if r["employee_id"] == solo_grad.id)

check(
    row_may["is_trainee"] is True and row_may["trainee_end_date"] == "2026-06-15",
    "5 月統計標示見習中並帶出 trainee_end_date",
)
check(
    row_june["is_trainee"] is True and row_june["trainee_end_date"] == "2026-06-15",
    "6 月統計標示見習中並帶出 trainee_end_date",
)
check(
    row_july["is_trainee"] is False and row_july["trainee_end_date"] is None,
    "7 月統計見習已失效（is_trainee=False, trainee_end_date=None）",
)

# =====================================================================
# 9. S10 見習期間排除與出師後計入
# =====================================================================
print("9. S10 見習期間排除與出師後計入")
reset_db()

sg1 = employee_service.create_employee(db, EmployeeCreate(name="正職甲", role="general"))
sg2 = employee_service.create_employee(db, EmployeeCreate(name="正職乙", role="general"))
sg3 = employee_service.create_employee(db, EmployeeCreate(name="正職丙", role="general"))
s10_tr = employee_service.create_employee(
    db,
    EmployeeCreate(
        name="見習S10",
        role="general",
        available_shifts=["A", "B", "C"],
        preferred_shift="A",
        is_trainee=True,
        trainee_end_date="2026-06-15",
    ),
)
data_s10 = data_loader.load(db, 2026, 6)

# 9a: validate_soft（6/15 週一最後見習日、6/16 週二出師隔天）
sched_s10 = blank_sched(data_s10)
# 6/15：3 正職排 1A+1B+1C + 見習排 A → 不應計入 4 人警告
sched_s10[sg1.id][14] = "A"
sched_s10[sg2.id][14] = "B"
sched_s10[sg3.id][14] = "C"
sched_s10[s10_tr.id][14] = "A"
# 6/16：3 正職排 1A+1B+1C + 已出師見習排 A → 計入 4 人警告
sched_s10[sg1.id][15] = "A"
sched_s10[sg2.id][15] = "B"
sched_s10[sg3.id][15] = "C"
sched_s10[s10_tr.id][15] = "A"

soft_warns = validator.validate_soft(data_s10, sched_s10)
s10_day15 = [w for w in soft_warns if w["rule"] == "S10" and w["day"] == 15]
s10_day16 = [w for w in soft_warns if w["rule"] == "S10" and w["day"] == 16]
check(
    not s10_day15,
    "validate_soft：6/15 見習最後一天 3 正職 1A1B1C + 見習 A 不報 S10 平日 4 人警告",
)
check(
    any("4 人" in w["message"] for w in s10_day16),
    "validate_soft：6/16 出師隔天 3 正職 1A1B1C + 見習 A 報 S10 平日 4 人警告",
)

# 6/15：2 正職 1A+1C + 見習 A → 不誤報「平日 3 人建議排 1A 1B 1C」
sched_s10_3p = blank_sched(data_s10)
sched_s10_3p[sg1.id][14] = "A"
sched_s10_3p[sg2.id][14] = "C"
sched_s10_3p[s10_tr.id][14] = "A"
soft_warns_3p = validator.validate_soft(data_s10, sched_s10_3p)
check(
    not any(w["rule"] == "S10" and w["day"] == 15 for w in soft_warns_3p),
    "validate_soft：6/15 2 正職 1A1C + 見習 A 不誤報平日 3 人建議 1A1B1C",
)

# 9b: 求解器排除見習於 S10：全月見習＋偏好 A 不會被 S10 全塞 B 班，也不會觸發平日 4 人懲罰
s10_tr_full = employee_service.update_employee(
    db, s10_tr, EmployeeUpdate(trainee_end_date=None)
)
data_s10_full = data_loader.load(db, 2026, 6)
res_s10 = engine.solve(data_s10_full, max_time=30)
check(res_s10.success, "3 正職 + 1 全月見習（免除 S10）求解成功")
if res_s10.success and res_s10.schedule:
    tr_shifts = res_s10.schedule["見習S10"]
    check(
        "A" in tr_shifts,
        f"免除 S10 後見習生可正常排入 A 班（A={tr_shifts.count('A')}, B={tr_shifts.count('B')}, C={tr_shifts.count('C')}）",
    )
    check(
        (res_s10.soft_constraint_stats or {}).get("s10_weekday_avoid_4p_count") == 0,
        "只有 3 正職 + 1 見習時，S10 平日 4 人懲罰次數為 0",
    )

db.close()

print()
if fails:
    print(f"FAILED: {len(fails)}")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("ALL PASS")
