/**
 * 修改密码页。首次登录会被强制引导到这里。
 * 改密后后端会失效所有会话，需要重新登录。
 */
import { useState } from 'react'
import { Alert, Button, Card, Form, Input, Space, Typography, App } from 'antd'
import { LockOutlined } from '@ant-design/icons'
import { useNavigate } from 'react-router-dom'
import { ApiError, authApi } from '../api/client'
import { PageHeader } from '../components/States'
import { usePasswordRequirements, passwordRequirementsText } from '../utils/password-requirements'

const { Text } = Typography

export default function ChangePasswordPage({ onSuccess, required = false }: { onSuccess: () => void; required?: boolean }) {
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState(false)
  const [form] = Form.useForm()
  const navigate = useNavigate()
  const { message } = App.useApp()
  const { policy, refresh } = usePasswordRequirements(!done)

  const submit = async (values: { old_password: string; new_password: string; confirm: string }) => {
    setSaving(true)
    setError(null)
    try {
      await authApi.changePassword(values.old_password, values.new_password)
      setDone(true)
      message.success('密码修改成功，请重新登录')
      onSuccess()
      navigate('/login', { replace: true })
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '修改失败，请稍后重试')
      if (e instanceof ApiError && e.code === 'PASSWORD_COMPANY_RULE') refresh()
    } finally {
      setSaving(false)
    }
  }

  return (
    <div style={{ maxWidth: 480, margin: '40px auto' }}>
      <Card>
        <PageHeader title="修改密码" description="修改成功后，所有设备都需要重新登录" />
        {done ? (
          <Alert type="success" showIcon message="密码已修改，正在跳转登录页…" />
        ) : (
          <>
            {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 16 }} />}
            <Form form={form} layout="vertical" onFinish={submit} requiredMark="optional">
              <Form.Item
                label="原密码" name="old_password"
                rules={[{ required: true, message: '请输入原密码' }]}
              >
                <Input.Password prefix={<LockOutlined />} autoComplete="current-password" />
              </Form.Item>
              <Form.Item
                label="新密码" name="new_password"
                rules={[
                  { required: true, message: '请输入新密码' },
                  { min: 8, message: '新密码至少 8 位' },
                ]}
                extra={passwordRequirementsText(policy, 8)}
              >
                <Input.Password prefix={<LockOutlined />} autoComplete="new-password" data-testid="new-password" />
              </Form.Item>
              <Form.Item
                label="确认新密码" name="confirm"
                dependencies={['new_password']}
                rules={[
                  { required: true, message: '请再次输入新密码' },
                  ({ getFieldValue }) => ({
                    validator: (_, value) =>
                      !value || getFieldValue('new_password') === value
                        ? Promise.resolve()
                        : Promise.reject(new Error('两次输入的密码不一致')),
                  }),
                ]}
              >
                <Input.Password prefix={<LockOutlined />} autoComplete="new-password" />
              </Form.Item>
              <Form.Item>
                <Space>
                  <Button type="primary" htmlType="submit" loading={saving} data-testid="submit-password">
                    确认修改
                  </Button>
                  {required ? <Button onClick={async () => {
                    try { await authApi.logout(); onSuccess(); navigate('/login', { replace: true }) }
                    catch (e) { setError(e instanceof Error ? e.message : '退出失败，请稍后重试') }
                  }}>退出登录</Button> : <Button onClick={() => navigate('/')}>返回工作台</Button>}
                </Space>
              </Form.Item>
            </Form>
            <Text type="secondary" style={{ fontSize: 12 }}>
              出于安全考虑，修改密码后所有登录会话都会失效。
            </Text>
          </>
        )}
      </Card>
    </div>
  )
}
