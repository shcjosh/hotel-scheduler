import { useEffect, useId, useState } from 'react'
import { Drawer } from '../ui/drawer'
import { Field, controlClassName } from '../ui/field'
import { Button } from '../ui/button'
import { getShiftStyle } from '../../utils/shift'
import { ROLE_DEFAULTS, ROLE_LABELS, SELECTABLE_ROLES, ALL_SHIFTS, PT_SHIFTS } from '../../utils/roles'
import { getRuleOverrides, type NightRuleState } from '../../api/night'
import { useUIStore } from '../../stores/uiStore'
import { cn } from '../../utils/cn'
import type { Employee, EmployeeRole, SchedulingMode } from '../../types'
import type { EmployeePayload } from '../../api/employees'

const WEEKDAY_ROWS: { key: string; label: string }[] = [
  { key: '0', label: '週一' },
  { key: '1', label: '週二' },
  { key: '2', label: '週三' },
  { key: '3', label: '週四' },
  { key: '4', label: '週五' },
  { key: '5', label: '週六' },
  { key: '6', label: '週日' },
]

function defaultWeekdayShifts(baseShifts: string[]): Record<string, string[]> {
  const clean = PT_SHIFTS.filter((s) => baseShifts.includes(s))
  const fallback = clean.length > 0 ? clean : ['A', 'B', 'C']
  return Object.fromEntries(WEEKDAY_ROWS.map((w) => [w.key, [...fallback]]))
}

function normalizeWeekdayShifts(
  ws: Record<string, string[]> | null | undefined,
  fallbackShifts: string[],
): Record<string, string[]> {
  if (!ws) return defaultWeekdayShifts(fallbackShifts)
  return Object.fromEntries(
    WEEKDAY_ROWS.map((w) => [
      w.key,
      PT_SHIFTS.filter((s) => (ws[w.key] ?? []).includes(s)),
    ]),
  )
}

function unionWeekdayShifts(ws: Record<string, string[]>): string[] {
  return PT_SHIFTS.filter((s) => WEEKDAY_ROWS.some((w) => (ws[w.key] ?? []).includes(s)))
}

const DEFAULT_NIGHT_RULES: NightRuleState = {
  H2: false, H3: false, H4: false, H12: false, ignore_all: true,
}
const NIGHT_RULE_LABELS: Record<'H2' | 'H3' | 'H4' | 'H12', string> = {
  H2: '每週休2天',
  H3: '週末限制',
  H4: '連續上班上限',
  H12: '連休2日限制',
}

interface EmployeeFormProps {
  open: boolean
  employee: Employee | null
  onClose: () => void
  onSubmit: (payload: EmployeePayload, nightRules: NightRuleState | null) => Promise<void>
}

