# 개발·운영 가이드 (DEVELOPMENT.md)

> 로컬 개발 환경, 협업 규칙, 테스트, 그리고 운영 기기에서 서버를 켜고 관리·롤백하는 방법입니다(옛 DEPLOYMENT.md를 합쳤습니다).
> 처음 설치하는 분은 [SETUP.md](SETUP.md), 설정 값 전체는 [SETUP.md의 설정 값 모음](SETUP.md#9-설정-값-모음)을 보세요.

## 1. 로컬 개발 환경 세팅

### 사전 요구사항
- macOS(Apple Silicon). 윈도우·리눅스는 지원하지 않는다
- Node.js 24 이상, Python 3.11 이상
- LM Studio 또는 Ollama (LLM 서버)
- Docker(이 맥은 colima): 개발 에이전트의 **푸시 전 검사**가 모델이 쓴 코드를 컨테이너 안에서만 돌린다. 개발 실행기도 Docker 안에서 돌므로 Docker가 꺼지면 개발이 멈춘다(프로젝트 생성은 시작 전에 거부). `pixelcorp status`로 Docker와 실행 이미지 2개를 확인하고, watchdog이 꺼진 Colima를 다시 켠다. colima는 홈 폴더만 컨테이너에 연결하므로 작업 폴더(`workspaces/`)는 홈 아래에 둔다

### 프론트엔드 (React + Vite)
```bash
cd frontend
npm install
npm run dev
```
개발 서버(`npm run dev`)는 `/api`, `/ws`를 백엔드로 프록시하며, API 인증용으로 `PIXELCORP_API_KEY` 환경변수를 읽는다.

### 에이전트 서버 (FastAPI)
```bash
cd agent-server
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# 환경 변수 설정 (맨 위 3줄: GITHUB_TOKEN, PIXELCORP_API_KEY, DEVELOPMENT_MODEL)
cp .env.example .env

# 서버 실행 (운영은 아래 6절의 pixelcorp on)
uvicorn main:app --reload
```
API 문서는 서버를 띄운 뒤 `http://localhost:8000/docs`(Swagger), `/redoc`에서 볼 수 있다.

### 에이전트 실행기 이미지
개발자(qwen)는 OpenCode를 Docker 안에서 돌린다. 화면 작업과 디자인 기준(`DESIGN.md`) 작성은 브라우저가 든 이미지에서, 나머지는 개발 이미지에서 돈다. Docker가 꺼졌거나 이미지가 없으면 옛 방식으로 넘어가지 않고 멈추고 알린다. 옛 방식(파일 전체를 한 번에 씀)은 `AGENT_RUNNER=0`으로 일부러 끈 경우에만 쓴다. `setup.sh`가 이미지를 만들어 주며, 직접 만들려면:
```bash
cd agent-server/agent_runner
docker build -t pixelcorp-agent:2.5.1-jdk21 .                 # 개발자: node 22 + JDK 21 + OpenCode 2.5.1
docker build -t pixelcorp-designer:2.5.1-jdk21 designer/      # 화면 작업용: Playwright + JDK 21 + OpenCode + playwright-mcp
```
- LM Studio는 컨테이너에서 `http://host.docker.internal:1234/v1`로 닿는다(`AGENT_LLM_URL`). 실행기 관련 설정(`AGENT_*`, `DESIGNER_*`)은 [SETUP.md의 설정 값 모음](SETUP.md#9-설정-값-모음)에 있다.
- colima는 `colima start --memory 8 --disk 60`으로 둔다. 메모리를 크게 주면 LM Studio의 모델에 남는 메모리가 모자라 요청이 거절된다.
- 테스트(`conftest.py`)는 `AGENT_RUNNER=0`으로 실행기를 끈다.

### 리허설 (실제 흐름 끝까지 확인)
에이전트·서버 흐름을 바꾼 뒤에는 버리는 프로젝트로 등록부터 ROADMAP 작업 N개 완료까지 돌려 본다. 모델이 하나라 도는 동안 다른 프로젝트 작업은 멈춘다.
```bash
python3 scripts/rehearsal.py --name rehearsal-MMDD --items 3 --timeout-min 180   # --delete를 붙이면 끝난 뒤 테스트 저장소를 지운다
python3 scripts/rehearsal.py --name wavve-copy-4 --form 양식.json --until-stage 2 --timeout-min 360   # 양식 파일로 만들고, 1단계 작업을 마쳐 2단계를 등록할 때까지 (v4.1.3). GitHub 조회는 2분마다(`--interval`, 바뀐 이슈의 코멘트만 다시 읽음)
```
단계별 시각·걸린 시간·모델 수정 횟수를 `agent-server/logs/rehearsal-<이름>.md`에 남긴다. 멈춤 표시(멈췄어요·실행하지 못했어요)가 보이면 바로 끝낸다. 기획자의 착수 질문에는 추천 보기로 자동 답한다(직접 답하려면 `--no-auto-answer`).

## 2. Git 브랜치·커밋·릴리스

### 브랜치 전략
- `main`: 운영 브랜치 (직접 Push 금지)
- `feat/<기능명>`, `fix/<버그명>`, `docs/<작업명>`, `chore/<작업명>` 등 작업 브랜치에서 PR을 올린다

### 커밋 메시지 (Conventional Commits)
- `feat:` 새로운 기능 추가
- `fix:` 버그 수정
- `refactor:` 기능 변경 없는 코드 구조 개선
- `test:` 테스트 코드 추가 및 수정
- `docs:` 문서 수정
- `chore:` 패키지 매니저, CI/CD, 기타 설정 변경

### 버전과 릴리스
- 버전은 `frontend/package.json`(+ lock, `npm version X --no-git-tag-version`)과 `CHANGELOG.md`에 함께 올린다. 기능 추가는 부 버전, 버그 수정·문서는 수 버전
- 작업 기록은 `CHANGELOG.md`에 남긴다(v3.3.4까지의 옛 WBS는 Obsidian 볼트 `ihatediv 기록/`에 보관)
- `./scripts/ship.sh <브랜치> <버전>`이 CI 확인 → squash 병합 → main 최신화 → 그 버전 절로 GitHub 릴리스까지 한다

## 3. 테스트 환경 및 실행 정책

### 프론트엔드 (`frontend/`)
- **린트**: `npm run lint` (oxlint, 경고 0건 유지)
- **단위·컴포넌트 테스트**: `npm test -- --run` (Vitest + Testing Library, axe 접근성 포함)
- **타입·빌드 검증**: `npm run build` (`tsc -b && vite build`)
- **E2E**: `npm run test:e2e` (Playwright. 개발 서버를 스스로 띄우고 API는 테스트 안에서 가짜로 응답하므로 백엔드가 없어도 된다. 처음 한 번 `npx playwright install chromium`)

### 에이전트 서버 (`agent-server/`)
- **테스트**: `venv/bin/python -m pytest tests/` (pytest + pytest-asyncio). GitHub·LLM은 모킹하며, `Mock(spec=...)` 없이 만든 모킹은 존재하지 않는 메서드 호출을 잡지 못하므로 새 메서드를 부를 때는 실제 클래스에 있는지 확인한다.

### CI (`.github/workflows/ci.yml`)
PR마다 frontend(lint, 테스트, 빌드, E2E)와 backend(pytest) 잡이 돈다. 문서만 바뀐 PR은 `docs-only` 잡이 대신 통과한다.

## 4. PR(Pull Request) 체크리스트
- [ ] `npm run lint`, `npm test -- --run`, `npm run build`, `npm run test:e2e` 통과 확인
- [ ] `venv/bin/python -m pytest tests/` 통과 확인
- [ ] `CHANGELOG.md`와 `frontend/package.json`의 버전 갱신, 관련 문서 갱신
- [ ] 새 환경 변수를 넣었으면 `agent-server/.env.example`과 SETUP.md 설정 값 모음에 추가
- [ ] UI 변경 시 전/후 스크린샷 첨부
- [ ] 흐름을 바꿨으면 리허설(1절)

## 5. 자주 겪는 트러블슈팅

먼저 `pixelcorp status`를 본다. 증상별 해결은 [SETUP.md의 잘 안 될 때](SETUP.md#7-잘-안-될-때)에 있다.

### LLM 연결 오류
- **원인:** LM Studio 또는 Ollama 서버가 실행되지 않은 경우
- **해결:** `LLM_BASE_URL` 환경 변수 확인 및 LLM 서버 실행 상태 점검(`pixelcorp on`이 LM Studio 서버도 켠다)

### GitHub API 인증 실패
- **원인:** `GITHUB_TOKEN`이 만료되었거나 권한이 없는 경우
- **해결:** GitHub Personal Access Token(범위 `repo`, `workflow`) 재발급 후 `.env` 파일 업데이트

## 6. 운영 (서버 실행·노출·로그)

| 환경 | 실행 위치 | 용도 | 실행 |
| :--- | :--- | :--- | :--- |
| **Local** | 개발 머신 | 기능 개발 및 검증 | `npm run dev`, `uvicorn main:app --reload` |
| **Production** | 개발자 MacBook Pro | 실제 운영 | `pixelcorp on` |

### 처음 설정 (`scripts/setup.sh`)
도구 확인 → 파이썬·프런트엔드 패키지 설치 → `.env` 점검(비어 있으면 `PIXELCORP_API_KEY` 생성) → 실행 이미지 만들기 → LM Studio 서버 확인 → 서버 시작 → 상태 확인을 한 번에 하고, `pixelcorp` 명령을 `~/.local/bin`에 연결한다. 여러 번 실행해도 안전하지만 서버를 껐다 켜므로 에이전트가 작업 중일 때는 실행하지 않는다.

### 서버 시작·중지·상태
```bash
pixelcorp on        # = ./scripts/start-servers.sh start: Docker(Colima)·LM Studio 서버·백엔드(uvicorn)·프론트엔드 빌드·Caddy·Tailscale Serve
pixelcorp status    # 서버·Docker·실행 이미지·모델 이름 확인 (Funnel이 켜져 있으면 경고)
pixelcorp restart   # 코드를 바꾼 뒤 (프론트엔드도 다시 빌드)
pixelcorp off       # = stop
pixelcorp logs      # 백엔드 로그
pixelcorp open      # 브라우저로 대시보드 열기
```
- `stop`·`restart`는 에이전트가 실행 중이거나 대기열에 작업이 있으면 멈추고 그 작업을 알려 준다(`setup.sh`도 같음). 그래도 멈추려면 `--force`. 끊긴 작업과 PR 감시는 다시 켠 뒤 복구 순찰이 이어 간다.
- 화면만 바꿨으면 서버를 끄지 않고 `cd frontend && npm run build`로 다시 빌드해도 된다(Caddy가 `frontend/dist`를 바로 서빙).
- 더블클릭 실행 앱 `PixelCorp on.app`은 프로젝트 맨 위에 있다. 원본(`scripts/pixelcorp-on.applescript`)을 고치면 `scripts/install-launcher.sh`로 다시 만든다.
- `start-servers.sh`의 시작·중지는 `/tmp/pixelcorp-servers.lock`으로 한 번에 하나만 한다.

### 노출: Tailscale Serve (tailnet 전용)
인터넷 공개(Funnel)는 쓰지 않는다. `start`가 `tailscale funnel reset` 후 `tailscale serve --bg 8080`을 실행해 Tailscale에 로그인한 기기에서만 접속된다. 주소는 `tailscale serve status`(또는 `pixelcorp on`의 안내)로 확인하고, 이 맥에서는 `http://127.0.0.1:8080/`으로 연다. 백엔드(8000)와 Caddy(8080)는 `127.0.0.1`로만 연다. GitHub 웹훅은 쓰지 않는다(v3.0.0에서 코드도 없앰).

**라우팅 구조** (Caddy :8080):
- `/api/*` → localhost:8000 (백엔드, `X-API-Key` 주입)
- `/ws`, `/ws/*` → localhost:8000 (WebSocket)
- 그 외 → `frontend/dist` (SPA 폴백 포함)

### 로그 (`logs/`)
| 파일 | 내용 |
| :--- | :--- |
| `backend.log` | 백엔드(uvicorn)와 에이전트 로그 |
| `build.log` | 프런트엔드 빌드 |
| `caddy.log` | Caddy |
| `tailscale.log` | Tailscale Serve 설정 |
| `watchdog.log` | 자동 시작·재시작 감시 |
| `agent-server/logs/agent_server.log` | 같은 백엔드 로그의 구조화(JSON 줄) 사본. 검색·집계용 (`LOG_FILE`) |
| `agent-server/logs/agent-runs/` | OpenCode 실행 기록 (`AGENT_RUN_LOGS`) |

### 자동 시작·재시작 감시
launchd가 로그인할 때와 2분마다 `scripts/watchdog.sh`를 실행한다. 백엔드(8000 `/`, 외부 서비스를 부르지 않는 주소)나 대시보드(8080)가 응답하지 않으면 `start-servers.sh restart --force`로 다시 켜고(`/health`는 GitHub·LM Studio가 비정상이면 503이라 재시작 기준으로 쓰지 않는다. 쓰면 한도에 걸릴 때마다 작업이 끊긴다, 2026-12-22), `stop`은 10초 안에 안 꺼지는 서버를 강제로 끈다. LM Studio 서버나 Docker(Colima)가 꺼져 있으면 켠다. 재부팅 뒤 자동 시작과 서버가 죽었을 때의 재시작을 함께 맡는다.

프로젝트가 `~/Documents` 아래라 macOS 폴더 접근 제한이 있으므로 먼저 **시스템 설정 > 개인정보 보호 및 보안 > 전체 디스크 접근 권한**에 `/bin/bash`를 추가한다(`+` 버튼, `Cmd+Shift+G`로 `/bin/bash` 입력). 그다음:
```bash
./scripts/install-autostart.sh          # 등록 (예전 com.pixelcorp.servers가 있으면 함께 지움)
./scripts/install-autostart.sh --remove # 해제
tail -f logs/watchdog.log               # 확인
```
`logs/watchdog.launchd.log`에 `Operation not permitted`가 보이면 권한이 아직 없는 것이다. 감시 스크립트는 서버를 띄우고 바로 끝나므로 launchd 설정에 `AbandonProcessGroup`을 켜 둔다(끄면 launchd가 띄운 서버까지 함께 종료한다). 감시는 서버 잠금(`/tmp/pixelcorp-servers.lock`)이 있으면 그 회차를 건너뛴다.

### 모델과 preset
기획자와 개발자가 같은 모델(`DEVELOPMENT_MODEL`, 지금은 qwen4-35b-a3b)을 쓰므로 단계가 바뀌어도 모델을 바꿔 올리지 않는다(예전 gemma↔qwen 교체는 작업마다 30초~1분). 이 운영 기기에서 LM Studio에 한 번 해 둔 것:
1. 모델을 문맥 131072로 적재되게 둔다
2. 그 모델의 **기본 preset을 `Qwen4 35B A3B`**로 지정한다(My Models → 모델 설정 → preset). 이 preset은 추론 설정(temperature 0.6, top_p 0.95, top_k 20, presence penalty 1.5, 생각 길이 상한 1024토큰)이라 `lms load`로는 고를 수 없다

v3.1.0부터 preset 확인은 선택이다: `.env`에 `LLM_REQUIRED_PRESET`을 적은 경우에만 확인하고 요청에 싣는다(적지 않으면 모델 이름만 바꿔 바로 쓸 수 있다). 이 운영 기기는 `LLM_REQUIRED_PRESET=Qwen4 35B A3B`를 적어 두었다. 값을 적으면 서버는 모델을 쓰기 전에 기본 preset이 그 이름인지 확인하고, 아니면 작업을 멈추고 이슈 코멘트·맥 알림으로 알린다. 다만 LM Studio는 모델 기본 preset을 API 요청에 적용하지 않으므로(2026-12-17 실측: preset 시스템 프롬프트에 넣은 표식이 기본 preset 지정만으로는 응답에 안 나오고, 요청 본문에 `"preset"`을 넣으면 나옴), 서버(`llm/client.py`)와 OpenCode(`opencode.json`의 `extraBody`)가 모든 요청 본문에 `"preset": "Qwen4 35B A3B"`를 싣고 temperature는 따로 보내지 않는다.

### API 인증
`/api/*`는 `X-API-Key` 헤더가 필요하다(서버 `.env`의 `PIXELCORP_API_KEY`, 없으면 모든 API가 503). 운영에서는 Caddy가 붙이므로 브라우저는 키를 모른다. 자세한 내용은 [API.md](API.md#인증).
```bash
curl -H "X-API-Key: your-secret-key" http://localhost:8000/api/issues
```

## 7. 배포 전 체크리스트와 긴급 롤백

### 배포 전 최종 체크리스트
- [ ] 새로 추가한 환경 변수가 운영 `.env`에 들어갔는가?
- [ ] `CHANGELOG.md`에 주요 변경 사항을 기록했는가?

### 긴급 롤백(Rollback) 절차
1. 배포 직후 치명적 오류(서버 시작 실패, 핵심 기능 불가)를 감지하면 즉시 롤백을 결정한다.
2. **Git 기반 롤백:** 문제가 된 커밋을 `git revert <commit-hash>`로 되돌린 PR을 `main`에 병합한다.
3. **서비스 재시작:** `pixelcorp restart`로 재기동한다(프론트엔드도 다시 빌드됨). 에이전트가 작업 중이면 멈추고 알려 준다(`--force`로 넘김).
4. 롤백을 마친 뒤 장애 원인을 기록한다.
