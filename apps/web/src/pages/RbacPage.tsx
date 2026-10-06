/**
 * 角色权限管理页（system:rbac 权限）。
 *
 * 解决用户指出的权限缺口：入口与权限模型不一致。
 * - 权限目录：员工中心 portal:access 等全部权限码
 * - 角色-授权矩阵：勾选保存即覆盖式更新，重登生效
 */
import { useCallback, useEffect, useState } from 'react'
import {
  Alert, App, Button, Card, Checkbox, Space, Table, Tag, Typography,
} from 'antd'
import { ReloadOutlined, SaveOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { api } from '../api/client'
import { ErrorState, LoadingSkeleton, PageHeader } from '../components/States'

const { Text } = Typography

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
  is_super: boolean
  status: string
  permission_codes: string[]
}

export const rbacApi = {
  permissions: () => api.get<PermissionItem[]>('/v1/rbac/permissions'),
  roles: () => api.get<RoleItem[]>('/v1/rbac/roles'),
  grant: (roleId: number, codes: string[]) =>
    api.post<{ message: string }>(`/v1/rbac/roles/${roleId}/permissions`, {
      permission_codes: codes,
    }),
}

/** 当前登录用户是否可见该页（由 AppShell 菜单控制，此处兜底提示）。 */
export default function RbacPage() {
  const [perms, setPerms] = useState<PermissionItem[]>([])
  const [roles, setRoles] = useState<RoleItem[]>([])
  const [drafts, setDrafts] = useState<Record<number, string[]>>({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [busyRoleId, setBusyRoleId] = useState<number | null>(null)
  const { message: toast } = App.useApp()

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [p, r] = await Promise.all([rbacApi.permissions(), rbacApi.roles()])
      setPerms(p)
      setRoles(r)
      const d: Record<number, string[]> = {}
      for (const role of r) d[role.id] = [...role.permission_codes]
      setDrafts(d)
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const toggle = (roleId: number, code: string) => {
    setDrafts((prev) => {
      const cur = prev[roleId] ?? []
      const next = cur.includes(code)
        ? cur.filter((c) => c !== code)
        : [...cur, code]
      return { ...prev, [roleId]: next }
    })
  }

  const save = async (role: RoleItem) => {
    setBusyRoleId(role.id)
    try {
      const res = await rbacApi.grant(role.id, drafts[role.id] ?? [])
      toast.success(res.message)
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '保存失败')
    } finally {
      setBusyRoleId(null)
    }
  }

  const columns: ColumnsType<RoleItem> = [
    { title: '角色', dataIndex: 'name', width: 140,
      render: (v: string, r) => (
        <Space direction="vertical" size={0}>
          <Text strong>{v}</Text>
          <Text type="secondary" style={{ fontSize: 12 }}>{r.code}</Text>
        </Space>
      ) },
    {
      title: '权限', dataIndex: 'permission_codes',
      render: (_, r) =>
        r.is_super ? (
          <Tag color="purple">拥有一切权限（不可配置）</Tag>
        ) : (
          <Space direction="vertical" size={8} style={{ width: '100%' }}>
            {Array.from(
              new Set(perms.map((p) => p.group)),
            ).map((group) => (
              <div key={group}>
                <Text type="secondary" style={{ fontSize: 12 }}>{group}：</Text>
                <Space size={[8, 4]} wrap style={{ marginTop: 4 }}>
                  {perms.filter((p) => p.group === group).map((p) => (
                    <Checkbox
                      key={p.code}
                      checked={(drafts[r.id] ?? []).includes(p.code)}
                      onChange={() => toggle(r.id, p.code)}
                    >
                      <Text style={{ fontSize: 13 }}>{p.name}</Text>
                      <Text type="secondary" style={{ fontSize: 11 }}> {p.code}</Text>
                    </Checkbox>
                  ))}
                </Space>
              </div>
            ))}
          </Space>
        ),
    },
    {
      title: '操作', width: 110,
      render: (_, r) =>
        r.is_super ? null : (
          <Button
            type="primary"
            size="small"
            icon={<SaveOutlined />}
            loading={busyRoleId === r.id}
            onClick={() => void save(r)}
          >
            保存
          </Button>
        ),
    },
  ]

  if (loading) return <div style={{ padding: 24 }}><PageHeader title="角色权限" /><LoadingSkeleton /></div>
  if (error) return <div style={{ padding: 24 }}><PageHeader title="角色权限" /><ErrorState error={error} onRetry={load} /></div>

  return (
    <div style={{ padding: 24 }}>
      <PageHeader
        title="角色权限"
        description="给角色分配功能权限。权限决定菜单入口与 API 访问；保存后用户重新登录生效。"
        extra={<Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>}
      />
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="员工中心入口由 portal:access 控制"
        description="纯后台账号不勾选「员工中心访问」即看不到员工中心菜单，调员工端 API 也会被拒绝；纯员工账号只勾选该权限，则只能看到员工中心。"
      />
      <Table
        rowKey="id"
        columns={columns}
        dataSource={roles.filter((r) => !r.is_super)}
        pagination={false}
        locale={{ emptyText: '暂无可配置角色' }}
      />
      {roles.filter((r) => r.is_super).length > 0 && (
        <Card size="small" style={{ marginTop: 16 }}>
          <Text type="secondary">
            超级管理员角色（{roles.filter((r) => r.is_super).map((r) => r.name).join('、')}）
            拥有一切权限，无需配置。
          </Text>
        </Card>
      )}
    </div>
  )
}
