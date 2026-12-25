#!/bin/bash
# 모델 상시 적재 (선택): agent-server/.env에 KEEP_MODELS_LOADED=1이면 개발자 모델(설정 창에서 고른 것, 없으면 DEVELOPMENT_MODEL)을 문맥 길이 MODEL_CONTEXT_LENGTH(기본 131072)로 올려 둔다.
# 처음 부를 때의 자동(JIT) 적재 시간(30초~1분)이 없어진다. 대신 모델 메모리(약 32GB)를 계속 쓴다.
# 추론 preset은 lms load로 고를 수 없어, 쓰려면 LM Studio에서 모델 기본 preset으로 지정해 둔다(LLM_REQUIRED_PRESET을 정하면 서버가 쓰기 전에 확인).
# start-servers.sh start와 watchdog.sh가 부른다. 꺼져 있으면(기본) 아무것도 하지 않는다.

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="$PROJECT_DIR/agent-server/.env"
LMS="$HOME/.lmstudio/bin/lms"

env_value() { grep "^$1=" "$ENV_FILE" 2>/dev/null | head -1 | cut -d'=' -f2- | tr -d "\"'"; }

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

[ "$(env_value KEEP_MODELS_LOADED)" = "1" ] || exit 0
[ -x "$LMS" ] || exit 0
# 모델이 받는 문맥 길이: 메모리가 작거나 모델 한도가 낮으면 줄인다
CONTEXT=$(env_value MODEL_CONTEXT_LENGTH); [ -n "$CONTEXT" ] || CONTEXT=131072

loaded=$("$LMS" ps --json 2>/dev/null | python3 -c 'import json,sys
try:
    print("\n".join(m.get("identifier", "") for m in json.load(sys.stdin)))
except Exception:
    pass')

model=$(current_model)
if [ -n "$model" ] && ! printf '%s\n' "$loaded" | grep -qxF "$model"; then
  # 식별자를 서버가 부르는 이름과 같게 둔다 (API 요청의 model 값과 맞아야 그 인스턴스를 쓴다)
  if "$LMS" load "$model" --identifier "$model" -c "$CONTEXT" -y >/dev/null 2>&1; then
    echo "모델 상시 적재: $model"
  else
    echo "모델 상시 적재 실패: $model (메모리가 부족하면 KEEP_MODELS_LOADED=0으로 끄세요)"
  fi
fi
