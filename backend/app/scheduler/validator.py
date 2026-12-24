from app.scheduler.constraints.hard import (
    ALL_SHIFTS,
    COVERAGE_BACKUP_SHIFTS,
    REST_SHIFTS,
    WORK_SHIFTS,
    _is_pt,
    _is_trainee_on,
    pt_allowed_shifts_on,
)
from app.scheduler.off_count import count_off_blocks


def _shift_at(schedule, emp_id, day_idx):
    row = schedule.get(emp_id)
    if row is None or day_idx >= len(row):
        return None
    return row[day_idx]


def _is_rest(s):
    return s in REST_SHIFTS


def _is_work(s):
    return s in WORK_SHIFTS


def _ignored_night(data, emp):
    return emp.role == "night" and emp.id in getattr(data, "night_ignore_all", set())


def _exempt_manual(data, emp):
    """手動模式員工豁免所有個人規則。
    大夜專職（night）若明確關閉了「無視所有規則」（不在 night_ignore_all），
    仍依其大夜規則開關進行檢查；預設 ignore_all=True，故預設亦豁免。"""
    if getattr(emp, "scheduling_mode", "auto") != "manual":
        return False
    if emp.role == "night" and emp.id not in getattr(data, "night_ignore_all", set()):
        return False
    return True


def _mentor_eligible_on(data, emp, day: int) -> bool:
    """可帶見習生的當日非見習人員（不含見習中人員與 PT）。"""
    return not _is_trainee_on(data, emp, day) and emp.role != "pt"


def _partial_month(data, emp):
    """月中到職或月中離職：該員本月在職天數不完整，跳過週休/週末/連班/連休等月規則。"""
    return (
        emp.id in getattr(data, "resign_cutoff", {})
        or emp.id in getattr(data, "hire_start", {})
    )


def _is_employed_on(data, emp, day: int) -> bool:
    """day 為 1-based 日期；判斷員工當日是否在職。"""
    first = getattr(data, "hire_start", {}).get(emp.id, 1)
    last = getattr(data, "resign_cutoff", {}).get(emp.id, data.num_days)
    return first <= day <= last


def _v(rule, emp, day, message):
    return {
        "rule": rule,
        "employee_id": emp.id if emp is not None else None,
        "employee_name": emp.name if emp is not None else None,
        "day": day,
        "message": message,
    }


