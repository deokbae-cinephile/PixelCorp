"""대시보드 알림 규칙과 웹 푸시: 화면과 푸시가 같은 목록을 쓴다"""
import asyncio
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
    return {"endpoint": f"https://web.push.apple.com/{n}", "keys": {"p256dh": "a", "auth": "b"}}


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


LLM_DOWN = [{"id": "llm", "kind": "이상", "text": "x", "subjects": ["llm"]}]


@pytest.mark.parametrize("error", [push.WebPushException("busy", response=Mock(status_code=503)), OSError("끊김")])
def test_전송에_실패한_알림은_구독을_남기고_다음에_다시_보낸다(monkeypatch, error):
    sent = Mock(side_effect=[error, None])
    monkeypatch.setattr(push, "webpush", sent)
    push.subscribe(_subscription())
    assert [push.notify(LLM_DOWN) for _ in range(3)] == [0, 1, 0]
    assert push.has_subscribers()


def test_보낸_기록은_기기마다_따로_둔다(monkeypatch):
    sent = Mock()
    monkeypatch.setattr(push, "webpush", sent)
    push.subscribe(_subscription(1))
    push.notify(LLM_DOWN)
    # 나중에 등록한 기기도 지금 열린 알림을 받고, 앞 기기는 앱을 다시 열어 등록해도 또 받지 않는다
    push.subscribe(_subscription(2))
    push.subscribe(_subscription(1))
    assert push.notify(LLM_DOWN) == 1
    assert sent.call_args.kwargs["subscription_info"] == _subscription(2)


def test_해결됐다가_다시_생기면_알리고_못_읽은_동안_빠진_것은_다시_알리지_않는다(monkeypatch):
    monkeypatch.setattr(push, "webpush", Mock())
    push.subscribe(_subscription())
    push.notify(LLM_DOWN)
    push.notify([], complete=False)
    assert push.notify(LLM_DOWN) == 0
    push.notify([])
    assert push.notify(LLM_DOWN) == 1


def test_오래_열지_않은_기기에는_보내지_않는다(monkeypatch):
    push.subscribe(_subscription())
    now = push.time.time()
    monkeypatch.setattr(push.time, "time", lambda: now + (push.SUBSCRIPTION_DAYS + 1) * 86400)
    assert not push.has_subscribers()


def test_앞_알림이_실패해도_뒤_알림을_보낸다(monkeypatch):
    sent = Mock(side_effect=[OSError("끊김"), None])
    monkeypatch.setattr(push, "webpush", sent)
    push.subscribe(_subscription())
    assert push.notify(LLM_DOWN + [{"id": "stopped", "kind": "긴급", "text": "y", "subjects": ["stopped:o/app#1"]}]) == 1
    assert json.loads(sent.call_args.kwargs["data"])["id"] == "stopped"


def test_파일을_잠깐_못_읽으면_구독과_키를_덮어쓰지_않는다(tmp_path, monkeypatch):
    push.keys()
    push.subscribe(_subscription())
    before = {f.name: f.read_text() for f in tmp_path.iterdir()}
    with monkeypatch.context() as broken:
        broken.setattr(push.Path, "read_text", Mock(side_effect=PermissionError("잠김")))
        for call in (push.keys, lambda: push.subscribe(_subscription(2)), lambda: push.notify([])):
            with pytest.raises(PermissionError):
                call()
    assert {f.name: f.read_text() for f in tmp_path.iterdir()} == before


@pytest.mark.parametrize("remaining", [50, 0])
def test_GitHub_한도가_적으면_푸시_확인이_요청을_쓰지_않는다(monkeypatch, remaining):
    from routers import alerts as router
    told, ticks = [], iter([None])

    async def sleep(_seconds):
        # 한 번 돌고 끝낸다
        try:
            next(ticks)
        except StopIteration:
            raise asyncio.CancelledError from None
    monkeypatch.setattr(router.asyncio, "sleep", sleep)
    monkeypatch.setattr(router.push, "has_subscribers", lambda: True)
    monkeypatch.setattr(router.push, "notify", lambda found, complete: told.append(([a["id"] for a in found], complete)))
    monkeypatch.setattr(router, "current_alerts", Mock(side_effect=AssertionError("GitHub를 읽으면 안 된다")))
    monkeypatch.setattr(router.orchestrator, "status", lambda: {**OK, "github_remaining": remaining})
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(router.push_loop())
    assert told == [(["github"], False)]


