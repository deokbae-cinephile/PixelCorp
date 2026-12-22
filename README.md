# PixelCorp
![대시보드](docs/images/dashboard.png)

![착수 질문: 기획자가 묻고 대표가 보기를 골라 답해요](docs/images/kickoff.png)

**이슈 기반 멀티 에이전트 개발 파이프라인**이에요. 이슈를 등록하면 로컬 LLM 에이전트(기획자·디자이너·개발자)가 기획·디자인·개발(PR·리뷰 반영·병합)까지 이어서 처리해요.

## 목차
- [한눈에 보기](#한눈에-보기)
- [기술 스택](#기술-스택)
- [프로젝트 구조](#프로젝트-구조)
- [개발 환경 설정](#개발-환경-설정)
- [관련 문서](#관련-문서)

## 한눈에 보기
GitHub 이슈 하나를 등록하면 맥에서 도는 로컬 모델이 기획·디자인·개발을 거쳐 병합까지 끝내는 자동 개발 대시보드예요. 사람은 일을 맡기고 필요한 질문에만 답하면 돼요.

**누가 일하나요**
- **대표(사람)**: 이슈를 등록하고, 기획자가 묻는 객관식 질문에 답하고, 멈춘 이슈만 확인해요
- **기획자**: 꼭 필요한 것만 묻고, 답을 반영한 기획서(목표·할 일·하지 않는 것·완료 기준)를 써요
- **디자이너**: 새 프로젝트의 디자인 기준(`DESIGN.md`)을 레퍼런스를 직접 열어 정하고, 화면 작업마다 디자인 명세를 써요
- **개발자**: 기획서와 디자인 명세대로 코드를 쓰고, CI 실패와 리뷰 지적을 고쳐요
- 세 역할의 모델과 preset은 왼쪽 아래 비서 밑의 **설정**(톱니바퀴)에서 LM Studio에 설치된 목록 중 골라요(기본 Qwen4-35B-A3B, preset `Qwen4 35B A3B`)

**이슈가 지나가는 길** (5단계 칸반 보드, 카드를 끌어 옮기면 그 단계가 실행돼요)
1. **대기**: 등록순으로 줄을 서요. 중요도 높음만 맨 앞에 서요
2. **기획**: 기획자가 묻고(이슈마다 한 번, 10문항까지) 기획서를 써요. 화면 작업이면 디자인으로, 아니면 개발로 넘겨요
3. **디자인**(화면 작업만): 디자이너가 위치·크기·여백·색·글꼴·상태까지 적은 명세를 써요
4. **개발**: 개발자가 Docker 안에서 고치고 검사를 통과시켜 PR을 올려요. 서버가 CodeRabbit 리뷰를 받고, CI 실패와 지적은 개발자가 고쳐요(최대 3번). CI 통과와 리뷰를 받으면 병합하고 릴리스를 만든 뒤 기본 브랜치 CI를 한 번 더 확인해요. 화면 작업은 레퍼런스와 기계로 비교하는 디자인 QA도 거쳐요
5. **종료**: 이슈가 닫히고 단계별 소요 시간이 남아요

서버가 스스로 넘기지 못한 이슈만 **멈춤**으로 표시하고 알려요. 상세보기의 **다시 진행**으로 이어 가요.

**새 레파지토리도 한 번에**: 레파지토리 탭에서 프로젝트 유형, 화면 대상, 기술 스택, 디자인 레퍼런스, 기능 목록을 고르면 저장소 생성 → 개발 뼈대·CI → `AGENTS.md` → 기본 문서 → 디자인 기준 → ROADMAP까지 만들고, 1단계 작업(12개 이내)부터 하나씩 끝낸 뒤 다음 단계로 이어 가요.

**사람이 없어도 도는 것**: 10분마다 끊긴 작업을 다시 잇는 복구 순찰, 30분마다 저장소 상태(CI·보안 경고·릴리스)를 점검해 이슈로 올리는 자동 점검, 지금 봐야 할 것을 알려 주는 비서가 있어요. 자세한 규칙은 [WORKFLOW.md](docs/WORKFLOW.md)에 있어요.

## 기술 스택
- **프론트엔드:** React 19, Vite, TypeScript, Tailwind CSS, `@dnd-kit/react`, Zod
- **에이전트 서버:** Python 3.11+, FastAPI, PyGithub, SQLite
- **LLM:** LM Studio / Ollama (OpenAI 호환, 기획자·디자이너·개발자 모델과 preset은 설정 창에서 선택, 기본 qwen4-35b-a3b·preset `Qwen4 35B A3B`, 문맥 131072)
- **테스트:** Vitest, Testing Library, axe, Playwright, pytest
- **배포:** GitHub Actions(CI), Caddy + Tailscale Serve(tailnet 전용)

## 프로젝트 구조
```
frontend/                  React 대시보드
├─ src/components/         StageBoard, IssueModal(+NewProjectFields), IssueDetailModal, KickoffPanel(착수 질문), AgentSummary(현황판), Secretary(비서), SettingsModal(모델 설정), ConnectionStatus
├─ src/hooks/              useWebSocket, useModalFocus, usePullToRefresh(당겨서 새로고침)
├─ src/services/           api(Zod 검증·목록 보관), secretary(알림 규칙), stages(단계 이름), projectForm(양식 목록), wsMessages, format
├─ src/__tests__/          Vitest + Testing Library (+ axe)
├─ e2e/                    Playwright
└─ public/                 글꼴, 아이콘, 매니페스트

agent-server/              FastAPI 에이전트 오케스트레이터
├─ main.py                 앱 생성·시작/종료, 라우터 연결
├─ common.py               공용 설정(저장소 목록·에이전트 시작·상수)
├─ routers/                issues(이슈·새 프로젝트·진행 기록), kickoff(착수 질문·답변), inspection(저장소 점검), settings(역할별 모델·preset), system(헬스·비서 현황·WebSocket)
├─ repo_health.py          저장소 점검 판정 규칙(심각·경고·주의·정상)
├─ orchestrator.py         단계→에이전트 매핑, 작업 큐, 연쇄 실행 (+ recovery.py 복구 순찰, after_merge.py 병합 뒤 처리, task_types.py)
├─ kickoff.py              기획 문답 형식(객관식 질문·답변·진행 상태)
├─ durations.py            이슈 소요 시간 계산(전체·단계별)
├─ delivery.py             개발 단계의 PR 감시(CodeRabbit 리뷰 요청·CI·리뷰 반영·병합)
├─ auto_qa.py              자동 QA(병합 뒤 기본 브랜치 CI 확인)
├─ inspection_fix.py       점검 이슈 자동 처리(재점검·API 조치·봇 PR 정리)
├─ project_flow.py         새 프로젝트 자동 진행(설정·뼈대·문서·ROADMAP 작업 이슈)
├─ scaffold.py             개발 뼈대(공식 생성 도구 + CI + dependabot.yml + .coderabbit.yaml)
├─ project_docs.py         새 프로젝트 기본 문서 5종(서버가 템플릿으로)
├─ onboarding.py, project_setup.py  프로젝트 문서 작성 이슈([프로젝트 설정]), 양식 → AGENTS.md
├─ agent_runner.py         OpenCode 실행기(Docker 안, 화면 작업은 브라우저 이미지)
├─ designer.py             디자인 기준(DESIGN.md) 작성: 디자이너가 브라우저로 레퍼런스를 캡처·분석
├─ design_ref.py           디자인 고정(레퍼런스 값 docs/design/)·디자인 QA(앱과 기계 비교)
├─ agents/                 planner(기획자: 기획), design_spec(디자이너: 디자인 명세), development(개발자)
├─ skills/                 에이전트별 역할 지침 SKILL.md (system 프롬프트로 사용)
├─ git_client/, llm/       GitHub·LLM 클라이언트
└─ tests/                  pytest

scripts/                   setup.sh(처음 설정), pixelcorp(실행 명령: on·off·status·open), pixelcorp-on.applescript·install-launcher.sh(더블클릭 실행 앱 원본과 다시 만들기), start-servers.sh(start·stop·restart·status), watchdog.sh·install-autostart.sh(자동 시작·재시작), ship.sh(병합·릴리스), Caddyfile
templates/                 AGENTS.md(10년 차 시니어 지침)·ROADMAP·기본 문서 틀
docs/                      설치·사용·흐름·구조·API·개발 문서 (아래 관련 문서)
```

## 개발 환경 설정
화면을 어떻게 쓰는지는 [사용 가이드(USER-GUIDE.md)](./docs/USER-GUIDE.md)를 보세요. 처음 설치한다면 [설치 안내(SETUP.md)](./docs/SETUP.md)를 차례로 따라 하면 돼요. 요약하면 이래요.

```bash
# 준비: macOS(Apple Silicon), Node.js 24 이상, Python 3.11 이상, Docker, LM Studio(모델 하나 받아 두기)

# 1) 처음 설정 (여러 번 실행해도 안전해요. 에이전트가 작업 중일 때는 실행하지 마세요)
./scripts/setup.sh

# 2) agent-server/.env 맨 위의 두 줄을 적고 setup.sh를 한 번 더 실행해요
#    GITHUB_TOKEN=...        GitHub 토큰 (범위: repo, workflow)
#    DEVELOPMENT_MODEL=...   LM Studio에 받아 둔 모델 이름 (이 한 줄만 바꾸면 모델이 바뀌어요)

# 3) 켜기·끄기·상태·화면 열기 (프로젝트 폴더의 "PixelCorp on" 앱을 더블클릭해도 켜져요)
pixelcorp on
pixelcorp status
pixelcorp open

# 검사
cd agent-server && venv/bin/python -m pytest tests/
cd frontend && npm run lint && npm test -- --run && npm run build && npm run test:e2e
```

## 관련 문서
처음이라면 위에서부터 차례로 읽으면 돼요.

1. [설치 안내 (SETUP.md)](./docs/SETUP.md): 준비물, 설정, 모델 바꾸기, 문제 해결, 설정 값 모음
2. [사용 가이드 (USER-GUIDE.md)](./docs/USER-GUIDE.md): 각 단계의 의미, 이슈 등록·착수 질문·다시 진행 등 화면 사용법, 점검·비서 기준
3. [워크플로우 (WORKFLOW.md)](./docs/WORKFLOW.md): 단계마다 서버와 에이전트가 하는 일, 새 프로젝트 자동 진행, 복구 순찰·자동 점검
4. [아키텍처 (ARCHITECTURE.md)](./docs/ARCHITECTURE.md): 구성, 코드 구조, 데이터 흐름, 보안
5. [API (API.md)](./docs/API.md): 엔드포인트, WebSocket 메시지
6. [개발·운영 가이드 (DEVELOPMENT.md)](./docs/DEVELOPMENT.md): 개발 환경, 테스트, 릴리스, 서버 실행·로그·자동 시작·롤백
7. [변경 기록 (CHANGELOG.md)](./CHANGELOG.md)
