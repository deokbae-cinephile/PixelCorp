"""
API Key 인증 미들웨어
X-API-Key 헤더로 검증
"""

from fastapi import Security, HTTPException, status
from fastapi.security import APIKeyHeader
import os
import secrets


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
