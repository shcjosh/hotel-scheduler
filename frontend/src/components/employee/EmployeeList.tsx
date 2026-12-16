import { Pencil, Trash2, ArrowUp, ArrowDown, UserMinus } from 'lucide-react'
import { getShiftStyle } from '../../utils/shift'
import { ROLE_LABELS } from '../../utils/roles'
import { displayName } from '../../utils/employee'
import { cn } from '../../utils/cn'
import type { Employee } from '../../types'

const SHORT_WEEKDAYS = ['一', '二', '三', '四', '五', '六', '日']

function formatPtSummary(emp: Employee): string | null {
  if (emp.role !== 'pt') return null
  const parts: string[] = []
  const min = emp.weekly_work_days_min
  const max = emp.weekly_work_days_max
  if (min != null && max != null) {
    parts.push(min === max ? `每週 ${min} 天` : `每週 ${min}~${max} 天`)
  } else if (min != null) {
    parts.push(`每週 ≥${min} 天`)
  } else if (max != null) {
    parts.push(`每週 ≤${max} 天`)
  }
  if (emp.weekday_shifts) {
    const days = SHORT_WEEKDAYS.filter((_, idx) => (emp.weekday_shifts?.[String(idx)]?.length ?? 0) > 0)
    if (days.length > 0 && days.length < 7) {
      parts.push(days.join(''))
    }
  }
  return parts.length > 0 ? parts.join(' · ') : null
}

interface EmployeeListProps {
  employees: Employee[]
  onEdit: (emp: Employee) => void
  onDelete: (emp: Employee) => void
  onResign?: (emp: Employee) => void
  onMoveUp?: (index: number) => void
  onMoveDown?: (index: number) => void
  reorderable?: boolean
  readOnly?: boolean
}

