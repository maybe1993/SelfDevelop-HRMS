import { editedNode, editorNodes, nodeFields, saveDefinition, type FlowDefinition, type FlowNode, type NodeFields } from '../utils/flow-designer-form'
import { FlowConditionInput, type ConditionField } from '../components/FlowConditionInput'
import { useCurrentPage } from '../utils/use-current-page'
import type { CurrentUser } from '../api/client'
import { RoleAccessProvider, RoleButton, RoleModal, useRoleConfirm, useRoleAccess, RoleOnly } from '../components/RoleAccess'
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
  Alert, App, Card, Checkbox, Drawer, Radio, Form, Input, InputNumber,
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
  const { message: toast } = App.useApp()
  // W12 用户反馈⑨：画布「+」插入新节点的位置（索引）
  const insertAtRef = useRef<number | null>(null)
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
        } catch { if (!alive() || currentId.current !== templateId) return; setUserOptions([]); setRoleOptions([]); setPositionOptions([]); toast.error('审批人员选项未读完整，请关闭后重试。') }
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
        if (!dirty) { onClose(); return }
        confirmations.confirm({
          title: '放弃尚未保存的修改？', content: '关闭后，这次修改会丢失。也可以返回继续编辑并保存草稿。',
          okText: '放弃修改并关闭', cancelText: '返回继续编辑', onOk: onClose,
        })
      }}
      width={760}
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
          <Space direction="vertical" size={8} style={{ width: '100%', marginBottom: 16 }}>
            <Input aria-label="流程名称" disabled={busy} readOnly={!access.can()} value={name} onChange={(e) => setName(e.target.value)} addonBefore="模板名称" />
          </Space>
          <Space direction="vertical" size={4} style={{ marginBottom: 12 }}>
            <Text strong>自动通过设置</Text>
            <Checkbox disabled={!access.can()} checked={Boolean(definition?.config?.auto_pass_same_person ?? true)}
              onChange={e => setApprovalOption('auto_pass_same_person', e.target.checked)}>发起人也是审批人时，自动通过该步骤</Checkbox>
            {usesCanvas ? <Text type="secondary">同一个人在多个步骤负责审批时，每一步都要分别办理。</Text> :
              <Checkbox disabled={!access.can()} checked={Boolean(definition?.config?.auto_pass_approved ?? true)}
                onChange={e => setApprovalOption('auto_pass_approved', e.target.checked)}>同一人在这份申请中已经批准过，后续审批步骤自动通过</Checkbox>}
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
            <RoleButton type="primary" ghost icon={<PlusOutlined />} onClick={() => { insertAtRef.current = nodes.length; openNewNode() }}>
              添加节点
            </RoleButton>
          </div>
        </div>
      )}

      <RoleModal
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
                    {t !== 'cc_or' && (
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
                                rules={[{ required: true, message: '请填写完整的分支条件。' }]}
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
        </Form>
      </RoleModal>
    </Drawer>
  )
}

/* ---------------- 流程画布（W14 反馈⑥：参照钉钉/飞书审批流设计重做） ----------------
 * 设计要点（对标主流工作流设计器）：
 * - 节点纵向排列，每个节点是白底圆角卡片：图标 + 类型徽标 + 名称 + 摘要 + 操作钮
 * - 节点之间的连接线上悬浮「＋」，点击在该处插入节点
 * - 条件分支节点下方拆出「满足 / 不满足」两条列，各自由虚线框包裹，列内显示去向
 * - 末尾固定「结束」节点，所有分支汇聚
 * - 删除/上移/下移直接放在节点卡片上（hover 高亮）
 */

const NODE_COLOR: Record<string, string> = {
  approval: '#1677ff',
  condition: '#fa8c16',
  cc_or: '#722ed1',
  notify: '#13c2c2',
  end: '#8c8c8c',
}

const NODE_ICON: Record<string, string> = {
  approval: '✓',
  condition: '⑂',
  cc_or: '⧉',
  notify: '🔔',
  end: '■',
}

