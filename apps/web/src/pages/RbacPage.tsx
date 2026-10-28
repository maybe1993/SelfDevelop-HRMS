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
import { useCallback, useEffect, useState } from 'react'
import {
  Alert, App, Button, Card, Checkbox, Form, Input, Modal, Select,
  Space, Table, Tabs, Tag, Tooltip, Typography,
} from 'antd'
import {
  ReloadOutlined, SaveOutlined, PlusOutlined, UserAddOutlined,
  UserOutlined, KeyOutlined, StopOutlined, PlayCircleOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { api } from '../api/client'
import { ErrorState, LoadingSkeleton, PageHeader } from '../components/States'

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
}

interface UserItem {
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
  departments: () => api.get<{ id: number; name: string }[]>('/v1/departments'),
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
    name?: string; description?: string; data_scope_type?: string; department_ids?: number[]; status?: string
  }) => api.patch<{ message: string }>(`/v1/rbac/roles/${roleId}`, body),
  users: (params: Record<string, string | number>) => {
    const qs = new URLSearchParams()
    for (const [k, v] of Object.entries(params)) qs.set(k, String(v))
    return api.get<{ total: number; items: UserItem[] }>(`/v1/rbac/users?${qs}`)
  },
  createUser: (body: {
    username: string; password: string; display_name?: string
    employee_id?: number | null; role_ids: number[]
  }) => api.post<{ id: number; message: string }>('/v1/rbac/users', body),
  updateUser: (userId: number, body: Record<string, unknown>) =>
    api.patch<{ message: string }>(`/v1/rbac/users/${userId}`, body),
  matchEmployees: (password: string) =>
    api.post<{ created: number; skipped: number; message: string }>(
      '/v1/rbac/users/match-employees', { password },
    ),
  employees: () => api.get<{ total: number; items: EmployeeOption[] }>(
    '/v1/hr/roster?page=1&page_size=200',
  ),
}

const SCOPE_LABEL: Record<string, string> = {
  company: '全公司', dept_and_children: '本部门及下级',
  dept: '仅本部门', dept_custom: '指定部门', self: '仅本人',
}

/* ---------------- Tab 1：角色与权限 ---------------- */

function RolesTab({ perms }: { perms: PermissionItem[] }) {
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
      if (scope !== role.data_scope_type ||
          (scope === 'dept_custom' && [...departments].sort().join(',') !== [...(role.department_ids ?? [])].sort().join(','))) {
        await rbacApi.updateRole(role.id, {
          data_scope_type: scope,
          ...(scope === 'dept_custom' ? { department_ids: departments } : {}),
        })
      }
      if ([...(drafts[role.id] ?? [])].sort().join(',') !== [...role.permission_codes].sort().join(',')) {
        await rbacApi.grant(role.id, drafts[role.id] ?? [])
      }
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
    }
  }

  const columns: ColumnsType<RoleItem> = [
    {
      title: '角色', dataIndex: 'name', width: 170, fixed: 'left',
      render: (v: string, r) => (
        <Space direction="vertical" size={0}>
          <Text strong>{v}</Text>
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
      title: '操作', width: 100, fixed: 'right',
      render: (_, r) =>
        r.is_super ? null : (
          <Button
            type="primary" size="small" icon={<SaveOutlined />}
            loading={busyRoleId === r.id}
            onClick={() => void save(r)}
          >
            保存
          </Button>
        ),
    },
  ]

  if (loading) return <LoadingSkeleton />
  if (error) return <ErrorState error={error} onRetry={load} />

  return (
    <>
      <div style={{ marginBottom: 16 }}>
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
          新增角色
        </Button>
      </div>
      <Table
        rowKey="id"
        columns={columns}
        dataSource={roles.filter((r) => !r.is_super)}
        pagination={false}
        scroll={{ x: 900 }}
        locale={{ emptyText: '暂无可配置角色，点击「新增角色」创建' }}
      />
      <Modal
        title="新增角色"
        open={createOpen}
        onOk={() => void submitCreate()}
        onCancel={() => setCreateOpen(false)}
        okText="创建"
        destroyOnClose
      >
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
              mode="multiple" allowClear placeholder="选择权限（可留空稍后配置）"
              options={perms.map((p) => ({ value: p.code, label: `${p.group} / ${p.name}` }))}
            />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <Input.TextArea rows={2} placeholder="角色职责说明（可选）" />
          </Form.Item>
        </Form>
      </Modal>
    </>
  )
}

/* ---------------- Tab 2：用户账号 ---------------- */

