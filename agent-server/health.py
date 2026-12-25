"""
PixelCorp 헬스 체크
LLM 서버, GitHub API 연결 상태 확인
"""

import os
import time
from typing import Dict, Any
from openai import OpenAI
from git_client.client import make_github
from redact import redact

# 연결은 받고 응답이 없는 모델 서버를 기다리는 시간(초). 라이브러리 기본값은 10분에 재시도 2번이라 알림과 헬스 응답이 함께 멈춘다
LLM_CHECK_SECONDS = 5


def check_llm_connection() -> Dict[str, Any]:
    """LLM 서버 연결 상태 확인"""
    base_url = os.getenv("LLM_BASE_URL", "http://localhost:1234/v1")
    api_key = os.getenv("LLM_API_KEY", "lm-studio")
    
    start_time = time.time()
    
    try:
        client = OpenAI(base_url=base_url, api_key=api_key, timeout=LLM_CHECK_SECONDS, max_retries=0)
        # 간단한 테스트 호출 (모델 목록 조회)
        client.models.list()
        
        response_time = (time.time() - start_time) * 1000  # ms
        
        return {
            "status": "healthy",
            "base_url": base_url,
            "response_time_ms": round(response_time, 2),
            "timestamp": time.time()
        }
    
    except Exception as e:
        response_time = (time.time() - start_time) * 1000
        
        return {
            "status": "unhealthy",
            "base_url": base_url,
            "error": redact(str(e)),
            "response_time_ms": round(response_time, 2),
            "timestamp": time.time()
        }


def check_github_connection() -> Dict[str, Any]:
    """GitHub API 연결 상태 확인 (rate limit 포함)"""
    token = os.getenv("GITHUB_TOKEN", "")
    
    if not token:
        return {
            "status": "unhealthy",
            "error": "GITHUB_TOKEN이 설정되지 않았습니다",
            "timestamp": time.time()
        }
    
    start_time = time.time()
    
    try:
        client = make_github(token)
        # rate limit 조회
        rate_limit = client.get_rate_limit()
        core = rate_limit.core
        
        # 인증 상태 확인을 위해 사용자 정보 조회
        user = client.get_user()
        
        response_time = (time.time() - start_time) * 1000  # ms
        
        return {
            "status": "healthy",
            "username": user.login,
            "rate_limit": {
                "remaining": core.remaining,
                "limit": core.limit,
                "reset": int(core.reset.timestamp())
            },
            "response_time_ms": round(response_time, 2),
            "timestamp": time.time()
        }
    
    except Exception as e:
        response_time = (time.time() - start_time) * 1000
        
        return {
            "status": "unhealthy",
            "error": redact(str(e)),
            "response_time_ms": round(response_time, 2),
            "timestamp": time.time()
        }


def get_health_status() -> Dict[str, Any]:
    """전체 헬스 상태 반환"""
    llm_status = check_llm_connection()
    github_status = check_github_connection()
    
    # 전체 상태 결정
    all_components = [llm_status, github_status]
    if all(comp["status"] == "healthy" for comp in all_components):
        overall_status = "healthy"  # 모든 컴포넌트 정상
    elif any(comp["status"] == "unhealthy" for comp in all_components):
        overall_status = "degraded"  # 일부 실패 (운용 가능)
    else:
        overall_status = "healthy"  # 다른 상태
    
    return {
        "status": overall_status,
        "timestamp": time.time(),
        "components": {
            "llm": llm_status,
            "github": github_status
        }
    }
