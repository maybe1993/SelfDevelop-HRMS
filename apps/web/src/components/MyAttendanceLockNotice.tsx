import { Alert } from 'antd'

export function MyAttendanceLockNotice({ periods }: {
  periods?: { start_date: string; end_date: string }[]
}) {
  if (!periods?.length) return null
  return <Alert type="info" showIcon style={{ marginBottom: 16 }}
    message="你有已锁定的考勤日期"
    description={<>
      <p>以下为本人已锁定的排班日期，包含所选月份前后相邻一天的锁定：</p>
      <ul style={{ maxHeight: 160, overflowY: 'auto' }}>
        {periods.map(row => <li key={`${row.start_date}/${row.end_date}`}>{row.start_date} 至 {row.end_date}</li>)}
      </ul>
      <p style={{ marginBottom: 0 }}>如需更改有关排班、打卡或请假、加班、补卡记录，请联系考勤管理员核对。跨夜记录可能影响相邻日期。确需修改时，由考勤管理员填写原因并解锁，再点「刷新」查看最新状态。</p>
    </>} />
}
