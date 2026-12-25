#!/bin/bash
# PixelCorp 서버 시작 스크립트
# 사용법: ./scripts/start-servers.sh [start|stop|restart|status] [--force]
# stop·restart는 에이전트가 작업 중이면 멈춘다 (--force로 넘김). PR 감시만 있으면 멈추지 않는다: 다시 켜면 복구 순찰이 이어 붙인다
# stop은 '일부러 끔' 표시(logs/.stopped)를 남겨 watchdog.sh가 다시 켜지 않게 하고, start(restart 포함)가 지운다

set -e

# 이 스크립트가 있는 곳을 기준으로 프로젝트 폴더를 찾는다 (어느 경로에 받아도 그대로 돌게, v3.1.0)
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

# agent-server/.env에서 값 하나를 읽는다 (없으면 빈 값)
env_value() { grep "^$1=" "$PROJECT_DIR/agent-server/.env" 2>/dev/null | head -1 | cut -d'=' -f2- | tr -d "\"'"; }
# 개발자 모델 이름: 설정 창에서 고른 값(settings.json)이 먼저고, 없으면 .env의 순서대로 (서버의 settings.model_for와 같은 순서)
current_model() {
  local file name value
  file=$(env_value SETTINGS_FILE); [ -n "$file" ] || file="$PROJECT_DIR/agent-server/settings.json"
  # 상대 경로는 서버와 같이 agent-server 기준으로 읽는다
  case "$file" in /*) ;; *) file="$PROJECT_DIR/agent-server/$file" ;; esac
  value=$(python3 -c 'import json, sys
try:
    model = json.load(open(sys.argv[1], encoding="utf-8"))["developer"]["model"]
    print(model if isinstance(model, str) else "")
except Exception:
    pass' "$file" 2>/dev/null) || value=""
  for name in DEVELOPMENT_MODEL AGENT_MODEL DEFAULT_MODEL; do
    [ -n "$value" ] || value=$(env_value "$name")
  done
  printf '%s' "$value"
}
LOG_DIR="$PROJECT_DIR/logs"
mkdir -p "$LOG_DIR"
# 일부러 끈 표시: 있으면 watchdog.sh가 서버를 켜지 않는다 (일시정지 중 2분 만에 다시 켜져 작업이 돈 사고, 2026-12-23)
STOPPED_MARK="$LOG_DIR/.stopped"

FORCE=0
[ "$2" = "--force" ] && FORCE=1

# 시작·중지는 한 번에 하나만 한다 (감시 watchdog.sh가 이 잠금을 보고, 사람이 다시 켜는 도중에 겹쳐 켜지 않는다).
# restart 안에서 부르는 stop·start는 이미 잠금을 가진 것으로 본다. 10분 넘은 잠금은 죽은 것으로 보고 지운다
SERVERS_LOCK="/tmp/pixelcorp-servers.lock"
if [ "${1:-start}" != "status" ] && [ -z "$IHD_SERVERS_LOCK_HELD" ]; then
  if [ -d "$SERVERS_LOCK" ] && [ -n "$(find "$SERVERS_LOCK" -maxdepth 0 -mmin +10 2>/dev/null)" ]; then
    rmdir "$SERVERS_LOCK" 2>/dev/null
  fi
  if ! mkdir "$SERVERS_LOCK" 2>/dev/null; then
    echo "⏸️  다른 서버 시작·중지 작업이 진행 중입니다. 잠시 뒤 다시 실행하세요."
    exit 3
  fi
  export IHD_SERVERS_LOCK_HELD=1
  trap 'rmdir "$SERVERS_LOCK" 2>/dev/null' EXIT
fi

# 에이전트가 지금 실행 중이거나, 대기열에 작업이 있거나, 모델이 PR을 고치는 중이면 그 내용을 출력하고 0을 돌려준다 (서버가 꺼져 있으면 1)
busy_work() {
  local key
  key=$(grep '^PIXELCORP_API_KEY=' "$PROJECT_DIR/agent-server/.env" 2>/dev/null | head -1 | cut -d'=' -f2- | tr -d "\"'")
  curl -s -m 3 -H "X-API-Key: $key" http://127.0.0.1:8000/api/status 2>/dev/null | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(1)
cur, queued, fixing = d.get("current"), d.get("queued") or [], d.get("fixing") or []
watching = d.get("deliveries") or []
if watching:
    # 막지는 않는다: 다시 켜면 복구 순찰이 이어 붙인다
    print("  ℹ️  PR 감시·병합 뒤 처리 중(다시 켜면 이어 가요):", ", ".join(map(str, watching)))
if not cur and not queued and not fixing:
    sys.exit(1)
if cur:
    print("  실행 중:", cur.get("repo"), "#" + str(cur.get("issue")), "(" + str(cur.get("stage")) + ")")
for q in queued:
    print("  대기열:", q)
for f in fixing:
    print("  PR 수정 중:", f)
'
}

# 작업 중이면 멈춘다 (--force면 넘긴다)
guard_busy() {
  [ "$FORCE" = 1 ] && return 0
  if busy_work; then
    echo "⏸️  에이전트가 작업 중이라 서버를 멈추지 않았습니다. 끝난 뒤 다시 하거나, 그래도 멈추려면 --force를 붙이세요."
    echo "   (--force로 멈춰도 다시 켜면 복구 순찰이 끊긴 작업을 처음부터 다시 시작합니다)"
    exit 2
  fi
}

case "${1:-start}" in
  start)
    echo "🚀 서버 시작 중..."
    # 켜기로 했으니 일부러 끔 표시를 지운다 (restart의 stop이 남긴 것도 여기서 지워진다)
    rm -f "$STOPPED_MARK"

    # 콘솔 로그가 5MB를 넘었으면 .1로 넘긴다 (직전 파일 하나만 남김)
    for _log in "$LOG_DIR/backend.log" "$LOG_DIR/caddy.log"; do
      if [ -f "$_log" ] && [ "$(stat -f%z "$_log")" -ge 5242880 ]; then
        mv -f "$_log" "$_log.1"
      fi
    done

    # 0. LM Studio 서버 (에이전트가 쓰는 LLM, 포트 1234): 꺼져 있으면 켠다. 모델은 에이전트가 부를 때 JIT로 올라간다
    LMS="$HOME/.lmstudio/bin/lms"
    # 꺼져 있으면 "The server is not running."이라고 나오므로 "running"만 찾으면 켜진 것으로 잘못 본다 (2026-12-18 발견)
    if [ -x "$LMS" ] && ! "$LMS" server status 2>&1 | grep -q "running on port"; then
      echo "  → LM Studio 서버 시작 (포트 1234)..."
      "$LMS" server start --port 1234 >/dev/null 2>&1 || echo "  ⚠️  LM Studio 서버를 켜지 못했습니다 (앱에서 Model Server를 켜 주세요)"
    fi

    # Docker(Colima): 꺼져 있으면 켠다. 개발 실행기가 Docker 안에서 돌아, 꺼져 있으면 개발이 시작되지 않는다
    # (Docker Desktop을 쓰는 경우는 앱을 직접 켜야 한다)
    if ! docker info >/dev/null 2>&1; then
      if command -v colima >/dev/null 2>&1; then
        echo "  → Docker(Colima) 시작..."
        colima start >/dev/null 2>&1 || echo "  ⚠️  Docker(Colima)를 켜지 못했습니다 (colima status 확인)"
      else
        echo "  ⚠️  Docker가 꺼져 있습니다 (Docker Desktop을 켜 주세요. 꺼져 있으면 개발이 멈춥니다)"
      fi
    fi

    # 모델 상시 적재(KEEP_MODELS_LOADED=1일 때만): 개발자 모델을 미리 올려 첫 적재 시간을 없앤다
    "$PROJECT_DIR/scripts/ensure-models.sh" || true

    # 1. 백엔드 (FastAPI, 포트 8000)
    echo "  → 백엔드 시작 (포트 8000)..."
    cd "$PROJECT_DIR/agent-server"
    # 가상환경이 없으면 띄워도 바로 죽으므로 여기서 멈춘다 (watchdog이 끝없이 다시 켜지 않게 0이 아닌 값으로 끝낸다)
    if [ ! -x venv/bin/python ]; then
      echo "❌ agent-server/venv/bin/python 이 없습니다. ./scripts/setup.sh 로 서버 환경을 먼저 준비하세요."
      exit 1
    fi
    START_FAILED=""
    # 127.0.0.1로만 연다: 외부(같은 Wi-Fi 등)는 직접 못 들어오고 같은 맥의 Caddy만 연결한다
    nohup venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8000 >> "$LOG_DIR/backend.log" 2>&1 &

    # 2. 프론트엔드 빌드 (정적 파일 서빙용)
    # 앱 이름(폴더 이름 또는 APP_NAME)이 바뀌었으면 그림과 실행 앱부터 새로 만든다 (그대로면 바로 넘어간다)
    "$PROJECT_DIR/scripts/rebrand.sh"
    echo "  → 프론트엔드 빌드 중..."
    cd "$PROJECT_DIR/frontend"
    # 빌드가 실패해도 set -e로 바로 끝나면 백엔드만 떠 있게 되므로, 기록해 두고 Caddy까지 띄운 뒤 실패로 끝낸다 (이전 빌드가 있으면 그것을 서빙)
    if ! npm run build > "$LOG_DIR/build.log" 2>&1; then
      START_FAILED="$START_FAILED 화면 빌드(logs/build.log)"
    fi

    # 3. Caddy (리버스 프록시, 포트 8080)
    # Caddy가 /api/* 요청에 주입할 API Key를 .env에서 읽는다 (브라우저 미노출)
    if [ -f "$PROJECT_DIR/agent-server/.env" ]; then
      _key=$(grep '^PIXELCORP_API_KEY=' "$PROJECT_DIR/agent-server/.env" | head -1 | cut -d'=' -f2-)
      # 값 양 끝의 따옴표 제거 (단일/이중 모두 처리)
      _key="${_key%\"}"; _key="${_key#\"}"
      _key="${_key%\'}"; _key="${_key#\'}"
      export PIXELCORP_API_KEY="$_key"
    fi

    # Caddyfile이 화면 빌드 폴더를 이 값으로 찾는다 (경로를 파일에 박아 두지 않는다)
    export PIXELCORP_DIST="$PROJECT_DIR/frontend/dist"
    echo "  → Caddy 시작 (포트 8080)..."
    caddy start --config "$PROJECT_DIR/scripts/Caddyfile" >> "$LOG_DIR/caddy.log" 2>&1 &

    # 4. Tailscale Serve (포트 8080을 tailnet 안에서만 노출, 인터넷 공개 Funnel은 쓰지 않음)
    # Funnel은 주소만 알면 누구나 API를 쓸 수 있어 끈다 (2026-12-13 결정)
    # Tailscale은 선택이다: 없으면 이 맥의 브라우저에서만 쓴다
    if command -v tailscale >/dev/null 2>&1; then
      echo "  → Tailscale Serve 설정 중 (tailnet 전용)..."
      tailscale funnel reset > "$LOG_DIR/tailscale.log" 2>&1 || true
      tailscale serve --bg 8080 >> "$LOG_DIR/tailscale.log" 2>&1 || true
    fi

    # 백엔드가 실제로 응답하는지 최대 20초 기다린다 (/ 는 외부 서비스를 부르지 않는다)
    _backend_ok=0
    for _ in $(seq 1 20); do
      if [ "$(curl -s -m 2 -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/)" = "200" ]; then _backend_ok=1; break; fi
      sleep 1
    done
    [ "$_backend_ok" = 1 ] || START_FAILED="$START_FAILED 백엔드 응답(logs/backend.log)"
    if [ -n "$START_FAILED" ]; then
      echo "❌ 서버 시작에 실패했습니다:$START_FAILED"
      exit 1
    fi

    echo "✅ 모든 서버가 시작되었습니다."
    echo "  → http://127.0.0.1:8080/ (이 맥에서)"
    _ts_url=$(tailscale serve status 2>/dev/null | grep -o 'https://[^ ]*' | head -1)
    # 주소가 없을 때 [ ] && 로 쓰면 시작에 성공하고도 1로 끝난다
    if [ -n "$_ts_url" ]; then echo "  → $_ts_url/ (Tailscale에 로그인한 다른 기기에서)"; fi
    ;;

  restart)
    guard_busy
    "$0" stop --force
    # exec로 바꾸면 이 셸의 잠금 해제(trap)가 돌지 않으므로 그냥 부른다
    "$0" start
    ;;

  stop)
    guard_busy
    echo "🛑 서버 중지 중..."
    # 끄는 도중 watchdog이 응답 없음을 보고 다시 켜지 않게 먼저 남긴다
    touch "$STOPPED_MARK"

    # 백엔드(포트 8000의 uvicorn main:app)를 명령줄로 찾아 끈다. 저장해 둔 번호로 끄면 재부팅 뒤 같은 번호를 쓰는 다른 프로그램을 끌 수 있다.
    # 종료 중에 걸린 서버(예: GitHub 한도 대기)가 남아 새 서버와 겹치지 않게, 10초 안에 안 꺼지면 강제로 끈다 (2026-12-22)
    # 옛 버전이 남긴 번호 파일은 쓰지 않고 지운다
    rm -f "$LOG_DIR/backend.pid" "$LOG_DIR/caddy.pid"
    # 포트 8000을 쓰는 다른 개발 서버는 건드리지 않게 이 서버(uvicorn main:app)만 고른다
    pids="$(pgrep -f "uvicorn main:app --host 127.0.0.1 --port 8000" | tr '\n' ' ')"
    for pid in $pids; do
      kill "$pid" 2>/dev/null || true
    done
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      alive=""
      for pid in $pids; do kill -0 "$pid" 2>/dev/null && alive="$alive $pid"; done
      [ -z "$alive" ] && break
      sleep 1
    done
    for pid in $alive; do
      echo "  ⚠️ 프로세스 ${pid}가 10초 안에 꺼지지 않아 강제로 끕니다"
      kill -9 "$pid" 2>/dev/null || true
    done

    # Caddy 중지
    caddy stop 2>/dev/null || true

    echo "✅ 모든 서버가 중지되었습니다."
    ;;

  status)
    echo "📊 서버 상태:"
    echo ""

    # 백엔드
    if lsof -i :8000 >/dev/null 2>&1; then
      echo "  ✅ 백엔드 (포트 8000): 실행 중"
    else
      echo "  ❌ 백엔드 (포트 8000): 중지됨"
    fi

    # 프론트엔드 (정적 파일)
    if [ -d "$PROJECT_DIR/frontend/dist" ]; then
      echo "  ✅ 프론트엔드 빌드: 존재"
    else
      echo "  ❌ 프론트엔드 빌드: 없음 (npm run build 실행 필요)"
    fi

    # Caddy
    if lsof -i :8080 >/dev/null 2>&1; then
      echo "  ✅ Caddy (포트 8080): 실행 중"
    else
      echo "  ❌ Caddy (포트 8080): 중지됨"
    fi

    # Docker와 개발 실행 이미지: 없으면 개발·디자인 기준 작성이 멈춘다 (서버의 시작 전 점검과 같은 항목)
    if docker info >/dev/null 2>&1; then
      echo "  ✅ Docker: 연결됨"
      # 태그까지 본다: 옛 버전 이미지만 있으면 개발이 멈춘다 (기본값은 agent_runner.py와 같다)
      agent_image=$(env_value AGENT_IMAGE); designer_image=$(env_value DESIGNER_IMAGE)
      for image in "${agent_image:-pixelcorp-agent:2.5.1-jdk21}" "${designer_image:-pixelcorp-designer:2.5.1-jdk21}"; do
        if docker image inspect "$image" >/dev/null 2>&1; then
          echo "  ✅ 실행 이미지 $image: 있음"
        else
          echo "  ❌ 실행 이미지 $image: 없음 (개발이 멈춤)"
        fi
      done
    else
      echo "  ❌ Docker: 연결 안 됨 (colima start, 개발이 멈춤)"
    fi

    # 모델: 설정한 이름이 LM Studio가 아는 모델인지 (이름이 틀리면 에이전트가 시작하자마자 실패한다)
    _model=$(current_model)
    _models=$(curl -s --max-time 5 http://127.0.0.1:1234/v1/models 2>/dev/null | python3 -c 'import json,sys
try:
    print("\n".join(m["id"] for m in json.load(sys.stdin)["data"]))
except Exception:
    pass')
    if [ -z "$_model" ]; then
      echo "  ❌ 모델: agent-server/.env에 DEVELOPMENT_MODEL이 없음"
    elif [ -z "$_models" ]; then
      echo "  ⚠️  모델 $_model: LM Studio 서버가 꺼져 있어 확인하지 못함"
    elif printf '%s\n' "$_models" | grep -qxF "$_model"; then
      echo "  ✅ 모델 $_model: LM Studio에 있음"
    else
      echo "  ❌ 모델 $_model: LM Studio에 없음. 쓸 수 있는 이름: $(printf '%s' "$_models" | tr '\n' ' ')"
    fi

    # preset: 개발자가 쓸 preset이 LM Studio에 있는지 (없으면 서버가 싣지 않고 모델 기본 설정으로 보낸다)
    # 확인하지 못해도(가상환경 없음 등) 나머지 상태 확인은 이어 간다 (set -e로 멈추지 않게)
    if ! _missing=$(cd "$PROJECT_DIR/agent-server" && venv/bin/python -c 'from dotenv import load_dotenv; load_dotenv()
import settings
have = settings.presets()
print(" ".join(sorted({settings.preset_for(r) for r in settings.ROLES if settings.preset_for(r) not in have})))' 2>/dev/null); then
      echo "  ℹ️  preset: 확인하지 못함 (./scripts/setup.sh 로 서버 환경을 먼저 준비하세요)"
      _missing=""
    fi
    if [ -n "$_missing" ]; then
      echo "  ℹ️  preset $_missing: LM Studio에 없음 (모델 기본 설정으로 동작, 만드는 법은 docs/SETUP.md 2절)"
    fi

    # Tailscale(선택): Serve(tailnet 전용)만 켜져 있어야 하고, Funnel(인터넷 공개)은 꺼져 있어야 한다
    if ! command -v tailscale >/dev/null 2>&1; then
      echo "  ℹ️  Tailscale: 없음 (이 맥에서만 http://127.0.0.1:8080 으로 사용)"
    elif tailscale funnel status 2>/dev/null | grep -q "Funnel on"; then
      echo "  ⚠️  Tailscale Funnel: 켜져 있음 (인터넷에 공개됨, 끄세요)"
    else
      echo "  ✅ Tailscale Funnel: 꺼짐 (tailnet 전용)"
    fi
    ;;

  *)
    echo "사용법: $0 {start|stop|restart|status} [--force]"
    exit 1
    ;;
esac
