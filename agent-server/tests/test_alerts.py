"""대시보드 알림 규칙과 웹 푸시: 화면과 푸시가 같은 목록을 쓴다"""
import json
from unittest.mock import Mock

import pytest

import alerts
import push

OK = {"llm": "healthy", "current": None, "queued": [], "deliveries": [], "preparing": [], "delivery_since": {}, "github_remaining": 5000}


def issue(number, stage="development", **more):
    return {"id": number, "repo": "o/app", "stage": stage, "priority": "보통", "body": "", "labels": [], "stopped": False, **more}


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_DIR", str(tmp_path))
    alerts._idle_since.clear()


def test_긴급_알림은_질문과_멈춤과_중요도_높음():
    found = alerts.build([issue(1, stopped=True), issue(2, priority="높음", stage="pending")], OK, [("o/app", 3)], None, 1000)
    assert [(a["kind"], a["id"]) for a in found] == [("긴급", "kickoff"), ("긴급", "stopped"), ("긴급", "high")]
    assert found[1]["anchor"] == "issue-o--app-1" and "app#1" in found[1]["text"]


def test_처리_중인_작업이_없는_이슈는_두_번_확인되면_병목():
    assert alerts.build([issue(1)], OK, [], None, 1000) == []
    assert [a["kind"] for a in alerts.build([issue(1)], OK, [], None, 1011)] == ["병목"]
    # 줄에 다시 서면 지운다
    assert alerts.build([issue(1)], {**OK, "queued": ["o/app#1"]}, [], None, 1100) == []


def test_점검_항목은_아직_맡은_이슈가_없을_때만():
    health = {"checked_at": "c", "repos": [{"repo": "o/app", "findings": [{"level": "경고", "text": "CI 검사가 없습니다"}]}]}
    found = alerts.build([], OK, [], health, 1000)
    assert found[0]["finding"] == {"repo": "o/app", "level": "경고", "text": "CI 검사가 없습니다", "checked_at": "c"}
    taken = issue(9, stage="pending", body="<!-- inspection: CI 검사가 없습니다 -->")
    assert alerts.build([taken], OK, [], health, 1000) == []


def _subscription(n=1):
    return {"endpoint": f"https://push.example.com/{n}", "keys": {"p256dh": "a", "auth": "b"}}


def test_새_알림만_한_번_보낸다(monkeypatch):
    sent = Mock()
    monkeypatch.setattr(push, "webpush", sent)
    assert push.subscribe(_subscription()) and push.has_subscribers()
    first = alerts.build([issue(1, stopped=True)], OK, [], None, 1000)
    assert push.notify(first) == 1 and push.notify(first) == 0
    assert json.loads(sent.call_args.kwargs["data"])["id"] == "stopped"
    # 같은 묶음에 새 이슈가 더해지면 다시 알린다
    assert push.notify(alerts.build([issue(1, stopped=True), issue(2, stopped=True)], OK, [], None, 1001)) == 1


def test_끝난_구독은_지운다(monkeypatch):
    error = push.WebPushException("gone", response=Mock(status_code=410))
    monkeypatch.setattr(push, "webpush", Mock(side_effect=error))
    push.subscribe(_subscription())
    push.notify([{"id": "llm", "kind": "이상", "text": "x", "subjects": ["llm"]}])
    assert not push.has_subscribers()


@pytest.mark.parametrize("bad", [None, {}, {"endpoint": "http://x", "keys": {"p256dh": "a", "auth": "b"}}, {"endpoint": "https://x", "keys": {}}])
def test_형식이_틀린_구독은_받지_않는다(bad):
    assert not push.subscribe(bad)


def test_키는_한_번_만들어_본인만_읽게_둔다(tmp_path):
    first = push.keys()
    assert push.keys() == first and len(first["public"]) > 80
    assert (tmp_path / "push_keys.json").stat().st_mode & 0o777 == 0o600


def test_알림_API는_목록과_푸시_공개_키를_준다(monkeypatch):
    from fastapi.testclient import TestClient

    import auth
    from main import app
    from routers import alerts as router

    async def fake():
        return []
    monkeypatch.setattr(router, "current_alerts", fake)
    app.dependency_overrides[auth.verify_api_key] = lambda: "test"
    try:
        client = TestClient(app)
        got = client.get("/api/alerts").json()
        bad = client.post("/api/push/subscribe", json={"subscription": {}})
    finally:
        app.dependency_overrides.clear()
    assert got["alerts"] == [] and got["push_key"] and bad.status_code == 400
