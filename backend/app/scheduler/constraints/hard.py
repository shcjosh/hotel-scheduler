ALL_SHIFTS = ["A", "B", "C", "D", "M", "OFF", "SPECIAL"]
WORK_SHIFTS = ["A", "B", "C", "D", "M"]
COVERAGE_BACKUP_SHIFTS = ["A", "B", "C", "D"]
REST_SHIFTS = ["OFF", "SPECIAL"]


def _is_manual(emp) -> bool:
    return getattr(emp, "scheduling_mode", "auto") == "manual"


def _is_pt(emp) -> bool:
    return getattr(emp, "role", None) == "pt"


def _is_trainee(emp) -> bool:
    return bool(getattr(emp, "is_trainee", False)) or getattr(emp, "role", None) == "trainee"


def _is_trainee_on(data, emp, day: int) -> bool:
    """day 為 1-based 日期；判斷員工在該日是否仍處於見習中（含 trainee_end_date 當天）。"""
    if not _is_trainee(emp):
        return False
    end = getattr(emp, "trainee_end_date", None)
    if not end:
        return True
    iso = f"{data.year:04d}-{data.month:02d}-{day:02d}"
    return iso <= end


def pt_allowed_shifts_on(emp, weekday: int) -> set[str]:
    """PT 在指定星期幾（0=週一..6=週日）可上班班次集合（排除 D）。"""
    ws = getattr(emp, "weekday_shifts", None)
    if ws is not None:
        return set(ws.get(weekday, [])) - {"D"}
    return set(emp.available_shifts) - {"D"}


def _is_partial_month(data, emp) -> bool:
    """月中到職或月中離職：該員本月在職天數不完整。"""
    return (
        emp.id in getattr(data, "resign_cutoff", {})
        or emp.id in getattr(data, "hire_start", {})
    )


def _is_employed_day(data, emp, day: int) -> bool:
    """day 為 1-based 日期；判斷員工當日是否在職。"""
    first = getattr(data, "hire_start", {}).get(emp.id, 1)
    last = getattr(data, "resign_cutoff", {}).get(emp.id, data.num_days)
    return first <= day <= last


def _rule_enabled(data, emp, rule):
    """手動排班員工（含大夜專職與手動 PT 等）豁免所有個人規則（H2/H3/H4/H8/H9/H12/H17）；
    其已輸入的格位由 H13 固定，仍計入當日 H1 覆蓋人數與 H15 同行資格（PT 不含同行）。

    自動 PT 豁免正職休假規則 H2/H3/H9/H12（改由 H16 約束每週上班天數），保留 H4/H8/H17。

    月中到職／離職員工同理：非在職日固定不排班，其週休/連休計數已不完整，
    故不套用 H2/H3/H4/H12/H17（含依 H2 的 H9）；月中到職另跳過 H8 跨月銜接。"""
    if _is_manual(emp):
        return False
    if _is_pt(emp) and rule in ("H2", "H3", "H12"):
        return False
    if rule in ("H2", "H3", "H4", "H12", "H17") and _is_partial_month(data, emp):
        return False
    if rule == "H8" and emp.id in getattr(data, "hire_start", {}):
        return False
    return True


def _is_ignored_night(data, i):
    emp = data.employees[i]
    return emp.role == "night" and emp.id in getattr(data, "night_ignore_all", set())


def add_h1_daily_coverage(model, x, data, fixed, require_min=True):
    n = len(data.employees)
    for d in range(data.num_days):
        day = d + 1
        a = [x[i][d]["A"] for i in range(n)]
        c = [x[i][d]["C"] for i in range(n)]
        b = [x[i][d]["B"] for i in range(n)]
        dd = [x[i][d]["D"] for i in range(n) if not _is_ignored_night(data, i)]
        if require_min and not data.is_external(day, "A"):
            model.Add(sum(a) >= 1)
        model.Add(sum(a) <= 2)
        if require_min and not data.is_external(day, "C"):
            model.Add(sum(c) >= 1)
        model.Add(sum(c) <= 2)
        model.Add(sum(b) <= 1)
        if dd:
            model.Add(sum(dd) <= 1)


