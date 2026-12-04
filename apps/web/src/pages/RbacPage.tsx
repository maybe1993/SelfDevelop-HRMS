import { useCurrentPage } from '../utils/use-current-page'
import type { CurrentUser } from '../api/client'
import { RoleAccessProvider, RoleButton, RoleModal } from '../components/RoleAccess'
/**
 * 角色权限管理页（system:rbac 权限）—— W10 补全版。
 *
 * Tab 1 角色与权限：角色列表（可新增）+ 功能权限矩阵 + 数据权限（数据范围）
 * Tab 2 用户账号：账号列表 + 新建账号（关联员工/分配角色）+ 编辑/重置密码/启停
 *               + 一键「为无账号员工生成账号」（P5：账号与花名册匹配）
 *
 * 权限码目录与后端 rbac.py 的 PERMISSION_CATALOG 一一对应；
 * 保存后相关用户被强制下线，重新登录装载新权限。
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Alert, App, Card, Checkbox, Form, Input, Select,
  Space, Table, Tabs, Tag, Tooltip, Typography,
} from 'antd'
import {
  ReloadOutlined, SaveOutlined, PlusOutlined, UserAddOutlined,
  UserOutlined, KeyOutlined, StopOutlined, PlayCircleOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { api, ApiError } from '../api/client'
import { ErrorState, LoadingSkeleton, PageHeader } from '../components/States'
import PasswordPolicyTab from './PasswordPolicyTab'
import { usePasswordRequirements, passwordRequirementsText } from '../utils/password-requirements'

const { Text } = Typography

/* ---------------- API ---------------- */

interface PermissionItem {
  code: string
  name: string
  group: string
  description: string
  in_db: boolean
}

interface RoleItem {
  configuration_token: string
  id: number
  code: string
  name: string
  description: string | null
  is_super: boolean
  status: string
  data_scope_type: string
  department_ids: number[]
  user_count: number
  permission_codes: string[]
  field_visibility: Record<string, Record<string, string>>
}

interface DisplayField { code: string; name: string; contexts: Record<string, string>; modes: string[] }
const DISPLAY_LABELS: Record<string, string> = { hidden: '隐藏', masked: '部分显示', visible: '完整显示' }

interface UserItem {
  configuration_token: string
  id: number
  username: string
  display_name: string | null
  employee_id: number | null
  employee_no: string | null
  employee_name: string | null
  status: string
  must_change_password: boolean
  last_login_at: string | null
  roles: { id: number; name: string; code: string; is_super: boolean }[]
}

interface EmployeeOption { id: number; employee_no: string; name: string }

const rbacApi = {
  permissions: () => api.get<PermissionItem[]>('/v1/rbac/permissions'),
  roles: () => api.get<RoleItem[]>('/v1/rbac/roles'),
  departments: () => api.get<{ id: number; name: string }[]>('/v1/rbac/departments'),
  dataScopes: () => api.get<{ value: string; label: string }[]>('/v1/rbac/data-scopes'),
  grant: (roleId: number, codes: string[]) =>
    api.post<{ message: string }>(`/v1/rbac/roles/${roleId}/permissions`, {
      permission_codes: codes,
    }),
  createRole: (body: {
    code: string; name: string; description?: string
    data_scope_type: string; department_ids?: number[]; permission_codes: string[]
  }) => api.post<{ id: number; message: string }>('/v1/rbac/roles', body),
  updateRole: (roleId: number, body: {
    expected_configuration_token?: string
    name?: string; description?: string; data_scope_type?: string; department_ids?: number[]; status?: string; permission_codes?: string[]
    field_visibility?: RoleItem['field_visibility']; expected_field_visibility?: RoleItem['field_visibility']
  }) => api.patch<{ message: string }>(`/v1/rbac/roles/${roleId}`, body),
  users: (params: Record<string, string | number>) => {
    const qs = new URLSearchParams()
    for (const [k, v] of Object.entries(params)) qs.set(k, String(v))
    return api.get<{ total: number; items: UserItem[] }>(`/v1/rbac/users?${qs}`)
  },
  createUser: (body: {
    username: string; password: string; display_name?: string
    employee_id?: number | null; role_ids: number[]
    expected_role_tokens: Record<number, string>
  }) => api.post<{ id: number; message: string }>('/v1/rbac/users', body),
  updateUser: (userId: number, body: Record<string, unknown>) =>
    api.patch<{ message: string }>(`/v1/rbac/users/${userId}`, body),
  matchEmployees: (password: string, role_ids: number[], expected_role_tokens: Record<number, string>) =>
    api.post<{ created: number; skipped: number; message: string }>(
      '/v1/rbac/users/match-employees', { password, role_ids, expected_role_tokens },
    ),
  employees: async () => {
    const items: EmployeeOption[] = []
    let expected: number | null = null
    for (let page = 1; ; page++) {
      const result = await api.get<{ total: number; items: EmployeeOption[] }>(`/v1/rbac/employees?page=${page}&page_size=200`)
      if (expected === null) expected = result.total
      if (expected !== result.total || (result.items.length === 0 && items.length < expected)) throw new Error('员工名单有变化，请重新打开表单。')
      items.push(...result.items)
      if (new Set(items.map(e => e.id)).size !== items.length || items.length > expected) throw new Error('员工名单未读完整，请重新打开表单。')
      if (items.length === expected) return { total: expected, items }
    }
  },
}

