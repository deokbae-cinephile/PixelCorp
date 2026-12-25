# PixelCorp 아키텍처

이슈 등록부터 병합(배포)까지를 에이전트로 자동화하는 시스템이다. 이슈는 GitHub Issues에 있고, 단계는 `stage/*`, 중요도는 `priority/*`, 멈춤은 `status/stopped`, 보류는 `status/hold` 라벨로 나타낸다. 흐름 규칙은 [WORKFLOW.md](WORKFLOW.md), API는 [API.md](API.md)에 있다.

## 전체 구조

```
  브라우저 (Tailscale에 로그인한 기기)
        │  https (tailnet 전용, Tailscale Serve)
  ┌─────▼─────┐
  │  Caddy    │  :8080  /api/* → 백엔드 (X-API-Key 주입)
  │           │         /ws    → 백엔드 (WebSocket)
  │           │         그 외  → frontend/dist
  └─────┬─────┘
        │
  ┌─────▼──────────┐        ┌──────────────┐
  │ FastAPI :8000  │◀──────▶│ GitHub API   │ 이슈·라벨·코멘트·PR (PyGithub)
  │ 오케스트레이터 │        └──────────────┘
  │ + WebSocket    │        ┌──────────────┐
  │                │◀──────▶│ LM Studio    │ OpenAI 호환
  └───────┬────────┘        └──────────────┘
          │ Docker(Colima)
  ┌───────▼────────┐
  │ OpenCode 실행기 │ pixelcorp-agent / pixelcorp-designer(브라우저)
  └────────────────┘
```

- macOS 한 대에서 돈다. `pixelcorp on`이 Docker(Colima)·LM Studio 서버·백엔드·화면 빌드·Caddy·Tailscale Serve를 켠다([DEVELOPMENT.md](DEVELOPMENT.md)).
- GitHub 웹훅은 쓰지 않는다. 에이전트는 이슈를 등록하거나 단계를 바꿀 때 실행되고, 이후 단계는 오케스트레이터가 이어서 실행한다.

## 서버 (`agent-server/`)

```
main.py              앱 생성·시작/종료, 라우터 연결
common.py            공용 설정(저장소 목록·버전·상수)
app_name.py          앱 이름(.env의 APP_NAME, 없으면 프로젝트 폴더 이름)
settings.py          개발자 모델·preset(settings.json, LM Studio 목록 읽기)
routers/             issues(이슈·목록 캐시·진행 기록·새 프로젝트), kickoff(착수 질문·답변),
                     inspection(저장소 점검·자동 점검), alerts(알림·푸시 구독), settings(모델·preset), system(헬스·/api/status·/ws)
orchestrator.py      작업 큐, 단계→에이전트, 연쇄 실행, PR 감시 시작, 멈춤 표시, 현황
  recovery.py        복구 순찰          after_merge.py  병합 뒤 종료·점검 이슈 처리
  project_flow.py    새 프로젝트 자동 진행·단계 이어 가기
task_types.py        Stage·Task·작업 큐(높음만 맨 앞, 나머지 등록순)·코멘트 머리말
kickoff.py           착수 질문·답변 형식(순수 함수)
durations.py         소요 시간 계산
delivery.py          PR 감시: 리뷰 요청, CI·리뷰 대기, 수정 요청, 병합·릴리스
alerts.py            대시보드 알림 규칙(화면과 푸시가 같은 목록)
push.py              웹 푸시(VAPID 키·구독 저장, pywebpush)
design_ref.py        디자인 고정·사전 비교·디자인 QA(브라우저 이미지 안 Playwright, 모델 없음)
design_doc.py        새 프로젝트의 디자인 기준(DESIGN.md) 작성(개발자 모델, 전용 클론 workspaces-designer/)
scaffold.py          개발 뼈대(공식 생성 도구·Spring Initializr + CI + dependabot.yml + .coderabbit.yaml)
project_setup.py     레파지토리 양식 검사 → AGENTS.md
project_docs.py      새 프로젝트 기본 문서 5종(모델 없음)
onboarding.py        기존 저장소의 프로젝트 문서 작성 이슈
inspection_fix.py    점검 이슈 처리(재점검, 설정 API, Dependabot, 봇 PR)
repo_health.py       저장소 점검 판정
local_check.py       푸시 전 검사(Docker 안에서 CI와 같은 검사)
container_guard.py   모델 코드 컨테이너가 이 맥의 다른 서비스에 닿지 못하게 막는 네트워크
agent_runner.py      OpenCode 실행기(Docker 안, 바뀐 파일만 가져옴)
workspace.py         작업 폴더 클론·커밋·푸시(토큰은 명령마다 환경변수로)
redact.py            코멘트·로그·오류에서 토큰 가리기
policy.py            에이전트가 바꿀 수 없는 보호 경로
repos.py             처음 이슈를 등록한 저장소 기억(known_repos.json)
approval.py          답을 기다리는 착수 질문(SQLite)
mac_notify.py        맥 알림
websocket.py, auth.py, health.py, logger.py
agents/              개발자 에이전트: kickoff_agent(착수), development(개발·수정) — BaseAgent 상속
skills/development/SKILL.md  개발자 지침(개발·착수 질문·규칙 문답 절이 system 프롬프트)
llm/client.py        AsyncOpenAI 클라이언트(요청마다 preset을 실음)
git_client/client.py GitHub 클라이언트(PyGithub, async 코드에서는 스레드로 호출. 한도에 걸려도 잠들지 않음)
agent_runner/        실행 이미지 Dockerfile(개발용, designer/ 브라우저용)
tests/               pytest
```

