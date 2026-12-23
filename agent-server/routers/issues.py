"""
이슈 API: 저장소 목록, 이슈 등록·목록(캐시)·진행 기록(소요 시간 포함), 단계·중요도 변경, 새 프로젝트 준비와 온보딩
"""

import asyncio
import dataclasses
import json
import os
import re
import time
from contextlib import nullcontext

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

import agent_runner
import app_name
import common
import design_ref
import durations
import onboarding
from auth import verify_api_key
from common import logger
from orchestrator import orchestrator
import project_flow
from project_setup import ProjectForm, missing_required
from redact import redact
from repos import remember_repo
from task_types import HOLD_LABEL, HOLD_NOTE, MANUAL_RESTART_NOTE, MANUAL_RESTART_PREFIX, STOPPED_LABEL, stage_of
from websocket import manager

router = APIRouter()


async def _setup_new_project(repo: str, parent: int, form: "ProjectForm | None"):
    """처음 보는 저장소의 첫 이슈: AGENTS.md를 준비하고 온보딩을 시작한다. 첫 이슈는 온보딩이 끝나면 자동으로 시작된다"""
    github = orchestrator.github
    failed = False
    try:
        note = await project_flow.commit_agents_md(orchestrator.github, repo, form) if form else ""
        issue = await orchestrator.create_onboarding_issue(repo, 1, parent)
        message = (
            "## ⏳ 프로젝트 문서를 작성한 뒤에 시작해요\n\n"
            f"처음 보는 저장소라 프로젝트 문서 작성(#{issue.get('number')} 규칙 문답 → 전체 작업 계획 → 기본 문서)을 먼저 진행하고 있어요. "
            "끝나면 이 이슈의 개발을 자동으로 시작해요."
        )
        if note:
            message += f"\n\n{note}"
    except Exception as e:
        logger.warning("새 프로젝트 준비 실패", repo=repo, error=str(e))
        message = (
            f"## ⚠️ 새 프로젝트를 준비하지 못했어요\n\n{redact(str(e))}\n\n"
            "이 이슈는 대기에 멈춰 뒀어요. 상세보기의 **다시 진행** 버튼을 누르거나 카드를 착수로 옮기면 문서 작성 없이 착수부터 시작해요."
        )
        failed = True
    try:
        await asyncio.to_thread(github.add_comment, repo, parent, message)
    except Exception as e:
        logger.warning("새 프로젝트 안내 코멘트 실패", repo=repo, error=str(e))
    if failed:
        # 멈춤 표시가 없으면 복구 순찰이 안내와 달리 저절로 시작한다
        await orchestrator._mark_stopped(repo, parent)


def _reject_missing(data: object, form: ProjectForm) -> None:
    """화면 양식(project_type을 보낸 요청)에 고르지 않은 필수 칸이 있으면 422로 거부한다 (옛 stack 목록 양식은 그대로 받는다)"""
    missing = missing_required(form) if isinstance(data, dict) and "project_type" in data else []
    if missing:
        raise HTTPException(status_code=422, detail="고르지 않은 칸이 있어요: " + ", ".join(missing))


# 저장소 이름 규칙 (GitHub: 영문·숫자·.-_ 100자 이하)
_REPO_NAME = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


