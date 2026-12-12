import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { Alert, Button, Input, Modal, Space, Table } from 'antd'
import dayjs from 'dayjs'
import { api, ApiError, isWriteResultUnconfirmed } from '../api/client'
import { useCurrentPage } from '../utils/use-current-page'
import { useRoleAccess } from './RoleAccess'

type Kind = 'tax' | 'insurance'
type ExportRecord = {
  id: number
  created_at: string
  operator: string
  scope: string
  employee_count: number
}
type DeclarationPreview = {
  kind: Kind
  period: string
  scope: string
  employee_count: number
  token: string
  items: ExportRecord[]
}

const settings = {
  tax: {
    label: '个税',
    read: 'payroll:read',
    permission: 'payroll:tax_export',
    field: 'payroll:view_amount',
    context: 'payroll',
    amounts: '个税申报金额',
  },
  insurance: {
    label: '社保',
    read: 'insurance:read',
    permission: 'insurance:declaration_export',
    field: 'insurance:view_base',
    context: 'insurance',
    amounts: '社保申报金额',
  },
}
const excelType = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
const readError = (error: unknown) => error instanceof Error ? error.message : '暂时无法读取申报资料，请重新核对。'

export function DeclarationExportButton({ kind, period }: { kind: Kind; period: string }) {
  const access = useRoleAccess()
  const [open, setOpen] = useState(false)
  const config = settings[kind]
  if (!access.can(config.read) || !access.can(config.permission) || !access.canView(config.field, config.context)) return null

  return <>
    <Button onClick={() => setOpen(true)}>导出{config.label}申报资料</Button>
    {open && <DeclarationDialog kind={kind} initialPeriod={period} close={() => setOpen(false)} />}
  </>
}

function DeclarationDialog({ kind, initialPeriod, close }: { kind: Kind; initialPeriod: string; close: () => void }) {
  const [period, setPeriod] = useState(initialPeriod)
  const periodId = useId()
  const config = settings[kind]
  return <Modal open title={config.label + '申报资料导出'} width={760} footer={null} onCancel={close}>
    <Space direction="vertical" style={{ width: '100%' }}>
      <Space>
        <label htmlFor={periodId}>申报月份</label>
        <Input id={periodId} type="month" placeholder="YYYY-MM" value={period} onChange={event => setPeriod(event.target.value)} />
      </Space>
      <p>按权限筛选本人负责范围内的人员，取当月当前已锁定的工资明细。范围受限时，仅汇总未按借调分段的工资明细。</p>
      <p>Excel 包含工号、姓名、月份和{config.amounts}。每次导出会留下记录。</p>
      {/^[0-9]{4}-(0[1-9]|1[0-2])$/.test(period)
        ? <DeclarationPeriod key={period} kind={kind} period={period} />
        : <p>请选择申报月份。</p>}
    </Space>
  </Modal>
}

function DeclarationPeriod({ kind, period }: { kind: Kind; period: string }) {
  const isCurrentPage = useCurrentPage()
  const operation = useRef(0)
  const exporting = useRef(false)
  const [preview, setPreview] = useState<DeclarationPreview | null>(null)
  const [busy, setBusy] = useState<'reading' | 'exporting' | null>('reading')
  const [error, setError] = useState('')
  const [downloadStarted, setDownloadStarted] = useState(false)
  const path = '/v1/payroll/declarations/' + kind + '/' + period

  const read = useCallback(async () => {
    const turn = ++operation.current
    setPreview(null)
    setBusy('reading')
    setError('')
    try {
      const result = await api.get<DeclarationPreview>(path)
      if (!isCurrentPage() || turn !== operation.current) return
      if (result?.kind !== kind || result.period !== period || typeof result.scope !== 'string'
          || !Number.isInteger(result.employee_count) || result.employee_count < 0
          || !Array.isArray(result.items)
          || (result.employee_count > 0 && (typeof result.token !== 'string' || !result.token))) {
        throw new Error('没有收到完整的申报范围，请重新核对。')
      }
      setPreview(result)
    } catch (reason) {
      if (isCurrentPage() && turn === operation.current) setError(readError(reason))
    } finally {
      if (isCurrentPage() && turn === operation.current) setBusy(null)
    }
  }, [isCurrentPage, kind, path, period])

  useEffect(() => {
    void read()
    return () => { operation.current += 1 }
  }, [read])

  async function download() {
    if (!isCurrentPage() || busy || exporting.current || !preview?.token || preview.employee_count === 0) return
    const turn = ++operation.current
    exporting.current = true
    setPreview(null)
    setBusy('exporting')
    setError('')
    setDownloadStarted(false)
    try {
      const file = await api.postDownload(path, { token: preview.token })
      if (!isCurrentPage() || turn !== operation.current) return
      if (!file?.blob?.size || file.contentType.split(';')[0].trim() !== excelType) {
        setError('没有收到完整的 Excel 文件。请先重新核对导出记录。')
        return
      }
      const url = URL.createObjectURL(file.blob)
      const release = URL.revokeObjectURL.bind(URL)
      const link = document.createElement('a')
      link.href = url
      link.download = kind + '-' + period + '.xlsx'
      document.body.append(link)
      try {
        link.click()
      } finally {
        link.remove()
        window.setTimeout(() => release(url), 1000)
      }
      setDownloadStarted(true)
      await read()
    } catch (reason) {
      if (!isCurrentPage() || turn !== operation.current) return
      if (reason instanceof ApiError && reason.status === 409) {
        setError('申报资料或可导出范围有变化。请重新核对本月范围和人数后再导出。')
      } else if (isWriteResultUnconfirmed(reason)) {
        setError('暂时无法确认导出结果。请先重新核对导出记录，确认是否已经生成。')
      } else {
        setError(readError(reason))
      }
    } finally {
      exporting.current = false
      if (isCurrentPage() && turn === operation.current) setBusy(null)
    }
  }

  return <Space direction="vertical" style={{ width: '100%' }}>
    {error && <Alert type="error" showIcon message={error} />}
    {downloadStarted && <Alert type="success" showIcon message="已开始下载 Excel。" />}
    {busy === 'reading' && <span role="status">正在读取申报范围和导出记录…</span>}
    {preview && <Space wrap>
      <span>本次范围：{preview.scope}</span>
      <span>可导出人数：{preview.employee_count} 人</span>
    </Space>}
    {preview?.employee_count === 0 && <Alert type="info" showIcon message="本月当前范围内没有可导出的已锁定工资明细。" />}
    <Space wrap>
      <Button type="primary" disabled={!!busy || !preview?.token || preview.employee_count === 0}
        loading={busy === 'exporting'} onClick={() => void download()}>下载 Excel</Button>
      <Button disabled={!!busy} onClick={() => void read()}>重新核对</Button>
    </Space>
    {preview && <section aria-label="导出记录">
      <p>最近 20 次本人办理且仍有权查看的导出记录</p>
      <Table rowKey="id" size="small" dataSource={preview.items} pagination={false} locale={{ emptyText: '暂无导出记录' }} columns={[
        { title: '导出时间', render: (_, row) => dayjs(row.created_at).format('YYYY-MM-DD HH:mm') },
        { title: '操作人', dataIndex: 'operator' },
        { title: '导出范围', dataIndex: 'scope' },
        { title: '导出人数', dataIndex: 'employee_count' },
      ]} />
    </section>}
  </Space>
}
