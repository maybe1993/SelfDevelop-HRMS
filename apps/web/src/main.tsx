import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { App as AntApp, ConfigProvider, theme } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import App from './App'
import './index.css'
import './utils/date-locale'

// 中文界面（IDEA.md：默认简体中文）
// locale 与主题统一在此配置，避免各页面重复设置
const container = document.getElementById('root')
if (!container) throw new Error('缺少 #root 挂载点')

createRoot(container).render(
  <StrictMode>
    <ConfigProvider
      locale={zhCN}
      theme={{
        algorithm: theme.defaultAlgorithm,
        token: {
          colorPrimary: '#1677ff',
          borderRadius: 6,
          // 提升可读性：默认字号与行高
          fontSize: 14,
        },
        components: {
          Table: {
            // 表格内边距放宽，长时间阅读更舒适
            cellPaddingBlock: 12,
          },
          Menu: {
            itemHeight: 40,
          },
        },
      }}
    >
      {/* AntApp 提供 message/notification/Modal 的 context 上下文 */}
      <AntApp>
        <BrowserRouter>
          <App />
        </BrowserRouter>
      </AntApp>
    </ConfigProvider>
  </StrictMode>,
)