@router.post("/api/projects")
async def create_project(request: Request, api_key: str = Depends(verify_api_key)):
    """새 프로젝트: 저장소를 만들고, 프로젝트 계획 이슈로 설정 → 개발 뼈대 → 문서 → 작업 이슈까지 자동으로 진행한다"""
    body = await common.read_json(request)
    name = (body.get("name") or "").strip()
    if not _REPO_NAME.match(name) or name in (".", ".."):
        raise HTTPException(status_code=400, detail="저장소 이름은 영문·숫자·.-_만 100자 이하로 적어 주세요")
    description = str(body.get("description") or "").strip()[:300]
    # 기본은 공개 (무료 요금제에서 Actions 시간 제한 없이 쓰고, 나중에 GitHub Pages 배포가 되도록. 2026-12-15 대표 결정)
    private = bool(body.get("private", False))
    form_data = body.get("project") if isinstance(body.get("project"), dict) else {}
    form_data = {**form_data, "overview": form_data.get("overview") or description}
    # 정리한 값만 저장한다 (모르는 값은 기본값, 키처럼 보이는 값은 삭제: 계획 이슈 본문은 공개 저장소에 남는다)
    parsed = ProjectForm.parse(form_data)
    _reject_missing(form_data, parsed)
    form_data = dataclasses.asdict(parsed)

    # 시작 전 점검: 실행기(Docker·이미지)를 못 쓰면 저장소를 만들기 전에 거부한다 (Colima가 꺼진 채 시작했다)
    problems = await asyncio.to_thread(agent_runner.problems)
    if problems:
        raise HTTPException(status_code=503, detail="개발 실행기를 쓸 수 없어 시작하지 않았어요: " + " / ".join(problems))

    try:
        repo = await asyncio.to_thread(orchestrator.github.create_repo, name, description, private)
    except Exception as e:
        logger.error("저장소 생성 실패", name=name, error=str(e))
        raise HTTPException(status_code=500, detail=f"저장소를 만들지 못했어요: {e}")
    remember_repo(repo)
    try:
        issue = await asyncio.to_thread(
            orchestrator.github.create_issue, repo, "[프로젝트 설정] 준비와 계획",
            project_flow.plan_body(form_data, description), ["priority/보통", "stage/pending"],
        )
    except Exception as e:
        logger.error("프로젝트 계획 이슈 생성 실패", repo=repo, error=str(e))
        raise HTTPException(status_code=500, detail=f"저장소({repo})는 만들었지만 계획 이슈를 만들지 못했어요: {e}")
    common.start_agent("pending", issue.get("number"), repo)
    await manager.broadcast({"type": "issue_created", "repo": repo, "number": issue.get("number")})
    logger.info("새 프로젝트 시작", repo=repo, issue=issue.get("number"), private=private)
    return JSONResponse({"status": "success", "repo": repo, "issue": issue})


@router.post("/api/projects/next-stage")
async def start_next_stage(request: Request, api_key: str = Depends(verify_api_key)):
    """손으로 종료해 멈춘 단계 다음을 대표가 시작한다: 마지막 작업이 병합으로 끝난 것처럼 다음 ROADMAP 단계(또는 완성)로 넘긴다"""
    body = await common.read_json(request)
    repo = body.get("repo")
    issue_id = body.get("issue_id")
    if not repo or "/" not in repo or not isinstance(issue_id, int):
        raise HTTPException(status_code=400, detail="repo(owner/repo)와 issue_id는 필수입니다")
    comments = await asyncio.to_thread(orchestrator.github.get_comments, repo, issue_id)
    # 멈춤 알림 뒤에 이미 다음 단계를 등록했으면 또 만들지 않는다 (두 번 눌러도 한 번만)
    if not project_flow.stage_paused([c.get("body") or "" for c in comments]):
        raise HTTPException(status_code=409, detail="손으로 종료해 멈춘 단계가 없어요")
    # 실패하면 _finish_stage가 계획 이슈에 사유 코멘트를 남기고 False를 돌려준다
    if not await orchestrator._finish_stage(repo, issue_id, merged=True):
        raise HTTPException(status_code=409, detail="다음 단계를 시작하지 못했어요. 계획 이슈의 코멘트를 확인해 주세요")
    await manager.broadcast({"type": "issue_updated", "issue_id": issue_id, "repo": repo})
    logger.info("다음 단계 시작 (대표)", repo=repo, issue=issue_id)
    return JSONResponse({"status": "success", "repo": repo, "issue_id": issue_id})


@router.post("/api/onboarding")
async def start_onboarding(request: Request, api_key: str = Depends(verify_api_key)):
    """새 프로젝트 온보딩 시작: 저장소 루트 AGENTS.md를 바탕으로 이슈 3개를 순서대로 진행한다"""
    body = await common.read_json(request)
    repo = body.get("repo")
    if not repo or "/" not in repo:
        raise HTTPException(status_code=400, detail="repo는 owner/repo 형식이어야 합니다")
    try:
        issue = await orchestrator.create_onboarding_issue(repo, 1)
    except Exception as e:
        logger.error("온보딩 시작 실패", repo=repo, error=str(e))
        raise HTTPException(status_code=500, detail=f"프로젝트 문서 작성 시작 실패: {str(e)}")
    remember_repo(repo)
    return JSONResponse({"status": "success", "issue": issue})


