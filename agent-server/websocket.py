"""
PixelCorp WebSocket 서버
실시간 업데이트를 위한 WebSocket 연결 관리
"""

import asyncio
from typing import Callable, List

from fastapi import WebSocket


class ConnectionManager:
    """WebSocket 연결 관리"""

    def __init__(self):
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        """클라이언트 연결 수락"""
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        """클라이언트 연결 해제 (이미 제거된 연결이어도 오류 없이 통과)"""
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def _send(self, connection: WebSocket, message: dict) -> bool:
        """한 클라이언트에 전송, 실패하면 False (느린 클라이언트가 전체를 막지 않도록 타임아웃 적용)"""
        try:
            await asyncio.wait_for(connection.send_json(message), timeout=5.0)
            return True
        except Exception:
            return False

    # 방송 전에 불리는 함수들 (예: 이슈 목록 캐시를 비우기). 클라이언트가 없어도 불린다
    listeners: List[Callable[[dict], None]] = []

    async def broadcast(self, message: dict):
        """모든 클라이언트에 동시에 전송하고, 실패한 연결은 목록에서 제거"""
        for listener in self.listeners:
            listener(message)
        # 순회 중 목록이 바뀌어도 안전하도록 복사본 사용
        connections = list(self.active_connections)
        results = await asyncio.gather(*(self._send(c, message) for c in connections))
        for connection, ok in zip(connections, results):
            if not ok:
                self.disconnect(connection)


# 전역 연결 관리자
manager = ConnectionManager()