function NodeCard({
  node, idx, total, onEdit, onDelete, onMove,
}: {
  node: FlowNode
  idx: number
  total: number
  onEdit: (n: FlowNode) => void
  onDelete: (id: string) => void
  onMove: (idx: number, dir: -1 | 1) => void
}) {
  const access = useRoleAccess()
  const meta = NODE_TYPE_LABEL[node.type] ?? { text: node.type, color: 'default' }
  const color = NODE_COLOR[node.type] ?? '#1677ff'
  const isBranch = node.type === 'condition'
  void isBranch  // 分支渲染已上移到 TreeCanvas，卡片统一宽度
  const summary: string[] = []
  if (node.approver_rule) {
    const who = {
      direct_manager: '直属上级',
      department_manager: '部门负责人',
      specified_user: `${(node.approver_rule.user_ids ?? []).length} 名指定用户`,
      role: '按角色',
    }[node.approver_rule.type] ?? node.approver_rule.type
    let line = `由 ${who} 审批`
    if (node.need_all_or === 'all') line += ' · 会签（全部通过）'
    if (node.need_all_or === 'count') line += ` · 计数会签 ≥${node.min_approvals ?? 1} 人`
    if (node.reject_strategy === 'to_applicant') line += ' · 驳回退发起人'
    summary.push(line)
  }
  if (node.condition?.expr) summary.push(`条件：${node.condition.expr}`)
  return (
    <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', width: '100%' }}>
      {/* 节点卡片 */}
      <div
        onClick={() => { if (access.can()) onEdit(node) }}
        style={{
          cursor: 'pointer',
          width: 300,
          maxWidth: '95%',
          background: '#fff',
          border: `1px solid ${color}33`,
          borderLeft: `4px solid ${color}`,
          borderRadius: 10,
          padding: '10px 14px',
          boxShadow: '0 1px 4px rgba(0,0,0,0.06)',
        }}
      >
        <Space size={8} style={{ justifyContent: 'space-between', width: '100%' }}>
          <Space size={8}>
            <span
              style={{
                display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
                width: 24, height: 24, borderRadius: 6, background: `${color}1a`,
                color, fontSize: 13, fontWeight: 600,
              }}
            >
              {NODE_ICON[node.type] ?? '•'}
            </span>
            <Text strong style={{ fontSize: 14 }}>{node.name}</Text>
            <Tag color={meta.color} style={{ marginRight: 0, fontSize: 11 }}>{meta.text}</Tag>
          </Space>
        </Space>
        {summary.length > 0 && (
          <div style={{ marginTop: 4, paddingLeft: 32 }}>
            {summary.map((s, i) => (
              <div key={i} style={{ fontSize: 12, color: '#8c8c8c', lineHeight: '18px' }}>{s}</div>
            ))}
          </div>
        )}
        {/* 操作条（hover 才出现） */}
        <div className="flow-node-actions" style={{ marginTop: 6, paddingLeft: 32 }}>
          <Space size={0}>
            <RoleButton size="small" type="text" icon={<EditOutlined />}
              onClick={(e) => { e.stopPropagation(); onEdit(node) }} />
            <RoleButton size="small" type="text" icon={<ArrowUpOutlined />} disabled={idx === 0}
              onClick={(e) => { e.stopPropagation(); onMove(idx, -1) }} />
            <RoleButton size="small" type="text" icon={<ArrowDownOutlined />} disabled={idx === total - 1}
              onClick={(e) => { e.stopPropagation(); onMove(idx, 1) }} />
            <RoleButton size="small" type="text" danger icon={<DeleteOutlined />}
              onClick={(e) => { e.stopPropagation(); onDelete(node.id) }} />
          </Space>
        </div>
      </div>

    </div>
  )
}

/** 条件分支树状渲染：cases 多列 + else 其他情况列（列内显示表达式与去向节点名）。 */
/**
 * 树状画布（对标低代码平台样式）：
 * 主干自上而下；condition 节点渲染为菱形分流器 + 各分支列并排，
 * 每列头部为「分支」条件卡，列内**内嵌渲染目标节点卡**（递归），列尾汇聚回主干。
 * 非条件节点保持线性主干。
 */

