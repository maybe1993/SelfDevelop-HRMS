/**
 * 审批流程配置页（flow:read / flow:write 权限）—— P6 可视化配置。
 *
 * - 模板列表：按业务类型展示当前生效版本与状态
 * - 设计器抽屉：节点列表（审批/条件/抄送/结束），增删改、拖动排序（上移/下移）
 *   每个审批节点可配置：审批人（指定用户/角色/直属上级）、会签模式、驳回策略
 * - 校验：发布前调 /validate 收集全部错误一次性展示
 * - 发布：冻结当前版本，切换生效版本；同类型旧模板自动停用
 *
 * 定义 JSON 结构与后端 approval_template.validate_definition 对齐：
 * { nodes: [ { id, type, name, approver_rule: {type, user_ids/role}, need_all_or,
 *             min_approvals, reject_strategy, condition: {expr}, branches } ] }
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  App, Button, Card, Drawer, Form, Input, InputNumber, Modal, Radio,
  Select, Space, Table, Tag, Typography,
} from 'antd'
import {
  ReloadOutlined, PlusOutlined, DeleteOutlined, ArrowUpOutlined,
  ArrowDownOutlined, EditOutlined, RocketOutlined, PlusCircleOutlined,
  FlagOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { api } from '../api/client'
import { ErrorState, LoadingSkeleton, PageHeader } from '../components/States'

const { Text } = Typography

/* ---------------- 类型 ---------------- */

interface FlowNode {
  id: string
  type: string          // approval / condition / cc_or / notify / end
  name: string
  approver_rule?: { type: string; user_ids?: number[]; role?: string }
  need_all_or?: string  // all / any / count
  min_approvals?: number
  reject_strategy?: string
  condition?: { expr: string }
  branches?: { true: string[]; false: string[] }
}

interface TemplateItem {
  id: number
  business_type: string
  business_type_label: string
  name: string
  status: string
  current_version_id: number | null
  current_version: number | null
  node_count: number
  updated_at: string | null
}

interface TemplateDetail extends TemplateItem {
  definition: { nodes: FlowNode[] }
  versions: {
    id: number; version: number; published: boolean
    published_at: string | null; node_count: number
  }[]
}

interface UserOption { id: number; username: string; display_name: string | null }

const flowApi = {
  list: () => api.get<TemplateItem[]>('/v1/flow/templates'),
  businessTypes: () => api.get<{ value: string; label: string }[]>('/v1/flow/business-types'),
  get: (id: number) => api.get<TemplateDetail>(`/v1/flow/templates/${id}`),
  create: (body: { business_type: string; name: string; definition: object }) =>
    api.post<{ id: number; message: string }>('/v1/flow/templates', body),
  update: (id: number, body: { name?: string; definition?: object }) =>
    api.put<{ message: string }>(`/v1/flow/templates/${id}`, body),
  validate: (id: number) =>
    api.post<{ ok: boolean; errors: string[] }>(`/v1/flow/templates/${id}/validate`),
  publish: (id: number) =>
    api.post<{ message: string }>(`/v1/flow/templates/${id}/publish`, {}),
  remove: (id: number) => api.delete<{ message: string }>(`/v1/flow/templates/${id}`),
  employees: () => api.get<{ items: UserOption[] }>(
    '/v1/rbac/users?page=1&page_size=100',
  ),
}

const NODE_TYPE_LABEL: Record<string, { text: string; color: string }> = {
  approval: { text: '审批', color: 'blue' },
  condition: { text: '条件分支', color: 'orange' },
  cc_or: { text: '抄送', color: 'cyan' },
  notify: { text: '通知', color: 'default' },
  end: { text: '结束', color: 'red' },
}

const STATUS_TAG: Record<string, { text: string; color: string }> = {
  draft: { text: '草稿', color: 'default' },
  published: { text: '已发布', color: 'green' },
  disabled: { text: '已停用', color: 'red' },
}

/* ---------------- 设计器抽屉 ---------------- */

