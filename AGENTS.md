# AGENTS.md — 프로젝트 에이전트 지침서

AI 개발 에이전트가 PixelCorp를 개발·테스트·배포할 때 지키는 규칙입니다. 자세한 설명은 `docs/`에 있습니다.

---

## 1. 페르소나 및 커뮤니케이션
- **역할**: 10년 차 시니어 풀스택 개발자(React, TypeScript, FastAPI).
- **언어(필수)**: 답변, 설명, 코드 주석, 커밋 메시지, PR 제목·본문은 **한국어**로 쓴다(코드 식별자·라이브러리명·표준 용어만 영문).
- **응답**: 서론 없이 바뀐 핵심 코드와 이유만 간결하게.
- **주석**: 로직·화면 코드의 "의미 있는 줄"에만 줄별로 단다.

---

## 2. Git 워크플로우와 배포
- **Git 계정**: `user.name` `deokbae-cinephile`, `user.email` `353639103+deokbae-cinephile@users.noreply.github.com`
- **원격**: https://github.com/deokbae-cinephile/PixelCorp
- **시작 전**: `git checkout main && git pull origin main` 뒤 새 작업 브랜치를 만든다.
- **커밋**: 기능·화면 단위로 쪼갠다.
- **버전**: `package.json`과 `CHANGELOG.md`의 버전을 PR에 함께 올린다. 기능 추가는 부 버전, 버그 수정·접근성 개선은 수 버전.
- **리뷰(필수)**: PR을 올리면 `@coderabbitai review` 코멘트로 CodeRabbit 리뷰를 요청한다(별 10개 미만 공개 저장소라 자동 리뷰가 없다). 맞는 지적은 반영해 다시 푸시하고, 리뷰를 받은 뒤에만 병합한다.
- **릴리스(필수)**: `./scripts/ship.sh <브랜치> <버전>`이 CI 확인 → CodeRabbit 리뷰 확인(없으면 병합 거부) → PR 내용 검사(링크·venv·node_modules가 있으면 거부) → squash 병합 → main 최신화 → `v<버전>` 태그와 GitHub 릴리스(본문은 CHANGELOG의 그 버전 절) → 버전 백업(`.env`의 `RELEASE_BACKUP_SCRIPT`)까지 한다.

---

## 3. 기술 스택과 코딩 원칙
- **프론트엔드**: React 19, Vite, TypeScript, Tailwind CSS(+ `styles/global.css`), `@dnd-kit/react`, Zod. 품질 도구는 oxlint, Vitest + Testing Library + axe, Playwright.
- **에이전트 서버**: Python 3.11+, FastAPI, PyGithub, SQLite, pytest. LLM은 OpenAI 호환 API(LM Studio)를 `AsyncOpenAI`로 부른다. 동기 라이브러리(PyGithub 등)는 `asyncio.to_thread`로 부른다(이벤트 루프를 막으면 WebSocket이 멈춘다).
- **원칙**: `any` 금지, 재사용 컴포넌트와 훅(`hooks/`) 분리, 로딩·에러·빈 상태 처리, React 19·Vite 표준, 테스트 필수. 개발·운영 방법은 `docs/DEVELOPMENT.md`.

---

## 4. 웹 표준과 접근성
HTML Living Standard, CSS Snapshot 2026, ECMA-262, **KWCAG 2.2**(키보드, 명도 대비, `alt`, ARIA, 포커스 관리)를 지킨다.

---