const BRANCH_COLORS = ['#1677ff', '#722ed1', '#13c2c2', '#eb2f96', '#faad14', '#52c41a']

/** 一棵画布树：主干节点序列；condition 节点携带分支列（每列是另一棵子树序列）。 */
interface CanvasColumn {
  key: string
  label: string        // 分支条件摘要 / 其他情况
  expr?: string
  color: string
  isElse: boolean
  nodeIds: string[]    // 该分支列内联渲染的节点 id 序列
  targetsRaw: string[] // 原始 targets（配置了但节点不存在时提示）
}

function branchColumnsOf(node: FlowNode): CanvasColumn[] {
  const branches = node.branches ?? {}
  const cases = branches.cases ?? []
  if (cases.length > 0 || branches.else != null) {
    const cols: CanvasColumn[] = cases.map((cs, i) => ({
      key: `case-${i}`,
      label: cs.expr ? cs.expr : `分支 ${i + 1}`,
      expr: cs.expr,
      color: BRANCH_COLORS[i % BRANCH_COLORS.length],
      isElse: false,
      nodeIds: (cs.targets ?? []).filter((t) => t),
      targetsRaw: cs.targets ?? [],
    }))
    cols.push({
      key: 'else',
      label: '所有其他数据',
      color: '#8c8c8c',
      isElse: true,
      nodeIds: (branches.else ?? []).filter((t) => t),
      targetsRaw: branches.else ?? [],
    })
    return cols
  }
  // 旧二元结构
  return [
    { key: 'true', label: '满足条件', color: '#52c41a', isElse: false,
      nodeIds: (branches.true ?? []).filter((t) => t), targetsRaw: branches.true ?? [] },
    { key: 'false', label: '不满足条件', color: '#8c8c8c', isElse: true,
      nodeIds: (branches.false ?? []).filter((t) => t), targetsRaw: branches.false ?? [] },
  ]
}

/** 条件节点及其分支列内联渲染掉的节点 id 集合（主干跳过它们）。 */
function inlinedIdsOf(nodes: FlowNode[]): Set<string> {
  const inlined = new Set<string>()
  for (const n of nodes) {
    if (n.type !== 'condition') continue
    for (const col of branchColumnsOf(n)) {
      for (const id of col.nodeIds) {
        // 只内联「顺序上紧跟在条件节点之后」的目标——与运行时 advance 的
        // 唯一分支语义一致（分支目标执行完落汇聚点）；更远的节点留在主干
        const tIdx = nodes.findIndex((x) => x.id === id)
        const cIdx = nodes.findIndex((x) => x.id === n.id)
        if (tIdx > cIdx) inlined.add(id)
      }
    }
  }
  return inlined
}

