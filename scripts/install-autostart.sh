#!/bin/bash
# 자동 시작·재시작 감시를 launchd에 등록한다 (로그인할 때와 2분마다 scripts/watchdog.sh 실행)
# 사용법: ./scripts/install-autostart.sh          등록
#         ./scripts/install-autostart.sh --remove 해제
# 먼저 할 일: 프로젝트가 ~/Documents 아래라 macOS가 막으므로,
#   시스템 설정 > 개인정보 보호 및 보안 > 전체 디스크 접근 권한에 /bin/bash 를 추가한다.

set -e
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.pixelcorp.watchdog"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"

# 예전 방식(com.pixelcorp.servers)이 남아 있으면 함께 지운다
launchctl bootout "$DOMAIN/com.pixelcorp.servers" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/com.pixelcorp.servers.plist"

if [ "$1" = "--remove" ]; then
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "자동 시작·감시를 해제했습니다."
  exit 0
fi

chmod +x "$PROJECT_DIR/scripts/watchdog.sh"
mkdir -p "$HOME/Library/LaunchAgents" "$PROJECT_DIR/logs"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>$PROJECT_DIR/scripts/watchdog.sh</string>
  </array>
  <!-- 감시 스크립트는 서버를 띄우고 바로 끝난다. 기본값이면 launchd가 스크립트가 끝날 때 띄운 서버까지 함께 종료하므로 남겨 두게 한다 -->
  <key>AbandonProcessGroup</key>
  <true/>
  <key>RunAtLoad</key>
  <true/>
  <key>StartInterval</key>
  <integer>120</integer>
  <key>StandardOutPath</key>
  <string>$PROJECT_DIR/logs/watchdog.launchd.log</string>
  <key>StandardErrorPath</key>
  <string>$PROJECT_DIR/logs/watchdog.launchd.log</string>
</dict>
</plist>
EOF

# 이미 등록돼 있으면 새 설정으로 다시 올린다
launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$PLIST"
echo "등록했습니다: 로그인할 때와 2분마다 서버·LM Studio를 확인하고, 꺼져 있으면 켭니다."
echo "확인: tail -f $PROJECT_DIR/logs/watchdog.log"
echo "'Operation not permitted'가 보이면 /bin/bash에 전체 디스크 접근 권한을 준 뒤 다시 실행하세요."