def add_h2_weekly_off_days(model, x, data, fixed):
    n = len(data.employees)
    for w in data.weeks[1:]:
        for i in range(n):
            if not _rule_enabled(data, data.employees[i], "H2"):
                continue
            off_sum = sum(x[i][d]["OFF"] for d in w)
            if len(w) >= 5:
                model.Add(off_sum == 2)
            else:
                model.Add(off_sum <= 2)


def add_h3_weekend_limit(model, x, data, fixed):
    n = len(data.employees)
    for i in range(n):
        emp = data.employees[i]
        if not _rule_enabled(data, emp, "H3"):
            continue
        sat_off = sum(x[i][d]["OFF"] for d in data.saturdays)
        sun_off = sum(x[i][d]["OFF"] for d in data.sundays)
        if emp.role == "night":
            model.Add(sat_off + sun_off <= 2)
        else:
            model.Add(sat_off + sun_off == 2)


def add_h4_max_consecutive_work(model, x, data, fixed):
    n = len(data.employees)
    for i in range(n):
        if not _rule_enabled(data, data.employees[i], "H4"):
            continue
        for d in range(data.num_days - 5):
            rest = sum(
                x[i][d + k]["OFF"] + x[i][d + k]["SPECIAL"] for k in range(6)
            )
            model.Add(rest >= 1)


def add_h5_shift_transition_hard(model, x, data, fixed):
    n = len(data.employees)
    for i in range(n):
        if _is_manual(data.employees[i]):
            continue
        for d in range(data.num_days - 1):
            model.Add(x[i][d]["C"] + x[i][d + 1]["A"] <= 1)
            model.Add(x[i][d]["D"] + x[i][d + 1]["A"] <= 1)
            model.Add(x[i][d]["D"] + x[i][d + 1]["C"] <= 1)
            model.Add(x[i][d]["D"] + x[i][d + 1]["M"] <= 1)


def add_h6_designated_off(model, x, data, fixed):
    idx = data.emp_index()
    for emp_id, days in data.designated_off_days.items():
        i = idx.get(emp_id)
        if i is None or _is_manual(data.employees[i]):
            continue
        for day in days:
            model.Add(x[i][day - 1]["OFF"] == 1)


def add_h7_available_shifts(model, x, data, fixed):
    """H7：自動排班員工只能排「已勾選的可上班班次 ∪ OFF」。

    v1.4.0：D 班不納入一般自動排班，僅於 D 班備援日由 H11/fixed 鎖定為 D；
    非備援日一律禁止自動排 D。手動排班員工由 H13 固定格位，豁免 H7。
    PT 依當日星期幾查詢 `weekday_shifts`（且一律排除 D）。
    """
    for i, emp in enumerate(data.employees):
        if _is_manual(emp):
            continue
        is_pt = _is_pt(emp)
        base_avail = set(emp.available_shifts) - {"D"}
        for d in range(data.num_days):
            if (i, d) in fixed:
                continue
            avail = (
                pt_allowed_shifts_on(emp, data.dates[d].weekday())
                if is_pt
                else base_avail
            )
            allowed = avail | {"OFF"}
            for s in ALL_SHIFTS:
                if s not in allowed:
                    model.Add(x[i][d][s] == 0)


def _prev_shift(prev_list, j):
    if not prev_list or j > len(prev_list):
        return None
    return prev_list[-j]


def _prev_is_rest(prev_list, j):
    s = _prev_shift(prev_list, j)
    return 1 if s in ("OFF", "SPECIAL") else 0


def add_h8_cross_month_transition(model, x, data, fixed):
    idx = data.emp_index()
    for emp in data.employees:
        if not _rule_enabled(data, emp, "H8"):
            continue
        i = idx[emp.id]
        prev = data.previous_month.get(emp.id)

        prev_day1 = _prev_shift(prev, 1) if prev else None
        if prev_day1 == "C":
            model.Add(x[i][0]["A"] == 0)
        elif prev_day1 == "D":
            model.Add(x[i][0]["A"] == 0)
            model.Add(x[i][0]["C"] == 0)
            model.Add(x[i][0]["M"] == 0)

        if not prev:
            continue
        for start in range(-5, 0):
            prev_rest = 0
            unknown = False
            for off in range(start, 0):
                j = -off
                s = _prev_shift(prev, j)
                if s is None and _is_pt(emp):
                    s = "OFF"
                if s is None:
                    unknown = True
                    break
                if s in ("OFF", "SPECIAL"):
                    prev_rest += 1
            if unknown or prev_rest >= 1:
                continue
            curr_days = [o for o in range(start, start + 6) if o >= 0]
            if not curr_days:
                continue
            model.Add(
                sum(x[i][o]["OFF"] + x[i][o]["SPECIAL"] for o in curr_days) >= 1
            )