function TreeCanvas({
  nodes, onEdit, onDelete, onMove, onInsertAfter, depth = 0, hideIds,
}: {
  nodes: FlowNode[]
  onEdit: (n: FlowNode) => void
  onDelete: (id: string) => void
  onMove: (idx: number, dir: -1 | 1) => void
  onInsertAfter: (idx: number) => void
  depth?: number
  hideIds?: Set<string>
}) {
  const hidden = hideIds ?? new Set<string>()
  const idToName = (id: string) => nodes.find((n) => n.id === id)?.name ?? id
  const mainline = nodes
    .map((n, idx) => ({ n, idx }))
    .filter(({ n }) => !hidden.has(n.id))

  return (
    <>
      {mainline.length === 0 && depth === 0 && (
        <>
          <ConnectorWithPlus onInsert={() => onInsertAfter(-1)} />
          <Text type="secondary" style={{ padding: '8px 0' }}>
            还没有节点——点上方「＋」添加第一个审批节点
          </Text>
        </>
      )}
      {mainline.map(({ n, idx }) => {
        const isCondition = n.type === 'condition'
        const cols = isCondition ? branchColumnsOf(n) : []
        return (
          <div key={n.id} style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', width: '100%' }}>
            <ConnectorWithPlus onInsert={() => onInsertAfter(idx - 1)} />
            <NodeCard node={n} idx={idx} total={nodes.length} onEdit={onEdit} onDelete={onDelete} onMove={onMove} />

            {isCondition && cols.length > 0 && (
              <>
                {/* 分流指示：三叉线 */}
                <div style={{ position: 'relative', width: '100%', height: 26 }}>
                  <div style={{ position: 'absolute', left: '50%', top: 0, width: 2, height: 13, background: '#d9d9d9', transform: 'translateX(-50%)' }} />
                  <div style={{
                    position: 'absolute', left: '12%', right: '12%', top: 13, height: 2,
                    background: '#d9d9d9',
                  }} />
                  {cols.map((col, i) => {
                    const left = cols.length === 1 ? '50%' : `${12 + (76 / (cols.length - 1)) * i}%`
                    return (
                      <div key={col.key} style={{
                        position: 'absolute', top: 13, left, width: 2, height: 13,
                        background: '#d9d9d9', transform: 'translateX(-50%)',
                      }} />
                    )
                  })}
                </div>
                {/* 分支列并排 */}
                <div style={{
                  display: 'flex', width: '100%', justifyContent: 'center',
                  gap: 12, overflowX: 'auto', padding: '0 8px 4px',
                }}>
                  {cols.map((col) => {
                    const colNodes = col.nodeIds
                      .map((id) => nodes.find((x) => x.id === id))
                      .filter((x): x is FlowNode => !!x)
                    const missing = col.targetsRaw.filter((t) => !nodes.find((x) => x.id === t))
                    return (
                      <div key={col.key} style={{
                        minWidth: 220, maxWidth: 280, flex: '1 0 220px',
                        border: `1px solid ${col.color}44`, borderTop: `3px solid ${col.color}`,
                        borderRadius: 10, background: col.isElse ? '#fafafa' : '#fff',
                        boxShadow: '0 1px 4px rgba(0,0,0,0.05)',
                        display: 'flex', flexDirection: 'column', alignItems: 'center',
                        padding: '8px 8px 10px',
                      }}>
                        {/* 分支条件卡 */}
                        <div style={{ width: '100%', textAlign: 'center', padding: '2px 6px 6px' }}>
                          <Text strong style={{ fontSize: 13, color: col.color }}>
                            {col.isElse ? '其他情况' : '分支'}{cols.length > 1 ? ` ${col.isElse ? '' : cols.indexOf(col) + 1}` : ''}
                          </Text>
                          <div style={{
                            marginTop: 4, background: `${col.color}0d`, borderRadius: 6,
                            padding: '3px 8px', fontSize: 12, color: '#595959',
                            wordBreak: 'break-all',
                          }}>
                            {col.label}
                          </div>
                        </div>
                        {/* 列内目标节点（递归主干渲染） */}
                        {colNodes.length > 0 ? (
                          <div style={{ width: '100%', display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
                            <TreeCanvas
                              nodes={colNodes}
                              onEdit={onEdit}
                              onDelete={onDelete}
                              onMove={depth === 0 ? onMove : () => undefined}
                              onInsertAfter={onInsertAfter}
                              depth={depth + 1}
                            />
                          </div>
                        ) : (
                          <Text type="secondary" style={{ fontSize: 12, padding: '6px 0' }}>
                            {missing.length > 0
                              ? `→ ${missing.map(idToName).join('、')}（节点未找到）`
                              : '无节点，直接结束'}
                          </Text>
                        )}
                        <RoleOnly><PlusCircleOutlined
                          title="在此分支添加节点（插入到条件节点之后）"
                          onClick={() => onInsertAfter(nodes.findIndex((x) => x.id === n.id))}
                          style={{ color: '#1677ff', cursor: 'pointer', fontSize: 16, marginTop: 6 }}
                        /></RoleOnly>
                      </div>
                    )
                  })}
                </div>
                {/* 汇聚指示 */}
                <div style={{ position: 'relative', width: '100%', height: 22 }}>
                  {cols.map((col, i) => {
                    const left = cols.length === 1 ? '50%' : `${12 + (76 / (cols.length - 1)) * i}%`
                    return (
                      <div key={col.key} style={{
                        position: 'absolute', top: 0, left, width: 2, height: 11,
                        background: '#d9d9d9', transform: 'translateX(-50%)',
                      }} />
                    )
                  })}
                  <div style={{ position: 'absolute', left: '12%', right: '12%', top: 11, height: 2, background: '#d9d9d9' }} />
                  <div style={{ position: 'absolute', left: '50%', top: 11, width: 2, height: 11, background: '#d9d9d9', transform: 'translateX(-50%)' }} />
                </div>
              </>
            )}
          </div>
        )
      })}
      {depth === 0 && mainline.length > 0 && (
        <ConnectorWithPlus onInsert={() => onInsertAfter(nodes.length - 1)} />
      )}
    </>
  )
}

/** 顶层画布：主干扫描渲染；条件分支目标节点内联进分支列。 */
function FlowCanvas({
  nodes, onEdit, onDelete, onMove, onInsertAfter,
}: {
  nodes: FlowNode[]
  onEdit: (n: FlowNode) => void
  onDelete: (id: string) => void
  onMove: (idx: number, dir: -1 | 1) => void
  onInsertAfter: (idx: number) => void
}) {
  const hideIds = inlinedIdsOf(nodes)
  const access = useRoleAccess()
  return (
    <div
      className="flow-canvas"
      style={{
        border: '1px solid #f0f0f0', borderRadius: 12, padding: 20,
        background: 'linear-gradient(180deg,#fafafa 0%,#f5f7fa 100%)', marginBottom: 16,
      }}
    >
      <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 12 }}>
        {access.can() ? '点节点编辑 · 节点间「＋」插入 · 条件分支按树状并列展示 · 结束节点自动生成' : '仅供查看审批步骤；如需修改，请联系审批流程管理员。'}
      </Text>
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
        {/* 发起节点（固定） */}
        <div
          style={{
            width: 220, textAlign: 'center', background: '#fff',
            border: '1px solid #d9d9d9', borderRadius: 10, padding: '8px 12px',
            boxShadow: '0 1px 2px rgba(0,0,0,0.04)',
          }}
        >
          <Text strong>👤 发起申请</Text>
          <div style={{ fontSize: 12, color: '#8c8c8c' }}>申请人提交后进入流程</div>
        </div>

        <TreeCanvas
          nodes={nodes}
          onEdit={onEdit}
          onDelete={onDelete}
          onMove={onMove}
          onInsertAfter={onInsertAfter}
          hideIds={hideIds}
        />

        {/* 结束节点（固定） */}
        <Tag icon={<FlagOutlined />} style={{ background: '#fff', padding: '4px 14px', marginTop: 12 }}>
          流程结束
        </Tag>
      </div>
    </div>
  )
}

/** 节点间连接线 + 悬浮「＋」插入按钮 */
function ConnectorWithPlus({
  onInsert,
}: { onInsert: () => void }) {
  return (
    <div
      className="flow-connector"
      style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', height: 34, position: 'relative' }}
    >
      <div style={{ width: 2, flex: 1, background: '#d9d9d9' }} />
      <RoleOnly><PlusCircleOutlined
        title="在此插入节点"
        onClick={onInsert}
        style={{
          position: 'absolute', top: '50%', transform: 'translateY(-50%)',
          color: '#1677ff', cursor: 'pointer', fontSize: 17,
          background: '#fff', borderRadius: '50%', zIndex: 1,
        }}
      /></RoleOnly>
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
          <RoleButton permission="flow:read" size="small" type="primary" icon={<EditOutlined />} onClick={() => setDesignId(r.id)}>
            {access.can() ? '设计' : '查看'}
          </RoleButton>
          {r.status !== 'published' && (
            <RoleButton size="small" danger onClick={() => void remove(r)}>删除</RoleButton>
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
        width={460}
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
