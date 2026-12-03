import { Alert, Space, Table, Tag } from 'antd'
import type { ShiftWarningCheck } from '../api/scheduling'

export function ShiftScheduleWarnings({ result }: { result: { operation: string; check?: ShiftWarningCheck | null } }) {
  const { check, operation } = result
  if (!check || check.scope !== 'visible_employees' || !Array.isArray(check.items) ||
      !Number.isInteger(check.total) || check.total < check.items.length ||
      !Number.isInteger(check.exceeded) || !Number.isInteger(check.needs_review) ||
      check.exceeded < 0 || check.needs_review < 0 || check.exceeded + check.needs_review > check.total) {
    return <Alert type="warning" showIcon message={`${operation}，本次排班工时预警结果无法核对`}
      description={check?.reason ?? '请由有权查看排班的同事刷新每周和周期预警，不能据此认定工时未超标。'} style={{ marginBottom: 16 }} />
  }
  const hasIssues = check.exceeded > 0 || check.needs_review > 0
  return <Space direction="vertical" style={{ width: '100%', marginBottom: 16 }}>
    <Alert showIcon type={hasIssues ? 'warning' : 'info'} message={`${operation}，排班工时预警结果`}
      description={!check.total ? '没有命中你可查看员工的已启用周预警或周期预警，不代表工时已核对。' :
        `本次核对${check.total}项，其中${check.exceeded}项超过预警值、${check.needs_review}项暂不能确认。仅核对你可查看的员工及已启用版本；资料再次变化后，请到排班计划刷新。`} />
    {check.truncated && <Alert type="info" message="这里只展示前100项；请到排班计划按月份查看其余结果。" />}
    {!!check.items.length && <Table rowKey={r => `${r.kind}-${r.employee_id}-${r.start_date}-${r.end_date}`} size="small"
      dataSource={check.items} pagination={{ pageSize: 5 }} scroll={{ x: 900 }} columns={[
        { title: '员工', render: (_, r) => `${r.employee_name}（${r.employee_no}）` },
        { title: '核对范围', render: (_, r) => `${r.kind === 'weekly' ? '完整周' : '完整周期'}：${r.start_date} 至 ${r.end_date}` },
        { title: '已核对净工时', render: (_, r) => r.known_hours == null ? '暂不能确认' : `${r.known_hours} 小时` },
        { title: '预警值', render: (_, r) => r.threshold_hours == null ? '待核对' : `${r.threshold_hours} 小时` },
        { title: '结果', render: (_, r) => <Space direction="vertical"><Tag color={r.status === 'ok' ? 'green' : 'orange'}>{r.status === 'ok' ? '未超标' : r.status === 'exceeded' ? '超过预警值' : '暂不能确认'}</Tag>{r.status === 'exceeded' && r.message}{r.issues.map((issue, i) => <span key={i}>{issue}</span>)}</Space> },
        { title: '规则版本', render: (_, r) => `${r.rule_name}${r.rule_version ? ` · 第${r.rule_version}版` : ''}` },
      ]} />}
  </Space>
}
