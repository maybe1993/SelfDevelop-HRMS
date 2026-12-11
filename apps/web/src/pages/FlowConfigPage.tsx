import { StepFieldSettings } from '../components/StepFieldSettings'
import { stepAccessForSave, type StepField } from '../utils/approval-step-fields'
import { editedNode, editorNodes, nodeFields, saveDefinition, type FlowDefinition, type FlowNode, type NodeFields } from '../utils/flow-designer-form'
import { FlowConditionInput, type ConditionField } from '../components/FlowConditionInput'
import { useCurrentPage } from '../utils/use-current-page'
import type { CurrentUser } from '../api/client'
import { RoleAccessProvider, RoleButton, useRoleConfirm, useRoleAccess } from '../components/RoleAccess'
/**
 * 审批流程配置页（flow:read / flow:write 权限）—— P6 可视化配置。
 *
 * - 模板列表：按业务类型展示当前生效版本与状态
 * - 设计器抽屉：节点列表（审批/条件/抄送/结束），增删改、拖动排序（上移/下移）
 *   每个审批节点可配置：审批人（指定用户/角色/直属上级）、会签模式、驳回后交给谁
 * - 校验：发布前调 /validate 收集全部错误一次性展示
 * - 发布：冻结当前版本，切换生效版本；同类型旧模板自动停用
 *
 * 定义 JSON 结构与后端 approval_template.validate_definition 对齐：
 * { nodes: [ { id, type, name, approver_rule: {type, user_ids/role}, need_all_or,
 *             min_approvals, reject_strategy, condition: {expr}, branches } ] }
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Alert, App, Card, Checkbox, Drawer, Dropdown, Radio, Form, Input, InputNumber,
  Select, Space, Table, Tag, Typography,
} from 'antd'
import {
  ReloadOutlined, PlusOutlined, DeleteOutlined,
  EditOutlined, MoreOutlined, RocketOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { ApprovalCanvas } from '../components/ApprovalCanvas'
import { insertStep, moveStep, removeStep, type CanvasPlace } from '../utils/flow-canvas'
import { api } from '../api/client'
import { ErrorState, LoadingSkeleton, PageHeader } from '../components/States'

const { Text } = Typography

/* ---------------- 类型 ---------------- */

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
  definition: FlowDefinition
  draft_token: string
  fields?: StepField[]
  condition_fields?: ConditionField[]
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
  update: (id: number, body: { name?: string; definition?: object; expected_draft_token: string }) =>
    api.put<{ message: string }>(`/v1/flow/templates/${id}`, body),
  validate: (id: number) =>
    api.post<{ ok: boolean; errors: string[]; draft_token: string }>(`/v1/flow/templates/${id}/validate`),
  publish: (id: number, expected_draft_token: string) =>
    api.post<{ message: string }>(`/v1/flow/templates/${id}/publish`, { expected_draft_token }),
  remove: (id: number) => api.delete<{ message: string }>(`/v1/flow/templates/${id}`),

}

