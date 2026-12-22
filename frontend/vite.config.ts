import { readFileSync } from 'node:fs'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// package.json의 버전을 빌드 시점에 주입: 버전 변경 시 헤더에 자동 반영
const { version } = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf-8'))

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  define: {
    __APP_VERSION__: JSON.stringify(version),
  },
  server: {
    allowedHosts: ['ryushin0-macbookpro.tail82a564.ts.net', 'localhost'],
    // 개발 서버에서도 API와 WebSocket이 백엔드(8000)로 가도록 프록시한다
    // (운영은 Caddy가 API 키를 주입하므로, 개발 시에는 PIXELCORP_API_KEY 환경변수로 같은 헤더를 붙인다)
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        headers: process.env.PIXELCORP_API_KEY ? { 'X-API-Key': process.env.PIXELCORP_API_KEY } : {},
      },
      '/ws': { target: 'ws://localhost:8000', ws: true },
    },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('node_modules')) {
            return 'vendor'
          }
        },
      },
    },
  },
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    exclude: ['**/node_modules/**', '**/e2e/**'],
  },
})