const SCOPE_LABEL: Record<string, string> = {
  company: '全公司', dept_and_children: '本部门及下级',
  dept: '仅本部门', dept_custom: '指定部门', self: '仅本人',
}

function DisplayEditor({ role, onClose, onSaved }: {
  role: RoleItem; onClose: () => void; onSaved: (policy: RoleItem['field_visibility']) => void
}) {
  const [catalog, setCatalog] = useState<DisplayField[]>([])
  const [original, setOriginal] = useState<RoleItem['field_visibility'] | null>(null)
  const [configurationToken, setConfigurationToken] = useState('')
  const [draft, setDraft] = useState<RoleItem['field_visibility']>({})
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const mounted = useRef(true)
  const { message: toast } = App.useApp()
  useEffect(() => {
    mounted.current = true
    let alive = true
    void Promise.all([api.get<DisplayField[]>('/v1/rbac/field-visibility-catalog'), rbacApi.roles()])
      .then(([fields, roles]) => {
        const fresh = roles.find(r => r.id === role.id)
        if (!fields.length || !fresh || !fresh.configuration_token || fresh.is_super || !fresh.field_visibility || typeof fresh.field_visibility !== 'object') {
          throw new ApiError(409, { code: 'ROLE_DISPLAY_INCOMPLETE', message: '角色显示设置未读完整，请关闭后重新打开。' })
        }
        if (alive) {
          setCatalog(fields); setOriginal(fresh.field_visibility)
          setConfigurationToken(fresh.configuration_token)
          setDraft(JSON.parse(JSON.stringify(fresh.field_visibility)) as RoleItem['field_visibility'])
        }
      }).catch(e => { if (alive) setError(e) })
    return () => { alive = false; mounted.current = false }
  }, [role.id])
  const save = async () => {
    if (!original || busy || error) return
    setBusy(true)
    try {
      await rbacApi.updateRole(role.id, { field_visibility: draft, expected_field_visibility: original,
        expected_configuration_token: configurationToken })
      if (mounted.current) {
        toast.success('显示设置已保存，相关账号需要重新登录。修改其他设置前请重新读取角色。')
        onSaved(draft)
      }
    } catch (e) { if (mounted.current) setError(e) }
    finally { if (mounted.current) setBusy(false) }
  }
  return <RoleModal title={`${role.name}：敏感内容显示`} open onCancel={onClose}
    onOk={() => void save()} okText="保存显示设置" confirmLoading={busy}
    okButtonProps={{ disabled: !original || !!error }} width={700} destroyOnClose>
    <Alert type="info" showIcon message="按内容和使用页面分别设置"
      description="显示内容不等于开放功能或扩大员工范围。旧角色保留原来的显示方式，新角色默认隐藏；多个角色中，有一个允许查看即可查看。员工本人申请和已发工资条仍按本人入口核对。" />
    {error ? <ErrorState error={error} /> : !original ? <LoadingSkeleton /> :
      <Form layout="vertical" style={{ marginTop: 16 }}>
        {catalog.map(field => <div key={field.code}>
          <Text strong>{field.name}</Text>
          {Object.entries(field.contexts).map(([context, label]) =>
            <Form.Item key={context} label={label} style={{ marginBottom: 12 }}>
              <Select aria-label={`${field.name}：${label}`} value={draft[field.code]?.[context] ?? 'hidden'}
                options={field.modes.map(mode => ({ value: mode, label: DISPLAY_LABELS[mode] }))}
                onChange={mode => setDraft(previous => ({ ...previous,
                  [field.code]: { ...previous[field.code], [context]: mode } }))} />
            </Form.Item>)}
        </div>)}
      </Form>}
  </RoleModal>
}