## 화면 (`frontend/src/`)

```
App.tsx                   고정 헤더·현황판, 당겨서 새로고침, WebSocket 연결(탭당 1개), 로고(설정 창)·이슈 등록·맨 위로 버튼
components/
  AgentSummary            현황판(대기·착수·개발·QA·종료 5칸)
  NowWorking              지금 하는 일 한 줄
  KickoffPanel            착수 질문 패널
  StageBoard              5칸 보드(접기 상태 기억), 종료 칸 저장소별 접기
  IssueDetailModal        상세 창(내용·소요 시간·디자인 QA·진행 기록·중요도)
  IssueModal              등록 창(이슈 / 레파지토리 탭)
  ProjectRegisterForm     레파지토리 탭 → POST /api/projects
  NewProjectFields        레파지토리 양식(앞 선택에 따라 칸이 차례로 보임)
  AlertPanel              알림(점검 이슈 등록·푸시 켜기)
  SettingsModal           개발자 모델·preset
  PullToRefresh           당겨서 새로고침(당기는 상태를 안에만 둔다)
  ConnectionStatus, error/ErrorBoundary
hooks/                    useWebSocket, useModalFocus, useBackToClose, usePullToRefresh, useStoredOpen
services/                 api(Zod 검증·목록 보관), nowWorking(문구 규칙), inspection(점검 이슈 양식), push(푸시 구독),
                          projectForm(양식 규칙), stages(단계 이름), wsMessages, format, scroll
styles/global.css         전역 스타일(CRT 테마)
__tests__/                Vitest + Testing Library + axe
../e2e/                   Playwright
../appName.ts             앱 이름(서버와 같은 규칙, 빌드 때 __APP_NAME__·index.html·manifest에 넣음)
../scripts/brand-images.mjs  앱 이름으로 파비콘·로고·공유 이미지 그리기(scripts/rebrand.sh가 이름이 바뀌면 부름)
```

## 데이터 흐름

- **이슈 흐름**: 대기 → 착수 → 개발 → QA → 종료(ROADMAP 작업은 착수를 건너뜀). 에이전트가 단계 라벨을 바꾸면 서버가 그 라벨을 읽어 다음 단계를 실행한다. 자세한 규칙은 [WORKFLOW.md](WORKFLOW.md).
- **단계 사이**: 개발자는 결과 객체가 아니라 **이슈 코멘트**(대표 답변·재작업 사유)를 읽는다. 서버를 다시 켜도 남는다.
- **실시간 갱신**: 서버가 `issue_created`·`issue_updated`·`priority_updated`·`question_updated`·`agent_*` 등을 방송한다. 화면은 받은 변경을 먼저 적용하고 뒤에서 목록을 다시 읽는다. 끊기면 지수 백오프로 재연결하고 25초마다 ping을 보낸다.

## 보안

1. 모든 `/api/*`는 `X-API-Key`가 필요하다. Caddy가 서버 쪽에서 키를 붙이므로 브라우저에는 키가 없고, 접근 제어는 tailnet이 맡는다. `PIXELCORP_API_KEY`가 없으면 모든 API가 503이다.
2. 백엔드(8000)와 Caddy(8080)는 `127.0.0.1`에만 열린다. `/ws`는 tailnet 전용이라 따로 인증하지 않는다. 접속한 주소(`Host`)가 `localhost`·숫자 IP·`*.ts.net`이고, 출처(`Origin`)가 있으면 그 주소와 같을 때만 받는다(`auth.SameSiteOnly`): 다른 웹페이지가 자동으로 붙는 키를 쓰지 못하게.
3. 토큰·비밀값은 `agent-server/.env`에만 두고 git에서 제외한다. 모델이 만든 코드는 Docker 안에서만 돌고, 컨테이너에는 `.git`과 `.env`를 넘기지 않는다. 컨테이너는 전용 네트워크(`pixelcorp`)에서 인터넷과 LM Studio만 쓰고, 이 맥의 다른 서비스(대시보드 등)에는 닿지 못한다(`container_guard.py`, Colima의 방화벽 규칙). 규칙을 걸지 못하면 돌리지 않는다. Docker Desktop에서는 이 차단이 되지 않는다.
4. 토큰은 git 주소·설정·로그·코멘트에 남기지 않는다. 모델이 만든 심볼릭 링크와 보호 경로(`.env`·`.npmrc`·키 파일)는 저장소로 가져오지 않는다.
5. GitHub 요청 한도에 걸리면 그 요청만 실패로 돌려 서버가 멈추지 않게 한다. PR 감시는 한도가 풀릴 때까지 기다린다.

## 모니터링

- 로그: `logs/backend.log`, `logs/caddy.log`, `logs/watchdog.log`, `agent-server/logs/agent_server.log`
- 헬스 체크: `GET /`(살아 있는지), `GET /health`(GitHub·LM Studio 포함), `/health/llm`, `/health/github`
- 알림: 이슈 코멘트, 대시보드(착수 질문 패널·멈춤 배지·알림), 웹 푸시, 맥 알림
