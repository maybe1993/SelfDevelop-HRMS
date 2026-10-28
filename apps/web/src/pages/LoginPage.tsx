/**
 * 登录页。
 * 易用性要点（规范 §3.2、§7）：
 * - 字段级错误回填到输入框，不用通用弹窗
 * - 错误文案说清"怎么办"
 * - 登录按钮加载态防重复提交
 */
import { useState } from 'react'
import { Alert, Button, Card, Form, Input, Space, Typography, App } from 'antd'
import { UserOutlined, LockOutlined, SafetyCertificateOutlined } from '@ant-design/icons'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { ApiError, authApi, type CurrentUser } from '../api/client'

const { Title, Text } = Typography

export default function LoginPage({ onSuccess }: { onSuccess: (u: CurrentUser) => void }) {
  const [form] = Form.useForm()
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [lockHint, setLockHint] = useState<string | null>(null)
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const { message } = App.useApp()

  const onFinish = async (values: { username: string; password: string }) => {
    setLoading(true)
    setError(null)
    setLockHint(null)
    try {
      const result = await authApi.login(values.username, values.password)
      // 首次登录强制改密：直接引导到改密页，而不是让用户登录后到处找
      if (result.must_change_password) {
        message.warning('首次登录，请先修改初始密码')
        onSuccess({
          user_id: result.user.id,
          username: result.user.username,
          employee_id: result.user.employee_id,
          must_change_password: true,
          permissions: [],
          roles: [],
        })
        navigate('/change-password', { replace: true })
        return
      }
      const user = await authApi.me()
      onSuccess(user)
      message.success('登录成功')
      const redirect = params.get('redirect')
      navigate(redirect && redirect !== '/login' ? redirect : '/', { replace: true })
    } catch (e) {
      if (e instanceof ApiError) {
        setError(e.message)
        if (e.code === 'ACCOUNT_LOCKED') {
          setLockHint('账号已被临时锁定以防止暴力破解，请稍后再试，或联系管理员解锁。')
        }
        // 字段级错误回填
        const fields = Object.entries(e.fieldErrors)
        if (fields.length > 0) {
          form.setFields(
            fields.map(([name, errors]) => ({ name, errors: [errors] })),
          )
        }
      } else {
        setError('无法连接到服务器，请检查网络后重试')
      }
    } finally {
      setLoading(false)
    }
  }

  return (
    <div
      style={{
        minHeight: '100vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        background: 'linear-gradient(135deg, #f0f5ff 0%, #e6f4ff 100%)',
        padding: 16,
      }}
    >
      <Card style={{ width: '100%', maxWidth: 400 }} data-testid="login-card">
        <Space direction="vertical" size={4} style={{ width: '100%', textAlign: 'center' }}>
          <SafetyCertificateOutlined style={{ fontSize: 36, color: '#1677ff' }} />
          <Title level={3} style={{ margin: 0 }}>
            人事管理系统
          </Title>
          <Text type="secondary">请使用公司账号登录</Text>
        </Space>

        {error && (
          <Alert
            type={lockHint ? 'warning' : 'error'}
            showIcon
            message={error}
            description={lockHint}
            style={{ margin: '16px 0' }}
            data-testid="login-error"
          />
        )}

        <Form
          form={form}
          layout="vertical"
          onFinish={onFinish}
          requiredMark="optional"
          style={{ marginTop: 16 }}
          data-testid="login-form"
        >
          <Form.Item
            label="用户名"
            name="username"
            rules={[{ required: true, message: '请输入用户名' }]}
          >
            <Input
              prefix={<UserOutlined />}
              placeholder="请输入用户名"
              autoComplete="username"
              size="large"
              data-testid="login-username"
            />
          </Form.Item>

          <Form.Item
            label="密码"
            name="password"
            rules={[{ required: true, message: '请输入密码' }]}
          >
            <Input.Password
              prefix={<LockOutlined />}
              placeholder="请输入密码"
              autoComplete="current-password"
              size="large"
              data-testid="login-password"
              onPressEnter={() => form.submit()}
            />
          </Form.Item>

          <Form.Item style={{ marginBottom: 12 }}>
            <Button
              type="primary"
              htmlType="submit"
              block
              size="large"
              loading={loading}
              data-testid="login-submit"
            >
              登录
            </Button>
          </Form.Item>
        </Form>

        <Text type="secondary" style={{ fontSize: 12, display: 'block', textAlign: 'center' }}>
          登录遇到问题？请联系系统管理员
        </Text>
      </Card>
    </div>
  )
}
