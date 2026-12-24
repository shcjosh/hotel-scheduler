from app.scheduler.constraints.hard import (
    COVERAGE_BACKUP_SHIFTS,
    WORK_SHIFTS,
    _is_manual,
    _is_partial_month,
    _is_pt,
    _is_trainee_on,
    _rule_enabled,
    build_off_block_counters,
)
from app.scheduler.validator import _prev_day1


def add_s1_avoid_5_consecutive(model, x, data, fixed):
    terms = []
    stat_vars = []
    for e, emp in enumerate(data.employees):
        if _is_manual(emp):
            continue
        for d in range(data.num_days - 4):
            work_count = sum(
                x[e][d + i][s] for i in range(5) for s in WORK_SHIFTS
            )
            is_five = model.NewBoolVar(f"s1_five_{e}_{d}")
            model.Add(work_count == 5).OnlyEnforceIf(is_five)
            model.Add(work_count < 5).OnlyEnforceIf(is_five.Not())
            terms.append(is_five * (-10))
            stat_vars.append(is_five)
    return terms, {"s1": stat_vars}


def _add_transition_penalty(model, x, e, d, s_from, s_to, weight, tag):
    """Linearize x[d, from] AND x[d+1, to]; return (term, var)."""
    both = model.NewBoolVar(f"{tag}_{e}_{d}")
    model.Add(x[e][d][s_from] + x[e][d + 1][s_to] >= 2).OnlyEnforceIf(both)
    model.Add(x[e][d][s_from] + x[e][d + 1][s_to] <= 1).OnlyEnforceIf(both.Not())
    return both * weight, both


def add_s2_avoid_b_to_a(model, x, data, fixed):
    terms = []
    stat_vars = []
    for e, emp in enumerate(data.employees):
        if _is_manual(emp):
            continue
        avail = set(emp.available_shifts)
        if not ({"A", "B"} <= avail):
            continue
        for d in range(data.num_days - 1):
            term, var = _add_transition_penalty(
                model, x, e, d, "B", "A", -5, "s2_ba"
            )
            terms.append(term)
            stat_vars.append(var)
        if emp.id not in getattr(data, "hire_start", {}) and _prev_day1(data, emp.id) == "B":
            terms.append(x[e][0]["A"] * (-5))
            stat_vars.append(x[e][0]["A"])
    return terms, {"s2": stat_vars}


def add_s3_avoid_c_to_b(model, x, data, fixed):
    terms = []
    stat_vars = []
    for e, emp in enumerate(data.employees):
        if _is_manual(emp):
            continue
        avail = set(emp.available_shifts)
        if not ({"B", "C"} <= avail):
            continue
        for d in range(data.num_days - 1):
            term, var = _add_transition_penalty(
                model, x, e, d, "C", "B", -5, "s3_cb"
            )
            terms.append(term)
            stat_vars.append(var)
        if emp.id not in getattr(data, "hire_start", {}) and _prev_day1(data, emp.id) == "C":
            terms.append(x[e][0]["B"] * (-5))
            stat_vars.append(x[e][0]["B"])
    return terms, {"s3": stat_vars}


def add_s5_preferred_shift(model, x, data, fixed):
    terms = []
    stat_vars = []
    for e, emp in enumerate(data.employees):
        if _is_manual(emp):
            continue
        p = emp.preferred_shift
        if p is None:
            continue
        weight = 2 if _is_pt(emp) else 5
        for d in range(data.num_days):
            if (e, d) in fixed:
                continue
            terms.append(x[e][d][p] * weight)
            stat_vars.append(x[e][d][p])
    return terms, {"s5": stat_vars}


def add_s6_fairness(model, x, data, fixed):
    auto_indices = [
        e
        for e, emp in enumerate(data.employees)
        if not _is_manual(emp) and not _is_partial_month(data, emp) and not _is_pt(emp)
    ]
    if len(auto_indices) <= 1:
        return [], {"s6_max": None, "s6_min": None}
    totals = [
        sum(x[e][d][s] for d in range(data.num_days) for s in WORK_SHIFTS)
        for e in auto_indices
    ]
    max_t = model.NewIntVar(0, data.num_days, "s6_max_work")
    min_t = model.NewIntVar(0, data.num_days, "s6_min_work")
    model.AddMaxEquality(max_t, totals)
    model.AddMinEquality(min_t, totals)
    return [(max_t - min_t) * (-3)], {"s6_max": max_t, "s6_min": min_t}


