from app.scheduler.constraints.hard import _is_trainee_on


def _is_trainee_any_day(data, emp) -> bool:
    return any(
        data.is_employed_on(emp.id, d + 1) and _is_trainee_on(data, emp, d + 1)
        for d in range(data.num_days)
    )


def _is_solo_any_day(data, emp) -> bool:
    return any(
        data.is_employed_on(emp.id, d + 1) and not _is_trainee_on(data, emp, d + 1)
        for d in range(data.num_days)
    )


def day_in(emp_id, day, mapping):
    return day in mapping.get(emp_id, [])


def _mandatory_weekend_off(data, emp_id) -> int:
    """Minimum weekend OFF days an employee must take to satisfy H2 (2 OFF/week).

    If an employee has many weekday leaves (special/designated), the weekly 2-OFF
    requirement may force them to rest on weekends, potentially violating H3.
    """
    special = set(data.special_leaves.get(emp_id, []))
    designated = set(data.designated_off_days.get(emp_id, []))
    mandatory = 0
    for week in data.weeks:
        if len(week) < 5:
            continue
        designated_in_week = 0
        weekday_free = 0
        for d in week:
            day = d + 1
            if data.dates[d].weekday() >= 5:
                continue
            if day in designated:
                designated_in_week += 1
                continue
            if day in special:
                continue
            weekday_free += 1
        need = 2 - designated_in_week
        if need > 0 and weekday_free < need:
            mandatory += need - weekday_free
    return mandatory


def _weekly_off_shortage(data, emp_id) -> list[dict]:
    """Find full weeks where the employee cannot take the required 2 OFF days.

    Special leave (SPECIAL) does not count toward H2's weekly 2 OFF, so if an
    employee takes special leave for (nearly) a whole week they have no days left
    to rest, violating H2. Returns [{days, shortage}] for each conflicting week.
    """
    special = set(data.special_leaves.get(emp_id, []))
    designated = set(data.designated_off_days.get(emp_id, []))
    backup_days = {day for day, eid in data.d_backup_assignments.items() if eid == emp_id}

    issues = []
    for week in data.weeks:
        if len(week) < 5:
            continue
        designated_in_week = 0
        free = 0
        for d in week:
            day = d + 1
            if day in designated:
                designated_in_week += 1
                continue
            if day in special or day in backup_days:
                continue
            free += 1
        need = 2 - designated_in_week
        if need > free:
            issues.append({
                "days": [d + 1 for d in week],
                "shortage": need - free,
            })
    return issues


def _is_partial_month(data, emp) -> bool:
    return (
        emp.id in getattr(data, "resign_cutoff", {})
        or emp.id in getattr(data, "hire_start", {})
    )


def _h9_cross_month_off(data, emp) -> dict | None:
    """H9：跨月週（週一制）的休假日數是否還有調整空間。

    solver 的 H9 只套用在非手動、非月中到職/離職員工（hard._rule_enabled），
    這裡必須用同一範圍，避免把不會造成求解失敗的情境報成原因。
    """
    if getattr(emp, "scheduling_mode", "auto") == "manual" or _is_partial_month(data, emp):
        return None
    if not data.weeks:
        return None
    weekday_day1 = data.dates[0].weekday()
    if weekday_day1 <= 0:
        return None
    prev = data.previous_month.get(emp.id)
    if not prev:
        return None

    prev_off = 0
    for j in range(1, min(weekday_day1, 6) + 1):
        s = prev[-j] if j <= len(prev) else None
        if s is None:
            # 舊資料缺 day_6：solver 會退回 H2 式判斷，H9 不成立。
            return None
        if s == "OFF":
            prev_off += 1

    w0 = data.weeks[0]
    if not w0:
        return None
    w0_days = {d + 1 for d in w0}
    designated = set(data.designated_off_days.get(emp.id, [])) & w0_days
    special = set(data.special_leaves.get(emp.id, [])) & w0_days
    forced_off = len(designated)
    max_possible_off = forced_off + len(w0_days - designated - special)
    target = max(0, 2 - prev_off)
    first, last = min(w0_days), max(w0_days)

    if target > max_possible_off:
        return _cause(
            "h9_cross_month_off",
            "critical",
            (
                f"{emp.name} 跨月週（{data.month}/{first}~{data.month}/{last}）"
                f"依上月已休 {prev_off} 天，本月仍需休 {target} 天，"
                f"但扣除指定休假／請假後最多只能休 {max_possible_off} 天（H9）"
            ),
            "調整上月最後一週的休假，或把本月跨月週的請假／指定休假移到其他週",
        )
    if forced_off > target:
        return _cause(
            "h9_cross_month_off",
            "critical",
            (
                f"{emp.name} 跨月週依上月已休 {prev_off} 天，本月應再休 {target} 天，"
                f"但指定休假已有 {forced_off} 天，無法再減少（H9）"
            ),
            "取消部分指定休假，或調整上月最後一週的休假天數",
        )
    return None


