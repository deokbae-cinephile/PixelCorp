#!/bin/bash
# PixelCorp 한 번에 설정·실행 스크립트 (여러 번 실행해도 안전합니다)
# 사용법: ./scripts/setup.sh
#
# 하는 일: 필수 도구 확인 → 파이썬 환경 → 프런트 패키지 → .env 준비 → LM Studio 서버와 모델 → 실행 이미지 → 서버 시작 → 상태 확인
# 비밀값(.env의 값)은 화면에 출력하지 않고, 비어 있는지만 확인합니다.
# 처음 쓰는 사람을 위한 설명은 docs/SETUP.md에 있습니다.

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="$PROJECT_DIR/agent-server/.env"
LMS="$HOME/.lmstudio/bin/lms"
PROBLEMS=0
mkdir -p "$PROJECT_DIR/logs"

step() { echo ""; echo "▶ $1"; }
ok()   { echo "  ✅ $1"; }
warn() { echo "  ⚠️  $1"; PROBLEMS=$((PROBLEMS + 1)); }

# agent-server/.env에서 값 하나를 읽는다 (없으면 빈 값)
env_value() { grep "^$1=" "$ENV_FILE" 2>/dev/null | head -1 | cut -d'=' -f2- | tr -d "\"'"; }

step "1/8 필수 도구 확인"
for tool in python3 node npm caddy git docker; do
  if command -v "$tool" >/dev/null 2>&1; then ok "$tool"; else warn "$tool 이(가) 없습니다 (brew install $tool 로 설치하세요)"; fi
done
# 맥 기본 python3(3.9)로 만들면 서버가 켜지지 않으므로 여기서 멈춘다
if command -v python3 >/dev/null 2>&1 && ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
  echo "  ❌ python3이 $(python3 -V 2>&1 | cut -d' ' -f2)입니다. 3.11 이상이 필요합니다: brew install python 뒤 터미널을 새로 열고 다시 실행하세요"
  exit 1
fi
# 없어도 되는 도구: tailscale(다른 기기에서 접속), gh(이 프로젝트 자체를 릴리스할 때)
for tool in tailscale gh; do
  command -v "$tool" >/dev/null 2>&1 && ok "$tool (선택)" || echo "  ℹ️  $tool 없음 (선택 사항이라 없어도 됩니다)"
done
if [ -x "$LMS" ]; then ok "lms (LM Studio 명령)"; else warn "LM Studio 명령($LMS)이 없습니다. LM Studio 앱을 한 번 실행하세요"; fi

step "2/8 파이썬 환경 (agent-server/venv)"
cd "$PROJECT_DIR/agent-server" || exit 1
# 링크도 -d를 통과하므로 따로 본다: worktree 등에서 다른 폴더의 venv를 링크로 걸면 그 폴더를 고치게 된다
if [ -L venv ]; then echo "  ⚠️  venv가 심볼릭 링크라 지우고 이 폴더에 다시 만듭니다"; rm venv; fi
if [ ! -d venv ]; then python3 -m venv venv && ok "venv 만듦"; fi
venv/bin/python -m pip install -q -r requirements.txt && ok "파이썬 패키지 설치 완료" || warn "파이썬 패키지 설치 실패"

step "3/8 프런트 패키지 (frontend/node_modules)"
cd "$PROJECT_DIR/frontend" || exit 1
if [ -L node_modules ]; then echo "  ⚠️  node_modules가 심볼릭 링크라 지우고 이 폴더에 다시 설치합니다"; rm node_modules; fi
# package-lock.json이 바뀌었으면(받아 온 뒤 등) 다시 설치한다. 설치한 잠금 파일의 해시를 node_modules 안에 적어 둔다
LOCK_HASH=$(shasum -a 256 package-lock.json | cut -d' ' -f1)
LOCK_STAMP="node_modules/.pixelcorp-lock.sha256"
if [ ! -d node_modules ] || [ "$(cat "$LOCK_STAMP" 2>/dev/null)" != "$LOCK_HASH" ]; then
  npm ci --silent && echo "$LOCK_HASH" > "$LOCK_STAMP" && ok "npm 패키지 설치 완료" || warn "npm 패키지 설치 실패"
else
  ok "이미 설치됨 (package-lock.json 그대로)"
