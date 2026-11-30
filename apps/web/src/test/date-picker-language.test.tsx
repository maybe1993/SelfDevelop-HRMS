import { cleanup, render, screen } from '@testing-library/react'
import { ConfigProvider, DatePicker } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import dayjs from 'dayjs'
import { afterEach, expect, it } from 'vitest'
import '../utils/date-locale'

afterEach(cleanup)
it('月份选择面板使用中文月份', () => {
  render(<ConfigProvider locale={zhCN}><DatePicker picker="month" open value={dayjs('2026-11-01')} /></ConfigProvider>)
  expect(screen.getByTitle('2026-11')).toHaveTextContent('11月')
  expect(screen.queryByText('Nov')).not.toBeInTheDocument()
})
