"""
점검 API: 계정의 저장소마다 버전·열린 PR·최신 PR과 이상 항목(CI, 의존성, 릴리스, 오래된 PR)을 판정해 돌려준다
"""

import asyncio
import json
import os
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends

import app_name
from auth import verify_api_key
from common import logger
from orchestrator import orchestrator
from repo_health import LEVELS, assess
from websocket import manager
import common
import inspection_fix
import mac_notify
import project_flow

router = APIRouter()

# 저장소마다 GitHub 호출이 10번 안팎이라 결과를 잠시 함께 쓴다 (화면의 "다시 점검"은 refresh=true로 새로 읽는다)
REPO_HEALTH_CACHE_SECONDS = float(os.getenv("REPO_HEALTH_CACHE_SECONDS", "300"))
# 점검에서 뺄 저장소 이름 (쉼표 구분). 대시보드 자신(PixelCorp)은 점검 대상이 아니다. 프로필 저장소(계정명/계정명)는 항상 뺀다
def excluded() -> set:
    """점검에서 뺄 저장소 이름. 비우면 이 서비스 저장소(프로젝트 폴더 이름). 보이는 이름(APP_NAME)과는 상관없다"""
    return {n.strip() for n in (os.getenv("INSPECTION_EXCLUDE", "").strip() or app_name.folder()).split(",") if n.strip()}
_cache: dict = {"at": 0.0, "body": None}
_lock = asyncio.Lock()


def _on_broadcast(message: dict):
    """이슈가 종료되면(점검 이슈 자동 종료 등) 점검 결과도 바뀌었을 수 있어 캐시를 비운다"""
    if message.get("type") == "issue_updated" and message.get("new_stage") == "closed":
        _cache["at"] = 0.0


manager.listeners.append(_on_broadcast)


async def _inspect(full_name: str) -> dict:
    """한 저장소 점검 (실패하면 그 저장소만 '경고'로 표시하고 나머지는 계속)"""
    try:
        snap = await asyncio.to_thread(orchestrator.github.repo_snapshot, full_name)
        return assess(snap)
    except Exception as e:
        logger.warning("저장소 점검 실패", repo=full_name, error=str(e))
        return {
            "repo": full_name, "url": f"https://github.com/{full_name}", "version": None, "release": None,
            "open_pull_count": 0, "latest_pull": None, "ci": None, "level": "경고",
            "findings": [{"level": "경고", "text": f"점검하지 못했습니다: {e}"}],
        }


async def _load() -> dict:
    repos = await asyncio.to_thread(orchestrator.github.get_repos)
    # 프로필 README 저장소(계정명/계정명)와 제외 목록은 점검에서 뺀다
    names = [
        r["full_name"] for r in repos
        if r["full_name"].split("/")[0] != r["name"] and r["name"] not in excluded()
    ]
    results = await asyncio.gather(*(_inspect(n) for n in names))
    # 무거운 등급이 위로, 같으면 이름순
    results.sort(key=lambda r: (LEVELS.index(r["level"]), r["repo"].lower()))
    return {"checked_at": datetime.now(timezone.utc).isoformat(), "repos": results}


@router.get("/api/repo-health")
async def repo_health(refresh: bool = False, api_key: str = Depends(verify_api_key)):
    """저장소 점검 결과 (등급: 심각·경고·주의·정상)"""
    async with _lock:
        fresh = _cache["body"] is not None and time.time() - _cache["at"] < REPO_HEALTH_CACHE_SECONDS
        if refresh or not fresh:
            _cache.update(at=time.time(), body=await _load())
        return _cache["body"]


# 자동 점검: 서버가 주기적으로 점검해 이상 항목을 스스로 이슈로 등록하고(대표가 버튼을 누르지 않아도 되게), CI가 통과한 봇 PR을 병합한다
INSPECTION_AUTO_SECONDS = float(os.getenv("INSPECTION_AUTO_SECONDS", "1800"))
INSPECTION_AUTO_START_SECONDS = float(os.getenv("INSPECTION_AUTO_START_SECONDS", "60"))
# 같은 항목의 점검 이슈가 닫힌 뒤 이 시간(초) 안에는 다시 등록하지 않는다 (해결 직후 점검 반영이 늦거나, 대표가 종료한 항목이 곧바로 되살아나지 않게)
REREGISTER_COOLDOWN_SECONDS = 86400
# 새 프로젝트 진행 중에 기본 브랜치 CI 실패를 알린 (저장소, 커밋): 같은 커밋은 한 번만 알린다
_ci_alerted: set = set()
# 점검 등급 → 이슈 중요도 (화면 RepoHealthPanel과 같다)
LEVEL_PRIORITY = {"심각": "높음", "경고": "보통", "주의": "낮음"}


