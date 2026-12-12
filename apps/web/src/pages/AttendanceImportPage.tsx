import { AttendanceAccessProvider, useAttendanceAccess } from '../components/AttendanceAccess'
import { fieldText } from '../utils/user-text'
import { api, type CurrentUser } from '../api/client'
/**
 * 考勤数据导入向导。
 *
 * 五步：上传文件 → 表格列对应关系 → 导入前检查报告 → 确认导入 → 结果与错误下载
 *
 * 易用性核心（见 docs/design/frontend-page-design.md §4.5）：
 * - 导入前就知道会失败多少行，不让用户"导完才发现"
 * - 错误分类汇总 + 可展开明细 + 一键下载错误报告
 * - 重复上报不算错误，措辞上要让用户放心
 */
import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Alert, Button, Card, Descriptions, Result, Select,
  Space, Steps, Table, Tag, Typography, Upload, App,
} from 'antd'
import { InboxOutlined, DownloadOutlined, CheckCircleOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { attendanceImportApi, describeError, type ImportErrorItem, type PrecheckResult } from '../api/attendance'
import { getFileIdentity, largeFileApi, stageFile, type ImportFile } from '../api/attendance-files'
import { sha256 } from 'js-sha256'
import { newRequestId } from '../utils/request-id'
import { normalizeDate, parseCsv, toCsv, type ParsedCsv } from '../utils/csv'
import { PageHeader } from '../components/States'
import { PunchSourceTimeSettings } from '../components/PunchSourceTimeSettings'
import PunchReconciliationDialog from '../components/PunchReconciliationDialog'

const { Text, Paragraph } = Typography

/** 系统字段 → 是否必填 */
const SYSTEM_FIELDS: { key: string; label: string; required: boolean }[] = [
  { key: 'external_id', label: '记录标识', required: true },
  { key: 'employee_no', label: '工号', required: true },
  { key: 'work_date', label: '考勤日期', required: true },
  { key: 'punch_minute', label: '打卡时间', required: true },
  { key: 'source_time', label: '设备原始日期和时间', required: false },
  { key: 'punch_type', label: '打卡类型', required: false },
]

type Mapping = Record<string, string>

/** 先认系统列名，再认含义明确的常见列名。遇到多个可能的列，请管理员手动选择。 */
const columnNames: Record<string, string[]> = {
  external_id: ['id', 'rec_id', 'record_id', '记录编号', '记录标识', '打卡记录编号', '流水号'],
  employee_no: ['emp_no', '工号', '员工工号', '员工号', '员工编号'],
  work_date: ['date', '日期', '考勤日期', '排班日期'],
  punch_minute: ['time', 'punch_time', '时间', '打卡时间', '打卡时刻'],
  source_time: ['设备原始日期和时间', '设备原始时间', '实际打卡日期时间'],
  punch_type: ['type', 'direction', '打卡类型', '类型', '打卡方向', '方向'],
}

function autoMatch(key: string, headers: string[]): string | undefined {
  const exact = headers.find(header => header.toLowerCase() === key)
  if (exact) return exact
  const matches = headers.filter(header => columnNames[key].includes(header.toLowerCase()))
  return matches.length === 1 ? matches[0] : undefined
}

export default function AttendanceImportPage({ user }: { user?: CurrentUser | null }) {
  return <AttendanceAccessProvider user={user}><AttendanceImportPageContent userId={user?.user_id} /></AttendanceAccessProvider>
}

function AttendanceImportPageContent({ userId }: { userId?: number }) {
  const access = useAttendanceAccess()
  const active = useRef(true)
  useEffect(() => { active.current = true; return () => { active.current = false } }, [])
  const [step, setStep] = useState(0)
  const [source, setSource] = useState('browser_csv')
  const [fileSources, setFileSources] = useState<string[]>(['browser_csv'])
  async function loadSources() {
    try {
      const data = await api.get<{items:{source_system:string; browser_import_allowed:boolean}[]}>('/v1/attendance/import/source-time-settings')
      if (active.current) setFileSources(data.items.filter(item => item.browser_import_allowed).map(item => item.source_system))
    } catch { if (active.current) toast.error('打卡来源列表未能读取，请重新打开列表。') }
  }
  const [parsed, setParsed] = useState<ParsedCsv | null>(null)
  const [fileName, setFileName] = useState('')
  const [mapping, setMapping] = useState<Mapping>({})
  const [precheck, setPrecheck] = useState<PrecheckResult | null>(null)
  const [checking, setChecking] = useState(false)
  const [importing, setImporting] = useState(false)
  const [fileHash, setFileHash] = useState('')
  const [largeId, setLargeId] = useState('')
  const [progress, setProgress] = useState('')
  const [reconciliationOpen, setReconciliationOpen] = useState(false)
  const opening = useRef(0)
  const submitting = useRef(false)
  const smallBatch = useRef('')
  const [result, setResult] = useState<{
    status: string
    success_rows: number
    duplicate_rows: number
    failed_rows: number
    batch_no?: string
    errors?: ImportErrorItem[]
  } | null>(null)
  const { message: toast } = App.useApp()

  const buildRecords = useMemo(() => {
    if (!parsed) return []
    const columns = SYSTEM_FIELDS.map(f => ({ key: f.key, index: parsed.headers.indexOf(mapping[f.key]) }))
      .filter(column => column.index >= 0)
    return parsed.rows.map((cells) => {
      const rec: Record<string, unknown> = {}
      for (const { key, index } of columns) {
        const raw = cells[index]?.trim() ?? ''
        rec[key] = key === 'work_date' ? normalizeDate(raw) : raw
      }
      return rec
    })
  }, [parsed, mapping])

  const missingRequired = SYSTEM_FIELDS.filter(
    (f) => f.required && !mapping[f.key] && !(f.key === 'punch_minute' && mapping.source_time),
  )

  const handleFile = async (file: File, sequence: number) => {
    if (!access.can('import')) return
    const text = await file.text()
    if (!active.current || sequence !== opening.current) return
    const result = parseCsv(text)
    if (result.error) {
      toast.error(result.error)
      return
    }
    if (new Set(result.headers).size !== result.headers.length || result.headers.some(header => !header)) {
      toast.error('文件里有空白或同名的列。请给每一列填写不同的名称，再重新选择文件。')
      return
    }
    if (result.rows.length > 200000) {
      toast.error('一份文件最多可导入 20 万条打卡记录，请拆成几份文件。')
      return
    }
    const hash = result.rows.length > 5000 ? sha256(new Uint8Array(await file.arrayBuffer())) : ''
    if (!active.current || sequence !== opening.current) return
    setFileHash(hash)
    setLargeId('')
    setProgress('')
    smallBatch.current = newRequestId()
    setParsed(result)
    setFileName(file.name)
    // 自动匹配，省去手工映射
    const auto: Mapping = {}
    for (const f of SYSTEM_FIELDS) {
      const hit = autoMatch(f.key, result.headers)
      if (hit) auto[f.key] = hit
    }
    setMapping(auto)
    setPrecheck(null)
    setResult(null)
    setStep(1)
    if (result.malformed.length > 0) {
      toast.warning(
        `有 ${result.malformed.length} 行的列数与表头不一致，已补齐空值，请在导入前检查中确认影响`,
      )
    }
  }

  const runPrecheck = async () => {
    if (!active.current || !access.can('import') || checking || !parsed) return
    setChecking(true)
    try {
      let rep: PrecheckResult
      if (fileHash) {
        if (!userId) throw new Error('请重新登录，再核对这份文件。')
        const identity = getFileIdentity(userId, fileHash, mapping, source)
        const job = await stageFile(identity, buildRecords, parsed.sourceLines, () => active.current,
          (done, total) => setProgress(`已收到 ${done}/${total} 段。全部收到后将核对整份文件。`))
        if (!active.current) return
        setLargeId(job.client_file_id)
        if (job.state === 'completed') { showReceipt(job); return }
        if (job.state !== 'ready' || !job.report) throw new Error('整份文件还没有核对完，请重试。')
        rep = job.report
      } else {
        rep = source === 'browser_csv' ? await attendanceImportApi.precheck(buildRecords) : await attendanceImportApi.precheck(buildRecords, source)
      }
      if (!active.current) return
      setPrecheck(rep)
      setStep(2)
    } catch (e) {
      if (active.current) toast.error(e instanceof Error ? e.message : '导入前检查失败，请稍后重试')
    } finally {
      if (active.current) { setChecking(false); setProgress('') }
    }
  }

  const showReceipt = (job: ImportFile) => {
    if (job.state !== 'completed' || !job.report?.status || !job.report.batch_no)
      throw new Error('尚未收到完整导入结果。请重新核对这份文件后再试。')
    setResult({ ...job.report, status: job.report.status })
    setStep(4)
  }

  const runImport = async () => {
    if (!active.current || !access.can('import') || submitting.current) return
    submitting.current = true
    setImporting(true)
    try {
      if (largeId) {
        let job: ImportFile
        try { job = await largeFileApi.confirm(largeId) }
        catch (error) {
          if (!active.current) return
          const existing = await largeFileApi.read(largeId)
          if (existing.state !== 'completed') throw error
          job = existing
        }
        if (active.current) showReceipt(job)
        return
      }
      const res = await attendanceImportApi.commit({
        client_batch_no: smallBatch.current,
        mapping_version: 'v1',
        source_system: source,
        ...(precheck?.time_context_token ? {time_context_token:precheck.time_context_token} : {}),
        records: buildRecords,
      })
      if (!active.current) return
      setResult(res)
      setStep(4)
    } catch (e) {
      if (active.current) toast.error(e instanceof Error ? e.message : '导入失败，请稍后重试')
    } finally {
      submitting.current = false
      if (active.current) setImporting(false)
    }
  }

  const downloadErrors = () => {
    const errors = step === 4 ? result?.errors : precheck?.errors
    if (!errors) return
    const rows = errors.map((e) => [
      e.row_number, e.external_id ?? '', e.field ? fieldText(e.field) : '', describeError(e.code, e.field).label, e.message,
    ])
    const csv = toCsv(['行号', '记录编号', '需要修改的内容', '问题', '说明'], rows.map(row =>
      row.map(value => typeof value === 'string' && /^[\s]*[=+@-]/.test(value) ? "'" + value : value)))
    const blob = new Blob(['﻿' + csv], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `考勤导入错误明细_${fileName || 'batch'}.csv`
    a.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  const errorColumns: ColumnsType<ImportErrorItem> = [
    { title: '行号', dataIndex: 'row_number', width: 80 },
    {
      title: '记录标识',
      dataIndex: 'external_id',
      width: 140,
      render: (v: string | null) => v ?? '—',
    },
    { title: '需要修改的内容', dataIndex: 'field', width: 130, render: fieldText },
    {
      title: '问题',
      dataIndex: 'code',
      width: 170,
      render: (code: string, row: ImportErrorItem) => {
        const d = describeError(code, row.field)
        return <Tag color="orange">{d.label}</Tag>
      },
    },
    { title: '说明与处理建议', dataIndex: 'message', render: (v: string, r: ImportErrorItem) => (
      <Space direction="vertical" size={0}>
        <span>{v}</span>
        <Text type="secondary" style={{ fontSize: 12 }}>{describeError(r.code, r.field).hint}</Text>
      </Space>
    ) },
  ]

  if (!access.can('import')) return <Card>
    <PageHeader title="考勤数据导入" description="导入前先核对文件，确认后才写入考勤数据。" />
    <Alert type="info" showIcon message="当前账号不能导入考勤数据" description="如需导入，请联系管理员开通考勤导入权限。" />
  </Card>

  return (
    <Card>
      <PageHeader
        title="考勤数据导入"
        description="请从公司的打卡系统导出已核对的记录。公司网络由打卡系统在打卡时核验，这里按工号和日期导入。"
      />

      <Space wrap>
        <PunchSourceTimeSettings />
        <label htmlFor="punch-file-source">本文件的打卡来源</label>
        <Select id="punch-file-source" value={source} disabled={step !== 0} style={{minWidth:200}}
          onDropdownVisibleChange={open => {if (open) void loadSources()}}
          options={fileSources.map(value => ({value, label:value === 'browser_csv' ? '网页上传的打卡文件' : value}))}
          onChange={setSource} />
      </Space>
      {reconciliationOpen && parsed && <PunchReconciliationDialog
        fileName={fileName}
        records={buildRecords}
        initialSource={source}
        onClose={() => setReconciliationOpen(false)}
      />}

      <Steps
        current={step}
        size="small"
        style={{ marginBottom: 24 }}
        items={[
          { title: '上传文件' },
          { title: '表格列对应关系' },
          { title: '导入前检查' },
          { title: '确认导入' },
          { title: '完成' },
        ]}
      />

      {/* 第 1 步：上传 */}
      {step === 0 && (
        <Upload.Dragger
          accept=".csv,text/csv"
          beforeUpload={(f) => {
            const sequence = ++opening.current
            void handleFile(f, sequence).catch(e => {
              if (!active.current || sequence !== opening.current) return
              // 浏览器读文件时也可能返回 DOMException，按实际的提示内容处理。
              const detail = typeof e?.message === 'string' ? e.message : ''
              toast.error(/[\u4e00-\u9fff]/.test(detail) ? detail : '无法读取此文件。请将文件保存到本机，再重新选择 CSV 文件。')
            })
            return false
          }}
          showUploadList={false}
          data-testid="import-upload"
        >
          <p className="ant-upload-drag-icon">
            <InboxOutlined />
          </p>
          <p className="ant-upload-text">点击或拖拽 CSV 文件到此处</p>
          <p className="ant-upload-hint">
            需包含表头行。表格列顺序不限，系统会自动匹配；中文列名无需转换。
          </p>
        </Upload.Dragger>
      )}

      {/* 第 2 步：表格列对应关系 */}
      {step === 1 && parsed && (
        <Space direction="vertical" size={16} style={{ width: '100%' }}>
          <Alert
            type="info"
            showIcon
            message={`已解析 ${fileName}：共 ${parsed.rows.length} 行、${parsed.headers.length} 列`}
          />
          {parsed.malformed.length > 0 && (
            <Alert
              type="warning"
              showIcon
              message={`有 ${parsed.malformed.length} 行列数与表头不一致`}
              description="这些行已按表头宽度补齐空值，请在下方导入前检查中确认是否影响导入。"
            />
          )}

          <Card size="small" title="表格列对应关系">
            <Table
              size="small"
              rowKey="key"
              pagination={false}
              dataSource={SYSTEM_FIELDS}
              columns={[
                {
                  title: '系统字段',
                  dataIndex: 'label',
                  width: 160,
                  render: (v: string, r) => (
                    <Space>
                      <span>{v}</span>
                      {r.required && <Text type="danger">*</Text>}
                    </Space>
                  ),
                },
                {
                  title: '数据文件中的列',
                  render: (_, r) => (
                    <Select
                      style={{ width: '100%' }}
                      placeholder="请选择对应的列"
                      value={mapping[r.key]}
                      allowClear
                      status={r.required && !mapping[r.key] ? 'error' : undefined}
                      disabled={checking}
                      onChange={(v) => { smallBatch.current = newRequestId(); setMapping((m) => ({ ...m, [r.key]: v ?? '' })) }}
                      options={parsed.headers.map((h) => ({ value: h, label: h }))}
                      data-testid={`mapping-${r.key}`}
                    />
                  ),
                },
              ]}
            />
            {missingRequired.length > 0 && (
              <Alert
                style={{ marginTop: 12 }}
                type="error"
                showIcon
                message={`请为以下项目选择文件中的列：${missingRequired.map((f) => f.label).join('、')}`}
                description="请完成表格列对应后再进行导入前检查。"
              />
            )}
          </Card>

          <Space>
            <Button disabled={checking} onClick={() => setStep(0)}>重新选择文件</Button>
            <Button disabled={checking || missingRequired.length > 0 || parsed.malformed.length > 0}
              onClick={() => setReconciliationOpen(true)}>用此文件对账</Button>
            <Button
              type="primary"
              loading={checking}
              disabled={missingRequired.length > 0}
              onClick={() => void runPrecheck()}
              data-testid="run-precheck"
            >
              下一步：导入前检查
            </Button>
            {progress && <Text role="status">{progress}</Text>}
          </Space>
        </Space>
      )}

      {/* 第 3 步：导入前检查报告 */}
      {step === 2 && precheck && (
        <Space direction="vertical" size={16} style={{ width: '100%' }}>
          <Descriptions bordered size="small" column={4}>
            <Descriptions.Item label="总行数">{precheck.total_rows}</Descriptions.Item>
            <Descriptions.Item label="可导入">
              <Text strong style={{ color: '#389e0d' }}>
                {precheck.success_rows}
              </Text>
            </Descriptions.Item>
            <Descriptions.Item label="存在问题">
              <Text strong style={{ color: precheck.failed_rows ? '#cf1322' : '#8c8c8c' }}>
                {precheck.failed_rows}
              </Text>
            </Descriptions.Item>
            <Descriptions.Item label="重复行">
              <Text type="secondary">{largeId ? `${precheck.duplicate_rows} 行` : '导入时自动跳过'}</Text>
            </Descriptions.Item>
          </Descriptions>

          {precheck.failed_rows === 0 ? (
            <Alert
              type="success"
              showIcon
              message="全部数据校验通过，可以导入"
              description={largeId ? `共 ${precheck.total_rows} 行，可导入 ${precheck.success_rows} 行，重复 ${precheck.duplicate_rows} 行。` : `共 ${precheck.total_rows} 行，均可正常导入。`}
            />
          ) : (
            <Alert
              type="warning"
              showIcon
              message={`确认后将导入 ${precheck.success_rows} 行，${precheck.failed_rows} 行存在问题需修正`}
              description="存在问题行不会导入，可下载明细修正后重新上传。"
              action={
                <Button size="small" icon={<DownloadOutlined />} onClick={downloadErrors}>
                  下载错误报告
                </Button>
              }
            />
          )}

          {Object.keys(precheck.error_summary).length > 0 && (
            <Card size="small" title="问题分类">
              <Space wrap>
                {(Object.entries(precheck.error_summary) as [string, number][]).map(([code, count]) => {
                  const d = describeError(code)
                  return (
                    <Tag key={code} color="orange" style={{ padding: '4px 10px' }}>
                      {d.label}：{count} 项问题
                    </Tag>
                  )
                })}
              </Space>
            </Card>
          )}

          {precheck.errors.length > 0 && (
            <Card size="small" title={`错误明细（前 100 条，共 ${precheck.errors.length} 条）`}>
              <Table
                size="small"
                rowKey={(r) => `${r.row_number}-${r.code}`}
                dataSource={precheck.errors.slice(0, 100)}
                columns={errorColumns}
                pagination={false}
                scroll={{ x: 800 }}
              />
            </Card>
          )}

          <Space>
            <Button disabled={importing} onClick={() => setStep(1)}>返回修改表格列对应关系</Button>
            <Button
              type="primary"
              loading={importing}
              icon={<CheckCircleOutlined />}
              onClick={() => void runImport()}
              disabled={precheck.success_rows === 0 && (!largeId || precheck.duplicate_rows === 0)}
              data-testid="confirm-import"
            >
              {largeId && precheck.success_rows === 0 && precheck.duplicate_rows > 0 ? '确认重复记录并生成回执' : `确认导入 ${precheck.success_rows} 行`}
            </Button>
          </Space>
        </Space>
      )}

      {/* 第 4 步：结果 */}
      {step === 4 && result && (
        <Result
          status={result.status === 'success' ? 'success' : result.status === 'failed' ? 'error' : 'warning'}
          title={
            result.status === 'success'
              ? '导入完成'
              : result.status === 'duplicate'
                ? '全部为重复数据，未新增记录'
                : result.status === 'failed'
                  ? '没有导入成功，请修正错误后重试'
                  : '已导入有效数据，其余行请按错误明细修正'
          }
          subTitle={
            <Space direction="vertical" size={2}>
              <span>成功导入 {result.success_rows} 行</span>
              {result.batch_no && <span>导入单号 {result.batch_no}</span>}
              {result.duplicate_rows > 0 && (
                <Text type="secondary">
                  跳过重复 {result.duplicate_rows} 行（已有相同数据，不影响已有记录）
                </Text>
              )}
              {result.failed_rows > 0 && (
                <Text type="danger">失败 {result.failed_rows} 行</Text>
              )}
            </Space>
          }
          extra={[
            result.errors?.length ? <Button key="errors" onClick={downloadErrors}>下载本次未导入的行</Button> : null,
            parsed && parsed.malformed.length === 0 ? <Button key="reconcile" onClick={() => setReconciliationOpen(true)}>
              查看对账差异
            </Button> : null,
            <Button key="again" onClick={() => { setStep(0); setParsed(null); setPrecheck(null); setResult(null); }}>
              再导入一批
            </Button>,
          ]}
        >
          <Paragraph type="secondary" style={{ fontSize: 12 }}>
            说明：重复上报同一批数据不会产生重复记录，可安全重试。
          </Paragraph>
        </Result>
      )}
    </Card>
  )
}
