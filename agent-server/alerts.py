"""
대시보드 알림: 이상·긴급·병목·점검을 한곳에서 판단한다.
화면(GET /api/alerts)과 웹 푸시(push.py)가 같은 목록을 쓴다. subjects는 "이미 알린 것인지" 가리는 열쇠다.
"""
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

import inspection_fix
import project_flow

# 한 단계가 이 시간(분)을 넘겨 실행 중이면 지연. 개발은 실행 제한이 40분이라 그보다 길게 잡는다
SLOW_RUN_MINUTES = 30
SLOW_DEVELOPMENT_MINUTES = 45
SLOW_DELIVERY_MINUTES = 30
# 남은 GitHub 요청이 이보다 적으면 곧 모든 작업이 막힌다
GITHUB_LOW_REMAINING = 200
# 처리 중인 작업이 없는 상태가 이만큼 이어져야 병목으로 본다 (카드가 막 옮겨진 순간을 빼려고)
IDLE_CONFIRM_SECONDS = 10
HANDLED_WINDOW_SECONDS = 86400

STAGE_NAMES = {"pending": "대기", "kickoff": "착수", "development": "개발", "qa": "QA", "closed": "종료"}
AGENT_STAGES = {"kickoff", "development", "qa"}
HOLD_LABEL = "status/hold"
KICKOFF_ANCHOR = "kickoff-panel"
# 자료를 읽지 못했다는 알림 (화면에만 보이고 푸시로는 보내지 않는다)
UNREAD = "unread"
# 점검 자체가 실패한 저장소의 항목 (routers/inspection._inspect). 고칠 이상 항목이 아니다
INSPECT_FAILED = "점검하지 못했습니다"

# 처리 중인 작업이 없는 것으로 처음 보인 시각 (저장소#번호:단계 → 초)
_idle_since: Dict[str, float] = {}


def _short(repo: str) -> str:
    return repo.split("/")[-1]


def _ref(repo: str, number: int) -> str:
    return f"{_short(repo)}#{number}"


def _anchor(repo: str, number: int) -> str:
    return f"issue-{repo.replace('/', '--')}-{number}"


def _alert(kind: str, key: str, text: str, anchor: Optional[str] = None, subjects: Optional[List[str]] = None,
           finding: Optional[dict] = None) -> dict:
    return {"id": key, "kind": kind, "text": text, "anchor": anchor, "subjects": subjects or [key], "finding": finding}


def _waits_for_turn(issue: dict, issues: List[dict]) -> bool:
    """같은 계획의 앞 차례가 아직 열려 있어 기다리는 ROADMAP 작업인지"""
    own = project_flow.item_of(issue.get("body"))
    if not own:
        return False
    for other in issues:
        if other["repo"] != issue["repo"] or other["stage"] == "closed":
            continue
        item = project_flow.item_of(other.get("body"))
        if item and item[0] == own[0] and item[1] < own[1]:
            return True
    return False


def _handled(issues: List[dict], repo: str, text: str, now: float) -> bool:
    """이 점검 항목을 이미 맡은 이슈가 있는지 (열린 이슈, 또는 24시간 안에 닫힌 이슈)"""
    key = inspection_fix.finding_key(text)
    for issue in issues:
        if issue["repo"] != repo or inspection_fix.marker_key(issue.get("body")) != key:
            continue
        if issue["stage"] != "closed":
            return True
        closed = issue.get("closed_at")
        if closed:
            at = datetime.fromisoformat(closed.replace("Z", "+00:00"))
            at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
            if now - at.timestamp() < HANDLED_WINDOW_SECONDS:
                return True
    return False


