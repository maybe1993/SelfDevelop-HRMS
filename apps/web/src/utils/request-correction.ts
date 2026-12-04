import type { MyRequest, portalApi } from '../api/portal'
import { requestTitle } from './request-labels'

export type RequestDetail = Awaited<ReturnType<typeof portalApi.requestDetail>>

export function correctionForm(row: MyRequest, detail: RequestDetail) {
  if (detail.instance_id !== row.instance_id || detail.business_type !== row.business_type
      || detail.status !== 'rejected' || detail.can_resubmit !== true) {
    throw new Error(detail.resubmit_message || '这份申请的状态已变化，请关闭窗口并刷新我的申请。')
  }
  const form = detail.form
  const common = { request_type: row.business_type, title: requestTitle(row.business_type, form.title), detail: form.note }
  switch (row.business_type) {
    case 'outing':
      return {...common, outing_destination:form.destination, outing_date:form.date,
        outing_start:form.start_time, outing_end:form.end_time}
    case 'business_trip':
      return {...common, trip_destination:form.destination, trip_start:form.start_date,
        trip_end:form.end_date, trip_start_time:form.start_time, trip_end_time:form.end_time}
    case 'training':
      return {...common, training_plan_id:form.training_plan_id}
    case 'makeup': {
      if (!['punch_in','punch_out'].includes(String(form.punch_type))) {
        throw new Error('原补卡记录缺少打卡类型，请联系考勤管理员核对。')
      }
      const side = form.punch_type === 'punch_out' ? 'correct_out' : 'correct_in'
      return {...common, request_type:'punch_correction', punch_work_date:form.work_date,
        punch_type:form.correct_existing ? side : form.out_date || form.out_time ? 'both' : form.punch_type,
        punch_date:form.date, punch_time:form.time, punch_out_date:form.out_date, punch_out_time:form.out_time,
        punch_time_occurrence:form.time_occurrence, punch_out_time_occurrence:form.out_time_occurrence}
    }
    default:
      throw new Error('暂时无法打开这类申请，请刷新后重新查看。')
  }
}

export function correctionDetail(original: RequestDetail, detail: Record<string, unknown>) {
  // 服务器会把改动合入原申请。员工清空的说明和取消的第二张卡也要明确送出。
  const edited = {...detail, note:detail.note ?? null}
  if (original.business_type === 'makeup') return {...edited, correct_existing:detail.correct_existing === true,
    out_date:detail.out_date ?? null, out_time:detail.out_time ?? null,
    ...(original.form.time_occurrence && !detail.time_occurrence ? {time_occurrence:null} : {}),
    ...(original.form.out_time_occurrence && !detail.out_time_occurrence ? {out_time_occurrence:null} : {})}
  if (original.business_type === 'business_trip' && original.form.time_mode !== 'specified') {
    const {time_mode, start_time, end_time, ...datesOnly} = edited as Record<string, unknown>
    return datesOnly
  }
  return edited
}
