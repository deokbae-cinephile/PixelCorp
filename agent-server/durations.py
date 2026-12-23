"""
이슈의 소요 시간 기록: 이슈 생성·종료 시각과 서버가 남긴 코멘트(착수 시작·질문·답변·착수 완료·개발 시작·PR·보류·재작업)로
단계별로 얼마나 걸렸는지 계산한다 (모델·GitHub 호출 없는 순수 함수)

구간은 "앞 표식부터 다음 표식까지"를 앞 표식이 가리키는 상태에 더한다. 재작업으로 여러 번 돌면 합친다.
"""

import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from task_types import (ANSWER_HEADER, DESIGN_STARTED, DEV_STARTED, HOLD_PREFIX, KICKOFF_DONE, KICKOFF_STARTED,
                        LEGACY_KICKOFF_STARTED, PLAN_HEADER, QUESTION_HEADER, has_header, moment)

# 상태 이름과 화면·코멘트에 쓰는 이름 (보여 주는 순서대로, v2.0.0: 대기 → 착수 → 개발 → QA)
LABELS = {"pending": "대기", "kickoff": "착수", "waiting": "답 대기", "development": "개발", "qa": "QA"}
# 기획자·디자이너가 있던 때의 디자인 명세 (옛 이슈는 그 뒤를 기획서 뒤처럼 센다)
_OLD_DESIGN_SPEC = "## 🎨 디자인 명세"
# 종료 코멘트에 소요 시간을 남길 때의 머리말
RECORD_PREFIX = "⏱️ **소요 시간**:"
# PR을 올렸거나, 올린 직후 서버가 꺼져 감시를 이어서 시작한 코멘트
_PR_WATCHED = re.compile(r"PR #\d+(?:을 올렸| 감시를 이어서)")
_REWORK_HEADER = "## ↩️ 대기로 돌려보냈어요"


def _state_after(body: str) -> str:
    """이 코멘트 뒤의 상태 (상태를 바꾸지 않는 코멘트면 빈 문자열)"""
    body = (body or "").strip()
    if body.startswith((KICKOFF_STARTED, LEGACY_KICKOFF_STARTED)) or body.startswith(ANSWER_HEADER):
        return "kickoff"
    if body.startswith(QUESTION_HEADER):
        return "waiting"
    if body.startswith((PLAN_HEADER, DESIGN_STARTED, _OLD_DESIGN_SPEC)):
        # 옛 이슈의 기획서·디자인 단계 뒤: 개발 시작 표식이 오면 그 사이를 대기로, 아니면 개발로 센다
        return "planned"
    if body.startswith(KICKOFF_DONE):
        return "handed"
    if body.startswith(HOLD_PREFIX):
        return "pending"
    if body.startswith(DEV_STARTED):
        return "development"
    if _PR_WATCHED.search(body.splitlines()[0] if body else ""):
        # PR을 올린 뒤부터 병합(종료)까지가 QA다
        return "qa"
    if has_header(body, _REWORK_HEADER):
        return "pending"
    return ""


def timeline(created_at: Optional[str], closed_at: Optional[str], comments: List[Dict[str, Any]]) -> Dict[str, Any]:
    """{"total_seconds", "stages": {상태: 초}, "closed"}. closed_at이 없으면 지금까지의 경과다(진행 중)"""
    start = moment(created_at)
    end = moment(closed_at) or datetime.now(timezone.utc)
    stages = {name: 0 for name in LABELS}
    if not start or end < start:
        return {"total_seconds": 0, "stages": stages, "closed": bool(closed_at)}
    state, since = "pending", start
    for c in comments:
        at = moment(c.get("created_at"))
        nxt = _state_after(c.get("body") or "")
        if not at or not nxt or at < since or at > end:
            continue
        bucket = state
        if state == "planned":
            # 옛 기획서 뒤 구간: 개발 시작 표식이 이어지면 앞 작업을 기다린 대기, 아니면 개발로 센다
            bucket = "pending" if nxt == "development" else "development"
        elif state == "handed":
            # 착수를 마친 뒤는 앞 작업을 기다린 대기. 개발 시작 표식 없이 PR이 나오는 문서 이슈는 그 사이가 개발이다
            bucket = "development" if nxt == "qa" else "pending"
        stages[bucket] += int((at - since).total_seconds())
        state, since = nxt, at
    stages[{"planned": "development", "handed": "pending"}.get(state, state)] += int((end - since).total_seconds())
    return {"total_seconds": int((end - start).total_seconds()), "stages": stages, "closed": bool(closed_at)}


def human(seconds: int) -> str:
    """초를 "1시간 5분", "12분 30초", "40초"처럼 적는다"""
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}시간 {minutes}분"
    if minutes:
        return f"{minutes}분 {secs}초" if secs else f"{minutes}분"
    return f"{secs}초"


def summary(line: Dict[str, Any]) -> str:
    """"총 40분 (대기 1분 · 착수 3분 · 개발 26분 · QA 10분)" (0초인 구간은 뺀다)"""
    if not line.get("total_seconds"):
        return ""
    parts = [f"{LABELS[name]} {human(sec)}" for name, sec in line["stages"].items() if sec > 0]
    return f"총 {human(line['total_seconds'])}" + (f" ({' · '.join(parts)})" if parts else "")
