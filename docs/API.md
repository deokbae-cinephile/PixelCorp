# PixelCorp Agent Server API 문서

> FastAPI 자동 생성 문서: 서버를 띄운 뒤 `http://localhost:8000/docs`(Swagger), `/redoc`.
> 설정 값(환경 변수)은 [SETUP.md의 설정 값 모음](SETUP.md#9-설정-값-모음), 흐름 규칙은 [WORKFLOW.md](WORKFLOW.md)를 보세요.

## 목차
- [인증](#인증)
- [엔드포인트 한눈에 보기](#엔드포인트-한눈에-보기)
- [이슈](#이슈)
- [새 프로젝트·저장소](#새-프로젝트저장소)
- [착수 질문과 답변](#기획-질문과-답변)
- [현황·진행 기록·점검](#현황진행-기록점검)
- [헬스 체크](#헬스-체크)
- [WebSocket](#websocket)
- [캐시](#캐시)
- [없앤 것](#없앤-것)

## 인증

- **`/api/*`**: `X-API-Key: <PIXELCORP_API_KEY>` 헤더가 필요합니다(없거나 틀리면 403, 서버에 키가 없으면 503). 운영에서는 Caddy가 이 헤더를 붙이므로 브라우저에는 키가 없고, 접근 제어는 tailnet(Tailscale 로그인한 기기만)이 맡습니다.
- **인증 없음**: `/`, `/health*`, `/ws`(WebSocket, tailnet 전용이라 별도 인증 없음)

## 엔드포인트 한눈에 보기

| 메서드·경로 | 용도 |
|---|---|
| `GET /` | 서버 상태·버전 |
| `GET /api/issues` | 이슈 목록(열린 이슈 + 저장소마다 최근 종료 50개) |
| `POST /api/issues` | 이슈 등록(처음 보는 저장소면 프로젝트 문서 작성부터) |
| `POST /api/update-stage` | 단계 변경(카드 끌기), 같은 단계면 멈춘 이슈 다시 진행 |
| `POST /api/update-priority` | 중요도 변경 |
| `POST /api/projects` | 새 프로젝트(저장소 생성부터 1단계 프로토타입까지 자동 진행) |
| `POST /api/onboarding` | 기존 저장소의 프로젝트 문서 작성만 따로 시작 |
| `GET /api/settings` | 역할별 모델·preset과 고를 수 있는 목록 |
| `PUT /api/settings` | 역할별 모델·preset 저장 |
| `GET /api/repos` | 계정의 저장소 목록과 대시보드가 아는지 여부 |
| `GET /api/kickoff/questions` | 답을 기다리는 착수 질문 |
| `POST /api/kickoff/answer` | 착수 질문에 답하기 |
| `GET /api/status` | 비서·지금 하는 일용 현황 |
| `GET /api/issue-activity` | 상세 창의 진행 기록·소요 시간 |
| `GET /api/repo-health` | 자동 점검 결과(비서의 점검 알림) |
| `GET /api/design-qa/{owner}/{name}/{number}/{file}` | 디자인 QA 캡처 그림 |
| `GET /health`, `/health/llm`, `/health/github` | 헬스 체크 |
| `WS /ws` | 실시간 알림 |

## 이슈

### 서버 상태 (`GET /`)
```json
{ "status": "ok", "service": "PixelCorp Agent Server", "version": "x.y.z" }
```
`version`은 서버가 켜질 때의 `frontend/package.json` 버전입니다(서버를 다시 켜야 바뀝니다).

### 이슈 목록 (`GET /api/issues`)
`GITHUB_REPOS`(쉼표 구분, 없으면 `GITHUB_REPO`)와 이슈를 등록하면서 기억된 저장소의 **열린 이슈**와, 저장소마다 최근 **종료(닫힌) 이슈 50개**(`stage/closed` 라벨)를 모아 돌려줍니다(PR은 제외). 쿼리 파라미터는 없습니다.

```json
{
  "issues": [
    {
      "id": 1,
      "title": "US-3: 기기 설치 페이지",
      "stage": "development",
      "repo": "owner/repo",
      "priority": "보통",
      "body": "이슈 본문",
      "labels": ["priority/보통", "stage/development"],
      "created_at": "2026-12-18T01:00:00+00:00",
      "stopped": false
    }
  ],
  "repos": ["owner/repo"]
}
```
`stage`는 `stage/*` 라벨(없으면 `pending`. 옛 `stage/planning`은 `kickoff`, `stage/deploy`는 `qa`로 읽음), `created_at`은 등록 시각(칸 안의 순서에 씀), `stopped`는 멈춤 라벨(`status/stopped`)이 붙었는지, `priority`(화면 표기는 "중요도")는 `priority/*` 라벨(없으면 `보통`)에서 읽습니다.

### 이슈 등록 (`POST /api/issues`)
본문 `{repo, title, description, priority?, project?}`. `priority`는 `높음|보통|낮음`(기본 `보통`)이며 `priority/<값>` 라벨로 저장됩니다. 그 외 값은 400. 등록 직후 대기 줄에 서고 차례가 오면 기획이 자동으로 시작됩니다.

처음 보는 저장소면 첫 이슈를 바로 시작하지 않고, `project`(선택) 양식으로 AGENTS.md를 만든 뒤 프로젝트 문서 작성을 시작합니다(응답은 이슈 생성 직후 바로 돌아오고 준비는 뒤에서 진행). 문서 작성이 끝나면 이 이슈가 자동으로 시작됩니다(기획부터).
```json
{"repo": "owner/new", "title": "프로젝트 시작", "description": "", "priority": "보통",
 "project": {"overview": "영화 OTT", "stack": ["React", "TypeScript", "Vitest"], "package_manager": "pnpm",
             "features": "작품 탐색\n검색", "design_refs": "https://example.com",
             "apis": "TMDB https://developer.themoviedb.org"}}
```
`package_manager`는 `npm|pnpm|yarn`(그 밖이면 `npm`), `features`·`design_refs`·`apis`는 여러 줄 글이나 목록, 값은 길이·개수를 제한해 한 줄로 정리합니다. `apis`에서 키처럼 보이는 값은 `[키 삭제됨]`으로 바뀌고, 계획 이슈 본문에는 이렇게 정리한 양식만 저장합니다(모르는 키는 버림).

비서 점검 알림의 **이슈 등록**도 이 엔드포인트를 씁니다. 본문 첫 줄 표식 `<!-- inspection: 항목 종류 -->`가 같은 열린 이슈(또는 15분 안에 만든 이슈)가 있으면 새로 만들지 않고 그 번호를 `existing: true`로 돌려줍니다.

### 단계 변경 (`POST /api/update-stage`)
```json
{ "issue_id": 123, "stage": "kickoff", "repo": "owner/repo" }
```
- `stage`는 `pending, kickoff, development, qa, closed` 중 하나이고, `repo`가 없으면 기본 저장소를 씁니다. 옛 `planning`·`deploy` 이름은 받지 않습니다(v3.0.0).
- `kickoff`(기획)는 기획자가 실행되고, `development`(개발)는 개발자가 실행되며(기획서가 없으면 기획부터), `qa`는 열린 에이전트 PR의 감시를 시작합니다(PR이 없으면 개발부터). `pending`(대기)으로 옮기면 보류하고, `closed`(종료)는 이슈를 닫으며, 다른 단계로 옮기면 다시 엽니다.
- 옮기면 기다리던 착수 질문은 거두고 멈춤 라벨(`status/stopped`)도 지웁니다. **같은 단계로 보내면** 멈춘 이슈를 그 단계부터 다시 진행합니다(상세 창의 **다시 진행** 버튼, v3.2.0).

```json
{ "status": "success", "issue_id": 123, "new_stage": "kickoff", "message": "이슈 #123의 단계가 kickoff(으)로 변경되었습니다" }
```

### 중요도 변경 (`POST /api/update-priority`)
본문 `{issue_id, repo, priority}`(`repo` 필수). `priority/*` 라벨을 교체하고 `priority_updated`를 방송합니다.

## 새 프로젝트·저장소

### 새 프로젝트 (`POST /api/projects`)
저장소를 새로 만들고 끝까지 자동으로 진행합니다. 본문 `{name, private?, description?, project?}`.
- `name`: 영문·숫자·`.-_` 100자 이하(그 밖이면 400, 저장소를 만들지 않음). `private` 기본 `false`(공개)
- `project`: `POST /api/issues`의 프로젝트 설정 양식과 같습니다. 이 값으로 `templates/AGENTS.md`를 채웁니다. v4.0.0부터 `project_type`(frontend·backend·fullstack·monorepo), `target`(responsive·pc·mobile), `monorepo_tool`, `package_manager`, `frontend`, `style`, `state`, `backend_framework`, `baas`, `db`, `orm`, `build_tool`(Gradle·Maven, Spring Boot일 때, v4.1.0)를 받고, 유형에 맞지 않는 값은 버립니다. 호환 도구는 서버가 더합니다([WORKFLOW.md](WORKFLOW.md#레파지토리-양식-v400-2026-12-22-대표-결정))
- 응답 `{status, repo: "owner/name", issue}`. `issue`는 진행을 맡는 "[프로젝트 설정] 준비와 계획" 이슈이며, 서버가 설정 → 개발 뼈대 → AGENTS.md → 기본 문서 → 디자인 기준 → ROADMAP → 1단계(프로토타입) 작업 이슈 순으로 진행합니다([WORKFLOW.md](WORKFLOW.md#새-프로젝트-자동-진행))
- Docker가 꺼졌거나 실행 이미지가 없으면 시작 전에 거부합니다(`agent_runner.problems()`)

### 저장소 목록 (`GET /api/repos`)
`{repos: [{name, full_name, private, known}]}`. `known`은 대시보드가 이미 아는 저장소(`.env`의 `GITHUB_REPOS` 또는 `known_repos.json`)인지 나타내며, `false`면 등록 창의 이슈 탭이 프로젝트 설정 양식을 보여 줍니다.

## 설정 (`GET /api/settings`, `PUT /api/settings`)

대시보드 설정 창용(v4.0.0). 역할은 `planner`(기획자)·`designer`(디자이너)·`developer`(개발자)입니다.
- `GET`: `{roles: {planner: {model, preset}, designer: {...}, developer: {...}}, models: ["..."], presets: ["..."], defaults: {model, preset}}`. `models`는 LM Studio에 설치된 모델(`/v1/models`, 안 되면 `lms ls`), `presets`는 `~/.lmstudio/config-presets/*.preset.json`의 이름이라 LM Studio에서 새로 만든 preset이 바로 보입니다. LM Studio가 꺼져 있으면 `models`는 빈 목록입니다
- `PUT`: 본문 `{roles: {planner?: {model?, preset?}, ...}}`. 모르는 역할·빈 값은 무시하고, 모델·preset 이름은 200자 이하만 받습니다. `agent-server/settings.json`에 저장하고 다음 에이전트 실행부터 씁니다. 응답은 `GET`과 같습니다

## 착수 질문과 답변

기획 단계에서 기획자가 대표에게 물은 객관식 질문입니다. 질문은 이슈 코멘트 `## ❓ 착수 질문`에 있고, 답을 기다리는 이슈 목록은 서버 DB(`approval.py`, `stage="kickoff"`)에 있습니다(v3.0.0, 옛 QA 확인 응답 `/api/approval*`을 대신함).
- `GET /api/kickoff/questions`: 답을 기다리는 질문 목록(이슈마다 10문항까지). `{questions: [{repo, issue_number, requested_at, questions: [{question, options: [..], recommended}]}]}`. `options`는 보기 2~4개(추천이 맨 앞), `recommended`는 기획자가 추천한 보기의 순번(0부터). 이슈가 닫혔거나 질문 코멘트를 읽지 못하면 목록에서 뺍니다
- `POST /api/kickoff/answer`: 본문 `{repo, issue_number, answers: ["고른 보기 또는 직접 적은 답", ...]}`. 답은 질문 수만큼, 순서대로. 서버가 질문과 답을 `## 💬 대표 답변` 코멘트로 남기고 기획을 이어 갑니다(기획자가 기획서를 씀)
  - 400: `repo`·`issue_number`가 없거나, 답의 개수가 질문과 다르거나, 빈 답이 있음
  - 409: 답을 기다리는 질문이 없음(이미 답했거나 카드를 옮겨 질문을 거둠)
  - 502: GitHub에 답변 코멘트를 남기지 못함(대기 상태는 그대로)

## 현황·진행 기록·점검

### 비서용 현황 (`GET /api/status`)
대시보드 좌측 하단 비서(30초마다)와 현황판 아래 "지금 하는 일"(10초마다)이 실시간 알림 때도 읽습니다.
```json
{"llm": "healthy", "current": {"repo": "owner/repo", "issue": 1, "stage": "development", "started_at": 1797203558.0, "step": null}, "queued": ["owner/repo#1"], "deliveries": ["owner/repo#3"], "fixing": ["owner/repo#3"]}
```
- `llm`: LM Studio 상태(`healthy`가 아니면 비서가 이상으로 알림)
- `current`: 지금 실행 중인 작업(없으면 `null`). `stage`는 `kickoff`(기획자) 또는 `development`(개발자), `started_at`은 유닉스 초, `step`은 v2.0.0부터 항상 `null`(옛 기획·디자인 단계의 문서 구분)
- `queued`: 줄 서 있는 이슈, `deliveries`: PR 감시(CI·리뷰 반영·병합) 중인 이슈. 둘 다 `owner/repo#번호`
- `fixing`: 모델이 PR을 고치는 중인 이슈, `verifying`: 병합 뒤 자동 QA(기본 브랜치 CI 확인) 중인 이슈, `preparing`: 새 프로젝트 준비(뼈대·디자인 기준·ROADMAP)를 진행 중인 계획 이슈(v3.2.0, `deliveries`에도 들어 있음)
- `delivery_since`: PR 감시 시작 시각(`owner/repo#번호` → 유닉스 초), `github_remaining`: 직전 응답 기준 남은 GitHub 요청 수(모르면 `null`)

### 이슈 진행 기록 (`GET /api/issue-activity?repo=owner/repo&number=N`)
상세 창용. `{comments: [{user, body, created_at, url}], pulls: [{number, url, state: open|closed|merged}], created_at, closed_at, timeline, plan, design_spec, design_qa}`.
- `timeline`은 소요 시간으로 `{total_seconds, stages: {pending, kickoff, waiting, design, development}, closed}`(초 단위, `waiting`은 착수 질문의 답을 기다린 시간, PR 감시 시간은 `development`에 합침, `closed`가 `false`면 지금까지)이며 이슈 코멘트의 단계 표시에서 계산합니다(`durations.py`)
- 코멘트는 최근 5개(본문 전체, `url`은 GitHub 코멘트 주소. 화면은 첫 줄과 링크만 보임), PR은 브랜치가 `agent/issue-<번호>-`인 최근 PR
- `plan`: 최신 기획서(`## 📋 기획서` 코멘트)의 본문(머리말 뺌, 없으면 빈 문자열)
- `design_spec`: 최신 디자인 명세(`## 🎨 디자인 명세` 코멘트)의 본문(없으면 빈 문자열, v4.0.0)
- `design_qa`: 디자인 QA 결과 `{score, pass_score, target, diffs: [..], images: {reference-desktop|app-desktop|reference-mobile|app-mobile: 주소}}`. `target`(responsive·pc·mobile)이 pc면 데스크톱 그림만, mobile이면 모바일 그림만 내려줍니다, 화면 작업 PR을 비교한 적이 없으면 `null`(v3.6.0)

### 디자인 QA 캡처 (`GET /api/design-qa/{owner}/{name}/{number}/{file}`)
`file`은 `reference-desktop.png`·`app-desktop.png`·`reference-mobile.png`·`app-mobile.png`만 받고 그 밖은 404입니다. `agent-server/logs/design-qa/`에 남은 캡처를 PNG로 돌려줍니다.

### 저장소 점검 (`GET /api/repo-health[?refresh=true]`)
비서의 점검 알림용. 계정 소유 저장소(프로필 저장소와 `INSPECTION_EXCLUDE` 제외)마다 GitHub에서 읽어 판정합니다(`repo_health.py`). 결과는 `REPO_HEALTH_CACHE_SECONDS`(기본 300초) 동안 함께 쓰고 `refresh=true`면 새로 점검합니다.
```json
{"checked_at": "2026-12-15T01:46:29+00:00",
 "repos": [{"repo": "owner/r", "url": "...", "version": "0.1.0", "release": "v0.1.0", "open_pull_count": 0,
            "latest_pull": {"number": 9, "title": "...", "url": "...", "state": "merged", "created_at": "..."},
            "ci": "success", "level": "주의", "findings": [{"level": "주의", "text": "..."}]}]}
```
- `level`: 심각·경고·주의·정상(항목 중 가장 무거운 것), 저장소는 무거운 등급 순. 등급 기준은 [WORKFLOW.md](WORKFLOW.md#비서-점검-알림에서-시작하는-이슈)
- `version`: CHANGELOG 맨 위 버전(없으면 최신 릴리스 태그), `ci`: 기본 브랜치 최신 커밋의 검사 상태(success·failure·pending·none)
- 한 저장소를 점검하지 못하면 그 저장소만 `경고`와 사유로 표시합니다

## 헬스 체크

| 경로 | 내용 |
|---|---|
| `GET /health` | LLM·GitHub 연결을 함께 확인 |
| `GET /health/llm` | LLM 서버 연결 |
| `GET /health/github` | GitHub API 연결과 요청 한도 |

```json
{
  "status": "healthy",
  "timestamp": 1234567890,
  "components": {
    "llm": { "status": "healthy", "base_url": "http://localhost:1234/v1", "response_time_ms": 100.0 },
    "github": { "status": "healthy", "username": "owner", "rate_limit": { "remaining": 4999, "limit": 5000, "reset": 1234567890 }, "response_time_ms": 200.0 }
  }
}
```
`/health/llm`은 `components.llm`과 같은 값에 `timestamp`를, `/health/github`은 `user`·`rate_limit`·`timestamp`를 돌려줍니다.

## WebSocket

`WS /ws`. 연결은 화면 탭당 하나이고, 끊기면 지수 백오프로 다시 연결합니다.
- 클라이언트 → 서버: `{"type":"ping"}`(25초마다) → 서버 `{"type":"pong"}`. 단계 변경은 WebSocket이 아니라 `POST /api/update-stage`로 합니다.
- 서버 방송:

| type | 필드 | 뜻 |
|---|---|---|
| `issue_created` | | 이슈 등록 |
| `issue_updated` | `issue_id`, `repo`, `new_stage` | 단계가 바뀜 |
| `priority_updated` | `issue_id`, `repo`, `priority` | 중요도가 바뀜 |
| `stage_changed` | | 단계 변경(목록 다시 읽기) |
| `question_updated` | `issue`, `repo`, `status`(pending·answered) | 기획자가 질문함 / 답함 |
| `agent_started`·`agent_finished`·`agent_failed` | `stage`, `issue`, `repo` | 에이전트 실행 |
| `delivery_update` | `message` | PR 감시 진행 메시지 |

```json
{ "type": "issue_updated", "issue_id": 123, "repo": "owner/repo", "new_stage": "kickoff" }
```

## 캐시
`GET /api/issues`는 `ISSUES_CACHE_SECONDS`(기본 5초) 동안 같은 결과를 쓰고, 목록이 바뀌는 알림(`issue_created`, `issue_updated`, `stage_changed`, `priority_updated`, `agent_finished`, `question_updated`)이 나가면 바로 비웁니다.

## 없앤 것
- 웹훅 `POST /webhook/github`와 `GITHUB_WEBHOOK_SECRET`(v3.0.0): tailnet 전용이라 GitHub이 서버에 닿지 못해 쓰이지 않았습니다. 단계는 대시보드(`POST /api/update-stage`)와 서버의 자동 진행으로만 바뀝니다.
- 대표가 화면을 확인해 종료·대기로 답하던 `GET /api/approvals`, `/api/approval/{issue}`(approve·reject·history·request)(v3.0.0): 착수 질문(`/api/kickoff/*`)이 대신합니다.
