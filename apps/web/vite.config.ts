/// <reference types="node" />
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// 前端构建在服务器容器内执行（项目要求：不在本地部署服务）
// 本地仅用于类型检查/静态分析。
//
// 注意：测试配置独立在 vitest.config.ts。
// vitest 2.x 自带一份 vite 类型，混用会导致两套 Vite 类型树冲突。
export default defineConfig({
  plugins: [react()],
  server: {
    host: '0.0.0.0',
    port: 5173,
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
})
