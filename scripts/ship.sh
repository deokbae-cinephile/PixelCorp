#!/bin/bash
# PR 병합과 릴리스를 한 번에 한다 (AGENTS.md 릴리스 규칙)
# 사용법: ./scripts/ship.sh <브랜치> <버전>   예: ./scripts/ship.sh fix/foo 0.38.0
# 순서: CI 통과 확인 → CodeRabbit 리뷰 확인 → PR 내용 검사(링크·venv·node_modules) → squash 병합(브랜치 삭제) → main 최신화 → CHANGELOG의 그 버전 절로 v<버전> 릴리스 → 버전 백업(RELEASE_BACKUP_SCRIPT가 있을 때)

set -e

if [ $# -ne 2 ]; then
  echo "사용법: $0 <브랜치> <버전>" >&2
  exit 1
fi
BRANCH="$1"
VERSION="$2"
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"
# 저장소는 origin 주소에서 읽는다 (계정 이름을 박아 두지 않는다)
REPO="$(git remote get-url origin | sed -E 's#^.*github\.com[:/]##; s#\.git$##')"

# CHANGELOG에 그 버전 절이 없으면 릴리스 본문이 비므로 병합 전에 멈춘다
NOTES=$(mktemp)
trap 'rm -f "$NOTES"' EXIT
awk -v v="$VERSION" '$0 ~ "^## \\[?"v"\\]? " {f=1; next} /^## / {if (f) exit} f' CHANGELOG.md > "$NOTES"
if [ ! -s "$NOTES" ]; then
  echo "CHANGELOG.md에 ## $VERSION 절이 없습니다. 병합하지 않았습니다." >&2
  exit 1
fi

# 필수 검사가 하나라도 실패했으면 병합하지 않는다 (CodeRabbit은 리뷰 도구라 제외)
# 조회가 실패하거나 검사가 하나도 없으면 통과로 치지 않는다: 통과한 필수 검사가 1개 이상이어야 한다
CHECKS_RC=0
CHECKS=$(gh pr checks "$BRANCH" --repo "$REPO" 2>/dev/null) || CHECKS_RC=$?
REQUIRED=$(printf '%s\n' "$CHECKS" | awk -F'\t' 'NF > 1 && tolower($1) !~ /^coderabbit/')
if [ -z "$REQUIRED" ] || printf '%s\n' "$REQUIRED" | grep -q -E $'\t(fail|pending)\t' \
  || ! printf '%s\n' "$REQUIRED" | grep -q $'\tpass\t'; then
  echo "CI가 통과하지 않았거나 진행 중이거나 검사가 없습니다. 병합하지 않았습니다." >&2
  exit 1
fi
# 종료 코드가 0이 아니면 CodeRabbit 검사가 아직 끝나지 않은 경우만 넘어간다 (그 밖은 조회 실패로 본다)
if [ "$CHECKS_RC" -ne 0 ] && ! printf '%s\n' "$CHECKS" | awk -F'\t' 'tolower($1) ~ /^coderabbit/ {print $2}' | grep -q -E '^(fail|pending)$'; then
  echo "CI 검사 조회에 실패했습니다(종료 코드 $CHECKS_RC). 병합하지 않았습니다." >&2
  exit 1
fi

# CodeRabbit 리뷰를 받지 않은 PR은 병합하지 않는다 (별 10개 미만 공개 저장소는 자동 리뷰가 없어 `@coderabbitai review` 코멘트로 직접 요청한다)
# 작성자는 CodeRabbit 봇 계정과 정확히 같아야 한다 (이름에 coderabbit이 든 다른 계정의 리뷰는 인정하지 않는다)
REVIEWS=$(gh pr view "$BRANCH" --repo "$REPO" --json reviews -q '[.reviews[] | select(.author.login == "coderabbitai" or .author.login == "coderabbitai[bot]")] | length') || REVIEWS=""
# 지적이 없으면 CodeRabbit은 정식 리뷰 없이 코멘트와 검사 통과(pass)만 남긴다: 이 검사 통과도 리뷰를 받은 것으로 본다
# (건너뜀 skipping은 리뷰를 요청하지 않은 것이라 치지 않는다)
REVIEW_CHECK=$(printf '%s\n' "$CHECKS" | awk -F'\t' 'tolower($1) ~ /^coderabbit/ {print $2}' | head -1)
# 조회에 실패해 개수를 모르면 리뷰가 없는 것으로 보고 병합하지 않는다
if [ "$REVIEW_CHECK" != "pass" ] && { ! [[ "$REVIEWS" =~ ^[0-9]+$ ]] || [ "$REVIEWS" -eq 0 ]; }; then
  echo "CodeRabbit 리뷰가 없습니다. PR에 '@coderabbitai review' 코멘트로 요청하고, 리뷰를 반영한 뒤 다시 실행하세요. 병합하지 않았습니다." >&2
  exit 1
fi

# PR 내용 검사: 심볼릭 링크(모드 120000)나 venv·node_modules 경로가 들어 있으면 병합하지 않는다
# (worktree에서 venv를 링크로 만들어 커밋한 사고가 있었다). 확인한 머리 커밋 그대로만 병합한다
refuse_content() { echo "PR 내용 검사: $1 병합하지 않았습니다." >&2; exit 1; }
FILES=$(gh pr diff "$BRANCH" --repo "$REPO" --name-only) || refuse_content "바뀐 파일 목록을 읽지 못했습니다."
HEAD_SHA=$(gh pr view "$BRANCH" --repo "$REPO" --json headRefOid -q .headRefOid) || HEAD_SHA=""
[ -n "$HEAD_SHA" ] || refuse_content "PR 머리 커밋을 읽지 못했습니다."
git fetch -q origin "$BRANCH" || refuse_content "브랜치를 받아 오지 못했습니다."
TREE=$(git ls-tree -r "$HEAD_SHA") || refuse_content "머리 커밋의 파일 목록을 읽지 못했습니다."
LINKS=$(printf '%s\n' "$TREE" | awk -F'\t' '$1 ~ /^120000 / {print $2}')
[ -z "$LINKS" ] || refuse_content "심볼릭 링크가 있습니다: $(echo $LINKS)."
BAD=$(printf '%s\n%s\n' "$FILES" "$(printf '%s\n' "$TREE" | cut -f2)" | grep -E '(^|/)(\.?venv|node_modules)(/|$)' | sort -u)
[ -z "$BAD" ] || refuse_content "venv·node_modules 경로가 있습니다: $(echo $BAD | head -c 300)."

gh pr merge "$BRANCH" --repo "$REPO" --squash --delete-branch --match-head-commit "$HEAD_SHA" >/dev/null
git checkout -q main
git pull -q --ff-only origin main
git branch -D -q "$BRANCH" 2>/dev/null || true

printf '\n전체 변경 기록: [CHANGELOG.md](https://github.com/%s/blob/main/CHANGELOG.md)\n' "$REPO" >> "$NOTES"
gh release create "v$VERSION" --repo "$REPO" --target "$(git rev-parse HEAD)" --title "v$VERSION" --notes-file "$NOTES" >/dev/null
echo "병합·릴리스 완료: $(git log --oneline -1) / v$VERSION"

# 버전 백업: agent-server/.env의 RELEASE_BACKUP_SCRIPT(실행할 백업 스크립트 경로)가 있으면 릴리스 직후 돌린다.
# 경로는 기기마다 달라 코드에 박지 않는다. 비어 있으면 건너뛴다 (백업이 실패해도 릴리스는 이미 끝났다)
# .env 값은 따옴표·줄 끝 주석을 벗겨 읽는다 (.env를 실행하지 않는다)
env_value() {
  local v
  v="$(grep -E "^[[:space:]]*$1[[:space:]]*=" "$PROJECT_DIR/agent-server/.env" 2>/dev/null | tail -1 | cut -d= -f2-)"
  v="$(printf '%s' "$v" | sed -E 's/^[[:space:]]+//; s/[[:space:]]+#.*$//; s/[[:space:]]+$//')"
  v="${v#\"}"; v="${v%\"}"; v="${v#\'}"; v="${v%\'}"
  printf '%s' "$v"
}
BACKUP="${RELEASE_BACKUP_SCRIPT:-$(env_value RELEASE_BACKUP_SCRIPT)}"
BACKUP="${BACKUP/#\~/$HOME}"
if [ -n "$BACKUP" ]; then
  if [ -x "$BACKUP" ]; then
    echo "버전 백업 중: $BACKUP"
    # 마지막 두 줄만 보이되 백업의 실패 코드는 살린다 (tail의 성공에 가려지지 않게)
    ( set -o pipefail; "$BACKUP" 2>&1 | tail -2 ) || echo "⚠️  백업이 실패했습니다. 나중에 다시 실행하세요: $BACKUP"
  else
    echo "⚠️  RELEASE_BACKUP_SCRIPT를 실행할 수 없습니다: $BACKUP"
  fi
fi
