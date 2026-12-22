# 설치 안내

PixelCorp를 처음 받아 내 맥에서 돌리는 방법이에요. **macOS(Apple Silicon)에서만** 돌아가요. 위에서부터 차례로 따라 하면 돼요.

## 0. 준비물

| 준비물 | 용도 |
|---|---|
| 맥 (Apple Silicon) | AI 모델을 내 컴퓨터에서 돌려요(메모리는 모델 크기보다 넉넉하게) |
| [Homebrew](https://brew.sh) | 프로그램 설치 |
| [LM Studio](https://lmstudio.ai) | 모델을 받아 돌리는 앱. **모델을 하나 받아 두세요**(도구 호출을 지원하는 코딩 모델, 확인한 모델은 `qwen4-35b-a3b`) |
| Docker | AI가 코드를 고치는 안전한 작업 공간(Docker Desktop 또는 Colima) |
| GitHub 계정과 토큰 | 저장소를 만들고 코드를 올려요 |
| [CodeRabbit](https://github.com/apps/coderabbitai) | 코드 리뷰 GitHub 앱. 내 계정의 모든 저장소에 설치해 주세요(공개 저장소는 무료) |

## 1. 프로그램 설치

```bash
brew install python node caddy git docker colima
colima start
```

- Docker Desktop을 쓰면 `docker colima`는 빼고 Docker Desktop만 켜 두면 돼요.
- Node.js 24 이상, Python 3.11 이상이 필요해요.
- LM Studio 앱을 한 번 실행해 두세요(`lms` 명령이 생겨요).
- **(선택) 추론 preset 만들기**: LM Studio에서 preset을 새로 만들어 이름을 `Qwen4 35B A3B`로 저장하면 그 값으로 돌아요. 권장 값은 temperature 0.6, top_p 0.95, top_k 20, presence penalty 1.5, 생각 길이 상한 1024토큰이에요. 만들지 않아도 돌아요(그 이름의 preset이 없으면 서버가 preset 없이 모델 기본 설정과 temperature 0.7로 보내요). 다른 이름으로 만들었다면 대시보드 설정 창에서 고르면 돼요.

## 2. GitHub 토큰 만들기

<https://github.com/settings/tokens>에서 **Generate new token (classic)** → 범위 **`repo`**, **`workflow`**(리허설 저장소를 지우려면 `delete_repo`도) → 만든 토큰을 복사해요. 토큰은 비밀번호와 같아요.

## 3. 받고 설정하기

```bash
git clone https://github.com/deokbae-cinephile/PixelCorp.git
cd PixelCorp
./scripts/setup.sh
```

처음에는 `agent-server/.env`가 만들어지고 "GITHUB_TOKEN이 비어 있습니다" 같은 안내가 나와요. `open -e agent-server/.env`로 열어 맨 위 두 줄을 적어요.

```bash
GITHUB_TOKEN=ghp_복사한_토큰
DEVELOPMENT_MODEL=LM_Studio의_모델_이름
```

- 모델 이름은 설정 스크립트가 보여 주는 목록의 이름을 **그대로** 적어요. 이 한 줄이 기획자·디자이너·개발자 모두의 기본 모델이에요.
- `PIXELCORP_API_KEY`는 설정 스크립트가 만들어 넣어요.

저장한 뒤 `./scripts/setup.sh`를 한 번 더 돌려 **"🎉 설정 완료"**가 나오면 끝이에요. 처음에는 Docker 이미지를 만드느라 몇 분 걸려요.

## 4. 켜고 쓰기

| 명령 | 하는 일 |
|---|---|
| `pixelcorp on` | Docker·LM Studio 서버·백엔드·화면·Caddy(·Tailscale)를 모두 켜요. 켜져 있으면 상태만 보여요 |
| `pixelcorp off` / `restart` | 끄기 / 다시 켜기(에이전트가 작업 중이면 멈추지 않아요, 그래도 하려면 `--force`) |
| `pixelcorp status` | 상태 보기(전부 ✅면 정상) |
| `pixelcorp open` | 대시보드 열기(<http://127.0.0.1:8080>) |
| `pixelcorp logs` | 서버 로그 |

명령을 못 찾으면 `./scripts/pixelcorp on`처럼 쓰거나, 설정 스크립트가 알려 준 `PATH` 줄을 `~/.zshrc`에 넣어요. 터미널 없이 켜려면 프로젝트 폴더의 **<이름> on** 앱(처음 켤 때 자동으로 생겨요)을 더블클릭해요(처음에 "터미널 제어"를 허용).

### 첫 프로젝트 만들기

1. 오른쪽 아래 **+** → **레파지토리** 탭을 눌러요.
2. 저장소 이름, 프로젝트 유형·화면 대상·기술 스택, 서비스 설명, 주요 기능, 디자인 레퍼런스 주소를 넣고 **레파지토리 만들기**를 눌러요.
3. 기다리면 서버가 저장소를 만들고 계획을 세워 작업을 하나씩 진행해요. 위쪽에 **착수 질문**이 뜨면 보기를 골라 답해요.

이미 있는 저장소에 일을 맡기려면 **이슈** 탭에서 저장소를 고르고 할 일을 적어요. 작업 하나에 보통 20~50분 걸려요.

## 5. 모델 바꾸기

- **모두 바꾸기**: LM Studio에서 모델을 받고 `.env`의 `DEVELOPMENT_MODEL`을 바꾼 뒤 `pixelcorp restart`. `pixelcorp status`에 "✅ 모델 ○○: LM Studio에 있음"이 보이면 돼요.
- **역할마다 다르게**: 대시보드 왼쪽 아래 비서 밑의 **설정**(톱니바퀴)에서 기획자·디자이너·개발자의 모델과 preset을 LM Studio에 설치된 목록 중 골라요. 다음 작업부터 적용되고, 설정 창에서 저장한 값이 `.env`보다 먼저예요(그래서 저장한 뒤에는 `.env`를 바꿔도 그 역할은 그대로예요).
- **문맥 길이**: LM Studio에서 그 모델의 문맥 길이를 넉넉하게(권장 131072) 잡아 주세요. 부족하면 `.env`의 `AGENT_CONTEXT_TOKENS`를 모델 문맥보다 작게 적어요.

## 6. 잘 안 될 때

먼저 `pixelcorp status`에서 ❌·⚠️ 줄을 보세요.

| 증상 | 해결 |
|---|---|
| `❌ Docker: 연결 안 됨` | `colima start`(또는 Docker Desktop 켜기) |
| `❌ 실행 이미지 … 없음` | `./scripts/setup.sh` 다시 실행 |
| `❌ 모델 …: LM Studio에 없음` | 함께 나온 목록의 이름으로 `DEVELOPMENT_MODEL`을 고치고 `pixelcorp restart` |
| `ℹ️ preset …: LM Studio에 없음` | 문제는 아니에요(모델 기본 설정으로 돌아요). 권장 값으로 돌리려면 1절의 preset을 만들어요 |
| `⚠️ LM Studio 서버가 꺼져 있어…` | `pixelcorp on`. 안 되면 LM Studio 앱을 한 번 실행 |
| 화면이 안 열려요 | `pixelcorp on` 후 `pixelcorp status` |
| 카드에 빨간 **멈춤** | 상세보기에서 사유를 읽고 해결한 뒤 **다시 진행** |
| PR 감시가 리뷰를 기다리다 멈춤 | 계정에 CodeRabbit 앱이 이 저장소까지 설치됐는지 확인 후 **다시 진행** |
| 이슈에 "실행하지 못했어요" | 코멘트의 사유 확인. 토큰 범위(`repo`, `workflow`) 확인 |
| 맥 알림이 안 떠요 | 시스템 설정 → 알림 → "스크립트 편집기" 허용 |

## 7. 선택 설정

- **다른 기기에서 접속**: [Tailscale](https://tailscale.com)에 로그인하면 `pixelcorp on`이 tailnet 주소도 알려 줘요(인터넷에 공개되지 않아요).
- **자동 시작**: `./scripts/install-autostart.sh`를 한 번 실행하면 로그인할 때와 2분마다 꺼진 서버·LM Studio를 다시 켜요([DEVELOPMENT.md](DEVELOPMENT.md#자동-시작재시작)).
- **모델 미리 올려 두기**: `.env`에 `KEEP_MODELS_LOADED=1`(첫 작업 대기가 줄고 메모리를 계속 써요).

### 이름 바꾸기 (회사명·서비스명)

화면에 보이는 이름은 **프로젝트 폴더 이름**을 따라요. 폴더 이름을 바꾸고 다시 켜면(`./scripts/pixelcorp on`, 더블클릭 앱, `./scripts/setup.sh` 중 아무거나) 나머지는 자동으로 바뀌어요.

- **바뀌는 것**: 화면 헤더 로고·탭 제목·공유 정보·앱 설치 이름, 파비콘·로고·공유 이미지(같은 글꼴로 새로 그림), 더블클릭 앱 이름(`<이름> on.app`), 맥 알림 제목, 서버 이름, 새 프로젝트에 남기는 "○○가 만듦" 문구
- **함께 바로잡는 것**: 실행 명령 연결(`~/.local/bin/pixelcorp`)과 자동 시작 등록이 옛 폴더를 가리키면 새 폴더로 다시 걸어요
- **바뀌지 않는 것**: 실행 명령 `pixelcorp`, Docker 이미지, 환경변수 이름(`PIXELCORP_API_KEY` 등) 같은 기술 이름. 바꾸면 기존 설정이 깨져요
- **폴더 이름과 다르게 하려면**: `agent-server/.env`에 `APP_NAME=원하는 이름`(띄어쓰기·한글 가능)을 적고 다시 켜요. 이 값이 폴더 이름보다 먼저예요
- 그림을 처음 그릴 때 브라우저(Chromium)를 한 번 받아요(몇 분). 이름이 같으면 다시 그리지 않아요(`frontend/public/.brand-name`에 마지막 이름을 남김). 직접 다시 그리려면 `cd frontend && node scripts/brand-images.mjs --force`

## 8. 한 장 요약

```bash
brew install python node caddy git docker colima && colima start
# LM Studio 설치 → 한 번 실행 → 모델 받기
git clone https://github.com/deokbae-cinephile/PixelCorp.git && cd PixelCorp
./scripts/setup.sh
open -e agent-server/.env      # GITHUB_TOKEN, DEVELOPMENT_MODEL 적기
./scripts/setup.sh             # "🎉 설정 완료"
pixelcorp on && pixelcorp open
```

## 9. 설정 값 모음

`agent-server/.env`에 적어요. 꼭 적을 것은 맨 위 세 줄이고, 나머지는 필요할 때만. 바꾼 뒤에는 `pixelcorp restart`. 이 표에 없는 값은 `agent-server/.env.example`에 있어요.

**꼭 적을 것**

| 이름 | 뜻 | 기본값 |
|---|---|---|
| `GITHUB_TOKEN` | GitHub 토큰(`repo`, `workflow`) | 필수 |
| `PIXELCORP_API_KEY` | `/api/*` 인증 키(Caddy가 붙임) | `setup.sh`가 만듦 |
| `DEVELOPMENT_MODEL` | 기본 모델 이름(세 역할 공통) | `qwen4-35b-a3b-mlx` |

**모델**

| 이름 | 뜻 | 기본값 |
|---|---|---|
| `PLANNER_MODEL`, `DESIGNER_MODEL` | 기획자·디자이너만 다른 모델(설정 창에서 고르면 그 값이 먼저) | `DEVELOPMENT_MODEL` |
| `LLM_REQUIRED_PRESET` | 설정 창에서 preset을 고르지 않은 역할이 요청에 실을 preset(LM Studio에 없는 이름이면 싣지 않음) | 빈 값(그러면 `Qwen4 35B A3B`) |
| `LLM_BASE_URL`, `LLM_API_KEY` | LM Studio 주소와 키 | `http://localhost:1234/v1`, `lm-studio` |
| `KEEP_MODELS_LOADED`, `MODEL_CONTEXT_LENGTH` | 모델 미리 올려 두기와 그때의 문맥 길이 | `0`, `131072` |
| `LLM_MAX_TOKENS`, `LLM_TEMPERATURE` | 한 번 답의 최대 토큰과 온도(preset을 쓰면 온도는 안 보냄) | `32768`, `0.7` |
| `LLM_TIMEOUT_SECONDS`, `LLM_THINK_LIMIT_SECONDS` | LLM 호출 제한 시간, 생각만 하다 넘기면 다시 묻는 시간 | `1200`, `150` |

**개발 실행기**

| 이름 | 뜻 | 기본값 |
|---|---|---|
| `AGENT_RUNNER` | `0`이면 실행기를 끄고 옛 방식 | `1` |
| `AGENT_IMAGE`, `DESIGNER_IMAGE` | 개발용·화면 작업용 이미지 | `pixelcorp-agent:2.5.1-jdk21`, `pixelcorp-designer:2.5.1-jdk21` |
| `AGENT_LLM_URL` | 컨테이너에서 LM Studio로 닿는 주소 | `http://host.docker.internal:1234/v1` |
| `AGENT_TIMEOUT_SECONDS`, `AGENT_FIX_TIMEOUT_SECONDS` | 실행 한 번, PR 수정 한 번의 제한 시간 | `2400`, `1200` |
| `AGENT_CONTEXT_TOKENS`, `AGENT_OUTPUT_TOKENS` | OpenCode의 문맥 한도와 출력 한도 | `100000`, `8192` |
| `AGENT_WORKSPACE_ROOT`, `DESIGNER_WORKSPACE_ROOT` | 작업 폴더(홈 아래여야 colima가 연결) | `workspaces/`, `workspaces-designer/` |
| `LOCAL_CHECK`, `LOCAL_FIX_ROUNDS` | 푸시 전 검사와 실패 시 모델 수정 횟수 | `1`, `2` |
| `LOCAL_CHECK_IMAGE`, `LOCAL_CHECK_JAVA_IMAGE`, `LOCAL_CHECK_TIMEOUT_SECONDS` | 검사 이미지(JS, Java)와 제한 시간 | `node:22-bookworm`, `AGENT_IMAGE` 값, `1200` |
| `SPRING_INITIALIZR_URL`, `SCAFFOLD_TIMEOUT_SECONDS` | Spring Boot 뼈대 주소, 뼈대 생성 제한 시간 | `https://start.spring.io`, `600` |

**저장소와 흐름**

| 이름 | 뜻 | 기본값 |
|---|---|---|
| `APP_NAME` | 화면·알림에 보이는 회사명·서비스명([이름 바꾸기](#이름-바꾸기-회사명서비스명)) | 프로젝트 폴더 이름 |
| `GITHUB_REPO`, `GITHUB_REPOS` | 항상 보일 저장소(`owner/repo`, 여러 개면 쉼표). 이슈를 등록한 저장소는 자동으로 기억 | 빈 값 |
| `AGENT_GIT_NAME`, `AGENT_GIT_EMAIL` | 에이전트 커밋 작성자 | 토큰 계정과 그 noreply 주소 |
| `AGENTS_MD_MAX_CHARS` | 대상 저장소 `AGENTS.md`를 프롬프트에 넣을 최대 글자 수 | `12000` |
| `ONBOARDING_AUTO` | 처음 보는 저장소의 첫 이슈 때 프로젝트 문서 작성부터(0이면 바로) | `1` |
| `DELIVERY_POLL_SECONDS`, `DELIVERY_CI_TIMEOUT_SECONDS`, `DELIVERY_CI_GRACE_SECONDS` | PR 감시 간격, CI 대기 한도, 검사가 나타나길 기다리는 시간 | `30`, `1200`, `90` |
| `DELIVERY_REVIEW_TIMEOUT_SECONDS`, `DELIVERY_REVIEW_PROGRESS_TIMEOUT_SECONDS` | 리뷰 대기 한도, 리뷰가 진행 중일 때의 한도 | `900`, `3600` |
| `DELIVERY_MAX_FIX_ROUNDS` | PR 감시 중 수정 최대 횟수 | `3` |
| `DESIGN_QA_PASS_SCORE`, `DESIGN_QA_MAX_FIXES`, `DESIGN_SELF_CHECK_ROUNDS` | 디자인 QA 최소 점수, 미달 시 수정 횟수, PR 전 사전 비교 수정 횟수 | `80`, `2`, `2` |
| `RECOVERY_INTERVAL_SECONDS`, `RECOVERY_START_DELAY_SECONDS` | 복구 순찰 간격과 첫 순찰 | `600`, `20` |
| `INSPECTION_AUTO_SECONDS`, `INSPECTION_EXCLUDE` | 자동 점검 간격(0이면 끔), 점검에서 뺄 저장소 | `1800`, 앱 이름 |
| `REPO_HEALTH_CACHE_SECONDS`, `ISSUES_CACHE_SECONDS` | 점검 결과·이슈 목록 캐시 | `300`, `20` |
| `QUESTION_NOTIFY_DELAY_SECONDS` | 착수 질문 뒤 이 시간이 지나도 답이 없을 때만 맥 알림 | `90` |
| `MAC_NOTIFY` | 맥 알림(0이면 끔, 같은 알림은 10분에 한 번) | `1` |