fi
# 앱 이름(폴더 이름 또는 APP_NAME)에 맞게 그림과 실행 앱을 만든다 (이름이 그대로면 아무것도 하지 않는다)
"$PROJECT_DIR/scripts/rebrand.sh"

step "4/8 환경 파일 (agent-server/.env)"
if [ ! -f "$ENV_FILE" ]; then
  cp "$PROJECT_DIR/agent-server/.env.example" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  ok ".env가 없어서 예시 파일을 복사했습니다"
fi
# API 키가 비어 있으면 만들어 넣는다 (이 맥 안에서 Caddy와 서버가 주고받는 값이라 외울 필요가 없다. 화면에 출력하지 않는다)
case "$(env_value PIXELCORP_API_KEY)" in
  ""|your-secret-api-key-here)
    new_key=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
    if grep -q '^PIXELCORP_API_KEY=' "$ENV_FILE"; then
      sed -i '' "s|^PIXELCORP_API_KEY=.*|PIXELCORP_API_KEY=$new_key|" "$ENV_FILE"
    else
      echo "PIXELCORP_API_KEY=$new_key" >> "$ENV_FILE"
    fi
    ok "PIXELCORP_API_KEY를 새로 만들어 넣었습니다";;
  *) ok "PIXELCORP_API_KEY 설정됨";;
esac
case "$(env_value GITHUB_TOKEN)" in
  ""|your_github_token_here) warn "GITHUB_TOKEN이 비어 있습니다. agent-server/.env 에 GitHub 토큰(범위: repo, workflow)을 적으세요";;
  *) ok "GITHUB_TOKEN 설정됨";;
esac

step "5/8 LM Studio 서버와 모델 (포트 1234, JIT 자동 로드)"
if curl -s -o /dev/null --max-time 3 http://127.0.0.1:1234/v1/models; then
  ok "LM Studio 서버 실행 중"
elif [ -x "$LMS" ]; then
  "$LMS" server start --port 1234 >/dev/null 2>&1 && ok "LM Studio 서버를 켰습니다" || warn "LM Studio 서버를 켜지 못했습니다 (앱에서 Model Server → Status 를 Running 으로)"
fi
if [ -x "$LMS" ]; then
  loaded=$("$LMS" ps 2>/dev/null | grep -ci "ready\|idle\|loaded")
  # 에이전트가 한 번이라도 돌면 JIT가 모델을 자동으로 올려 두므로(TTL 동안 유지) 문제로 세지 않고 안내만 한다
  [ "${loaded:-0}" -gt 0 ] && echo "  ℹ️  모델이 올라와 있습니다(에이전트가 쓴 자동 로드면 정상). 직접 올린 것이라면 JIT가 관리하도록 내리세요: $LMS unload --all"
fi