def add_h9_cross_month_week(model, x, data, fixed):
    if not data.weeks:
        return
    idx = data.emp_index()
    w0 = data.weeks[0]
    weekday_day1 = data.dates[0].weekday()  # 0=週一 .. 6=週日
    for emp in data.employees:
        i = idx[emp.id]
        if not _rule_enabled(data, emp, "H2"):
            continue
        prev = data.previous_month.get(emp.id)
        off_sum = sum(x[i][d]["OFF"] for d in w0)
        if prev and weekday_day1 > 0:
            # 跨月週（週一制）屬於上月的天數 = weekday_day1，最多 6 天。
            # 「本月 1 日為週日」時需要第 6 天（上月的週一）；缺資料則退回 H2 式判斷。
            prev_off = 0
            unknown = False
            for j in range(1, min(weekday_day1, 6) + 1):
                s = _prev_shift(prev, j)
                if s is None:
                    unknown = True
                    break
                if s == "OFF":
                    prev_off += 1
            if not unknown:
                model.Add(off_sum == max(0, 2 - prev_off))
                continue
        if len(w0) >= 5:
            model.Add(off_sum == 2)
        else:
            model.Add(off_sum <= 2)


def add_h10_one_shift_per_day(model, x, data, fixed):
    n = len(data.employees)
    for i in range(n):
        for d in range(data.num_days):
            model.Add(sum(x[i][d][s] for s in ALL_SHIFTS) == 1)


def add_h11_d_backup(model, x, data, fixed, require_c_coverage=True):
    idx = data.emp_index()
    n = len(data.employees)
    for day, emp_id in data.d_backup_assignments.items():
        i = idx.get(emp_id)
        if i is None:
            continue
        d = day - 1
        model.Add(x[i][d]["D"] == 1)
        if require_c_coverage and not data.is_external(day, "C"):
            others = [k for k in range(n) if k != i]
            if others:
                model.Add(sum(x[k][d]["C"] for k in others) >= 1)


def build_off_block_counters(model, x, i, num_days):
    """Return the counted_end BoolVars for employee i.

    A 連休 = a maximal run of non-work days (OFF + SPECIAL) with length >=2 that
    contains at least one OFF. counted_end[d] == 1 iff such a block ends at day d.
    """
    nw = [x[i][d]["OFF"] + x[i][d]["SPECIAL"] for d in range(num_days)]

    seen_off = []
    for d in range(num_days):
        so = model.NewBoolVar(f"h12_so_{i}_{d}")
        model.Add(so <= nw[d])
        model.Add(so >= x[i][d]["OFF"])
        if d == 0:
            model.Add(so <= x[i][d]["OFF"])
        else:
            model.Add(so >= seen_off[d - 1] + nw[d] - 1)
            model.Add(so <= x[i][d]["OFF"] + seen_off[d - 1])
        seen_off.append(so)

    counted_end = []
    for d in range(num_days):
        ce = model.NewBoolVar(f"h12_ce_{i}_{d}")
        is_end = 1 if d == num_days - 1 else (1 - nw[d + 1])
        has_prev = 0 if d == 0 else nw[d - 1]
        model.Add(ce <= nw[d])
        model.Add(ce <= is_end)
        model.Add(ce <= has_prev)
        model.Add(ce <= seen_off[d])
        model.Add(ce >= nw[d] + is_end + has_prev + seen_off[d] - 3)
        counted_end.append(ce)
    return counted_end


def add_h12_consecutive_off(model, x, data, fixed):
    """H12: 每人每月「1~2 次」連休。"""
    n = len(data.employees)
    for i in range(n):
        if not _rule_enabled(data, data.employees[i], "H12"):
            continue
        counted_end = build_off_block_counters(model, x, i, data.num_days)
        model.Add(sum(counted_end) >= 1)
        model.Add(sum(counted_end) <= 2)


