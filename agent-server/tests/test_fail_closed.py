"""대표의 뜻(보류·종료·카드 이동)을 GitHub에서 읽지 못하면 모르는 채로 시작·반영·병합하지 않는다 (2026-12-24 감사).
일시 오류는 다시 읽어 넘기고, 끝내 모르면 손대지 않고 복구 순찰이 이어 가게 한다"""
from unittest.mock import AsyncMock, Mock, patch

import pytest

from delivery import StateUnknown
from orchestrator import Stage, Task
from task_types import STOPPED_LABEL
from tests.test_delivery import OK, make_github
from tests.test_fix_flow import R, _developer, flow  # noqa: F401 (flow는 fixture)
from tests.test_fix_qa import _merge_client, deliver

pytestmark = pytest.mark.asyncio


def _task(n, stage):
    return Task(stage=Stage(stage), issue_number=n, repo_owner="o", repo_name="flow")


def _broken(flow, name, times=None):
    """GitHub 조회 하나가 실패한다 (times번만, 없으면 계속)"""
    real, left = getattr(flow.github, name), [times]

    def call(*args, **kwargs):
        if left[0] is None or left[0] > 0:
            left[0] = left[0] and left[0] - 1
            raise RuntimeError("GitHub 502")
        return real(*args, **kwargs)
    return patch.object(flow.github, name, side_effect=call)


@pytest.mark.parametrize("name, stage", [("get_issue", "development"), ("get_comments", "pending")])
async def test_이슈나_보류를_확인하지_못하면_시작하지_않는다(flow, name, stage):
    n = flow.github.add(f"stage/{stage}")
    agent = _developer(flow)
    with _broken(flow, name), patch.object(flow, "get_agent", return_value=agent):
        await flow._execute_task(_task(n, stage))
    agent.execute.assert_not_awaited()
    assert flow.github.issues[n]["labels"] == [f"stage/{stage}"]


async def test_일시_오류는_다시_읽어_이어_간다(flow):
    n = flow.github.add("stage/pending")
    with _broken(flow, "get_issue", times=2):
        assert await flow._card_in(R, n, "pending") is True


async def test_개발이_끝난_뒤_카드_위치를_모르면_PR만_두고_순찰이_이어_간다(flow):
    n = flow.github.add("stage/development")
    outage = _broken(flow, "get_issue")

    async def start_outage(_n):
        outage.start()
    with patch.object(flow, "get_agent", return_value=_developer(flow, during=start_outage)), \
         patch.object(flow, "_needs_kickoff", new=AsyncMock(return_value=False)), patch.object(flow, "_start_delivery") as watch:
        await flow._execute_task(_task(n, "development"))
        outage.stop()
        assert flow.github.issues[n]["labels"] == ["stage/development"]
        watch.assert_not_called()
        # GitHub가 돌아오면 순찰이 올라간 PR을 찾아 QA로 옮기고 감시를 붙인다
        assert await flow.recover([R]) == [f"{R}#{n}:delivery"]
        watch.assert_called_once()


async def test_병합_직전에_상태를_모르면_병합하지_않는다():
    gh = make_github([OK])
    # 첫 확인은 되고, CI를 기다린 뒤 병합 직전부터 계속 실패한다
    active = AsyncMock(side_effect=[True] + [RuntimeError("GitHub 502")] * 20)
    with pytest.raises(StateUnknown):
        await deliver(gh, is_active=active)
    gh.squash_merge_pr.assert_not_called()


async def test_감시가_상태를_몰라_끝나면_멈춤으로_표시하지_않는다(flow):
    n = flow.github.add("stage/qa")
    pr = flow.github.pull(n)
    with patch("delivery.DeliveryPipeline.run", new=AsyncMock(side_effect=RuntimeError("GitHub 502"))), _broken(flow, "get_issue"):
        await flow._deliver(_task(n, "qa"), R, {"pr_number": pr["number"], "branch": pr["branch"]})
    assert STOPPED_LABEL not in flow.github.issues[n]["labels"]


async def test_상태를_몰라_끝난_감시는_GitHub가_돌아와도_멈춤으로_남지_않는다(flow):
    n = flow.github.add("stage/qa")
    pr = flow.github.pull(n)
    with patch("delivery.DeliveryPipeline.run", new=AsyncMock(side_effect=StateUnknown("GitHub 502"))):
        await flow._deliver(_task(n, "qa"), R, {"pr_number": pr["number"], "branch": pr["branch"]})
    assert STOPPED_LABEL not in flow.github.issues[n]["labels"]
    with patch.object(flow, "_start_delivery") as watch:
        assert await flow.recover([R]) == [f"{R}#{n}:delivery"]
        watch.assert_called_once()


async def test_CI를_확인한_뒤_새_커밋이_올라오면_다시_확인하고_병합한다():
    gh = make_github([OK])
    base = {"branch": "b", "state": "open", "merged": False, "mergeable": True}
    old, new = {**base, "head_sha": "old"}, {**base, "head_sha": "new"}
    # 충돌 확인·CI 확인은 old, 병합하려는 순간부터 new
    gh.get_pr_info = Mock(side_effect=[old, old] + [new] * 9)
    assert (await deliver(gh, use_review=False)).merged
    gh.squash_merge_pr.assert_called_once_with("o/r", 10, "new")
    assert [c.args[1] for c in gh.get_ci_status.call_args_list] == ["old", "new"]


async def test_병합_요청에_확인한_커밋을_넣는다():
    pr = Mock(merged=False, mergeable=True)
    pr.merge.return_value = Mock(merged=True, message="ok", sha="m1")
    _merge_client(pr).squash_merge_pr("o/r", 5, "abc")
    assert pr.merge.call_args.kwargs == {"merge_method": "squash", "sha": "abc"}


async def test_앞_차례를_확인하지_못하면_ROADMAP_작업을_미룬다(flow):
    n = flow.github.add("stage/development", body="<!-- plan-item: parent=1 order=2 -->")
    with _broken(flow, "get_issues"):
        assert await flow._plan_item_turn_now(R, n) is False