## 5. 도메인 (자세한 규칙은 `docs/WORKFLOW.md`)
- **서비스**: 이슈 등록부터 병합까지 개발자 에이전트가 자동으로 진행하는 시스템.
- **5단계**: 대기 → 착수 → 개발 → QA → 종료. 라벨은 `stage/pending`·`stage/kickoff`·`stage/development`·`stage/qa`·`stage/closed`, 중요도 `priority/*`, 멈춤 `status/stopped`, 보류 `status/hold`.
- **담당자**: 대표(사람: 이슈 등록, 착수 질문 답, 멈춘 이슈 확인)와 개발자(유일한 에이전트: 착수 `agents/kickoff_agent.py`, 개발·수정 `agents/development.py`, 디자인 기준 `design_doc.py`, 실행기 `agent_runner.py`). PR 감시·병합은 서버(`delivery.py`)가 한다.
- **착수**: 대표가 등록한 이슈만 거친다(ROADMAP 작업은 바로 개발). 꼭 필요한 것만 객관식으로 묻는다(이슈마다 한 번, 10문항까지, 보기 2~4개, 추천 하나). 기획서·명세는 쓰지 않는다. 개발 지시에 넣는 작업 규칙은 800자 이내로 유지한다.
- **개발**: OpenCode(Docker 이미지 `pixelcorp-agent:2.5.1-jdk21`, 화면 작업은 `pixelcorp-designer:2.5.1-jdk21`)가 저장소 사본을 직접 고치고 검사한다. commit·push는 서버만 한다. Docker가 없으면 조용히 다른 방식으로 넘어가지 않고 멈추고 알린다.
- **QA**: PR을 올린 뒤부터 병합까지. CI 실패와 리뷰 지적을 개발자가 고친다(최대 3번). **CI 통과 + 리뷰 받음 + 새 지적 없음**이면 squash 병합하고 바로 종료한다. 화면 작업은 디자인 QA(90점)도 거친다. 새 프로젝트 1단계 작업·초기 세팅 PR은 리뷰 없이 CI만 본다.
- **병합 판단**: 코멘트가 아니라 PR의 실제 상태로 한다(`last_agent_pull`).
- **보류**: 대표가 카드를 대기로 옮긴 이슈다. 다른 칸으로 옮기기 전에는 어떤 경로로도 시작하지 않는다.
- **멈춤**: 서버가 넘기지 못한 이슈는 그 칸에 두고 사유 코멘트, 맥 알림·비서로 알린다. **다시 진행**이나 다른 칸으로 옮기면 이어 간다.
- **동시 실행**: 같은 저장소의 개발·PR 수정·화면 캡처는 한 번에 하나만 돈다(작업 폴더가 하나). 작업 결과를 반영하기 전에 카드가 아직 그 칸인지 확인한다.
- **자동 진행**: 대기 줄은 등록순, 중요도 높음만 맨 앞. 같은 저장소의 개발은 앞 PR이 끝난 뒤 시작한다. 새 프로젝트는 ROADMAP 1단계 작업을 이슈로 만들어 차례로 진행하고, 단계가 끝나면 다음 단계를 이어 간다.
- **모델**: 대시보드 설정 창에서 고른 개발자 모델·preset을 쓴다(기본 Qwen4-35B-A3B, preset `Qwen4 35B A3B`, LM Studio 문맥 131072). 모든 요청 본문에 그 `preset`을 싣는다(LM Studio는 API 요청에 모델 기본 preset을 적용하지 않는다). 그 preset이 LM Studio에 없으면 싣지 않는다(없는 preset은 요청이 거절된다).
- **운영**: 개발자 MacBook Pro에서 `pixelcorp on`(또는 `scripts/start-servers.sh start`)으로 실행한다.

---

## 6. 테스트와 검증
- 기능을 만들면 테스트도 함께 쓴다. 버그는 고치기 전에 실패하는 테스트를 먼저 쓴다.
- PR 전에 모두 통과해야 한다.
  - **프론트엔드**: `npm run lint`(경고 0건), `npm test -- --run`, `npm run build`, `npm run test:e2e`
  - **백엔드**: `cd agent-server && venv/bin/python -m pytest tests/`
  - **흐름을 바꿨으면 리허설**: `python3 scripts/rehearsal.py --name rehearsal-MMDD --items 3`(`docs/DEVELOPMENT.md`)

---