def add_h13_night_manual(model, x, data, fixed):
    """H13：手動排班員工（含大夜專職與其他 manual 員工）固定使用已輸入班別，未輸入日視為 OFF。"""
    manual_all = getattr(data, "manual_schedule", {})
    night_all = getattr(data, "night_schedule", {})
    for i, emp in enumerate(data.employees):
        if not _is_manual(emp):
            continue
        sched = manual_all.get(emp.id)
        if sched is None:
            sched = night_all.get(emp.id, {})
        special = set(data.special_leaves.get(emp.id, []))
        for d in range(data.num_days):
            day = d + 1
            if not _is_employed_day(data, emp, day):
                shift = "OFF"
            else:
                shift = sched.get(day)
                if shift not in ALL_SHIFTS:
                    shift = "SPECIAL" if day in special else "OFF"
            model.Add(x[i][d][shift] == 1)


def add_h15_trainee_mentor(model, x, data, fixed):
    """H15 見習同行：見習生不能單獨卡班（依每日見習狀態判定）。

    - A 班：同日 A 班需有非見習人員（A 07:30-15:30 的上午無人重疊）。
    - C 班：同日 C 班需有非見習人員（C 15:30-23:30 的晚間無人重疊）。
    - B 班：B 11:30-19:30 與 A（至 15:30）及 C（15:30 起）重疊，
      因此同日 A、C 都要有非見習人員；B 本身仍維持最多 1 人。
    - 當日非見習、非 PT 之本館員工（含手動一般人員）皆具同行資格；見習中人員、PT、二館支援（tag）與房務不具帶人資格。
    """
    for d in range(data.num_days):
        day = d + 1
        day_trainees = [
            i
            for i, emp in enumerate(data.employees)
            if _is_trainee_on(data, emp, day) and not _is_manual(emp)
        ]
        if not day_trainees:
            continue
        day_mentors = [
            j
            for j, emp in enumerate(data.employees)
            if not _is_trainee_on(data, emp, day) and emp.role != "pt"
        ]
        mentor_a = sum(x[j][d]["A"] for j in day_mentors)
        mentor_c = sum(x[j][d]["C"] for j in day_mentors)
        for i in day_trainees:
            model.Add(x[i][d]["A"] <= mentor_a)
            model.Add(x[i][d]["C"] <= mentor_c)
            model.Add(x[i][d]["B"] <= mentor_a)
            model.Add(x[i][d]["B"] <= mentor_c)


def add_manager_backup_cap(model, x, data, fixed):
    """店長（管理職）每月排 A/C 的格數上限（每位管理職各自計算）。

    由每月設定 `manager_backup_cap:{y}:{m}` 帶入；None 表示不限制。
    超過上限的缺口會使求解失敗，再由 solve 路由自動轉為支援請求。
    """
    cap = getattr(data, "manager_backup_cap", None)
    if cap is None:
        return
    for i, emp in enumerate(data.employees):
        if emp.role != "manager" or _is_manual(emp):
            continue
        model.Add(
            sum(x[i][d]["A"] + x[i][d]["C"] for d in range(data.num_days)) <= cap
        )


def add_resign_cutoff(model, x, data, fixed):
    """月中到職／離職：到職日之前與最後上班日之後的格位固定為 OFF（不排班）。"""
    hire_start = getattr(data, "hire_start", {})
    resign_cutoff = getattr(data, "resign_cutoff", {})
    for i, emp in enumerate(data.employees):
        first = hire_start.get(emp.id)
        if first is not None:
            for d in range(0, min(first - 1, data.num_days)):
                model.Add(x[i][d]["OFF"] == 1)
        last = resign_cutoff.get(emp.id)
        if last is not None:
            for d in range(max(last, 0), data.num_days):
                model.Add(x[i][d]["OFF"] == 1)


