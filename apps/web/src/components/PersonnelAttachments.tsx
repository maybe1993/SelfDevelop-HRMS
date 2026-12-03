import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Checkbox, List, Modal, Space, Tag, Typography } from 'antd'
import { api } from '../api/client'

interface Attachment {
  id: string
  filename: string
  size_bytes: number
  visible_to_employee?: boolean
}

const MAX_BYTES = 16 * 1024 * 1024

function AttachmentFiles({ endpoint, self, allowUpload }: { endpoint: string; self: boolean; allowUpload: boolean }) {
  const [files, setFiles] = useState<Attachment[]>()
  const [file, setFile] = useState<File | null>(null)
  const [visible, setVisible] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const mounted = useRef(false)
  const input = useRef<HTMLInputElement>(null)
  useEffect(() => { mounted.current = true; return () => { mounted.current = false } }, [])

  useEffect(() => {
    let active = true
    setFiles(undefined)
    api.get<{ items: Attachment[] }>(endpoint).then(result => {
      if (active) setFiles(result.items)
    }, reason => {
      if (active) setError(reason instanceof Error ? reason.message : '暂时无法读取档案附件。')
    })
    return () => { active = false }
  }, [endpoint, refresh])

  async function download(item: Attachment) {
    setBusy(true)
    setError('')
    try {
      const result = await api.download(endpoint + '/' + encodeURIComponent(item.id) + '/download')
      if (!mounted.current) return
      if (result.blob.size !== item.size_bytes) throw new Error('文件未下载完整，请重试。')
      const url = URL.createObjectURL(result.blob)
      const link = document.createElement('a')
      link.href = url
      link.download = item.filename
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (reason) {
      if (mounted.current) setError(reason instanceof Error ? reason.message : '暂时无法下载这份附件。')
    } finally {
      if (mounted.current) setBusy(false)
    }
  }

  async function upload() {
    if (!allowUpload || busy || !file) return
    setBusy(true)
    setError('')
    try {
      const data = new FormData()
      data.append('file', file)
      data.append('visible_to_employee', String(visible))
      const saved = await api.upload<Attachment>(endpoint, data)
      if (!mounted.current) return
      if (!saved.id || saved.size_bytes !== file.size || saved.visible_to_employee !== visible) {
        throw new Error('未能核对保存结果，请重新打开附件核对。')
      }
      if (input.current) input.current.value = ''
      setFile(null)
      setVisible(false)
      setRefresh(value => value + 1)
    } catch (reason) {
      if (mounted.current) setError(reason instanceof Error ? reason.message : '暂时无法上传档案附件。')
    } finally {
      if (mounted.current) setBusy(false)
    }
  }

  return <Space direction="vertical" style={{ width: '100%' }}>
    {error && <Alert showIcon type="error" message={error} action={!files && <Button onClick={() => {
      setError('')
      setRefresh(value => value + 1)
    }}>重试</Button>} />}
    {allowUpload && <Space direction="vertical">
      <label htmlFor="personnel-file-upload">选择人事档案附件</label>
      <input id="personnel-file-upload" ref={input} type="file" accept=".pdf,.jpg,.jpeg,.png" disabled={busy || !files}
        onChange={event => {
          setVisible(false)
          setError('')
          const next = event.target.files?.[0]
          if (next && (next.size < 1 || next.size > MAX_BYTES || !/\.(pdf|jpe?g|png)$/i.test(next.name))) {
            setFile(null)
            event.target.value = ''
            setError('请选择 PDF、JPG 或 PNG 文件，每份最大 16 MB。')
            return
          }
          setFile(next ?? null)
        }} />
      <Typography.Text type="secondary">用于普通人事档案材料，每份最大 16 MB。合同和工资原件请在对应页面办理。</Typography.Text>
      <Checkbox checked={visible} disabled={busy || !file} onChange={event => setVisible(event.target.checked)}>
        允许员工本人查看和下载这份附件
      </Checkbox>
      <Button type="primary" disabled={!file || !files || busy} loading={busy && !!file} onClick={() => void upload()}>保存附件</Button>
    </Space>}
    {!files && !error && <span>正在读取档案附件…</span>}
    {files && <List dataSource={files} rowKey="id" locale={{ emptyText: self ? '暂无可查看的档案附件' : '尚未上传人事档案附件' }}
      renderItem={item => <List.Item actions={[<Button key="download" disabled={busy} onClick={() => void download(item)}>下载</Button>]}>
        <Space wrap>
          {item.filename}
          {!self && <Tag>{item.visible_to_employee ? '员工本人可查看' : '仅授权 HR 可查看'}</Tag>}
        </Space>
      </List.Item>} />}
  </Space>
}

export function PersonnelAttachments({ employeeId, allowUpload = false }: { employeeId?: number; allowUpload?: boolean }) {
  const [open, setOpen] = useState(false)
  const self = employeeId == null
  const endpoint = self ? '/v1/my/personnel-attachments' : '/v1/hr/employees/' + employeeId + '/attachments'
  const title = self ? '我的档案附件' : '人事档案附件'
  return <>
    <Button size="small" onClick={() => setOpen(true)}>{title}</Button>
    <Modal open={open} title={title} footer={null} onCancel={() => setOpen(false)}>
      {open && <AttachmentFiles key={endpoint} endpoint={endpoint} self={self} allowUpload={!self && allowUpload} />}
    </Modal>
  </>
}