def _h17_seven_day_off_conflicts(data, emp) -> dict | None:
    """H17：連續 7 天都被請假／D 備援或上月非 OFF 班別占滿，沒有任何一天可排 OFF。"""
    if getattr(emp, "scheduling_mode", "auto") == "manual" or _is_partial_month(data, emp):
        return None
    special = set(data.special_leaves.get(emp.id, []))
    backup_days = {day for day, eid in data.d_backup_assignments.items() if eid == emp.id}
    prev = data.previous_month.get(emp.id)
    is_pt = emp.role == "pt"

    for start in range(-6, data.num_days - 6):
        forced_non_off = True
        for off in range(start, start + 7):
            if off < 0:
                s = prev[-(-off)] if prev and -off <= len(prev) else None
                if s is None and is_pt and prev is not None:
                    s = "OFF"
                if s is None or s == "OFF":
                    forced_non_off = False
                    break
            else:
                day = off + 1
                if day not in special and day not in backup_days:
                    forced_non_off = False
                    break
        if forced_non_off:
            if start < 0:
                span = f"跨月至 {data.month}/{start + 7}"
            else:
                span = f"{data.month}/{start + 1}~{data.month}/{start + 7}"
            return _cause(
                "seven_day_off_conflict",
                "critical",
                f"{emp.name} {span} 連續 7 天無法排休假 OFF（請假／特休／公假／病假皆不計入七休一，H17）",
                "將期間內至少 1 天改為休假（一般休或指定休假），或調整跨月銜接／請假日期",
            )
    return None