function DesignerDrawer({
  templateId, onClose, onSaved,
}: { templateId: number | null; onClose: () => void; onSaved: () => void }) {
  const [detail, setDetail] = useState<TemplateDetail | null>(null)
  const [loading, setLoading] = useState(false)
  const [nodes, setNodes] = useState<FlowNode[]>([])
  const [name, setName] = useState('')
  const [editingNode, setEditingNode] = useState<FlowNode | null>(null)
  const [nodeModalOpen, setNodeModalOpen] = useState(false)
  const [errors, setErrors] = useState<string[] | null>(null)
  const [userOptions, setUserOptions] = useState<UserOption[]>([])
  const [roleOptions, setRoleOptions] = useState<{ id: number; name: string }[]>([])
  const [nodeForm] = Form.useForm()
  const { message: toast } = App.useApp()
  // W12 用户反馈⑨：画布「+」插入新节点的位置（索引）
  const insertAtRef = useRef<number | null>(null)
  // 条件分支的候选目标选项（在 Modal 渲染时刷新）
  let branchTargetOptions: { value: string; label: string }[] = []

  const load = useCallback(async (id: number) => {
    setLoading(true)
    try {
      const d = await flowApi.get(id)
      setDetail(d)
      setNodes(d.definition?.nodes ?? [])
      setName(d.name)
      setErrors(null)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '加载失败')
    } finally {
      setLoading(false)
    }
  }, [toast])

  useEffect(() => {
    if (templateId != null) {
      void load(templateId)
      void (async () => {
        try {
          const u = await flowApi.employees()
          setUserOptions(u.items)
          const r = await api.get<{ id: number; name: string; is_super: boolean }[]>('/v1/rbac/roles')
          setRoleOptions(r.filter((x) => !x.is_super))
        } catch { /* 下拉数据失败不阻塞 */ }
      })()
    }
  }, [templateId, load])

  const openNewNode = () => {
    nodeForm.resetFields()
    nodeForm.setFieldsValue({
      type: 'approval', need_all_or: 'any', min_approvals: 1,
      approver_type: 'direct_manager', reject_strategy: 'to_previous',
    })
    setEditingNode(null)
    setNodeModalOpen(true)
  }

  const openEditNode = (n: FlowNode) => {
    nodeForm.resetFields()
    nodeForm.setFieldsValue({
      id: n.id, type: n.type, name: n.name,
      need_all_or: n.need_all_or ?? 'any',
      min_approvals: n.min_approvals ?? 1,
      approver_type: n.approver_rule?.type ?? 'direct_manager',
      approver_user: n.approver_rule?.user_ids ?? [],
      approver_role: n.approver_rule?.role,
      reject_strategy: n.reject_strategy ?? 'to_previous',
      condition_expr: n.condition?.expr,
      branch_true: n.branches?.true ?? [],
      branch_false: n.branches?.false ?? [],
    })
    setEditingNode(n)
    setNodeModalOpen(true)
  }

  const saveNode = async () => {
    try {
      const v = await nodeForm.validateFields()
      const node: FlowNode = {
        id: v.id || `node-${Date.now()}`,
        type: v.type,
        name: v.name,
      }
      if (v.type === 'approval' || v.type === 'cc_or') {
        node.approver_rule = { type: v.approver_type }
        if (v.approver_type === 'specified_user') node.approver_rule.user_ids = v.approver_user
        if (v.approver_type === 'role') node.approver_rule.role = v.approver_role
        node.need_all_or = v.need_all_or
        if (v.need_all_or === 'count') node.min_approvals = v.min_approvals
        node.reject_strategy = v.reject_strategy
      }
      if (v.type === 'condition') {
        // 条件构建器把表达式写在 nodeForm 的 condition_expr 字段里；
        // 若为空则兜底读取构建器内部输入（防止 form 绑定失效）
        let expr = v.condition_expr
        if (!expr) {
          const buildWrap = document.querySelector<HTMLInputElement>(
            '[data-condition-builder] input.ant-input',
          )
          expr = buildWrap?.value || ''
        }
        node.condition = { expr: expr || 'true' }
        // W12 用户反馈⑧：满足/不满足分支都可选目标节点；空 = 该分支直接结束
        node.branches = { true: v.branch_true ?? [], false: v.branch_false ?? [] }
      }
      if (editingNode) {
        setNodes((prev) => prev.map((n) => (n.id === editingNode.id ? node : n)))
      } else {
        const at = insertAtRef.current
        insertAtRef.current = null
        setNodes((prev) => {
          if (at == null || at >= prev.length) return [...prev, node]
          // 插入到指定位置之后（画布「+」）
          return [...prev.slice(0, at), node, ...prev.slice(at)]
        })
      }
      setNodeModalOpen(false)
    } catch {
      // 表单校验失败
    }
  }

  const moveNode = (idx: number, dir: -1 | 1) => {
    setNodes((prev) => {
      const next = [...prev]
      const target = idx + dir
      if (target < 0 || target >= next.length) return prev
      ;[next[idx], next[target]] = [next[target], next[idx]]
      return next
    })
  }

  const removeNode = (id: string) => setNodes((prev) => prev.filter((n) => n.id !== id))

  /* W12 用户反馈⑦：结束节点隐含（后端自动视为流程终点），不再强制添加 end 节点 */

  const saveDraft = async () => {
    if (!detail) return
    try {
      await flowApi.update(detail.id, { name, definition: { nodes } })
      toast.success('已保存草稿')
      await load(detail.id)
      onSaved()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '保存失败')
    }
  }

  const validate = async () => {
    if (!detail) return
    try {
      await flowApi.update(detail.id, { name, definition: { nodes } })
      const res = await flowApi.validate(detail.id)
      setErrors(res.errors)
      if (res.ok) toast.success('校验通过，可以发布')
      else toast.error(`发现 ${res.errors.length} 个问题`)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '校验失败')
    }
  }

  const publish = async () => {
    if (!detail) return
    try {
      await flowApi.update(detail.id, { name, definition: { nodes } })
      const res = await flowApi.publish(detail.id)
      toast.success(res.message)
      await load(detail.id)
      onSaved()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '发布失败')
    }
  }

  return (
    <Drawer
      title={`流程设计：${detail?.name ?? ''}`}
      open={templateId != null}
      onClose={onClose}
      width={760}
      destroyOnClose
      extra={
        <Space>
          <Button onClick={() => void saveDraft()}>保存草稿</Button>
          <Button onClick={() => void validate()}>校验</Button>
          <Button type="primary" icon={<RocketOutlined />} onClick={() => void publish()}>
            发布
          </Button>
        </Space>
      }
    >
      {loading || !detail ? (
        <LoadingSkeleton />
      ) : (
        <>
          {detail.status === 'published' && (
            <AlertNote text="该模板已发布。再次保存会生成新草稿版本，发布后自动切换生效版本（运行中的审批不受影响）。" />
          )}
          {errors && errors.length > 0 && (
            <AlertNote
              type="error"
              text={errors.map((e, i) => `${i + 1}. ${e}`).join('\n')}
            />
          )}
          <Space direction="vertical" size={8} style={{ width: '100%', marginBottom: 16 }}>
            <Input value={name} onChange={(e) => setName(e.target.value)} addonBefore="模板名称" />
          </Space>
          {/* W12 用户反馈⑨：画布上直接新建/编辑/移动/删除，不再有下方列表 */}
          <FlowCanvas
            nodes={nodes}
            onEdit={openEditNode}
            onDelete={(id) => removeNode(id)}
            onMove={moveNode}
            onInsertAfter={(idx) => {
              openNewNode()
              // 记录插入位置：新节点保存在该节点之后
              insertAtRef.current = idx + 1
            }}
          />
          <div style={{ marginBottom: 12 }}>
            <Button type="primary" ghost icon={<PlusOutlined />} onClick={() => { insertAtRef.current = nodes.length; openNewNode() }}>
              添加节点
            </Button>
          </div>
        </>
      )}

      <Modal
        title={editingNode ? '编辑节点' : '添加节点'}
        open={nodeModalOpen}
        onOk={() => void saveNode()}
        onCancel={() => setNodeModalOpen(false)}
        okText="确定"
        destroyOnClose
      >
        <Form form={nodeForm} layout="vertical">
          {/* 条件分支的候选目标：除自身外的全部节点 */}
          {(() => {
            branchTargetOptions = nodes
              .filter((n) => n.id !== editingNode?.id && n.type !== 'end')
              .map((n) => ({ value: n.id, label: `${n.name}（${NODE_TYPE_LABEL[n.type]?.text ?? n.type}）` }))
            return null
          })()}
          <Form.Item name="type" label="节点类型" rules={[{ required: true }]}>
            <Select
              options={[
                { value: 'approval', label: '审批节点' },
                { value: 'condition', label: '条件分支' },
                { value: 'cc_or', label: '抄送' },
                { value: 'notify', label: '通知' },
              ]}
            />
          </Form.Item>
          <Form.Item name="name" label="节点名称" rules={[{ required: true, message: '请输入节点名称' }]}>
            <Input placeholder="如：车间主任审批" />
          </Form.Item>
          <Form.Item noStyle shouldUpdate={(p, c) => p.type !== c.type}>
            {({ getFieldValue }) => {
              const t = getFieldValue('type')
              if (t === 'approval' || t === 'cc_or') {
                return (
                  <>
                    <Form.Item name="approver_type" label="审批人" rules={[{ required: true }]}>
                      <Select
                        options={[
                          { value: 'direct_manager', label: '直属上级' },
                          { value: 'department_manager', label: '部门负责人' },
                          { value: 'role', label: '指定角色' },
                          { value: 'specified_user', label: '指定用户' },
                        ]}
                      />
                    </Form.Item>
                    <Form.Item noStyle shouldUpdate={(p, c) => p.approver_type !== c.approver_type}>
                      {({ getFieldValue: gf }) =>
                        gf('approver_type') === 'specified_user' ? (
                          <Form.Item name="approver_user" label="选择审批人" rules={[{ required: true, message: '请选择审批人' }]}>
                            <Select
                              mode="multiple"
                              options={userOptions.map((u) => ({
                                value: u.id, label: `${u.display_name ?? u.username} (${u.username})`,
                              }))}
                            />
                          </Form.Item>
                        ) : gf('approver_type') === 'role' ? (
                          <Form.Item name="approver_role" label="选择角色" rules={[{ required: true, message: '请选择角色' }]}>
                            <Select
                              options={roleOptions.map((r) => ({ value: String(r.id), label: r.name }))}
                            />
                          </Form.Item>
                        ) : null
                      }
                    </Form.Item>
                    <Form.Item name="need_all_or" label="会签模式">
                      <Select
                        options={[
                          { value: 'any', label: '或签：一人通过即过' },
                          { value: 'all', label: '会签：全部通过才过' },
                          { value: 'count', label: '计数会签：达到人数通过' },
                        ]}
                      />
                    </Form.Item>
                    <Form.Item noStyle shouldUpdate={(p, c) => p.need_all_or !== c.need_all_or}>
                      {({ getFieldValue: gf }) =>
                        gf('need_all_or') === 'count' ? (
                          <Form.Item name="min_approvals" label="通过所需人数">
                            <InputNumber min={1} max={50} />
                          </Form.Item>
                        ) : null
                      }
                    </Form.Item>
                    <Form.Item name="reject_strategy" label="驳回策略">
                      <Select
                        options={[
                          { value: 'to_previous', label: '驳回上一节点' },
                          { value: 'to_applicant', label: '退回发起人' },
                        ]}
                      />
                    </Form.Item>
                  </>
                )
              }
              if (t === 'condition') {
                return (
                  <>
                    <Form.Item noStyle shouldUpdate={(p, c) => p.condition_mode !== c.condition_mode}>
                      {({ getFieldValue: gf }) => {
                        const mode = gf('condition_mode') ?? 'builder'
                        if (mode === 'raw') {
                          return (
                            <Form.Item
                              name="condition_expr" label="条件表达式"
                              rules={[{ required: true, message: '如 days > 3' }]}
                              extra="高级模式：直接书写表达式。变量见左侧提示。"
                            >
                              <Input placeholder="如 (days > 3 and amount >= 100) or urgent == 1" />
                            </Form.Item>
                          )
                        }
                        return (
                          <Form.Item
                            name="condition_expr"
                            rules={[{ required: true, message: '请配置条件' }]}
                          >
                            <ConditionBuilder
                              value={nodeForm.getFieldValue('condition_expr')}
                              onChange={(expr) => nodeForm.setFieldsValue({ condition_expr: expr })}
                            />
                          </Form.Item>
                        )
                      }}
                    </Form.Item>
                    <Form.Item name="condition_mode" label="配置方式" initialValue="builder">
                      <Radio.Group
                        options={[
                          { value: 'builder', label: '选择条件' },
                          { value: 'raw', label: '高级（表达式）' },
                        ]}
                        optionType="button"
                        buttonStyle="solid"
                      />
                    </Form.Item>
                    {/* W12 用户反馈⑧：满足/不满足分支各自选择去向（可留空 = 直接结束） */}
                    <Form.Item name="branch_true" label="满足条件 → 下一步">
                      <Select
                        mode="multiple"
                        placeholder="不选 = 流程直接结束"
                        allowClear
                        options={branchTargetOptions}
                      />
                    </Form.Item>
                    <Form.Item name="branch_false" label="不满足条件 → 下一步">
                      <Select
                        mode="multiple"
                        placeholder="不选 = 流程直接结束"
                        allowClear
                        options={branchTargetOptions}
                      />
                    </Form.Item>
                  </>
                )
              }
              return null
            }}
          </Form.Item>
        </Form>
      </Modal>
    </Drawer>
  )
}

