#!/bin/bash
# 감시: launchd가 로그인할 때와 2분마다 실행한다 (scripts/install-autostart.sh가 등록)
# 백엔드(8000)가 응답하지 않으면 서버를 다시 켜고, 대시보드(8080)만 응답하지 않으면 Caddy만 다시 켠다(진행 중 작업을 끊지 않게). LM Studio 서버가 꺼져 있으면 켠다.
# 재부팅 뒤 자동 시작과, 서버 프로세스가 죽었을 때의 재시작을 함께 맡는다. 일부러 끈 서버(logs/.stopped)는 켜지 않는다.

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LOG="$PROJECT_DIR/logs/watchdog.log"
mkdir -p "$PROJECT_DIR/logs"
log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"; }

# launchd는 로그인 셸 설정을 읽지 않으므로 필요한 명령 경로를 직접 잡는다 (node는 nvm, caddy는 Homebrew)
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export NVM_DIR="$HOME/.nvm"
# shellcheck disable=SC1091
[ -s "$NVM_DIR/nvm.sh" ] && . "$NVM_DIR/nvm.sh" >/dev/null 2>&1

# 앞선 실행이 아직 서버를 켜는 중이면(빌드에 수십 초) 겹쳐 실행하지 않는다. 10분 넘은 잠금은 죽은 것으로 보고 지운다
LOCK="/tmp/pixelcorp-watchdog.lock"
if [ -d "$LOCK" ] && [ -n "$(find "$LOCK" -maxdepth 0 -mmin +10 2>/dev/null)" ]; then
  rmdir "$LOCK" 2>/dev/null
fi
mkdir "$LOCK" 2>/dev/null || exit 0
trap 'rmdir "$LOCK" 2>/dev/null' EXIT

# 누가 서버를 켜거나 끄는 중이면(start-servers.sh의 잠금) 이번에는 건너뛴다
if [ -d /tmp/pixelcorp-servers.lock ] && [ -z "$(find /tmp/pixelcorp-servers.lock -maxdepth 0 -mmin +10 2>/dev/null)" ]; then
  exit 0
fi

# 사람이 일부러 껐으면(start-servers.sh stop이 남긴 표시) 아무것도 켜지 않는다. start가 표시를 지운다
if [ -f "$PROJECT_DIR/logs/.stopped" ]; then
  exit 0
fi

# LM Studio 서버: 꺼져 있으면 켠다 (모델은 에이전트가 부를 때 JIT로 올라간다)
LMS="$HOME/.lmstudio/bin/lms"
# 꺼져 있으면 "The server is not running."이라고 나오므로 "running"만 찾으면 켜진 것으로 잘못 본다 (2026-12-18 발견)
if [ -x "$LMS" ] && ! "$LMS" server status 2>&1 | grep -q "running on port"; then
  if "$LMS" server start --port 1234 >/dev/null 2>&1; then log "LM Studio 서버를 켰습니다"; else log "LM Studio 서버를 켜지 못했습니다"; fi
fi

# Docker(Colima): 꺼져 있으면 켠다. 개발 실행기가 Docker 안에서 돌아 꺼지면 모든 개발이 멈춘다
# (2026-12-17: Colima 가상 머신이 비정상 종료된 채 1시간 넘게 아무도 켜지 않았다)
if command -v colima >/dev/null 2>&1 && ! docker info >/dev/null 2>&1; then
  if colima start >/dev/null 2>&1; then log "Docker(Colima)를 켰습니다"; else log "Docker(Colima)를 켜지 못했습니다 (colima status 확인)"; fi
fi

# 모델 상시 적재(KEEP_MODELS_LOADED=1일 때만): 내려간 모델이 있으면 다시 올린다
models_note=$("$PROJECT_DIR/scripts/ensure-models.sh" 2>&1)
[ -n "$models_note" ] && log "$models_note"

