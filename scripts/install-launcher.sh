#!/bin/bash
# 실행 앱 만들기: scripts/pixelcorp-on.applescript 로 "<앱 이름> on.app"을 만들고 아이콘을 프로젝트 로고로 넣는다.
# 앱 이름은 .env의 APP_NAME, 없으면 프로젝트 폴더 이름 (frontend/appName.ts)
# 사용법: ./scripts/install-launcher.sh [만들 폴더]
#   폴더를 주지 않으면 프로젝트 맨 위에 만든다 (앱은 저장소에 넣지 않고 기기마다 만든다, rebrand.sh도 이 스크립트를 부른다).
#   응용 프로그램에 두려면: ./scripts/install-launcher.sh ~/Applications  (Launchpad·Spotlight에서 "<앱 이름> on")
# 앱은 자기 위치에서 프로젝트를 찾고, 다른 폴더로 옮겼으면 setup.sh가 등록한 ~/.local/bin/pixelcorp 를 쓴다.

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
TARGET_DIR="${1:-$PROJECT_DIR}"
NAME="$(cd "$PROJECT_DIR/frontend" && node -e "import('./appName.ts').then(m => console.log(m.appName()))" 2>/dev/null)"
[ -n "$NAME" ] || NAME="$(basename "$PROJECT_DIR")"
APP="$TARGET_DIR/$NAME on.app"
mkdir -p "$TARGET_DIR"

# 앱 아이콘을 프로젝트 로고로 바꾼다 (화면의 앱 아이콘과 같은 그림). 실패해도 앱은 기본 아이콘으로 동작한다
apply_logo() {
  local logo="$PROJECT_DIR/frontend/public/logo-512-dark.png"
  local work; work="$(mktemp -d)"; local set="$work/logo.iconset"
  [ -f "$logo" ] || return 1
  mkdir -p "$set"
  # macOS가 요구하는 크기별 그림을 만든다 (16~512와 각 2배)
  for size in 16 32 128 256 512; do
    sips -z "$size" "$size" "$logo" --out "$set/icon_${size}x${size}.png" >/dev/null 2>&1 || return 1
    sips -z "$((size * 2))" "$((size * 2))" "$logo" --out "$set/icon_${size}x${size}@2x.png" >/dev/null 2>&1 || return 1
  done
  iconutil -c icns "$set" -o "$APP/Contents/Resources/applet.icns" || return 1
  rm -rf "$work"
  # macOS는 기본 아이콘 묶음(Assets.car, CFBundleIconName)이 있으면 그것을 먼저 쓴다: 빼야 로고(applet.icns)가 보인다
  rm -f "$APP/Contents/Resources/Assets.car"
  /usr/libexec/PlistBuddy -c "Delete :CFBundleIconName" "$APP/Contents/Info.plist" >/dev/null 2>&1 || true
  # 안의 파일을 바꿨으므로 서명을 다시 하고, Finder가 새 아이콘을 읽게 수정 시각을 바꾼다
  codesign --force --deep -s - "$APP" >/dev/null 2>&1
  touch "$APP"
}

# 안내 창의 이름을 앱 이름으로 바꿔 컴파일한다 (원본에는 __APP_NAME__ 자리만 있다)
SRC="$(mktemp -t launcher).applescript"
# 이름을 AppleScript 문자열 규칙(역슬래시·따옴표)으로 바꾼 뒤, sed 치환용으로 한 번 더 바꾼다
AS_NAME="$(printf '%s' "$NAME" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')"
sed "s/__APP_NAME__/$(printf '%s' "$AS_NAME" | sed 's/[\/&\\]/\\&/g')/g" "$PROJECT_DIR/scripts/pixelcorp-on.applescript" > "$SRC"
if osacompile -o "$APP" "$SRC"; then
  rm -f "$SRC"
  apply_logo || echo "  ℹ️  로고 아이콘을 넣지 못해 기본 아이콘을 씁니다"
  echo "✅ 실행 앱을 만들었습니다: $APP"
  echo "   더블클릭하면 서버를 켜고 대시보드를 엽니다. 처음 실행할 때 터미널 제어를 허용해 주세요."
else
  echo "⚠️  실행 앱을 만들지 못했습니다 (osacompile 오류)"
  exit 1
fi