@router.get("/api/repos")
async def get_repos(api_key: str = Depends(verify_api_key)):
    """계정의 저장소 목록 조회 (이슈 등록 모달용)"""
    logger.info("저장소 목록 조회 요청")

    try:
        # 동기 PyGithub 호출은 스레드로 보내 이벤트 루프(WebSocket)를 막지 않는다
        repos = await asyncio.to_thread(orchestrator.github.get_repos)
        # 이 대시보드 자신의 저장소는 이슈를 맡길 대상이 아니라 뺀다
        repos = [r for r in repos if r.get("name") != app_name.folder()]
        # 대시보드가 이미 아는 저장소인지 표시한다 (모르면 이슈 등록 창이 새 프로젝트 양식을 보여 준다)
        known = set(common.all_repos())
        for r in repos:
            r["known"] = r.get("full_name") in known

        logger.info("저장소 목록 조회 완료", count=len(repos))
        return JSONResponse({"repos": repos})

    except Exception as e:
        logger.error("저장소 목록 조회 실패", error=str(e))
        raise HTTPException(status_code=500, detail=f"저장소 목록 조회 실패: {str(e)}")


# 점검 탭에서 만든 이슈의 본문 표식 (같은 종류의 열린 이슈를 다시 만들지 않는 데 쓴다)
_FINDING_MARKER = re.compile(r"<!--\s*inspection:\s*(.+?)\s*-->")
# 점검 이슈를 만드는 요청은 하나씩 처리한다 (빠르게 두 번 눌러도 두 번째는 첫 번째 결과를 찾는다)
_finding_lock = asyncio.Lock()
# 방금 만든 점검 이슈 ((저장소, 항목) → (시각, 번호)). GitHub 목록에 바로 안 보일 때를 대비해 10분간 기억한다
_recent_findings: dict = {}
RECENT_FINDING_SECONDS = 600


async def _existing_finding_issue(repo: str, key: str):
    """같은 점검 항목 표식을 가진 열린 이슈 번호 (없으면 None)"""
    recent = _recent_findings.get((repo, key))
    if recent and time.time() - recent[0] < RECENT_FINDING_SECONDS:
        return recent[1]
    opened = await asyncio.to_thread(orchestrator.github.get_issues, repo, "open")
    for issue in opened:
        m = _FINDING_MARKER.search(issue.get("body") or "")
        if m and m.group(1) == key:
            return issue["number"]
    return None


@router.post("/api/issues")
async def create_issue(request: Request, api_key: str = Depends(verify_api_key)):
    """이슈 생성 (저장소별 동적 호출)"""
    body = await common.read_json(request)

    repo = body.get("repo")  # 형식: "owner/repo"
    title = body.get("title")
    description = body.get("description", "")
    priority = body.get("priority") or "보통"

    if not repo:
        raise HTTPException(status_code=400, detail="repo는 필수입니다")

    if not title:
        raise HTTPException(status_code=400, detail="title은 필수입니다")

    if priority not in common.VALID_PRIORITIES:
        raise HTTPException(status_code=400, detail="유효하지 않은 중요도입니다")

    # 처음 보는 저장소의 양식도 필수 칸을 모두 골라야 이슈를 만든다
    if isinstance(body.get("project"), dict):
        _reject_missing(body["project"], ProjectForm.parse(body["project"]))

    logger.info("이슈 생성 요청", repo=repo, title=title, priority=priority)

    finding = _FINDING_MARKER.search(description or "")
    async with (_finding_lock if finding else nullcontext()):
        if finding:
            try:
                number = await _existing_finding_issue(repo, finding.group(1))
            except Exception as e:
                logger.warning("점검 이슈 중복 확인 실패 (그대로 등록)", repo=repo, error=str(e))
                number = None
            if number:
                # 이미 같은 항목의 열린 이슈가 있으면 새로 만들지 않고 그 번호를 돌려준다
                logger.info("점검 이슈 중복 요청: 기존 이슈 사용", repo=repo, number=number)
                return JSONResponse({"status": "exists", "issue": {"number": number, "title": title, "body": description, "existing": True}})
        response = await _create_issue(repo, title, description, priority, body)
        if finding and response.status_code == 200:
            created = json.loads(response.body)["issue"]["number"]
            _recent_findings[(repo, finding.group(1))] = (time.time(), created)
        return response


