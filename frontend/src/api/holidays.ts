import { apiClient } from './client'

export interface MonthHolidaysResponse {
  year: number
  month: number
  holidays: Record<string, string>
  default_holidays: Record<string, string>
  is_custom: boolean
  has_lunar_defaults: boolean
}

export async function getMonthHolidays(
  year: number,
  month: number,
): Promise<MonthHolidaysResponse> {
  const { data } = await apiClient.get<MonthHolidaysResponse>(`/holidays/${year}/${month}`)
  return data
}

export async function updateMonthHolidays(
  year: number,
  month: number,
  holidays: Record<string, string>,
): Promise<MonthHolidaysResponse> {
  const { data } = await apiClient.put<MonthHolidaysResponse>(`/holidays/${year}/${month}`, {
    holidays,
  })
  return data
}

export async function resetMonthHolidays(
  year: number,
  month: number,
): Promise<MonthHolidaysResponse> {
  const { data } = await apiClient.delete<MonthHolidaysResponse>(`/holidays/${year}/${month}`)
  return data
}