def _finding_body(repo: str, level: str, text: str, checked_at: str) -> str:
    """점검 이슈 본문 (화면에서 등록한 것과 같은 양식, 맨 위에 종류 표식)"""
    return "\n".join([
        f"<!-- inspection: {inspection_fix.finding_key(text)} -->",
        f"점검에서 발견한 **{level}** 항목입니다. 서버가 자동으로 등록했습니다.",
        "",
        f"- 저장소: `{repo}`",
        f"- 항목: {text}",
        f"- 점검 시각: {checked_at}",
        "",
        "원인을 확인해 고쳐 주세요. 저장소 설정처럼 코드로 고칠 수 없는 항목이면 이유와 대표가 할 일을 코멘트로 남겨 주세요.",
    ])


def _building(opened: list) -> bool:
    """새 프로젝트를 만드는 중인지: 계획 이슈나 ROADMAP 작업 이슈가 열려 있다.
    이때 점검 이슈·봇 PR 수정이 끼어들면 모델 시간을 빼앗고(CineHouse 측정 중 #20·#21이 작업 사이에 끼어듦),
    봇 PR 병합은 진행 중인 작업 브랜치와 충돌할 수 있다"""
    return any(project_flow.is_plan(i.get("body")) or project_flow.item_of(i.get("body")) for i in opened)


def _alert_main_ci(health: dict):
    """기본 브랜치 CI 실패를 맥 알림으로 알린다 (같은 커밋은 한 번만)"""
    repo, sha = health["repo"], health.get("head_sha")
    if health.get("ci") != "failure" or (repo, sha) in _ci_alerted:
        return
    _ci_alerted.add((repo, sha))
    mac_notify.notify(f"기본 브랜치 CI 실패: {repo.split('/')[-1]}", "ROADMAP 작업은 계속 진행해요. 다음 PR의 CI도 실패할 수 있으니 확인해 주세요.",
                      key=f"ci:{repo}:{sha}")


async def _taken_keys(repo: str, opened: list) -> set:
    """새로 등록하지 않을 점검 항목 종류: 열린 점검 이슈와 최근(24시간) 닫힌 점검 이슈의 표식 (저장소당 목록을 한 번씩만 읽는다)"""
    closed = await asyncio.to_thread(orchestrator.github.get_issues, repo, "closed", None, 50)
    # 새 프로젝트를 만드는 중(계획·ROADMAP 작업 이슈가 열려 있음)이면 아직 만들어지는 중인 것들(CI·문서·릴리스)을 이슈로 만들지 않는다.
    # 만들면 개발 에이전트가 뼈대 PR과 겹치는 CI를 따로 올려 충돌한다
    if _building(opened):
        return {"*"}
    keys = {k for k in (inspection_fix.marker_key(i.get("body")) for i in opened) if k}
    now = datetime.now(timezone.utc)
    for issue in closed:
        key = inspection_fix.marker_key(issue.get("body"))
        if not key or not issue.get("closed_at"):
            continue
        closed_at = datetime.fromisoformat(issue["closed_at"])
        if closed_at.tzinfo is None:
            closed_at = closed_at.replace(tzinfo=timezone.utc)
        if (now - closed_at).total_seconds() < REREGISTER_COOLDOWN_SECONDS:
            keys.add(key)
    return keys


