"""손으로 종료해 멈춘 단계를 대표가 상세 창의 다음 단계 시작 버튼으로 이어 가고, 종료하면 실행기도 중간에 멈춘다"""
from unittest.mock import AsyncMock, Mock, patch

import pytest
from fastapi.testclient import TestClient

import project_flow as pf

PAUSED = pf.STAGE_PAUSED + "\n\n마지막 작업을 손으로 종료해..."


def test_멈춘_코멘트_뒤에_다음_단계가_시작되지_않았을_때만_시작할_수_있다():
    assert pf.stage_paused([pf.PLAN_DONE, PAUSED]) is True
    assert pf.stage_paused([pf.PLAN_DONE]) is False
    # 이미 다음 단계를 등록했거나 완성을 알렸으면 버튼을 보이지 않는다
    assert pf.stage_paused([pf.PLAN_DONE, PAUSED, pf.stage_started(2)]) is False
    assert pf.stage_paused([pf.PLAN_DONE, PAUSED, pf.ALL_DONE]) is False
    # 2단계를 손으로 다시 닫았으면 또 시작할 수 있다
    assert pf.stage_paused([PAUSED, pf.stage_started(2), PAUSED]) is True


@pytest.fixture
def client():
    import main
    from auth import verify_api_key
    main.app.dependency_overrides[verify_api_key] = lambda: True
    yield TestClient(main.app), main
    main.app.dependency_overrides.clear()


def test_다음_단계_시작_API는_병합으로_끝난_것처럼_다음_단계를_만든다(client):
    http, main = client
    with patch.object(main.orchestrator.github, "get_comments", return_value=[{"body": pf.PLAN_DONE}, {"body": PAUSED}]), \
         patch.object(main.orchestrator, "_finish_stage", new=AsyncMock(return_value=True)) as finish:
        res = http.post("/api/projects/next-stage", json={"repo": "o/r", "issue_id": 5})
    assert res.status_code == 200
    finish.assert_awaited_once_with("o/r", 5, merged=True)


def test_멈춘_단계가_없으면_다음_단계를_만들지_않는다(client):
    http, main = client
    with patch.object(main.orchestrator.github, "get_comments", return_value=[{"body": PAUSED}, {"body": pf.stage_started(2)}]), \
         patch.object(main.orchestrator, "_finish_stage", new=AsyncMock(return_value=True)) as finish:
        res = http.post("/api/projects/next-stage", json={"repo": "o/r", "issue_id": 5})
    assert res.status_code == 409
    finish.assert_not_awaited()


def test_다음_단계를_만들지_못하면_실패로_알린다(client):
    http, main = client
    with patch.object(main.orchestrator.github, "get_comments", return_value=[{"body": PAUSED}]), \
         patch.object(main.orchestrator, "_finish_stage", new=AsyncMock(return_value=False)):
        res = http.post("/api/projects/next-stage", json={"repo": "o/r", "issue_id": 5})
    assert res.status_code == 409


def test_진행_기록은_다음_단계를_시작할_수_있는지_알려_준다(client):
    http, main = client
    data = {"comments": [], "pulls": [], "marks": [{"created_at": "2026-12-23T00:00:00+00:00", "body": PAUSED[:120]}]}
    with patch.object(main.orchestrator.github, "issue_activity", return_value=data):
        res = http.get("/api/issue-activity?repo=o/r&number=5")
    assert res.json()["next_stage_ready"] is True


def test_종료하면_실행기에_중간_취소를_알린다():
    import agent_runner
    from orchestrator import Orchestrator
    cancel = Mock()
    with patch.object(agent_runner, "cancel", cancel, create=True):
        Orchestrator().forget_issue("o/r", 3)
    cancel.assert_called_once_with("o/r#3")
