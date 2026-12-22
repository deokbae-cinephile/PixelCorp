# DEVELOPMENT.md (Next.js App Router)

> 로컬 개발 환경 세팅, 협업 규칙, 테스트 실행 정책 및 트러블슈팅 가이드입니다.

## 1. 로컬 개발 환경 세팅
### 사전 요구사항
- Node.js 20.x 이상 (LTS 권장)
- pnpm 9.x 이상

### 초기 설치 및 실행
```bash
pnpm install
cp .env.example .env.local
pnpm dev
```

## 2. Git 브랜치 및 커밋 컨벤션
### 브랜치 전략
- `main`: 프로덕션 배포 브랜치 (직접 Push 금지)
- `develop`: 개발 통합 브랜치 (필요 시 운영)
- `feat/<이슈번호>-<기능명>`: 신규 기능 개발
- `fix/<이슈번호>-<버그명>`: 버그 수정
- `chore/<작업명>`: 설정, 빌드, 문서 수정

### 커밋 메시지 (Conventional Commits)
- `feat:` 새로운 기능 추가
- `fix:` 버그 수정
- `refactor:` 기능 변경 없는 코드 구조 개선
- `test:` 테스트 코드 추가 및 수정
- `docs:` 문서 수정
- `chore:` 패키지 매니저, CI/CD, 기타 설정 변경

## 3. 테스트 환경 및 실행 정책
### 단위 및 통합 테스트 (Vitest)
- 유틸리티 함수, 커스텀 훅, 순수 비즈니스 로직을 검증합니다.
- 실행: `pnpm test`

### E2E 테스트 (Playwright)
- **대상 브라우저 운영 정책:**
  - **로컬 개발 및 PR 검증(CI):** 빠른 피드백 루프를 위해 **Chromium**만 기본 실행합니다.
  - **배포 전 검증(Staging / Nightly):** 크로스 브라우징 호환성 확보를 위해 **Chromium, Firefox, WebKit** 3종 브라우저를 모두 실행합니다.
- **최초 브라우저 설치:**
  ```bash
  # 로컬 및 CI 기본용 (Chromium만 설치)
  pnpm exec playwright install --with-deps chromium

  # 크로스 브라우징 전체 테스트 필요 시
  pnpm exec playwright install --with-deps
  ```
- **실행 명령어:**
  ```bash
  pnpm test:e2e --project=chromium   # 기본 E2E 테스트 (PR 기준)
  pnpm test:e2e                      # 전체 브라우저 E2E 테스트
  pnpm exec playwright test --ui     # UI 모드로 디버깅
  ```

## 4. PR(Pull Request) 체크리스트
- [ ] `pnpm lint` 및 `pnpm typecheck` 통과 확인
- [ ] 관련 기능의 단위 테스트 또는 Playwright E2E(`chromium`) 통과 확인
- [ ] 불필요한 `'use client'` 선언이 남발되지 않았는지 확인
- [ ] Server Actions 사용 시 입력값 검증(Zod 등) 및 권한 체크 포함 확인
- [ ] UI 변경 시 전/후 스크린샷 첨부

## 5. 자주 겪는 트러블슈팅 (Next.js App Router)
### Hydration Mismatch 오류
- **원인:** 서버 렌더링 결과와 브라우저 초기 렌더링 결과가 다를 때 발생 (`new Date()`, `Math.random()`, `window` 객체 직접 참조 등).
- **해결:** 브라우저 전용 값은 `useEffect` 내부에서 상태를 업데이트하거나 `dynamic(..., { ssr: false })`로 분리합니다.

### 데이터 수정 후 화면이 갱신되지 않는 문제
- **원인:** Next.js Data Cache 또는 Full Route Cache가 이전 데이터를 유지하고 있음.
- **해결:** 데이터 변경 로직(Server Action / Route Handler) 완료 후 `revalidatePath()` 또는 `revalidateTag()`가 정확히 호출되는지 확인합니다.