def validate(data, schedule):
    """schedule: {emp_id: [shift per day_idx]}. Returns structured violations."""
    violations = []
    n = len(data.employees)

    for d in range(data.num_days):
        counts = {s: 0 for s in ALL_SHIFTS}
        for emp in data.employees:
            if _ignored_night(data, emp) or not _is_employed_on(data, emp, d + 1):
                continue
            s = _shift_at(schedule, emp.id, d)
            if s in counts:
                counts[s] += 1
        if counts["A"] < 1 and not data.is_external(d + 1, "A"):
            violations.append(_v("H1", None, d + 1, f"{data.month}/{d+1} A 班無人"))
        if counts["A"] > 2:
            violations.append(_v("H1", None, d + 1, f"{data.month}/{d+1} A 班超過 2 人"))
        if counts["C"] < 1 and not data.is_external(d + 1, "C"):
            violations.append(_v("H1", None, d + 1, f"{data.month}/{d+1} C 班無人"))
        if counts["C"] > 2:
            violations.append(_v("H1", None, d + 1, f"{data.month}/{d+1} C 班超過 2 人"))
        if counts["B"] > 1:
            violations.append(_v("H1", None, d + 1, f"{data.month}/{d+1} B 班超過 1 人"))
        if counts["D"] > 1:
            violations.append(_v("H1", None, d + 1, f"{data.month}/{d+1} D 班超過 1 人"))

    # H15 見習同行：A/C 同班需有非見習；B 需 A、C 都有非見習（B 時段與 A/C 重疊）。
    for emp in data.employees:
        if _exempt_manual(data, emp):
            continue
        for d in range(data.num_days):
            day = d + 1
            if not _is_employed_on(data, emp, day) or not _is_trainee_on(data, emp, day):
                continue
            s = _shift_at(schedule, emp.id, d)
            if s not in ("A", "B", "C"):
                continue
            mentor_a = sum(
                1
                for other in data.employees
                if other.id != emp.id
                and _mentor_eligible_on(data, other, day)
                and _is_employed_on(data, other, day)
                and _shift_at(schedule, other.id, d) == "A"
            )
            mentor_c = sum(
                1
                for other in data.employees
                if other.id != emp.id
                and _mentor_eligible_on(data, other, day)
                and _is_employed_on(data, other, day)
                and _shift_at(schedule, other.id, d) == "C"
            )
            if s == "A" and mentor_a < 1:
                violations.append(
                    _v("H15", emp, day, "A 班見習生需要同班非見習人員")
                )
            elif s == "C" and mentor_c < 1:
                violations.append(
                    _v("H15", emp, day, "C 班見習生需要同班非見習人員")
                )
            elif s == "B" and (mentor_a < 1 or mentor_c < 1):
                violations.append(
                    _v("H15", emp, day, "B 班見習生需要 A、C 班各有非見習人員")
                )

    prev_cache = {}
    for emp in data.employees:
        prev_cache[emp.id] = data.previous_month.get(emp.id)

    for w_i, w in enumerate(data.weeks):
        for emp in data.employees:
            if _ignored_night(data, emp) or _exempt_manual(data, emp) or _partial_month(data, emp) or _is_pt(emp):
                continue
            curr_off = sum(1 for d in w if _shift_at(schedule, emp.id, d) == "OFF")
            if w_i == 0:
                prev = prev_cache[emp.id]
                weekday_day1 = data.dates[0].weekday()
                handled = False
                if prev and weekday_day1 > 0:
                    prev_off = 0
                    unknown = False
                    for j in range(1, min(weekday_day1, 6) + 1):
                        s = prev[-j] if j <= len(prev) else None
                        if s is None:
                            unknown = True
                            break
                        if s == "OFF":
                            prev_off += 1
                    if not unknown:
                        total = prev_off + curr_off
                        if total != 2:
                            violations.append(_v("H9", emp, None, f"跨月週休假共 {total} 天（應為 2）"))
                        handled = True
                if not handled:
                    if len(w) >= 5 and curr_off != 2:
                        violations.append(_v("H2", emp, None, f"第 {w_i+1} 週休 {curr_off} 天（應為 2）"))
                    if len(w) < 5 and curr_off > 2:
                        violations.append(_v("H2", emp, None, f"不完整週休 {curr_off} 天（應 <=2）"))
            else:
                if len(w) >= 5 and curr_off != 2:
                    violations.append(_v("H2", emp, None, f"第 {w_i+1} 週休 {curr_off} 天（應為 2）"))
                if len(w) < 5 and curr_off > 2:
                    violations.append(_v("H2", emp, None, f"不完整週休 {curr_off} 天（應 <=2）"))

    for emp in data.employees:
        if _ignored_night(data, emp) or _exempt_manual(data, emp) or _partial_month(data, emp) or _is_pt(emp):
            continue
        sat_off = sum(1 for d in data.saturdays if _shift_at(schedule, emp.id, d) == "OFF")
        sun_off = sum(1 for d in data.sundays if _shift_at(schedule, emp.id, d) == "OFF")
        total = sat_off + sun_off
        if emp.role == "night":
            if total > 2:
                violations.append(_v("H3", emp, None, f"週末休假 {total} 天（應 <=2）"))
        elif total != 2:
            violations.append(_v("H3", emp, None, f"週末休假 {total} 天（應 =2）"))

    for emp in data.employees:
        if _ignored_night(data, emp) or _exempt_manual(data, emp) or _partial_month(data, emp):
            continue
        shifts = schedule.get(emp.id, [])
        prev = prev_cache[emp.id]
        for start in range(-5, data.num_days - 5):
            window = []
            ok = True
            for off in range(start, start + 6):
                if off < 0:
                    s = prev[-(-off)] if prev and -off <= len(prev) else None
                    if s is None and _is_pt(emp) and prev is not None:
                        s = "OFF"
                    if s is None:
                        ok = False
                        break
                else:
                    s = shifts[off] if off < len(shifts) else None
                window.append(s)
            if not ok or None in window:
                continue
            if not any(_is_rest(s) for s in window):
                real_start = start + 1 if start >= 0 else start
                violations.append(_v("H4", emp, real_start, "連續 6 天上班（含跨月）"))

    # H17 七休一：任意連續 7 天內至少 1 天休假 OFF（請假 SPECIAL 不計入，含跨月）。
    for emp in data.employees:
        if _ignored_night(data, emp) or _exempt_manual(data, emp) or _partial_month(data, emp):
            continue
        shifts = schedule.get(emp.id, [])
        prev = prev_cache[emp.id]
        for start in range(-6, data.num_days - 6):
            window = []
            ok = True
            for off in range(start, start + 7):
                if off < 0:
                    s = prev[-(-off)] if prev and -off <= len(prev) else None
                    if s is None and _is_pt(emp) and prev is not None:
                        s = "OFF"
                    if s is None:
                        ok = False
                        break
                else:
                    s = shifts[off] if off < len(shifts) else None
                window.append(s)
            if not ok or None in window:
                continue
            if not any(s == "OFF" for s in window):
                real_start = start + 1 if start >= 0 else 1
                msg = (
                    "跨月連續 7 天無休假 OFF（違反七休一，請假不計入）"
                    if start < 0
                    else f"{start+1}~{start+7} 日連續 7 天無休假 OFF（違反七休一，請假不計入）"
                )
                violations.append(_v("H17", emp, real_start, msg))

    for emp in data.employees:
        if _ignored_night(data, emp) or _exempt_manual(data, emp):
            continue
        shifts = schedule.get(emp.id, [])
        for d in range(data.num_days - 1):
            if not _is_employed_on(data, emp, d + 1) or not _is_employed_on(data, emp, d + 2):
                continue
            cur = shifts[d] if d < len(shifts) else None
            nxt = shifts[d + 1] if d + 1 < len(shifts) else None
            if cur == "C" and nxt == "A":
                violations.append(_v("H5", emp, d + 1, f"{d+1}→{d+2} C→A 禁止"))
            if cur == "D" and nxt == "A":
                violations.append(_v("H5", emp, d + 1, f"{d+1}→{d+2} D→A 禁止"))
            if cur == "D" and nxt == "C":
                violations.append(_v("H5", emp, d + 1, f"{d+1}→{d+2} D→C 禁止"))
            if cur == "D" and nxt == "M":
                violations.append(_v("H5", emp, d + 1, f"{d+1}→{d+2} D→M 禁止"))

    for emp in data.employees:
        if _ignored_night(data, emp) or _exempt_manual(data, emp):
            continue
        for day in data.designated_off_days.get(emp.id, []):
            if not _is_employed_on(data, emp, day):
                continue
            if _shift_at(schedule, emp.id, day - 1) != "OFF":
                violations.append(_v("H6", emp, day, "應為指定休假"))

    for emp in data.employees:
        if _ignored_night(data, emp) or _exempt_manual(data, emp) or emp.id in getattr(data, "hire_start", {}):
            continue
        shifts = schedule.get(emp.id, [])
        prev = prev_cache[emp.id]
        prev_day1 = prev[-1] if prev else None
        cur0 = shifts[0] if shifts else None
        if prev_day1 == "C" and cur0 == "A":
            violations.append(_v("H8", emp, 1, "上月末 C→本月首 A"))
        if prev_day1 == "D" and cur0 == "A":
            violations.append(_v("H8", emp, 1, "上月末 D→本月首 A"))
        if prev_day1 == "D" and cur0 == "C":
            violations.append(_v("H8", emp, 1, "上月末 D→本月首 C"))
        if prev_day1 == "D" and cur0 == "M":
            violations.append(_v("H8", emp, 1, "上月末 D→本月首 M"))

    for emp in data.employees:
        if _ignored_night(data, emp) or _exempt_manual(data, emp):
            continue
        shifts = schedule.get(emp.id, [])
        for d in range(data.num_days):
            s = shifts[d] if d < len(shifts) else None
            if s is not None and s not in ALL_SHIFTS:
                violations.append(_v("H10", emp, d + 1, f"未知班次 {s}"))

    for day, emp_id in data.d_backup_assignments.items():
        i = data.emp_index().get(emp_id)
        if i is None:
            continue
        emp = data.employees[i]
        if _shift_at(schedule, emp_id, day - 1) != "D":
            violations.append(_v("H11", emp, day, "備援日應排 D"))
        c_count = sum(
            1 for other in data.employees
            if other.id != emp_id and _shift_at(schedule, other.id, day - 1) == "C"
        )
        if c_count < 1 and not data.is_external(day, "C"):
            violations.append(_v("H11", None, day, f"{day} 號備援日無人遞補 C 班"))

    for emp in data.employees:
        if _ignored_night(data, emp) or _exempt_manual(data, emp) or _partial_month(data, emp) or _is_pt(emp):
            continue
        shifts = schedule.get(emp.id, [])
        row = [shifts[d] if d < len(shifts) else None for d in range(data.num_days)]
        runs, _ = count_off_blocks(row)
        if runs < 1 or runs > 2:
            violations.append(_v("H12", emp, None, f"連休 {runs} 次（應為 1~2 次）"))

    # H7 (PT 禁排 D 班) & H16 (PT 每週上班天數限制)
    weekday_day1 = data.dates[0].weekday()
    for emp in data.employees:
        if not _is_pt(emp) or _exempt_manual(data, emp):
            continue
        for d in range(data.num_days):
            if _is_employed_on(data, emp, d + 1) and _shift_at(schedule, emp.id, d) == "D":
                violations.append(_v("H7", emp, d + 1, "PT 人員不可排 D 班"))

        min_d = getattr(emp, "weekly_work_days_min", None)
        max_d = getattr(emp, "weekly_work_days_max", None)
        if min_d is None and max_d is None:
            continue

        designated = set(data.designated_off_days.get(emp.id, []))
        special = set(data.special_leaves.get(emp.id, []))
        partial_month = _partial_month(data, emp)
        prev = prev_cache[emp.id]

        for w_i, w in enumerate(data.weeks):
            curr_work = sum(1 for d in w if _is_work(_shift_at(schedule, emp.id, d)))
            possible_curr = sum(
                1
                for d in w
                if _is_employed_on(data, emp, d + 1)
                and (d + 1) not in designated
                and (d + 1) not in special
                and len(pt_allowed_shifts_on(emp, data.dates[d].weekday())) > 0
            )
            if w_i == 0 and weekday_day1 > 0:
                has_prev = prev is not None
                prev_work = (
                    sum(
                        1
                        for j in range(1, min(weekday_day1, 6) + 1)
                        if (prev[-j] if j <= len(prev) else None) in WORK_SHIFTS
                    )
                    if has_prev
                    else 0
                )
                cap = (
                    max(0, max_d - prev_work)
                    if (max_d is not None and has_prev)
                    else max_d
                )
                if cap is not None and curr_work > cap:
                    total_w = prev_work + curr_work if has_prev else curr_work
                    violations.append(_v("H16", emp, None, f"跨月週上班 {total_w} 天（PT 最多 {max_d} 天）"))
                if min_d is not None and not partial_month and has_prev:
                    need = max(0, min_d - prev_work)
                    eff_min = min(need, possible_curr)
                    if cap is not None:
                        eff_min = min(eff_min, cap)
                    if curr_work < eff_min:
                        violations.append(_v("H16", emp, None, f"跨月週上班 {prev_work + curr_work} 天（PT 最少應 {min_d} 天）"))
            elif len(w) == 7:
                if max_d is not None and curr_work > max_d:
                    violations.append(_v("H16", emp, None, f"第 {w_i+1} 週上班 {curr_work} 天（PT 最多 {max_d} 天）"))
                if min_d is not None and not partial_month:
                    eff_min = min(min_d, possible_curr)
                    if max_d is not None:
                        eff_min = min(eff_min, max_d)
                    if curr_work < eff_min:
                        violations.append(_v("H16", emp, None, f"第 {w_i+1} 週上班 {curr_work} 天（PT 最少應 {min_d} 天）"))
            else:
                if max_d is not None and curr_work > max_d:
                    violations.append(_v("H16", emp, None, f"第 {w_i+1} 週上班 {curr_work} 天（PT 最多 {max_d} 天）"))
                if min_d is not None and not partial_month:
                    last_wd = data.dates[w[-1]].weekday()
                    future_possible = sum(
                        1
                        for wd in range(last_wd + 1, 7)
                        if len(pt_allowed_shifts_on(emp, wd)) > 0
                    )
                    need_now = max(0, min_d - future_possible)
                    eff_min = min(need_now, possible_curr)
                    if max_d is not None:
                        eff_min = min(eff_min, max_d)
                    if curr_work < eff_min:
                        violations.append(_v("H16", emp, None, f"第 {w_i+1} 週上班 {curr_work} 天（PT 最少應 {min_d} 天）"))

    for emp in data.employees:
        if emp.role != "night":
            continue
        if _ignored_night(data, emp) or _exempt_manual(data, emp):
            continue
        nights = data.night_schedule.get(emp.id, {})
        for d in range(data.num_days):
            if not _is_employed_on(data, emp, d + 1):
                continue
            expected = nights.get(d + 1, "OFF")
            actual = _shift_at(schedule, emp.id, d)
            if actual != expected:
                violations.append(_v("H13", emp, d + 1, f"大夜應為 {expected} 實為 {actual}"))

    # H14：一天最多一個支援名額（A/C 合計）
    for day, shifts in sorted(getattr(data, "support_requests", {}).items()):
        if len(shifts) > 1:
            violations.append(
                _v(
                    "H14",
                    None,
                    day,
                    f"{data.month}/{day} 有 {len(shifts)} 個支援請求（{'/'.join(sorted(shifts))}），一天最多 1 個",
                )
            )

    return violations