/* ---------------- Tab 1：角色与权限 ---------------- */

function RolesTab({ perms }: { perms: PermissionItem[] }) {
  const isCurrentPage = useCurrentPage()
  const [roles, setRoles] = useState<RoleItem[]>([])
  const [scopes, setScopes] = useState<{ value: string; label: string }[]>([])
  const [drafts, setDrafts] = useState<Record<number, string[]>>({})
  const [scopeDrafts, setScopeDrafts] = useState<Record<number, string>>({})
  const [departmentOptions, setDepartmentOptions] = useState<{ value: number; label: string }[]>([])
  const [departmentDrafts, setDepartmentDrafts] = useState<Record<number, number[]>>({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [busyRoleId, setBusyRoleId] = useState<number | null>(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [displayRole, setDisplayRole] = useState<RoleItem | null>(null)
  const [form] = Form.useForm()
  const { message: toast } = App.useApp()

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [r, sc, depts] = await Promise.all([rbacApi.roles(), rbacApi.dataScopes(), rbacApi.departments()])
      setDepartmentOptions(depts.map((d) => ({ value: d.id, label: d.name })))
      setDepartmentDrafts(Object.fromEntries(r.map((role) => [role.id, role.department_ids ?? []])))
      setRoles(r)
      setScopes(sc)
      const d: Record<number, string[]> = {}
      const s: Record<number, string> = {}
      for (const role of r) {
        d[role.id] = [...role.permission_codes]
        s[role.id] = role.data_scope_type
      }
      setDrafts(d)
      setScopeDrafts(s)
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const toggle = (roleId: number, code: string) => {
    setDrafts((prev) => {
      const cur = prev[roleId] ?? []
      const next = cur.includes(code) ? cur.filter((c) => c !== code) : [...cur, code]
      return { ...prev, [roleId]: next }
    })
  }

  const save = async (role: RoleItem) => {
    setBusyRoleId(role.id)
    try {
      const scope = scopeDrafts[role.id] ?? role.data_scope_type
      const departments = departmentDrafts[role.id] ?? []
      if (scope === 'dept_custom' && departments.length === 0) {
        toast.error('请至少选择一个部门')
        return
      }
      await rbacApi.updateRole(role.id, {
        expected_configuration_token: role.configuration_token,
        data_scope_type: scope,
        ...(scope === 'dept_custom' ? { department_ids: departments } : {}),
        permission_codes: drafts[role.id] ?? [],
      })
      toast.success('已保存，相关用户需要重新登录')
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '保存失败')
    } finally {
      setBusyRoleId(null)
    }
  }

  const submitCreate = async () => {
    try {
      const values = await form.validateFields()
      if (!isCurrentPage()) return
      const res = await rbacApi.createRole({
        code: values.code, name: values.name,
        description: values.description || undefined,
        data_scope_type: values.data_scope_type || 'self',
        ...(values.data_scope_type === 'dept_custom' ? { department_ids: values.department_ids } : {}),
        permission_codes: values.permission_codes || [],
      })
      toast.success(res.message)
      setCreateOpen(false)
      form.resetFields()
      await load()
    } catch (e) {
      if (e instanceof Error) toast.error(e.message)
      if (e instanceof ApiError && e.code === 'PASSWORD_COMPANY_RULE') refresh()
    }
  }

  const columns: ColumnsType<RoleItem> = [
    {
      title: '角色', dataIndex: 'name', width: 170, fixed: 'left',
      render: (v: string, r) => (
        <Space direction="vertical" size={0}>
          <Text strong>{v}</Text>
          <Tag color={r.status === 'active' ? 'green' : 'default'}>{r.status === 'active' ? '启用' : '停用'}</Tag>
          <Text type="secondary" style={{ fontSize: 12 }}>{r.code}</Text>
          <Text type="secondary" style={{ fontSize: 11 }}>
            {r.user_count} 名成员 · 数据范围：{SCOPE_LABEL[r.data_scope_type] ?? r.data_scope_type}
          </Text>
        </Space>
      ),
    },
    {
      title: '数据权限', width: 220,
      render: (_, r) =>
        r.is_super ? <Tag color="purple">全部数据</Tag> : (
          <Space direction="vertical">
          <RoleButton size="small" onClick={() => setDisplayRole(r)}>设置显示内容</RoleButton>
          <Select
            size="small" style={{ width: 190 }}
            value={scopeDrafts[r.id] ?? r.data_scope_type}
            onChange={(v) => setScopeDrafts((p) => ({ ...p, [r.id]: v }))}
            options={scopes.map((s) => ({ value: s.value, label: s.label }))}
          />
          {(scopeDrafts[r.id] ?? r.data_scope_type) === 'dept_custom' && (
            <Select mode="multiple" size="small" style={{ width: 190 }}
              placeholder="请选择部门" aria-label={`${r.name}可查看的部门`}
              options={departmentOptions} value={departmentDrafts[r.id] ?? []}
              onChange={(ids: number[]) => setDepartmentDrafts((p) => ({ ...p, [r.id]: ids }))}
              optionFilterProp="label" />
          )}
          </Space>
        ),
    },
    {
      title: '功能权限', dataIndex: 'permission_codes',
      render: (_, r) =>
        r.is_super ? (
          <Tag color="purple">拥有一切权限（不可配置）</Tag>
        ) : (
          <Space direction="vertical" size={8} style={{ width: '100%' }}>
            {/* W14 反馈⑦：分组标题 + 全选。勾选粒度=单个权限码；
                服务端按权限码逐项校验，勾什么给什么，不会因勾一项而放大 */}
            {Array.from(new Set(perms.map((p) => p.group))).map((group) => {
              const groupPerms = perms.filter((p) => p.group === group)
              const checked = groupPerms.filter((p) => (drafts[r.id] ?? []).includes(p.code)).length
              return (
                <div key={group}>
                  <Space size={8}>
                    <Checkbox
                      checked={checked === groupPerms.length && groupPerms.length > 0}
                      indeterminate={checked > 0 && checked < groupPerms.length}
                      onChange={(e) => {
                        const cur = new Set(drafts[r.id] ?? [])
                        groupPerms.forEach((p) =>
                          e.target.checked ? cur.add(p.code) : cur.delete(p.code))
                        setDrafts((prev) => ({ ...prev, [r.id]: Array.from(cur) }))
                      }}
                    >
                      <Text strong style={{ fontSize: 12 }}>{group}</Text>
                    </Checkbox>
                    <Text type="secondary" style={{ fontSize: 11 }}>{checked}/{groupPerms.length}</Text>
                  </Space>
                  <Space size={[8, 4]} wrap style={{ marginTop: 4, paddingLeft: 24 }}>
                    {groupPerms.map((p) => (
                      <Tooltip key={p.code} title={p.description} placement="topLeft">
                        <Checkbox
                          checked={(drafts[r.id] ?? []).includes(p.code)}
                          onChange={() => toggle(r.id, p.code)}
                        >
                          <Text style={{ fontSize: 13 }}>{p.name}</Text>
                        </Checkbox>
                      </Tooltip>
                    ))}
                  </Space>
                </div>
              )
            })}
          </Space>
        ),
    },
    {
      title: '操作', width: 150, fixed: 'right',
      render: (_, r) =>
        r.is_super ? null : (
          <Space direction="vertical">
          <RoleButton
            type="primary" size="small" icon={<SaveOutlined />}
            loading={busyRoleId === r.id}
            onClick={() => void save(r)}
          >
            保存
          </RoleButton>
          <RoleButton size="small" danger={r.status === 'active'} onClick={async () => {
            try {
              const result = await rbacApi.updateRole(r.id, { status: r.status === 'active' ? 'disabled' : 'active', expected_configuration_token: r.configuration_token })
              toast.success(result.message)
              await load()
            } catch (error) { toast.error(error instanceof Error ? error.message : '操作失败，请重试') }
          }}>{r.status === 'active' ? '停用角色' : '启用角色'}</RoleButton>
          </Space>
        ),
    },
  ]

  if (loading) return <LoadingSkeleton />
  if (error) return <ErrorState error={error} onRetry={load} />

  return (
    <>
      {displayRole && <DisplayEditor key={displayRole.id} role={displayRole} onClose={() => setDisplayRole(null)}
        onSaved={policy => {
          setRoles(previous => previous.map(role => role.id === displayRole.id ? { ...role, field_visibility: policy } : role))
          setDisplayRole(null)
        }} />}
      <div style={{ marginBottom: 16 }}>
        <RoleButton icon={<ReloadOutlined />} onClick={() => void load()} style={{ marginRight: 8 }}>
          重新读取角色
        </RoleButton>
        <Text type="secondary">重新读取会清除尚未保存的角色改动。</Text>
        <RoleButton type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
          新增角色
        </RoleButton>
      </div>
      <Table
        rowKey="id"
        columns={columns}
        dataSource={roles.filter((r) => !r.is_super)}
        pagination={false}
        scroll={{ x: 900 }}
        locale={{ emptyText: '暂无可配置角色，点击「新增角色」创建' }}
      />
      <RoleModal
        title="新增角色"
        open={createOpen}
        onOk={() => void submitCreate()}
        onCancel={() => setCreateOpen(false)}
        okText="创建"
        destroyOnClose
      >
        <Alert type="info" showIcon message="新角色的敏感内容默认隐藏"
          description="创建后可在“设置显示内容”中逐项开放；勾选功能不会自动开放工资金额、个人基数等内容。" />
        <Form form={form} layout="vertical" initialValues={{ data_scope_type: 'self' }}>
          <Form.Item
            name="code" label="角色编码"
            rules={[
              { required: true, message: '请输入角色编码' },
              { pattern: /^[a-z][a-z0-9_]*$/, message: '小写字母开头，仅小写字母/数字/下划线' },
            ]}
          >
            <Input placeholder="如 workshop_manager" />
          </Form.Item>
          <Form.Item name="name" label="角色名称" rules={[{ required: true, message: '请输入角色名称' }]}>
            <Input placeholder="如 车间主任" />
          </Form.Item>
          <Form.Item name="data_scope_type" label="数据权限（数据范围）">
            <Select options={scopes.map((s) => ({ value: s.value, label: s.label }))} />
          </Form.Item>
          <Form.Item noStyle shouldUpdate={(before, after) => before.data_scope_type !== after.data_scope_type}>
            {({ getFieldValue }) => getFieldValue('data_scope_type') === 'dept_custom' ? (
              <Form.Item name="department_ids" label="可查看的部门"
                rules={[{ required: true, type: 'array', min: 1, message: '请至少选择一个部门' }]}>
                <Select mode="multiple" options={departmentOptions} optionFilterProp="label" placeholder="请选择部门" />
              </Form.Item>
            ) : null}
          </Form.Item>
          <Form.Item name="permission_codes" label="初始功能权限">
            <Select
              mode="multiple" allowClear optionFilterProp="label" placeholder="选择权限（可留空稍后配置）"
              options={perms.map((p) => ({ value: p.code, label: `${p.group} / ${p.name}` }))}
            />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <Input.TextArea rows={2} placeholder="角色职责说明（可选）" />
          </Form.Item>
        </Form>
      </RoleModal>
    </>
  )
}

/* ---------------- Tab 2：用户账号 ---------------- */

function UsersTab() {
  const isCurrentPage = useCurrentPage()
  const [rows, setRows] = useState<UserItem[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [keyword, setKeyword] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [matchOpen, setMatchOpen] = useState(false)
  const [editing, setEditing] = useState<UserItem | null>(null)
  const { policy, refresh } = usePasswordRequirements(createOpen || matchOpen || !!editing)
  const requirements = passwordRequirementsText(policy, 6)
  const [employees, setEmployees] = useState<EmployeeOption[]>([])
  const [roleOptions, setRoleOptions] = useState<{ value: number; label: string }[]>([])
  const [roleTokens, setRoleTokens] = useState<Record<number, string>>({})
  const [form] = Form.useForm()
  const [editForm] = Form.useForm()
  const [matchForm] = Form.useForm()
  const { message: toast } = App.useApp()

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await rbacApi.users({ page, page_size: pageSize, keyword })
      setRows(data.items)
      setTotal(data.total)
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [page, pageSize, keyword])

  useEffect(() => { void load() }, [load])

  const loadOptions = useCallback(async () => {
    try {
      const [empData, roleData] = await Promise.all([rbacApi.employees(), rbacApi.roles()])
      setEmployees(empData.items)
      setRoleOptions(roleData
        .filter((r) => !r.is_super && r.status === 'active')
        .map((r) => ({ value: r.id, label: r.name })))
      setRoleTokens(Object.fromEntries(roleData.filter(r => !r.is_super && r.status === 'active').map(r => [r.id, r.configuration_token])))
      return true
    } catch {
      setEmployees([])
      setRoleOptions([])
      setRoleTokens({})
      toast.error('员工或角色名单未读完整，请重试。')
      return false
    }
  }, [toast])

  const openCreate = async () => {
    if (!await loadOptions()) return
    form.resetFields()
    setCreateOpen(true)
  }

  const submitCreate = async () => {
    try {
      const values = await form.validateFields()
      if (!isCurrentPage()) return
      const res = await rbacApi.createUser({
        username: values.username,
        password: values.password,
        display_name: values.display_name || undefined,
        employee_id: values.employee_id ?? null,
        role_ids: values.role_ids || [],
        expected_role_tokens: Object.fromEntries((values.role_ids || []).map((id: number) => [id, roleTokens[id]])),
      })
      toast.success(res.message)
      setCreateOpen(false)
      await load()
    } catch (e) {
      if (e instanceof Error) toast.error(e.message)
      if (e instanceof ApiError && e.code === 'PASSWORD_COMPANY_RULE') refresh()
    }
  }

  const submitMatch = async () => {
    try {
      const values = await matchForm.validateFields()
      if (!isCurrentPage()) return
      const ids: number[] = values.role_ids || []
      const res = await rbacApi.matchEmployees(values.password, ids, Object.fromEntries(ids.map(id => [id, roleTokens[id]])))
      toast.success(res.message)
      setMatchOpen(false)
      await load()
    } catch (e) {
      if (e instanceof Error) toast.error(e.message)
      if (e instanceof ApiError && e.code === 'PASSWORD_COMPANY_RULE') refresh()
    }
  }

  const openEdit = async (u: UserItem) => {
    if (!await loadOptions()) return
    let fresh: UserItem
    try {
      const result = await rbacApi.users({ user_id: u.id })
      if (result.total !== 1 || result.items.length !== 1 || !result.items[0]?.configuration_token) throw new Error('账号资料未读完整，请重试。')
      fresh = result.items[0]
    } catch (e) { toast.error(e instanceof Error ? e.message : '账号资料未读完整，请重试。'); return }
    editForm.resetFields()
    editForm.setFieldsValue({
      display_name: fresh.display_name,
      employee_id: fresh.employee_id,
      role_ids: fresh.roles.map((r) => r.id),
    })
    setEditing(fresh)
  }

  const submitEdit = async () => {
    if (!editing) return
    try {
      const values = await editForm.validateFields()
      if (!isCurrentPage()) return
      const body: Record<string, unknown> = {
        expected_configuration_token: editing.configuration_token,
        display_name: values.display_name,
        employee_id: values.employee_id ?? null,
        clear_employee: values.employee_id == null,
      }
      const ids: number[] = values.role_ids || []
      if (JSON.stringify([...ids].sort((a,b) => a-b)) !== JSON.stringify(editing.roles.map(r => r.id).sort((a,b) => a-b))) {
        body.role_ids = ids
        body.expected_role_tokens = Object.fromEntries(ids.map(id => [id, roleTokens[id]]))
      }
      if (values.reset_password) body.reset_password = values.reset_password
      const res = await rbacApi.updateUser(editing.id, body)
      toast.success(res.message)
      setEditing(null)
      await load()
    } catch (e) {
      if (e instanceof Error) toast.error(e.message)
      if (e instanceof ApiError && e.code === 'PASSWORD_COMPANY_RULE') refresh()
    }
  }

  const toggleStatus = async (u: UserItem) => {
    try {
      const res = await rbacApi.updateUser(u.id, {
        expected_configuration_token: u.configuration_token,
        status: u.status === 'active' ? 'disabled' : 'active',
      })
      toast.success(res.message)
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '操作失败')
    }
  }

  const columns: ColumnsType<UserItem> = [
    {
      title: '账号', dataIndex: 'username', width: 160, fixed: 'left',
      render: (v: string, u) => (
        <Space direction="vertical" size={0}>
          <Text strong>{v}</Text>
          <Text type="secondary" style={{ fontSize: 12 }}>{u.display_name ?? '—'}</Text>
        </Space>
      ),
    },
    {
      title: '关联员工', key: 'employee', width: 180,
      render: (_, u) =>
        u.employee_id ? (
          <Tag color="blue">{u.employee_no} {u.employee_name}</Tag>
        ) : (
          <Tag color="warning">未关联</Tag>
        ),
    },
    {
      title: '角色', dataIndex: 'roles',
      render: (roles: UserItem['roles']) =>
        roles.length
          ? roles.map((r) => (
            <Tag key={r.id} color={r.is_super ? 'purple' : 'default'}>{r.name}</Tag>
          ))
          : <Text type="secondary">无角色</Text>,
    },
    {
      title: '状态', dataIndex: 'status', width: 90,
      render: (v: string) =>
        v === 'active' ? <Tag color="green">启用</Tag> : <Tag color="red">停用</Tag>,
    },
    {
      title: '最近登录', dataIndex: 'last_login_at', width: 150,
      render: (v: string | null) => (v ? new Date(v).toLocaleString('zh-CN') : '从未登录'),
    },
    {
      title: '操作', key: 'act', width: 210, fixed: 'right',
      render: (_, u) => (
        <Space size={4}>
          <RoleButton size="small" icon={<UserOutlined />} onClick={() => void openEdit(u)}>编辑</RoleButton>
          <RoleButton
            size="small" danger={u.status === 'active'}
            icon={u.status === 'active' ? <StopOutlined /> : <PlayCircleOutlined />}
            onClick={() => void toggleStatus(u)}
          >
            {u.status === 'active' ? '停用' : '启用'}
          </RoleButton>
        </Space>
      ),
    },
  ]

  if (loading && rows.length === 0) return <LoadingSkeleton />
  if (error) return <ErrorState error={error} onRetry={load} />

  return (
    <>
      <Space wrap style={{ marginBottom: 16 }}>
        <RoleButton type="primary" icon={<UserAddOutlined />} onClick={() => void openCreate()}>
          新建账号
        </RoleButton>
        <RoleButton
          icon={<KeyOutlined />}
          onClick={async () => { if (!await loadOptions()) return; matchForm.resetFields(); setMatchOpen(true) }}
        >
          为无账号员工批量生成账号
        </RoleButton>
        <Input.Search
          allowClear placeholder="搜索用户名"
          style={{ width: 220 }}
          onSearch={(v) => { setKeyword(v); setPage(1) }}
        />
      </Space>
      <Table
        rowKey="id"
        columns={columns}
        dataSource={rows}
        loading={loading}
        scroll={{ x: 900 }}
        pagination={{
          current: page, pageSize, total,
          showSizeChanger: true, showTotal: (t) => `共 ${t} 个账号`,
          onChange: (p, ps) => { setPage(p); setPageSize(ps) },
        }}
      />

      <RoleModal
        title="新建账号"
        open={createOpen}
        onOk={() => void submitCreate()}
        onCancel={() => setCreateOpen(false)}
        okText="创建"
        destroyOnClose
      >
        <Form form={form} layout="vertical">
          <Form.Item name="username" label="用户名" rules={[{ required: true, message: '请输入用户名' }]}>
            <Input placeholder="建议用工号，如 E001" />
          </Form.Item>
          <Form.Item
            name="password" label="初始密码"
            rules={[{ required: true, message: '请输入初始密码' }, { min: 6, message: '至少 6 位' }]}
            extra={requirements + ' 首次登录时将强制修改密码。'}
          >
            <Input.Password />
          </Form.Item>
          <Form.Item name="display_name" label="显示名">
            <Input placeholder="默认取关联员工的姓名" />
          </Form.Item>
          <Form.Item
            name="employee_id" label="关联员工"
            extra="关联员工并授予“员工中心”权限后，该账号可查看本人员工资料。"
          >
            <Select
              allowClear showSearch optionFilterProp="label"
              placeholder="选择花名册中的员工"
              options={employees.map((e) => ({ value: e.id, label: `${e.employee_no} ${e.name}` }))}
            />
          </Form.Item>
          <Form.Item name="role_ids" label="分配角色">
            <Select
              mode="multiple" allowClear placeholder="选择角色"
              options={roleOptions}
            />
          </Form.Item>
        </Form>
      </RoleModal>

      <RoleModal
        title={`编辑账号：${editing?.username ?? ''}`}
        open={!!editing}
        onOk={() => void submitEdit()}
        onCancel={() => setEditing(null)}
        okText="保存"
        destroyOnClose
      >
        <Form form={editForm} layout="vertical">
          <Form.Item name="display_name" label="显示名">
            <Input />
          </Form.Item>
          <Form.Item name="employee_id" label="关联员工">
            <Select
              allowClear showSearch optionFilterProp="label"
              options={employees.map((e) => ({ value: e.id, label: `${e.employee_no} ${e.name}` }))}
            />
          </Form.Item>
          <Form.Item name="role_ids" label="分配角色">
            <Select mode="multiple" allowClear options={roleOptions} />
          </Form.Item>
          <Form.Item
            name="reset_password"
            label="重置密码（留空则不改）"
            extra={requirements + ' 重置后首次登录强制改密，该账号会被强制下线。'}
          >
            <Input.Password placeholder="留空表示不修改密码" />
          </Form.Item>
        </Form>
      </RoleModal>

      <RoleModal
        title="为无账号员工批量生成账号"
        open={matchOpen}
        onOk={() => void submitMatch()}
        onCancel={() => setMatchOpen(false)}
        okText="生成"
        destroyOnClose
      >
        <Alert
          type="info" showIcon style={{ marginBottom: 16 }}
          message="用户名 = 工号，显示名 = 姓名，首次登录强制改密"
          description="已有账号或已关联登录账号的员工会自动跳过，可重复执行。"
        />
        <Form form={matchForm} layout="vertical">
          <Form.Item name="role_ids" label="为新账号分配角色" extra="只影响本次新建账号；不选角色时，账号没有业务操作权限。已有账号保持原样。">
            <Select mode="multiple" options={roleOptions} placeholder="选择这些员工适用的角色" />
          </Form.Item>
          <Form.Item
            name="password" label="统一初始密码"
            extra={requirements}
            rules={[{ required: true, message: '请输入初始密码' }, { min: 6, message: '至少 6 位' }]}
          >
            <Input.Password />
          </Form.Item>
        </Form>
      </RoleModal>
    </>
  )
}

/* ---------------- 页面入口 ---------------- */

export default function RbacPage({ user }: { user?: CurrentUser | null }) {
  return <RoleAccessProvider user={user} permission="system:rbac" read="system:rbac"><RbacContent /></RoleAccessProvider>
}

function RbacContent() {
  const [perms, setPerms] = useState<PermissionItem[]>([])
  const [error, setError] = useState<unknown>(null)

  const load = useCallback(async () => {
    try {
      setPerms(await rbacApi.permissions())
    } catch (e) {
      setError(e)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  if (error) {
    return (
      <div style={{ padding: 24 }}>
        <PageHeader title="角色权限" />
        <ErrorState error={error} onRetry={load} />
      </div>
    )
  }

  return (
    <div style={{ padding: 24 }}>
      <PageHeader
        title="角色权限"
        description="先配置角色的功能和员工范围，再为新账号分配角色。多个角色的权限合并，停用角色不生效；修改后相关账号需重新登录。"
        extra={<RoleButton permission="system:rbac" icon={<ReloadOutlined />} onClick={load}>刷新</RoleButton>}
      />
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="权限按每项功能单独设置，勾选哪项才可使用哪项"
        description="例如仅授予“查看考勤”时，账号不能维护班次或排班；系统也会检查实际操作权限。“员工中心”需单独授权。可查看的员工范围在数据权限列设置。"
      />
      <Card>
        <Tabs
          defaultActiveKey="roles"
          items={[
            { key: 'roles', label: '角色与权限', children: <RolesTab perms={perms} /> },
            { key: 'users', label: '用户账号', children: <UsersTab /> },
            { key: 'password-policy', label: '密码规则', children: <PasswordPolicyTab /> },
          ]}
        />
      </Card>
    </div>
  )
}