/* ---------------- 条件构建器（W11 用户反馈⑦：条件选择化） ---------------- */

/** 条件构建器可用字段（申请表单快照的常用变量）。 */
const CONDITION_FIELDS = [
  { value: 'days', label: '请假天数 (days)' },
  { value: 'hours', label: '小时数 (hours)' },
  { value: 'amount', label: '金额 (amount)' },
  { value: 'note', label: '说明文字 (note)' },
]

const CONDITION_OPS = [
  { value: '>', label: '大于' },
  { value: '>=', label: '大于等于' },
  { value: '<', label: '小于' },
  { value: '<=', label: '小于等于' },
  { value: '==', label: '等于' },
  { value: '!=', label: '不等于' },
]

interface CondRow { field: string; op: string; value: string }
interface CondGroup { rows: CondRow[] }

/** W12 用户反馈⑥：分组条件构建器 —— 组内 and，组间可选 and/or，支持 (1 and 2) or (3 and 4)。 */
function buildExpr(groups: CondGroup[], joins: string[]): string {
  const parts = groups
    .map((g) => {
      const conds = g.rows
        .filter((r) => r.field && r.op && r.value !== '')
        .map((r) => `${r.field} ${r.op} ${r.value}`)
      if (conds.length > 1) return `(${conds.join(' and ')})`
      return conds[0] ?? ''
    })
    .filter(Boolean)
  if (parts.length === 0) return ''
  if (parts.length === 1) return parts[0]
  let out = parts[0]
  parts.slice(1).forEach((p, i) => {
    out += ` ${joins[i] === 'or' ? 'or' : 'and'} ${p}`
  })
  return out
}