def _prev_day1(data, emp_id):
    prev = data.previous_month.get(emp_id)
    return prev[-1] if prev else None


def validate_soft(data, schedule):
    """Returns soft warnings (H7 manual override warning + S1-S3, S8-S10). S5/S6 computed separately by caller."""
    warnings = []

    for emp in data.employees:
        if _ignored_night(data, emp) or _exempt_manual(data, emp):
            continue
        shifts = schedule.get(emp.id, [])
        prev_day1 = _prev_day1(data, emp.id)

        # H7: 手動排了不在可用班次的班 → 顯示為警告（可略過）
        avail = set(emp.available_shifts)
        is_pt = _is_pt(emp)
        for d in range(data.num_days):
            if not _is_employed_on(data, emp, d + 1):
                continue
            s = _shift_at(schedule, emp.id, d)
            if s is None or s in ("OFF", "SPECIAL"):
                continue
            if is_pt:
                if s == "D":
                    continue
                day_avail = pt_allowed_shifts_on(emp, data.dates[d].weekday())
                if s not in day_avail:
                    warnings.append(_v("H7", emp, d + 1, f"排 {s} 不在該星期可上班班次（可略過）"))
                continue
            if s == "D" and data.d_backup_assignments.get(d + 1) == emp.id:
                continue
            if s not in avail:
                warnings.append(_v("H7", emp, d + 1, f"排 {s} 不在可上班班次（可略過）"))

        # S1: avoid 5 consecutive work
        for d in range(data.num_days - 4):
            window = [
                (shifts[d + i] if (d + i < len(shifts) and _is_employed_on(data, emp, d + i + 1)) else None)
                for i in range(5)
            ]
            if None in window:
                continue
            if all(_is_work(s) for s in window):
                warnings.append(_v("S1", emp, d + 1, "連續 5 天上班"))

        # S2/S3: transitions (curr) + cross-month
        def check_transition(cur, nxt, day):
            if cur == "B" and nxt == "A":
                warnings.append(_v("S2", emp, day, "B→A 盡量避免"))
            if cur == "C" and nxt == "B":
                warnings.append(_v("S3", emp, day, "C→B 盡量避免"))

        for d in range(data.num_days - 1):
            if not _is_employed_on(data, emp, d + 1) or not _is_employed_on(data, emp, d + 2):
                continue
            cur = shifts[d] if d < len(shifts) else None
            nxt = shifts[d + 1] if d + 1 < len(shifts) else None
            if cur is None or nxt is None:
                continue
            check_transition(cur, nxt, d + 1)

        cur0 = shifts[0] if shifts else None
        if emp.id not in getattr(data, "hire_start", {}) and prev_day1 is not None and cur0 is not None:
            check_transition(prev_day1, cur0, 1)

    # S8: manager on A/B/C/D (backup) — warn per occurrence
    for emp in data.employees:
        if emp.role != "manager" or _exempt_manual(data, emp):
            continue
        for d in range(data.num_days):
            if not _is_employed_on(data, emp, d + 1):
                continue
            s = _shift_at(schedule, emp.id, d)
            if s in COVERAGE_BACKUP_SHIFTS:
                warnings.append(_v("S8", emp, d + 1, f"管理職備援排 {s}（建議上 M 班）"))

    # S9: 連休 2 次優先 — 僅 1 次連休者（建議 2 次）
    for emp in data.employees:
        if _ignored_night(data, emp) or _exempt_manual(data, emp) or _partial_month(data, emp) or _is_pt(emp):
            continue
        shifts = schedule.get(emp.id, [])
        row = [shifts[d] if d < len(shifts) else None for d in range(data.num_days)]
        runs, _ = count_off_blocks(row)
        if runs < 2:
            warnings.append(_v("S9", emp, None, f"連休 {runs} 次（建議 2 次）"))

    # S10: 白天班組合偏好（五六 2A2C/ABC、平日 ABC/避免4人；排除當日見習中人員）
    fri_sat = set(data.fridays) | set(data.saturdays)
    for d in range(data.num_days):
        day = d + 1
        s10_emps = [
            emp
            for emp in data.employees
            if _is_employed_on(data, emp, day) and not _is_trainee_on(data, emp, day)
        ]
        a = sum(1 for emp in s10_emps if _shift_at(schedule, emp.id, d) == "A")
        b = sum(1 for emp in s10_emps if _shift_at(schedule, emp.id, d) == "B")
        c = sum(1 for emp in s10_emps if _shift_at(schedule, emp.id, d) == "C")
        total_day = a + b + c
        if d in fri_sat:
            if total_day >= 4 and not (a == 2 and c == 2 and b == 0):
                warnings.append(_v("S10", None, day, "週五/六 4 人白天班建議排 2A 2C"))
            elif total_day == 3 and not (a == 1 and b == 1 and c == 1):
                warnings.append(_v("S10", None, day, "週五/六 3 人白天班建議排 1A 1B 1C"))
        else:
            if total_day >= 4:
                warnings.append(_v("S10", None, day, f"平日白天班達 {total_day} 人（建議避免 4 人）"))
            elif total_day == 3 and not (a == 1 and b == 1 and c == 1):
                warnings.append(_v("S10", None, day, "平日 3 人白天班建議排 1A 1B 1C"))

    # S12: PT 盡量避免上國定假日
    holidays = getattr(data, "national_holidays", {})
    if holidays:
        for emp in data.employees:
            if not _is_pt(emp) or _exempt_manual(data, emp):
                continue
            for day, hname in sorted(holidays.items()):
                if 1 <= day <= data.num_days and _is_employed_on(data, emp, day):
                    s = _shift_at(schedule, emp.id, day - 1)
                    if _is_work(s):
                        warnings.append(
                            _v("S12", emp, day, f"PT 排在國定假日（{hname}）上 {s} 班（建議避開）")
                        )

    # S13: 主會日店長盡量排 A 或 M
    meetings = getattr(data, "main_meetings", [])
    if meetings:
        for emp in data.employees:
            if emp.role != "manager" or _exempt_manual(data, emp):
                continue
            for day in sorted(set(meetings)):
                if 1 <= day <= data.num_days and _is_employed_on(data, emp, day):
                    s = _shift_at(schedule, emp.id, day - 1)
                    if s in ("B", "C", "D", "OFF"):
                        label = "休" if s == "OFF" else f"{s} 班"
                        warnings.append(
                            _v("S13", emp, day, f"主會日管理職排 {label}（建議排 A 或 M 班）")
                        )

    return warnings