async def _create_issue(repo: str, title: str, description: str, priority: str, body: dict):
    """이슈를 만들고 개발(또는 새 프로젝트 준비)을 시작한다"""
    try:
        # 선택한 중요도를 priority/* 라벨로 함께 저장 (동기 호출은 스레드로 실행)
        issue = await asyncio.to_thread(
            orchestrator.github.create_issue, repo, title, description, [f"{common.PRIORITY_PREFIX}{priority}"]
        )

        logger.info("이슈 생성 완료", repo=repo, number=issue.get("number"))

        # 이 저장소를 기억해 두면 .env를 고치지 않아도 이후 대시보드에 이슈가 보인다
        is_new_repo = remember_repo(repo)

        # 처음 보는 저장소면 첫 이슈를 바로 시작하지 않고 AGENTS.md 준비 → 온보딩을 먼저 한다 (ONBOARDING_AUTO=0이면 끔).
        # 온보딩 3단계가 끝나면 서버가 이 이슈의 개발을 자동으로 시작한다. GitHub 작업이 길어 응답을 막지 않도록 따로 돌린다
        if is_new_repo and os.getenv("ONBOARDING_AUTO", "1") != "0" and not onboarding.step_of(description):
            form = ProjectForm.parse(body["project"]) if body.get("project") is not None else None
            asyncio.create_task(_setup_new_project(repo, issue.get("number"), form))
        else:
            # 대기 줄에 선다 (등록순, 높음만 맨 앞). 차례가 오면 착수 → 개발 → QA로 이어진다
            common.start_agent("pending", issue.get("number"), repo)

        # WebSocket으로 이슈 생성 알림 (다른 클라이언트 대시보드 갱신용). 줄을 세운 뒤 알려 현황에 바로 보이게 한다
        await manager.broadcast({
            "type": "issue_created",
            "repo": repo,
            "number": issue.get("number")
        })

        return JSONResponse({
            "status": "success",
            "issue": issue
        })

    except Exception as e:
        logger.error("이슈 생성 실패", repo=repo, error=str(e))
        raise HTTPException(status_code=500, detail=f"이슈 생성 실패: {str(e)}")


def _to_dashboard_issue(issue: dict, repo: str) -> dict:
    """GitHub 이슈를 대시보드 형식으로 바꾼다 (단계·중요도는 stage/*·priority/* 라벨에서 읽는다)"""
    labels = issue.get("labels", [])
    stage = next((l.replace("stage/", "") for l in labels if l.startswith("stage/")), "pending")
    priority = next((l.replace(common.PRIORITY_PREFIX, "") for l in labels if l.startswith(common.PRIORITY_PREFIX)), "보통")
    return {
        "id": issue["number"],
        "title": issue["title"],
        "stage": stage,
        "repo": issue.get("repo", repo),
        "priority": priority,
        "body": issue.get("body", ""),
        "labels": labels,
        # 종료된 이슈의 닫힌 시각 (점검 탭이 최근에 처리된 항목을 구별하는 데 쓴다)
        "closed_at": issue.get("closed_at"),
        # 대기 칸을 등록순으로 보여 주는 데 쓴다
        "created_at": issue.get("created_at"),
        # 서버가 스스로 넘기지 못해 대표가 봐야 하는 이슈 (카드에 "멈춤"으로 보인다)
        "stopped": STOPPED_LABEL in labels,
    }


# 이슈 목록 캐시: 탭 여러 개·연속 알림이 몇 초 안에 같은 목록을 GitHub에서 여러 번 읽지 않게 한다 (0이면 끔)
ISSUES_CACHE_SECONDS = float(os.getenv("ISSUES_CACHE_SECONDS", "20"))


# gen: 비울 때마다 올리는 번호. 읽는 사이 비워졌으면(그 결과는 이미 옛것) 저장하지 않는다
_issues_cache: dict = {"at": 0.0, "body": None, "gen": 0}
# 저장소별로 마지막에 읽은 목록 (GitHub 일시 오류로 못 읽은 저장소의 카드가 화면에서 사라지지 않게)
_last_issues: dict = {}


