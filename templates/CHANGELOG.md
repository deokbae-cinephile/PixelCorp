# Changelog

이 프로젝트의 모든 주요 변경 사항은 이 파일에 기록됩니다.
형식은 [Keep a Changelog](https://keepachangelog.com/ko/1.1.0/)를 기반으로 하며, 버전 관리는 [Semantic Versioning](https://semver.org/lang/ko/)을 따릅니다.

## [Unreleased]

### Added
- 사용자 프로필 페이지 다크 모드 토글 UI 추가

### Changed
- 메인 대시보드 차트 렌더링 성능 최적화

### Fixed
- 모바일 Safari에서 하단 네비게이션 바가 가려지는 뷰포트(`dvh`) 이슈 수정

---

## [1.1.0] - 2026-11-15

### Added
- 상품 검색 필터링 및 URL 쿼리 스트링 동기화 기능 추가 (#42)
- 공통 토스트(Toast) 알림 컴포넌트 및 훅 구현 (#39)

### Changed
- API 클라이언트 타임아웃 기본값을 5초에서 10초로 상향 조정 (#45)

### Deprecated
- 기존 `LegacyButton` 컴포넌트 지원 중단 예정 (`Button` 컴포넌트로 대체)

### Fixed
- 로그인 만료 시 리프레시 토큰 재발급 요청이 중복 실행되던 버그 수정 (#41)

---

## [1.0.0] - 2026-10-01

### Added
- 프론트엔드 프로젝트 초기 릴리즈
- 로그인/회원가입 인증 플로우 및 메인 레이아웃 구축