def add_h16_pt_weekly_days(model, x, data, fixed):
    """H16：自動排班 PT 每週上班天數上下限（週一～週日，跨月週累計上月天數）。"""
    weekday_day1 = data.dates[0].weekday()  # 0=週一 .. 6=週日
    for i, emp in enumerate(data.employees):
        if not _is_pt(emp) or _is_manual(emp):
            continue
        min_d = getattr(emp, "weekly_work_days_min", None)
        max_d = getattr(emp, "weekly_work_days_max", None)
        if min_d is None and max_d is None:
            continue

        designated = set(data.designated_off_days.get(emp.id, []))
        special = set(data.special_leaves.get(emp.id, []))
        partial_month = _is_partial_month(data, emp)

        for w_i, w in enumerate(data.weeks):
            work_sum = sum(x[i][d][s] for d in w for s in WORK_SHIFTS)
            possible_curr = sum(
                1
                for d in w
                if _is_employed_day(data, emp, d + 1)
                and (d + 1) not in designated
                and (d + 1) not in special
                and len(pt_allowed_shifts_on(emp, data.dates[d].weekday())) > 0
            )

            if w_i == 0 and weekday_day1 > 0:
                prev = data.previous_month.get(emp.id)
                has_prev = prev is not None
                prev_work = (
                    sum(
                        1
                        for j in range(1, min(weekday_day1, 6) + 1)
                        if _prev_shift(prev, j) in WORK_SHIFTS
                    )
                    if has_prev
                    else 0
                )
                cap = (
                    max(0, max_d - prev_work)
                    if (max_d is not None and has_prev)
                    else max_d
                )
                if cap is not None:
                    model.Add(work_sum <= cap)
                if min_d is not None and not partial_month and has_prev:
                    need = max(0, min_d - prev_work)
                    eff_min = min(need, possible_curr)
                    if cap is not None:
                        eff_min = min(eff_min, cap)
                    if eff_min > 0:
                        model.Add(work_sum >= eff_min)
            elif len(w) == 7:
                if max_d is not None:
                    model.Add(work_sum <= max_d)
                if min_d is not None and not partial_month:
                    eff_min = min(min_d, possible_curr)
                    if max_d is not None:
                        eff_min = min(eff_min, max_d)
                    if eff_min > 0:
                        model.Add(work_sum >= eff_min)
            else:
                if max_d is not None:
                    model.Add(work_sum <= max_d)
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
                    if eff_min > 0:
                        model.Add(work_sum >= eff_min)


def add_h17_seven_day_off(model, x, data, fixed):
    """H17：七休一（任意連續 7 天內至少 1 天休假 OFF；所有請假 SPECIAL 皆不計入，含跨月）。"""
    for i, emp in enumerate(data.employees):
        if not _rule_enabled(data, emp, "H17"):
            continue
        for d in range(data.num_days - 6):
            model.Add(sum(x[i][d + k]["OFF"] for k in range(7)) >= 1)

        if not _rule_enabled(data, emp, "H8"):
            continue
        prev = data.previous_month.get(emp.id)
        if not prev:
            continue
        for start in range(-6, 0):
            prev_off = 0
            unknown = False
            for off in range(start, 0):
                j = -off
                s = _prev_shift(prev, j)
                if s is None and _is_pt(emp):
                    s = "OFF"
                if s is None:
                    unknown = True
                    break
                if s == "OFF":
                    prev_off += 1
            if unknown or prev_off >= 1:
                continue
            curr_days = [o for o in range(start, start + 7) if 0 <= o < data.num_days]
            if curr_days:
                model.Add(sum(x[i][o]["OFF"] for o in curr_days) >= 1)


CONSTRAINT_FUNCTIONS = [
    ("H1", add_h1_daily_coverage),
    ("H2", add_h2_weekly_off_days),
    ("H3", add_h3_weekend_limit),
    ("H4", add_h4_max_consecutive_work),
    ("H5", add_h5_shift_transition_hard),
    ("H6", add_h6_designated_off),
    ("H7", add_h7_available_shifts),
    ("H8", add_h8_cross_month_transition),
    ("H9", add_h9_cross_month_week),
    ("H10", add_h10_one_shift_per_day),
    ("H11", add_h11_d_backup),
    ("H12", add_h12_consecutive_off),
    ("H13", add_h13_night_manual),
    ("H15", add_h15_trainee_mentor),
    ("H16", add_h16_pt_weekly_days),
    ("H17", add_h17_seven_day_off),
    ("MCAP", add_manager_backup_cap),
    ("RESIGN", add_resign_cutoff),
]
