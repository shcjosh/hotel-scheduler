import type { EmployeeStats } from '../../api/stats'
import { ROLE_LABELS } from '../../utils/roles'
import { traineeEndInMonthLabel } from '../../utils/employee'
import { cn } from '../../utils/cn'
import { getShiftStyle } from '../../utils/shift'

const SHIFT_COLS = ['A', 'B', 'C', 'D', 'M', 'OFF'] as const

interface LeaveTypeInfo {
  code: string
  name: string
  color_bg: string
  color_text: string
}

export function EmployeeStatsTable({
  rows,
  leaveTypes,
  year,
  month,
}: { rows: EmployeeStats[]; leaveTypes: LeaveTypeInfo[]; year?: number; month?: number }) {
  return (
    <div className="overflow-auto rounded-lg border border-gray-200 bg-white shadow-sm">
      <table className="w-full text-sm">
        <thead className="bg-gray-100 text-gray-600">
          <tr>
            <th className="sticky left-0 bg-gray-100 px-3 py-2 text-left">員工</th>
            <th className="px-2 py-2 text-left">角色</th>
            {SHIFT_COLS.map((s) => (
              <th key={s} className="px-2 py-2 text-right">{s === 'OFF' ? '休' : s}</th>
            ))}
            {leaveTypes.map((lt) => (
              <th key={lt.code} className="px-2 py-2 text-right">{lt.name}</th>
            ))}
            <th className="px-2 py-2 text-right">請假合計</th>
            <th className="px-2 py-2 text-right">總上班</th>
            <th className="px-2 py-2 text-right">週末上班</th>
            <th className="px-2 py-2 text-right">最長連班</th>
            <th className="px-2 py-2 text-right">連休次數</th>
            <th className="px-2 py-2 text-right">上月連休</th>
            <th className="px-2 py-2 text-right">偏好滿足</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((e) => {
            const endLabel = year && month ? traineeEndInMonthLabel(e, year, month) : null
            return (
            <tr key={e.employee_id} className="border-t border-gray-100 hover:bg-indigo-50/40">
              <td className="sticky left-0 bg-white px-3 py-1.5 font-medium text-gray-800">
                {e.nickname ? `${e.nickname} ${e.employee_name}` : e.employee_name}
              </td>
              <td className="px-2 py-1.5 text-gray-600">
                <span className="inline-flex items-center gap-1">
                  <span>{ROLE_LABELS[e.role as keyof typeof ROLE_LABELS] ?? e.role}</span>
                  {(e.is_trainee || e.role === 'trainee') && (
                    <span className="rounded bg-sky-100 px-1.5 py-0.5 text-[10px] font-semibold text-sky-700">
                      {endLabel ? `見習至 ${endLabel}` : '見習'}
                    </span>
                  )}
                </span>
              </td>
              {SHIFT_COLS.map((s) => (
                <td key={s} className={cn('px-2 py-1.5 text-right font-medium', getShiftStyle(s).text)}>
                  {e.shift_counts[s] ?? 0}
                </td>
              ))}
              {leaveTypes.map((lt) => (
                <td key={lt.code} className="px-2 py-1.5 text-right text-gray-600">
                  {e.leave_type_counts?.[lt.code] ?? 0}
                </td>
              ))}
              <td className="px-2 py-1.5 text-right font-semibold text-gray-800">{e.total_leave_days}</td>
              <td className="px-2 py-1.5 text-right font-semibold text-gray-800">{e.total_work_days}</td>
              <td className="px-2 py-1.5 text-right text-gray-600">{e.weekend_work_count}</td>
              <td className={cn('px-2 py-1.5 text-right', e.max_consecutive_work > 5 ? 'font-bold text-red-600' : 'text-gray-600')}>
                {e.max_consecutive_work}
              </td>
              <td className={cn('px-2 py-1.5 text-right', e.consecutive_off_count === 2 ? 'text-green-600' : 'font-bold text-orange-600')}>
                {e.consecutive_off_count}/2
              </td>
              <td className="px-2 py-1.5 text-right">
                {e.last_month_consecutive_off == null ? (
                  <span className="text-gray-400">-</span>
                ) : (
                  <span className={e.prefer_two_off ? 'font-semibold text-blue-700' : 'text-gray-600'}>
                    {e.last_month_consecutive_off}/2
                    {e.prefer_two_off && <span className="ml-1 rounded bg-blue-100 px-1 py-0.5 text-[10px]">優先2次</span>}
                  </span>
                )}
              </td>
              <td className="px-2 py-1.5 text-right text-gray-600">{e.preferred_satisfied}</td>
            </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
