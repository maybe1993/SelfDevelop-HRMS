import { api } from './client'
type Option = { id: number; name: string }
export type AttendanceOptions = { departments: Option[]; positions: Option[] }
export const attendanceOptionsApi = {
  load: async () => {
    const value = await api.get<AttendanceOptions>('/v1/attendance/settings/selector-options')
    for (const rows of [value?.departments, value?.positions]) {
      if (!Array.isArray(rows) || rows.some(x => !Number.isSafeInteger(x.id) || x.id <= 0 || typeof x.name !== 'string' || !x.name.trim())
        || new Set(rows.map(x => x.id)).size !== rows.length) {
        throw new Error('部门或职位名单未完整读取，请重新加载后再处理。')
      }
    }
    return value
  },
}
