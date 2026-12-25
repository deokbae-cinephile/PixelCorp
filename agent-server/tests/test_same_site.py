"""다른 사이트에서 보낸 요청 막기: Caddy가 API 키를 자동으로 붙여, 출처를 보지 않으면 아무 웹페이지나 에이전트를 돌릴 수 있다"""
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from auth import same_site
from main import app


@pytest.mark.parametrize("origin, host, ok", [
    ("http://127.0.0.1:8080", "127.0.0.1:8080", True),
    ("http://localhost:5173", "localhost:5173", True),
    ("http://[::1]:8080", "[::1]:8080", True),
    ("https://mac.tail1234.ts.net", "mac.tail1234.ts.net", True),
    ("https://evil.example", "127.0.0.1:8080", False),
    ("http://localhost:3000", "localhost:8080", False),
    ("null", "127.0.0.1:8080", False),
    # 도메인을 이 맥 주소로 돌려 놓은 공격(DNS rebinding)은 출처와 주소가 같다
    ("http://evil.example:8080", "evil.example:8080", False),
    ("http://evilts.net", "evilts.net", False),
])
def test_출처_판정(origin, host, ok):
    assert same_site(origin, host) is ok


def test_다른_사이트의_요청은_API에_닿지_않는다():
    client = TestClient(app, base_url="http://127.0.0.1:8080")
    assert client.post("/api/issues", content="{}", headers={"Origin": "https://evil.example"}).status_code == 403
    # 같은 출처와 브라우저가 아닌 호출은 지나간다
    assert client.get("/", headers={"Origin": "http://127.0.0.1:8080"}).status_code == 200
    assert client.get("/").status_code == 200


def test_도메인을_돌려_놓은_페이지는_Origin이_없는_요청으로도_읽을_수_없다():
    client = TestClient(app, base_url="http://evil.example:8080")
    assert client.get("/").status_code == 403
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws", headers={"Host": "evil.example:8080"}):
        pass


def test_다른_사이트는_실시간_알림을_엿볼_수_없다():
    client = TestClient(app)
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws", headers={"Origin": "https://evil.example"}):
        pass
    with client.websocket_connect("/ws", headers={"Origin": "http://127.0.0.1:8080", "Host": "127.0.0.1:8080"}) as ws:
        ws.send_text('{"type": "ping"}')
        assert ws.receive_json() == {"type": "pong"}