async def auto_inspect() -> list:
    """대시보드가 관리하는 저장소를 점검해 새 이상 항목을 이슈로 등록하고 봇 PR을 정리한다 (등록한 "저장소#번호" 목록)"""
    from routers import issues as issues_router

    managed = set(common.all_repos())
    async with _lock:
        _cache.update(at=time.time(), body=await _load())
    created = []
    for r in _cache["body"]["repos"]:
        repo = r["repo"]
        # 대시보드가 쓰지 않는 저장소에 이슈를 만들면 온보딩까지 시작되므로, 이미 관리하는 저장소만 다룬다
        if repo not in managed:
            continue
        try:
            # 열린 이슈 목록은 저장소마다 한 번만 읽어 아래에서도 쓴다
            opened = await asyncio.to_thread(orchestrator.github.get_issues, repo, "open")
        except Exception as e:
            logger.warning("자동 점검: 이슈 목록을 읽지 못했습니다", repo=repo, error=str(e))
            continue
        # 만드는 중인 저장소는 봇 PR도 점검 이슈도 건드리지 않는다 (ROADMAP 작업이 끝난 뒤 다음 점검에서 정리)
        if _building(opened):
            # 이슈로 만들지는 않아도 기본 브랜치 CI 실패는 알린다: 병합 뒤 CI를 기다리지 않아, 모르면 다음 작업들이 깨진 채 쌓인다
            _alert_main_ci(r)
            continue
        try:
            merged, _, _, failing = await inspection_fix.tidy_pulls(orchestrator.github, repo)
            if merged:
                logger.info("자동 점검: 봇 PR 병합", repo=repo, pulls=merged)
            # CI가 실패한 봇 PR은 개발 에이전트가 고쳐 다시 병합을 시도한다 (한 번에 하나씩)
            for number, branch, reason in failing:
                if await orchestrator.fix_bot_pull(repo, number, branch, reason):
                    break
        except Exception as e:
            logger.warning("자동 점검: 봇 PR 정리 실패", repo=repo, error=str(e))
        # 점검 실패(권한·네트워크)는 일시적일 수 있어 이슈로 만들지 않는다
        findings = [f for f in r["findings"] if not inspection_fix.finding_key(f["text"]).startswith("점검하지 못했습니다")]
        if not findings:
            continue
        try:
            taken = await _taken_keys(repo, opened)
        except Exception as e:
            logger.warning("자동 점검: 이슈 목록을 읽지 못했습니다", repo=repo, error=str(e))
            continue
        for f in findings:
            key = inspection_fix.finding_key(f["text"])
            try:
                async with issues_router._finding_lock:
                    # 화면에서 방금 등록한 이슈(목록에 아직 안 보일 수 있음)도 확인한다
                    recent = issues_router._recent_findings.get((repo, key))
                    if "*" in taken or key in taken or (recent and time.time() - recent[0] < issues_router.RECENT_FINDING_SECONDS):
                        continue
                    response = await issues_router._create_issue(
                        repo, f"[점검] {f['text']}"[:120], _finding_body(repo, f["level"], f["text"], _cache["body"]["checked_at"]),
                        LEVEL_PRIORITY.get(f["level"], "낮음"), {},
                    )
                    number = json.loads(response.body)["issue"]["number"]
                    issues_router._recent_findings[(repo, key)] = (time.time(), number)
                    taken.add(key)
                    created.append(f"{repo}#{number}")
                    if f["level"] == "심각":
                        # 심각 항목은 대표에게 맥 알림으로 바로 알린다
                        mac_notify.notify(f"점검 심각: {repo.split('/')[-1]}#{number}", f["text"], key=f"finding:{repo}:{key}")
            except Exception as e:
                logger.warning("자동 점검: 이슈 등록 실패", repo=repo, finding=f["text"], error=str(e))
    if created:
        logger.info("자동 점검: 이슈 등록", issues=created)
    return created


async def auto_inspect_loop():
    """서버가 켜지고 잠시 뒤, 이후 주기마다 자동 점검 (INSPECTION_AUTO_SECONDS=0이면 끔)"""
    if INSPECTION_AUTO_SECONDS <= 0:
        return
    await asyncio.sleep(INSPECTION_AUTO_START_SECONDS)
    while True:
        try:
            await auto_inspect()
        except Exception as e:
            logger.warning("자동 점검 실패 (다음 주기에 다시)", error=str(e))
        await asyncio.sleep(INSPECTION_AUTO_SECONDS)
