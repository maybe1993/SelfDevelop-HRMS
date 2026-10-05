import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

// 测试配置独立于构建配置，避免 vitest 内置 vite 与顶层 vite 的类型冲突
export default defineConfig({
  plugins: [react()],
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    // 排除 e2e，避免 Playwright spec 被 vitest 误收集
    exclude: ['e2e/**', 'node_modules/**'],
  },
})