_issues_lock = asyncio.Lock()

# 대표가 방금 옮긴 카드의 단계 ((저장소, 번호) → (단계, 시각)). GitHub 이슈 목록은 라벨을 바꾼 뒤 몇 초 동안 옛 라벨을 돌려줄 때가 있어,
# 화면이 다시 읽으면 카드가 옛 칸으로 돌아갔다가 한참 뒤에 옮겨졌다 (PC·모바일). 잠깐 동안은 옮긴 단계를 믿는다
_recent_moves: dict = {}
RECENT_MOVE_SECONDS = 60


def _apply_recent_moves(body: dict) -> dict:
    """GitHub가 아직 옛 단계를 돌려주는 이슈는 대표가 옮긴 단계로 보여 준다 (GitHub가 따라오면 기록을 지운다)"""
    now = time.time()
    for key, (stage, at) in list(_recent_moves.items()):
        if now - at > RECENT_MOVE_SECONDS:
            _recent_moves.pop(key, None)
    for issue in body.get("issues", []):
        key = (issue.get("repo"), issue.get("id"))
        if key not in _recent_moves:
            continue
        stage = _recent_moves[key][0]
        if issue.get("stage") == stage:
            _recent_moves.pop(key, None)
        else:
            issue["stage"] = stage
    return body


# 이슈 목록이 바뀌었을 수 있는 방송 (이때 캐시를 비운다)
_ISSUE_CHANGE_TYPES = {"issue_created", "issue_updated", "stage_changed", "priority_updated", "agent_finished", "question_updated"}


def _on_broadcast(message: dict):
    """목록이 바뀌는 알림이 나가면 캐시를 비워, 화면이 다시 읽을 때 새 목록을 받게 한다"""
    if message.get("type") in _ISSUE_CHANGE_TYPES:
        _issues_cache["at"] = 0.0
        _issues_cache["gen"] += 1
    # 서버가 옮긴 단계도 기억한다: 대표가 방금 옮긴 칸이 서버가 다시 옮긴 칸을 가리지 않게
    if message.get("type") == "issue_updated" and message.get("new_stage"):
        _recent_moves[(message.get("repo"), message.get("issue_id"))] = (message["new_stage"], time.time())


manager.listeners.append(_on_broadcast)


@router.get("/api/issues")
async def get_issues(api_key: str = Depends(verify_api_key)):
    """이슈 목록 조회 (대시보드용, 멀티 리포지토리 지원). 몇 초 동안은 같은 결과를 함께 쓴다"""
    # 동시에 들어온 요청은 잠금에서 기다렸다가 먼저 읽은 결과를 받는다 (GitHub 호출 1번)
    async with _issues_lock:
        if _issues_cache["body"] is not None and time.time() - _issues_cache["at"] < ISSUES_CACHE_SECONDS:
            return JSONResponse(_issues_cache["body"])
        gen = _issues_cache["gen"]
        body = _apply_recent_moves(await _load_issue_list())
        # 일부 저장소를 못 읽은 결과도 저장하지 않아 다음 요청이 바로 다시 읽는다
        if gen == _issues_cache["gen"] and not body.get("failed_repos"):
            _issues_cache.update(at=time.time(), body=body)
        return JSONResponse(body)


