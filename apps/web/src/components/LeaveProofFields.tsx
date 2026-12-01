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
  const [pending, setPending] = useState<File>()
  const [uploading, setUploading] = useState(false)
  const sending = useRef(false)
  const fileInput = useRef<HTMLInputElement>(null)
  useEffect(() => () => { sequence.current++ }, [])
  const choose = (file?: File) => {
    if (sending.current) return
    onChange?.(undefined)
    setPending(file)
    if (!file && fileInput.current) fileInput.current.value = ''
    setMessage('')
    setError(false)
  }
  const upload = async () => {
    if (!pending || sending.current) return
    const file = pending
    sending.current = true
    setUploading(true)
    const turn = ++sequence.current
    onChange?.(undefined)
    setError(false)
    setMessage('正在上传证明，请稍候。')
    try {
      const proof = await leaveProofApi.upload(file, employeeId)
      if (turn !== sequence.current) return
      setPending(undefined)
      if (fileInput.current) fileInput.current.value = ''
      setMessage('已上传：' + proof.filename)
      onChange?.(proof.id)
    } catch (e) {
      if (turn !== sequence.current) return
      setError(true)
      setMessage(e instanceof Error ? e.message : '证明暂未上传成功，请重试或重新选择文件。')
    } finally {
      if (turn === sequence.current) {
        sending.current = false
        setUploading(false)
      }
    }
  }
  return <div>
    <input ref={fileInput} aria-label="选择请假证明" type="file" disabled={uploading} accept=".pdf,.jpg,.jpeg,.png" onChange={event => {
      const file = event.target.files?.[0]
      if (file) choose(file)
    }} />
    {pending && !uploading && <div>
      <p style={{overflowWrap:'anywhere'}}>待上传文件：{pending.name}</p>
      <Button htmlType="button" onClick={() => void upload()}
        style={{whiteSpace:'normal', overflowWrap:'anywhere', height:'auto', maxWidth:'100%'}}>确认上传〔{pending.name}〕</Button>
      <Button htmlType="button" type="text" onClick={() => choose()}>取消选择</Button>
    </div>}
    {message && <div role={error ? 'alert' : 'status'}>{message}</div>}
  </div>
}

export function LeaveProofField({ employeeId }: { employeeId?: number }) {
  return <Form.Item name="proof_id" label="请假证明" preserve={false}
    extra="请选择一份 PDF、JPG 或 PNG 原件（最大 5 MB），核对文件名后点击确认上传。"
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
