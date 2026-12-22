"""서버 시작·종료(lifespan) 동작 테스트: 시작 때 오케스트레이터가 켜지고 종료 때 멈추는지 확인한다."""

from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import main


def test_시작과_종료에서_오케스트레이터를_켜고_끈다():
    with patch.object(main.orchestrator, "start", new_callable=AsyncMock) as start, \
         patch.object(main.orchestrator, "stop", new_callable=AsyncMock) as stop, \
         patch.object(main, "get_health_status", return_value={"status": "ok"}):
        # with 블록에 들어갈 때 시작 처리, 나올 때 종료 처리가 실행된다
        with TestClient(main.app) as client:
            start.assert_awaited_once()
            stop.assert_not_awaited()
            assert client.get("/").status_code == 200
        stop.assert_awaited_once()
