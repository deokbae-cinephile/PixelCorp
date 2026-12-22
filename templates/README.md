# NGMG-web
![대시보드](docs/images/admin-dashboard.jpg)
낚시 일정·기록·도감·통계 등을 관리하는 웹 앱

## 목차
- [주요 기능](#주요-기능)
- [기술 스택](#기술-스택)
- [프로젝트 구조](#프로젝트-구조)
- [개발 환경 설정](#개발-환경-설정)
- [관련 문서](#관련-문서)

## 주요 기능
- **인증 및 권한 관리**: OAuth 2.0 및 JWT 기반 사용자 세션 처리
- **대시보드 및 데이터 시각화**: 실시간 지표 조회 및 필터링
- **반응형 UI**: 모바일, 태블릿, 데스크톱 환경 지원

## 기술 스택
- **프레임워크:** React 19, Vite
- **스타일:** Tailwind CSS 4
- **데이터:** Supabase (PostgREST)
- **테스트:** Vitest, Playwright
- **배포:** GitHub Actions

## 프로젝트 구조
```
src/
├─ app/        앱 진입, 첫 화면 로고, 전역 스타일
├─ pages/      FSD 페이지: login, map, place, schedule, stats, dex, gear, settings
├─ widgets/    화면 단위로 조합하는 코드
├─ features/   한 기능의 폼: place-form, record-form, event-form, gear-form
├─ entities/   도메인 모델
└─ shared/     api, lib, ui, config

e2e/           Playwright 시험, 가짜 서버, 데모
public/        정적 파일, 서비스 워커
scripts/       빌드 보조
supabase/      DB 마이그레이션, Edge Function
```

## 개발 환경 설정
```bash
# pnpm이 설치되어 있어야 합니다
# Node.js: 24

# 의존성 설치
pnpm install

# 개발 서버 실행
pnpm dev

# 프로젝트 빌드
pnpm build
```

## 관련 문서
- [로드맵 및 WBS (ROADMAP.md)](./docs/ROADMAP.md)
- [개발 가이드 (DEVELOPMENT.md)](./docs/DEVELOPMENT.md)
- [배포 가이드 (DEPLOYMENT.md)](./docs/DEPLOYMENT.md)