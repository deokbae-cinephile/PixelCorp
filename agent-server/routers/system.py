"""
서버 상태 API: 루트, 헬스 체크, 대시보드용 현황, 실시간 WebSocket
"""

import asyncio
import json

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

import app_name
from auth import verify_api_key
from common import APP_VERSION, logger
from health import get_health_status
from orchestrator import orchestrator
from websocket import manager

router = APIRouter()


@router.get("/")
async def root():
    """서버 상태 확인"""
    return {
        "status": "ok",
        "service": f"{app_name.get()} Agent Server",
        "version": APP_VERSION
    }


@router.get("/api/status")
async def get_status(api_key: str = Depends(verify_api_key)):
    """대시보드 대시보드용 현황: LLM 서버 상태와 오케스트레이터 작업 현황 (실행 중·대기·PR 감시)"""
    from health import check_llm_connection

    llm = await asyncio.to_thread(check_llm_connection)
    return {"llm": llm.get("status", "unknown"), **orchestrator.status()}


@router.get("/health")
async def health():
    """전체 헬스 체크 (컴포넌트 상태 및 외부 API 연결 확인)"""
    logger.info("헬스 체크 요청")
    
    health_status = await asyncio.to_thread(get_health_status)
    status_code = 200 if health_status["status"] == "healthy" else 503
    
    return JSONResponse(
        status_code=status_code,
        content=health_status
    )


@router.get("/health/llm")
async def health_llm():
    """LLM 서비스 헬스 체크"""
    from health import check_llm_connection
    
    llm_status = await asyncio.to_thread(check_llm_connection)
    status_code = 200 if llm_status["status"] == "healthy" else 503
    
    return JSONResponse(
        status_code=status_code,
        content=llm_status
    )


@router.get("/health/github")
async def health_github():
    """GitHub API 헬스 체크 (Rate limit 정보 포함)"""
    from health import check_github_connection
    
    github_status = await asyncio.to_thread(check_github_connection)
    
    # Rate limit 정보 포함
    response = {
        "status": github_status["status"],
        "timestamp": github_status["timestamp"],
    }
    
    if github_status.get("rate_limit"):
        response["rate_limit"] = github_status["rate_limit"]
    else:
        response["rate_limit"] = {}
    
    if github_status.get("user"):
        response["user"] = github_status["user"]
    
    # 전체health getStatus
    overall_health = await asyncio.to_thread(get_health_status)
    response["overall"] = overall_health["status"]
    response["components"] = {
        "llm": overall_health["components"]["llm"]["status"],
        "github": overall_health["components"]["github"]["status"]
    }
    
    return response


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket 연결 (실시간 업데이트). 클라이언트의 ping에 pong으로 응답"""
    await manager.connect(websocket)
    logger.info("WebSocket 클라이언트 연결됨")

    try:
        while True:
            data = await websocket.receive_text()
            try:
                message = json.loads(data)
                if message.get("type") == "ping":
                    await websocket.send_text(json.dumps({"type": "pong"}))
            except json.JSONDecodeError:
                # 로거의 첫 인자 이름(message)과 겹치면 TypeError로 연결이 끊기므로 raw로 쓴다
                logger.warning("잘못된 JSON 메시지 수신", raw=data)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        # 예기치 못한 오류에도 연결이 목록에 남지 않도록 아래 finally에서 정리
        logger.warning("WebSocket 오류", error=str(e))
    finally:
        manager.disconnect(websocket)
        logger.info("WebSocket 클라이언트 연결 해제")
