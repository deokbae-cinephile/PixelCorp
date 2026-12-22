# PixelCorp 아키텍처

## 시스템 개요

PixelCorp는 이슈 등록부터 병합(배포)까지를 단계별 에이전트로 자동화하는 시스템입니다. 이슈는 GitHub Issues에 저장되고, 단계는 `stage/*` 라벨(5단계: 대기 → 기획 → 디자인 → 개발 → 종료, v4.0.0. 개발 안의 PR 감시는 `stage/qa`), 중요도는 `priority/*` 라벨, 멈춤은 `status/stopped` 라벨로 표현합니다. 단계별 정의·담당자·구현 현황은 [WORKFLOW.md](WORKFLOW.md), API는 [API.md](API.md)를 보세요.

## 전체 구조

```
  브라우저 (PC·폰, Tailscale에 로그인한 기기)
        │  https (tailnet 전용, Tailscale Serve)
  ┌─────▼─────┐
  │  Caddy    │  :8080  /api/* → 백엔드 (X-API-Key 주입)
  │           │         /ws    → 백엔드 (WebSocket)
  │           │         그 외  → frontend/dist (정적 파일)
  └─────┬─────┘
        │
  ┌─────▼──────────┐        ┌──────────────┐
  │ FastAPI :8000  │◀──────▶│ GitHub API   │ 이슈·라벨·코멘트·PR (PyGithub)
  │ 오케스트레이터 │        └──────────────┘
  │ + WebSocket    │        ┌──────────────┐
  │                │◀──────▶│ LLM 서버     │ OpenAI 호환 (LM Studio / Ollama)
  └────────────────┘        └──────────────┘
```

