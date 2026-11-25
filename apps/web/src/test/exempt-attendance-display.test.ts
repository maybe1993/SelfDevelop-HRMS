import { expect,it } from 'vitest'
import { attendanceDisplay,summarize,attendanceExceptionText } from '../utils/attendance'
it('汇总使用处理后出勤，原卡异常保留且不增加加班',()=>{
 const raw={standard_minutes:480,actual_minutes:0,late_minutes:0,early_leave_minutes:0,is_absent:true,is_missing_punch:true,exceptions:'absent',leave_minutes:0,workday_ot_minutes:0,restday_ot_minutes:0,holiday_ot_minutes:0}
 const full={...raw,actual_minutes:480,is_absent:false,is_missing_punch:false,exceptions:null};const value=attendanceDisplay({...raw,attendance_result:full});expect(summarize([value])).toMatchObject({actualMinutes:480,absentDays:0,missingDays:0,totalOt:0});expect(value.raw_attendance?.actual_minutes).toBe(0);expect(raw.is_absent).toBe(true);expect(attendanceExceptionText({...raw,exceptions:null})).toBe('旷工、缺卡')
})
it('未配置结果保持旧字段，可靠0不回落原工时',()=>{const old={actual_minutes:180};expect(attendanceDisplay(old)).toBe(old);expect(attendanceDisplay({...old,attendance_result:{standard_minutes:0,actual_minutes:0,late_minutes:0,early_leave_minutes:0,is_absent:false,is_missing_punch:false,exceptions:null,leave_minutes:0}}).actual_minutes).toBe(0)})