/** 宽松解析：把既有表达式拆回分组结构（能还原括号组；解析不了就作为单组单行）。 */
function parseExprGroups(expr: string | undefined): { groups: CondGroup[]; joins: string[] } {
  const row = (s: string): CondRow | null => {
    const m = s.trim().match(/^(\w+)\s*(>=|<=|==|!=|>|<)\s*(\S+)$/)
    return m ? { field: m[1], op: m[2], value: m[3] } : null
  }
  if (expr && expr.trim()) {
    // 优先按顶层 or 拆组（简化：以 " or " / ") or (" 为界）
    const orParts: string[] = []
    let depth = 0
    let cur = ''
    const src = expr.trim()
    let i = 0
    while (i < src.length) {
      const ch = src[i]
      if (ch === '(') depth++
      if (ch === ')') depth--
      // 检测顶层 " or " / " and "
      if (depth === 0) {
        const rest = src.slice(i)
        const orM = rest.match(/^(\s+or\s+)/i)
        const andM = rest.match(/^(\s+and\s+)/i)
        if (orM) {
          orParts.push(cur.trim().replace(/^\(|\)$/g, ''))
          cur = ''
          i += orM[1].length
          continue
        }
        if (andM) {
          orParts.push(`__AND__${cur.trim().replace(/^\(|\)$/g, '')}`)
          cur = ''
          i += andM[1].length
          continue
        }
      }
      cur += ch
      i++
    }
    orParts.push(cur.trim().replace(/^\(|\)$/g, ''))
    if (orParts.length > 1) {
      // 多组：每组内 and 分行
      const groups: CondGroup[] = []
      const joins: string[] = []
      orParts.forEach((p) => {
        const isAnd = p.startsWith('__AND__')
        const body = isAnd ? p.slice(7) : p
        const rows = body
          .split(/\s+and\s+/i)
          .map(row)
          .filter((r): r is CondRow => r != null)
        groups.push({ rows: rows.length ? rows : [{ field: 'days', op: '>', value: '3' }] })
        joins.push(isAnd ? 'and' : 'or')
      })
      return { groups, joins }
    }
    // 单组（可能组内多个 and）
    const rows = expr
      .split(/\s+and\s+/i)
      .map(row)
      .filter((r): r is CondRow => r != null)
    if (rows.length) return { groups: [{ rows }], joins: [] }
  }
  return { groups: [{ rows: [{ field: 'days', op: '>', value: '' }] }], joins: [] }
}