async def _load_issue_list() -> dict:
    """모든 저장소의 이슈를 GitHub에서 읽는다"""
    repos = common.all_repos()
    logger.info("이슈 목록 조회 요청", repos=repos)

    failed: list = []
    try:
        async def fetch_repo(repo: str) -> list:
            """한 저장소의 열린 이슈와 최근 종료 이슈를 동시에 읽는다 (실패하면 앞서 읽은 목록)"""
            try:
                # 종료 단계 이슈는 GitHub에서 닫혀 있으므로 따로 읽는다 (최근 것만)
                opened, closed = await asyncio.gather(
                    asyncio.to_thread(orchestrator.github.get_issues, repo, "open"),
                    asyncio.to_thread(
                        orchestrator.github.get_issues, repo, "closed", ["stage/closed"], common.CLOSED_ISSUE_LIMIT
                    ),
                )
            except Exception as repo_error:
                # 특정 저장소 조회 실패 시 로그만 남기고 다른 저장소는 계속 보여 준다
                logger.warning("저장소 이슈 조회 실패", repo=repo, error=str(repo_error))
                failed.append(repo)
                # 받은 쪽이 단계를 고쳐 쓰므로 복사본을 준다
                return [dict(issue) for issue in _last_issues.get(repo, [])]
            found = [_to_dashboard_issue(issue, repo) for issue in opened + closed]
            _last_issues[repo] = [dict(issue) for issue in found]
            return found

        # 저장소마다 GitHub 왕복이 1~2초씩 걸리므로 차례로 읽지 않고 한꺼번에 읽는다
        per_repo = await asyncio.gather(*(fetch_repo(repo) for repo in repos))
        all_issues = [issue for issues in per_repo for issue in issues]

        logger.info("이슈 목록 조회 완료", count=len(all_issues), repos=len(repos))
        return {"issues": all_issues, "repos": repos, "failed_repos": failed}

    except Exception as e:
        logger.error("이슈 목록 조회 실패", error=str(e))
        raise HTTPException(status_code=500, detail=f"이슈 조회 실패: {str(e)}")


@router.get("/api/issue-activity")
async def get_issue_activity(repo: str, number: int, api_key: str = Depends(verify_api_key)):
    """상세 창용 이슈 진행 기록: 최근 코멘트, 에이전트 PR, 소요 시간(전체와 단계별. 종료 전이면 지금까지의 경과)"""
    if "/" not in repo:
        raise HTTPException(status_code=400, detail="repo는 owner/repo 형식이어야 합니다")
    try:
        activity = await asyncio.to_thread(orchestrator.github.issue_activity, repo, number)
        # 계산에만 쓰는 원자료(모든 코멘트의 시각·첫 줄)는 화면에 보내지 않는다
        marks = activity.pop("marks", [])
        activity["timeline"] = durations.timeline(activity.get("created_at"), activity.get("closed_at"), marks)
        activity["design_qa"] = _design_qa(repo, number)
        # 손으로 종료해 멈춘 계획 이슈면 상세 창에 다음 단계 시작 버튼을 보인다
        activity["next_stage_ready"] = project_flow.stage_paused([m.get("body") or "" for m in marks])
        return activity
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"진행 기록 조회 실패: {e}")


# 상세 창이 보여 주는 디자인 QA 캡처 (이 이름만 내려준다: 경로를 벗어나는 요청 막기)
DESIGN_QA_IMAGES = ("reference-desktop", "app-desktop", "reference-mobile", "app-mobile")


