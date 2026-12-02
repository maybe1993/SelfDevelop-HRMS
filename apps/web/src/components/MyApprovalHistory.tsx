import { useEffect, useState } from 'react'
import { Alert, Button, List, Modal, Spin, Typography } from 'antd'
import { portalApi } from '../api/portal'

type RecordItem = Awaited<ReturnType<typeof portalApi.requestDetail>>['timeline'][number]
const labels: Record<string, string> = {
  submit: '提交申请', resubmit: '修改后重新提交', step_note: '审批人补充说明',
  approve: '审批通过', reject: '驳回', reject_to_applicant: '驳回给提交人',
  admin_reject: '管理员驳回', admin_return: '管理员退回', admin_approve: '管理员批准',
  return_applicant: '退回给提交人', return_previous: '退回上一步', review_again: '重新审批',
  add_before: '前加签', add_after: '后加签', transfer: '转交', cc: '抄送', notify: '通知',
  withdraw: '撤回', terminate: '终止', urge: '催办', auto_approve: '自动通过',
}
export function MyApprovalHistory({id, close}: {id: number; close: () => void}) {
  const [items,setItems] = useState<RecordItem[]>()
  const [error,setError] = useState('')
  const [attempt,setAttempt] = useState(0)
  useEffect(() => {
    let current = true
    setError(''); setItems(undefined)
    portalApi.requestDetail(id).then(detail => {
      if (detail.instance_id !== id) throw new Error('请重新打开这份申请。')
      if (current) setItems(detail.timeline)
    }).catch(err => {if (current) setError(err instanceof Error ? err.message : '暂时无法读取办理记录。')})
    return () => {current = false}
  }, [id, attempt])
  return <Modal open title="我的申请办理记录" footer={null} onCancel={close}>
    {error ? <Alert type="warning" message={error} action={<Button onClick={() => setAttempt(i=>i+1)}>重试</Button>}/> :
      items ? <List dataSource={items} locale={{emptyText:'暂无办理记录'}} renderItem={item => <List.Item>
        <div><Typography.Text strong>{labels[item.action] ?? '流程办理'}</Typography.Text>
          {item.at && <Typography.Text type="secondary"> · {new Date(item.at).toLocaleString('zh-CN', {timeZone:'Asia/Shanghai', hour12:false})}</Typography.Text>}
          {item.comment && <div style={{whiteSpace:'pre-wrap', overflowWrap:'anywhere'}}>{item.comment}</div>}
        </div>
      </List.Item>}/> : <Spin/>}
  </Modal>
}
