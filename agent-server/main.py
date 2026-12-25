"""
PixelCorp Agent Server - FastAPI 앱
앱을 만들고 시작·종료(오케스트레이터)를 처리하며, 기능별 라우터(routers/)를 연결한다
"""

from dotenv import load_dotenv

# 다른 모듈은 불러올 때 환경변수를 읽으므로 .env를 가장 먼저 읽는다 (이미 정해진 환경변수가 먼저다)
load_dotenv()

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI

import app_name
from auth import SameSiteOnly
from common import APP_VERSION, logger
from health import get_health_status
from orchestrator import orchestrator
from routers import alerts, inspection, issues, kickoff, settings as settings_router, system

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """서버 시작 시 오케스트레이터를 켜고, 종료 시 멈춘다 (on_event 대신 lifespan 사용)"""
    logger.info("Agent Server 시작", version=APP_VERSION)
    await orchestrator.start()
    # 주기적으로 저장소를 점검해 이상 항목을 스스로 이슈로 등록한다 (대표가 점검 탭에서 누르지 않아도 되게)
    auto_inspect = asyncio.create_task(inspection.auto_inspect_loop())
    # 설치한 웹앱으로 새 알림을 푸시한다
    pushing = asyncio.create_task(alerts.push_loop())

    # 헬스 체크는 기록용이라 시작을 기다리게 하지 않는다 (GitHub이 느리거나 한도에 걸려도 바로 요청을 받게, 2026-12-22)
    async def log_health():
        health = await asyncio.to_thread(get_health_status)
        logger.info("시작 헬스 체크", **health)
    startup_health = asyncio.create_task(log_health())

    yield  # 이 시점부터 요청을 받는다

    logger.info("Agent Server 종료")
    auto_inspect.cancel()
    pushing.cancel()
    startup_health.cancel()
    await orchestrator.stop()


app = FastAPI(title=f"{app_name.get()} Agent Server", version=APP_VERSION, lifespan=lifespan)
app.add_middleware(SameSiteOnly)

# 기능별 라우터 연결 (/api/*, /health*, /ws)
for module in (system, issues, kickoff, inspection, alerts, settings_router):
    app.include_router(module.router)


# uvicorn 직접 실행은 모든 라우트가 등록된 뒤 파일 맨 끝에서 시작한다
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
