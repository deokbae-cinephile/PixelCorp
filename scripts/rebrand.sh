#!/bin/bash
# 폴더 이름·위치가 바뀌면 맞춘다: 실행 명령 링크·자동 시작 경로, 그리고 앱 이름이 바뀌었으면 그림(파비콘·로고·공유 이미지)과 더블클릭 앱.
# setup.sh와 서버 시작(start-servers.sh start)이 자동으로 부른다. 이름이 그대로면 아무것도 하지 않는다.
# 앱 이름: agent-server/.env의 APP_NAME, 없으면 프로젝트 폴더 이름 (frontend/appName.ts)

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
FRONTEND="$PROJECT_DIR/frontend"
STAMP="$FRONTEND/public/.brand-name"

# 폴더를 옮기거나 이름을 바꿨으면 폴더 밖에 남은 옛 경로부터 바로잡는다
# git worktree(.git이 파일)에서는 하지 않는다: 작업용 사본이 운영 링크·자동 시작을 가져가면 안 된다
if [ ! -f "$PROJECT_DIR/.git" ]; then
# 1) 실행 명령 링크(~/.local/bin/pixelcorp): 이 프로젝트가 만든 링크일 때만 새 경로로 다시 건다
LINK="$HOME/.local/bin/pixelcorp"
if [ -L "$LINK" ] && [ "$(readlink "$LINK")" != "$PROJECT_DIR/scripts/pixelcorp" ] && [[ "$(readlink "$LINK")" == */scripts/pixelcorp ]]; then
  ln -sf "$PROJECT_DIR/scripts/pixelcorp" "$LINK" && echo "  ✅ 실행 명령을 새 폴더 경로로 다시 연결"
fi
# 2) 자동 시작(launchd): 등록해 뒀는데 옛 경로를 가리키면 새 경로로 다시 등록한다 (등록하지 않았으면 건드리지 않는다)
PLIST="$HOME/Library/LaunchAgents/com.pixelcorp.watchdog.plist"
if [ -f "$PLIST" ] && ! grep -qF "$PROJECT_DIR/scripts/watchdog.sh" "$PLIST"; then
  "$PROJECT_DIR/scripts/install-autostart.sh" >/dev/null 2>&1 && echo "  ✅ 자동 시작을 새 폴더 경로로 다시 등록" \
    || echo "  ⚠️  자동 시작을 다시 등록하지 못했습니다 (./scripts/install-autostart.sh)"
fi
fi

# 3) 앱 이름이 바뀌었으면 그림과 더블클릭 앱을 새로 만든다
NAME="$(cd "$FRONTEND" && node -e "import('./appName.ts').then(m => console.log(m.appName()))" 2>/dev/null)"
if [ -z "$NAME" ]; then
  echo "  ⚠️  앱 이름을 읽지 못해 그림을 그대로 둡니다 (Node.js 24 이상 필요)"
  exit 0
fi
OLD="$(cat "$STAMP" 2>/dev/null)"
if [ "$NAME" = "$OLD" ]; then
  # 이름이 그대로여도 더블클릭 앱이 없으면 만든다 (앱은 저장소에 넣지 않고 기기마다 만든다)
  if [ ! -d "$PROJECT_DIR/$NAME on.app" ]; then
    "$PROJECT_DIR/scripts/install-launcher.sh" >/dev/null 2>&1 && echo "  ✅ 실행 앱: $NAME on.app"
  fi
  exit 0
fi

echo "  → 앱 이름이 '$OLD'에서 '$NAME'(으)로 바뀌어 그림과 실행 앱을 새로 만듭니다..."
# 그림은 브라우저로 그린다. 브라우저가 없으면 한 번 받고 다시 그린다
if ! (cd "$FRONTEND" && node scripts/brand-images.mjs 2>/dev/null); then
  echo "  → 그림을 그릴 브라우저를 받습니다(처음 한 번, 몇 분)..."
  (cd "$FRONTEND" && npx --yes playwright install chromium >/dev/null 2>&1 && node scripts/brand-images.mjs) \
    || { echo "  ⚠️  그림을 새로 그리지 못했습니다 (cd frontend && node scripts/brand-images.mjs 로 다시 시도)"; exit 0; }
fi

# 새 이름의 더블클릭 앱을 먼저 만들고, 만들어졌을 때만 옛 이름의 앱을 지운다 (실패해도 켤 수단이 남게)
if "$PROJECT_DIR/scripts/install-launcher.sh" >/dev/null 2>&1 && [ -d "$PROJECT_DIR/$NAME on.app" ]; then
  echo "  ✅ 실행 앱: $NAME on.app"
  if [ -n "$OLD" ] && [ "$OLD" != "$NAME" ] && [ -d "$PROJECT_DIR/$OLD on.app" ]; then
    rm -rf "${PROJECT_DIR:?}/$OLD on.app"
  fi
else
  echo "  ⚠️  실행 앱을 만들지 못했습니다 (./scripts/install-launcher.sh 로 다시 시도). 옛 앱은 그대로 둡니다"
fi
