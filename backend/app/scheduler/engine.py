from dataclasses import dataclass, field
from datetime import date
import os

from ortools.sat.python import cp_model

from app.scheduler.constraints import hard, soft
from app.scheduler.data_loader import ShiftScheduleData
from app.scheduler.diagnostics import diagnose_detailed

ALL_SHIFTS = hard.ALL_SHIFTS


@dataclass
class SolveResult:
    success: bool
    schedule: dict[str, list[str]] | None
    error: str | None
    solve_time: float
    violations: list = None
    objective_value: float | None = None
    soft_constraint_stats: dict | None = None
    diagnostics: dict | None = None
    # CP-SAT 狀態：OPTIMAL / FEASIBLE / INFEASIBLE / UNKNOWN / MODEL_INVALID。
    # UNKNOWN 是逾時或搜尋中止，不等於無解，呼叫端不可拿來產生支援請求。
    status: str | None = None


def _status_name(status: int) -> str:
    if status == cp_model.INFEASIBLE:
        return "INFEASIBLE"
    if status == cp_model.MODEL_INVALID:
        return "MODEL_INVALID"
    return "UNKNOWN"


def build_fixed(data: ShiftScheduleData) -> dict[tuple[int, int], str]:
    fixed: dict[tuple[int, int], str] = {}
    manual_all = getattr(data, "manual_schedule", {})
    night_all = getattr(data, "night_schedule", {})
    for i, emp in enumerate(data.employees):
        is_manual = getattr(emp, "scheduling_mode", "auto") == "manual"
        sched = manual_all.get(emp.id) if is_manual else None
        if is_manual and sched is None:
            sched = night_all.get(emp.id, {})
        for d in range(data.num_days):
            day = d + 1
            shift = None
            if not data.is_employed_on(emp.id, day):
                if is_manual:
                    shift = "OFF"
            elif is_manual:
                raw = sched.get(day)
                if raw in ALL_SHIFTS:
                    shift = raw
                elif day in data.special_leaves.get(emp.id, []):
                    shift = "SPECIAL"
                else:
                    shift = "OFF"
            elif day in data.designated_off_days.get(emp.id, []):
                shift = "OFF"
            elif day in data.special_leaves.get(emp.id, []):
                shift = "SPECIAL"
            elif data.d_backup_assignments.get(day) == emp.id:
                shift = "D"
            if shift is not None:
                fixed[(i, d)] = shift
    return fixed


def _build_failure(
    data: ShiftScheduleData, solve_time: float, status: str = "INFEASIBLE"
) -> SolveResult:
    if status == "UNKNOWN":
        detailed = diagnose_detailed(data)
        timeout_cause = {
            "type": "timeout",
            "severity": "warning",
            "message": (
                f"求解在 {solve_time:.1f} 秒內未完成（UNKNOWN），"
                "這不代表無解"
            ),
            "suggestion": "提高求解時間上限後重試；若仍持續，再檢查診斷中的其他衝突",
        }
        detailed = {
            "likely_causes": [timeout_cause],
            "constraint_analysis": detailed["constraint_analysis"],
        }
        return SolveResult(
            False,
            None,
            f"求解逾時（{solve_time:.1f} 秒內未完成，不代表無解）",
            solve_time,
            [timeout_cause["message"]],
            None,
            None,
            detailed,
            "UNKNOWN",
        )

    detailed = diagnose_detailed(data)
    msgs = [c["message"] for c in detailed["likely_causes"]]
    if status == "MODEL_INVALID":
        error = "排班模型設定錯誤（MODEL_INVALID）"
    else:
        error = "排班失敗（無合法解）"
    if msgs:
        error += "：" + "; ".join(msgs)
    return SolveResult(
        False, None, error, solve_time, msgs, None, None, detailed, status
    )


def solve(data: ShiftScheduleData, max_time: float = 30.0) -> SolveResult:
    model = cp_model.CpModel()
    n = len(data.employees)
    if n == 0:
        return SolveResult(False, None, "無員工資料", 0.0, status="NO_EMPLOYEES")
    if data.d_backup_unfillable:
        return _build_failure(data, 0.0, "INFEASIBLE")

    x: dict[int, dict[int, dict[str, cp_model.BoolVar]]] = {}
    for i in range(n):
        x[i] = {}
        for d in range(data.num_days):
            x[i][d] = {
                s: model.NewBoolVar(f"x_{i}_{d}_{s}") for s in ALL_SHIFTS
            }

    fixed = build_fixed(data)

    for (i, d), shift in fixed.items():
        if shift == "SPECIAL":
            model.Add(x[i][d]["SPECIAL"] == 1)

    for code, fn in hard.CONSTRAINT_FUNCTIONS:
        fn(model, x, data, fixed)

    trackers = soft.add_soft_constraints(model, x, data, fixed)

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max_time
    solver.parameters.num_search_workers = 8
    solver.parameters.log_search_progress = (
        os.environ.get("SCHEDULER_LOG_SEARCH_PROGRESS", "0") == "1"
    )
    status = solver.Solve(model)
    solve_time = float(solver.WallTime())

    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        schedule = _extract(solver, x, data)
        stats = _extract_soft_stats(solver, trackers)
        return SolveResult(
            True,
            schedule,
            None,
            solve_time,
            None,
            float(solver.ObjectiveValue()),
            stats,
            status="OPTIMAL" if status == cp_model.OPTIMAL else "FEASIBLE",
        )

    return _build_failure(data, solve_time, _status_name(status))


