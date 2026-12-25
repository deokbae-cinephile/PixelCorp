"""
알림 API: 현황판 위에 보여 줄 알림과 웹 푸시 구독. 구독한 기기가 있으면 1분마다 확인해 새 알림을 보낸다
"""
import asyncio
import json
import os
import time

from fastapi import APIRouter, Depends, HTTPException, Request

import alerts
import common
import push
from auth import verify_api_key
from common import logger
from orchestrator import orchestrator
from routers import inspection, issues, kickoff

router = APIRouter()

PUSH_CHECK_SECONDS = float(os.getenv("PUSH_CHECK_SECONDS", "60"))


async def current_alerts() -> list:
    from health import check_llm_connection

    unread: list = []

    async def read(value, coroutine, what: str):
        """한 자료를 못 읽어도 나머지 알림은 보이고, 못 읽은 것은 따로 알린다 (알림이 없는 것과 구분되게)"""
        try:
            return await coroutine
        except Exception as e:
            logger.warning(f"알림: {what}을(를) 읽지 못했습니다", error=str(e))
            unread.append(what)
            return value

    async def issue_list():
        body = json.loads((await issues.get_issues("")).body)
        # 못 읽은 저장소는 지난 목록이 온다
        unread.extend(f"{repo.split('/')[-1]} 이슈 목록" for repo in body.get("failed_repos") or [])
        return body["issues"]

    async def waiting():
        body = json.loads((await kickoff.get_questions("")).body)
        unread.extend(f"{ref.split('/')[-1]} 착수 질문" for ref in body.get("failed") or [])
        return [(q["repo"], q["issue_number"]) for q in body["questions"]]

    listed, asked, health, llm = await asyncio.gather(
        read([], issue_list(), "이슈 목록"), read([], waiting(), "착수 질문"),
        read(None, inspection.repo_health(False, ""), "점검 결과"), asyncio.to_thread(check_llm_connection))
    # 작업 현황은 조회가 끝난 뒤에 읽는다: 기다리는 사이 끝난 작업을 지연으로 알리지 않게
    status = {"llm": llm.get("status", "unknown"), **orchestrator.status()}
    return alerts.build(listed, status, asked, health, time.time(), unread)


async def _push_key() -> str:
    """푸시 공개 키. 키 파일을 못 써도 알림 목록은 보여야 하므로 빈 값을 준다 (화면은 푸시 버튼을 감춘다)"""
    try:
        return (await asyncio.to_thread(push.keys))["public"]
    except Exception as e:
        logger.warning("푸시 키를 준비하지 못했습니다", error=str(e))
        return ""


@router.get("/api/alerts")
async def get_alerts(api_key: str = Depends(verify_api_key)):
    return {"alerts": await current_alerts(), "push_key": await _push_key()}


@router.post("/api/push/subscribe")
async def subscribe(request: Request, api_key: str = Depends(verify_api_key)):
    body = await common.read_json(request)
    if not await asyncio.to_thread(push.subscribe, body.get("subscription")):
        raise HTTPException(status_code=400, detail="구독 정보 형식이 올바르지 않습니다")
    return {"status": "success"}


async def push_loop():
    """구독한 기기가 있을 때만 확인한다 (PUSH_CHECK_SECONDS=0이면 끔)"""
    if PUSH_CHECK_SECONDS <= 0:
        return
    while True:
        await asyncio.sleep(PUSH_CHECK_SECONDS)
        try:
            if await asyncio.to_thread(push.has_subscribers):
                status = orchestrator.status()
                remaining = status["github_remaining"]
                if remaining is not None and remaining < alerts.GITHUB_LOW_REMAINING:
                    # 남은 GitHub 요청은 작업에 쓰게 두고, 한도가 부족하다는 것만 알린다
                    low = [a for a in alerts.build([], {**status, "llm": "healthy", "current": None}, [], None, time.time()) if a["id"] == "github"]
                    await asyncio.to_thread(push.notify, low, False)
                    continue
                found = await current_alerts()
                # 조회 실패는 화면에만 보인다: GitHub 일시 오류마다 휴대폰이 울리지 않게
                known = [a for a in found if a["id"] != alerts.UNREAD]
                await asyncio.to_thread(push.notify, known, len(known) == len(found))
        except Exception as e:
            logger.warning("푸시 확인 실패 (다음 주기에 다시)", error=str(e))
