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
import { useCallback, useEffect, useState } from 'react'
import {
  App, Button, Card, Drawer, Empty, Form, Input, InputNumber, Modal, Select,
  Space, Table, Tag, Typography,
} from 'antd'
import {
  ReloadOutlined, PlusOutlined, DeleteOutlined, ArrowUpOutlined,
  ArrowDownOutlined, EditOutlined, RocketOutlined,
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
        node.condition = { expr: v.condition_expr ?? '' }
        node.branches = { true: [], false: [] }
      }
      if (editingNode) {
        setNodes((prev) => prev.map((n) => (n.id === editingNode.id ? node : n)))
      } else {
        setNodes((prev) => [...prev, node])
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

  const ensureEndNode = (): FlowNode[] => {
    if (nodes.some((n) => n.type === 'end')) return nodes
    return [...nodes, { id: `end-${Date.now()}`, type: 'end', name: '结束' }]
  }

  const saveDraft = async () => {
    if (!detail) return
    try {
      await flowApi.update(detail.id, { name, definition: { nodes: ensureEndNode() } })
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
      await flowApi.update(detail.id, { name, definition: { nodes: ensureEndNode() } })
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
      await flowApi.update(detail.id, { name, definition: { nodes: ensureEndNode() } })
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
          <Space direction="vertical" style={{ width: '100%', marginBottom: 16 }}>
            <Input value={name} onChange={(e) => setName(e.target.value)} addonBefore="模板名称" />
          </Space>
          <div style={{ marginBottom: 12 }}>
            <Button type="primary" ghost icon={<PlusOutlined />} onClick={openNewNode}>
              添加节点
            </Button>
          </div>
          <Space direction="vertical" size={8} style={{ width: '100%' }}>
            {nodes.map((n, idx) => {
              const meta = NODE_TYPE_LABEL[n.type] ?? { text: n.type, color: 'default' }
              const approver = n.approver_rule
              const approverText = approver
                ? ({
                    direct_manager: '直属上级',
                    department_manager: '部门负责人',
                    role: `角色：${roleOptions.find((r) => r.id === Number(approver.role))?.name ?? approver.role}`,
                    specified_user: `指定人：${
                      (approver.user_ids ?? [])
                        .map((id) => userOptions.find((u) => u.id === id)?.display_name ?? `#${id}`)
                        .join('、') || '未选择'
                    }`,
                    position: '按岗位',
                    expression: '按表达式',
                  } as Record<string, string>)[approver.type] ?? approver.type
                : null
              return (
                <Card key={n.id} size="small" style={{ borderLeft: `3px solid var(--ant-color-primary, #1677ff)` }}>
                  <Space direction="vertical" size={2} style={{ width: '100%' }}>
                    <Space>
                      <Tag color={meta.color}>{meta.text}</Tag>
                      <Text strong>{n.name}</Text>
                      <Text type="secondary" style={{ fontSize: 12 }}>{n.id}</Text>
                    </Space>
                    {approverText && <Text type="secondary" style={{ fontSize: 12 }}>审批人：{approverText}</Text>}
                    {n.need_all_or && (
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        会签：{{ all: '需全部通过', any: '一票通过', count: `计数（≥${n.min_approvals ?? 1} 人）` }[n.need_all_or]}
                      </Text>
                    )}
                    {n.condition?.expr && (
                      <Text type="secondary" style={{ fontSize: 12 }}>条件：{n.condition.expr}</Text>
                    )}
                  </Space>
                  <Space style={{ float: 'right', marginTop: -28 }}>
                    <Button size="small" icon={<ArrowUpOutlined />} disabled={idx === 0}
                      onClick={() => moveNode(idx, -1)} />
                    <Button size="small" icon={<ArrowDownOutlined />} disabled={idx === nodes.length - 1}
                      onClick={() => moveNode(idx, 1)} />
                    <Button size="small" icon={<EditOutlined />} onClick={() => openEditNode(n)}>编辑</Button>
                    <Button size="small" danger icon={<DeleteOutlined />} onClick={() => removeNode(n.id)} />
                  </Space>
                </Card>
              )
            })}
            {nodes.length === 0 && (
              <Empty description="还没有节点。添加第一个审批节点开始设计流程。" />
            )}
          </Space>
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
          <Form.Item name="type" label="节点类型" rules={[{ required: true }]}>
            <Select
              options={[
                { value: 'approval', label: '审批节点' },
                { value: 'condition', label: '条件分支' },
                { value: 'cc_or', label: '抄送' },
                { value: 'notify', label: '通知' },
                { value: 'end', label: '结束' },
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
                  <Form.Item
                    name="condition_expr" label="条件表达式"
                    rules={[{ required: true, message: '如 days > 3' }]}
                    extra="可用变量由表单快照决定，如 days、hours、amount"
                  >
                    <Input placeholder="如 days > 3" />
                  </Form.Item>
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