- 운영 기기는 개발자의 MacBook Pro입니다. `pixelcorp on`(= `scripts/start-servers.sh start`)이 Docker(Colima)·LM Studio 서버·백엔드·프론트엔드 빌드·Caddy·Tailscale Serve를 띄웁니다([DEVELOPMENT.md](DEVELOPMENT.md#6-운영-서버-실행노출로그)). 개발 실행기(OpenCode)는 Docker 안에서 돕니다.
- GitHub 웹훅은 쓰지 않습니다(Funnel(인터넷 공개)을 끈 상태라 GitHub이 서버에 닿지 못해 v3.0.0에서 코드도 없앴습니다). 에이전트는 **이슈를 등록하거나 대시보드에서 카드를 옮길 때** 실행되고, 이후 단계는 오케스트레이터가 이어서 실행합니다.

## 컴포넌트 구조

### 1. Agent Server (FastAPI)
```
agent-server/
├── main.py              # FastAPI 앱 생성, 시작·종료(오케스트레이터), 라우터 연결
├── common.py            # 공용 설정: 저장소 목록, 에이전트 시작, 단계·중요도 상수 (라우터는 common.이름으로 씀)
├── routers/             # issues(이슈·목록 캐시·진행 기록·새 프로젝트(POST /api/projects)·프로젝트 문서 작성), kickoff(착수 질문·답변), inspection(저장소 점검·비서 알림), settings(역할별 모델·preset), system(헬스·/api/status·/ws)
├── repo_health.py       # 저장소 점검 판정 (원자료는 git_client.repo_snapshot)
├── orchestrator.py      # 작업 큐, 단계→에이전트 매핑, 연쇄 실행, PR 감시 시작, 착수 질문 요청, 멈춤 표시, 프로젝트 문서 작성 진행, 비서용 현황
├── recovery.py          # 복구 순찰 (Orchestrator가 물려받음)
├── after_merge.py       # 병합 뒤 처리: 자동 종료·자동 QA, 점검 이슈 사전 처리, 봇 PR 수정 (Orchestrator가 물려받음)
├── task_types.py        # Stage·Task·작업 큐(높음만 맨 앞, 나머지 등록순)와 코멘트 머리말 상수
├── kickoff.py           # 기획: 객관식 질문 읽기·쓰기, 답변, 기획서 찾기 (순수 함수)
├── durations.py         # 소요 시간: 이슈 코멘트의 단계 표시로 전체·단계별 시간 계산
├── project_flow.py      # 새 프로젝트 자동 진행과 단계 이어 가기 (Orchestrator가 물려받음)
├── scaffold.py          # 개발 뼈대: 공식 생성 도구 + 잠금 파일 + CI + dependabot.yml + .coderabbit.yaml
├── project_docs.py      # 새 프로젝트 기본 문서 5종 (양식·package.json으로, 모델 없음)
├── delivery.py          # PR 감시(개발 단계 안, 옛 QA): PR의 CI 감시, CodeRabbit 리뷰 요청·반영, 수정 요청, 병합·릴리스 (CI가 없으면 병합 대신 CI 추가 요청)
├── auto_qa.py           # 자동 QA: 병합 뒤 기본 브랜치 CI 확인 (모든 작업)
├── inspection_fix.py    # 점검 이슈 자동 처리: 재점검, 설정 API 조치, Dependabot 보안 업데이트, 봇 PR 정리
├── repos.py             # 처음 이슈를 등록한 저장소 기억 (known_repos.json)
├── onboarding.py        # 프로젝트 문서 작성 이슈 3단계([프로젝트 설정], 표식에 기다리는 이슈 번호 포함)
├── project_setup.py     # 새 프로젝트 양식 → AGENTS.md (templates/AGENTS.md를 채움)
├── approval.py          # 답을 기다리는 착수 질문 대기열 (SQLite)
├── websocket.py         # WebSocket 연결 관리·방송
├── auth.py              # X-API-Key 인증
├── health.py, logger.py, policy.py, workspace.py
├── agent_runner.py      # OpenCode 실행기: Docker 안에서 개발자를 돌리고 바뀐 파일만 가져옴. 화면 작업은 브라우저 이미지(designer/Dockerfile), 나머지는 agent_runner/Dockerfile
├── design_ref.py        # 디자인 고정·디자인 QA: 레퍼런스·앱(운영 빌드) 첫 화면을 같은 크기로 찍어 색·배치 값을 뽑고 기계로 비교 (브라우저 이미지 안 Playwright, 모델 없음)
├── designer.py          # 디자인 기준 작성: 디자이너 모델이 브라우저로 레퍼런스를 캡처·분석해 DESIGN.md (전용 클론 workspaces-designer/)
│
├── agents/              # 단계별 에이전트 (BaseAgent 상속, async execute)
│   ├── planner.py        # 기획자: 기획의 객관식 질문(10문항까지)·기획서, 새 저장소의 규칙 문답
│   ├── design_spec.py    # 디자이너: 화면 작업의 디자인 명세(디자인 단계)
│   ├── development.py    # 개발자: 기획서대로 구현·검사·PR
│
├── skills/<에이전트>/SKILL.md # 에이전트별 역할 지침 (`## 지침` 절이 system 프롬프트, load_skill로 읽음)
├── llm/client.py        # AsyncOpenAI 기반 클라이언트 (재시도 포함)
├── git_client/client.py # GitHub 클라이언트 (동기 PyGithub, 에이전트·API에서는 스레드로 호출)
├── cache/               # 에이전트 결과 SQLite 캐시 (저장소·이슈 번호·단계로 구분)
└── tests/               # pytest
```

### 2. Frontend (React 19 + Vite + TypeScript, Tailwind)
```
frontend/src/
├── App.tsx                  # 고정 헤더(현황판), 당겨서 새로고침, WebSocket 연결(탭당 1개), 이슈 상태, 맨 위로 버튼
├── components/
│   ├── StageBoard.tsx       # 5단계 칸반 보드, 드래그 앤 드롭(@dnd-kit/react), 종료 칸은 저장소별 접기
│   ├── IssueDetailModal.tsx # 이슈 상세 창 (상세 내용, 중요도 변경)
│   ├── IssueModal.tsx       # 등록 창: 이슈 / 레파지토리 탭 (이슈 탭은 처음 보는 저장소면 새 프로젝트 양식 포함)
│   ├── ProjectRegisterForm.tsx # 레파지토리 탭: 저장소 이름·공개 여부·프로젝트 유형·화면 대상·스택 양식 → POST /api/projects
│   ├── NewProjectFields.tsx # 새 프로젝트 양식 (기술 스택·백엔드·디자인 레퍼런스·외부 API 등)
│   ├── Secretary.tsx        # 좌측 하단 비서 (이상·긴급·병목 알림)
│   ├── SettingsModal.tsx    # 설정: 기획자·디자이너·개발자의 모델·preset 선택 (LM Studio 목록 검색)
│   ├── KickoffPanel.tsx     # 착수 질문 패널 (보기 고르기·직접 입력·답변 보내기)
│   ├── AgentSummary.tsx     # 현황판 (대기 / 작업 / 종료)
│   ├── ConnectionStatus.tsx # 실시간 연결 상태 표시
│   └── error/               # ErrorBoundary
├── hooks/
│   ├── useWebSocket.ts      # 연결, 하트비트, 재연결
│   └── useModalFocus.ts     # 모달 포커스 이동·가두기·Escape·복귀
├── services/
│   ├── api.ts               # API 클라이언트 (Zod로 응답 검증), 이슈 목록 보관(localStorage)
│   ├── secretary.ts         # 비서 알림 규칙 (순수 함수)
│   ├── stages.ts            # 단계 이름·에이전트 단계 (보드·비서 공용)
│   ├── projectForm.ts       # 새 프로젝트 양식의 스택 목록·기본값
│   ├── wsMessages.ts        # WebSocket 알림을 화면 상태에 적용 (Zod 검증)
│   └── format.ts            # 저장소 표기, 이슈 이름(저장소#번호)
├── styles/global.css        # 전역 스타일 (CRT 테마)
└── __tests__/               # Vitest + Testing Library (+ axe 접근성)
frontend/e2e/                # Playwright E2E
```

## 데이터 흐름

### 1. 이슈 등록부터 종료까지
```
대표: 이슈 등록 (POST /api/issues, 중요도 라벨 포함)
   ▼
대기: 줄을 선다 (등록순, 중요도 높음만 맨 앞)
   ▼
기획: 기획자가 이슈 확인 → 필요하면 객관식 질문(대표가 대시보드에서 답할 때까지 이 이슈만 기다림) → 기획서 코멘트 → 화면 작업이면 디자인으로, 아니면 개발로
   ▼
디자인(화면 작업만): 디자이너가 레퍼런스 측정값·DESIGN.md로 디자인 명세 코멘트 → 개발로
   ▼
개발: 개발자가 기획서대로 OpenCode로 구현·검사 (화면 작업은 브라우저 이미지에서 레퍼런스 URL을 열어 전체 레이아웃 캡처·구조 분석 뒤 구현) → 푸시 전 검사 → PR 전 디자인 사전 비교(화면 작업) → 브랜치·PR → 라벨 `stage/qa`(개발 칸의 PR 감시)
   ▼
PR 감시(개발 단계 안, delivery.py): CodeRabbit 리뷰 요청 → CI·리뷰 반영(최대 3회, 라벨은 `stage/qa` 그대로) → CI 통과 + 리뷰 받음이면 squash 병합·릴리스
   ▼ 서버가 바뀐 단계 라벨을 읽어 이어서 실행 (같은 단계 연쇄 최대 3회)
병합 뒤: 자동 QA(기본 브랜치 CI) 통과 시 종료·실패 시 사유를 남겨 대기로(재작업, 2번까지. 먼저 등록된 이슈라 다음 작업보다 앞에 선다)
   ▼
종료: stage/closed, GitHub 이슈 닫힘, 종료 코멘트에 소요 시간(전체·단계별)
   (서버가 스스로 넘기지 못하면 그 칸에 둔 채 status/stopped 라벨·사유 코멘트·알림 → 대표가 상세 창의 다시 진행 버튼을 누르거나 카드를 옮기면 재개)
```
카드를 직접 끌어 옮기면(`POST /api/update-stage`) 해당 단계가 실행됩니다(대기로 옮기면 보류). 끊긴 작업은 복구 순찰이 10분마다 다시 시작합니다. 종료로 옮기면 이슈가 닫히고 다른 단계로 옮기면 다시 열립니다.

### 2. 실시간 갱신
- 서버가 `issue_created`, `issue_updated`, `priority_updated`, `question_updated`, `agent_started`·`agent_finished`·`agent_failed` 등을 방송합니다([API.md](API.md) 참고).
- 클라이언트는 알림에 담긴 변경(단계·중요도)을 먼저 화면에 적용하고, 300ms 뒤 전체 목록을 다시 읽어 맞춥니다.
- 연결이 끊기면 지수 백오프로 재연결하고, 25초마다 ping을 보내 죽은 연결을 감지합니다.

### 3. 에이전트 간 데이터 흐름
오케스트레이터가 이슈별 이전 단계 결과(`issue_results`)를 메모리와 SQLite 캐시에 보관하고, 다음 에이전트의 `previous_results`로 넘깁니다. 다만 개발자는 이 결과 대신 **이슈 코멘트**에서 기획서(`## 📋 기획서`)와 모든 재작업 사유("↩️ 대기로 돌려보냈어요"의 **사유:**)를 읽습니다(결과 객체에는 "완료" 한 줄만 있고, 코멘트는 서버를 다시 켜도 남기 때문).

## 에이전트 구조

```python
class DevelopmentAgent(BaseAgent):
    async def execute(self, task: Dict[str, Any]) -> Dict[str, Any]:
        issue = await self.gh("get_issue", repo, issue_number)       # 동기 GitHub 호출은 스레드로
        result = await asyncio.to_thread(agent_runner.run, path, self._agent_task(...), self.model, role)  # OpenCode(qwen)
        pr = await self.gh("create_pull_request", repo, ...)          # 바뀐 파일만 커밋·PR
        await self.gh("replace_label_group", repo, issue_number, "stage/", "stage/qa")
        return {"status": "success", "message": ..., "data": {"pr_number": pr["number"]}}
```

- 에이전트는 기획자(`PlannerAgent`)와 개발자(`DevelopmentAgent`) 둘입니다. 개발자 모델은 `DEVELOPMENT_MODEL` → `AGENT_MODEL` → `DEFAULT_MODEL` → 코드 기본값 순으로 정하고, 기획자는 `PLANNER_MODEL`을 먼저 봅니다(지금은 둘 다 같은 모델). `.env`에 `LLM_REQUIRED_PRESET`을 적으면 쓰기 전에 LM Studio에 그 모델의 기본 preset이 그 이름으로 지정돼 있는지 확인하고, 요청마다 본문에 `preset`을 싣습니다(LM Studio는 기본 preset을 API 요청에 적용하지 않음. 이 운영 기기는 `Qwen4 35B A3B`).
- 모든 에이전트는 실행할 때 대상 저장소의 `AGENTS.md`를 읽어 system 프롬프트에 프로젝트 규칙으로 덧붙입니다(`BaseAgent.project_rules`, `GitHubClient.get_agents_md`).
- 각 에이전트는 `BaseAgent`를 상속하고 `_build_prompt()`로 이전 단계 결과를 컨텍스트로 받습니다. 역할 지침은 `agent-server/skills/<에이전트>/SKILL.md`(planner, development)의 `## 지침` 절이 system 프롬프트로 그대로 들어가고, 그 뒤에 대상 저장소의 `AGENTS.md`가 프로젝트 규칙으로 붙습니다. 에이전트 동작을 바꿀 때는 코드가 아니라 이 파일을 고칩니다.
- QA 에이전트는 없습니다. 개발 단계 안의 PR 감시는 서버(`delivery.py`)와 병합 뒤 자동 QA(`auto_qa.py`)가 맡고, 서버가 스스로 넘기지 못하면 이슈를 멈춤으로 표시해 대표에게 알립니다.

## 기술 스택

### Backend
- FastAPI (Python 3.11+, CI는 3.11), PyGithub, OpenAI SDK(AsyncOpenAI), SQLite, pytest

### Frontend
- React 19, TypeScript, Vite, Tailwind CSS, `@dnd-kit/react`(드래그), Zod(응답 검증)
- 테스트: Vitest + Testing Library + axe, Playwright(E2E), 린트: oxlint

### 운영
- Caddy(리버스 프록시·정적 서빙), Tailscale Serve(tailnet 전용), `scripts/start-servers.sh`

## 보안 고려사항

1. **API 인증**: 모든 `/api/*`는 `X-API-Key`가 필요합니다. Caddy가 서버 쪽에서 키를 붙이므로 브라우저에는 키가 없고, 접근 제어는 **tailnet(Tailscale 로그인한 기기만)**이 맡습니다. `PIXELCORP_API_KEY`가 서버에 없으면 모든 API가 503입니다.
2. **웹훅**: 없습니다(v3.0.0에서 제거). 밖에서 서버로 들어오는 길은 tailnet의 대시보드뿐입니다.
3. **`/ws`**: 별도 인증이 없습니다(tailnet 전용이라 미적용).
4. **토큰·비밀값**은 `agent-server/.env`에만 두고 git에서 제외합니다.
5. **GitHub 속도 제한**: 대기 중 `sleep`하지 않고 즉시 오류로 돌려줍니다(서버가 멈추지 않도록).

## 모니터링

- 로그: `logs/backend.log`(백엔드), `logs/caddy.log`, `logs/build.log`
- 헬스 체크: `GET /health`, `/health/llm`, `/health/github`
- 알림: 외부 알림(메일·Slack)은 쓰지 않습니다(v0.28.1에서 제거). 착수 질문과 멈춘 이슈는 이슈 코멘트, 대시보드(착수 질문 패널·멈춤 배지), 비서, 맥 알림으로 알립니다.
