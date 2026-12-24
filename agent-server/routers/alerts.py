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


async def _or(value, coroutine, what: str):
    """한 자료를 못 읽어도 나머지 알림은 보인다"""
    try:
        return await coroutine
    except Exception as e:
        logger.warning(f"알림: {what}을(를) 읽지 못했습니다", error=str(e))
        return value


async def current_alerts() -> list:
    from health import check_llm_connection

    async def issue_list():
        return json.loads((await issues.get_issues("")).body)["issues"]

    async def waiting():
        body = json.loads((await kickoff.get_questions("")).body)
        return [(q["repo"], q["issue_number"]) for q in body["questions"]]

    llm = await asyncio.to_thread(check_llm_connection)
    status = {"llm": llm.get("status", "unknown"), **orchestrator.status()}
    listed, asked, health = await asyncio.gather(
        _or([], issue_list(), "이슈 목록"), _or([], waiting(), "착수 질문"),
        _or(None, inspection.repo_health(False, ""), "점검 결과"))
    return alerts.build(listed, status, asked, health, time.time())


@router.get("/api/alerts")
async def get_alerts(api_key: str = Depends(verify_api_key)):
    return {"alerts": await current_alerts(), "push_key": (await asyncio.to_thread(push.keys))["public"]}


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
                await asyncio.to_thread(push.notify, await current_alerts())
        except Exception as e:
            logger.warning("푸시 확인 실패 (다음 주기에 다시)", error=str(e))
