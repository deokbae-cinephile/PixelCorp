# PixelCorp Agent Server API

서버를 띄운 뒤 `http://127.0.0.1:8000/docs`(Swagger)에서도 볼 수 있다. 설정 값은 [SETUP.md](SETUP.md#9-설정-값-모음), 흐름 규칙은 [WORKFLOW.md](WORKFLOW.md)에 있다.

## 인증

- `/api/*`는 `X-API-Key: <PIXELCORP_API_KEY>`가 필요하다(없거나 틀리면 403, 서버에 키가 없으면 503). 운영에서는 Caddy가 붙인다. 다른 사이트에서 보낸 요청(`Origin`이 대시보드 주소와 다름)과 `localhost`·숫자 IP·`*.ts.net`이 아닌 주소(`Host`)로 온 요청은 403이다.
- `/`, `/health*`, `/ws`는 인증하지 않는다(tailnet 전용).

## 엔드포인트

| 메서드·경로 | 용도 |
|---|---|
| `GET /` | 서버 상태·버전 |
| `GET /api/issues` | 이슈 목록 |
| `POST /api/issues` | 이슈 등록 |
| `POST /api/update-stage` | 단계 변경, 같은 단계면 다시 진행 |
| `POST /api/update-priority` | 중요도 변경 |
| `POST /api/projects` | 새 프로젝트 |
| `POST /api/projects/next-stage` | 손으로 종료해 멈춘 단계 다음을 시작 |
| `POST /api/onboarding` | 기존 저장소의 프로젝트 문서 작성만 시작 |
| `GET /api/repos` | 계정의 저장소 목록 |
| `GET·PUT /api/settings` | 개발자 모델·preset |
| `GET /api/alerts` | 대시보드 알림 목록과 푸시 공개 키 |
| `POST /api/push/subscribe` | 웹 푸시 받을 기기 등록 |
| `GET /api/kickoff/questions` | 답을 기다리는 착수 질문 |
| `POST /api/kickoff/answer` | 착수 질문에 답하기 |
| `GET /api/status` | 지금 하는 일용 현황 |
| `GET /api/issue-activity` | 상세 창의 진행 기록·소요 시간 |
| `GET /api/repo-health` | 저장소 점검 결과 |
| `GET /api/design-qa/{owner}/{name}/{number}/{file}` | 디자인 QA 캡처 |
| `GET /health`, `/health/llm`, `/health/github` | 헬스 체크 |
| `WS /ws` | 실시간 알림 |

## 이슈

### `GET /`
`{"status": "ok", "service": "PixelCorp Agent Server", "version": "x.y.z"}`. 버전은 서버가 켜질 때의 `frontend/package.json` 값이다. 외부 서비스를 부르지 않아 watchdog이 살아 있는지 볼 때 쓴다.

### `GET /api/issues`
관리 중인 저장소(`GITHUB_REPO(S)`와 이슈를 등록한 저장소)의 열린 이슈와 저장소마다 최근 종료 이슈 50개.
```json
{"issues": [{"id": 1, "title": "...", "stage": "development", "repo": "owner/repo", "priority": "보통",
             "body": "...", "labels": ["priority/보통", "stage/development"], "created_at": "...", "stopped": false}],
 "repos": ["owner/repo"], "failed_repos": []}
```
`stage`는 `stage/*` 라벨(없으면 `pending`), `stopped`는 `status/stopped` 라벨 여부. 종료 이슈에는 `closed_at`이 있다. `failed_repos`는 이번에 GitHub에서 읽지 못한 저장소(`owner/repo`)이고, 그 저장소의 이슈는 `issues`에 없다(화면은 지난번에 받은 카드를 남기고 알린다). 결과는 `ISSUES_CACHE_SECONDS`(20초) 동안 함께 쓰고, 목록이 바뀌는 방송이 나가면 바로 비운다.

### `POST /api/issues`
본문 `{repo, title, description, priority?, project?}`. `priority`는 `높음|보통|낮음`(기본 보통). 등록하면 대기 줄에 선다. 처음 보는 저장소면 `project`(레파지토리 양식, 아래 `POST /api/projects`와 같음)로 AGENTS.md를 만들고 프로젝트 문서 작성을 먼저 한다.

점검 이슈(본문 첫 줄 `<!-- inspection: 항목 -->`)는 같은 표식의 열린 이슈(또는 10분 안에 만든 이슈)가 있으면 새로 만들지 않고 그 번호를 `existing: true`로 돌려준다.

### `POST /api/update-stage`
본문 `{issue_id, stage, repo?}`. `stage`는 `pending·kickoff·development·qa·closed`.
- 그 단계를 실행한다: `kickoff` 착수(개발자의 확인과 질문), `development` 개발(열린 에이전트 PR이 있으면 QA를 이어 감), `qa` PR 감시(열린 에이전트 PR이 없으면 개발로 되돌아간다). `pending`은 보류(라벨 `status/hold`, 다른 단계로 옮기기 전까지 시작하지 않는다), `closed`는 이슈를 닫는다(다른 단계면 다시 연다).
- 기다리던 착수 질문은 거두고 멈춤 라벨을 지운다. 개발·`qa`로 옮기면 PR 수정 횟수를 새로 센다.
- **같은 단계로 보내면** 멈춘 이슈를 그 단계부터 다시 진행한다(상세 창의 **다시 진행**). 대기에서 멈춘 이슈도 보류가 아니라 다시 시작한다.

### `POST /api/update-priority`
본문 `{issue_id, repo, priority}`. `priority/*` 라벨을 바꾸고 `priority_updated`를 방송한다.

## 새 프로젝트·저장소

### `POST /api/projects`
본문 `{name, private?, description?, project?}`. `name`은 영문·숫자·`.-_` 100자 이하, `private` 기본 `false`.

`project`(레파지토리 양식, [WORKFLOW.md](WORKFLOW.md#레파지토리-양식)):
```json
{"project_type": "frontend", "target": "responsive", "frontend": "Next.js", "style": "Tailwind CSS",
 "state": "TanStack Query", "component_docs": "넣지 않음", "baas": "목 데이터(MSW)", "package_manager": "pnpm",
 "overview": "영화 OTT", "features": "메인 배너\n검색", "design_refs": "https://example.com", "apis": "", "stack": []}
```
- 받는 칸: `project_type`(frontend·backend·fullstack·monorepo), `target`(responsive·pc·mobile), `monorepo_tool`, `frontend`, `style`, `state`, `component_docs`(넣지 않음·Storybook·Histoire, Histoire는 Vue만), `baas`(frontend 유형만), `backend_framework`, `db`, `orm`, `build_tool`(Gradle·Maven), `package_manager`(npm·pnpm·yarn·bun), `overview`, `stack`(기타 스택), `features`, `design_refs`, `apis`.
- 유형·프레임워크·DB에 맞지 않는 값은 버린다. 백엔드 유형은 프레임워크가 없으면 Spring Boot, Spring Boot는 빌드 도구가 없으면 Gradle, 컴포넌트 문서는 없으면 넣지 않음이다. 백엔드 유형은 화면 대상과 디자인 레퍼런스를 버린다.
- **필수 값**: `project_type`을 보낸 양식은 그 유형에 맞는 `monorepo_tool`(모노레포)·`frontend`·`style`·`state`·`baas`(frontend)·`backend_framework`·`db`·`orm`(Spring Boot + MongoDB는 빼고)이 모두 있어야 한다. 빠지면 저장소를 만들기 전에 422(`detail`에 빠진 칸 이름)로 거부한다. `POST /api/issues`의 `project`도 같다. 호환 도구는 서버가 더한다. `apis`에서 키처럼 보이는 값은 `[키 삭제됨]`이 된다.
- 응답 `{status, repo, issue}`. `issue`는 진행을 맡는 "[프로젝트 설정] 준비와 계획" 이슈다.
- Docker가 꺼졌거나 실행 이미지가 없으면 시작 전에 503으로 거부한다.

### `POST /api/projects/next-stage`
본문 `{repo, issue_id}`(계획 이슈 번호). 한 단계의 마지막 작업을 손으로 종료해 멈춘 계획 이슈에서, 마지막 작업이 병합으로 끝난 것처럼 다음 ROADMAP 단계(없으면 완성 알림)로 넘긴다(상세 창의 **다음 단계 시작**).
- 멈춘 단계가 없거나(이미 다음 단계를 시작함) 시작하지 못하면 409.

### `GET /api/repos`
`{repos: [{name, full_name, private, known}]}`. 앱 자신의 저장소(git 원격 `origin`의 저장소 이름, 원격이 없으면 폴더 이름)는 뺀다. `known: false`면 등록 창의 이슈 탭이 레파지토리 양식을 함께 보인다.

## 설정 (`GET·PUT /api/settings`)

역할은 `developer` 하나.
- `GET`: `{roles: {developer: {model, preset}}, models: [...], presets: [...], defaults: {model, preset}}`. `models`는 LM Studio에 설치된 대화 모델(임베딩 모델은 뺌, 꺼져 있으면 빈 목록), `presets`는 `~/.lmstudio/config-presets/`의 preset 이름.
- `PUT`: 본문 `{roles: {developer: {model?, preset?}}}`. 모르는 역할·빈 값은 무시한다. `agent-server/settings.json`에 저장하고 다음 실행부터 쓴다.

## 알림과 푸시

- `GET /api/alerts`: `{alerts: [{id, kind, text, anchor, subjects, finding}], push_key}`. `kind`는 이상·긴급·병목·점검, `anchor`는 화면의 이동할 곳, `finding`은 점검 알림의 `{repo, level, text, checked_at}`. 읽지 못한 자료가 있으면 `id`가 `unread`인 알림이 온다. 푸시 키를 준비하지 못하면 `push_key`는 빈 값이다.
- `POST /api/push/subscribe`: 본문 `{subscription}`(브라우저 `PushSubscription.toJSON()`). 형식이 틀리거나 브라우저 푸시 서비스(Chrome·Firefox·Safari·Edge)의 주소가 아니면 400. 구독한 기기가 있으면 1분(`PUSH_CHECK_SECONDS`)마다 확인해, 기기마다 아직 받지 않은 알림을 보낸다. 전송에 실패하면 다음 확인 때 다시 보낸다. 남은 GitHub 요청이 200회보다 적으면 조회를 멈추고 한도 알림만 보낸다. 끝난 구독(404·410)과 30일 동안 웹앱을 열지 않은 기기는 지운다.

## 착수 질문

- `GET /api/kickoff/questions`: `{questions: [{repo, issue_number, requested_at, questions: [{question, options, recommended}]}], failed}`. 보기는 2~4개(추천이 맨 앞), `recommended`는 추천 보기의 순번. `failed`는 GitHub에서 질문을 읽지 못한 이슈(`저장소#번호`).
- `POST /api/kickoff/answer`: 본문 `{repo, issue_number, answers: [...]}`(질문 수만큼, 순서대로). 서버가 `## 💬 대표 답변` 코멘트를 남기고 착수를 이어 간다. 400(빈 값·개수 불일치), 409(기다리는 질문 없음), 502(코멘트 실패).

## 현황·진행 기록·점검

### `GET /api/status`
```json
{"llm": "healthy", "current": {"repo": "owner/repo", "issue": 1, "stage": "development", "priority": 1, "started_at": 1797203558.0, "step": null},
 "queued": ["owner/repo#1"], "deliveries": ["owner/repo#3"], "fixing": [], "verifying": [],
 "preparing": [], "designing": [], "delivery_since": {}, "github_remaining": 4800}
```
- `current`: 지금 모델이 하는 작업(`kickoff`·`development`), 없으면 `null`. `priority`는 줄 차례 값(0이 중요도 높음), `step`은 항상 `null`(호환용).
- `queued` 줄 선 이슈, `deliveries` PR 감시 중, `fixing` PR 수정 중, `verifying` 항상 빈 목록(호환용), `preparing` 새 프로젝트 준비 중, `designing` 그중 디자인 기준 작성 중(모두 `owner/repo#번호`).
- `delivery_since` PR 감시 시작 시각, `github_remaining` 남은 GitHub 요청 수.

### `GET /api/issue-activity?repo=owner/repo&number=N`
`{comments, pulls, created_at, closed_at, timeline, design_qa, next_stage_ready}`.
- `comments` 최근 5개, `pulls` 브랜치가 `agent/issue-<번호>-`인 PR.
- `timeline`: `{total_seconds, stages: {pending, kickoff, waiting, development, qa}, closed}`(초, `waiting`은 답을 기다린 시간, `qa`는 PR을 올린 뒤부터 종료까지).
- `design_qa`: `{score, pass_score, target, diffs, images}`. 화면 대상이 pc면 데스크톱 그림만, mobile이면 모바일 그림만. 비교한 적이 없으면 `null`.
- `next_stage_ready`: 손으로 종료해 멈춘 계획 이슈라 다음 단계를 시작할 수 있으면 `true`.

### `GET /api/design-qa/{owner}/{name}/{number}/{file}`
`file`은 `reference-desktop.png`·`app-desktop.png`·`reference-mobile.png`·`app-mobile.png`만 받는다.

### `GET /api/repo-health[?refresh=true]`
계정 저장소(프로필 저장소와 `INSPECTION_EXCLUDE` 제외)의 점검 결과. `REPO_HEALTH_CACHE_SECONDS`(300초) 동안 함께 쓴다.
```json
{"checked_at": "...", "repos": [{"repo": "owner/r", "url": "...", "version": "0.1.0", "release": "v0.1.0",
  "open_pull_count": 0, "latest_pull": null, "ci": "success", "head_sha": "abc123...", "level": "주의", "findings": [{"level": "주의", "text": "..."}]}]}
```
`head_sha`는 점검한 기본 브랜치 커밋(점검하지 못했으면 없거나 `null`). `level`은 심각·경고·주의·정상([WORKFLOW.md](WORKFLOW.md#점검-이슈)). 점검하지 못한 저장소는 `경고`와 사유로 표시한다.

## 헬스 체크

| 경로 | 내용 |
|---|---|
| `GET /health` | LM Studio·GitHub 연결(하나라도 비정상이면 503) |
| `GET /health/llm` | LM Studio 연결 |
| `GET /health/github` | GitHub 연결과 요청 한도 |

## WebSocket (`WS /ws`)

화면 탭당 하나. 클라이언트가 25초마다 `{"type":"ping"}`을 보내면 서버가 `{"type":"pong"}`으로 답한다.

| type | 필드 | 뜻 |
|---|---|---|
| `issue_created` | `repo`, `number` | 이슈 등록 |
| `issue_updated` | `issue_id`, `repo`, `new_stage` | 단계가 바뀜(서버가 줄을 세운 뒤 보낸다). 계획 이슈의 다음 단계를 시작했을 때는 `new_stage`가 없다 |
| `priority_updated` | `issue_id`, `repo`, `priority` | 중요도가 바뀜 |
| `question_updated` | `issue`, `repo`, `status` | 착수 질문을 함 / 답함 |
| `agent_started` | `stage`, `issue`, `repo` | 에이전트 시작 |
| `agent_finished` | `stage`, `issue`, `repo`, `status` | 에이전트 끝남. 멈춤 표시를 붙였을 때도 보낸다(`status: "stopped"`, `stage` 없음) |
| `agent_failed` | `stage`, `issue`, `repo`, `error` | 실행 실패, PR 감시 중단 |
| `delivery_update` | `stage`, `issue`, `repo`, `message` | PR 감시 진행 |
