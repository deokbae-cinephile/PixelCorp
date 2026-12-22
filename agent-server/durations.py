"""
이슈의 소요 시간 기록: 이슈 생성·종료 시각과 서버가 남긴 코멘트(착수 시작·질문·답변·기획서·PR·재작업)로
단계별로 얼마나 걸렸는지 계산한다 (모델·GitHub 호출 없는 순수 함수)

구간은 "앞 표식부터 다음 표식까지"를 앞 표식이 가리키는 상태에 더한다. 재작업으로 여러 번 돌면 합친다.
"""

import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from task_types import (ANSWER_HEADER, DESIGN_SPEC_HEADER, DESIGN_STARTED, DEV_STARTED, KICKOFF_STARTED,
                        LEGACY_KICKOFF_STARTED, PLAN_HEADER, QUESTION_HEADER, has_header)

# 상태 이름과 화면·코멘트에 쓰는 이름 (보여 주는 순서대로)
# v4.0.0: 옛 QA(PR 감시)는 개발에 합쳐 센다
LABELS = {"pending": "대기", "kickoff": "기획", "waiting": "답 대기", "design": "디자인", "development": "개발"}
# 종료 코멘트에 소요 시간을 남길 때의 머리말
RECORD_PREFIX = "⏱️ **소요 시간**:"
_PR_OPENED = re.compile(r"PR #\d+을 올렸")
_REWORK_HEADER = "## ↩️ 대기로 돌려보냈어요"


def _moment(iso: Optional[str]) -> Optional[datetime]:
    if not iso:
        return None
    try:
        moment = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _state_after(body: str) -> str:
    """이 코멘트 뒤의 상태 (상태를 바꾸지 않는 코멘트면 빈 문자열)"""
    body = (body or "").strip()
    if body.startswith((KICKOFF_STARTED, LEGACY_KICKOFF_STARTED)) or body.startswith(ANSWER_HEADER):
        return "kickoff"
    if body.startswith(DESIGN_STARTED):
        return "design"
    if body.startswith(DESIGN_SPEC_HEADER):
        # 디자인 명세 뒤에도 앞 작업을 기다릴 수 있다: 개발 시작 표식이 오면 그 사이를 대기로 센다
        return "planned"
    if body.startswith(QUESTION_HEADER):
        return "waiting"
    if body.startswith(PLAN_HEADER):
        # 기획서 뒤에는 바로 개발하거나 앞 작업을 기다린다: 개발 시작 표식이 오면 그 사이를 대기로 센다
        return "planned"
    if body.startswith(DEV_STARTED):
        return "development"
    if _PR_OPENED.search(body.splitlines()[0] if body else ""):
        # PR 감시: v4.0.0부터 개발에 합쳐 센다 (기획서 뒤 대기 구분을 위해 내부에서만 따로 둔다)
        return "review"
    if has_header(body, _REWORK_HEADER):
        return "pending"
    return ""


def timeline(created_at: Optional[str], closed_at: Optional[str], comments: List[Dict[str, Any]]) -> Dict[str, Any]:
    """{"total_seconds", "stages": {상태: 초}, "closed"}. closed_at이 없으면 지금까지의 경과다(진행 중)"""
    start = _moment(created_at)
    end = _moment(closed_at) or datetime.now(timezone.utc)
    stages = {name: 0 for name in LABELS}
    if not start or end < start:
        return {"total_seconds": 0, "stages": stages, "closed": bool(closed_at)}
    state, since = "pending", start
    for c in comments:
        at = _moment(c.get("created_at"))
        nxt = _state_after(c.get("body") or "")
        if not at or not nxt or at < since or at > end:
            continue
        # 기획서 뒤 구간: 개발 시작 표식이 이어지면 앞 작업을 기다린 대기, 아니면(옛 이슈) 개발로 센다
        bucket = ("pending" if nxt == "development" else "development") if state == "planned" else state
        stages["development" if bucket == "review" else bucket] += int((at - since).total_seconds())
        state, since = nxt, at
    stages["development" if state in ("planned", "review") else state] += int((end - since).total_seconds())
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
    """"총 40분 (대기 1분 · 기획 3분 · 디자인 5분 · 개발 31분)" (0초인 구간은 뺀다)"""
    if not line.get("total_seconds"):
        return ""
    parts = [f"{LABELS[name]} {human(sec)}" for name, sec in line["stages"].items() if sec > 0]
    return f"총 {human(line['total_seconds'])}" + (f" ({' · '.join(parts)})" if parts else "")
