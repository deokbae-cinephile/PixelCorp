# 개발·운영 가이드

개발 환경, 테스트, 릴리스, 그리고 운영 기기에서 서버를 켜고 관리하는 방법이다. 처음 설치는 [SETUP.md](SETUP.md), 설정 값은 [SETUP.md의 설정 값 모음](SETUP.md#9-설정-값-모음)에 있다.

## 1. 개발 환경

- macOS(Apple Silicon), Node.js 24 이상, Python 3.11 이상(CI는 3.15), LM Studio, Docker(Colima)
- Colima는 홈 폴더만 컨테이너에 연결하므로 작업 폴더(`workspaces/`)는 홈 아래에 둔다. `colima start --memory 8 --disk 60`(메모리를 크게 주면 LM Studio 모델에 남는 메모리가 모자란다).

```bash
# 화면 (개발 서버는 /api·/ws를 백엔드로 넘기고 PIXELCORP_API_KEY 환경변수로 키를 붙인다)
cd frontend && npm install && npm run dev

# 서버
cd agent-server
python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt
cp .env.example .env        # 맨 위 3줄: GITHUB_TOKEN, PIXELCORP_API_KEY, DEVELOPMENT_MODEL
uvicorn main:app --reload   # API 문서: http://localhost:8000/docs
```

### 실행 이미지
개발자는 OpenCode를 Docker 안에서 돌린다. 화면 작업과 디자인 기준 작성은 브라우저 이미지, 나머지는 개발 이미지에서 돈다. `setup.sh`가 만들고, 이미지 라벨(`pixelcorp.dockerfile-sha256`)에 적은 Dockerfile 해시가 지금 파일과 다르면 다시 만든다. 직접 만들려면:
```bash
cd agent-server/agent_runner
docker build -t pixelcorp-agent:2.5.1-jdk21 .              # node 22 + JDK 21 + bun 1.5.0 + OpenCode 2.5.1 + Playwright Chromium
docker build -t pixelcorp-designer:2.5.1-jdk21 designer/   # Playwright + JDK 21 + bun 1.5.0 + OpenCode + playwright-mcp
```
개발 실행과 푸시 전 검사 컨테이너는 패키지 캐시(pnpm 저장소·npm·yarn·Gradle·Maven·corepack)를 Docker 볼륨 `pixelcorp-*`으로 이어 쓴다. pnpm 저장소는 작업 폴더와 파일 시스템이 달라 하드링크가 안 되므로 위치를 못 박고 복사로 가져온다(`local_check.CACHE_ENV`).

### 리허설
흐름을 바꾼 뒤에는 버리는 프로젝트로 실제로 끝까지 돌려 본다. 모델이 하나라 도는 동안 다른 작업은 늦어진다.
```bash
python3 scripts/rehearsal.py --name rehearsal-MMDD --items 3 --timeout-min 180              # 앞 작업 3개 완료까지
python3 scripts/rehearsal.py --name 이름 --form 양식.json --until-stage 2 --timeout-min 360  # 1단계를 마쳐 2단계를 등록할 때까지
```
- `--form` 레파지토리 양식 JSON, `--interval` GitHub 조회 간격(기본 120초, 바뀐 이슈의 코멘트만 다시 읽음), `--delete` 끝나면 저장소와 작업 폴더 삭제, `--no-auto-answer` 착수 질문에 직접 답함(기본은 추천 보기로 자동 답).
- 기록은 `agent-server/logs/rehearsal-<이름>.md`. 이슈가 멈춰도(`status/stopped`·멈춤 코멘트) 진행 기록과 착수 질문 자동 답변을 이어 가고, 같은 멈춤이 `--stop-grace-min`(기본 30분) 넘게 그대로일 때만 끝낸다.
- 2시간이 넘게 걸리면 `nohup`으로 띄운다. 조회 간격을 짧게 하지 않는다(GitHub 요청 한도를 넘기면 계정이 제한될 수 있다).

## 2. 브랜치·커밋·릴리스

- `main`에 직접 커밋하지 않는다. `feat/`·`fix/`·`docs/`·`chore/` 브랜치에서 PR을 올린다.
- 커밋은 Conventional Commits(`feat:`·`fix:`·`refactor:`·`test:`·`docs:`·`chore:`)로 쓴다.
- 버전은 `frontend/package.json`(`npm version X --no-git-tag-version`)과 `CHANGELOG.md`에 함께 올린다. 기능은 부 버전, 버그 수정·문서는 수 버전.
- PR을 올리면 `@coderabbitai review` 코멘트로 CodeRabbit 리뷰를 요청한다(별 10개 미만 공개 저장소라 자동 리뷰가 없다). 맞는 지적은 반영해 다시 푸시한다.
- `./scripts/ship.sh <브랜치> <버전>`이 CI 확인(통과한 필수 검사가 1개 이상, 실패·진행 중·취소·조회 실패는 거부) → CodeRabbit 리뷰 확인(리뷰가 있거나 지적이 없어 CodeRabbit 검사만 통과했으면 인정, 아니면 병합 거부) → PR 내용 검사(머리 커밋에 심볼릭 링크·`venv`·`node_modules`가 있으면 거부, 지우는 PR은 통과) → 확인한 머리 커밋으로 squash 병합 → main 최신화 → 그 버전 절로 GitHub 릴리스 → 버전 백업까지 한다(원래 폴더의 main 체크아웃에서 돌린다).
- **버전 백업**: `agent-server/.env`에 `RELEASE_BACKUP_SCRIPT=백업 스크립트 경로`를 적으면 릴리스 직후 그 스크립트를 돌린다(경로는 기기마다 달라 코드에 두지 않음, 비우면 건너뜀). 이 맥은 `~/Documents/Archive/Backup/backup.sh`로, 태그마다 소스와 릴리스 노트를 `~/Documents/Archive/Backup/<저장소>/<태그>/`에 받고 이미 받은 태그는 건너뛴다(매일 자동 실행도 따로 돈다).

## 3. 테스트

| 대상 | 명령 |
|---|---|
| 화면 린트 | `npm run lint`(oxlint, 경고 0건) |
| 화면 테스트 | `npm test -- --run`(Vitest + Testing Library + axe) |
| 화면 빌드 | `npm run build`(`tsc -b && vite build`) |
| E2E | `npm run test:e2e`(Playwright, API는 테스트 안에서 가짜 응답. 처음 한 번 `npx playwright install chromium`) |
| 서버 | `cd agent-server && venv/bin/python -m pytest tests/`(GitHub·LLM은 모킹) |

테스트는 이 맥의 LM Studio·preset·`.env`·폴더 이름에 기대지 않는다(`tests/conftest.py`가 `APP_NAME`과 빈 preset 폴더로 고정한다). 이 맥에서만 통과하고 CI에서 실패하는 테스트를 만들지 않는다.

CI(`.github/workflows/ci.yml`)는 PR마다(문서만 바뀐 PR도) `frontend`·`backend` 잡을 돌린다. `docs-only` 잡은 늘 통과하는 자리 표시다.

**PR 체크리스트**: 위 검사 통과, `CHANGELOG.md`·버전·관련 문서 갱신, 새 환경변수는 `.env.example`과 SETUP 설정 값 모음에 추가, 흐름을 바꿨으면 리허설.

## 4. 운영

### 서버 켜기·끄기
```bash
pixelcorp on       # Docker(Colima)·LM Studio 서버·백엔드·화면 빌드·Caddy·Tailscale Serve
pixelcorp status   # 서버·Docker·실행 이미지·모델 이름 확인
pixelcorp restart  # 코드를 바꾼 뒤(화면도 다시 빌드)
pixelcorp off
pixelcorp logs
pixelcorp open
```
- `stop`·`restart`는 에이전트가 작업 중이면 멈추지 않고 그 작업을 알려 준다. 그래도 하려면 `--force`(끊긴 작업은 복구 순찰이 이어 간다). PR 감시나 병합 뒤 처리만 남았으면 막지 않고 알려만 준다. `stop`은 10초 안에 꺼지지 않는 서버를 강제로 끈다. `stop`(`pixelcorp off`)은 `logs/.stopped`를 남겨 `start`(`restart`·`pixelcorp on`)까지 자동 재시작을 막는다. `setup.sh`는 `--force`가 없고, 작업 중이면 서버를 다시 켜지 않고 경고만 하므로 끝난 뒤 다시 실행한다.
- `start`는 `agent-server/venv/bin/python`이 없거나, 화면 빌드가 실패하거나, 백엔드가 20초 안에 응답하지 않으면 ✅ 대신 ❌를 보이고 0이 아닌 값으로 끝난다.
- 받아 온 뒤(`git pull`)에는 `./scripts/setup.sh`를 다시 실행해 갱신한다(바뀐 파이썬 패키지, `package-lock.json`이 바뀌었으면 `npm ci`, Dockerfile이 바뀌었으면 실행 이미지).
- 작업용 worktree에서는 `venv`·`node_modules`를 원래 폴더로 심볼릭 링크로 만들지 않는다(링크가 커밋되거나 원래 폴더의 환경을 고치게 된다). 테스트는 원래 폴더의 파이썬을 경로로 직접 부르거나 worktree에 새로 만든다. `ship.sh`는 링크·`venv`·`node_modules`가 든 PR을 병합하지 않는다.
- 화면만 바꿨으면 `cd frontend && npm run build`만 하면 된다(Caddy가 `frontend/dist`를 바로 서빙).
- 더블클릭 앱 `<앱 이름> on.app`은 저장소에 넣지 않고 `scripts/rebrand.sh`가 기기마다 만든다(서버 시작·`setup.sh` 때). 원본 `scripts/pixelcorp-on.applescript`(안내 창 이름 자리는 `__APP_NAME__`)를 고쳤으면 `scripts/install-launcher.sh`로 다시 만든다.
- 앱 이름은 `APP_NAME` → 프로젝트 폴더 이름 순서로 서버(`app_name.py`)·화면 빌드(`appName.ts`)·스크립트가 같은 규칙으로 읽는다. 테스트는 `APP_NAME=PixelCorp`로 고정한다(작업용 worktree는 폴더 이름이 달라서). 그림은 `frontend/scripts/brand-images.mjs`가 Playwright로 그린다.

### 노출
Tailscale **Serve(tailnet 전용)**만 쓰고 Funnel(인터넷 공개)은 쓰지 않는다. 백엔드(8000)와 Caddy(8080)는 `127.0.0.1`에만 열린다. Caddy는 `/api/*`에 `X-API-Key`를 붙여 백엔드로, `/ws`는 백엔드로, 나머지는 `frontend/dist`로 보낸다.

### 로그 (`logs/`)
| 파일 | 내용 |
|---|---|
| `backend.log` | 백엔드 |
| `build.log` | 화면 빌드 |
| `caddy.log`, `tailscale.log` | Caddy, Tailscale Serve |
| `watchdog.log` | 자동 시작·재시작 |
| `agent-server/logs/agent_server.log` | 구조화 로그(JSON 줄) |
| `agent-server/logs/agent-runs/` | OpenCode 실행 기록(컨테이너가 뜨지 못한 까닭도 남음, 30일 지나면 지움) |

로그와 오류 코멘트에서는 GitHub 토큰을 `***`로 가린다(`redact.py`). git에는 토큰을 주소가 아니라 명령마다 환경변수 헤더로 넘겨(`workspace.auth_env`, github.com에만) `.git/config`에 남지 않는다.

### 자동 시작·재시작
launchd(`com.pixelcorp.watchdog`)가 로그인할 때와 2분마다 `scripts/watchdog.sh`를 돌린다. 백엔드 `/`(외부 서비스를 부르지 않는 주소)가 응답하지 않으면 `restart --force`로 다시 켜고, 백엔드는 살아 있고 대시보드만 응답하지 않으면 진행 중 작업을 끊지 않게 Caddy만 다시 켜고, 8080을 다시 확인해 응답이 없으면 실패로 센다. `venv`가 없으면 재시작하지 않고, 3번 연속 실패하면 맥 알림을 한 번 띄운다(`logs/watchdog.failures`, `MAC_NOTIFY=0`이면 끔). LM Studio 서버나 Colima가 꺼져 있으면 켠다. `logs/.stopped`(일부러 끔 표시)가 있으면 아무것도 켜지 않는다. `/health`는 GitHub·LM Studio 상태까지 보므로 재시작 기준으로 쓰지 않는다.

먼저 **시스템 설정 → 개인정보 보호 및 보안 → 전체 디스크 접근 권한**에 `/bin/bash`를 추가한다(프로젝트가 `~/Documents` 아래라서).
```bash
./scripts/install-autostart.sh           # 등록
./scripts/install-autostart.sh --remove  # 해제
tail -f logs/watchdog.log
```
`logs/watchdog.launchd.log`에 `Operation not permitted`가 보이면 권한이 아직 없다.

### 모델과 preset
- 개발자의 모델·preset은 대시보드 설정 창에서 고르고(`agent-server/settings.json`), 고르지 않으면 `.env`를 따른다.
- LM Studio는 모델 기본 preset을 API 요청에 적용하지 않는다. 그래서 서버(`llm/client.py`)와 OpenCode(`opencode.json`의 `extraBody`)가 모든 요청 본문에 그 preset을 싣고, preset을 쓰면 temperature는 보내지 않는다.
- LM Studio는 없는 preset을 받으면 요청을 거절하므로(`Cannot find preset`), 그 preset이 `~/.lmstudio/config-presets/`에 있을 때만 싣는다(`settings.request_preset`). 없으면 preset 없이 temperature를 보낸다.
- 운영 기기의 preset `Qwen4 35B A3B`: temperature 0.6, top_p 0.95, top_k 20, presence penalty 1.5, 생각 길이 상한 1024토큰. 모델은 문맥 131072로 적재한다.

### GitHub 요청 한도
서버 토큰은 시간당 5,000회다. 한도에 걸리면 서버는 기다리지 않고 그 요청만 실패로 돌려주며, 남은 한도가 10% 아래면 `agent_server.log`에 경고한다. 리허설·스크립트로 GitHub을 자주 조회하지 않는다.

### 긴급 롤백
1. 문제 커밋을 `git revert <hash>`로 되돌린 PR을 병합한다.
2. `pixelcorp restart`(작업 중이면 `--force`).
3. 원인을 기록한다.