function ConditionBuilder({ value, onChange }: { value?: string; onChange: (expr: string) => void }) {
  const initial = useRef(parseExprGroups(value))
  const [groups, setGroups] = useState<CondGroup[]>(initial.current.groups)
  const [joins, setJoins] = useState<string[]>(initial.current.joins)

  const update = (g: CondGroup[], j: string[]) => {
    setGroups(g)
    setJoins(j)
    onChange(buildExpr(g, j))
  }

  return (
    <div
      data-condition-builder="1"
      style={{ border: '1px solid #d9d9d9', borderRadius: 6, padding: 12, marginBottom: 16 }}
      onClick={(e) => e.stopPropagation()}
    >
      <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 8 }}>
        同一分组内的条件同时满足（且）；分组之间可自由选择「且 / 或」——
        例如 (天数 &gt; 3 且 金额 ≥ 100) 或 (加急 = 1)。
      </Text>
      {groups.map((g, gi) => (
        <div key={gi} style={{ marginBottom: 10 }}>
          {gi > 0 && (
            <Select
              value={joins[gi - 1] ?? 'and'}
              onChange={(v) => update(groups, joins.map((x, i) => (i === gi - 1 ? v : x)))}
              style={{ width: 90, marginBottom: 6 }}
              size="small"
              options={[{ value: 'and', label: '且（and）' }, { value: 'or', label: '或（or）' }]}
            />
          )}
          <div
            style={{
              border: '1px dashed #d9d9d9', borderRadius: 6, padding: 8, background: '#fafafa',
            }}
          >
            {g.rows.map((r, ri) => (
              <Space key={ri} style={{ display: 'flex', marginBottom: 6 }} wrap>
                {ri > 0 && <Text type="secondary" style={{ fontSize: 12 }}>且</Text>}
                <Select
                  value={r.field}
                  onChange={(v) => update(
                    groups.map((gg, i) => i === gi
                      ? { rows: gg.rows.map((x, j) => (j === ri ? { ...x, field: v } : x)) }
                      : gg),
                    joins,
                  )}
                  style={{ width: 170 }}
                  size="small"
                  options={CONDITION_FIELDS}
                />
                <Select
                  value={r.op}
                  onChange={(v) => update(
                    groups.map((gg, i) => i === gi
                      ? { rows: gg.rows.map((x, j) => (j === ri ? { ...x, op: v } : x)) }
                      : gg),
                    joins,
                  )}
                  style={{ width: 110 }}
                  size="small"
                  options={CONDITION_OPS}
                />
                <Input
                  value={r.value}
                  onChange={(e) => update(
                    groups.map((gg, i) => i === gi
                      ? { rows: gg.rows.map((x, j) => (j === ri ? { ...x, value: e.target.value } : x)) }
                      : gg),
                    joins,
                  )}
                  style={{ width: 100 }}
                  size="small"
                  placeholder="值"
                />
                <Button
                  size="small" type="text" danger icon={<DeleteOutlined />}
                  disabled={groups.length === 1 && g.rows.length === 1}
                  onClick={() => {
                    if (g.rows.length > 1) {
                      update(groups.map((gg, i) => i === gi
                        ? { rows: gg.rows.filter((_, j) => j !== ri) }
                        : gg), joins)
                    } else if (groups.length > 1) {
                      update(groups.filter((_, i) => i !== gi),
                        joins.filter((_, i) => i !== gi - 1 && i !== gi))
                    }
                  }}
                />
              </Space>
            ))}
            <Button
              size="small" icon={<PlusOutlined />}
              onClick={() => update(
                groups.map((gg, i) => i === gi
                  ? { rows: [...gg.rows, { field: 'days', op: '>', value: '' }] }
                  : gg),
                joins,
              )}
            >
              添加条件（且）
            </Button>
          </div>
        </div>
      ))}
      <Button
        size="small" icon={<PlusOutlined />}
        onClick={() => {
          update(
            [...groups, { rows: [{ field: 'days', op: '>', value: '' }] }],
            [...joins, 'or'],
          )
        }}
      >
        添加分组（默认或）
      </Button>
    </div>
  )
}