const NODE_TYPE_LABEL: Record<string, { text: string; color: string }> = {
  approval: { text: '审批', color: 'blue' },
  condition: { text: '条件分支', color: 'orange' },
  fill: { text: '填写', color: 'purple' },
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
  const access = useRoleAccess()
  const confirmations = useRoleConfirm()
  const [detail, setDetail] = useState<TemplateDetail | null>(null)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [approvalSettings, setApprovalSettings] = useState<Record<string, boolean>>({})
  const [newRoutes, setNewRoutes] = useState(false)
  const [checked, setChecked] = useState<string | null>(null)
  const [loadError, setLoadError] = useState('')
  const inFlight = useRef(false)
  const currentId = useRef(templateId)
  currentId.current = templateId
  const alive = useCurrentPage()
  const sequence = useRef(0)
  const [nodes, setNodes] = useState<FlowNode[]>([])
  const [name, setName] = useState('')
  const [editingNode, setEditingNode] = useState<FlowNode | null>(null)
  const [nodeModalOpen, setNodeModalOpen] = useState(false)
  const [errors, setErrors] = useState<string[] | null>(null)
  const [userOptions, setUserOptions] = useState<UserOption[]>([])
  const [roleOptions, setRoleOptions] = useState<{ id: number; name: string }[]>([])
  const [positionOptions, setPositionOptions] = useState<{ id: number; name: string }[]>([])
  const [nodeForm] = Form.useForm<NodeFields>()
  const approverSource = Form.useWatch('approver_type', nodeForm)
  const { message: toast } = App.useApp()
  // W12 用户反馈⑨：画布「+」插入新节点的位置（索引）
  const insertAtRef = useRef<CanvasPlace>({ lane: null, before: null })
  // 条件分支的候选目标选项（在 Modal 渲染时刷新）
  let branchTargetOptions: { value: string; label: string }[] = []

  const load = useCallback(async (id: number) => {
    const ticket = ++sequence.current
    setLoading(true); setLoadError(''); setChecked(null)
    try {
      const d = await flowApi.get(id)
      if (!alive() || currentId.current !== id || sequence.current !== ticket) return
      if (!d.definition || !Array.isArray(d.definition.nodes)) throw new Error('这份流程缺少步骤资料，请重新读取。')
      setApprovalSettings({})
      setNewRoutes(false)
      setDetail(d)
      setNodes(editorNodes(d.definition))
      setName(d.name)
      setErrors(null)
    } catch (e) {
      if (alive() && currentId.current === id && sequence.current === ticket) {
        setDetail(null); setLoadError(e instanceof Error ? e.message : '未能读取流程，请重试。')
      }
    } finally {
      if (alive() && currentId.current === id && sequence.current === ticket) setLoading(false)
    }
  }, [alive])

  useEffect(() => {
    if (templateId != null) {
      setDetail(null); setNodeModalOpen(false); setErrors(null)
      void load(templateId)
      if (access.can()) void (async () => {
        try {
          const options = await api.get<{users: UserOption[]; roles:{id:number;name:string}[];positions:{id:number;name:string}[]}>('/v1/flow/designer-options')
          if (!alive() || currentId.current !== templateId) return
          setUserOptions(options.users); setRoleOptions(options.roles); setPositionOptions(options.positions)
        } catch {
          if (!alive() || currentId.current !== templateId) return
          setUserOptions([]); setRoleOptions([]); setPositionOptions([])
          toast.error('审批人员名单未能读取。若已修改，请先保存草稿，再关闭并重新打开这份流程设计。')
        }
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
    nodeForm.setFieldsValue(nodeFields(n))
    setEditingNode(n)
    setNodeModalOpen(true)
  }

  const saveNode = async () => {
    try {
      const v = await nodeForm.validateFields()
      // 旧分支可能还保存了其他设置。只替换本次通过校验的项目。
      if (v.type === 'condition' && v.branch_cases) {
        const rows = nodeForm.getFieldValue('branch_cases') ?? []
        v.branch_cases = v.branch_cases.map((item, index) => ({ ...rows[index], ...item }))
      }
      const node = editedNode(v, editingNode)
      const fieldAccess = stepAccessForSave(v.field_access, node.type, usesCanvas && !editingNode)
      if (fieldAccess !== undefined) node.field_access = fieldAccess
      else delete node.field_access
      if (editingNode) {
        setNodes((prev) => prev.map((n) => (n.id === editingNode.id ? node : n)))
      } else {
        const place = insertAtRef.current
        setNodes(prev => insertStep(prev, place, node, !usesCanvas))
      }
      setNodeModalOpen(false)
    } catch {
      // 表单校验失败
    }
  }

  const removeNode = (id: string) => {
    const step = nodes.find(item => item.id === id)
    if (!step) return
    confirmations.confirm({
      title: '删除「' + step.name + '」？',
      content: step.type === 'condition'
        ? '该步骤的条件连线会一起移除。原分支中的步骤会保留，请重新安排它们的位置。'
        : '所有连到这个步骤的分支也会移除对它的引用。',
      okText: '删除步骤', cancelText: '保留',
      onOk: () => setNodes(prev => removeStep(prev, id)),
    })
  }

  /* W12 用户反馈⑦：结束节点隐含（后端自动视为流程终点），不再强制添加 end 节点 */

  const definition = detail ? saveDefinition(detail.definition, nodes) : null
  if (definition && Object.keys(approvalSettings).length) definition.config = { ...definition.config, ...approvalSettings }
  function setApprovalOption(key: string, value: boolean) {
    setApprovalSettings(previous => {
      const next = { ...previous }
      if (value === (detail?.definition.config?.[key] ?? true)) delete next[key]
      else next[key] = value
      return next
    })
  }
  if (definition && newRoutes) definition.config = { ...definition.config, routing_version: 2 }
  const usesCanvas = definition?.config?.routing_version === 2
  const dirty = detail && (name !== detail.name || JSON.stringify(definition) !== JSON.stringify(detail.definition))
  const usable = !!detail && detail.id === templateId && !!detail.draft_token && !loading && !busy && !nodeModalOpen
  const canPublish = usable && !dirty && checked === detail?.draft_token && !detail?.versions?.[0]?.published

  async function run(action: 'save' | 'validate' | 'publish') {
    if (!usable || !detail || !definition || inFlight.current || !access.can()) return
    if (action === 'save' && !name.trim()) { toast.error('请填写流程名称。'); return }
    if (action !== 'save' && dirty) return
    if (action === 'publish' && !canPublish) return
    const id = detail.id
    const active = () => alive() && currentId.current === id
    inFlight.current = true; setBusy(true)
    try {
      if (action === 'save') {
        await flowApi.update(id, { name: name.trim(), definition, expected_draft_token: detail.draft_token })
        if (active()) { await load(id); onSaved(); toast.success('已保存草稿。') }
      } else if (action === 'validate') {
        const result = await flowApi.validate(id)
        if (!active()) return
        if (result.draft_token !== detail.draft_token) throw new Error('流程已被修改，请重新打开核对。')
        setErrors(result.errors); setChecked(result.ok ? result.draft_token : null)
        if (result.ok) toast.success('流程检查通过。')
      } else {
        const result = await flowApi.publish(id, detail.draft_token)
        if (active()) { await load(id); onSaved(); toast.success(result.message) }
      }
    } catch (e) {
      if (active()) { setChecked(null); toast.error(e instanceof Error ? e.message : '操作未完成，请重新核对。') }
    } finally {
      inFlight.current = false
      if (alive()) setBusy(false)
    }
  }

  return (
    <Drawer
      title={`${access.can() ? '流程设计' : '查看流程'}：${detail?.name ?? ''}`}
      open={templateId != null}
      onClose={() => {
        if (busy) return
        if (nodeModalOpen) { setNodeModalOpen(false); return }
        if (!dirty) { onClose(); return }
        confirmations.confirm({
          title: '放弃尚未保存的修改？', content: '关闭后，这次修改会丢失。也可以返回继续编辑并保存草稿。',
          okText: '放弃修改并关闭', cancelText: '返回继续编辑', onOk: onClose,
        })
      }}
      width="100%"
      rootClassName="flow-designer"
      destroyOnClose
      extra={
        <Space>
          <RoleButton disabled={!usable || !dirty} onClick={() => void run('save')}>保存草稿</RoleButton>
          <RoleButton disabled={!usable || !!dirty} onClick={() => void run('validate')}>检查流程</RoleButton>
          <RoleButton type="primary" icon={<RocketOutlined />} disabled={!canPublish} onClick={() => void run('publish')}>
            发布
          </RoleButton>
        </Space>
      }
    >
      {loadError ? <Alert type="error" message={loadError} action={<RoleButton permission="flow:read" onClick={() => templateId && void load(templateId)}>重新读取</RoleButton>} /> : loading || !detail ? (
        <LoadingSkeleton />
      ) : (
        <div ref={element => { if (element) element.inert = busy }}>
          {!usesCanvas && <Alert type="info" showIcon message="这份流程沿用原来的办理顺序。条件成立时会跳到指定步骤，再往下办理。"
            action={<RoleButton onClick={() => setNewRoutes(true)}>改用画布路线</RoleButton>} />}
          {newRoutes && <Alert type="info" showIcon message="发布后，新申请将按画布上各分支独立办理，再回到主线；已经提交的申请继续原来的路线。"
            action={<RoleButton onClick={() => setNewRoutes(false)}>继续沿用原路线</RoleButton>} />}
          {access.can() && dirty && <AlertNote text="有修改尚未保存。请先保存草稿，再检查并发布。" />}
          {access.can() && !dirty && checked === detail.draft_token && <Alert type="success" message="当前保存的流程已检查通过。" />}
          {access.can() && !dirty && !checked && !detail.versions?.[0]?.published && <Alert type="info" message="先检查已保存的流程，通过后即可发布。" />}
          {detail.status === 'published' && (
            <AlertNote text="该模板已发布。再次保存会生成新草稿版本，发布后自动切换生效版本（运行中的审批不受影响）。" />
          )}
          {errors && errors.length > 0 && (
            <AlertNote
              type="error"
              text={errors.map((e, i) => `${i + 1}. ${e}`).join('\n')}
            />
          )}
          <div className="flow-settings-line"><Space direction="vertical" size={8} style={{ width: '100%', marginBottom: 16 }}>
            <Input aria-label="流程名称" disabled={busy} readOnly={!access.can()} value={name} onChange={(e) => setName(e.target.value)} addonBefore="模板名称" />
          </Space>
          <details className="flow-options"><summary>自动通过设置</summary><div>
            <Checkbox disabled={!access.can()} checked={Boolean(definition?.config?.auto_pass_same_person ?? true)}
              onChange={e => setApprovalOption('auto_pass_same_person', e.target.checked)}>发起人也是审批人时，自动通过该步骤</Checkbox>
            {usesCanvas ? <Text type="secondary">同一个人在多个步骤负责审批时，每一步都要分别办理。</Text> :
              <Checkbox disabled={!access.can()} checked={Boolean(definition?.config?.auto_pass_approved ?? true)}
                onChange={e => setApprovalOption('auto_pass_approved', e.target.checked)}>同一人在这份申请中已经批准过，后续审批步骤自动通过</Checkbox>}
          </div></details></div>
          {/* W12 用户反馈⑨：画布上直接新建/编辑/移动/删除，不再有下方列表 */}
          <div className="flow-workspace" data-editing={nodeModalOpen && access.can()}>
          <div className="flow-stage" ref={el => { if (el) el.inert = nodeModalOpen }}>
          <ApprovalCanvas
            selectedId={nodeModalOpen ? editingNode?.id : undefined}
            legacy={!usesCanvas}
            nodes={nodes}
            typeName={n => NODE_TYPE_LABEL[n.type]?.text ?? ({ fill: '填写', transfer: '转交' }[n.type] || '流程步骤')}
            describe={n => {
              const rule = n.approver_rule
              if (n.type === 'condition') return [n.branches?.parallel
                ? '同时办理所有满足的分支' : '从左到右，办理第一个满足的分支']
              if (!rule) return []
              const who = {
                direct_manager: '直属上级', department_manager: '部门负责人',
                specified_user: (rule.user_ids ?? []).map(id => userOptions.find(u => u.id === id)?.display_name
                  || userOptions.find(u => u.id === id)?.username).filter(Boolean).join('、') || '指定人员',
                position: positionOptions.find(p => p.id === rule.position_id)?.name || '指定职位',
                role: roleOptions.find(r => String(r.id) === rule.role)?.name || '指定角色',
              }[rule.type] ?? '按已保存的设置选人'
              if (n.type !== 'approval') return [who]
              return [who, n.need_all_or === 'all' ? '会签 · 所有人同意' : n.need_all_or === 'count'
                ? '至少 ' + (n.min_approvals ?? 1) + ' 人同意' : '或签 · 一人同意即可']
            }}
            onEdit={openEditNode}
            onDelete={removeNode}
            onMove={(lane, id, direction) => setNodes(prev => moveStep(prev, lane, id, direction, !usesCanvas))}
            onInsert={place => {
              insertAtRef.current = place
              openNewNode()
            }}
          />
          </div>
          {nodeModalOpen && access.can() && <aside role="region" aria-label="步骤设置" className="flow-inspector">
            <header><strong>{editingNode ? '编辑步骤' : '添加步骤'}</strong>
              <RoleButton type="text" onClick={() => setNodeModalOpen(false)}>取消</RoleButton>
            </header>
            <div className="flow-inspector-scroll">
        <Form form={nodeForm} layout="vertical">
          {/* 条件分支的候选目标：除自身外的全部节点 */}
          {(() => {
            branchTargetOptions = nodes
              .filter((n) => n.id !== editingNode?.id)
              .map((n) => ({ value: n.id, label: `${n.name}（${NODE_TYPE_LABEL[n.type]?.text ?? n.type}）` }))
            return null
          })()}
          <Form.Item name="type" label="节点类型" rules={[{ required: true }]}>
            <Select
              options={[
                { value: 'approval', label: '审批节点' },
                { value: 'condition', label: detail?.condition_fields?.length || editingNode?.type === 'condition' ? '条件分支' : '条件分支（此申请暂无判断项目）',
                  disabled: !detail?.condition_fields?.length && editingNode?.type !== 'condition' },
                { value: 'cc_or', label: '抄送' },
                { value: 'notify', label: '通知' },
                { value: 'end', label: '结束' },
                { value: 'fill', label: '填写节点' },
              ]}
            />
          </Form.Item>
          <Form.Item name="name" label="节点名称" rules={[{ required: true, message: '请输入节点名称' }]}>
            <Input placeholder="如：车间主任审批" />
          </Form.Item>
          <Form.Item noStyle shouldUpdate={(p, c) => p.type !== c.type}>
            {({ getFieldValue }) => {
              const t = getFieldValue('type')
              if (t === 'notify' && usesCanvas) {
                return <Form.Item name="approver_user" label="通知收件人"
                  rules={[{ required: true, message: '请选择通知收件人' }]}
                  extra="流程走到这一步时，收件人会在员工中心收到提醒。">
                  <Select mode="multiple" showSearch optionFilterProp="label" options={userOptions.map(u => ({
                    value: u.id, label: u.display_name ? u.display_name + '（' + u.username + '）' : u.username,
                  }))} />
                </Form.Item>
              }
              if (t === 'approval' || t === 'cc_or' || t === 'fill') {
                return (
                  <>
                    <Form.Item name="approver_type" label={t === 'fill' ? '填写人' : t === 'cc_or' ? '抄送给谁' : '审批人'} rules={[{ required: true }]}
                      extra={t === 'fill' ? '填写人补齐资料后，流程继续。' : undefined}>
                      <Select
                        options={[
                          { value: 'direct_manager', label: '直属上级' },
                          { value: 'department_manager', label: '部门负责人' },
                          { value: 'position', label: '指定职位（该职位全部成员）' },
                          { value: 'role', label: '指定角色' },
                          { value: 'specified_user', label: '指定用户' },
                        ]}
                      />
                    </Form.Item>
                    <Form.Item noStyle shouldUpdate={(p, c) => p.approver_type !== c.approver_type}>
                      {({ getFieldValue: gf }) =>
                        gf('approver_type') === 'specified_user' ? (
                          <Form.Item name="approver_user" label={t === 'fill' ? '选择填写人' : t === 'cc_or' ? '选择收件人' : '选择审批人'} rules={[{ required: true, message: '请选择审批人' }]}>
                            <Select
                              mode="multiple" showSearch optionFilterProp="label"
                              options={userOptions.map((u) => ({
                                value: u.id, label: `${u.display_name ?? u.username} (${u.username})`,
                              }))}
                            />
                          </Form.Item>
                        ) : gf('approver_type') === 'position' ? (
                          <Form.Item name="approver_position" label="选择职位" rules={[{ required: true, message: '请选择职位' }]}>
                            <Select
                              options={positionOptions.map((p: { id: number; name: string }) => ({ value: p.id, label: p.name }))}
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
                    {t === 'approval' && <><Form.Item name="need_all_or" label="会签模式">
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
                    <Form.Item name="due_reminder_enabled" valuePropName="checked">
                      <Checkbox>超时后提醒当前审批人</Checkbox>
                    </Form.Item>
                    <Form.Item noStyle shouldUpdate={(p, c) => p.due_reminder_enabled !== c.due_reminder_enabled}>
                      {({ getFieldValue: gf }) => gf('due_reminder_enabled') && <>
                        <Text type="secondary">提醒通过员工中心的「通知和抄送」送达，审批结果由审批人决定。</Text>
                        {([
                          ['after_minutes', '办理时限（分钟）'],
                          ['interval_minutes', '提醒间隔（分钟）'],
                          ['max_count', '最多提醒次数'],
                        ] as const).map(([field, label]) => <Form.Item key={field} name={['due_reminder', field]} label={label}
                          rules={[{ required: true, type: 'integer', min: 1, max: 2_147_483_647, message: '请输入大于零的有效整数。' }]}>
                          <InputNumber min={1} max={2_147_483_647} precision={0} style={{ width: '100%' }} />
                        </Form.Item>)}
                      </>}
                    </Form.Item>
                    </>}
                    {t !== 'cc_or' && <Form.Item name="reject_strategy" label="驳回后交给谁"
                      extra="驳回后：上一节点重审，或退回发起人重新提交">
                      <Select
                        options={[
                          { value: 'to_previous', label: '驳回上一节点' },
                          { value: 'to_applicant', label: '退回发起人（可重新提交）' },
                        ]}
                      />
                    </Form.Item>
                    }
                    {t !== 'cc_or' && (approverSource === 'department_manager' ?
                      <Alert type="info" message="使用部门档案中指定的负责人。没有负责人或负责人无法办理时，交给有权限的管理员。" /> :
                      <Form.Item name="empty_action"  label={t === 'fill' ? '找不到填写人时' : '找不到审批人时'}
                        extra="例如员工没有直属上级时，按这里选择的方式处理。">
                        <Select
                          options={[
                            { value: 'terminate', label: '结束这份申请（默认）' },
                            { value: 'auto_skip', label: '自动跳过该节点' },
                          ]}
                        />
                      </Form.Item>
                    )}
                  </>
                )
              }
              if (t === 'condition') {
                return (
                  <>
                    <Form.Item name="branch_parallel" label="多个条件同时成立时" initialValue={false}>
                      <Radio.Group options={[
                        { value: false, label: '只走第一个符合的分支' },
                        { value: true, label: '同时办理所有符合的分支' },
                      ]} />
                    </Form.Item>
                    <Form.List name="branch_cases" initialValue={[{ expr: '', targets: [] }]}>
                      {(fields, { add, remove }) => (
                        <div style={{ border: '1px solid #ffd591', borderRadius: 6, padding: 8, background: '#fffbe6' }}>
                          <Text type="secondary" style={{ fontSize: 12 }}>
                            都不符合时走“其他情况”。
                          </Text>
                          {fields.map((field) => (
                            <Space key={field.key} align="baseline" style={{ display: 'flex', marginTop: 6 }} wrap>
                              <Form.Item
                                name={[field.name, 'expr']}
                                rules={[{ required: true, message: '请选择判断项目和比较方式，并填写比较值。使用条件公式时，请补齐公式。' }]}
                                style={{ marginBottom: 0 }}
                              >
                                <FlowConditionInput fields={detail?.condition_fields ?? []} />
                              </Form.Item>
                              <Text type="secondary" style={{ fontSize: 12 }}>→</Text>
                              <Form.Item
                                name={[field.name, 'targets']}
                                style={{ marginBottom: 0 }}
                              >
                                <Select
                                  mode="multiple"
                                  aria-label="符合条件时的去向" placeholder={usesCanvas ? "选择依次办理的步骤，留空则回主线" : "选择下一步，留空则结束"}
                                  allowClear
                                  style={{ minWidth: 200 }}
                                  options={branchTargetOptions}
                                />
                              </Form.Item>
                              <RoleButton size="small" type="text" danger icon={<DeleteOutlined />}
                                aria-label="删除分支条件" disabled={fields.length === 1} onClick={() => remove(field.name)} />
                            </Space>
                          ))}
                          <RoleButton size="small" icon={<PlusOutlined />}
                            onClick={() => add({ expr: '', targets: [] })}
                            style={{ marginTop: 6 }}>
                            添加分支条件
                          </RoleButton>
                        </div>
                      )}
                    </Form.List>
                    <Form.Item name="branch_else" label="其他情况（以上都不满足 → 下一步）">
                      <Select
                        mode="multiple"
                        placeholder={usesCanvas ? "留空则回到主线" : "留空则结束流程"}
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
          <Form.Item noStyle shouldUpdate={(previous, current) => previous.type !== current.type}>
            {({ getFieldValue }) => {
              const type = getFieldValue('type')
              return ['approval', 'fill', 'cc_or'].includes(type) ? <Form.Item name="field_access" label="本步骤的表单字段">
                <StepFieldSettings catalog={detail?.fields ?? []} copy={type === 'cc_or'} leave={detail?.business_type === 'leave'}
                  newStep={usesCanvas && !editingNode} />
              </Form.Item> : null
            }}
          </Form.Item>
        </Form>
            </div>
            <footer><RoleButton type="primary" onClick={() => void saveNode()}>确定</RoleButton></footer>
          </aside>}
          </div>
        </div>
      )}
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

export default function FlowConfigPage({ user }: { user?: CurrentUser | null }) {
  return <RoleAccessProvider user={user} permission="flow:write" read="flow:read"><FlowConfigContent /></RoleAccessProvider>
}

function FlowConfigContent() {
  const isCurrentPage = useCurrentPage()
  const access = useRoleAccess()
  const confirmations = useRoleConfirm()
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
      if (!isCurrentPage()) return
      const res = await flowApi.create({
        business_type: v.business_type, name: v.name,
        definition: { nodes: [], config: { routing_version: 2 } },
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
    confirmations.confirm({
      title: `删除模板「${t.name}」？`,
      content: '删除后，这份草稿将无法继续编辑。',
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
      render: (label: string) => <Text strong>{label}</Text>,
    },
    { title: '模板名称', dataIndex: 'name', width: 200 },
    {
      title: '状态', dataIndex: 'status', width: 100,
      render: (v: string) => {
        const s = STATUS_TAG[v] ?? { text: '状态待核对', color: 'default' }
        return <Tag color={s.color}>{s.text}</Tag>
      },
    },
    {
      title: '生效版本', key: 'ver', width: 140,
      render: (_, r) =>
        r.status === 'published' && r.current_version
          ? <Tag color="blue">第 {r.current_version} 版 · {r.node_count} 个步骤</Tag>
          : <Text type="secondary">未发布</Text>,
    },
    {
      title: '更新时间', dataIndex: 'updated_at', width: 160,
      render: (v: string | null) => (v ? new Date(v).toLocaleString('zh-CN') : '—'),
    },
    {
      title: '操作', key: 'act', width: 180, fixed: 'right',
      render: (_, r) => (
        <div className="flow-template-actions">
          <RoleButton permission="flow:read" size="small" type="primary" icon={<EditOutlined />} onClick={() => setDesignId(r.id)}>
            {access.can() ? '设计' : '查看'}
          </RoleButton>
          {r.status === 'draft' && access.can() && <Dropdown trigger={['click']} menu={{
            items: [{ key: 'remove', label: '删除这份草稿', danger: true }],
            onClick: () => void remove(r),
          }}>
            <button type="button" className="flow-more" aria-label={'更多操作：' + r.name} title="更多操作"><MoreOutlined/></button>
          </Dropdown>}
        </div>
      ),
    },
  ]

  return (
    <div style={{ padding: 24 }}>
      <PageHeader
        title="审批流程配置"
        description="选择申请类型，在画布上安排由谁审批、先后顺序以及不同条件下的办理路线。"
        extra={
          <Space>
            <RoleButton permission="flow:read" icon={<ReloadOutlined />} onClick={load}>刷新</RoleButton>
            <RoleButton type="primary" icon={<PlusOutlined />} onClick={() => { form.resetFields(); setCreateOpen(true) }}>
              新建流程模板
            </RoleButton>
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
            scroll={{ x: 800 }}
            dataSource={rows}
            pagination={false}
            locale={{ emptyText: '还没有流程模板，请联系审批流程管理员配置。' }}
          />
        )}
      </Card>

      <Drawer
        title="新建流程模板"
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        width="min(460px, 100vw)"
        destroyOnClose
        extra={<RoleButton type="primary" onClick={() => void submitCreate()}>创建</RoleButton>}
      >
        <Alert
          type="info" showIcon style={{ marginBottom: 12 }}
          message={`共 ${businessTypes.length} 类业务表单`}
          description="每类业务的申请单都需要一个已发布流程才能走审批；员工端发起申请时按这里的业务类型匹配。每个业务类型同时只允许一条生效流程。"
        />
        <Form form={form} layout="vertical">
          <Form.Item name="business_type" label="业务类型（覆盖全部申请表单）" rules={[{ required: true, message: '请选择业务类型' }]}>
            <Select
              showSearch
              optionFilterProp="label"
              options={businessTypes.map((b) => ({ value: b.value, label: b.label }))}
            />
          </Form.Item>
          <Form.Item name="name" label="模板名称" rules={[{ required: true, message: '请输入模板名称' }]}>
            <Input placeholder="如：请假审批流（3 天以上加签）" />
          </Form.Item>
        </Form>
        <div style={{ marginTop: 8 }}>
          <Text type="secondary" style={{ fontSize: 12 }}>已有模板的业务类型：</Text>
          <div style={{ marginTop: 6 }}>
            {rows.map((r) => (
              <Tag key={r.id} color={r.status === 'published' ? 'green' : 'default'}
                style={{ marginBottom: 4 }}>
                {r.business_type_label}
              </Tag>
            ))}
          </div>
        </div>
      </Drawer>

      <DesignerDrawer key={designId ?? 'closed'}
        templateId={designId}
        onClose={() => setDesignId(null)}
        onSaved={load}
      />
    </div>
  )
}