# 모델 이름: LM Studio가 아는 이름과 같아야 한다 (받아 둔 모델 목록을 보여 줘 그대로 옮겨 적게 한다)
MODEL=$(env_value DEVELOPMENT_MODEL); [ -n "$MODEL" ] || MODEL=$(env_value DEFAULT_MODEL)
MODELS=$(curl -s --max-time 5 http://127.0.0.1:1234/v1/models 2>/dev/null | python3 -c 'import json,sys
try:
    print("\n".join(m["id"] for m in json.load(sys.stdin)["data"]))
except Exception:
    pass')
if [ -z "$MODELS" ]; then
  warn "LM Studio에서 모델 목록을 읽지 못했습니다. LM Studio에서 모델을 하나 받은 뒤 다시 실행하세요"
elif [ -n "$MODEL" ] && printf '%s\n' "$MODELS" | grep -qxF "$MODEL"; then
  ok "모델 $MODEL: LM Studio에 있음"
else
  warn "모델 이름 '${MODEL:-없음}'이(가) LM Studio에 없습니다. agent-server/.env 의 DEVELOPMENT_MODEL을 아래 이름 중 하나로 바꾸세요"
  printf '%s\n' "$MODELS" | sed 's/^/       - /'
fi

step "6/8 실행 이미지 (에이전트가 코드를 고치는 Docker 이미지, 처음과 Dockerfile이 바뀌었을 때 몇 분 걸립니다)"
if ! docker info >/dev/null 2>&1; then
  warn "Docker에 연결하지 못했습니다. Docker Desktop을 켜거나 'colima start'를 실행한 뒤 다시 실행하세요"
else
  # Docker 디스크가 차면 이미지 만들기가 '서명 오류'처럼 엉뚱한 말로 실패하므로 원인을 함께 알린다
  image_failed() {
    warn "$1 를 만들지 못했습니다 (logs/image-build.log 확인)"
    echo "     Docker 디스크가 가득 찼을 때도 실패합니다. 'docker system df'로 확인하고 쓰지 않는 이미지를 지우세요(20GB 이상 비우기 권장)"
  }
  # 이미지 이름은 서버가 쓰는 기본값과 같다 (agent_runner.py)
  for spec in "pixelcorp-agent:2.5.1-jdk21|." "pixelcorp-designer:2.5.1-jdk21|designer"; do
    image="${spec%%|*}"; dir="${spec##*|}"
    # Dockerfile 내용 해시를 이미지 라벨로 넣어 두고, 지금 Dockerfile과 다르면 다시 만든다 (라벨이 없는 옛 이미지도 한 번 다시 만든다)
    hash=$(shasum -a 256 "$PROJECT_DIR/agent-server/agent_runner/$dir/Dockerfile" | cut -d' ' -f1)
    built=$(docker image inspect -f '{{ index .Config.Labels "pixelcorp.dockerfile-sha256" }}' "$image" 2>/dev/null)
    if [ "$built" = "$hash" ]; then
      ok "$image 있음 (Dockerfile 그대로)"
    else
      echo "  → $image 만드는 중..."
      (cd "$PROJECT_DIR/agent-server/agent_runner" && docker build -q --label "pixelcorp.dockerfile-sha256=$hash" -t "$image" "$dir" >/dev/null 2>"$PROJECT_DIR/logs/image-build.log") \
        && ok "$image 만듦" || image_failed "$image"
    fi
  done
fi

step "7/8 서버 시작 (백엔드·화면 빌드·Caddy, Tailscale이 있으면 Serve)"
cd "$PROJECT_DIR" || exit 1
# 에이전트가 작업 중이면 다시 켜지 않는다 (작업이 끊기지 않게, 끝난 뒤 setup을 다시 실행)
if ./scripts/start-servers.sh restart 2>&1 | tail -3 | tee /dev/stderr | grep -q "멈추지 않았습니다"; then
  warn "에이전트가 작업 중이라 서버를 다시 켜지 않았습니다. 작업이 끝난 뒤 setup을 다시 실행하세요."
fi

# 실행 명령 등록: 터미널 어디서나 `pixelcorp on`으로 켤 수 있게 ~/.local/bin에 연결한다 (이미 다른 파일이 있으면 건드리지 않는다)
BIN_DIR="$HOME/.local/bin"
mkdir -p "$BIN_DIR"
if [ ! -e "$BIN_DIR/pixelcorp" ] || [ -L "$BIN_DIR/pixelcorp" ]; then
  ln -sf "$PROJECT_DIR/scripts/pixelcorp" "$BIN_DIR/pixelcorp" && ok "실행 명령 등록: pixelcorp {on|off|status|open}"
  case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) echo "  ℹ️  '$BIN_DIR'이 PATH에 없습니다. ~/.zshrc 에 다음 줄을 넣으면 어디서나 쓸 수 있습니다: export PATH=\"\$HOME/.local/bin:\$PATH\"";;
  esac
else
  echo "  ℹ️  $BIN_DIR/pixelcorp 가 이미 있어 그대로 둡니다 (프로젝트의 scripts/pixelcorp 를 직접 쓰세요)"
fi


step "8/8 상태 확인"
sleep 4
code=$(curl -s -o /dev/null -w "%{http_code}" http://localhost:8080/)
[ "$code" = "200" ] && ok "대시보드 응답 200" || warn "대시보드 응답이 $code 입니다 (logs/backend.log, logs/caddy.log 확인)"
./scripts/start-servers.sh status

echo ""
if [ "$PROBLEMS" -eq 0 ]; then
  echo "🎉 설정 완료. 브라우저에서 http://127.0.0.1:8080 을 여세요."
  ts_url=$(tailscale serve status 2>/dev/null | grep -o 'https://[^ ]*' | head -1)
  [ -n "$ts_url" ] && echo "   Tailscale에 로그인한 다른 기기에서는 $ts_url"
else
  echo "⚠️  확인할 항목이 ${PROBLEMS}개 있습니다. 위의 ⚠️ 줄을 해결한 뒤 ./scripts/setup.sh 를 다시 실행하세요."
fi
