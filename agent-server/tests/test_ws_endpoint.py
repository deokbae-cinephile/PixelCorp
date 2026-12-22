"""WebSocket /ws 엔드포인트 테스트: 깨진 메시지가 와도 연결이 유지되는지 확인한다."""

from fastapi.testclient import TestClient

import main


def test_ping에_pong으로_답한다():
    with TestClient(main.app).websocket_connect("/ws") as ws:
        ws.send_text('{"type": "ping"}')
        assert ws.receive_json() == {"type": "pong"}


def test_깨진_JSON을_보내도_연결이_끊기지_않는다():
    with TestClient(main.app).websocket_connect("/ws") as ws:
        # 예전에는 로그 인자 이름이 겹쳐 TypeError가 나서 연결이 끊겼다
        ws.send_text("이건 JSON이 아닙니다")
        ws.send_text('{"type": "ping"}')
        assert ws.receive_json() == {"type": "pong"}