def _first_free_day(data: ShiftScheduleData, today: date | None) -> int:
    """0-based index of the first day not frozen (days before it are in the past)."""
    if today is None:
        return 0
    if (today.year, today.month) > (data.year, data.month):
        return data.num_days
    if (today.year, today.month) < (data.year, data.month):
        return 0
    return min(max(today.day - 1, 0), data.num_days)


def solve_adjust(
    data: ShiftScheduleData,
    current: dict[str, list[str]],
    leave_emp_id: int,
    today: date | None,
    max_time: float = 30.0,
) -> SolveResult:
    """Re-solve keeping the current schedule as stable as possible.

    Freezes days before `today`, fixes the new leave (already injected into
    data.special_leaves), and minimizes the number of affected employees
    (primary) then changed cells (secondary). `current` maps employee name to a
    list of shifts indexed by 0-based day.
    """
    model = cp_model.CpModel()
    n = len(data.employees)
    if n == 0:
        return SolveResult(False, None, "無員工資料", 0.0, status="NO_EMPLOYEES")
    if data.d_backup_unfillable:
        return _build_failure(data, 0.0, "INFEASIBLE")

    emp_by_name = {e.name: i for i, e in enumerate(data.employees)}
    idx_by_id = {e.id: i for i, e in enumerate(data.employees)}
    leave_idx = idx_by_id.get(leave_emp_id)

    current_idx: dict[int, list[str]] = {}
    for name, row in current.items():
        i = emp_by_name.get(name)
        if i is not None:
            current_idx[i] = row

    x: dict[int, dict[int, dict[str, cp_model.BoolVar]]] = {}
    for i in range(n):
        x[i] = {}
        for d in range(data.num_days):
            x[i][d] = {
                s: model.NewBoolVar(f"ax_{i}_{d}_{s}") for s in ALL_SHIFTS
            }

    fixed = build_fixed(data)
    for (i, d), shift in fixed.items():
        if shift == "SPECIAL":
            model.Add(x[i][d]["SPECIAL"] == 1)

    first_free = _first_free_day(data, today)
    for i in range(n):
        row = current_idx.get(i)
        if row is None:
            continue
        emp = data.employees[i]
        for d in range(first_free):
            if (i, d) in fixed or not data.is_employed_on(emp.id, d + 1):
                continue
            cur = row[d] if d < len(row) else None
            if cur == "EMPTY":
                cur = "OFF"
            if cur in ALL_SHIFTS:
                model.Add(x[i][d][cur] == 1)

    for code, fn in hard.CONSTRAINT_FUNCTIONS:
        if code == "MCAP":
            # 店長卡班上限是「月排程政策」，不套用在突發請假的最小變動重排，
            # 避免凍結的過去格位已用滿上限時，臨時異動直接無解。
            continue
        fn(model, x, data, fixed)

    BIG = 1000
    obj = []
    for i in range(n):
        row = current_idx.get(i)
        changed = model.NewBoolVar(f"achanged_{i}")
        cell_pen = 0
        if row is not None:
            for d in range(first_free, data.num_days):
                if (i, d) in fixed:
                    continue
                cur = row[d] if d < len(row) else None
                if cur == "EMPTY":
                    cur = "OFF"
                if cur not in ALL_SHIFTS:
                    continue
                diff = 1 - x[i][d][cur]
                cell_pen += diff
                model.Add(changed >= diff)
        obj.append(cell_pen)
        if i != leave_idx:
            obj.append(changed * BIG)
    model.Minimize(sum(obj))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max_time
    solver.parameters.num_search_workers = 8
    status = solver.Solve(model)
    solve_time = float(solver.WallTime())

    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return SolveResult(
            True,
            _extract(solver, x, data),
            None,
            solve_time,
            None,
            None,
            None,
            status="OPTIMAL" if status == cp_model.OPTIMAL else "FEASIBLE",
        )

    return _build_failure(data, solve_time, _status_name(status))


def _extract_soft_stats(solver, trackers) -> dict:
    def total(key):
        return int(round(sum(solver.Value(v) for v in trackers.get(key, []))))

    stats = {
        "s1_5consecutive_count": total("s1"),
        "s2_b_to_a_count": total("s2"),
        "s3_c_to_b_count": total("s3"),
        "s5_preferred_satisfied": total("s5"),
        "s7_non_backup_d_count": total("s7"),
        "s8_manager_backup_count": total("s8"),
        "s9_off_block_count": total("s9"),
        "s10_frisat_2a2c_count": total("s10_frisat_2a2c"),
        "s10_frisat_abc_count": total("s10_frisat_abc"),
        "s10_frisat_m_count": total("s10_frisat_m"),
        "s10_weekday_abc_count": total("s10_weekday_abc"),
        "s10_weekday_avoid_4p_count": total("s10_weekday_avoid_4p"),
        "s11_pt_work_count": total("s11"),
        "s12_pt_holiday_count": total("s12"),
        "s13_manager_meeting_miss_count": total("s13"),
    }
    if trackers.get("s6_max") is not None:
        stats["s6_work_days_spread"] = int(
            solver.Value(trackers["s6_max"]) - solver.Value(trackers["s6_min"])
        )
    else:
        stats["s6_work_days_spread"] = 0
    return stats


