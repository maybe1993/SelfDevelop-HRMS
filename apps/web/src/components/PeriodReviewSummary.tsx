import { Descriptions, Space, Tag, Typography } from 'antd'
import type { PeriodReview, PeriodReviewState } from '../api/attendance-period-reviews'

export const periodReviewLabels: Record<PeriodReviewState, string> = {
  waiting: '待回复', overdue: '到期未确认', confirmed: '本人已确认', feedback: '本人有异议',
  kept: '已保留现状', locked: '已锁定', unlocked: '原锁定已解除',
}

const localDateTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})

export function PeriodReviewSummary({ review }: { review: PeriodReview }) {
  const s = review.summary
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Space wrap>
      <Typography.Text strong>{review.start_date} 至 {review.end_date}</Typography.Text>
      <Tag color={review.state === 'overdue' || review.state === 'feedback' ? 'orange' : undefined}>
        {periodReviewLabels[review.state]}
      </Tag>
      {review.superseded && <Tag>历史版本</Tag>}
    </Space>
    <Typography.Text>回复截止 {review.deadline}（上海时间）</Typography.Text>
    <Descriptions column={2} size="small">
      <Descriptions.Item label="排班工时">{s.scheduled_minutes} 分钟</Descriptions.Item>
      <Descriptions.Item label="实际出勤">{s.actual_minutes} 分钟</Descriptions.Item>
      <Descriptions.Item label="请假">{s.leave_minutes} 分钟</Descriptions.Item>
      <Descriptions.Item label="加班">{s.overtime_minutes} 分钟</Descriptions.Item>
      <Descriptions.Item label="迟到／早退">{s.late_minutes}／{s.early_leave_minutes} 分钟</Descriptions.Item>
      <Descriptions.Item label="缺卡／旷工">{s.missing_punch_days}／{s.absent_days} 天</Descriptions.Item>
    </Descriptions>
    {review.published_by_name && <Typography.Text type="secondary">
      发送人 {review.published_by_name} · {localDateTime.format(new Date(review.published_at))}
    </Typography.Text>}
    {review.response && <Typography.Text type="secondary">
      回复时间 {localDateTime.format(new Date(review.response.at))}
    </Typography.Text>}
    {review.response?.comment && <Typography.Paragraph>员工异议　{review.response.comment}</Typography.Paragraph>}
    {review.decision && <Typography.Paragraph>
      {review.decision.actor_name && <>操作人 {review.decision.actor_name} · </>}
      办理时间 {localDateTime.format(new Date(review.decision.at))}
      <br />办理原因　{review.decision.reason}
    </Typography.Paragraph>}
  </Space>
}
