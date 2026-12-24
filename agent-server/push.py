"""
웹 푸시: 홈 화면에 설치한 웹앱으로 새 알림을 보낸다.
키(VAPID)는 처음 쓸 때 이 기기에서 만들고, 구독 정보와 함께 git에 넣지 않는 파일에 둔다.
"""
import base64
import json
import os
import threading
from pathlib import Path
from typing import Dict, List

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pywebpush import WebPushException, webpush

import app_name
from logger import get_logger

logger = get_logger("push")

# 구독은 기기 몇 대면 충분하다 (외부 입력이 끝없이 쌓이지 않게)
MAX_SUBSCRIPTIONS = 20
_lock = threading.Lock()


def _dir() -> Path:
    return Path(os.getenv("PUSH_DIR", str(Path(__file__).resolve().parent)))


def _read(name: str, fallback):
    try:
        data = json.loads((_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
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


def _state() -> dict:
    data = _read("push_subscriptions.json", {})
    return {"subscriptions": data.get("subscriptions") or [], "sent": data.get("sent") or []}


def has_subscribers() -> bool:
    return bool(_state()["subscriptions"])


def subscribe(subscription: object) -> bool:
    """브라우저가 준 구독 정보를 저장한다. 형식이 틀리면 False"""
    if not isinstance(subscription, dict):
        return False
    endpoint, sub_keys = subscription.get("endpoint"), subscription.get("keys")
    if not (isinstance(endpoint, str) and endpoint.startswith("https://") and len(endpoint) <= 2000
            and isinstance(sub_keys, dict) and all(isinstance(sub_keys.get(k), str) and sub_keys[k] for k in ("p256dh", "auth"))):
        return False
    entry = {"endpoint": endpoint, "keys": {k: sub_keys[k] for k in ("p256dh", "auth")}}
    with _lock:
        state = _state()
        state["subscriptions"] = ([s for s in state["subscriptions"] if s["endpoint"] != endpoint] + [entry])[-MAX_SUBSCRIPTIONS:]
        _write("push_subscriptions.json", state)
    return True


def _send(subscription: dict, payload: str) -> bool:
    """보낸다. 구독이 끝났으면(404·410) False"""
    try:
        webpush(subscription_info=subscription, data=payload, vapid_private_key=keys()["private"],
                # webpush가 이 사전에 값을 더하므로 매번 새로 만든다
                vapid_claims={"sub": os.getenv("PUSH_CONTACT", "mailto:admin@example.com")}, ttl=3600, timeout=10)
    except WebPushException as e:
        status = getattr(e.response, "status_code", None)
        if status in (404, 410):
            return False
        logger.warning("푸시 전송 실패", status=status)
    except Exception as e:
        logger.warning("푸시 전송 실패", error=type(e).__name__)
    return True


def notify(alerts: List[dict]) -> int:
    """아직 알리지 않은 것이 든 알림만 보낸다 (보낸 알림 수)"""
    with _lock:
        state = _state()
    sent = set(state["sent"])
    fresh = [a for a in alerts if set(a["subjects"]) - sent]
    gone = set()
    for alert in fresh:
        payload = json.dumps({"title": app_name.get(), "body": f"[{alert['kind']}] {alert['text']}"[:300], "id": alert["id"]},
                             ensure_ascii=False)
        gone |= {s["endpoint"] for s in state["subscriptions"] if not _send(s, payload)}
    with _lock:
        state = _state()
        state["subscriptions"] = [s for s in state["subscriptions"] if s["endpoint"] not in gone]
        # 지금 남아 있는 것만 기억한다: 해결됐다가 다시 생기면 다시 알린다
        state["sent"] = sorted({s for a in alerts for s in a["subjects"]})
        _write("push_subscriptions.json", state)
    return len(fresh)
