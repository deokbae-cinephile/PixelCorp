# DEPLOYMENT.md (Next.js App Router)

> 환경별 배포 구성, CI/CD 파이프라인(`.github/workflows`), 환경 변수 관리 및 롤백 절차입니다.

## 1. 배포 환경 구성
| 환경 | 트리거 브랜치 | 용도 | 비고 |
| :--- | :--- | :--- | :--- |
| **Preview** | PR 오픈 / 업데이트 | 기능 리뷰 및 QA 검증 | PR별 임시 URL 생성 |
| **Staging** | `develop` 병합 (선택) | 프로덕션 배포 전 최종 통합 검증 | 전체 브라우저 E2E 테스트 수행 |
| **Production** | `main` 병합 | 실서비스 운영 환경 | 모든 CI 검증 통과 필수 |

## 2. CI/CD 파이프라인 (`.github/workflows`)
GitHub Actions를 통해 코드 품질 검증과 배포를 자동화합니다.

### PR 검증 워크플로우 (`.github/workflows/ci.yml`)
- **트리거:** `main`(또는 `develop`) 브랜치 대상 Pull Request 생성 및 커밋 푸시 시
- **실행 단계 (순차 또는 병렬):**
  1. **Install:** `pnpm install --frozen-lockfile` (의존성 캐싱 활용)
  2. **Lint & Typecheck:** `pnpm lint` 및 `pnpm typecheck` 실행
  3. **Unit Test:** `pnpm test` 실행
  4. **E2E Test (Playwright):**
     - `pnpm exec playwright install --with-deps chromium` 실행 후 빌드된 앱 대상으로 `pnpm test:e2e --project=chromium` 수행
     - 실패 시 Playwright HTML 리포트 및 트레이스(Trace) 아티팩트 업로드
  5. **Build Check:** `pnpm build`로 프로덕션 빌드 무결성 최종 검증

### 프로덕션 배포 워크플로우 (`.github/workflows/deploy.yml`)
- **트리거:** `main` 브랜치에 코드가 병합(Merge)될 때
- **실행 단계:**
  1. `ci.yml`의 모든 검증 단계 통과 확인
  2. 배포 플랫폼(Vercel / AWS / Docker 등)으로 프로덕션 빌드 및 배포 실행
  3. 배포 완료 후 헬스 체크 엔드포인트(`/api/health`) 응답 확인

### 야간 크로스 브라우징 워크플로우 (`.github/workflows/nightly-e2e.yml`, 권장)
- **트리거:** 매일 새벽 스케줄(`cron`) 또는 수동 실행(`workflow_dispatch`)
- **실행 내용:** Chromium, Firefox, WebKit 전체 브라우저 대상 Playwright E2E 테스트 실행

## 3. 환경 변수 관리 기준
- **서버 전용 변수 (절대 노출 금지):**
  - `DATABASE_URL`, `AUTH_SECRET`, `INTERNAL_API_SECRET` 등
  - 빌드 타임이 아닌 런타임 서버 환경에만 주입합니다.
- **클라이언트 노출 변수 (`NEXT_PUBLIC_` 접두사):**
  - `NEXT_PUBLIC_API_BASE_URL`, `NEXT_PUBLIC_SENTRY_DSN` 등
  - 빌드 시 번들에 인라인되므로 수정 시 재빌드가 필요합니다.

## 4. 배포 전 최종 체크리스트
- [ ] 신규 추가된 환경 변수가 배포 플랫폼(Production/Preview)에 등록되었는가?
- [ ] DB 스키마 변경이 포함된 경우 마이그레이션이 먼저 적용되었는가?
- [ ] `CHANGELOG.md`에 주요 변경 사항이 기록되었는가?

## 5. 긴급 롤백(Rollback) 절차
1. 배포 직후 치명적 오류(500 에러 급증, 핵심 결제/로그인 불가) 감지 시 즉시 롤백을 결정합니다.
2. **플랫폼 즉시 롤백 (Vercel 등):** 대시보드 Deployments 탭에서 직전 정상 배포 버전을 선택해 **Promote to Production**을 실행합니다.
3. **Git 기반 롤백:** 문제가 된 커밋을 `git revert <commit-hash>`로 되돌린 뒤 `main`에 병합하여 재배포합니다.
4. 롤백 완료 후 `RUNBOOK.md` 절차에 따라 장애 원인을 기록합니다.
