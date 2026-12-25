"""줄 서는 차례: 등록순이고 중요도 높음만 맨 앞 (v3.0.0 대표 결정). 진행 중인 작업은 멈추지 않는다"""
import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest

from orchestrator import Orchestrator
from task_types import PRIORITY_ORDER, PriorityTaskQueue, Stage, Task

HIGH, NORMAL, LOW = PRIORITY_ORDER["높음"], PRIORITY_ORDER["보통"], PRIORITY_ORDER["낮음"]


def _task(number, priority, stage=Stage.DEVELOPMENT, repo="r"):
    return Task(stage=stage, issue_number=number, repo_owner="o", repo_name=repo, priority=priority)


@pytest.mark.asyncio
async def test_queue_is_fifo_and_only_high_jumps_ahead():
    """보통과 낮음은 구분 없이 등록순이고, 높음만 맨 앞에 선다"""
    q = PriorityTaskQueue()
    for t in (_task(1, LOW), _task(2, NORMAL), _task(3, HIGH), _task(4, LOW), _task(5, HIGH)):
        await q.put(t)
    assert [(await q.get()).issue_number for _ in range(5)] == [3, 5, 1, 2, 4]


@pytest.mark.asyncio
async def test_raising_priority_of_a_queued_task_moves_it_ahead():
    q = PriorityTaskQueue()
    await q.put(_task(1, NORMAL))
    await q.put(_task(2, LOW))
    assert q.reprioritize("o/r", 2, HIGH) is True
    assert (await q.get()).issue_number == 2
    assert q.reprioritize("o/r", 99, HIGH) is False


@pytest.mark.asyncio
async def test_queue_join_waits_until_every_task_is_done():
    q = PriorityTaskQueue()
    await q.put(_task(1, NORMAL))
    await q.get()
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(q.join(), timeout=0.05)
    q.task_done()
    await asyncio.wait_for(q.join(), timeout=0.5)


@pytest.mark.asyncio
async def test_queue_skips_tasks_that_are_not_ready():
    """지금 시작할 수 없는 작업(앞 PR을 기다리는 개발)은 건너뛰고 뒤의 작업을 먼저 준다"""
    q = PriorityTaskQueue()
    await q.put(_task(1, NORMAL))
    await q.put(_task(2, NORMAL))
    assert (await q.get(lambda t: t.issue_number != 1)).issue_number == 2
    # 준비된 작업이 없으면 기다린다 (워커가 시간 제한을 두고 다시 부른다)
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(q.get(lambda t: False), timeout=0.05)
    assert (await q.get()).issue_number == 1


@pytest.mark.asyncio
async def test_issue_keeps_its_turn_across_stages():
    """이슈마다 순번 하나: 먼저 등록한 이슈가 착수·개발로 넘어가도 뒤에 등록한 이슈보다 앞선다"""
    orch = Orchestrator()
    with patch.object(orch.github, "get_issue", return_value={"labels": ["priority/보통"]}):
        await orch.process_stage("pending", 1, "o/r")
        await orch.process_stage("pending", 2, "o/r")
        first = await orch.task_queue.get()
        orch._queued_tasks.discard(first.key())
        # 1번이 착수로 넘어가 다시 줄을 서도 2번의 대기보다 먼저 나온다
        await orch.process_stage("kickoff", 1, "o/r", chained=True)
    nxt = await orch.task_queue.get()
    assert (first.issue_number, nxt.issue_number, nxt.stage) == (1, 1, Stage.KICKOFF)


@pytest.mark.asyncio
async def test_high_priority_goes_first_without_stopping_current_work():
    """높음은 줄 맨 앞에 서지만 지금 하는 작업은 끝까지 한다"""
    orch = Orchestrator()
    labels = {4: ["priority/보통"], 5: ["priority/높음", "stage/pending"]}
    with patch.object(orch.github, "get_issue", side_effect=lambda repo, n: {"labels": labels[n]}):
        await orch.process_stage("pending", 4, "o/r")
        orch._current = {"repo": "o/r", "issue": 1, "stage": "development", "priority": NORMAL, "started_at": 0}
        await orch.process_stage("pending", 5, "o/r")
    assert orch._current["issue"] == 1
    assert [(await orch.task_queue.get()).issue_number for _ in range(2)] == [5, 4]


