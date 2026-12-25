"""
웹 푸시: 홈 화면에 설치한 웹앱으로 새 알림을 보낸다.
키(VAPID)는 처음 쓸 때 이 기기에서 만들고, 구독 정보와 함께 git에 넣지 않는 파일에 둔다.
"""
import base64
import json
import os
import threading
import time
from pathlib import Path
from typing import Dict, List
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pywebpush import WebPushException, webpush

import app_name
from logger import get_logger

logger = get_logger("push")

# 구독은 기기 몇 대면 충분하다 (외부 입력이 끝없이 쌓이지 않게)
MAX_SUBSCRIPTIONS = 20
# 웹앱을 열 때마다 구독을 다시 등록한다. 이만큼 등록이 없으면 대시보드에 더 접근하지 않는 기기로 보고 보내지 않는다
SUBSCRIPTION_DAYS = 30
# 브라우저의 푸시 서비스만 받는다: 서버가 아무 주소로나 요청을 보내지 않게 (Chrome·Firefox·Safari·Edge)
PUSH_HOSTS = ("fcm.googleapis.com", "push.services.mozilla.com", "push.apple.com", "notify.windows.com")
_lock = threading.Lock()


def _dir() -> Path:
    return Path(os.getenv("PUSH_DIR") or Path(__file__).resolve().parent)


def _read(name: str, fallback):
    """없거나 형식이 깨진 파일만 빈 것으로 본다. 잠깐 읽지 못한 것은 예외로 둔다: 빈 값으로 보고 쓰면 구독과 키를 덮어쓴다"""
    try:
        data = json.loads((_dir() / name).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return fallback
    return data if isinstance(data, type(fallback)) else fallback


def _write(name: str, data) -> None:
    """본인만 읽을 수 있게, 다 쓴 파일로 한 번에 바꾼다"""
    path = _dir() / name
    temp = path.with_name(f"{name}.tmp")
    with open(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(temp, path)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def keys() -> Dict[str, str]:
    with _lock:
        saved = _read("push_keys.json", {})
        if saved.get("private") and saved.get("public"):
            return saved
        key = ec.generate_private_key(ec.SECP256R1())
        saved = {
            "private": _b64(key.private_numbers().private_value.to_bytes(32, "big")),
            "public": _b64(key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)),
        }
        _write("push_keys.json", saved)
        return saved


def _subscriptions() -> List[dict]:
    """보낼 기기 목록. sent는 그 기기에 이미 알린 것, seen은 마지막으로 등록한 시각"""
    saved = _read("push_subscriptions.json", {}).get("subscriptions") or []
    oldest = time.time() - SUBSCRIPTION_DAYS * 86400
    return [s for s in saved if s.get("seen", 0) > oldest]


def has_subscribers() -> bool:
    return bool(_subscriptions())


def _push_service(endpoint: object) -> bool:
    """알려진 푸시 서비스의 https 주소인지"""
    if not isinstance(endpoint, str) or len(endpoint) > 2000:
        return False
    try:
        url = urlsplit(endpoint)
        host, port = url.hostname or "", url.port
    except ValueError:
        return False
    return url.scheme == "https" and port in (None, 443) and any(host == h or host.endswith(f".{h}") for h in PUSH_HOSTS)


def subscribe(subscription: object) -> bool:
    """브라우저가 준 구독 정보를 저장한다. 형식이 틀리면 False"""
    if not isinstance(subscription, dict):
        return False
    endpoint, sub_keys = subscription.get("endpoint"), subscription.get("keys")
    if not (_push_service(endpoint) and isinstance(sub_keys, dict)
            and all(isinstance(sub_keys.get(k), str) and sub_keys[k] for k in ("p256dh", "auth"))):
        return False
    with _lock:
        saved = _subscriptions()
        # 앱을 열 때마다 다시 등록하므로 이미 알린 기록은 이어 간다 (같은 알림이 또 가지 않게)
        sent = next((s.get("sent") or [] for s in saved if s["endpoint"] == endpoint), [])
        entry = {"endpoint": endpoint, "keys": {k: sub_keys[k] for k in ("p256dh", "auth")}, "seen": time.time(), "sent": sent}
        rest = [s for s in saved if s["endpoint"] != endpoint]
        _write("push_subscriptions.json", {"subscriptions": (rest + [entry])[-MAX_SUBSCRIPTIONS:]})
    return True


def _send(subscription: dict, payload: str) -> str:
    """보낸 결과: sent(보냄), gone(구독이 끝남: 404·410), failed(일시 실패: 다음 주기에 다시)"""
    try:
        webpush(subscription_info={k: subscription[k] for k in ("endpoint", "keys")}, data=payload, vapid_private_key=keys()["private"],
                # webpush가 이 사전에 값을 더하므로 매번 새로 만든다
                vapid_claims={"sub": os.getenv("PUSH_CONTACT") or "mailto:admin@example.com"}, ttl=3600, timeout=10)
    except WebPushException as e:
        status = getattr(e.response, "status_code", None)
        if status in (404, 410):
            return "gone"
        logger.warning("푸시 전송 실패 (다음 주기에 다시)", status=status)
        return "failed"
    except Exception as e:
        logger.warning("푸시 전송 실패 (다음 주기에 다시)", error=type(e).__name__)
        return "failed"
    return "sent"


def notify(alerts: List[dict], complete: bool = True) -> int:
    """기기마다 아직 알리지 않은 것이 든 알림만 보낸다 (보낸 횟수).
    complete=False는 일부 자료를 못 읽은 목록: 빠진 알림을 해결된 것으로 보지 않는다 (다시 읽혔을 때 또 알리지 않게)"""
    now_open = {s for a in alerts for s in a["subjects"]}
    count, gone, delivered = 0, set(), {}
    for device in _subscriptions():
        endpoint = device["endpoint"]
        done = delivered[endpoint] = set(device.get("sent") or [])
        for alert in alerts:
            if not set(alert["subjects"]) - done:
                continue
            payload = json.dumps({"title": app_name.get(), "body": f"[{alert['kind']}] {alert['text']}"[:300], "id": alert["id"]},
                                 ensure_ascii=False)
            result = _send(device, payload)
            if result == "sent":
                count += 1
                done.update(alert["subjects"])
            elif result == "gone":
                gone.add(endpoint)
                break
    with _lock:
        # 보내는 사이 새로 등록한 기기를 잃지 않게 다시 읽어 합친다
        kept = [s for s in _subscriptions() if s["endpoint"] not in gone]
        for s in kept:
            done = delivered.get(s["endpoint"], set(s.get("sent") or []))
            # 지금 남아 있는 것만 기억한다: 해결됐다가 다시 생기면 다시 알린다
            s["sent"] = sorted(done & now_open if complete else done)
        _write("push_subscriptions.json", {"subscriptions": kept})
    return count