export function EmployeeList({ employees, onEdit, onDelete, onResign, onMoveUp, onMoveDown, reorderable = true, readOnly = false }: EmployeeListProps) {
  const now = new Date()
  const todayIso = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
  if (employees.length === 0) {
    return (
      <div className="rounded-lg border border-dashed border-gray-300 bg-white p-12 text-center text-gray-500">
        尚無員工，請點「新增員工」
      </div>
    )
  }

  return (
    <div className="overflow-auto rounded-lg border border-gray-200 bg-white shadow-sm">
      <table className="w-full text-sm">
        <thead className="bg-gray-100 text-gray-600">
          <tr>
            {reorderable && !readOnly && <th className="w-16 px-3 py-2 text-center">順序</th>}
            <th className="px-4 py-2 text-left">姓名</th>
            <th className="px-4 py-2 text-left">標籤</th>
            <th className="px-4 py-2 text-left">角色</th>
            <th className="px-4 py-2 text-left">可上班班次</th>
            <th className="px-4 py-2 text-left">偏好班次</th>
            <th className="px-4 py-2 text-left">排班方式</th>
            {!readOnly && <th className="px-4 py-2 text-right">操作</th>}
          </tr>
        </thead>
        <tbody>
          {employees.map((emp, idx) => (
            <tr key={emp.id} className="border-t border-gray-100 hover:bg-indigo-50/40">
              {reorderable && !readOnly && (
                <td className="px-3 py-2 text-center">
                  <div className="flex items-center justify-center gap-0.5">
                    <button
                      type="button"
                      disabled={idx === 0}
                      onClick={() => onMoveUp?.(idx)}
                      className="rounded p-1 text-gray-400 hover:bg-gray-200 hover:text-gray-700 disabled:opacity-20"
                      aria-label="上移"
                      title="上移"
                    >
                      <ArrowUp className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      disabled={idx === employees.length - 1}
                      onClick={() => onMoveDown?.(idx)}
                      className="rounded p-1 text-gray-400 hover:bg-gray-200 hover:text-gray-700 disabled:opacity-20"
                      aria-label="下移"
                      title="下移"
                    >
                      <ArrowDown className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </td>
              )}
              <td className={cn('px-4 py-2 font-medium', (emp.resign_date || emp.is_active === 0) ? 'text-gray-400' : 'text-gray-800')}>
                <div className="flex items-center gap-2">
                  <span>{displayName(emp)}</span>
                  {emp.resign_date && (
                    <span
                      className="rounded bg-gray-200 px-1.5 py-0.5 text-[10px] font-semibold text-gray-600"
                      title={`最後上班日 ${emp.resign_date}`}
                    >
                      離職 {emp.resign_date}
                    </span>
                  )}
                  {emp.is_active === 0 && !emp.resign_date && (
                    <span className="rounded bg-red-100 px-1.5 py-0.5 text-[10px] font-semibold text-red-600">
                      已刪除
                    </span>
                  )}
                </div>
              </td>
              <td className="px-4 py-2">
                {emp.tag ? (
                  <span className="inline-flex items-center rounded-md bg-amber-100 px-2 py-0.5 text-xs font-semibold text-amber-800">
                    {emp.tag}
                  </span>
                ) : (
                  <span className="text-gray-400">-</span>
                )}
              </td>
              <td className="px-4 py-2 text-gray-600">
                <div className="flex items-center gap-1.5">
                  <span>{ROLE_LABELS[emp.role]}</span>
                  {(emp.is_trainee || emp.role === 'trainee') && (
                    emp.trainee_end_date ? (
                      emp.trainee_end_date >= todayIso ? (
                        <span
                          className="rounded bg-sky-100 px-1.5 py-0.5 text-[10px] font-semibold text-sky-700"
                          title={`最後一天見習 ${emp.trainee_end_date}，隔天起加入有效人力`}
                        >
                          見習至 {emp.trainee_end_date}
                        </span>
                      ) : (
                        <span
                          className="rounded bg-gray-200 px-1.5 py-0.5 text-[10px] font-semibold text-gray-600"
                          title="已結束見習，現為有效人力"
                        >
                          見習結束 {emp.trainee_end_date}
                        </span>
                      )
                    ) : (
                      <span className="rounded bg-sky-100 px-1.5 py-0.5 text-[10px] font-semibold text-sky-700">
                        見習
                      </span>
                    )
                  )}
                </div>
                {(() => {
                  const ptSummary = formatPtSummary(emp)
                  return ptSummary ? (
                    <div className="text-[11px] text-slate-400">{ptSummary}</div>
                  ) : null
                })()}
              </td>
              <td className="px-4 py-2">
                <div className="flex gap-1">
                  {emp.available_shifts.map((s) => {
                    const style = getShiftStyle(s)
                    return (
                      <span
                        key={s}
                        className={`inline-flex h-6 w-7 items-center justify-center rounded text-xs font-semibold ${style.bg} ${style.text}`}
                      >
                        {s}
                      </span>
                    )
                  })}
                </div>
              </td>
              <td className="px-4 py-2">
                {emp.preferred_shift ? (
                  (() => {
                    const style = getShiftStyle(emp.preferred_shift)
                    return (
                      <span
                        className={`inline-flex h-6 w-7 items-center justify-center rounded text-xs font-semibold ${style.bg} ${style.text}`}
                      >
                        {emp.preferred_shift}
                      </span>
                    )
                  })()
                ) : (
                  <span className="text-gray-400">無</span>
                )}
              </td>
              <td className="px-4 py-2 text-gray-600">
                {emp.tag ? '手動' : emp.scheduling_mode === 'auto' ? '自動' : '手動'}
              </td>
              {!readOnly && (
                <td className="px-4 py-2">
                  <div className="flex justify-end gap-1">
                    <button
                      onClick={() => onEdit(emp)}
                      className="rounded p-1.5 text-gray-500 hover:bg-gray-100 hover:text-indigo-600"
                      aria-label="編輯員工"
                      title="編輯"
                    >
                      <Pencil className="h-4 w-4" />
                    </button>
                    <button
                      onClick={() => onResign?.(emp)}
                      className="rounded p-1.5 text-gray-500 hover:bg-gray-100 hover:text-amber-600"
                      aria-label={emp.resign_date ? '取消離職或修改最後上班日' : '設定離職日'}
                      title={emp.resign_date ? '取消離職 / 修改最後上班日' : '設離職（保留歷史班表）'}
                    >
                      <UserMinus className="h-4 w-4" />
                    </button>
                    <button
                      onClick={() => onDelete(emp)}
                      className="rounded p-1.5 text-gray-500 hover:bg-gray-100 hover:text-red-600"
                      aria-label="刪除員工"
                      title="刪除（僅限沒有班表紀錄者）"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
