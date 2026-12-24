import { apiClient } from './client'

export interface MonthMeetingsResponse {
  year: number
  month: number
  days: number[]
  default_days: number[]
  is_custom: boolean
}

export async function getMonthMeetings(
  year: number,
  month: number,
): Promise<MonthMeetingsResponse> {
  const { data } = await apiClient.get<MonthMeetingsResponse>(`/meetings/${year}/${month}`)
  return data
}

export async function updateMonthMeetings(
  year: number,
  month: number,
  days: number[],
): Promise<MonthMeetingsResponse> {
  const { data } = await apiClient.put<MonthMeetingsResponse>(`/meetings/${year}/${month}`, {
    days,
  })
  return data
}

export async function resetMonthMeetings(
  year: number,
  month: number,
): Promise<MonthMeetingsResponse> {
  const { data } = await apiClient.delete<MonthMeetingsResponse>(`/meetings/${year}/${month}`)
  return data
}