def _extract(solver, x, data: ShiftScheduleData) -> dict[str, list[str]]:
    schedule: dict[str, list[str]] = {}
    for i, emp in enumerate(data.employees):
        row: list[str] = []
        for d in range(data.num_days):
            chosen = None
            for s in ALL_SHIFTS:
                if solver.Value(x[i][d][s]) == 1:
                    chosen = s
                    break
            row.append(chosen if chosen is not None else "OFF")
        schedule[emp.name] = row
    return schedule


def diagnose_support_needs(data: ShiftScheduleData, max_time: float = 15.0):
    """Find the minimum set of (day, shift) needing external A/C support.

    Adds a boolean "external support" variable per (day, A/C) that can satisfy
    the H1 coverage minimum, then MINIMIZES the number of external **days**
    (one day = at most one support slot, per H14). This pinpoints exactly which
    days/shifts are short, whether the root cause is coverage (H1), weekly rest
    (H2), or consecutive-work (H4) capacity.

    Returns (days_needing_A, days_needing_C) as sets of 1-based days, or None
    if the model is infeasible even with unlimited support (non-coverage cause
    such as H6/H8/H11/H13). One day appears in at most one of the two sets
    (H14: external staff can only cover one shift per day; the tie-break favors
    A for external support). Days where A and C cannot both be covered with
    internal staff + 1 external slot stay INFEASIBLE, which callers must
    surface as a solve failure.
    """
    model = cp_model.CpModel()
    n = len(data.employees)
    if n == 0:
        return set(), set()

    x: dict[int, dict[int, dict[str, cp_model.BoolVar]]] = {}
    for i in range(n):
        x[i] = {}
        for d in range(data.num_days):
            x[i][d] = {
                s: model.NewBoolVar(f"dx_{i}_{d}_{s}") for s in ALL_SHIFTS
            }

    fixed = build_fixed(data)
    for (i, d), shift in fixed.items():
        if shift == "SPECIAL":
            model.Add(x[i][d]["SPECIAL"] == 1)

    for code, fn in hard.CONSTRAINT_FUNCTIONS:
        if code == "H1":
            continue
        if code == "H11":
            fn(model, x, data, fixed, require_c_coverage=False)
            continue
        fn(model, x, data, fixed)

    ext_a: dict[int, cp_model.BoolVar] = {}
    ext_c: dict[int, cp_model.BoolVar] = {}
    day_used: list[cp_model.BoolVar] = []
    for d in range(data.num_days):
        day = d + 1
        a = [x[i][d]["A"] for i in range(n)]
        c = [x[i][d]["C"] for i in range(n)]
        b = [x[i][d]["B"] for i in range(n)]
        dd = [
            x[i][d]["D"] for i in range(n)
            if not (data.employees[i].role == "night" and data.employees[i].id in data.night_ignore_all)
        ]
        ea = model.NewBoolVar(f"ea_{d}")
        ec = model.NewBoolVar(f"ec_{d}")
        ext_a[d] = ea
        ext_c[d] = ec

        if data.is_external(day, "A"):
            model.Add(ea == 0)
        else:
            model.Add(sum(a) + ea >= 1)
        model.Add(sum(a) <= 2)

        if data.is_external(day, "C"):
            model.Add(ec == 0)
        else:
            model.Add(sum(c) + ec >= 1)
        model.Add(sum(c) <= 2)

        model.Add(sum(b) <= 2)
        if dd:
            model.Add(sum(dd) <= 1)

        # H14：一天最多一個支援名額 → 目標改為最小化「需要支援的天數」。
        # 外部人力一天只能上「一個」班：ea 與 ec 不可同時為 1。
        used = model.NewBoolVar(f"du_{d}")
        model.Add(used >= ea)
        model.Add(used >= ec)
        model.Add(ea + ec <= 1)
        day_used.append(used)

    # 主目標：最少支援天數（×100 遠大於次要）。
    # 次目標（決勝）：同天數下優先讓外部支援上 A（他們比較喜歡上 A 班；
    # C 班缺得較多，由店長等內部人力優先補）。
    model.Minimize(sum(day_used) * 100 - sum(ext_a.values()))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max_time
    solver.parameters.num_search_workers = 8
    status = solver.Solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None

    days_a = {d + 1 for d in ext_a if solver.Value(ext_a[d]) == 1}
    days_c = {d + 1 for d in ext_c if solver.Value(ext_c[d]) == 1}
    return days_a, days_c
