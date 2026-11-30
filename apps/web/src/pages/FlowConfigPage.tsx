import { useCurrentPage } from '../utils/use-current-page'
import type { CurrentUser } from '../api/client'
import { RoleAccessProvider, RoleButton, RoleModal, useRoleConfirm, useRoleAccess, RoleOnly } from '../components/RoleAccess'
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
  Alert, App, Card, Drawer, Form, Input, InputNumber, Radio,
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

interface BranchCase { expr: string; targets: string[] }

interface FlowNode {
  id: string
  type: string          // approval / condition / cc_or / notify / end
  name: string
  approver_rule?: { type: string; user_ids?: number[]; role?: string; position_id?: number }
  need_all_or?: string  // all / any / count
  min_approvals?: number
  reject_strategy?: string
  empty_action?: string // W16：审批人为空 terminate/auto_skip
  condition?: { expr: string }
  // W15：多条件分支（树状）cases 顺序求值第一个真命中；else 其他情况。
  // 旧 true/false 二元结构继续兼容。
  branches?: {
    true?: string[]
    false?: string[]
    cases?: BranchCase[]
    else?: string[]
  }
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
  const access = useRoleAccess()
  const [detail, setDetail] = useState<TemplateDetail | null>(null)
  const [loading, setLoading] = useState(false)
  const [nodes, setNodes] = useState<FlowNode[]>([])
  const [name, setName] = useState('')
  const [editingNode, setEditingNode] = useState<FlowNode | null>(null)
  const [nodeModalOpen, setNodeModalOpen] = useState(false)
  const [errors, setErrors] = useState<string[] | null>(null)
  const [userOptions, setUserOptions] = useState<UserOption[]>([])
  const [roleOptions, setRoleOptions] = useState<{ id: number; name: string }[]>([])
  const [positionOptions, setPositionOptions] = useState<{ id: number; name: string }[]>([])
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
      if (access.can()) void (async () => {
        try {
          const options = await api.get<{users: UserOption[]; roles:{id:number;name:string}[];positions:{id:number;name:string}[]}>('/v1/flow/designer-options')
          setUserOptions(options.users); setRoleOptions(options.roles); setPositionOptions(options.positions)
        } catch { setUserOptions([]); setRoleOptions([]); setPositionOptions([]); toast.error('审批人员选项未读完整，请关闭后重试。') }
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
      approver_position: n.approver_rule?.position_id,
      empty_action: n.empty_action,
      reject_strategy: n.reject_strategy ?? 'to_previous',
      condition_expr: n.condition?.expr,
      branch_else: n.branches?.else ?? [],
      // W15：cases 优先；旧二元数据回显为「满足→true 目标」单条件（保存后升级）
      branch_cases: (n.branches?.cases?.length ?? 0) > 0
        ? n.branches!.cases
        : (n.condition?.expr
            ? [{ expr: n.condition.expr, targets: n.branches?.true ?? [] }]
            : []),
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
        // 若为空则其他情况读取构建器内部输入（防止 form 绑定失效）
        let expr = v.condition_expr
        if (!expr) {
          const buildWrap = document.querySelector<HTMLInputElement>(
            '[data-condition-builder] input.ant-input',
          )
          expr = buildWrap?.value || ''
        }
        node.condition = { expr: expr || 'true' }
        // W15 反馈②：多条件分支（cases 顺序判定 + else 其他情况）
        const cases = (v.branch_cases ?? [])
          .filter((x: BranchCase) => x && String(x.expr || '').trim())
          .map((x: BranchCase) => ({
            expr: String(x.expr),
            targets: (x.targets ?? []).map(String),
          }))
        if (cases.length > 0 || v.branch_else?.length) {
          node.branches = {
            cases,
            else: (v.branch_else ?? []).map(String),
          }
        } else {
          // 其他情况：没有任何分支配置时保持旧二元语义（true=条件成立）
          node.branches = { true: [], false: [] }
        }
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
      title={`${access.can() ? '流程设计' : '查看流程'}：${detail?.name ?? ''}`}
      open={templateId != null}
      onClose={onClose}
      width={760}
      destroyOnClose
      extra={
        <Space>
          <RoleButton onClick={() => void saveDraft()}>保存草稿</RoleButton>
          <RoleButton onClick={() => void validate()}>校验</RoleButton>
          <RoleButton type="primary" icon={<RocketOutlined />} onClick={() => void publish()}>
            发布
          </RoleButton>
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
            <Input readOnly={!access.can()} value={name} onChange={(e) => setName(e.target.value)} addonBefore="模板名称" />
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
        </>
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
              if (t === 'approval' || t === 'cc_or') {
                return (
                  <>
                    <Form.Item name="approver_type" label="审批人" rules={[{ required: true }]}
                      extra={t === 'fill' ? '填写节点：被通知人补录信息后流程继续（按通过处理）' : undefined}>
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
                          <Form.Item name="approver_user" label="选择审批人" rules={[{ required: true, message: '请选择审批人' }]}>
                            <Select
                              mode="multiple"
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
                    <Form.Item name="reject_strategy" label="驳回策略"
                      extra="驳回后：上一节点重审，或退回发起人重新提交">
                      <Select
                        options={[
                          { value: 'to_previous', label: '驳回上一节点' },
                          { value: 'to_applicant', label: '退回发起人（可重新提交）' },
                        ]}
                      />
                    </Form.Item>
                    {t === 'approval' && (
                      <Form.Item name="empty_action" label="审批人为空时"
                        extra="按规则解析不到审批人（如无直属上级）时的处理">
                        <Select
                          options={[
                            { value: 'terminate', label: '流程终止（保守，默认）' },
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
                    {/* W15 反馈②：多条件分支——各条件走各自分支（树状），else 其他情况 */}
                    <Form.List name="branch_cases">
                      {(fields, { add, remove }) => (
                        <div style={{ border: '1px solid #ffd591', borderRadius: 6, padding: 8, background: '#fffbe6' }}>
                          <Text type="secondary" style={{ fontSize: 12 }}>
                            按从上到下的顺序检查条件，只走第一个符合条件的分支；都不符合时走“其他情况”。
                          </Text>
                          {fields.map((field) => (
                            <Space key={field.key} align="baseline" style={{ display: 'flex', marginTop: 6 }} wrap>
                              <Form.Item
                                name={[field.name, 'expr']}
                                rules={[{ required: true, message: '条件表达式' }]}
                                style={{ marginBottom: 0 }}
                              >
                                <Input placeholder="如 days > 3" style={{ width: 170 }} />
                              </Form.Item>
                              <Text type="secondary" style={{ fontSize: 12 }}>→</Text>
                              <Form.Item
                                name={[field.name, 'targets']}
                                style={{ marginBottom: 0 }}
                              >
                                <Select
                                  mode="multiple"
                                  placeholder="去向节点（不选 = 结束）"
                                  allowClear
                                  style={{ minWidth: 200 }}
                                  options={branchTargetOptions}
                                />
                              </Form.Item>
                              <RoleButton size="small" type="text" danger icon={<DeleteOutlined />}
                                onClick={() => remove(field.name)} />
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
      </RoleModal>
    </Drawer>
  )
}

/* ---------------- 条件构建器（W11 用户反馈⑦：条件选择化） ---------------- */

/** 条件构建器可用字段（申请表单保存时的内容的常用变量）。 */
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
                <RoleButton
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
            <RoleButton
              size="small" icon={<PlusOutlined />}
              onClick={() => update(
                groups.map((gg, i) => i === gi
                  ? { rows: [...gg.rows, { field: 'days', op: '>', value: '' }] }
                  : gg),
                joins,
              )}
            >
              添加条件（且）
            </RoleButton>
          </div>
        </div>
      ))}
      <RoleButton
        size="small" icon={<PlusOutlined />}
        onClick={() => {
          update(
            [...groups, { rows: [{ field: 'days', op: '>', value: '' }] }],
            [...joins, 'or'],
          )
        }}
      >
        添加分组（默认或）
      </RoleButton>
    </div>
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

      <DesignerDrawer
        templateId={designId}
        onClose={() => setDesignId(null)}
        onSaved={load}
      />
    </div>
  )
}
