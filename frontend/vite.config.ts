import { readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import react from '@vitejs/plugin-react'
import type { Plugin } from 'vite'
import { defineConfig } from 'vitest/config'
import { appName } from './appName.ts'

// package.json의 버전을 빌드 시점에 주입: 버전 변경 시 헤더에 자동 반영
const { version } = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf-8'))

const name = appName()

// index.html의 %APP_NAME%과 manifest.json의 이름을 앱 이름으로 바꾼다
function appNamePlugin(): Plugin {
  let outDir = 'dist'
  let building = false
  const manifestWithName = (text: string) => JSON.stringify({ ...JSON.parse(text), name, short_name: name }, null, 2) + '\n'
  return {
    name: 'app-name',
    configResolved(config) {
      outDir = resolve(config.root, config.build.outDir)
      // 개발 서버를 끌 때도 closeBundle이 불리므로, 빌드일 때만 결과 파일을 고친다 (운영 dist를 덮어쓰지 않게)
      building = config.command === 'build'
    },
    configureServer(server) {
      // 개발 서버도 이름을 넣은 manifest를 준다 (public 파일은 그대로 나가므로 먼저 가로챈다)
      server.middlewares.use('/manifest.json', (_req, res) => {
        res.setHeader('Content-Type', 'application/manifest+json')
        res.end(manifestWithName(readFileSync(resolve(server.config.root, 'public', 'manifest.json'), 'utf-8')))
      })
    },
    transformIndexHtml(html) {
      // 이름이 HTML에 들어가므로 특수문자를 바꿔 넣는다. 함수로 넘겨야 이름 속 $&·$' 같은 치환 패턴이 해석되지 않는다
      const safe = name.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      return html.replaceAll('%APP_NAME%', () => safe)
    },
    closeBundle() {
      if (!building) return
      // public/manifest.json은 그대로 복사되므로 복사된 결과의 이름만 고친다
      const file = resolve(outDir, 'manifest.json')
      try {
        writeFileSync(file, manifestWithName(readFileSync(file, 'utf-8')))
      } catch {
        // 빌드 결과에 manifest가 없으면 할 일이 없다
      }
    },
  }
}

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), appNamePlugin()],
  define: {
    __APP_VERSION__: JSON.stringify(version),
    __APP_NAME__: JSON.stringify(name),
  },
  server: {
    // 이 맥과 Tailscale 주소(어느 기기의 tailnet이든 .ts.net)만 받는다
    allowedHosts: ['localhost', '.ts.net'],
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
