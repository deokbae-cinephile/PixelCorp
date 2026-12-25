# 설치 안내

PixelCorp를 내 맥에 설치해서 처음 켜기까지의 안내예요. 개발을 몰라도 **위에서부터 한 단계씩** 따라 하면 돼요. 단계마다 끝에 **"이렇게 되면 성공"**이 있으니, 확인하고 다음 단계로 넘어가세요.

- **걸리는 시간**: 처음에는 1시간쯤(모델과 프로그램을 내려받는 시간이 대부분이에요)
- **필요한 것**: Apple Silicon 맥(M1 이상, 메모리 32GB 이상 권장), 인터넷, GitHub 계정
- 윈도우·리눅스에서는 돌아가지 않아요.

## 0. 먼저 알아 둘 것

- **터미널**: 글자로 명령을 입력하는 맥 기본 앱이에요. `⌘ + 스페이스` → "터미널" 입력 → 엔터로 열어요. 이 문서의 회색 상자 안 글자를 **그대로 복사해 터미널에 붙여 넣고 엔터**를 누르면 돼요.
- **비밀번호를 물으면**: 맥 로그인 비밀번호를 입력해요. 입력해도 화면에 글자가 안 보이는 게 정상이에요.
- **토큰**: 이 프로그램이 내 GitHub 계정으로 일하게 해 주는 열쇠예요. 비밀번호처럼 남에게 보여 주지 마세요.

## 1. 기본 프로그램 설치 (약 15분)

터미널에서 아래를 차례로 붙여 넣어요.

**① Homebrew**(맥 프로그램 설치 도구). 이미 있으면 건너뛰어요.
```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```
끝에 "Next steps"로 시작하는 안내가 나오면, 그 아래 적힌 명령 두 줄을 그대로 붙여 넣어요.

**② 필요한 프로그램들**
```bash
brew install python node caddy git docker colima
```

**③ Docker 켜기**(AI가 코드를 고치는 안전한 작업 공간이에요)
```bash
colima start --memory 8 --disk 60
```

✅ **이렇게 되면 성공**: `docker ps`를 입력했을 때 오류 없이 표의 제목 줄(`CONTAINER ID …`)이 보여요.

## 2. LM Studio와 AI 모델 (약 20분)

AI 모델은 인터넷이 아니라 **내 맥에서** 돌아가요. 그 모델을 받아 돌리는 앱이 LM Studio예요.

1. <https://lmstudio.ai>에서 LM Studio를 받아 설치하고 한 번 실행해요.
2. 왼쪽의 **돋보기(Discover)**를 눌러 모델을 찾아 내려받아요. 검증한 모델은 **Qwen4 35B A3B**예요(검색창에 `qwen4`). 맥 메모리가 작으면 더 작은 코딩 모델을 골라요.
3. 다 받으면 LM Studio는 켜 둔 채로 다음 단계로 가요. 서버는 PixelCorp가 알아서 켜요.

(선택) **추론 preset**: LM Studio에서 preset을 새로 만들어 이름을 `Qwen4 35B A3B`로 저장하면, 검증한 값으로 돌아요. 권장 값은 temperature 0.6, top_p 0.95, top_k 20, presence penalty 1.5, 생각 길이 상한 1024토큰이에요. 만들지 않아도 돌아가요(모델 기본 설정으로).

✅ **이렇게 되면 성공**: 터미널에서 `~/.lmstudio/bin/lms ls`를 입력하면 받은 모델 이름이 보여요. 이 이름을 4단계에서 써요.

## 3. GitHub 준비 (약 5분)

PixelCorp는 GitHub에 저장소를 만들고 코드를 올려요.

1. GitHub 계정이 없으면 <https://github.com>에서 만들어요.
2. **토큰 만들기**: <https://github.com/settings/tokens> → **Generate new token** → **Generate new token (classic)** → Note(이름)는 아무거나(예: `pixelcorp`) → Expiration(만료)은 원하는 기간 → 아래 목록에서 **`repo`**, **`workflow`**에 체크(테스트로 만든 저장소를 지우게 하려면 `delete_repo`도) → 맨 아래 **Generate token** → 나온 `ghp_…` 글자를 복사해 둬요. **이 화면을 벗어나면 다시 볼 수 없어요.**
3. **코드 리뷰 앱 설치**: <https://github.com/apps/coderabbitai> → **Install** → **All repositories** 선택 → 설치. AI가 만든 코드를 다른 AI가 검토해 줘요(공개 저장소는 무료).