@pytest.mark.asyncio
async def test_development_waits_for_other_pr_of_same_repo_without_blocking_the_line():
    """같은 저장소의 다른 PR을 감시하는 동안 그 개발만 미루고, 다른 저장소의 작업과 착수는 먼저 한다"""
    orch = Orchestrator()
    loop = asyncio.get_running_loop()
    watching = loop.create_future()
    orch._deliveries = {"o/r#3": watching, "x/y#1": loop.create_future()}
    blocked, other_repo, kickoff = _task(5, NORMAL), _task(6, NORMAL, repo="z"), _task(7, NORMAL, Stage.KICKOFF)
    assert orch._ready(blocked) is False
    assert orch._ready(other_repo) is True and orch._ready(kickoff) is True
    # 자기 이슈의 PR 감시는 기다리지 않는다
    assert orch._ready(_task(3, NORMAL)) is True
    watching.set_result(None)
    assert orch._ready(blocked) is True


@pytest.mark.asyncio
async def test_development_stops_waiting_after_the_limit(monkeypatch):
    """앞 PR 감시가 끝없이 늘어져도 정한 시간 뒤에는 기다리지 않는다"""
    orch = Orchestrator()
    orch._deliveries = {"o/r#3": asyncio.get_running_loop().create_future()}
    task = _task(5, NORMAL)
    assert orch._ready(task) is False
    orch._blocked_since[task.key()] -= orch.OPEN_PULL_WAIT_SECONDS + 1
    assert orch._ready(task) is True


@pytest.mark.asyncio
@pytest.mark.parametrize("old, new", [("planning", Stage.KICKOFF), ("deploy", Stage.QA)])
async def test_legacy_stage_labels_move_to_current_stages(old, new):
    """없앤 단계 라벨이 남은 이슈는 지금 단계로 옮겨 이어 간다 (옛 기획 및 디자인 → 착수, 옛 배포 → QA)"""
    orch = Orchestrator()
    with patch.object(orch.github, "get_issue", return_value={"labels": [f"stage/{old}"]}), \
         patch.object(orch.github, "replace_label_group") as relabel, \
         patch.object(orch, "_broadcast_stage", new=AsyncMock()):
        await orch.process_stage(old, 6, "o/r")
    relabel.assert_called_once_with("o/r", 6, "stage/", f"stage/{new.value}")
    assert (await orch.task_queue.get()).stage == new


@pytest.mark.asyncio
async def test_pr_fix_waits_while_other_high_priority_issue_develops(monkeypatch):
    """중요도 높은 이슈가 개발되는 동안 다른 이슈의 PR 수정(모델 사용)은 미룬다"""
    orch = Orchestrator()
    orch._current = {"repo": "o/r", "issue": 1, "stage": "development", "priority": HIGH, "started_at": 0}
    orch.github = Mock(get_issue=Mock(return_value={"state": "open", "labels": ["stage/qa"]}))
    fixer = AsyncMock(return_value=True)
    real_sleep = asyncio.sleep
    calls = []

    async def fake_sleep(seconds):
        calls.append(seconds)
        orch._current = None  # 높음 개발이 끝났다
        await real_sleep(0)

    monkeypatch.setattr("orchestrator.asyncio.sleep", fake_sleep)
    assert await orch.tracked_fixer("o/r", 9, fixer)() is True
    assert calls and fixer.await_count == 1
    # 높음 개발 중이어도 자기 이슈의 수정은 미루지 않는다
    assert orch.high_priority_developing("o/r", 1) is False