/* ---------------- 流程画布（W12 用户反馈⑨：画布直接增删改移） ---------------- */

const NODE_COLOR: Record<string, string> = {
  approval: '#1677ff',
  condition: '#fa8c16',
  cc_or: '#722ed1',
  notify: '#13c2c2',
  end: '#8c8c8c',
}

function FlowCanvas({
  nodes, onEdit, onDelete, onMove, onInsertAfter,
}: {
  nodes: FlowNode[]
  onEdit: (n: FlowNode) => void
  onDelete: (id: string) => void
  onMove: (idx: number, dir: -1 | 1) => void
  onInsertAfter: (idx: number) => void
}) {
  if (nodes.length === 0) {
    return (
      <div
        style={{
          border: '1px dashed #d9d9d9', borderRadius: 8, padding: 24,
          background: '#fafafa', marginBottom: 16, textAlign: 'center',
        }}
      >
        <Text type="secondary">还没有节点。点下方「添加节点」设计流程；结束节点自动生成，无需手动添加。</Text>
      </div>
    )
  }
  return (
    <div
      style={{
        border: '1px solid #f0f0f0', borderRadius: 8, padding: 16,
        background: '#fafafa', marginBottom: 16,
      }}
    >
      <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 12 }}>
        流程画布（自上而下执行）：点节点编辑 · 卡片按钮删除/移动 · 节点间「+」插入 · 结束自动生成
      </Text>
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
        {nodes.map((n, idx) => {
          const meta = NODE_TYPE_LABEL[n.type] ?? { text: n.type, color: 'default' }
          const color = NODE_COLOR[n.type] ?? '#1677ff'
          const isBranch = n.type === 'condition'
          return (
            <div key={n.id} style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', width: '100%' }}>
              {/* 连接线 + 插入点 */}
              {idx > 0 && (
                <>
                  <div style={{ width: 2, height: 14, background: '#bfbfbf' }} />
                  <PlusCircleOutlined
                    title="在此插入节点"
                    onClick={() => onInsertAfter(idx - 1)}
                    style={{ color: '#1677ff', cursor: 'pointer', fontSize: 15, margin: '2px 0' }}
                  />
                  <div style={{ width: 2, height: 14, background: '#bfbfbf' }} />
                </>
              )}
              <div
                onClick={() => onEdit(n)}
                style={{
                  cursor: 'pointer',
                  minWidth: isBranch ? 340 : 280,
                  maxWidth: '95%',
                  border: `1.5px solid ${color}`,
                  borderRadius: isBranch ? 10 : 8,
                  background: '#fff',
                  padding: '8px 14px',
                  textAlign: 'center',
                  boxShadow: '0 1px 2px rgba(0,0,0,0.05)',
                }}
              >
                <Space size={6} wrap style={{ justifyContent: 'center' }}>
                  <Tag color={meta.color} style={{ marginRight: 0 }}>{meta.text}</Tag>
                  <Text strong>{n.name}</Text>
                </Space>
                {n.approver_rule && (
                  <div style={{ fontSize: 12, color: '#8c8c8c', marginTop: 2 }}>
                    审批人：{{
                      direct_manager: '直属上级',
                      department_manager: '部门负责人',
                      specified_user: (n.approver_rule.user_ids ?? []).length + ' 名指定用户',
                      role: '按角色',
                    }[n.approver_rule.type] ?? n.approver_rule.type}
                    {n.need_all_or === 'all' && ' · 会签'}
                    {n.need_all_or === 'count' && ` · 计数≥${n.min_approvals ?? 1}`}
                  </div>
                )}
                {n.condition?.expr && (
                  <div style={{ fontSize: 12, color: '#fa8c16', marginTop: 2 }}>
                    条件：{n.condition.expr}
                  </div>
                )}
                {/* 卡片操作按钮（反馈⑨：删除/移动直接在画布上） */}
                <Space size={2} style={{ marginTop: 6 }}>
                  <Button
                    size="small" type="text" icon={<EditOutlined />}
                    onClick={(e) => { e.stopPropagation(); onEdit(n) }}
                  />
                  <Button
                    size="small" type="text" icon={<ArrowUpOutlined />}
                    disabled={idx === 0}
                    onClick={(e) => { e.stopPropagation(); onMove(idx, -1) }}
                  />
                  <Button
                    size="small" type="text" icon={<ArrowDownOutlined />}
                    disabled={idx === nodes.length - 1}
                    onClick={(e) => { e.stopPropagation(); onMove(idx, 1) }}
                  />
                  <Button
                    size="small" type="text" danger icon={<DeleteOutlined />}
                    onClick={(e) => { e.stopPropagation(); onDelete(n.id) }}
                  />
                </Space>
              </div>
              {/* W13 反馈②：条件节点向下分出两条可视分支（满足/不满足各一条线，
                  不再一条线到底）。每条分支显示去向标签，可点击直接编辑该节点。 */}
              {isBranch && (
                <div style={{ position: 'relative', width: '100%', marginTop: 2 }}>
                  {(() => {
                    // 中线高度：垂直干线
                    const trunk = 18
                    const sides = (['true', 'false'] as const).map((side) => {
                      const targets = n.branches?.[side] ?? []
                      const targetNodes = targets
                        .map((t) => nodes.find((x) => x.id === t))
                        .filter((x): x is FlowNode => !!x)
                      const label =
                        targetNodes.length > 0
                          ? targetNodes.map((x) => x.name).join('、')
                          : '结束'
                      return { side, label, targetIds: targets }
                    })
                    return (
                      <div
                        style={{
                          display: 'grid',
                          gridTemplateColumns: '1fr 2px 1fr',
                          alignItems: 'start',
                          width: '100%',
                        }}
                      >
                        {/* 左侧：满足分支 */}
                        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
                          <div style={{
                            width: 2, height: trunk, background: '#52c41a',
                            // 从中线拐到左支
                            position: 'relative',
                          }} />
                          <Tag color="green" style={{ fontSize: 11, margin: '2px 0' }}>满足</Tag>
                          <Button
                            size="small" type="dashed"
                            style={{ fontSize: 11, color: '#389e0d', borderColor: '#b7eb8f', maxWidth: '95%' }}
                            onClick={(e) => { e.stopPropagation(); onEdit(n) }}
                          >
                            {sides[0].label}
                          </Button>
                        </div>
                        {/* 中线：从条件节点向下 */}
                        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
                          <div style={{ width: 2, height: trunk + 34, background: '#bfbfbf' }} />
                        </div>
                        {/* 右侧：不满足分支 */}
                        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
                          <div style={{ width: 2, height: trunk, background: '#ff4d4f' }} />
                          <Tag color="red" style={{ fontSize: 11, margin: '2px 0' }}>不满足</Tag>
                          <Button
                            size="small" type="dashed"
                            style={{ fontSize: 11, color: '#cf1322', borderColor: '#ffa39e', maxWidth: '95%' }}
                            onClick={(e) => { e.stopPropagation(); onEdit(n) }}
                          >
                            {sides[1].label}
                          </Button>
                        </div>
                      </div>
                    )
                  })()}
                </div>
              )}
            </div>
          )
        })}
        <div style={{ width: 2, height: 20, background: '#bfbfbf' }} />
        <Tag icon={<FlagOutlined />} style={{ background: '#fff' }}>结束（自动）</Tag>
      </div>
    </div>
  )
}

