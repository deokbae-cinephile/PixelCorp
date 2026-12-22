"""ConnectionManager 테스트: 죽은 연결 정리와 중복 해제 안전성"""
import pytest
from unittest.mock import AsyncMock, Mock

from websocket import ConnectionManager


@pytest.mark.asyncio
async def test_broadcast_removes_dead_connections():
    manager = ConnectionManager()
    alive, dead = Mock(), Mock()
    alive.send_json = AsyncMock()
    dead.send_json = AsyncMock(side_effect=RuntimeError("closed"))
    manager.active_connections = [alive, dead]

    await manager.broadcast({"type": "x"})

    assert manager.active_connections == [alive]


def test_disconnect_twice_is_safe():
    manager = ConnectionManager()
    ws = Mock()
    manager.active_connections = [ws]
    manager.disconnect(ws)
    manager.disconnect(ws)
    assert manager.active_connections == []


def test_tests_never_talk_to_real_github():
    """테스트 환경에서는 GitHub 토큰이 비어 있어야 한다 (모킹을 빠뜨려도 진짜 저장소를 바꾸지 않도록)"""
    from main import orchestrator
    assert orchestrator.github.client is None