def diagnose_detailed(data):
    """Return structured diagnostics: {likely_causes, constraint_analysis}."""
    causes = []
    idx = data.emp_index()
    auto_emps = [e for e in data.employees if getattr(e, "scheduling_mode", "auto") == "auto"]
    solo_capable = [e for e in auto_emps if _is_solo_any_day(data, e)]
    mentors = [e for e in auto_emps if _is_solo_any_day(data, e) and e.role != "pt"]
    a_capable = [e for e in solo_capable if "A" in e.available_shifts]
    c_capable = [e for e in solo_capable if "C" in e.available_shifts]
    mentor_a = [e for e in mentors if "A" in e.available_shifts]
    mentor_c = [e for e in mentors if "C" in e.available_shifts]
    non_night = auto_emps
    trainees = [e for e in auto_emps if _is_trainee_any_day(data, e)]

    if len(a_capable) < 1:
        causes.append(_cause("coverage_gap", "critical",
            "無可獨立上 A 班的非見習自動排班員工（見習生需有人帶，不能單獨卡 A 班）",
            "新增或勾選可上 A 班的一般櫃台或管理職"))
    if len(c_capable) < 1:
        causes.append(_cause("coverage_gap", "critical",
            "無可獨立上 C 班的非見習自動排班員工（見習生需有人帶，不能單獨卡 C 班）",
            "新增或勾選可上 C 班的自動排班員工"))

    # H15：見習生需要非見習且非 PT 人員同行；若某天可帶人的 A/C 人力不足，直接指出原因。
    if trainees and (not mentor_a or not mentor_c):
        causes.append(_cause("trainee_mentor_gap", "critical",
            "見習生需要非見習、非 PT 的正職或管理職同行，目前缺少可帶 A 或 C 班的導師人力（H15）",
            "新增或勾選可上 A/C 班的一般櫃台或管理職"))
    elif trainees and mentor_a and mentor_c:
        manual_all = getattr(data, "manual_schedule", {})
        manual_mentors = [
            e for e in data.employees
            if getattr(e, "scheduling_mode", "auto") == "manual" and e.role != "pt"
        ]
        shortage_days = []
        for d in range(data.num_days):
            day = d + 1
            if not any(
                data.is_employed_on(e.id, day) and _is_trainee_on(data, e, day)
                for e in trainees
            ):
                continue

            def available(emp):
                return (
                    day not in data.designated_off_days.get(emp.id, [])
                    and day not in data.special_leaves.get(emp.id, [])
                    and getattr(data, "hire_start", {}).get(emp.id, 1)
                    <= day
                    <= data.resign_cutoff.get(emp.id, data.num_days)
                    and not _is_trainee_on(data, emp, day)
                )

            day_a = [e for e in mentor_a if available(e)] + [
                e
                for e in manual_mentors
                if data.is_employed_on(e.id, day)
                and not _is_trainee_on(data, e, day)
                and manual_all.get(e.id, {}).get(day) == "A"
            ]
            day_c = [e for e in mentor_c if available(e)] + [
                e
                for e in manual_mentors
                if data.is_employed_on(e.id, day)
                and not _is_trainee_on(data, e, day)
                and manual_all.get(e.id, {}).get(day) == "C"
            ]
            day_mentors = {e.id for e in day_a} | {e.id for e in day_c}
            if not day_a or not day_c or len(day_mentors) < 2:
                shortage_days.append(day)
        if shortage_days:
            shown = "、".join(str(d) for d in shortage_days[:5])
            more = "" if len(shortage_days) <= 5 else f" 等 {len(shortage_days)} 天"
            causes.append(_cause("trainee_mentor_gap", "critical",
                f"見習同行人力不足（{data.month}/{shown}{more}）：這些日期缺少可帶人的 A 或 C 班非見習人員（H15）",
                "調整這些日期的休假，或新增可上 A/C 的非見習員工"))

    # capacity: auto work slots per week <= 35 (5/day * 7); 正職每週 5 天，PT 計入每週最少上班天數
    est_slots = sum(
        (getattr(e, "weekly_work_days_min", None) or 0) if e.role == "pt" else 5
        for e in auto_emps
    )
    if est_slots > 35:
        causes.append(_cause("over_capacity", "critical",
            f"自動排班每週最低工班需求約 {est_slots} 班，超過每日上班上限（A2+B1+C2=5/天，每週上限 35 班）",
            "減少自動排班員工人數、調降 PT 每週最少天數，或將部分員工切換為手動模式"))

    for emp in auto_emps:
        if emp.role == "pt":
            continue
        days = data.designated_off_days.get(emp.id, [])
        if len(days) > 2:
            causes.append(_cause("designated_over_limit", "warning",
                f"{emp.name} 指定休假 {len(days)} 天（每月最多 2 天）",
                f"將指定休假減至 2 天：{days}"))

    # H9：跨月週可休天數不足，或指定休假超過上月留下來的應休額度
    for emp in auto_emps:
        if emp.role == "pt":
            continue
        cause = _h9_cross_month_off(data, emp)
        if cause:
            causes.append(cause)

    # H3 weekend-off conflict: too many weekday leaves force weekend rest
    for emp in auto_emps:
        if emp.role == "pt" or _is_partial_month(data, emp):
            continue
        mandatory = _mandatory_weekend_off(data, emp.id)
        if mandatory > 2:
            causes.append(_cause("leave_weekend_conflict", "critical",
                f"{emp.name} 平日請假過多，被迫週末休假 {mandatory} 天（H3 週六+週日加總應為 2 天）",
                "減少平日請假，或將部分請假改到週末/特休"))

    # H2 weekly-off shortage: special leave covering a whole week leaves no OFF
    for emp in auto_emps:
        if emp.role == "pt" or _is_partial_month(data, emp):
            continue
        for issue in _weekly_off_shortage(data, emp.id):
            days = issue["days"]
            first, last = days[0], days[-1]
            causes.append(_cause("weekly_off_shortage", "critical",
                f"{emp.name} 特休涵蓋 {data.month}/{first}~{data.month}/{last} 整個完整週，該週無足夠天數排一般休（H2 每週需 2 天，特休不計入）",
                "將該週其中 2 天改為指定休假（即可連休），或把部分特休挪到其他週"))

    # H17 seven-day-off conflict: 7 consecutive days forced non-OFF (leave doesn't count)
    for emp in auto_emps:
        cause = _h17_seven_day_off_conflicts(data, emp)
        if cause:
            causes.append(cause)

    manual_all = getattr(data, "manual_schedule", {})
    for day, emp_id in data.d_backup_assignments.items():
        i = idx.get(emp_id)
        if i is None:
            causes.append(_cause("d_backup_gap", "critical",
                f"{day} 號備援日指派員工不存在", "重新指派備援人員"))
            continue
        if data.is_external(day, "C"):
            continue
        manual_c = any(
            e.id != emp_id
            and getattr(e, "scheduling_mode", "auto") == "manual"
            and not _is_trainee_on(data, e, day)
            and manual_all.get(e.id, {}).get(day) == "C"
            for e in data.employees
        )
        if manual_c:
            continue
        candidates = [
            e for e in auto_emps
            if e.id != emp_id and "C" in e.available_shifts and not _is_trainee_on(data, e, day)
        ]
        fixed = [e.name for e in candidates if day in data.special_leaves.get(e.id, []) or day in data.designated_off_days.get(e.id, [])]
        if len(candidates) - len(fixed) < 1:
            causes.append(_cause("d_backup_gap", "critical",
                f"{day} 號備援日無其他員工可遞補 C 班（可上 C 者：{[e.name for e in candidates]}，當天固定休：{fixed}）",
                "調整該日其他人的休假，或增加可上 C 班的員工"))

    for day, reason in data.d_backup_unfillable.items():
        causes.append({
            **_cause("d_backup_unfillable", "critical",
                f"{data.month}/{day} D 班備援無法指派：{reason}",
                "勾選其他自動排班人員的 D 班，或略過此備援日"),
            "day": day,
        })

    for emp in auto_emps:
        if emp.id in getattr(data, "hire_start", {}):
            continue
        prev = data.previous_month.get(emp.id)
        if not prev:
            continue
        prev_day1 = prev[-1]
        forced = []
        if day_in(emp.id, 1, data.designated_off_days):
            forced.append("OFF")
        if day_in(emp.id, 1, data.special_leaves):
            forced.append("SPECIAL")
        if data.d_backup_assignments.get(1) == emp.id:
            forced.append("D")
        if not forced:
            continue
        if prev_day1 == "C" and "A" in forced:
            causes.append(_cause("cross_month_conflict", "critical",
                f"{emp.name} 上月末 C 班，本月 1 號固定為 {forced}（與 C→A 禁止衝突）",
                "調整上月末班次或本月 1 號的固定休假"))
        if prev_day1 == "D" and ("A" in forced or "C" in forced):
            causes.append(_cause("cross_month_conflict", "critical",
                f"{emp.name} 上月末 D 班，本月 1 號固定為 {forced}（與 D→A/D→C 禁止衝突）",
                "調整上月末班次或本月 1 號的固定休假"))

    # night violations
    night_partial = {}
    for emp in data.employees:
        if emp.role != "night":
            continue
        nights = data.night_schedule.get(emp.id, {})
        night_partial[emp.id] = [nights.get(d + 1, "OFF") for d in range(data.num_days)]
    if night_partial:
        import dataclasses
        from app.scheduler import validator
        night_data = dataclasses.replace(data, employees=[e for e in data.employees if e.role == "night"])
        for v in validator.validate(night_data, night_partial):
            if v["rule"] in ("H2", "H3", "H4", "H12"):
                causes.append(_cause("night_violation", "warning",
                    f"大夜 {v['message']}", "至大夜班表頁面調整大夜班次"))

    if not causes:
        causes.append(_cause("unknown", "warning",
            "無法自動定位衝突原因，請檢查約束組合",
            "嘗試放寬指定休假/特休/備援指示後重新求解"))

    return {
        "likely_causes": causes,
        "constraint_analysis": {
            "employee_count": len(data.employees),
            "non_night_count": len(non_night),
            "a_capable": len(a_capable),
            "c_capable": len(c_capable),
            "night_count": len([e for e in data.employees if e.role == "night"]),
            "cd_backup_count": len([e for e in data.employees if e.role == "cd_backup"]),
            "trainee_count": len(trainees),
            "pt_count": len([e for e in data.employees if e.role == "pt"]),
        },
    }


def _cause(ctype, severity, message, suggestion):
    return {
        "type": ctype,
        "severity": severity,
        "message": message,
        "suggestion": suggestion,
    }