export function EmployeeForm({ open, employee, onClose, onSubmit }: EmployeeFormProps) {
  const { currentYear, currentMonth } = useUIStore()
  const baseId = useId()
  const [name, setName] = useState('')
  const [nickname, setNickname] = useState('')
  const [tag, setTag] = useState('')
  const [role, setRole] = useState<EmployeeRole>('general')
  const [shifts, setShifts] = useState<string[]>(['A', 'B', 'C'])
  const [preferred, setPreferred] = useState<string | null>(null)
  const [mode, setMode] = useState<SchedulingMode>('auto')
  const [resignDate, setResignDate] = useState('')
  const [hireDate, setHireDate] = useState('')
  const [isTrainee, setIsTrainee] = useState(false)
  const [traineeEndDate, setTraineeEndDate] = useState('')
  const [weeklyMin, setWeeklyMin] = useState('')
  const [weeklyMax, setWeeklyMax] = useState('')
  const [weekdayShifts, setWeekdayShifts] = useState<Record<string, string[]>>(() =>
    defaultWeekdayShifts(['A', 'B', 'C']),
  )
  const [nightRules, setNightRules] = useState<NightRuleState | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (employee) {
      const legacyTrainee = employee.role === 'trainee'
      setName(employee.name)
      setNickname(employee.nickname ?? '')
      setTag(employee.tag ?? '')
      setRole(legacyTrainee ? 'general' : employee.role)
      setShifts(employee.available_shifts)
      setPreferred(employee.preferred_shift)
      setMode(employee.scheduling_mode)
      setResignDate(employee.resign_date ?? '')
      setHireDate(employee.hire_date ?? '')
      setIsTrainee(Boolean(employee.is_trainee) || legacyTrainee)
      setTraineeEndDate(employee.trainee_end_date ?? '')
      setWeeklyMin(employee.weekly_work_days_min != null ? String(employee.weekly_work_days_min) : '')
      setWeeklyMax(employee.weekly_work_days_max != null ? String(employee.weekly_work_days_max) : '')
      setWeekdayShifts(normalizeWeekdayShifts(employee.weekday_shifts, employee.available_shifts))
    } else {
      setName('')
      setNickname('')
      setTag('')
      setRole('general')
      setShifts(['A', 'B', 'C'])
      setPreferred(null)
      setMode('auto')
      setResignDate('')
      setHireDate('')
      setIsTrainee(false)
      setTraineeEndDate('')
      setWeeklyMin('')
      setWeeklyMax('')
      setWeekdayShifts(defaultWeekdayShifts(['A', 'B', 'C']))
    }
    setError(null)
  }, [employee, open])

  // 大夜專職：載入規則開關現值（新增員工則用預設全開）
  useEffect(() => {
    if (role !== 'night') {
      setNightRules(null)
      return
    }
    if (!employee) {
      setNightRules({ ...DEFAULT_NIGHT_RULES })
      return
    }
    let alive = true
    getRuleOverrides(currentYear, currentMonth).then((ov) => {
      if (alive) setNightRules(ov[String(employee.id)] ?? { ...DEFAULT_NIGHT_RULES })
    }).catch(() => {
      if (alive) setNightRules({ ...DEFAULT_NIGHT_RULES })
    })
    return () => {
      alive = false
    }
  }, [role, employee, open, currentYear, currentMonth])

  function handleRoleChange(next: EmployeeRole) {
    const def = ROLE_DEFAULTS[next]
    setRole(next)
    setShifts(def.shifts)
    setMode(def.mode)
    setPreferred(def.preferred)
    if (next === 'housekeeping') {
      setIsTrainee(false)
      setTraineeEndDate('')
    }
    if (next === 'pt') {
      setWeekdayShifts(defaultWeekdayShifts(def.shifts))
    }
  }

  function toggleShift(s: string) {
    const next = shifts.includes(s) ? shifts.filter((x) => x !== s) : [...shifts, s]
    setShifts(next)
    setPreferred((cur) => (cur && !next.includes(cur) ? null : cur))
  }

  function updateWeekdayShifts(nextWs: Record<string, string[]>) {
    setWeekdayShifts(nextWs)
    const union = unionWeekdayShifts(nextWs)
    setShifts(union)
    setPreferred((cur) => (cur && !union.includes(cur) ? null : cur))
  }

  function toggleWeekdayShift(wdKey: string, shift: string) {
    const cur = weekdayShifts[wdKey] ?? []
    const nextDay = cur.includes(shift)
      ? cur.filter((x) => x !== shift)
      : PT_SHIFTS.filter((s) => s === shift || cur.includes(s))
    updateWeekdayShifts({ ...weekdayShifts, [wdKey]: nextDay })
  }

  const roleOptions: EmployeeRole[] =
    employee?.role === 'cd_backup' && !SELECTABLE_ROLES.includes('cd_backup')
      ? [...SELECTABLE_ROLES, 'cd_backup']
      : SELECTABLE_ROLES
  const isSupportTag = tag.trim() !== ''
  const isModeLocked = role === 'housekeeping' || isSupportTag

  async function handleSubmit() {
    if (!name.trim()) {
      setError('姓名必填')
      return
    }
    const effectiveShifts = role === 'pt' ? unionWeekdayShifts(weekdayShifts) : shifts
    if (effectiveShifts.length === 0) {
      setError(role === 'pt' ? '星期可上班班次至少須勾選 1 個班別' : '可上班班次至少勾選 1 個')
      return
    }
    if (preferred && !effectiveShifts.includes(preferred)) {
      setError('偏好班次必須在可上班班次中')
      return
    }
    let parsedMin: number | null = null
    let parsedMax: number | null = null
    if (role === 'pt') {
      if (weeklyMin.trim() !== '') {
        parsedMin = Number(weeklyMin)
        if (!Number.isInteger(parsedMin) || parsedMin < 0 || parsedMin > 7) {
          setError('每週最少上班天數須為 0～7 的整數')
          return
        }
      }
      if (weeklyMax.trim() !== '') {
        parsedMax = Number(weeklyMax)
        if (!Number.isInteger(parsedMax) || parsedMax < 0 || parsedMax > 7) {
          setError('每週最多上班天數須為 0～7 的整數')
          return
        }
      }
      if (parsedMin !== null && parsedMax !== null && parsedMin > parsedMax) {
        setError('每週最少上班天數不可大於最多天數')
        return
      }
    }
    const effectiveTrainee = role === 'housekeeping' || isSupportTag ? false : isTrainee
    const normalizedTraineeEnd = effectiveTrainee ? traineeEndDate.trim() || null : null
    if (normalizedTraineeEnd && hireDate.trim() && normalizedTraineeEnd < hireDate.trim()) {
      setError('見習結束日不可早於到職日')
      return
    }
    setSaving(true)
    setError(null)
    try {
      await onSubmit(
        {
          name: name.trim(),
          nickname: nickname.trim() || null,
          tag: tag.trim() || null,
          resign_date: resignDate.trim() || null,
          hire_date: hireDate.trim() || null,
          role,
          available_shifts: effectiveShifts,
          preferred_shift: preferred,
          scheduling_mode: isModeLocked ? 'manual' : mode,
          weekly_work_days_min: role === 'pt' ? parsedMin : null,
          weekly_work_days_max: role === 'pt' ? parsedMax : null,
          weekday_shifts: role === 'pt' ? weekdayShifts : null,
          is_trainee: effectiveTrainee,
          trainee_end_date: normalizedTraineeEnd,
        },
        role === 'night' ? nightRules : null,
      )
      onClose()
    } catch (e) {
      setError(e instanceof Error ? e.message : '儲存失敗')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Drawer
      open={open}
      title={employee ? '編輯員工' : '新增員工'}
      description="員工資料、角色、可用班次與大夜規則都在這裡設定"
      onClose={onClose}
      widthClassName="max-w-xl"
      footer={
        <>
          <Button variant="outline" onClick={onClose} disabled={saving}>
            取消
          </Button>
          <Button onClick={handleSubmit} loading={saving}>
            儲存
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="姓名" htmlFor={`${baseId}-name`} required>
          <input
            id={`${baseId}-name`}
            value={name}
            onChange={(e) => setName(e.target.value)}
            className={controlClassName}
            placeholder="請輸入姓名"
          />
        </Field>

        <Field label="暱稱（選填）" htmlFor={`${baseId}-nickname`}>
          <input
            id={`${baseId}-nickname`}
            value={nickname}
            onChange={(e) => setNickname(e.target.value)}
            className={controlClassName}
            placeholder="如：John"
          />
        </Field>

        <Field
          label="標籤（選填，如「二館」）"
          htmlFor={`${baseId}-tag`}
          hint="有標籤的員工視為二館支援：手動排 A1/C1/D1，不納入自動排班與跨月規則。"
        >
          <input
            id={`${baseId}-tag`}
            value={tag}
            onChange={(e) => setTag(e.target.value)}
            className={controlClassName}
            placeholder="如：二館"
          />
        </Field>

        <Field
          label="到職日（選填）"
          htmlFor={`${baseId}-hire-date`}
          hint="用於自動計算特休週年期間與額度（勞基法）；留空 = 不計算特休。"
        >
          <input
            id={`${baseId}-hire-date`}
            type="date"
            value={hireDate}
            onChange={(e) => setHireDate(e.target.value)}
            className={controlClassName}
          />
        </Field>

        <Field
          label="離職日（最後上班日，選填）"
          htmlFor={`${baseId}-resign-date`}
          hint="設定後，離職日之後不再排班；離職月之後的班表不再顯示此人。留空 = 在職。"
        >
          <input
            id={`${baseId}-resign-date`}
            type="date"
            value={resignDate}
            onChange={(e) => setResignDate(e.target.value)}
            className={controlClassName}
          />
        </Field>

        <Field
          label="身分"
          htmlFor={`${baseId}-role`}
          hint="切換身分會帶入建議預設值，下方班次與自動/手動模式皆可自由調整。"
        >
          <select
            id={`${baseId}-role`}
            value={role}
            onChange={(e) => handleRoleChange(e.target.value as EmployeeRole)}
            className={controlClassName}
          >
            {roleOptions.map((r) => (
              <option key={r} value={r}>
                {ROLE_LABELS[r]}
              </option>
            ))}
          </select>
        </Field>

        {role !== 'housekeeping' && !isSupportTag && (
          <Field label="見習狀態">
            <div className="space-y-2 rounded-md border border-slate-200 bg-slate-50/70 px-3 py-2 text-sm text-slate-700">
              <label className="flex items-start gap-2">
                <input
                  type="checkbox"
                  checked={isTrainee}
                  onChange={(e) => {
                    const checked = e.target.checked
                    setIsTrainee(checked)
                    if (!checked) setTraineeEndDate('')
                  }}
                  className="mt-0.5 h-4 w-4 rounded border-slate-300 text-indigo-600"
                />
                <span>
                  <span className="font-medium">見習中</span>
                  <span className="block text-xs text-slate-500">
                    不能單獨卡班，需非見習正職／管理職同行（H15），且不納入 D 班備援；可搭配一般櫃台或 PT 使用。
                  </span>
                </span>
              </label>

              {isTrainee && (
                <div className="border-t border-slate-200/80 pt-2 pl-6">
                  <label
                    htmlFor={`${baseId}-trainee-end-date`}
                    className="block text-xs font-medium text-slate-600"
                  >
                    見習結束日（最後一天見習，選填）
                  </label>
                  <div className="mt-1 flex items-center gap-2">
                    <input
                      id={`${baseId}-trainee-end-date`}
                      type="date"
                      value={traineeEndDate}
                      onChange={(e) => setTraineeEndDate(e.target.value)}
                      className={controlClassName}
                    />
                    {traineeEndDate && (
                      <button
                        type="button"
                        onClick={() => setTraineeEndDate('')}
                        className="shrink-0 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-600 hover:bg-slate-50"
                      >
                        清除
                      </button>
                    )}
                  </div>
                  <p className="mt-1 text-xs text-slate-500">
                    含當天仍為見習（受 H15 見習同行約束）；隔天起自動失效並加入有效人力排班。留空＝持續見習直到手動取消勾選。
                  </p>
                </div>
              )}
            </div>
          </Field>
        )}

        {role === 'pt' ? (
          <Field
            label="PT 排班條件"
            hint="自動排班會依此限制每週天數與各星期可排班別（留空＝不限天數；PT 不排 D 班、不帶見習、少排優先）。"
          >
            <div className="space-y-3 rounded-md border border-slate-200 bg-slate-50/60 p-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-medium text-slate-600">每週上班天數：</span>
                <input
                  type="number"
                  min={0}
                  max={7}
                  value={weeklyMin}
                  onChange={(e) => setWeeklyMin(e.target.value)}
                  placeholder="最少"
                  aria-label="每週最少上班天數"
                  className="w-20 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-sm"
                />
                <span className="text-xs text-slate-400">～</span>
                <input
                  type="number"
                  min={0}
                  max={7}
                  value={weeklyMax}
                  onChange={(e) => setWeeklyMax(e.target.value)}
                  placeholder="最多"
                  aria-label="每週最多上班天數"
                  className="w-20 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-sm"
                />
                <span className="text-xs text-slate-400">天（留空＝不限）</span>
              </div>

              <div>
                <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-medium text-slate-600">星期可上班班次</span>
                  <div className="flex flex-wrap gap-1">
                    <button
                      type="button"
                      onClick={() => {
                        const base = shifts.length > 0 ? PT_SHIFTS.filter((s) => shifts.includes(s)) : ['A', 'B', 'C']
                        const fill = base.length > 0 ? base : ['A', 'B', 'C']
                        updateWeekdayShifts(
                          Object.fromEntries(
                            WEEKDAY_ROWS.map((w) => [w.key, ['0', '1', '2', '3', '4'].includes(w.key) ? [...fill] : []]),
                          ),
                        )
                      }}
                      className="rounded border border-slate-300 bg-white px-2 py-0.5 text-[11px] text-slate-600 hover:bg-slate-100"
                    >
                      全選平日
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        const base = shifts.length > 0 ? PT_SHIFTS.filter((s) => shifts.includes(s)) : ['A', 'B', 'C']
                        const fill = base.length > 0 ? base : ['A', 'B', 'C']
                        updateWeekdayShifts(
                          Object.fromEntries(
                            WEEKDAY_ROWS.map((w) => [w.key, ['5', '6'].includes(w.key) ? [...fill] : []]),
                          ),
                        )
                      }}
                      className="rounded border border-slate-300 bg-white px-2 py-0.5 text-[11px] text-slate-600 hover:bg-slate-100"
                    >
                      全選假日
                    </button>
                    <button
                      type="button"
                      onClick={() => updateWeekdayShifts(defaultWeekdayShifts(['A', 'B', 'C']))}
                      className="rounded border border-slate-300 bg-white px-2 py-0.5 text-[11px] text-slate-600 hover:bg-slate-100"
                    >
                      全部 A/B/C
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        updateWeekdayShifts(Object.fromEntries(WEEKDAY_ROWS.map((w) => [w.key, []])))
                      }
                      className="rounded border border-slate-300 bg-white px-2 py-0.5 text-[11px] text-slate-600 hover:bg-slate-100"
                    >
                      清空
                    </button>
                  </div>
                </div>
                <div className="space-y-1.5">
                  {WEEKDAY_ROWS.map((wd) => {
                    const dayList = weekdayShifts[wd.key] ?? []
                    return (
                      <div key={wd.key} className="flex items-center gap-2">
                        <span
                          className={cn(
                            'w-9 text-xs font-medium',
                            wd.key === '5' || wd.key === '6' ? 'text-red-600' : 'text-slate-700',
                          )}
                        >
                          {wd.label}
                        </span>
                        <div className="flex gap-1.5">
                          {PT_SHIFTS.map((s) => {
                            const on = dayList.includes(s)
                            const style = getShiftStyle(s)
                            return (
                              <button
                                key={s}
                                type="button"
                                aria-pressed={on}
                                onClick={() => toggleWeekdayShift(wd.key, s)}
                                className={cn(
                                  'flex h-7 w-10 items-center justify-center rounded border-2 text-xs font-semibold transition',
                                  style.bg,
                                  style.text,
                                  on ? 'border-indigo-500' : 'border-transparent opacity-35',
                                )}
                              >
                                {s}
                              </button>
                            )
                          })}
                        </div>
                      </div>
                    )
                  })}
                </div>
              </div>
            </div>
          </Field>
        ) : (
          <Field
            label="可上班班次"
            hint="至少勾選 1 個；自動排班僅排已勾選的班別（勾選 D 班將於 D 班備援日納入候選）；房務固定為 A。"
          >
            <div className="flex flex-wrap gap-2">
              {(role === 'housekeeping' ? ['A'] : ALL_SHIFTS).map((s) => {
                const on = shifts.includes(s)
                const style = getShiftStyle(s)
                return (
                  <button
                    key={s}
                    type="button"
                    aria-pressed={on}
                    onClick={() => toggleShift(s)}
                    className={cn(
                      'flex h-9 w-12 items-center justify-center rounded border-2 text-sm font-semibold transition',
                      style.bg,
                      style.text,
                      on ? 'border-indigo-500' : 'border-transparent opacity-40',
                    )}
                  >
                    {s}
                  </button>
                )
              })}
            </div>
          </Field>
        )}

        <Field label="偏好班次" htmlFor={`${baseId}-preferred`}>
          <select
            id={`${baseId}-preferred`}
            value={preferred ?? ''}
            onChange={(e) => setPreferred(e.target.value || null)}
            className={controlClassName}
          >
            <option value="">無</option>
            {shifts.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </Field>

        <Field
          label="排班方式"
          hint={
            isModeLocked
              ? '房務與二館支援（帶標籤）固定為手動輸入。'
              : '自動排班套用規則並由系統填班；手動輸入由人工排班並豁免所有個人規則（已排班次仍計入當日人數覆蓋）。'
          }
        >
          {isModeLocked ? (
            <div className="rounded-md bg-slate-50 px-2.5 py-1.5 text-sm text-slate-600">
              手動輸入
            </div>
          ) : (
            <div className="flex gap-2">
              {(
                [
                  { value: 'auto', label: '自動排班' },
                  { value: 'manual', label: '手動輸入' },
                ] as const
              ).map((opt) => {
                const active = mode === opt.value
                return (
                  <button
                    key={opt.value}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setMode(opt.value)}
                    className={cn(
                      'flex-1 rounded-md border px-3 py-1.5 text-sm font-medium transition',
                      active
                        ? 'border-indigo-500 bg-indigo-50 text-indigo-700'
                        : 'border-slate-300 bg-white text-slate-600 hover:bg-slate-50',
                    )}
                  >
                    {opt.label}
                  </button>
                )
              })}
            </div>
          )}
        </Field>

        {role === 'night' && nightRules && (
          <Field label="大夜規則開關">
            <div className="space-y-2 rounded-md border border-gray-200 p-3">
              <label className="flex items-center gap-2 rounded-md bg-orange-50 px-2 py-1.5 text-sm">
                <input
                  type="checkbox"
                  checked={nightRules.ignore_all}
                  onChange={(e) => setNightRules({ ...nightRules, ignore_all: e.target.checked })}
                  className="h-4 w-4"
                />
                <span className={cn('font-medium', nightRules.ignore_all ? 'text-orange-700' : 'text-gray-700')}>
                  無視所有規則（含 H1-H13）
                </span>
              </label>
              {nightRules.ignore_all && (
                <div className="text-xs text-orange-600">
                  已停用 H1-H13 全部規則（不影響 D 班人力備援）
                </div>
              )}
              <div className={cn('flex flex-wrap gap-3', nightRules.ignore_all && 'opacity-40')}>
                {(['H2', 'H3', 'H4', 'H12'] as const).map((rule) => {
                  const on = nightRules[rule] !== false
                  return (
                    <label key={rule} className="flex items-center gap-1 text-xs text-gray-600">
                      <input
                        type="checkbox"
                        checked={on}
                        disabled={nightRules.ignore_all}
                        onChange={(e) => setNightRules({ ...nightRules, [rule]: e.target.checked })}
                        className="h-3.5 w-3.5"
                      />
                      <span className={cn(!on && 'text-gray-400 line-through')}>
                        {rule} {NIGHT_RULE_LABELS[rule]}
                      </span>
                    </label>
                  )
                })}
              </div>
              {!nightRules.ignore_all &&
                ['H2', 'H3', 'H4', 'H12'].some((r) => nightRules[r as 'H2'] === false) && (
                  <div className="text-xs text-yellow-600">
                    已停用：
                    {(['H2', 'H3', 'H4', 'H12'] as const)
                      .filter((r) => nightRules[r] === false)
                      .join('、')}
                    （關閉的規則不進行驗證）
                  </div>
                )}
            </div>
          </Field>
        )}

        {error && (
          <div className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-600">
            {error}
          </div>
        )}
      </div>
    </Drawer>
  )
}
