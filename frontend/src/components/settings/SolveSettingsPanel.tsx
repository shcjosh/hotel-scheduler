import { useEffect, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Info, RotateCcw, Save, Trash2 } from 'lucide-react'
import { getSetting, updateSetting } from '../../api/settings'
import {
  getMonthHolidays,
  resetMonthHolidays,
  updateMonthHolidays,
} from '../../api/holidays'
import {
  getMonthMeetings,
  resetMonthMeetings,
  updateMonthMeetings,
} from '../../api/meetings'
import { useUIStore } from '../../stores/uiStore'
import { getMonthDays, getWeekday, getWeekdayLabel } from '../../utils/date'
import { Section } from '../ui/section'
import { Field } from '../ui/field'
import { Badge } from '../ui/badge'
import { Button } from '../ui/button'
import { useToast } from '../../hooks/useToast'
import { cn } from '../../utils/cn'

const WEEKDAY_LABELS = ['一', '二', '三', '四', '五', '六', '日']

function normalizeHolidaysMap(map: Record<string, string>): string {
  const keys = Object.keys(map)
    .map(Number)
    .filter((d) => Number.isFinite(d))
    .sort((a, b) => a - b)
  return JSON.stringify(keys.map((d) => [String(d), (map[String(d)] ?? '').trim()]))
}

