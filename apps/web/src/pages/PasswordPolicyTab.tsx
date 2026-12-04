import { useCallback, useEffect, useState } from 'react'
import { Alert, App, Form, InputNumber, Space, Switch } from 'antd'
import { ApiError, api, type PasswordPolicy } from '../api/client'
import { RoleButton } from '../components/RoleAccess'
import { ErrorState, LoadingSkeleton } from '../components/States'
import { useCurrentPage } from '../utils/use-current-page'

const policyPath = '/v1/rbac/password-policy'
type PolicyFields = Omit<PasswordPolicy, 'version'>

export default function PasswordPolicyTab() {
  const [form] = Form.useForm<PolicyFields>()
  const [policy, setPolicy] = useState<PasswordPolicy | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [loadError, setLoadError] = useState<unknown>(null)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [needsRead, setNeedsRead] = useState(false)
  const { message } = App.useApp()
  const isCurrentPage = useCurrentPage()

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    try {
      const result = await api.get<PasswordPolicy>(policyPath)
      setPolicy(result)
      setNeedsRead(false)
      setSaveError(null)
    } catch (error) {
      setLoadError(error)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])
  const save = async (values: PolicyFields) => {
    if (!policy || needsRead || !isCurrentPage()) return
    setSaving(true)
    setSaveError(null)
    try {
      const result = await api.put<PasswordPolicy>(policyPath, { ...values, expected_version: policy.version })
      setPolicy(result)
      message.success('密码规则已保存')
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : '保存密码规则失败，请重试。')
      if (error instanceof ApiError && (error.status === 409 || error.status === 0 || error.status >= 500)) {
        setNeedsRead(true)
      }
    } finally {
      setSaving(false)
    }
  }

  if (loading) return <LoadingSkeleton />
  if (loadError) return <ErrorState error={loadError} onRetry={load} />
  if (!policy) return null

  return (
    <div style={{ maxWidth: 600 }}>
      <Form<PolicyFields> key={policy.version} form={form} initialValues={policy} layout="vertical"
        disabled={saving} onFinish={save} preserve={false}>
        <Form.Item label="启用公司密码规则" name="enabled" valuePropName="checked"
          extra="启用后，规则适用于新建、批量生成、重置和修改密码。已有账号可用原密码登录。">
          <Switch aria-label="启用公司密码规则" />
        </Form.Item>
        <Form.Item label="密码最少位数" name="min_length"
          rules={[{ required: true, type: 'integer', min: 8, max: 64, message: '请输入 8 到 64 的整数' }]}>
          <InputNumber min={8} max={64} />
        </Form.Item>
        <Form.Item label="最少字符类别数" name="min_types"
          rules={[{ required: true, type: 'integer', min: 1, max: 4, message: '请输入 1 到 4 的整数' }]}
          extra="可使用数字、大写字母、小写字母、符号四类。">
          <InputNumber min={1} max={4} />
        </Form.Item>
        {saveError && <Alert type="error" showIcon message={saveError} style={{ marginBottom: 16 }} />}
        <Space>
          <RoleButton permission="system:rbac" type="primary" htmlType="submit"
            loading={saving} disabled={needsRead}>保存密码规则</RoleButton>
          <RoleButton permission="system:rbac" onClick={() => void load()}>重新读取规则</RoleButton>
        </Space>
      </Form>
    </div>
  )
}
