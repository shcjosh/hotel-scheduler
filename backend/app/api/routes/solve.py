from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.schemas.solve import SolveRequest, SolveResponse
from app.scheduler import data_loader, engine
from app.scheduler.constraints.hard import _is_trainee_on
from app.services import schedule_service, snapshot_service, stats_service, status_service, support_service

router = APIRouter()


def _source_for(emp, day, shift, data) -> str:
    if emp.scheduling_mode == "manual":
        return "night_input" if emp.role == "night" else "manual"
    if day in data.designated_off_days.get(emp.id, []):
        return "designated"
    if day in data.special_leaves.get(emp.id, []):
        return "special"
    if data.d_backup_assignments.get(day) == emp.id:
        return "backup"
    return "auto"


def _coverage_gaps(data) -> list[dict]:
    """Build support-request gaps: structural (day=0) + solver-identified days.

    H14：一天最多一個支援名額。診斷模型已注入 ea+ec≤1，同日只會標一個班
    （外部人力偏好上 A）。此處依診斷結果逐日轉為請求（同日 A、C 皆缺時
    由內部人力吸收另一班）。
    """
    gaps: list[dict] = []
    def _has_solo_capable(shift: str) -> bool:
        return any(
            e.scheduling_mode == "auto"
            and shift in e.available_shifts
            and any(
                data.is_employed_on(e.id, d + 1)
                and not _is_trainee_on(data, e, d + 1)
                for d in range(data.num_days)
            )
            for e in data.employees
        )

    capable_a = _has_solo_capable("A")
    capable_c = _has_solo_capable("C")
    if not capable_a:
        gaps.append({"day": 0, "shift": "A", "reason": "全月無可獨立上 A 班的非見習員工"})
    if not capable_c:
        gaps.append({"day": 0, "shift": "C", "reason": "全月無可獨立上 C 班的非見習員工"})

    if capable_a or capable_c:
        diag = engine.diagnose_support_needs(data)
        if diag is not None:
            days_no_a, days_no_c = diag
            all_days = sorted(days_no_a | days_no_c)
            for day in all_days:
                # 外部偏好 A；同日另一班由內部人力吸收。
                if day in days_no_a and capable_a and not data.is_external(day, "A"):
                    gaps.append({"day": day, "shift": "A", "reason": f"{day} 日 A 班人力不足"})
                elif day in days_no_c and capable_c and not data.is_external(day, "C"):
                    gaps.append({"day": day, "shift": "C", "reason": f"{day} 日 C 班人力不足"})
    return gaps


@router.post("/solve", response_model=SolveResponse)
def solve(req: SolveRequest, db: Session = Depends(get_db)):
    if status_service.get_status(db, req.year, req.month) == "locked":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="班表已鎖定，無法重新排班"
        )

    data = data_loader.load(db, req.year, req.month)
    result = engine.solve(data, max_time=req.max_solve_time)
    support_requests = None

    # UNKNOWN（逾時）不代表無解，不可據此產生支援請求或再排一次。
    if (
        not result.success
        and result.status == "INFEASIBLE"
        and not data.d_backup_unfillable
    ):
        gaps = _coverage_gaps(data)
        support_requests = support_service.generate_from_gaps(db, gaps, req.year, req.month)
        if support_requests:
            data = data_loader.load(db, req.year, req.month)
            result = engine.solve(data, max_time=req.max_solve_time)
        else:
            support_requests = support_service.auto_generate_from_diagnostics(
                db, result.diagnostics, req.year, req.month
            )

    out_schedule = result.schedule
    if result.success and result.schedule:
        # 僅覆寫「自動排班」員工的格位；手動模式員工（含大夜、PT）、房務與二館支援完全保留不動。
        # PT 僅寫入上班日（A/B/C/M）與請假（SPECIAL），沒上班日不寫 OFF（維持 EMPTY）。
        auto_emps = [e for e in data.employees if e.scheduling_mode == "auto"]
        auto_ids = [e.id for e in auto_emps]
        pt_names = {e.name for e in data.employees if e.role == "pt"}
        out_schedule = {
            name: (["EMPTY" if s == "OFF" else s for s in row] if name in pt_names else row)
            for name, row in result.schedule.items()
        }
        entries = []
        for emp in auto_emps:
            row = result.schedule.get(emp.name)
            if not row:
                continue
            for d_idx, shift in enumerate(row):
                day = d_idx + 1
                if not data.is_employed_on(emp.id, day):
                    continue
                if emp.role == "pt" and shift == "OFF":
                    continue
                entries.append(
                    {
                        "employee_id": emp.id,
                        "day": day,
                        "shift": shift,
                        "source": _source_for(emp, day, shift, data),
                    }
                )
        schedule_service.replace_month_schedule(
            db, req.year, req.month, entries, employee_ids=auto_ids
        )
        snapshot_service.create_snapshot(db, req.year, req.month, name="自動排班結果")

    stats_service.store_solve_meta(
        db, req.year, req.month, result.success,
        result.objective_value, result.solve_time, result.soft_constraint_stats,
    )

    if (
        not result.success
        and result.status == "INFEASIBLE"
        and support_requests is None
    ):
        support_requests = support_service.auto_generate_from_diagnostics(
            db, result.diagnostics, req.year, req.month
        )

    return SolveResponse(
        success=result.success,
        schedule=out_schedule,
        error=result.error,
        status=result.status,
        solve_time=round(result.solve_time, 3),
        violations=result.violations,
        objective_value=round(result.objective_value, 3)
        if result.objective_value is not None
        else None,
        soft_constraint_stats=result.soft_constraint_stats,
        diagnostics=result.diagnostics,
        support_requests=support_requests,
    )