def build(issues: List[dict], status: Dict[str, Any], waiting: List[tuple], health: Optional[dict], now: float,
          unread: Sequence[str] = ()) -> List[dict]:
    """알림 목록 (이상 → 긴급 → 병목 → 점검). waiting은 답을 기다리는 (저장소, 번호), unread는 읽지 못한 자료 이름"""
    alerts: List[dict] = []
    repos = (health or {}).get("repos", [])
    unread = [*unread, *(f"{_short(r['repo'])} 점검 결과" for r in repos
                         if any(f["text"].startswith(INSPECT_FAILED) for f in r["findings"]))]

    if status.get("llm") != "healthy":
        alerts.append(_alert("이상", "llm", "LM Studio(로컬 모델)가 응답하지 않습니다. 에이전트가 일을 하지 못합니다."))
    remaining = status.get("github_remaining")
    if remaining is not None and remaining < GITHUB_LOW_REMAINING:
        alerts.append(_alert("이상", "github", f"GitHub 요청 한도가 {remaining}회 남았습니다. 소진되면 재설정(최대 1시간)까지 모든 작업이 멈춥니다."))

    if unread:
        alerts.append(_alert("이상", UNREAD, f"일부 자료를 읽지 못해 빠진 알림이 있을 수 있습니다: {', '.join(unread)}"))

    if waiting:
        refs = ", ".join(_ref(r, n) for r, n in waiting)
        alerts.append(_alert("긴급", "kickoff", f"개발자가 답을 기다리는 이슈 {len(waiting)}건: {refs}", KICKOFF_ANCHOR,
                             [f"kickoff:{r}#{n}" for r, n in waiting]))
    open_issues = [i for i in issues if i["stage"] != "closed"]
    for name, chosen, tail in (
        ("stopped", [i for i in open_issues if i.get("stopped")], ". 상세보기에서 사유를 확인하세요."),
        ("high", [i for i in open_issues if i.get("priority") == "높음"], ""),
    ):
        if not chosen:
            continue
        label = "멈춘 이슈" if name == "stopped" else "중요도 높음 이슈"
        refs = ", ".join(_ref(i["repo"], i["id"]) for i in chosen)
        alerts.append(_alert("긴급", name, f"{label} {len(chosen)}건: {refs}{tail}", _anchor(chosen[0]["repo"], chosen[0]["id"]),
                             [f"{name}:{i['repo']}#{i['id']}" for i in chosen]))

    current = status.get("current")
    if current:
        minutes = int((now - current["started_at"]) // 60)
        if minutes >= (SLOW_DEVELOPMENT_MINUTES if current["stage"] == "development" else SLOW_RUN_MINUTES):
            repo, number = current["repo"], current["issue"]
            alerts.append(_alert("병목", f"slow:{repo}#{number}:{current['stage']}",
                                 f"{_ref(repo, number)}의 {STAGE_NAMES.get(current['stage'], current['stage'])} 단계가 {minutes}분째 실행 중입니다.",
                                 _anchor(repo, number)))
    for key, since in (status.get("delivery_since") or {}).items():
        minutes = int((now - since) // 60)
        if minutes < SLOW_DELIVERY_MINUTES:
            continue
        repo, number = key.split("#")
        # 새 프로젝트 준비도 같은 목록에 담겨 온다: PR 감시와 구분해 말한다
        text = (f"{_short(repo)}의 새 프로젝트 준비가 {minutes}분째 진행 중입니다." if key in (status.get("preparing") or [])
                else f"{_ref(repo, int(number))}의 PR 감시(CI·리뷰 반영)가 {minutes}분째 진행 중입니다.")
        alerts.append(_alert("병목", f"delivery:{key}", text, _anchor(repo, int(number))))

    # 서버가 처리하는 칸에 있는데 실행·대기·PR 감시 어디에도 없는 이슈
    active = set(status.get("queued") or []) | set(status.get("deliveries") or []) | {f"{r}#{n}" for r, n in waiting}
    if current:
        active.add(f"{current['repo']}#{current['issue']}")
    idle = {}
    for i in issues:
        if (i["stage"] in AGENT_STAGES and not i.get("stopped") and HOLD_LABEL not in (i.get("labels") or [])
                and f"{i['repo']}#{i['id']}" not in active and not _waits_for_turn(i, issues)):
            idle[f"{i['repo']}#{i['id']}:{i['stage']}"] = i
    for key in list(_idle_since):
        if key not in idle:
            del _idle_since[key]
    for key, i in idle.items():
        if now - _idle_since.setdefault(key, now) >= IDLE_CONFIRM_SECONDS:
            alerts.append(_alert("병목", f"idle:{key}",
                                 f"{_ref(i['repo'], i['id'])}이(가) {STAGE_NAMES[i['stage']]} 칸에 있지만 처리 중인 작업이 없습니다. "
                                 "서버가 10분 안에 자동으로 다시 시작합니다. 계속 멈춰 있으면 이슈의 실패 코멘트를 확인하세요.",
                                 _anchor(i["repo"], i["id"])))

    # 점검: 저장소마다 아직 아무도 맡지 않은 심각·경고 항목 하나
    for repo_health in repos:
        repo = repo_health["repo"]
        found = next((f for f in repo_health["findings"]
                      if f["level"] in ("심각", "경고") and not f["text"].startswith(INSPECT_FAILED)
                      and not _handled(issues, repo, f["text"], now)), None)
        if found:
            alerts.append(_alert("점검", f"finding:{repo}:{inspection_fix.finding_key(found['text'])}",
                                 f"{_short(repo)} {found['level']}: {found['text']}",
                                 finding={"repo": repo, "level": found["level"], "text": found["text"],
                                          "checked_at": (health or {}).get("checked_at", "")}))
    return alerts