## 7. 문서
- 변경은 `CHANGELOG.md`에 기록한다. 옛 설계·실행 보고서는 Obsidian 볼트(`ihatediv 기록/`, `PixelCorp 기록/`)에 있다.
- `AGENTS.md`, `CHANGELOG.md`, `README.md`, `docs/`의 SETUP·USER-GUIDE·WORKFLOW·ARCHITECTURE·API·DEVELOPMENT를 최신으로 유지한다. 같은 내용은 한 문서에만 쓰고 링크한다(설정 값은 SETUP, 화면 사용법은 USER-GUIDE, 흐름 규칙은 WORKFLOW).
- 문서는 짧게 쓴다. 취소선과 지난 경위는 쓰지 않고, 필요 없어진 내용은 지운다.
- 에이전트 지침은 `agent-server/skills/development/SKILL.md`에 둔다. `## 지침`·`## 착수 질문 지침`·`## 규칙 문답 지침` 절이 그대로 system 프롬프트가 되므로 동작을 바꿀 때는 이 파일을 고친다(`## 개요`는 사람용).

---

## 8. 화면(UI) 규칙
- **제목·메타데이터**: 제목은 앱 이름 하나(`.env`의 `APP_NAME`, 없으면 프로젝트 폴더 이름. 화면은 `__APP_NAME__`, `index.html`은 `%APP_NAME%`로 넣고 코드에 이름을 박지 않는다, `frontend/appName.ts`·`agent-server/app_name.py`). 설명은 `index.html`과 `public/manifest.json`에서 같은 문구.
- **용어**: 화면·문서는 "우선순위" 대신 **중요도**(높음/보통/낮음). 라벨(`priority/*`)과 코드·API 이름(`priority`)은 그대로 둔다.
- **한 화면**: 현황판·지금 하는 일·착수 질문·칸반 보드. 맨 위에서 당겼다 놓으면(터치) 새로 읽는다(읽는 동안 `role="status"`).
- **헤더·현황판**: 헤더는 `sticky`. 보관한 목록이 없는 첫 방문은 이슈를 다 읽을 때까지 헤더 아래 전체에 불러오는 중 화면(`role="status"`)만 보인다. 현황판은 5칸(모바일도 한 줄), 숫자만, 0은 `-`. 칸을 누르면 보드의 그 단계(`stageAnchor`)로 150ms 스크롤(`services/scroll.ts`, 동작 줄이기면 바로 이동). 종료 칸은 저장소별로 접고 펼치며 기본은 접힘.
- **이슈 카드**: 순서는 서버 줄 순서와 같다. 멈춘 이슈는 빨간 테두리 **멈춤** 배지. 카드 윗부분을 끌어서 단계를 옮긴다(`@dnd-kit/react`, 터치는 길게 눌러 시작). 아래 **상세보기** 버튼으로 상세 창을 연다. 카드·칸·드래그 미리보기에 `border-radius`를 쓰지 않는다.
- **상세 창**: 등록 창과 같은 디자인(`border-2 border-crt-line bg-screen`, X 닫기). 제목("이슈: 저장소#번호")·단계(멈춤 사유)·소요 시간(단계별, 0인 구간 뺌)·상세 내용·디자인 QA(점수와 레퍼런스|완성 캡처)·진행 기록(PR 링크, 최근 코멘트 5개, 한국 시간, `GET /api/issue-activity`)·중요도 버튼·맨 아래 가로 전체 **닫기**. 숨은 표식(`<!-- -->`)과 백틱(`stripBackticks`)은 감춘다.
- **모달 공통**: `useModalFocus`로 초점 이동·가두기·`Escape`·복귀·뒤 화면 스크롤 잠금, `useBackToClose`로 뒤로가기에도 닫힌다.
- **중요도 배지**: 셋 다 `crt-fg` 한 색, 글자로 구분.
- **등록 창**: 탭은 **이슈 / 레파지토리**. 중요도 안내는 `aria-describedby`로 연결. 레파지토리 탭은 유형·화면 대상 라디오와 유형에 맞는 스택 칸이 차례로 나온다(순서·조건은 `services/projectForm.ts`, 기본값 Spring Boot·Gradle·컴포넌트 문서 넣지 않음). 컴포넌트 문서 말고 보이는 고르는 칸은 필수: 비면 그 fieldset에 오류(`aria-describedby`, 보기에 `aria-invalid`)와 첫 오류 칸으로 초점. **함께 넣는 도구**는 제목 하나 아래 목록으로 도구 이름(굵게)과 이유를 보인다. placeholder는 12px, 터치 기기 입력 글자는 16px.
- **토스트**: 이슈 등록 버튼과 같은 `min-h-14`(글이 길면 위로 늘어남)·`border-2`·`bg-screen`·`shadow-lg`. 둥근 모서리와 초록·빨강 배경을 쓰지 않는다.
- **이름 표기**: 이슈는 **저장소#번호**(`issueRef`). 화면의 저장소는 계정 이름을 뺀다(`displayRepo`), 데이터·API는 `owner/repo`.
- **설정**: 비서 바로 아래 톱니바퀴(`aria-label="설정"`, 테두리 없이 비서와 같은 크기, 평소 `crt-dim`에 얇은 선으로 튀지 않게, 누르는 영역 56px). 개발자의 모델(LM Studio에 설치된 대화 모델 목록에서 고르는 셀렉트, 임베딩 모델 제외)과 preset(LM Studio `config-presets`)을 고른다(`GET/PUT /api/settings`).
- **비서**: 좌측 하단 고정. 초록 명암 그림(`src/assets/secretary.png`)만 박스 없이 보인다. 알림을 누르면 그 위치로 스크롤하고 2초 강조(`.nav-target`, 이동 대상 id는 `services/format.ts`). 아직 아무도 맡지 않은 점검 심각·경고 항목은 `[점검]` 알림과 **이슈 등록** 버튼(`services/inspection.ts`). 긴급 알림은 답을 기다리는 착수 질문, 멈춘 이슈, 중요도 높음. 알림 종류([이상]·[긴급]·[병목]·[점검])와 개수 배지는 모두 프라이머리 색(`crt-fg`) 하나로 보이고 글자로 구분한다. 병목은 개발 45분, 착수·PR 감시·새 프로젝트 준비 30분부터이고, 보류한 이슈와 앞 차례를 기다리는 작업은 알리지 않는다. 알림 규칙은 `services/secretary.ts`의 순수 함수. 목록은 다시 누르기·`Escape`·바깥 누르기로 닫는다.
- **하단 고정 버튼**: 좌우 간격은 `left-4 sm:left-6 lg:left-8` / `right-4 sm:right-6 lg:right-8`. 누르는 영역 56px. `main`에 `pb-36`. 맨 위로 버튼은 스크롤을 내렸을 때만 이슈 등록 버튼 위에 같은 크기로.
- **지금 하는 일**: 현황판 아래 한 줄(`services/nowWorking.ts`, `GET /api/status`를 실시간 알림 때와 10초마다). 누르면 그 카드로 이동. 겹치면 모델 작업(착수·개발) → PR 수정 → 디자인 기준 작성 → 새 프로젝트 준비 → CI·리뷰 대기 → 쉬고 있음 순으로 앞선 하나만. 착수 질문은 이 줄에 나오지 않는다.
- **착수 질문 패널**: 답을 기다릴 때만. 이슈마다 `fieldset`, 보기는 라디오(44px), 추천을 미리 골라 둔다. 답한 뒤 안내는 5초만 보인다. 마지막 보기 **직접 입력**(500자)을 비우면 `aria-invalid`와 오류, 그 칸으로 초점(`components/KickoffPanel.tsx`).
- **실시간**: WebSocket은 `App`에서 한 번만 연다. 알림 속 변경은 먼저 적용하고 뒤에서 전체를 다시 읽는다. 재연결되거나 탭으로 돌아오면 다시 읽는다. "연결 끊김"은 재시도 10번을 모두 실패한 뒤에만 보인다.
- **조회 실패**: 빈 화면 대신 안내와 **다시 시도**를 보인다. 읽지 못한 저장소(`failed_repos`)는 지난 카드를 남기고 알린다.
- **제목 단계**: 앱 이름 h1, 칸 이름 h2, 카드 제목 h3.
- **API 응답**은 Zod로 검증한다(`services/api.ts`, `services/wsMessages.ts`).

