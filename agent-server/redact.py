"""이슈 코멘트·로그·오류 문구처럼 남에게 보일 수 있는 글에서 토큰을 가린다"""

import os
import re

# 주소에 든 인증 정보(https://사용자:토큰@)와 GitHub 토큰 모양(ghp_… 등)
_AUTH_IN_URL = re.compile(r"://[^/@\s]+@")
_GITHUB_TOKEN_LIKE = re.compile(r"\bgh[pousr]_[A-Za-z0-9]{8,}\b|\bgithub_pat_[A-Za-z0-9_]{8,}\b")


def redact(text: str) -> str:
    """이슈 코멘트처럼 남에게 보이는 곳에 쓰기 전에 토큰을 가린다 (git 명령 오류에는 토큰이 든 주소가 섞일 수 있다)"""
    token = os.getenv("GITHUB_TOKEN", "")
    if token:
        text = text.replace(token, "***")
    return _GITHUB_TOKEN_LIKE.sub("***", _AUTH_IN_URL.sub("://***@", text))