# 살아 있는지만 본다: /health는 GitHub·LM Studio가 비정상이면 503이라, 그것으로 재시작하면 한도에 걸리거나
# 모델이 느릴 때마다 진행 중인 작업을 끊는다 (2026-12-22). / 는 외부 서비스를 부르지 않는다
backend=$(curl -s -m 5 -o /dev/null -w "%{http_code}" http://127.0.0.1:8000/)
dashboard=$(curl -s -m 5 -o /dev/null -w "%{http_code}" http://127.0.0.1:8080/)
# 연속 실패 횟수 (3번째 실패에 맥 알림을 한 번 띄우고, 정상으로 돌아오면 0으로 되돌린다)
FAILS_FILE="$PROJECT_DIR/logs/watchdog.failures"
fails=$(cat "$FAILS_FILE" 2>/dev/null); [[ "$fails" =~ ^[0-9]+$ ]] || fails=0
failed() {
  log "$1"
  fails=$((fails + 1))
  echo "$fails" > "$FAILS_FILE"
  # 맥 알림은 mac_notify.py와 같은 osascript 방식, .env의 MAC_NOTIFY=0이면 끈다
  if [ "$fails" -eq 3 ] && ! grep -qE '^MAC_NOTIFY=["'"'"']?0' "$PROJECT_DIR/agent-server/.env" 2>/dev/null; then
    osascript -e "display notification \"서버를 3번 연속 다시 켜지 못했습니다. logs/watchdog.log를 확인하세요\" with title \"$(basename "$PROJECT_DIR")\" subtitle \"감시 실패\"" >/dev/null 2>&1 || true
  fi
  exit 1
}

if [ "$backend" = "200" ] && [ "$dashboard" = "200" ]; then
  rm -f "$FAILS_FILE"
  exit 0
fi

# 백엔드가 살아 있으면 진행 중인 에이전트 작업을 끊지 않게 대시보드(Caddy)만 다시 켠다
if [ "$backend" = "200" ]; then
  log "대시보드만 응답 없음($dashboard): Caddy만 다시 켭니다"
  key=$(grep '^PIXELCORP_API_KEY=' "$PROJECT_DIR/agent-server/.env" 2>/dev/null | head -1 | cut -d'=' -f2- | tr -d "\"'")
  caddy stop >/dev/null 2>&1
  PIXELCORP_API_KEY="$key" PIXELCORP_DIST="$PROJECT_DIR/frontend/dist" \
    caddy start --config "$PROJECT_DIR/scripts/Caddyfile" >> "$PROJECT_DIR/logs/caddy.log" 2>&1
  # 켜기 명령이 성공해도 대시보드가 여전히 응답하지 않을 수 있어, 8080을 다시 확인한 결과로 성공을 판단한다
  # (켜기만 보고 실패 횟수를 지우면 계속 응답이 없어도 알림이 가지 않는다)
  dashboard=$(curl -s -m 5 -o /dev/null -w "%{http_code}" http://127.0.0.1:8080/)
  if [ "$dashboard" = "200" ]; then
    log "Caddy를 다시 켰습니다"
    rm -f "$FAILS_FILE"
  else
    failed "Caddy를 다시 켰지만 대시보드가 응답하지 않습니다($dashboard, logs/caddy.log 확인)"
  fi
  exit 0
fi

# 가상환경이 없으면 다시 켜도 바로 죽으므로 재시작하지 않는다 (2분마다 끝없이 재시작하지 않게)
if [ ! -x "$PROJECT_DIR/agent-server/venv/bin/python" ]; then
  failed "agent-server/venv가 없어 서버를 켜지 않았습니다 (./scripts/setup.sh 실행 필요)"
fi

# 위에서 Docker·모델을 켜는 몇 분 사이 사람이 껐을 수 있어 켜기 직전에 다시 본다
if [ -f "$PROJECT_DIR/logs/.stopped" ]; then
  exit 0
fi

log "백엔드 응답 없음(백엔드 $backend, 대시보드 $dashboard): 서버를 다시 켭니다"
# 백엔드가 죽은 상태라 작업 중 보호는 의미가 없으므로 --force로 정리하고 켠다 (끊긴 작업은 복구 순찰이 이어 간다)
if "$PROJECT_DIR/scripts/start-servers.sh" restart --force >> "$LOG" 2>&1; then
  log "서버를 다시 켰습니다"
  rm -f "$FAILS_FILE"
else
  failed "서버를 다시 켜지 못했습니다 (logs/backend.log 확인)"
fi