## 9. 운영 규칙 (자세한 방법은 `docs/DEVELOPMENT.md`, 설정 값은 `docs/SETUP.md`)
- **비밀값**: 토큰은 git 주소·명령·로그·코멘트에 남기지 않는다(`workspace.auth_env`, `redact.py`). 외부 도구에는 비밀값을 뺀 환경을 넘긴다.
- **노출**: 대시보드는 Tailscale **Serve(tailnet 전용)**로만 연다. Funnel과 GitHub 웹훅은 쓰지 않는다. 백엔드(8000)와 Caddy(8080)는 `127.0.0.1`에만 연다.
- **서버 실행**: `pixelcorp {on|off|restart|status|open|setup|logs}` 또는 `./scripts/start-servers.sh {start|stop|restart|status}`. stop·restart는 에이전트 작업 중이면 멈춘다(`--force`). 더블클릭 앱 `<앱 이름> on.app`은 `scripts/rebrand.sh`가 기기마다 만든다(저장소에 넣지 않음). 폴더 이름·`APP_NAME`이 바뀌면 서버 시작 때 그림·앱·명령 링크·자동 시작 경로를 자동으로 맞춘다(`docs/SETUP.md` 이름 바꾸기). macOS 전용.
- **이식성**: 경로·계정·접속 주소를 코드에 박지 않는다. 프로젝트 폴더는 스크립트 위치에서, 커밋 작성자는 `GITHUB_TOKEN` 계정에서 읽는다.
- **모델 설정 순서**: 설정 창(`agent-server/settings.json`) → `DEVELOPMENT_MODEL` → `AGENT_MODEL` → `DEFAULT_MODEL` → `settings.DEFAULT_MODEL`. preset은 설정 창 → `LLM_REQUIRED_PRESET` → `Qwen4 35B A3B`.
- **착수 답변**: 서버가 `## 💬 대표 답변` 코멘트를 남기고 착수를 이어 간다(`POST /api/kickoff/answer`, `approval.py`). 카드를 다른 칸으로 옮기면 기다리던 질문을 거두고 멈춤·보류 라벨도 지운다.
- **맥 알림**: 점검 심각 항목, 작업 멈춤, 착수 질문(90초 뒤에도 답이 없을 때), 다음 단계 시작과 완성(`mac_notify.py`, `MAC_NOTIFY=0`이면 끔, 같은 알림은 10분에 한 번).
- **자동 시작**: launchd가 로그인할 때와 2분마다 `scripts/watchdog.sh`로 서버·LM Studio·Docker(Colima)를 켠다(`scripts/install-autostart.sh`).
- **프로젝트 규칙 전달**: 에이전트마다 대상 저장소 루트의 `AGENTS.md`를 system 프롬프트에 넣는다(`AGENTS_MD_MAX_CHARS`, 기본 12000자).
- **새 프로젝트**: 레파지토리 탭 양식으로 저장소 생성 → 설정 → 뼈대(`scaffold.py`) → AGENTS.md → 기본 문서 → 디자인 기준(백엔드 유형은 건너뜀) → ROADMAP → 1단계 작업 이슈를 자동으로 진행한다(`project_flow.py`, `POST /api/projects`).
- **기존 저장소**: 처음 보는 저장소는 프로젝트 설정 양식으로 `AGENTS.md`를 채우고 프로젝트 문서를 작성한 뒤 첫 이슈를 시작한다(`ONBOARDING_AUTO=0`이면 끔). 처음 이슈를 등록한 저장소는 `known_repos.json`에 기억한다. PR에 CI가 없으면 개발자가 `.github/workflows/ci.yml`을 먼저 더한다.
