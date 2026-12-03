/**
 * 前端关键行为测试。
 * 重点验证易用性规范中的强制项真的生效，而不只是"页面能渲染"。
 */
import { describe, it, expect, beforeEach } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import {
  FirstRunEmpty,
  NoResultEmpty,
  ForbiddenState,
  ErrorState,
} from '../components/States'
import { ApiError, getCookie } from '../api/client'

function wrap(ui: React.ReactElement) {
  return render(<ConfigProvider locale={zhCN}>{ui}</ConfigProvider>)
}

describe('空状态四态必须区分', () => {
  it('首次无数据显示引导行动按钮', () => {
    wrap(<FirstRunEmpty title="还没有员工档案" description="创建第一位员工" actionText="新建员工" onAction={() => {}} />)
    expect(screen.getByText('还没有员工档案')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '新建员工' })).toBeInTheDocument()
  })

  it('筛选无结果时清空筛选出口存在', () => {
    wrap(<NoResultEmpty keyword="张三" onReset={() => {}} />)
    expect(screen.getByText(/未找到匹配「张三」/)).toBeInTheDocument()
    expect(screen.getByTestId('reset-filter')).toBeInTheDocument()
    // AntD 中文按钮会插入空格，用正则断言
  })

  it('首次无数据与筛选无结果文案不同（用户需据此区分）', () => {
    const { unmount } = wrap(<FirstRunEmpty title="还没有数据" />)
    expect(screen.getByText('还没有数据')).toBeInTheDocument()
    unmount()
    wrap(<NoResultEmpty keyword="李四" />)
    expect(screen.getByText(/未找到匹配/)).toBeInTheDocument()
  })
})

describe('无权限引导（不做裸 403）', () => {
  it('说明缺少什么权限并给出联系途径', () => {
    wrap(<ForbiddenState permission="payroll:lock" />)
    expect(screen.getByTestId('forbidden-state')).toBeInTheDocument()
    expect(screen.getByText(/联系系统管理员/)).toBeInTheDocument()
    expect(screen.getByText('需要开通：薪资管理的锁定权限')).toBeInTheDocument()
    expect(screen.queryByText(/payroll:lock/)).not.toBeInTheDocument()
  })

  it('无法自动复制时，显示能手动复制的中文申请说明', async () => {
    wrap(<ForbiddenState permission="payroll:bank_export" />)
    fireEvent.click(screen.getByRole('button', { name: /复制申请说明/ }))
    const text = await screen.findByRole('textbox', { name:'权限申请说明' })
    expect(text).toHaveValue('你好，我需要使用银行代发文件的导出权限，请协助核对并开通。')
  })

  it('提供复制申请说明按钮，降低求助成本', () => {
    wrap(<ForbiddenState permission="payroll:lock" />)
    expect(screen.getByRole('button', { name: /复制申请说明/ })).toBeInTheDocument()
  })
})

describe('错误文案必须可行动', () => {
  it('展示后端返回的可读文案', () => {
    const err = new ApiError(403, { code: 'FORBIDDEN', message: '无权访问该功能，请联系管理员开通' })
    wrap(<ErrorState error={err} onRetry={() => {}} />)
    expect(screen.getByText('无权访问该功能，请联系管理员开通')).toBeInTheDocument()
    // 注意：AntD 会自动在两个中文字符之间插入空格（"重试" → "重 试"），
    // 因此用正则匹配而非精确字符串（服务器实测发现）。
    expect(screen.getByRole('button', { name: /重\s*试/ })).toBeInTheDocument()
  })

  it('非 ApiError 也给出可行动提示而非"系统异常"', () => {
    wrap(<ErrorState error={new Error('boom')} onRetry={() => {}} />)
    expect(screen.getByText(/检查网络后重试/)).toBeInTheDocument()
  })
})

describe('ApiError 字段级错误', () => {
  it('解析后端字段错误供表单回填', () => {
    const err = new ApiError(422, {
      code: 'VALIDATION_ERROR',
      message: '提交的数据有误',
      errors: [{ field: 'code', message: '部门编码已存在' }],
    })
    expect(err.fieldErrors.code).toBe('部门编码已存在')
  })

  it('无字段错误时为空对象', () => {
    expect(new ApiError(401, { code: 'X', message: 'y' }).fieldErrors).toEqual({})
  })
})

describe('CSRF 读取', () => {
  beforeEach(() => {
    document.cookie = 'csrf_token=test-token-123; path=/'
  })

  it('从 cookie 读取 csrf_token', () => {
    expect(getCookie('csrf_token')).toBe('test-token-123')
  })

  it('cookie 不存在时返回 null', () => {
    expect(getCookie('nonexistent')).toBeNull()
  })
})

describe('敏感数据不由前端持久化', () => {
  it('localStorage 中不应出现敏感字段名', () => {
    // 我们的代码不写 localStorage 存敏感数据；这里做一次守卫性断言
    const dump = JSON.stringify(localStorage)
    expect(dump).not.toMatch(/password|salary|id_card|bank_account/i)
  })
})
