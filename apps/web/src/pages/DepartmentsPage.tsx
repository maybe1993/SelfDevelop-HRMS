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
import { ApiError, orgApi, type Department } from '../api/client'
import {
  ErrorState, FirstRunEmpty, LoadingSkeleton, NoResultEmpty, PageHeader,
} from '../components/States'

export default function DepartmentsPage() {
  const [rows, setRows] = useState<Department[]>([])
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

  const treeData = useMemo(() => {
    const byId = new Map<number, Department>()
    rows.forEach((d) => byId.set(d.id, { ...d, children: [] as never[] }))
    const roots: unknown[] = []
    byId.forEach((node) => {
      const list = (node as { children?: unknown[] }).children ?? []
      if (node.parent_id && byId.has(node.parent_id)) {
        const parent = byId.get(node.parent_id)!
        const pl = (parent as { children?: unknown[] }).children ?? []
        pl.push(node)
        ;(parent as { children?: unknown[] }).children = pl
      } else {
        roots.push(node)
      }
    })
    return roots
  }, [rows])

  const submit = async () => {
    const values = await form.validateFields()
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
        description="部门树支持多级嵌套；系统会自动防止形成循环层级"
        extra={
          <Space>
            <Button icon={<ReloadOutlined />} onClick={() => void load()}>刷新</Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)} data-testid="add-department">
              新建部门
            </Button>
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
                treeData={treeData as never}
                defaultExpandAll
                showLine
                titleRender={(node) => {
                  const d = node as unknown as Department
                  return `${d.name}（${d.code}）`
                }}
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
                  description="先创建顶层部门，再逐级添加下级部门"
                  actionText="新建部门"
                  onAction={() => setOpen(true)}
                />
              ) : (
                <NoResultEmpty />
              ),
            }}
          />
        </>
      )}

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
            extra="留空表示创建顶层部门"
          >
            <Select
              allowClear
              placeholder="不选则为顶级部门"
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
