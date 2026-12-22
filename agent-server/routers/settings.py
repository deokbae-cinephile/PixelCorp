"""
설정 API (v4.0.0): 기획자·디자이너·개발자의 모델·preset을 고르고 저장한다 (대시보드 설정 창)
"""

import asyncio

from fastapi import APIRouter, Depends, Request

import common
import settings
from auth import verify_api_key
from orchestrator import orchestrator

router = APIRouter()


async def _view() -> dict:
    """역할별 현재 값과 고를 수 있는 목록 (모델 목록은 LM Studio에 물어 느릴 수 있어 스레드로)"""
    models = await asyncio.to_thread(settings.models, orchestrator.llm.base_url)
    return {"roles": settings.roles(), "models": models, "presets": settings.presets(),
            "defaults": {"model": settings.DEFAULT_MODEL, "preset": settings.DEFAULT_PRESET}}


@router.get("/api/settings")
async def get_settings(api_key: str = Depends(verify_api_key)):
    return await _view()


@router.put("/api/settings")
async def put_settings(request: Request, api_key: str = Depends(verify_api_key)):
    body = await common.read_json(request)
    settings.save(body.get("roles"))
    return await _view()
