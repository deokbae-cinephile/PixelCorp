# PixelCorp 프론트엔드

이슈 대시보드(5단계 칸반 보드). React 19 + TypeScript + Vite + Tailwind. 전체 구조는 [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md), 화면 규칙은 루트 `AGENTS.md` 8장을 보세요.

```bash
npm install
npm run dev            # 개발 서버 (/api, /ws는 localhost:8000으로 프록시, API 키는 PIXELCORP_API_KEY 환경변수)
npm run lint           # oxlint
npm test -- --run      # Vitest (+ axe 접근성)
npm run build          # tsc -b && vite build
npm run test:e2e       # Playwright
npm run generate-types # 백엔드 OpenAPI → src/types/api.d.ts
```

린트 설정은 `.oxlintrc.json`, 화면 사용법은 [docs/USER-GUIDE.md](../docs/USER-GUIDE.md)에 있습니다.
