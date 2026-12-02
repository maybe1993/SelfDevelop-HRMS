import { useEffect, useState } from 'react'
import { Alert, Button, List, Modal, Space, Typography } from 'antd'
import { api } from '../api/client'
import { useCurrentPage } from '../utils/use-current-page'

type Attachment = { id: string; filename: string; size_bytes: number }

function FileList({ contractId, self, allowUpload }: { contractId: number; self: boolean; allowUpload: boolean }) {
  const endpoint = '/v1/' + (self ? 'my' : 'hr') + '/contracts/' + contractId + '/attachments'
  const [files, setFiles] = useState<Attachment[]>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const active = useCurrentPage()

  useEffect(() => {
    let current = true
    setFiles(undefined)
    setError('')
    api.get<{ items: Attachment[] }>(endpoint).then(result => {
      if (current) setFiles(result.items)
    }, reason => {
      if (current) setError(reason instanceof Error ? reason.message : '暂时无法读取合同原件。')
    })
    return () => { current = false }
  }, [endpoint, attempt])

  async function download(file: Attachment) {
    setBusy(true)
    setError('')
    try {
      const result = await api.download(endpoint + '/' + encodeURIComponent(file.id) + '/download')
      if (!active()) return
      if (!result.blob.size || result.blob.size !== file.size_bytes) throw new Error('文件未下载完整，请重试。')
      const url = URL.createObjectURL(result.blob)
      const link = document.createElement('a')
      link.href = url
      link.download = file.filename
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (reason) {
      if (active()) setError(reason instanceof Error ? reason.message : '暂时无法下载这份合同原件。')
    } finally {
      if (active()) setBusy(false)
    }
  }

  async function upload(file: File) {
    if (file.size < 1 || file.size > 16 * 1024 * 1024 || !/\.(pdf|jpe?g|png)$/i.test(file.name)) {
      setError('请选择 PDF、JPG 或 PNG 文件，当前每份最大 16 MB。')
      return
    }
    setBusy(true)
    setError('')
    try {
      const data = new FormData()
      data.append('file', file)
      const saved = await api.upload<Attachment>(endpoint, data)
      if (!saved.id || saved.size_bytes !== file.size) throw new Error('合同原件未保存完整，请重试。')
      if (active()) setAttempt(n => n + 1)
    } catch (reason) {
      if (active()) setError(reason instanceof Error ? reason.message : '暂时无法上传合同原件。')
    } finally {
      if (active()) setBusy(false)
    }
  }

  return <Space direction="vertical" style={{ width: '100%' }}>
    {error && <Alert type="warning" message={error} action={!files && <Button onClick={() => setAttempt(n => n + 1)}>重试</Button>} />}
    {allowUpload && <label>上传已签署的合同原件（员工本人可下载）
      <input type="file" accept=".pdf,.jpg,.jpeg,.png" disabled={busy || !files} onChange={event => {
        const file = event.target.files?.[0]
        event.target.value = ''
        if (file) void upload(file)
      }} />
      <Typography.Text type="secondary">请选择该员工签署的合同或补充协议，当前每份最大 16 MB。</Typography.Text>
    </label>}
    {!files && !error && <span>正在读取合同原件…</span>}
    {files && <List dataSource={files} locale={{ emptyText: '这份合同还没有已上传的原件' }}
      renderItem={file => <List.Item actions={[<Button key="download" disabled={busy} onClick={() => void download(file)}>下载</Button>]}>
        {file.filename}
      </List.Item>} />}
  </Space>
}

export function ContractAttachments({ contractId, contractNo, self = false, allowUpload = false }: {
  contractId: number; contractNo: string; self?: boolean; allowUpload?: boolean
}) {
  const [open, setOpen] = useState(false)
  return <>
    <Button size="small" onClick={() => setOpen(true)}>查看合同原件</Button>
    <Modal open={open} title={'合同原件 · ' + contractNo} footer={null} onCancel={() => setOpen(false)}>
      {open && <FileList key={contractId} contractId={contractId} self={self} allowUpload={allowUpload} />}
    </Modal>
  </>
}
