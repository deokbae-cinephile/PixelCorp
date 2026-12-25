"""맥 알림: 점검 심각·작업 멈춤·QA 확인 필요를 알림 센터로 보내고, 같은 알림은 반복하지 않는지"""
import asyncio
from unittest.mock import patch

import mac_notify


def _enable(monkeypatch):
    monkeypatch.setenv("MAC_NOTIFY", "1")
    monkeypatch.setattr(mac_notify.sys, "platform", "darwin")
    mac_notify._sent.clear()


def test_sends_once_within_dedup_window(monkeypatch):
    _enable(monkeypatch)
    with patch("mac_notify.subprocess.Popen") as popen:
        assert mac_notify.notify("작업 멈춤: r#1", "자동 배포를 멈췄어요", key="stop:r#1") is True
        assert mac_notify.notify("작업 멈춤: r#1", "또", key="stop:r#1") is False
    assert popen.call_count == 1
    script = popen.call_args.args[0][2]
    assert 'subtitle "작업 멈춤: r#1"' in script and 'with title "PixelCorp"' in script


def test_quotes_are_escaped_for_applescript(monkeypatch):
    _enable(monkeypatch)
    with patch("mac_notify.subprocess.Popen") as popen:
        mac_notify.notify("t", 'say "hi" \\ end\n다음 줄')
    assert 'display notification "say \\"hi\\" \\\\ end 다음 줄"' in popen.call_args.args[0][2]


def test_disabled_sends_nothing(monkeypatch):
    monkeypatch.setenv("MAC_NOTIFY", "0")
    with patch("mac_notify.subprocess.Popen") as popen:
        assert mac_notify.notify("t", "m") is False
    popen.assert_not_called()


import pytest
from unittest.mock import AsyncMock


@pytest.mark.asyncio
async def test_kickoff_question_notifies_boss_once():
    """착수에서 개발자가 질문하면 대표에게 맥 알림을 보낸다 (이미 올라 있는 질문은 다시 알리지 않는다)"""
    from orchestrator import Orchestrator, Stage, Task
    orch = Orchestrator()
    task = Task(stage=Stage.KICKOFF, issue_number=32, repo_owner="o", repo_name="movie-app")
    with patch("websocket.manager.broadcast", new=AsyncMock()), patch("orchestrator.QUESTION_NOTIFY_DELAY", 0), \
         patch("orchestrator.mac_notify.notify") as notify:
        await orch._request_answer(task, "o/movie-app", [{"question": "?"}])
        await orch._request_answer(task, "o/movie-app", [{"question": "?"}])
        await asyncio.gather(*orch._question_alerts)
    notify.assert_called_once()
    assert notify.call_args.args[0] == "답변 필요: movie-app#32"


@pytest.mark.asyncio
async def test_기다리는_동안_답이_오면_답변_필요_알림을_보내지_않는다():
    """리허설 스크립트가 30초 안에 답했는데 알림이 바로 가서, 열어 보면 이미 답이 끝나 있었다"""
    from orchestrator import Orchestrator, Stage, Task
    orch = Orchestrator()
    task = Task(stage=Stage.KICKOFF, issue_number=33, repo_owner="o", repo_name="movie-app")
    with patch("websocket.manager.broadcast", new=AsyncMock()), patch("orchestrator.QUESTION_NOTIFY_DELAY", 0), \
         patch("orchestrator.mac_notify.notify") as notify:
        await orch._request_answer(task, "o/movie-app", [{"question": "?"}])
        from approval import get_approval_queue
        with patch.object(get_approval_queue(), "get_approval_status", return_value={"status": "approved"}):
            await asyncio.gather(*orch._question_alerts)
    notify.assert_not_called()


@pytest.mark.asyncio
async def test_stop_for_boss_comments_notifies_and_marks_stopped():
    """서버가 스스로 넘길 수 없으면 사유를 남기고, 맥 알림을 보내고, 멈춤 라벨을 붙인다"""
    from orchestrator import Orchestrator
    orch = Orchestrator()
    with patch("websocket.manager.broadcast", new=AsyncMock()), \
         patch.object(orch.github, "add_comment") as comment, \
         patch.object(orch.github, "get_issue", return_value={"state": "open", "labels": ["stage/qa"]}), \
         patch.object(orch.github, "add_label") as label, \
         patch("orchestrator.mac_notify.notify") as notify:
        await orch._stop_for_boss("o/movie-app", 7, "기본 브랜치 CI가 여전히 실패해요.")
    assert "기본 브랜치 CI가 여전히 실패해요." in comment.call_args.args[2]
    label.assert_called_once_with("o/movie-app", 7, "status/stopped")
    assert notify.call_args.args[0] == "대표 확인 필요: movie-app#7"