/** 求解參數（/settings?tab=solve）。求解秒數/D 備援存前端，店長卡班上限與國定假日存每月設定。 */
export function SolveSettingsPanel() {
  const {
    currentYear: year,
    currentMonth: month,
    solveMaxTime,
    setSolveMaxTime,
    solveEnableDBackup,
    setSolveEnableDBackup,
  } = useUIStore()
  const toast = useToast()
  const queryClient = useQueryClient()
  const managerCapKey = `manager_backup_cap:${year}:${month}`

  const { data: managerCapSetting } = useQuery({
    queryKey: ['manager-cap', year, month],
    queryFn: () => getSetting(managerCapKey),
  })
  const [managerCap, setManagerCap] = useState('')

  useEffect(() => {
    if (managerCapSetting !== undefined) setManagerCap(managerCapSetting)
  }, [managerCapSetting])

  const { data: holidaysData, isLoading: holidaysLoading } = useQuery({
    queryKey: ['holidays', year, month],
    queryFn: () => getMonthHolidays(year, month),
  })
  const [draftHolidays, setDraftHolidays] = useState<Record<string, string>>({})
  const [savingHolidays, setSavingHolidays] = useState(false)
  const [resettingHolidays, setResettingHolidays] = useState(false)

  useEffect(() => {
    if (holidaysData) {
      setDraftHolidays({ ...holidaysData.holidays })
    }
  }, [holidaysData, year, month])

  const { data: meetingsData, isLoading: meetingsLoading } = useQuery({
    queryKey: ['meetings', year, month],
    queryFn: () => getMonthMeetings(year, month),
  })
  const [draftMeetings, setDraftMeetings] = useState<number[]>([])
  const [savingMeetings, setSavingMeetings] = useState(false)
  const [resettingMeetings, setResettingMeetings] = useState(false)

  useEffect(() => {
    if (meetingsData) {
      setDraftMeetings([...meetingsData.days].sort((a, b) => a - b))
    }
  }, [meetingsData, year, month])

  const isMeetingsDirty = useMemo(() => {
    if (!meetingsData) return false
    const a = [...draftMeetings].sort((x, y) => x - y)
    const b = [...meetingsData.days].sort((x, y) => x - y)
    return JSON.stringify(a) !== JSON.stringify(b)
  }, [draftMeetings, meetingsData])

  const draftMeetingSet = useMemo(() => new Set(draftMeetings), [draftMeetings])

  function toggleMeetingDay(day: number) {
    setDraftMeetings((prev) =>
      prev.includes(day) ? prev.filter((d) => d !== day) : [...prev, day].sort((a, b) => a - b),
    )
  }

  function removeMeetingDay(day: number) {
    setDraftMeetings((prev) => prev.filter((d) => d !== day))
  }

  function invalidateMeetings() {
    queryClient.invalidateQueries({ queryKey: ['meetings', year, month] })
    queryClient.invalidateQueries({ queryKey: ['validation', year, month] })
  }

  async function handleSaveMeetings() {
    setSavingMeetings(true)
    try {
      const cleaned = [...new Set(draftMeetings)].sort((a, b) => a - b)
      const updated = await updateMonthMeetings(year, month, cleaned)
      setDraftMeetings([...updated.days].sort((a, b) => a - b))
      invalidateMeetings()
      toast(`已儲存 ${year} 年 ${month} 月主會日期（共 ${updated.days.length} 天）`)
    } catch (error) {
      toast('儲存主會日期失敗', {
        tone: 'error',
        description: error instanceof Error ? error.message : '未知錯誤',
      })
    } finally {
      setSavingMeetings(false)
    }
  }

  async function handleResetMeetings() {
    setResettingMeetings(true)
    try {
      const updated = await resetMonthMeetings(year, month)
      setDraftMeetings([...updated.days].sort((a, b) => a - b))
      invalidateMeetings()
      toast(`已恢復 ${year} 年 ${month} 月預設主會日期`)
    } catch (error) {
      toast('恢復預設失敗', {
        tone: 'error',
        description: error instanceof Error ? error.message : '未知錯誤',
      })
    } finally {
      setResettingMeetings(false)
    }
  }

  const isHolidaysDirty = useMemo(() => {
    if (!holidaysData) return false
    return normalizeHolidaysMap(draftHolidays) !== normalizeHolidaysMap(holidaysData.holidays)
  }, [draftHolidays, holidaysData])

  const numDays = getMonthDays(year, month)
  const calendarCells = useMemo(() => {
    const firstWeekday = getWeekday(year, month, 1)
    const leadingBlanks = (firstWeekday + 6) % 7
    const cells: (number | null)[] = []
    for (let i = 0; i < leadingBlanks; i++) cells.push(null)
    for (let d = 1; d <= numDays; d++) cells.push(d)
    while (cells.length % 7 !== 0) cells.push(null)
    return cells
  }, [year, month, numDays])

  const sortedHolidayDays = useMemo(
    () =>
      Object.keys(draftHolidays)
        .map(Number)
        .filter((d) => Number.isFinite(d) && d >= 1 && d <= numDays)
        .sort((a, b) => a - b),
    [draftHolidays, numDays],
  )

  function toggleHolidayDay(day: number) {
    const key = String(day)
    setDraftHolidays((prev) => {
      const next = { ...prev }
      if (key in next) {
        delete next[key]
      } else {
        next[key] = holidaysData?.default_holidays[key] || '國定假日'
      }
      return next
    })
  }

  function removeHolidayDay(day: number) {
    const key = String(day)
    setDraftHolidays((prev) => {
      const next = { ...prev }
      delete next[key]
      return next
    })
  }

  function invalidateHolidays() {
    queryClient.invalidateQueries({ queryKey: ['holidays', year, month] })
    queryClient.invalidateQueries({ queryKey: ['validation', year, month] })
  }

  async function handleSaveHolidays() {
    setSavingHolidays(true)
    try {
      const cleaned: Record<string, string> = {}
      for (const day of sortedHolidayDays) {
        const key = String(day)
        cleaned[key] = (draftHolidays[key] ?? '').trim() || '國定假日'
      }
      const updated = await updateMonthHolidays(year, month, cleaned)
      setDraftHolidays({ ...updated.holidays })
      invalidateHolidays()
      toast(`已儲存 ${year} 年 ${month} 月國定假日（共 ${Object.keys(updated.holidays).length} 天）`)
    } catch (error) {
      toast('儲存國定假日失敗', {
        tone: 'error',
        description: error instanceof Error ? error.message : '未知錯誤',
      })
    } finally {
      setSavingHolidays(false)
    }
  }

  async function handleResetHolidays() {
    setResettingHolidays(true)
    try {
      const updated = await resetMonthHolidays(year, month)
      setDraftHolidays({ ...updated.holidays })
      invalidateHolidays()
      toast(`已恢復 ${year} 年 ${month} 月台灣預設國定假日`)
    } catch (error) {
      toast('恢復預設失敗', {
        tone: 'error',
        description: error instanceof Error ? error.message : '未知錯誤',
      })
    } finally {
      setResettingHolidays(false)
    }
  }

  async function saveManagerCap() {
    const value = managerCap.trim()
    if (value === (managerCapSetting ?? '')) return
    try {
      await updateSetting(managerCapKey, value)
      toast(value ? `已設定店長每月最多卡班 ${value} 天` : '已取消店長卡班上限')
    } catch (error) {
      toast('儲存失敗', {
        tone: 'error',
        description: error instanceof Error ? error.message : '未知錯誤',
      })
    }
  }

  return (
    <div className="space-y-4">
      <Section title="求解參數" description="套用到下一次「開始排班」" contentPadded>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field
            label="求解時間上限（秒）"
            hint="越大越有機會找到較佳解，但排班等待時間也會變長（預設 30 秒）。"
          >
            <input
              type="number"
              min={1}
              max={600}
              value={solveMaxTime}
              onChange={(event) => setSolveMaxTime(Number(event.target.value))}
              className="w-28 rounded-md border border-slate-300 px-2 py-1.5 text-sm"
            />
          </Field>

          <Field label="D 班備援邏輯" hint="備援日由 C+D 備援或管理職改排 D 班，系統自動找人遞補 C 班。">
            <label className="flex items-center gap-2 text-sm text-slate-700">
              <input
                type="checkbox"
                checked={solveEnableDBackup}
                onChange={(event) => setSolveEnableDBackup(event.target.checked)}
                className="h-4 w-4"
              />
              啟用 D 班備援
            </label>
          </Field>
        </div>
      </Section>

      <Section
        title={`店長卡班上限（${year} 年 ${month} 月）`}
        description="每位管理職每月可被排 A/C 的天數上限；留空 = 不限制。超過上限的缺口會自動轉為支援請求。"
        contentPadded
      >
        <div className="flex flex-wrap items-end gap-3">
          <Field label="最多卡班天數（A/C）" hint="此設定只套用目前選擇的月份。">
            <div className="flex items-center gap-2">
              <input
                type="number"
                min={0}
                value={managerCap}
                onChange={(event) => setManagerCap(event.target.value)}
                onBlur={saveManagerCap}
                placeholder="不限"
                className="w-24 rounded-md border border-slate-300 px-2 py-1.5 text-sm"
              />
              <span className="text-sm text-slate-500">天</span>
            </div>
          </Field>
        </div>

        <div className="mt-3 flex items-start gap-2 rounded-md bg-blue-50 px-3 py-2 text-xs text-blue-700">
          <Info className="mt-0.5 h-4 w-4 flex-shrink-0" />
          <span>
            求解時為硬性上限；臨時異動（局部重排）不套用此上限，避免已凍結的過去格位造成無解。
          </span>
        </div>
      </Section>

      <Section
        title={`國定假日（${year} 年 ${month} 月）`}
        description="軟性規則 S12：PT 盡量避免於國定假日上班（優先讓店長在卡班上限內代班，缺人或違反 PT 每週最低天數時才排 PT）。內建台灣法定國定假日（含 2025 修法新制），點擊日期可增減補假或調移。"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {holidaysData && (
              <Badge tone={holidaysData.is_custom ? 'warning' : 'info'}>
                {holidaysData.is_custom ? '已自訂' : '台灣預設'}
              </Badge>
            )}
            <Badge tone="neutral">共 {sortedHolidayDays.length} 天</Badge>
          </div>
        }
        contentPadded
      >
        {holidaysLoading ? (
          <div className="py-6 text-center text-sm text-slate-500">載入國定假日…</div>
        ) : (
          <div className="space-y-4">
            {holidaysData && !holidaysData.has_lunar_defaults && (
              <div className="flex items-start gap-2 rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-800">
                <Info className="mt-0.5 h-4 w-4 flex-shrink-0" />
                <span>
                  {year} 年目前僅預填固定國曆國定假日（不含農曆春節／清明／端午／中秋），請手動點擊日期補充當月農曆假日或補假。
                </span>
              </div>
            )}

            <div className="grid gap-4 lg:grid-cols-[minmax(0,440px),1fr]">
              <div className="rounded-lg border border-slate-200 bg-white p-3">
                <div className="grid grid-cols-7 gap-1">
                  {WEEKDAY_LABELS.map((label, idx) => (
                    <div
                      key={label}
                      className={cn(
                        'py-1 text-center text-xs font-semibold',
                        idx >= 5 ? 'text-rose-500' : 'text-slate-400',
                      )}
                    >
                      {label}
                    </div>
                  ))}
                  {calendarCells.map((day, idx) => {
                    if (day === null) {
                      return <div key={`blank-${idx}`} className="h-12" />
                    }
                    const key = String(day)
                    const selectedLabel = draftHolidays[key]
                    const isSelected = selectedLabel !== undefined
                    const wd = getWeekday(year, month, day)
                    const isWeekendDay = wd === 0 || wd === 6
                    return (
                      <button
                        key={day}
                        type="button"
                        onClick={() => toggleHolidayDay(day)}
                        aria-pressed={isSelected}
                        aria-label={`${month} 月 ${day} 日${isSelected ? `，國定假日：${selectedLabel}` : ''}`}
                        title={isSelected ? `國定假日：${selectedLabel}（點擊取消）` : '點擊設為國定假日'}
                        className={cn(
                          'flex h-12 flex-col items-center justify-center rounded-md border px-0.5 text-xs transition',
                          isSelected
                            ? 'border-rose-300 bg-rose-50 font-semibold text-rose-700 hover:bg-rose-100'
                            : isWeekendDay
                              ? 'border-slate-200 bg-slate-50 text-slate-600 hover:border-rose-200 hover:bg-rose-50/40'
                              : 'border-slate-200 bg-white text-slate-700 hover:border-rose-200 hover:bg-rose-50/40',
                        )}
                      >
                        <span className="leading-tight">{day}</span>
                        {isSelected && (
                          <span className="mt-0.5 max-w-full truncate text-[9px] font-normal leading-none text-rose-600">
                            {selectedLabel}
                          </span>
                        )}
                      </button>
                    )
                  })}
                </div>
              </div>

              <div className="space-y-3">
                <div className="text-xs font-semibold text-slate-600">本月國定假日清單</div>
                {sortedHolidayDays.length > 0 ? (
                  <div className="max-h-64 overflow-auto rounded-md border border-slate-200">
                    <table className="w-full text-sm">
                      <thead className="sticky top-0 bg-slate-50 text-xs text-slate-500">
                        <tr>
                          <th className="px-3 py-2 text-left font-medium">日期</th>
                          <th className="px-3 py-2 text-left font-medium">名稱</th>
                          <th className="w-10 px-2 py-2" />
                        </tr>
                      </thead>
                      <tbody>
                        {sortedHolidayDays.map((day) => {
                          const key = String(day)
                          return (
                            <tr key={day} className="border-t border-slate-100">
                              <td className="whitespace-nowrap px-3 py-1.5 text-slate-600">
                                {month}/{day}（{getWeekdayLabel(getWeekday(year, month, day))}）
                              </td>
                              <td className="px-3 py-1.5">
                                <input
                                  type="text"
                                  value={draftHolidays[key] ?? ''}
                                  onChange={(event) =>
                                    setDraftHolidays((prev) => ({
                                      ...prev,
                                      [key]: event.target.value,
                                    }))
                                  }
                                  placeholder="國定假日"
                                  className="w-full rounded border border-slate-300 px-2 py-1 text-sm outline-none focus:border-brand-400 focus:ring-1 focus:ring-brand-200"
                                />
                              </td>
                              <td className="px-2 py-1.5 text-right">
                                <button
                                  type="button"
                                  onClick={() => removeHolidayDay(day)}
                                  aria-label={`移除 ${month}/${day}`}
                                  title="移除"
                                  className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                                >
                                  <Trash2 className="h-4 w-4" />
                                </button>
                              </td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div className="rounded-md border border-dashed border-slate-300 px-4 py-6 text-center text-sm text-slate-500">
                    本月目前無國定假日（點擊左側日期可新增）
                  </div>
                )}

                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    onClick={handleSaveHolidays}
                    disabled={!isHolidaysDirty || savingHolidays}
                    loading={savingHolidays}
                  >
                    {!savingHolidays && <Save className="mr-1.5 h-4 w-4" />}
                    儲存國定假日
                  </Button>
                  {holidaysData?.is_custom && (
                    <Button
                      type="button"
                      variant="outline"
                      onClick={handleResetHolidays}
                      disabled={resettingHolidays || savingHolidays}
                      loading={resettingHolidays}
                    >
                      {!resettingHolidays && <RotateCcw className="mr-1.5 h-4 w-4" />}
                      恢復台灣預設
                    </Button>
                  )}
                </div>
              </div>
            </div>
          </div>
        )}
      </Section>

      <Section
        title={`主會日期（${year} 年 ${month} 月）`}
        description="軟性規則 S13：主會日管理職（店長）盡量排 A 或 M 班（優先 M、必要時排 A，避免休假或其他班別）。已內建 2027 全年主會日期，點擊日期可增減或微調。"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {meetingsData && (
              <Badge tone={meetingsData.is_custom ? 'warning' : 'info'}>
                {meetingsData.is_custom
                  ? '已自訂'
                  : meetingsData.default_days.length > 0
                    ? '內建預設'
                    : '無預設'}
              </Badge>
            )}
            <Badge tone="neutral">共 {draftMeetings.length} 天</Badge>
          </div>
        }
        contentPadded
      >
        {meetingsLoading ? (
          <div className="py-6 text-center text-sm text-slate-500">載入主會日期…</div>
        ) : (
          <div className="grid gap-4 lg:grid-cols-[minmax(0,440px),1fr]">
            <div className="rounded-lg border border-slate-200 bg-white p-3">
              <div className="grid grid-cols-7 gap-1">
                {WEEKDAY_LABELS.map((label, idx) => (
                  <div
                    key={label}
                    className={cn(
                      'py-1 text-center text-xs font-semibold',
                      idx >= 5 ? 'text-rose-500' : 'text-slate-400',
                    )}
                  >
                    {label}
                  </div>
                ))}
                {calendarCells.map((day, idx) => {
                  if (day === null) {
                    return <div key={`m-blank-${idx}`} className="h-12" />
                  }
                  const isSelected = draftMeetingSet.has(day)
                  const wd = getWeekday(year, month, day)
                  const isWeekendDay = wd === 0 || wd === 6
                  return (
                    <button
                      key={day}
                      type="button"
                      onClick={() => toggleMeetingDay(day)}
                      aria-pressed={isSelected}
                      aria-label={`${month} 月 ${day} 日${isSelected ? '，主會日' : ''}`}
                      title={isSelected ? '主會日（點擊取消）' : '點擊設為主會日'}
                      className={cn(
                        'flex h-12 flex-col items-center justify-center rounded-md border px-0.5 text-xs transition',
                        isSelected
                          ? 'border-indigo-300 bg-indigo-50 font-semibold text-indigo-700 hover:bg-indigo-100'
                          : isWeekendDay
                            ? 'border-slate-200 bg-slate-50 text-slate-600 hover:border-indigo-200 hover:bg-indigo-50/40'
                            : 'border-slate-200 bg-white text-slate-700 hover:border-indigo-200 hover:bg-indigo-50/40',
                      )}
                    >
                      <span className="leading-tight">{day}</span>
                      {isSelected && (
                        <span className="mt-0.5 text-[9px] font-normal leading-none text-indigo-600">
                          主會
                        </span>
                      )}
                    </button>
                  )
                })}
              </div>
            </div>

            <div className="space-y-3">
              <div className="text-xs font-semibold text-slate-600">本月主會日期清單</div>
              {draftMeetings.length > 0 ? (
                <div className="max-h-64 overflow-auto rounded-md border border-slate-200">
                  <table className="w-full text-sm">
                    <thead className="sticky top-0 bg-slate-50 text-xs text-slate-500">
                      <tr>
                        <th className="px-3 py-2 text-left font-medium">日期</th>
                        <th className="px-3 py-2 text-left font-medium">說明</th>
                        <th className="w-10 px-2 py-2" />
                      </tr>
                    </thead>
                    <tbody>
                      {draftMeetings.map((day) => (
                        <tr key={day} className="border-t border-slate-100">
                          <td className="whitespace-nowrap px-3 py-1.5 text-slate-700">
                            {month}/{day}（{getWeekdayLabel(getWeekday(year, month, day))}）
                          </td>
                          <td className="px-3 py-1.5 text-xs text-indigo-700">
                            主會（店長優先 A / M）
                          </td>
                          <td className="px-2 py-1.5 text-right">
                            <button
                              type="button"
                              onClick={() => removeMeetingDay(day)}
                              aria-label={`移除主會日 ${month}/${day}`}
                              title="移除"
                              className="rounded p-1 text-slate-400 hover:bg-indigo-50 hover:text-indigo-600"
                            >
                              <Trash2 className="h-4 w-4" />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="rounded-md border border-dashed border-slate-300 px-4 py-6 text-center text-sm text-slate-500">
                  本月目前無主會日期（點擊左側日期可新增）
                </div>
              )}

              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  onClick={handleSaveMeetings}
                  disabled={!isMeetingsDirty || savingMeetings}
                  loading={savingMeetings}
                >
                  {!savingMeetings && <Save className="mr-1.5 h-4 w-4" />}
                  儲存主會日期
                </Button>
                {meetingsData?.is_custom && (
                  <Button
                    type="button"
                    variant="outline"
                    onClick={handleResetMeetings}
                    disabled={resettingMeetings || savingMeetings}
                    loading={resettingMeetings}
                  >
                    {!resettingMeetings && <RotateCcw className="mr-1.5 h-4 w-4" />}
                    恢復預設
                  </Button>
                )}
              </div>
            </div>
          </div>
        )}
      </Section>
    </div>
  )
}