function AlertNote({ text, type = 'warning' }: { text: string; type?: 'warning' | 'error' }) {
  return (
    <div
      style={{
        padding: '8px 12px', borderRadius: 6, marginBottom: 12,
        background: type === 'error' ? '#fff2f0' : '#fffbe6',
        border: `1px solid ${type === 'error' ? '#ffccc7' : '#ffe58f'}`,
        whiteSpace: 'pre-wrap', fontSize: 13,
      }}
    >
      {text}
    </div>
  )
}

/* ---------------- 页面 ---------------- */

export default function FlowConfigPage() {
  const [rows, setRows] = useState<TemplateItem[]>([])
  const [businessTypes, setBusinessTypes] = useState<{ value: string; label: string }[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [designId, setDesignId] = useState<number | null>(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [form] = Form.useForm()
  const { message: toast } = App.useApp()

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [t, bt] = await Promise.all([flowApi.list(), flowApi.businessTypes()])
      setRows(t)
      setBusinessTypes(bt)
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const submitCreate = async () => {
    try {
      const v = await form.validateFields()
      const res = await flowApi.create({
        business_type: v.business_type, name: v.name,
        definition: { nodes: [] },
      })
      toast.success(res.message)
      setCreateOpen(false)
      form.resetFields()
      await load()
      setDesignId(res.id)
    } catch (e) {
      if (e instanceof Error) toast.error(e.message)
    }
  }

  const remove = async (t: TemplateItem) => {
    Modal.confirm({
      title: `删除模板「${t.name}」？`,
      content: '仅草稿可删除；已发布模板请停用。',
      okText: '删除', okType: 'danger', cancelText: '取消',
      onOk: async () => {
        try {
          const res = await flowApi.remove(t.id)
          toast.success(res.message)
          await load()
        } catch (e) {
          toast.error(e instanceof Error ? e.message : '删除失败')
        }
      },
    })
  }

  const columns: ColumnsType<TemplateItem> = [
    {
      title: '业务类型', dataIndex: 'business_type_label', width: 120, fixed: 'left',
      render: (v: string, r) => (
        <Space direction="vertical" size={0}>
          <Text strong>{v}</Text>
          <Text type="secondary" style={{ fontSize: 11 }}>{r.business_type}</Text>
        </Space>
      ),
    },
    { title: '模板名称', dataIndex: 'name', width: 200 },
    {
      title: '状态', dataIndex: 'status', width: 100,
      render: (v: string) => {
        const s = STATUS_TAG[v] ?? { text: v, color: 'default' }
        return <Tag color={s.color}>{s.text}</Tag>
      },
    },
    {
      title: '生效版本', key: 'ver', width: 140,
      render: (_, r) =>
        r.current_version
          ? <Tag color="blue">v{r.current_version} · {r.node_count} 节点</Tag>
          : <Text type="secondary">未发布</Text>,
    },
    {
      title: '更新时间', dataIndex: 'updated_at', width: 160,
      render: (v: string | null) => (v ? new Date(v).toLocaleString('zh-CN') : '—'),
    },
    {
      title: '操作', key: 'act', width: 230, fixed: 'right',
      render: (_, r) => (
        <Space size={4}>
          <Button size="small" type="primary" icon={<EditOutlined />} onClick={() => setDesignId(r.id)}>
            设计
          </Button>
          {r.status !== 'published' && (
            <Button size="small" danger onClick={() => void remove(r)}>删除</Button>
          )}
        </Space>
      ),
    },
  ]

  return (
    <div style={{ padding: 24 }}>
      <PageHeader
        title="审批流程配置"
        description="为请假/加班/补卡/转正等 10 类业务配置可视化审批流。发布后员工发起申请即按流程流转。"
        extra={
          <Space>
            <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => { form.resetFields(); setCreateOpen(true) }}>
              新建流程模板
            </Button>
          </Space>
        }
      />
      <Card>
        {loading ? (
          <LoadingSkeleton />
        ) : error ? (
          <ErrorState error={error} onRetry={load} />
        ) : (
          <Table
            rowKey="id"
            columns={columns}
            dataSource={rows}
            pagination={false}
            locale={{ emptyText: '还没有流程模板，点击「新建流程模板」创建第一个审批流' }}
          />
        )}
      </Card>

      <Drawer
        title="新建流程模板"
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        width={420}
        destroyOnClose
        extra={<Button type="primary" onClick={() => void submitCreate()}>创建</Button>}
      >
        <Form form={form} layout="vertical">
          <Form.Item name="business_type" label="业务类型" rules={[{ required: true, message: '请选择业务类型' }]}>
            <Select options={businessTypes.map((b) => ({ value: b.value, label: b.label }))} />
          </Form.Item>
          <Form.Item name="name" label="模板名称" rules={[{ required: true, message: '请输入模板名称' }]}>
            <Input placeholder="如：请假审批流（3 天以上加签）" />
          </Form.Item>
        </Form>
      </Drawer>

      <DesignerDrawer
        templateId={designId}
        onClose={() => setDesignId(null)}
        onSaved={load}
      />
    </div>
  )
}