def _design_qa(repo: str, number: int):
    """디자인 QA가 남긴 점수·차이와 캡처 주소 (없으면 None)"""
    folder = design_ref.qa_dir(repo, number)
    result = folder / "result.json"
    if not result.is_file():
        return None
    try:
        data = json.loads(result.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    images = {name: f"/api/design-qa/{repo}/{number}/{name}.png" for name in DESIGN_QA_IMAGES if (folder / f"{name}.png").is_file()}
    return {"score": data.get("score"), "diffs": data.get("diffs") or [], "pass_score": design_ref.PASS_SCORE,
            "target": data.get("target") or "responsive", "images": images}


@router.get("/api/design-qa/{owner}/{name}/{number}/{file}")
async def get_design_qa_image(owner: str, name: str, number: int, file: str, api_key: str = Depends(verify_api_key)):
    """디자인 QA 캡처 그림 (레퍼런스·완성 화면, 데스크톱·모바일)"""
    if not file.endswith(".png") or file[:-4] not in DESIGN_QA_IMAGES:
        raise HTTPException(status_code=404, detail="없는 캡처입니다")
    path = design_ref.qa_dir(f"{owner}/{name}", number) / file
    if not path.is_file():
        raise HTTPException(status_code=404, detail="없는 캡처입니다")
    return FileResponse(path, media_type="image/png")


async def _stopped_in_pending(repo: str, issue_id: int) -> bool:
    """대기 칸에서 멈춘 이슈인지 (읽지 못하면 아니라고 본다: 시작하는 쪽보다 보류가 안전하다)"""
    try:
        issue = await asyncio.to_thread(orchestrator.github.get_issue, repo, issue_id)
        return STOPPED_LABEL in issue["labels"] and stage_of(issue) in ("", "pending")
    except Exception as e:
        logger.warning("옮기기 전 단계 확인 실패 (보류로 처리)", error=str(e))
        return False


async def _broadcast_move(repo: str, issue_id: int, new_stage: str) -> None:
    await manager.broadcast({"type": "issue_updated", "issue_id": issue_id, "repo": repo, "new_stage": new_stage})


@router.post("/api/update-stage")
async def update_stage(request: Request, api_key: str = Depends(verify_api_key)):
    """이슈 단계 변경 (드래그 앤 드롭). repo를 보내면 해당 저장소, 없으면 기본 저장소를 사용"""
    body = await common.read_json(request)

    issue_id = body.get("issue_id")
    new_stage = body.get("stage")
    repo = body.get("repo") or common.GITHUB_REPO

    if not issue_id or not new_stage:
        raise HTTPException(status_code=400, detail="issue_id와 stage는 필수입니다")

    # 유효한 단계인지 확인 (보드 5칸: 대기·착수·개발·QA·종료)
    valid_stages = ["pending", "kickoff", "development", "qa", "closed"]
    if new_stage not in valid_stages:
        raise HTTPException(status_code=400, detail="유효하지 않은 단계입니다")

    logger.info("단계 변경 요청", issue_id=issue_id, new_stage=new_stage, repo=repo)

    try:
        # 대기에서 멈춘 이슈를 다시 대기로 보내는 것(상세 창의 다시 진행)은 보류가 아니라 다시 시작이다
        hold = new_stage == "pending" and not await _stopped_in_pending(repo, issue_id)
        # stage/* 라벨을 한 번의 호출로 교체 (중간 실패로 라벨이 사라지는 것을 방지)
        labels = await asyncio.to_thread(
            orchestrator.github.replace_label_group, repo, issue_id, "stage/", f"stage/{new_stage}"
        )
        _recent_moves[(repo, issue_id)] = (new_stage, time.time())

        # 종료는 GitHub 이슈를 닫고, 그 밖의 단계로 옮기면(다시 열기 포함) 연다
        await asyncio.to_thread(
            orchestrator.github.set_issue_state, repo, issue_id, "closed" if new_stage == "closed" else "open"
        )
        # 옛 칸에서 줄 서 있던 작업은 뺀다
        orchestrator.drop_queued(repo, issue_id)

        # 종료한 이슈는 에이전트 기록을 정리한다 (결과 DB·메모리가 계속 쌓이지 않도록)
        if new_stage == "closed":
            orchestrator.forget_issue(repo, issue_id)
            # 계획 작업을 건너뛰려고 닫았으면 다음 차례를 바로 시작한다 (복구 순찰까지 최대 10분 멈춰 있었다).
            # 손으로 닫은 것이라 그 단계가 모두 끝나도 다음 단계는 만들지 않는다 (2026-12-22 대표 결정: 1단계를 손으로 닫자 2단계 7개가 생겼다)
            try:
                closed_body = (await asyncio.to_thread(orchestrator.github.get_issue, repo, issue_id)).get("body")
                if project_flow.item_of(closed_body):
                    await orchestrator.start_next_plan_item(repo, closed_body, merged=False)
            except Exception as e:
                logger.warning("다음 계획 작업 시작 실패 (복구 순찰이 이어 감)", error=str(e))

        # 대표가 카드를 옮겼다: 답을 기다리던 착수 질문은 거두고, 멈춤 표시도 지운다 (다시 진행하라는 뜻)
        from routers.kickoff import cancel_question
        cancel_question(repo, issue_id)
        try:
            await asyncio.to_thread(orchestrator.github.remove_label, repo, issue_id, STOPPED_LABEL)
        except Exception as e:
            logger.warning("멈춤 표시 제거 실패 (무시)", error=str(e))
        if not hold and HOLD_LABEL in (labels or []):
            # 보류 라벨이 남으면 아무것도 시작하지 않으므로 떼지 못했으면 실패로 알린다 (다시 옮기면 된다)
            await asyncio.to_thread(orchestrator.github.remove_label, repo, issue_id, HOLD_LABEL)

        if hold:
            orchestrator.hold_issue(repo, issue_id)
            # 보류: 라벨과 코멘트를 남긴다. 라벨을 붙이지 못해도 코멘트로 알아본다
            for method, value in ((orchestrator.github.add_label, HOLD_LABEL), (orchestrator.github.add_comment, HOLD_NOTE)):
                try:
                    await asyncio.to_thread(method, repo, issue_id, value)
                except Exception as e:
                    logger.warning("보류 표시 실패", error=str(e))
        elif new_stage in ("pending", "development", "qa"):
            # "다시 해 달라"는 뜻: PR 수정 횟수를 새로 세도록 표시를 남긴다 (한도를 다 쓴 PR도 다시 진행)
            note = MANUAL_RESTART_NOTE if new_stage != "pending" else f"{MANUAL_RESTART_PREFIX}: 대표가 다시 진행했어요."
            try:
                await asyncio.to_thread(orchestrator.github.add_comment, repo, issue_id, note)
            except Exception as e:
                # 표시가 없으면 한도를 다 쓴 PR은 다시 고쳐지지 않으므로 성공으로 알리지 않는다
                logger.warning("다시 진행 표시 코멘트 실패", error=str(e))
                await _broadcast_move(repo, issue_id, new_stage)
                raise HTTPException(status_code=502, detail=f"단계는 옮겼지만 다시 진행 표시를 남기지 못해 이어 가지 않았어요. 다시 옮겨 주세요: {e}")

        if not hold:
            # 그 칸의 단계를 실행한다 (종료는 할 일이 없어 무시된다)
            common.start_agent(new_stage, issue_id, repo)
        # 변경이 끝나고 줄을 세운 뒤에 알린다 (화면이 다시 읽을 때 최신 상태가 보이도록)
        await _broadcast_move(repo, issue_id, new_stage)

        logger.info("단계 변경 완료", issue_id=issue_id, new_stage=new_stage)

        return JSONResponse({
            "status": "success",
            "issue_id": issue_id,
            "new_stage": new_stage,
            "message": f"이슈 #{issue_id}의 단계가 {new_stage}(으)로 변경됐어요"
        })

    except HTTPException:
        # 위에서 사유를 정해 알린 오류는 그대로 돌려준다
        raise
    except Exception as e:
        logger.error("단계 변경 실패", issue_id=issue_id, error=str(e))
        raise HTTPException(status_code=500, detail=f"단계 변경 실패: {str(e)}")


@router.post("/api/update-priority")
async def update_priority(request: Request, api_key: str = Depends(verify_api_key)):
    """이슈 중요도 변경 (priority/* 라벨 교체). repo는 필수: 이슈 번호가 저장소마다 겹치기 때문"""
    body = await common.read_json(request)

    issue_id = body.get("issue_id")
    repo = body.get("repo")
    priority = body.get("priority")

    if not issue_id or not repo:
        raise HTTPException(status_code=400, detail="issue_id와 repo는 필수입니다")

    if priority not in common.VALID_PRIORITIES:
        raise HTTPException(status_code=400, detail="유효하지 않은 중요도입니다")

    logger.info("중요도 변경 요청", issue_id=issue_id, repo=repo, priority=priority)

    try:
        await asyncio.to_thread(
            orchestrator.github.replace_label_group, repo, issue_id, common.PRIORITY_PREFIX, f"{common.PRIORITY_PREFIX}{priority}"
        )

        # 줄 서 있는 작업의 차례를 바꾼다 (높음이 되면 맨 앞으로. 지금 하는 작업은 멈추지 않는다)
        orchestrator.reprioritize(repo, issue_id, priority)

        await manager.broadcast({
            "type": "priority_updated",
            "issue_id": issue_id,
            "repo": repo,
            "priority": priority
        })

        return JSONResponse({
            "status": "success",
            "issue_id": issue_id,
            "repo": repo,
            "priority": priority
        })

    except Exception as e:
        logger.error("중요도 변경 실패", issue_id=issue_id, repo=repo, error=str(e))
        raise HTTPException(status_code=500, detail=f"중요도 변경 실패: {str(e)}")
