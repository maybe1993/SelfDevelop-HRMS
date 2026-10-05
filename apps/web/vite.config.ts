/// <reference types="node" />
import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

// 前端构建在服务器容器内执行（项目要求：不在本地部署服务）
// 本地仅用于类型检查/静态分析
export default defineConfig({
  plugins: [react()],
  server: {
    host: '0.0.0.0',
    port: 5173,
    // 开发时把 API 代理到后端，避免跨域配置
    proxy: {
      '/api': {
        target: process.env.VITE_API_TARGET || 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    // 生产禁用 sourcemap，避免暴露源码
    sourcemap: false,
    outDir: 'dist',
    // 路由级懒加载下仍关注总体积，超过阈值给出警告
    chunkSizeWarningLimit: 900,
    rollupOptions: {
      output: {
        manualChunks: {
          react: ['react', 'react-dom', 'react-router-dom'],
          antd: ['antd', '@ant-design/icons'],
        },
      },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    // 排除 e2e，避免 Playwright spec 被 vitest 误收集
    exclude: ['e2e/**', 'node_modules/**'],
  },
})
