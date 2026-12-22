"""
대표에게 맥 알림 센터로 알린다: 점검 심각 항목, 작업 멈춤, QA 확인 필요 (2026-12-15 대표 결정).

osascript의 display notification을 쓴다. 기다리지 않고 띄우며, 실패해도 서버 동작에는 영향이 없다.
같은 알림은 DEDUP_SECONDS 안에 한 번만 보낸다. 맥이 아니거나 MAC_NOTIFY=0이면 보내지 않는다.
"""

import os
import subprocess

import app_name
import sys
import time
from typing import Dict

from logger import get_logger

logger = get_logger("mac_notify")

DEDUP_SECONDS = 600
_sent: Dict[str, float] = {}


def _quote(text: str) -> str:
    """AppleScript 문자열 따옴표 안에 넣을 수 있게 역슬래시·큰따옴표를 이스케이프한다 (줄바꿈은 공백으로)"""
    return '"' + " ".join(text.split()).replace("\\", "\\\\").replace('"', '\\"') + '"'


def notify(title: str, message: str, key: str = "") -> bool:
    """알림을 띄운다 (보냈으면 True). key가 같으면 DEDUP_SECONDS 안에 다시 보내지 않는다"""
    if os.getenv("MAC_NOTIFY", "1") == "0" or sys.platform != "darwin":
        return False
    key = key or f"{title}|{message}"
    now = time.time()
    if now - _sent.get(key, 0) < DEDUP_SECONDS:
        return False
    _sent[key] = now
    script = f"display notification {_quote(message[:200])} with title {_quote(app_name.get())} subtitle {_quote(title[:80])}"
    try:
        subprocess.Popen(["osascript", "-e", script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError as e:
        logger.warning(f"맥 알림을 띄우지 못했습니다: {e}")
        return False