✅ **이렇게 되면 성공**: `ghp_`로 시작하는 토큰을 메모장 등에 복사해 뒀어요.

## 4. PixelCorp 받고 설정하기 (약 15분)

**① 받기**: 원하는 위치에서 아래를 붙여 넣어요. 폴더 이름이 곧 화면에 보이는 서비스 이름이 돼요(나중에 바꿔도 돼요, [이름 바꾸기](#이름-바꾸기-회사명서비스명)).
```bash
cd ~/Documents
git clone https://github.com/deokbae-cinephile/PixelCorp.git
cd PixelCorp
./scripts/setup.sh
```
처음 실행하면 설정 파일(`agent-server/.env`)이 만들어지고 "GITHUB_TOKEN이 비어 있습니다" 같은 안내가 나와요. 정상이에요.

**② 설정 파일에 두 줄 적기**: 아래 명령으로 설정 파일이 텍스트 편집기로 열려요.
```bash
open -e agent-server/.env
```
맨 위 두 줄의 `=` 뒤를 바꾸고 저장(`⌘ + S`)해요.
```bash
GITHUB_TOKEN=ghp_3단계에서_복사한_토큰
DEVELOPMENT_MODEL=2단계에서_lms_ls로_본_모델_이름
```
`PIXELCORP_API_KEY`는 비워 두면 설치 스크립트가 알아서 만들어요.

**③ 설치 마저 하기**: 다시 실행해요. 처음에는 작업 공간(Docker 이미지)을 만드느라 몇 분 걸려요.
```bash
./scripts/setup.sh
```

✅ **이렇게 되면 성공**: 마지막에 **"🎉 설정 완료"**가 보여요. 중간에 ❌가 보이면 [6. 잘 안 될 때](#6-잘-안-될-때)를 보세요.

## 5. 켜고 쓰기

**켜기**: 터미널에서 `pixelcorp on`을 입력하거나, 프로젝트 폴더의 **`<이름> on`** 앱을 더블클릭해요(처음 한 번 "터미널 제어"를 허용). 켜지면 브라우저에서 <http://127.0.0.1:8080>을 열어요(`pixelcorp open`).

| 명령 | 하는 일 |
|---|---|
| `pixelcorp on` | 모두 켜기(이미 켜져 있으면 상태만 보여요) |
| `pixelcorp status` | 상태 보기(모두 ✅면 정상) |
| `pixelcorp open` | 대시보드 열기 |
| `pixelcorp off` / `restart` | 끄기 / 다시 켜기(AI가 작업 중이면 멈추지 않아요. 그래도 하려면 뒤에 `--force`). 끈 뒤에는 `pixelcorp on` 전까지 자동으로 다시 켜지지 않아요 |
| `pixelcorp logs` | 서버 기록 보기 |

`pixelcorp`를 못 찾는다고 나오면 프로젝트 폴더에서 `./scripts/pixelcorp on`처럼 쓰거나, 설치 스크립트가 알려 준 `PATH` 줄을 `~/.zshrc`에 넣고 터미널을 새로 열어요.

**첫 프로젝트 만들기**
1. 대시보드 오른쪽 아래 **+** → **레파지토리** 탭을 눌러요.
2. 저장소 이름과 양식을 채우고 **레파지토리 만들기**를 눌러요. 칸마다 무엇을 고르는지는 [사용 가이드의 새 레파지토리 만들기](USER-GUIDE.md#새-레파지토리-만들기)에 있어요.
3. 기다리면 AI가 저장소를 만들고 계획을 세워 작업을 하나씩 진행해요. 화면 위쪽에 **착수 질문**이 뜨면 보기를 골라 답해요.

이미 있는 저장소에 일을 맡기려면 **이슈** 탭에서 저장소를 고르고 할 일을 적어요. 작업 하나에 보통 20~50분 걸려요. 화면 쓰는 법은 [사용 가이드(USER-GUIDE.md)](USER-GUIDE.md)에 있어요.

## 6. 잘 안 될 때

먼저 터미널에서 `pixelcorp status`를 입력해 ❌·⚠️가 붙은 줄을 찾아요.

| 보이는 것 | 이렇게 해요 |
|---|---|
| `❌ Docker: 연결 안 됨` | `colima start`(Docker Desktop을 쓰면 그 앱을 켜요) |
| `❌ 실행 이미지 … 없음` | `./scripts/setup.sh`를 다시 실행 |
| `❌ 모델 …: LM Studio에 없음` | 함께 나온 목록의 이름으로 `.env`의 `DEVELOPMENT_MODEL`을 고치고 `pixelcorp restart` |
| `ℹ️ preset …: LM Studio에 없음` | 문제 아니에요(모델 기본 설정으로 돌아요). 검증한 값으로 돌리려면 2단계의 preset을 만들어요 |
| `⚠️ LM Studio 서버가 꺼져 있어…` | `pixelcorp on`. 그래도 안 되면 LM Studio 앱을 한 번 실행 |
| 모델을 바꿨는데 `status`에 옛 이름이 보임 | 설정 창에서 고른 모델이 `.env`보다 먼저예요. 설정 창에서 바꿔요 |
| 이미지를 만들지 못했어요 | Docker 디스크가 찼는지 `docker system df`로 확인하고, 쓰지 않는 이미지를 지운 뒤 다시 실행 |
| 화면이 안 열려요 | `pixelcorp on` 후 `pixelcorp status` |
| 카드에 빨간 **멈춤** | 카드의 **상세보기**에서 이유를 읽고 해결한 뒤 **다시 진행** |
| 리뷰를 기다리다 멈춤 | 3단계의 CodeRabbit이 그 저장소에도 설치됐는지 확인 후 **다시 진행** |
| 이슈에 "실행하지 못했어요" | 코멘트의 이유 확인. 토큰에 `repo`, `workflow`가 체크됐는지 확인 |
| 맥 알림이 안 떠요 | 시스템 설정 → 알림 → "스크립트 편집기"를 허용 |

## 7. 더 하기 (선택)

### 모델 바꾸기

- **`.env`로 바꾸기**(설정 창에서 고른 적이 없을 때): LM Studio에서 모델을 받고 `.env`의 `DEVELOPMENT_MODEL`을 바꾼 뒤 `pixelcorp restart`. `pixelcorp status`에 "✅ 모델 ○○: LM Studio에 있음"이 보이면 돼요.
- **화면에서 바꾸기**: 대시보드 왼쪽 위 **로고**를 눌러 개발자의 모델과 preset을 목록에서 골라요. 다음 작업부터 적용되고, 여기서 저장한 값이 `.env`보다 먼저예요.
- **문맥 길이**: LM Studio에서 그 모델의 문맥 길이를 넉넉하게(권장 131072) 잡아요. 부족하면 `.env`의 `AGENT_CONTEXT_TOKENS`를 모델 문맥보다 작게 적어요.

### 이름 바꾸기 (회사명·서비스명)

화면에 보이는 이름은 **프로젝트 폴더 이름**을 따라요. 서버를 끈 채 폴더 이름을 바꾸고 다시 켜면(`./scripts/pixelcorp on`, 더블클릭 앱, `./scripts/setup.sh` 중 아무거나) 나머지는 자동으로 바뀌어요. 이미 켜져 있으면 `pixelcorp on`은 아무것도 하지 않으니 `pixelcorp restart`로 다시 켜요.

1. 서버를 끄고(`pixelcorp off`) Finder에서 프로젝트 폴더 이름을 바꿔요(예: `PixelCorp` → `AcmeAI`).
2. 터미널에서 바뀐 폴더로 들어가 켜요: `cd ~/Documents/AcmeAI && ./scripts/pixelcorp on`
3. 대시보드를 새로고침하면 새 이름이 보여요.

- **바뀌는 것**: 화면 헤더 로고·탭 제목·공유 정보·앱 설치 이름, 파비콘·로고·공유 이미지(같은 글꼴로 새로 그림), 더블클릭 앱 이름(`<이름> on.app`), 맥 알림 제목, 서버 이름, 새 프로젝트에 남기는 "○○가 만듦" 문구
- **함께 바로잡는 것**: 실행 명령 연결(`~/.local/bin/pixelcorp`)과 자동 시작 등록이 옛 폴더를 가리키면 새 폴더로 다시 걸어요
- **바뀌지 않는 것**: 실행 명령 `pixelcorp`, Docker 이미지, 환경변수 이름(`PIXELCORP_API_KEY` 등) 같은 기술 이름. 바꾸면 기존 설정이 깨져요
- **폴더 이름과 다르게 하려면**: `agent-server/.env`에 `APP_NAME=원하는 이름`(띄어쓰기·한글 가능)을 적고 `pixelcorp restart`로 다시 켜요. 이 값이 폴더 이름보다 먼저예요
- 그림을 처음 그릴 때 브라우저(Chromium)를 한 번 받아요(몇 분). 이름이 같으면 다시 그리지 않아요(`frontend/public/.brand-name`에 마지막 이름을 남김). 직접 다시 그리려면 `cd frontend && node scripts/brand-images.mjs --force`

### 그 밖에

- **다른 기기(휴대폰 등)에서 보기**: [Tailscale](https://tailscale.com)을 맥과 그 기기에 설치하고 같은 계정으로 로그인하면 `pixelcorp on`이 접속 주소를 알려 줘요(인터넷에 공개되지 않아요).
- **맥을 켜면 자동으로 켜기**: `./scripts/install-autostart.sh`를 한 번 실행하면 로그인할 때와 2분마다 꺼진 서버·LM Studio를 다시 켜요. 먼저 시스템 설정 → 개인정보 보호 및 보안 → 전체 디스크 접근 권한에 `/bin/bash`를 추가해요([DEVELOPMENT.md](DEVELOPMENT.md#자동-시작재시작)).
- **모델 미리 올려 두기**: `.env`에 `KEEP_MODELS_LOADED=1`(첫 작업 대기가 줄고 메모리를 계속 써요).

## 8. 한 장 요약

이미 해 본 사람을 위한 순서예요.
```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"   # 없을 때만
brew install python node caddy git docker colima && colima start --memory 8 --disk 60
# LM Studio 설치 → 모델 받기 → ~/.lmstudio/bin/lms ls로 이름 확인
# GitHub 토큰(repo, workflow) 만들기, CodeRabbit 앱 설치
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
| `DEVELOPMENT_MODEL` | 개발자 모델 이름 | `qwen4-35b-a3b-mlx` |

**모델**

| 이름 | 뜻 | 기본값 |
|---|---|---|
| `LLM_REQUIRED_PRESET` | 설정 창에서 preset을 고르지 않은 역할이 요청에 실을 preset(LM Studio에 없는 이름이면 싣지 않음) | 빈 값(그러면 `Qwen4 35B A3B`) |
| `LLM_BASE_URL`, `LLM_API_KEY` | LM Studio 주소와 키 | `http://localhost:1234/v1`, `lm-studio` |
| `KEEP_MODELS_LOADED`, `MODEL_CONTEXT_LENGTH` | 모델 미리 올려 두기와 모델을 올릴 때의 문맥 길이 | `0`, `131072` |
| `MODEL_RELOAD_HOURS` | 착수·개발 전 모델을 다시 올리는 간격(시간, 문맥은 `MODEL_CONTEXT_LENGTH`). 모델을 바꾸면 간격과 상관없이 다시 올림. `0`이면 둘 다 끔 | `3` |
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
| `AGENT_COMPACT_AT_PERCENT` | OpenCode가 대화를 요약하기 시작하는 지점(문맥 한도의 %) | `50` |
| `AGENT_WORKSPACE_ROOT`, `DESIGNER_WORKSPACE_ROOT` | 작업 폴더(홈 아래여야 colima가 연결) | `workspaces/`, `workspaces-designer/` |
| `PUSH_CHECK_SECONDS`, `PUSH_CONTACT`, `PUSH_DIR` | 푸시 확인 간격(0이면 끔), 푸시 서비스에 알리는 연락처, 키·구독을 두는 폴더 | `60`, `mailto:admin@example.com`, `agent-server` |
| `LOCAL_CHECK`, `LOCAL_FIX_ROUNDS` | 푸시 전 검사와 실패 시 모델 수정 횟수 | `1`, `2` |
| `LOCAL_CHECK_IMAGE`, `LOCAL_CHECK_JAVA_IMAGE`, `LOCAL_CHECK_TIMEOUT_SECONDS` | 검사 이미지(JS, Java)와 제한 시간 | `node:22-bookworm`, `AGENT_IMAGE` 값, `1200` |
| `SPRING_INITIALIZR_URL`, `SCAFFOLD_TIMEOUT_SECONDS` | Spring Boot 뼈대 주소, 뼈대 생성 제한 시간 | `https://start.spring.io`, `600` |

**저장소와 흐름**

| 이름 | 뜻 | 기본값 |
|---|---|---|
| `APP_NAME` | 화면·알림에 보이는 회사명·서비스명([이름 바꾸기](#이름-바꾸기-회사명서비스명)) | 프로젝트 폴더 이름 |
| `GITHUB_REPOS` | 항상 보일 저장소(`owner/repo`, 여러 개면 쉼표. 옛 이름 `GITHUB_REPO`는 이 값이 없을 때만 봄). 이슈를 등록한 저장소는 자동으로 기억 | 빈 값 |
| `AGENT_GIT_NAME`, `AGENT_GIT_EMAIL` | 에이전트 커밋 작성자 | 토큰 계정과 그 noreply 주소 |
| `AGENTS_MD_MAX_CHARS` | 대상 저장소 `AGENTS.md`를 프롬프트에 넣을 최대 글자 수 | `12000` |
| `ONBOARDING_AUTO` | 처음 보는 저장소의 첫 이슈 때 프로젝트 문서 작성부터(0이면 바로) | `1` |
| `DELIVERY_POLL_SECONDS`, `DELIVERY_CI_TIMEOUT_SECONDS`, `DELIVERY_CI_GRACE_SECONDS` | PR 감시 간격, CI 대기 한도, 검사가 나타나길 기다리는 시간 | `30`, `1200`, `90` |
| `DELIVERY_REVIEW_TIMEOUT_SECONDS`, `DELIVERY_REVIEW_PROGRESS_TIMEOUT_SECONDS` | 리뷰 대기 한도, 리뷰가 진행 중일 때의 한도 | `900`, `3600` |
| `DELIVERY_MAX_FIX_ROUNDS` | PR 감시 중 수정 최대 횟수 | `3` |
| `DESIGN_QA_PASS_SCORE`, `DESIGN_QA_MAX_FIXES` | 디자인 QA 최소 점수, 미달 시 수정 횟수 | `90`, `2` |
| `DESIGN_SELF_CHECK_ROUNDS` | PR 전 사전 비교가 미달일 때 고치는 횟수 | `2` |
| `RECOVERY_INTERVAL_SECONDS`, `RECOVERY_START_DELAY_SECONDS` | 복구 순찰 간격과 첫 순찰 | `600`, `20` |
| `INSPECTION_AUTO_SECONDS`, `INSPECTION_EXCLUDE` | 자동 점검 간격(0이면 끔), 점검에서 뺄 저장소(쉼표로 여러 개) | `1800`, 프로젝트 폴더 이름 |
| `REPO_HEALTH_CACHE_SECONDS`, `ISSUES_CACHE_SECONDS` | 점검 결과·이슈 목록 캐시 | `300`, `20` |
| `QUESTION_NOTIFY_DELAY_SECONDS` | 착수 질문 뒤 이 시간이 지나도 답이 없을 때만 맥 알림 | `90` |
| `MAC_NOTIFY` | 맥 알림(0이면 끔, 같은 알림은 10분에 한 번) | `1` |
