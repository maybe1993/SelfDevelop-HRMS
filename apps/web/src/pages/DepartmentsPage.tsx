import { DepartmentLeaderDialog } from '../components/DepartmentLeaderDialog'
import { useCurrentPage } from '../utils/use-current-page'
import { RoleAccessProvider } from '../components/RoleAccess'
import { canAccess } from '../utils/role-access'
/**
 * 组织架构页：部门树 + 新建部门。
 * 建部门时若挂到自己的下级会失败，后端返回可读文案，此处直接展示。
 */
import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Button, Card, Form, Input, Modal, Select, Space, Table, Tag, Tree, App,
} from 'antd'
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import type { DataNode as TreeNode } from 'antd/es/tree'
import { ApiError, orgApi, type CurrentUser, type Department } from '../api/client'
import {
  ErrorState, FirstRunEmpty, LoadingSkeleton, NoResultEmpty, PageHeader,
} from '../components/States'

export default function DepartmentsPage({ user }: { user?: CurrentUser | null }) {
  return <RoleAccessProvider user={user} read="department:read" permission="department:create"><DepartmentsContent user={user} /></RoleAccessProvider>
}
function DepartmentsContent({ user }: { user?: CurrentUser | null }) {
  const isCurrentPage = useCurrentPage()
  // W13 反馈⑪：员工角色只有 department:read 时不得新建/维护部门。
  // 此前按钮对所有人可见，员工点了才报 403——入口与权限必须一致。
  const canAssign = canAccess(user, 'department:update')
  const [leaderDept, setLeaderDept] = useState<Department | null>(null)
  const allowedToCreate = canAccess(user, 'department:create')
  const canCreateRoot = user?.is_super === true || user?.data_scope_unrestricted === true
  const [rows, setRows] = useState<Department[]>([])
  const canCreate = allowedToCreate && (canCreateRoot || rows.length > 0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [open, setOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [form] = Form.useForm()
  const { message } = App.useApp()

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setRows(await orgApi.listDepartments())
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  // 部门树：用独立的 TreeNode 类型，不污染 Department（此前用 as never 掩盖了类型问题）
  const treeData = useMemo<TreeNode[]>(() => {
    const nodes = new Map<number, TreeNode>()
    rows.forEach((d) => nodes.set(d.id, { key: d.id, title: `${d.name}（${d.code}）`, children: [] }))

    const roots: TreeNode[] = []
    nodes.forEach((node) => {
      const dept = rows.find((r) => r.id === node.key)!
      const parent = dept.parent_id !== null ? nodes.get(dept.parent_id) : undefined
      if (parent) parent.children!.push(node)
      else roots.push(node)
    })
    return roots
  }, [rows])

  const submit = async () => {
    const values = await form.validateFields().catch(() => null)
    if (!values || !isCurrentPage() || !canCreate) return
    setSaving(true)
    try {
      await orgApi.createDepartment({
        code: values.code,
        name: values.name,
        parent_id: values.parent_id ?? null,
      })
      message.success('部门创建成功')
      setOpen(false)
      form.resetFields()
      await load()
    } catch (e) {
      // 后端返回可读文案，直接展示，不包装成"系统异常"
      if (e instanceof ApiError) {
        message.error(e.message)
        const firstField = Object.keys(e.fieldErrors)[0]
        if (firstField) form.setFields([{ name: firstField, errors: [e.fieldErrors[firstField]] }])
      } else {
        message.error('创建失败，请稍后重试')
      }
    } finally {
      setSaving(false)
    }
  }

  const columns: ColumnsType<Department> = [
    { title: '编码', dataIndex: 'code', width: 130 },
    { title: '名称', dataIndex: 'name' },
    { title: '部门负责人', render: (_, dept) => <Space wrap>
        <span>{dept.leader_name || (dept.has_leader ? '已指定' : '未指定')}</span>
        {canAssign && dept.leader_can_receive === false && <Tag color="orange">暂不能接收审批，请核对人员和账号</Tag>}
        {canAssign && dept.status === 'active' && (!dept.has_leader || dept.leader_id != null) &&
          <Button type="link" size="small" aria-label={'设置' + dept.name + '负责人'} onClick={() => setLeaderDept(dept)}>设置负责人</Button>}
      </Space> },
    { title: '层级', dataIndex: 'level', width: 90, render: (v: number) => `第 ${v} 级` },
    {
      title: '状态',
      dataIndex: 'status',
      width: 100,
      render: (v: string) =>
        v === 'active' ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>,
    },
  ]

  return (
    <Card>
      <PageHeader
        title="组织架构"
        description="可设置多级部门；下级部门不能反过来成为自己的上级。"
        extra={
          <Space>
            <Button icon={<ReloadOutlined />} onClick={() => void load()}>刷新</Button>
            {canCreate && (
              <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)} data-testid="add-department">
                新建部门
              </Button>
            )}
          </Space>
        }
      />

      {loading ? (
        <LoadingSkeleton rows={4} />
      ) : error ? (
        <ErrorState error={error} onRetry={() => void load()} />
      ) : (
        <>
          {treeData.length > 0 && (
            <Card size="small" title="部门树" style={{ marginBottom: 16 }}>
              <Tree
                treeData={treeData}
                defaultExpandAll
                showLine
              />
            </Card>
          )}

          <Table
            rowKey="id"
            columns={columns}
            dataSource={rows}
            pagination={false}
            scroll={{ y: 320 }}
            locale={{
              emptyText: rows.length === 0 ? (
                <FirstRunEmpty
                  title="还没有部门"
                  description={canCreate ? '先创建顶层部门，再逐级添加下级部门。' : allowedToCreate ? '当前管理范围内没有可选的上级部门，请联系管理员核对部门范围。' : '你的账号没有部门管理权限，请联系管理员配置。'}
                  actionText={canCreate ? '新建部门' : undefined}
                  onAction={() => setOpen(true)}
                />
              ) : (
                <NoResultEmpty />
              ),
            }}
          />
        </>
      )}

      {canAssign && leaderDept && <DepartmentLeaderDialog key={leaderDept.id} department={leaderDept}
        onClose={() => setLeaderDept(null)} onSaved={() => { setLeaderDept(null); message.success('部门负责人已保存'); void load() }} />}

      <Modal
        title="新建部门"
        open={open}
        onCancel={() => setOpen(false)}
        onOk={() => void submit()}
        okText="创建"
        cancelText="取消"
        confirmLoading={saving}
        destroyOnClose
      >
        <Form form={form} layout="vertical" preserve={false} style={{ marginTop: 16 }}>
          <Form.Item
            label="部门编码"
            name="code"
            rules={[{ required: true, message: '请输入部门编码' }]}
            extra="用于系统内部标识，创建后不建议修改"
          >
            <Input placeholder="如 D001" data-testid="dept-code" />
          </Form.Item>
          <Form.Item
            label="部门名称"
            name="name"
            rules={[{ required: true, message: '请输入部门名称' }]}
          >
            <Input placeholder="如 研发部" data-testid="dept-name" />
          </Form.Item>
          <Form.Item
            label="上级部门"
            name="parent_id"
            rules={[{ required: !canCreateRoot, message: '请选择管理范围内的上级部门' }]}
            extra={canCreateRoot ? '留空即可创建顶层部门。' : '可在你管理的部门下添加下级部门。'}
          >
            <Select
              allowClear
              placeholder={canCreateRoot ? '可留空' : '请选择上级部门'}
              options={rows.map((d) => ({
                value: d.id,
                label: `${'　'.repeat(d.level - 1)}${d.name}`,
              }))}
            />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  )
}