def add_s7_d_backup_minimize(model, x, data, fixed):
    """v1.4.0 起非 D 班備援日已於 H7 硬性禁止自動排 D，此軟性項固定為 0（保留欄位向後相容）。"""
    return [], {"s7": []}


def add_s8_manager_backup_minimize(model, x, data, fixed):
    terms = []
    stat_vars = []
    for e, emp in enumerate(data.employees):
        if emp.role != "manager" or _is_manual(emp):
            continue
        for d in range(data.num_days):
            for s in COVERAGE_BACKUP_SHIFTS:
                terms.append(x[e][d][s] * (-15))
                stat_vars.append(x[e][d][s])
    return terms, {"s8": stat_vars}


def add_s9_prefer_off_blocks(model, x, data, fixed):
    """S9: 連休 2 次優先（軟性）。獎勵每人連休次數，把大家往 2 次推。

    K.1 自動公平機制：若員工上月連休 < 2 次，加重其連休獎勵權重（+14），優先補償連休。
    """
    terms = []
    stat_vars = []
    last_month_off = getattr(data, "last_month_consecutive_off", {})
    for e, emp in enumerate(data.employees):
        if not _rule_enabled(data, emp, "H12"):
            continue
        counted_end = build_off_block_counters(model, x, e, data.num_days)
        last_cnt = last_month_off.get(emp.id)
        # 上月未達 2 次（0 或 1 次）者，提高權重為 14；其餘維持 8
        weight = 14 if (last_cnt is not None and last_cnt < 2) else 8
        terms.append(sum(counted_end) * weight)
        stat_vars.extend(counted_end)
    return terms, {"s9": stat_vars}


def add_s10_weekend_staffing(model, x, data, fixed):
    """S10: 白天班（A/B/C）人數組合偏好（M/D 不計入白天班，且排除當日見習中人員）：
    - 週五、週六：恰 2A+2C（B=0）+18、恰 1A+1B+1C +15、M 每人 +6；
    - 週日～週四：恰 1A+1B+1C +5、白天班（A+B+C）>= 4 人懲罰 -10；
    - 見習結束日隔天起自動重新計入 S10。
    """
    terms = []
    stat_vars = {
        "s10_frisat_2a2c": [],
        "s10_frisat_abc": [],
        "s10_frisat_m": [],
        "s10_weekday_abc": [],
        "s10_weekday_avoid_4p": [],
    }
    fri_sat = set(data.fridays) | set(data.saturdays)

    for d in range(data.num_days):
        day = d + 1
        non_trainees = [
            e
            for e, emp in enumerate(data.employees)
            if not _is_trainee_on(data, emp, day)
        ]
        if not non_trainees:
            continue
        a_sum = sum(x[e][d]["A"] for e in non_trainees)
        b_sum = sum(x[e][d]["B"] for e in non_trainees)
        c_sum = sum(x[e][d]["C"] for e in non_trainees)
        day_total = a_sum + b_sum + c_sum

        if d in fri_sat:
            # 五六：恰 2A + 2C（B=0）
            is_2a2c = model.NewBoolVar(f"s10_2a2c_{d}")
            model.Add(a_sum == 2).OnlyEnforceIf(is_2a2c)
            model.Add(c_sum == 2).OnlyEnforceIf(is_2a2c)
            model.Add(b_sum == 0).OnlyEnforceIf(is_2a2c)

            # 五六：恰 1A + 1B + 1C
            is_abc = model.NewBoolVar(f"s10_fs_abc_{d}")
            model.Add(a_sum == 1).OnlyEnforceIf(is_abc)
            model.Add(b_sum == 1).OnlyEnforceIf(is_abc)
            model.Add(c_sum == 1).OnlyEnforceIf(is_abc)

            terms.append(is_2a2c * 18)
            terms.append(is_abc * 15)
            stat_vars["s10_frisat_2a2c"].append(is_2a2c)
            stat_vars["s10_frisat_abc"].append(is_abc)

            m_sum = sum(x[e][d]["M"] for e in non_trainees)
            terms.append(m_sum * 6)
            stat_vars["s10_frisat_m"].append(m_sum)
        else:
            # 平日：恰 1A + 1B + 1C
            is_wd_abc = model.NewBoolVar(f"s10_wd_abc_{d}")
            model.Add(a_sum == 1).OnlyEnforceIf(is_wd_abc)
            model.Add(b_sum == 1).OnlyEnforceIf(is_wd_abc)
            model.Add(c_sum == 1).OnlyEnforceIf(is_wd_abc)

            # 平日：白天班 >= 4 人懲罰
            is_wd_4p = model.NewBoolVar(f"s10_wd_4p_{d}")
            model.Add(day_total >= 4).OnlyEnforceIf(is_wd_4p)
            model.Add(day_total <= 3).OnlyEnforceIf(is_wd_4p.Not())

            terms.append(is_wd_abc * 5)
            terms.append(is_wd_4p * (-10))
            stat_vars["s10_weekday_abc"].append(is_wd_abc)
            stat_vars["s10_weekday_avoid_4p"].append(is_wd_4p)

    return terms, stat_vars