function UsersTab() {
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
  const [employees, setEmployees] = useState<EmployeeOption[]>([])
  const [roleOptions, setRoleOptions] = useState<{ value: number; label: string }[]>([])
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
    } catch {
      // 下拉数据失败不阻塞主列表
    }
  }, [])

  const openCreate = async () => {
    await loadOptions()
    form.resetFields()
    setCreateOpen(true)
  }

  const submitCreate = async () => {
    try {
      const values = await form.validateFields()
      const res = await rbacApi.createUser({
        username: values.username,
        password: values.password,
        display_name: values.display_name || undefined,
        employee_id: values.employee_id ?? null,
        role_ids: values.role_ids || [],
      })
      toast.success(res.message)
      setCreateOpen(false)
      await load()
    } catch (e) {
      if (e instanceof Error) toast.error(e.message)
    }
  }

  const submitMatch = async () => {
    try {
      const values = await matchForm.validateFields()
      const res = await rbacApi.matchEmployees(values.password)
      toast.success(res.message)
      setMatchOpen(false)
      await load()
    } catch (e) {
      if (e instanceof Error) toast.error(e.message)
    }
  }

  const openEdit = async (u: UserItem) => {
    await loadOptions()
    editForm.setFieldsValue({
      display_name: u.display_name,
      employee_id: u.employee_id,
      role_ids: u.roles.map((r) => r.id),
    })
    setEditing(u)
  }

  const submitEdit = async () => {
    if (!editing) return
    try {
      const values = await editForm.validateFields()
      const body: Record<string, unknown> = {
        display_name: values.display_name,
        employee_id: values.employee_id ?? null,
        role_ids: values.role_ids || [],
      }
      if (values.reset_password) body.reset_password = values.reset_password
      const res = await rbacApi.updateUser(editing.id, body)
      toast.success(res.message)
      setEditing(null)
      await load()
    } catch (e) {
      if (e instanceof Error) toast.error(e.message)
    }
  }

  const toggleStatus = async (u: UserItem) => {
    try {
      const res = await rbacApi.updateUser(u.id, {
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
          <Button size="small" icon={<UserOutlined />} onClick={() => void openEdit(u)}>编辑</Button>
          <Button
            size="small" danger={u.status === 'active'}
            icon={u.status === 'active' ? <StopOutlined /> : <PlayCircleOutlined />}
            onClick={() => void toggleStatus(u)}
          >
            {u.status === 'active' ? '停用' : '启用'}
          </Button>
        </Space>
      ),
    },
  ]

  if (loading && rows.length === 0) return <LoadingSkeleton />
  if (error) return <ErrorState error={error} onRetry={load} />

  return (
    <>
      <Space wrap style={{ marginBottom: 16 }}>
        <Button type="primary" icon={<UserAddOutlined />} onClick={() => void openCreate()}>
          新建账号
        </Button>
        <Button
          icon={<KeyOutlined />}
          onClick={() => { matchForm.resetFields(); setMatchOpen(true) }}
        >
          为无账号员工批量生成账号
        </Button>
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

      <Modal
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
            extra="首次登录时将强制修改密码"
          >
            <Input.Password />
          </Form.Item>
          <Form.Item name="display_name" label="显示名">
            <Input placeholder="默认取关联员工的姓名" />
          </Form.Item>
          <Form.Item
            name="employee_id" label="关联员工"
            extra="关联后该账号可使用员工中心（需角色含 portal:access 权限）"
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
      </Modal>

      <Modal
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
            extra="重置后首次登录强制改密，该账号会被强制下线"
          >
            <Input.Password placeholder="留空表示不修改密码" />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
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
          <Form.Item
            name="password" label="统一初始密码"
            rules={[{ required: true, message: '请输入初始密码' }, { min: 6, message: '至少 6 位' }]}
          >
            <Input.Password />
          </Form.Item>
        </Form>
      </Modal>
    </>
  )
}

/* ---------------- 页面入口 ---------------- */

export default function RbacPage() {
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
        description="功能权限决定菜单入口与 API 访问；数据权限决定能看到哪些部门的数据。保存后相关用户重新登录生效。"
        extra={<Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>}
      />
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="权限按「功能码」逐项生效——勾一项只授一项"
        description="菜单显示与 API 权限一一对应：例如只勾「查看考勤」的角色不会出现班次设置、排班等维护入口，调对应后端 API 也会被拒绝。员工中心入口由 portal:access 单独控制；数据范围（本部门/全公司等）在数据权限列设置。"
      />
      <Card>
        <Tabs
          defaultActiveKey="roles"
          items={[
            { key: 'roles', label: '角色与权限', children: <RolesTab perms={perms} /> },
            { key: 'users', label: '用户账号', children: <UsersTab /> },
          ]}
        />
      </Card>
    </div>
  )
}