def count_preferred_unsatisfied(data, schedule) -> int:
    count = 0
    for emp in data.employees:
        if _ignored_night(data, emp) or _exempt_manual(data, emp):
            continue
        if not emp.preferred_shift:
            continue
        for d in range(data.num_days):
            if not _is_employed_on(data, emp, d + 1):
                continue
            s = _shift_at(schedule, emp.id, d)
            if s is None or s in ("OFF", "SPECIAL"):
                continue
            if s != emp.preferred_shift:
                count += 1
    return count


def compute_fairness_spread(data, schedule) -> int:
    totals = []
    for emp in data.employees:
        if _ignored_night(data, emp) or _exempt_manual(data, emp) or _partial_month(data, emp) or _is_pt(emp):
            continue
        shifts = schedule.get(emp.id, [])
        totals.append(
            sum(
                1
                for d, s in enumerate(shifts)
                if _is_employed_on(data, emp, d + 1) and _is_work(s)
            )
        )
    if not totals:
        return 0
    return max(totals) - min(totals)


RULE_DESCRIPTIONS = {
    "H1": "每日班次覆蓋", "H2": "每週休 2 天", "H3": "週末休假限制（六+日=2）",
    "H4": "連續上班上限", "H5": "班次銜接禁止", "H6": "指定休假",
    "H7": "可用班次提醒（手動調整可略過）", "H8": "跨月班次銜接", "H9": "跨月週連續性",
    "H10": "一天一班", "H11": "D 班備援邏輯", "H12": "連休 1~2 次",
    "H13": "手動排班固定", "H14": "一天最多一個支援請求",
    "H15": "見習同行（見習生不能單獨卡班）",
    "H16": "PT 每週上班天數限制",
    "H17": "七休一（任意 7 天至少 1 天休假，請假不計入）",
    "S1": "避免連續 5 天上班", "S2": "B→A 盡量避免", "S3": "C→B 盡量避免",
    "S5": "偏好班次", "S6": "公平分配",
    "S7": "D 班備援最小化（已併入 H7）", "S8": "管理職備援最小化",
    "S9": "連休 2 次優先", "S10": "五六2A2C/ABC＋平日ABC、避免4人",
    "S11": "PT 少排優先",
    "S12": "PT 避免上國定假日",
    "S13": "主會日店長優先排 A/M",
}
