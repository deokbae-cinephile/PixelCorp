"""
API Key 인증 미들웨어
X-API-Key 헤더로 검증
"""

from fastapi import Security, HTTPException, status
from fastapi.security import APIKeyHeader
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
import ipaddress
import os
import secrets
from urllib.parse import urlsplit


def get_api_key() -> str | None:
    """환경 변수에서 API Key 읽기. 설정되지 않았으면 None 반환 (기본값 폴백 금지)."""
    return os.getenv("PIXELCORP_API_KEY") or None


api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


async def verify_api_key(api_key: str = Security(api_key_header)):
    """API Key 검증 — 서버에 키 미설정 시 503, 불일치 시 403 반환"""
    expected_key = get_api_key()

    # 서버에 API Key가 설정되지 않으면 모든 요청 거부 (기본값 폴백 금지)
    if expected_key is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="API key is not configured on the server"
        )

    if api_key is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="API key is required. Use X-API-Key header."
        )

    # 일반 비교(!=)는 틀린 위치에 따라 걸리는 시간이 달라 키를 추측당할 수 있어, 시간이 일정한 비교를 쓴다
    if not secrets.compare_digest(api_key.encode(), expected_key.encode()):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid API key"
        )
    return api_key


# 이 맥을 가리키는 이름 (숫자 주소와 tailnet 이름은 known_host가 따로 본다)
LOCAL_NAMES = {"localhost"}


def known_host(host: str) -> bool:
    """접속한 주소(Host)가 이 맥·tailnet의 것인지"""
    try:
        name = urlsplit(f"//{host}").hostname or ""
    except ValueError:
        return False
    if name in LOCAL_NAMES or name.endswith(".ts.net"):
        return True
    try:
        # 숫자 주소는 도메인을 이 맥으로 돌려 놓는 공격(DNS rebinding)에 쓸 수 없다
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def same_site(origin: str, host: str) -> bool:
    """대시보드 화면이 보낸 요청인지: 출처가 접속한 주소와 같고, 그 주소가 이 맥·tailnet의 것"""
    try:
        return urlsplit(origin).netloc.lower() == host.lower() and known_host(host)
    except ValueError:
        return False


class SameSiteOnly:
    """다른 사이트가 보낸 요청을 거절한다. Caddy가 API 키를 자동으로 붙이므로, 막지 않으면
    이 맥에서 연 아무 웹페이지나 이슈를 등록해 에이전트를 돌리거나 실시간 알림(WebSocket)을 엿볼 수 있다.
    브라우저가 아닌 호출(스크립트 등)은 Origin이 없다. 같은 출처의 GET도 Origin이 없으므로, 도메인을 이 맥으로
    돌려 놓은 페이지(DNS rebinding)가 응답을 읽지 못하게 접속한 주소(Host)는 언제나 확인한다"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            headers = Headers(scope=scope)
            origin = headers.get("origin")
            host = headers.get("host", "")
            if not (known_host(host) if origin is None else same_site(origin, host)):
                if scope["type"] == "websocket":
                    await receive()
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    await JSONResponse({"detail": "다른 사이트에서 보낸 요청은 받지 않습니다"}, status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)
