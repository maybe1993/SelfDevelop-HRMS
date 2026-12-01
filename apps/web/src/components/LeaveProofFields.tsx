import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Form } from 'antd'
import { leaveProofApi, type LeaveProof } from '../api/leave-proofs'

function ChooseProof({ employeeId, onChange }: {
  employeeId?: number
  value?: string
  onChange?: (id: string | undefined) => void
}) {
  const sequence = useRef(0)
  const [message, setMessage] = useState('')
  const [error, setError] = useState(false)
  useEffect(() => () => { sequence.current++ }, [])
  const upload = async (file: File) => {
    const turn = ++sequence.current
    onChange?.(undefined)
    setError(false)
    setMessage('正在上传证明，请稍候。')
    try {
      const proof = await leaveProofApi.upload(file, employeeId)
      if (turn !== sequence.current) return
      setMessage('已上传：' + proof.filename)
      onChange?.(proof.id)
    } catch (e) {
      if (turn !== sequence.current) return
      setError(true)
      setMessage(e instanceof Error ? e.message : '证明暂未上传成功，请重新选择文件。')
    }
  }
  return <div>
    <input aria-label="选择请假证明" type="file" accept=".pdf,.jpg,.jpeg,.png" onChange={event => {
      const file = event.target.files?.[0]
      event.target.value = ''
      if (file) void upload(file)
    }} />
    {message && <div role={error ? 'alert' : 'status'}>{message}</div>}
  </div>
}

export function LeaveProofField({ employeeId }: { employeeId?: number }) {
  return <Form.Item name="proof_id" label="请假证明" preserve={false}
    extra="请上传一份 PDF、JPG 或 PNG 原件，最大为 5 MB。"
    rules={[{ required: true, message: '请先上传这次请假的证明。' }]}>
    <ChooseProof employeeId={employeeId} />
  </Form.Item>
}

export function LeaveProofDownload({ proof }: { proof: LeaveProof }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const sequence = useRef(0)
  const downloads = useRef(new Map<number, () => void>())
  useEffect(() => () => {
    sequence.current++
    for (const [timer, release] of downloads.current) {
      window.clearTimeout(timer)
      release()
    }
    downloads.current.clear()
  }, [proof.id])
  async function download() {
    if (busy) return
    const turn = ++sequence.current
    setBusy(true)
    setError('')
    try {
      const blob = await leaveProofApi.download(proof)
      if (turn !== sequence.current) return
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = proof.filename
      link.click()
      const release = () => URL.revokeObjectURL(url)
      const timer = window.setTimeout(() => {
        release()
        downloads.current.delete(timer)
      }, 2500)
      downloads.current.set(timer, release)
    } catch (e) {
      if (turn === sequence.current) setError(e instanceof Error ? e.message : '证明暂时无法下载，请重试。')
    } finally {
      if (turn === sequence.current) setBusy(false)
    }
  }
  return <div>
    <Button size="small" type="link" loading={busy} onClick={() => void download()}>下载请假证明：{proof.filename}</Button>
    {error && <Alert type="warning" message={error} />}
  </div>
}