def add_s11_pt_work_minimize(model, x, data, fixed):
    """S11：PT 少排優先（每排 1 班懲罰 -11）。
    僅在補人力缺口、避免店長卡班（S8 -15）、或週五六湊 2A2C（+18）時派 PT 上班。
    """
    terms = []
    stat_vars = []
    for e, emp in enumerate(data.employees):
        if not _is_pt(emp) or _is_manual(emp):
            continue
        for d in range(data.num_days):
            for s in WORK_SHIFTS:
                terms.append(x[e][d][s] * (-11))
                stat_vars.append(x[e][d][s])
    return terms, {"s11": stat_vars}


def add_s12_pt_avoid_national_holidays(model, x, data, fixed):
    """S12：PT 盡量不要上國定假日（每排 1 班懲罰 -25；與 S11 -11 合計 -36，
    優先於店長卡班 S8 -15 與五六 2A2C +18，但仍保持軟性以免無解）。
    """
    terms = []
    stat_vars = []
    holidays = getattr(data, "national_holidays", {})
    holiday_indices = [d - 1 for d in sorted(holidays) if 1 <= d <= data.num_days]
    if not holiday_indices:
        return terms, {"s12": stat_vars}
    for e, emp in enumerate(data.employees):
        if not _is_pt(emp) or _is_manual(emp):
            continue
        for d in holiday_indices:
            for s in WORK_SHIFTS:
                terms.append(x[e][d][s] * (-25))
                stat_vars.append(x[e][d][s])
    return terms, {"s12": stat_vars}


def add_s13_manager_meeting_am(model, x, data, fixed):
    """S13：主會日店長（管理職）盡量排 A 或 M 班（排 B/C/D/OFF 扣 25 分；請假 SPECIAL 不計）。
    結合 S5 (+5) 與 S8 (-15)，店長仍優先排 M，必要卡班時優先排 A，並盡量避免在主會日休假。
    """
    terms = []
    stat_vars = []
    meetings = getattr(data, "main_meetings", [])
    meeting_indices = [d - 1 for d in sorted(set(meetings)) if 1 <= d <= data.num_days]
    if not meeting_indices:
        return terms, {"s13": stat_vars}
    for e, emp in enumerate(data.employees):
        if emp.role != "manager" or _is_manual(emp):
            continue
        for d in meeting_indices:
            if not data.is_employed_on(emp.id, d + 1):
                continue
            for s in ("B", "C", "D", "OFF"):
                terms.append(x[e][d][s] * (-25))
                stat_vars.append(x[e][d][s])
    return terms, {"s13": stat_vars}


SOFT_FUNCTIONS = [
    ("S1", add_s1_avoid_5_consecutive),
    ("S2", add_s2_avoid_b_to_a),
    ("S3", add_s3_avoid_c_to_b),
    ("S5", add_s5_preferred_shift),
    ("S6", add_s6_fairness),
    ("S7", add_s7_d_backup_minimize),
    ("S8", add_s8_manager_backup_minimize),
    ("S9", add_s9_prefer_off_blocks),
    ("S10", add_s10_weekend_staffing),
    ("S11", add_s11_pt_work_minimize),
    ("S12", add_s12_pt_avoid_national_holidays),
    ("S13", add_s13_manager_meeting_am),
]


def add_soft_constraints(model, x, data, fixed):
    obj_terms = []
    trackers: dict = {}
    for _, fn in SOFT_FUNCTIONS:
        terms, stats = fn(model, x, data, fixed)
        obj_terms.extend(terms)
        trackers.update(stats)
    if obj_terms:
        model.Maximize(sum(obj_terms))
    return trackers