def test_읽지_못한_자료는_알림이_없는_것과_구분한다():
    failed = {"checked_at": "c", "repos": [{"repo": "o/app", "findings": [{"level": "경고", "text": "점검하지 못했습니다: 502"}]}]}
    found = alerts.build([], OK, [], failed, 1000, ["web 이슈 목록"])
    # 점검 실패는 이슈로 등록할 항목이 아니다
    assert [(a["id"], a["finding"]) for a in found] == [(alerts.UNREAD, None)]
    assert "web 이슈 목록" in found[0]["text"] and "app 점검 결과" in found[0]["text"]


def _sources(monkeypatch, issue_body, health, failed_questions=()):
    failed_questions = list(failed_questions)
    from fastapi.responses import JSONResponse

    import health as health_module
    from routers import alerts as router

    async def questions(_key):
        return JSONResponse({"questions": [], "failed": failed_questions})

    async def listed(_key):
        return JSONResponse(issue_body)
    monkeypatch.setattr(router.issues, "get_issues", listed)
    monkeypatch.setattr(router.kickoff, "get_questions", questions)
    monkeypatch.setattr(router.inspection, "repo_health", health)
    monkeypatch.setattr(health_module, "check_llm_connection", lambda: {"status": "healthy"})
    return router


def test_이슈나_점검을_못_읽으면_알린다(monkeypatch):
    async def broken(*_):
        raise RuntimeError("502")
    router = _sources(monkeypatch, {"issues": [], "failed_repos": ["o/web"]}, broken, ["o/app#3"])
    monkeypatch.setattr(router.orchestrator, "status", lambda: OK)
    [found] = asyncio.run(router.current_alerts())
    assert found["id"] == alerts.UNREAD and all(what in found["text"] for what in ("web 이슈 목록", "app#3 착수 질문", "점검 결과"))


def test_조회하는_사이_끝난_작업은_지연으로_알리지_않는다(monkeypatch):
    state = {**OK, "delivery_since": {"o/app#1": 0}}

    async def slow(*_):
        state["delivery_since"] = {}
        return {"repos": []}
    router = _sources(monkeypatch, {"issues": []}, slow)
    monkeypatch.setattr(router.orchestrator, "status", lambda: dict(state))
    assert asyncio.run(router.current_alerts()) == []


def test_모델_서버_확인은_오래_기다리지_않는다(monkeypatch):
    import health
    client = Mock()
    monkeypatch.setattr(health, "OpenAI", client)
    assert health.check_llm_connection()["status"] == "healthy"
    assert client.call_args.kwargs["timeout"] <= 10 and client.call_args.kwargs["max_retries"] == 0


@pytest.mark.parametrize("bad", [None, {}, {"endpoint": "http://x", "keys": {"p256dh": "a", "auth": "b"}}, {"endpoint": "https://web.push.apple.com/1", "keys": {}},
                                 # 푸시 서비스가 아닌 주소로는 서버가 요청을 보내지 않는다
                                 *({"endpoint": e, "keys": {"p256dh": "a", "auth": "b"}} for e in (
                                     "https://192.168.0.1/x", "https://evilpush.apple.com.example.com/x", "https://notpush.apple.com/x",
                                     "https://web.push.apple.com:8443/x", "https://web.push.apple.com@10.0.0.1/x"))])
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
        # 키 파일을 못 써도 알림 목록은 나온다
        monkeypatch.setattr(push, "keys", Mock(side_effect=PermissionError("읽기 전용")))
        without_key = client.get("/api/alerts")
    finally:
        app.dependency_overrides.clear()
    assert got["alerts"] == [] and got["push_key"] and bad.status_code == 400
    assert without_key.json() == {"alerts": [], "push_key": ""}
