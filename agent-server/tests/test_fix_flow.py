"""v2.0.0 흐름 점검에서 찾은 문제 (2026-12-23): 보류, 카드 이동, 작업 폴더 겹침, 병합 판단, 재시작 순서, 착수 문답, 소요 시간, 이슈 목록.
메모리 속 가짜 GitHub에 실제 오케스트레이터·라우터·순찰을 붙여 한 흐름으로 본다"""
import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest

import agent_runner
import durations
import kickoff
import onboarding
import project_flow
from agents.kickoff_agent import KickoffAgent
from approval import get_approval_queue
from delivery import DeliveryResult
from orchestrator import Orchestrator, Stage, Task, fix_rounds_so_far
from task_types import (ANSWER_HEADER, DEPLOYED_HEADER, DEV_STARTED, HOLD_LABEL, HOLD_NOTE, KICKOFF_DONE, KICKOFF_STARTED,
                        MERGED_HEADER, QUESTION_HEADER, STOPPED_LABEL)

R = "o/flow"
QUESTIONS = [{"question": "목록을 어떻게 나눌까요?", "options": ["페이지 번호", "더 보기 버튼"], "recommended": 0}]
ASKING = json.dumps(QUESTIONS, ensure_ascii=False)


class FakeGitHub:
    """이슈·코멘트·PR만 흉내 낸다. 코멘트와 PR의 시각은 부를 때마다 1초씩 흐른다"""

    def __init__(self):
        self.issues, self.comments, self.pulls, self.fail = {}, {}, [], {}
        self.at = datetime(2026, 12, 23, tzinfo=timezone.utc)

    def _now(self):
        self.at += timedelta(seconds=1)
        return self.at.isoformat()

    def _check(self, name):
        if self.fail.get(name):
            raise RuntimeError("GitHub 502")

    def add(self, *labels, title="서버 연동", body="본문", state="open"):
        n = len(self.issues) + 1
        self.issues[n] = {"number": n, "title": title, "body": body, "labels": list(labels), "state": state,
                          "created_at": self._now(), "closed_at": None}
        self.comments[n] = []
        return n

    def create_issue(self, _r, title, body, labels=None):
        return dict(self.issues[self.add(*(labels or []), title=title, body=body)])

    def get_issue(self, _r, n):
        return {**self.issues[n], "labels": list(self.issues[n]["labels"])}

    def get_issues(self, _r, state="open", labels=None, limit=None):
        self._check("get_issues")
        found = [self.get_issue(_r, n) for n in self.issues if state in ("all", self.issues[n]["state"])]
        # GitHub 기본 순서는 최신 이슈부터다
        return [i for i in reversed(found) if set(labels or []) <= set(i["labels"])]

    def get_comments(self, _r, n):
        return [dict(c) for c in self.comments.get(n, [])]

    def add_comment(self, _r, n, body):
        self._check("add_comment")
        self.comments.setdefault(n, []).append({"body": body, "created_at": self._now()})
        return True

    def replace_label_group(self, _r, n, prefix, label):
        self.issues[n]["labels"] = [x for x in self.issues[n]["labels"] if not x.startswith(prefix)] + [label]
        return list(self.issues[n]["labels"])

    def add_label(self, _r, n, label):
        self.issues[n]["labels"].append(label)

    def remove_label(self, _r, n, label):
        self.issues[n]["labels"] = [x for x in self.issues[n]["labels"] if x != label]

    def set_issue_state(self, _r, n, state):
        self.issues[n].update(state=state, closed_at=self._now() if state == "closed" else None)

    def pull(self, n, state="open", merged=False):
        pr = {"number": 100 + len(self.pulls), "branch": f"agent/issue-{n}-x", "url": "u", "state": state, "merged": merged,
              "created_at": self._now(), "merge_sha": "abc" if merged else "", "issue": n}
        self.pulls.append(pr)
        return pr

    def open_agent_pull(self, _r, n):
        return next((p for p in self.pulls if p["issue"] == n and p["state"] == "open"), None)

    def last_agent_pull(self, _r, n):
        return next((p for p in reversed(self.pulls) if p["issue"] == n), None)

    def get_agents_md(self, _r):
        return "# 규칙"

    def read_file(self, _r, _p):
        return ""

    def release_from_changelog(self, _r):
        return ""

    def remaining_requests(self):
        return 5000

    def heads(self, n):
        return [c["body"].split("\n")[0] for c in self.comments[n]]

    def has(self, n, start):
        return any(h.startswith(start) for h in self.heads(n))


@pytest.fixture
def flow(monkeypatch):
    """가짜 GitHub를 붙인 오케스트레이터 (라우터가 쓰는 전역 오케스트레이터 자리에도 끼운다)"""
    from routers import issues, kickoff as kickoff_router
    import common
    orch = Orchestrator()
    orch.github = FakeGitHub()
    orch.llm = Mock(chat=AsyncMock(return_value="NONE"), think_cut=False)
    for module in (issues, kickoff_router, common):
        monkeypatch.setattr(module, "orchestrator", orch)
    monkeypatch.setattr(issues, "_recent_moves", {})
    monkeypatch.setattr("health.check_llm_connection", lambda *a: {"status": "healthy"})
    monkeypatch.setattr("mac_notify.notify", Mock())
    # 승인 DB는 테스트가 함께 써서 앞 테스트의 요청을 지운다
    with get_approval_queue()._get_connection() as conn:
        conn.execute("DELETE FROM approval_queue")
    return orch


@pytest.fixture
def api():
    import auth
    from main import app
    app.dependency_overrides[auth.verify_api_key] = lambda: "t"
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    app.dependency_overrides.clear()


async def _move(api, n, stage):
    return await api.post("/api/update-stage", json={"issue_id": n, "stage": stage, "repo": R})


def _task(n, stage=Stage.DEVELOPMENT):
    owner, name = R.split("/")
    return Task(stage=stage, issue_number=n, repo_owner=owner, repo_name=name)


def _developer(flow, result=None, during=None):
    """개발 에이전트를 흉내 낸다. during(번호)은 개발이 도는 동안 일어나는 일"""
    async def execute(task):
        n = task["issue_number"]
        if during:
            await during(n)
        if isinstance(result, Exception):
            raise result
        if result is not None:
            return result
        pr = flow.github.open_agent_pull(R, n) or flow.github.pull(n)
        return {"status": "success", "data": {"pr_number": pr["number"], "branch": pr["branch"]}}
    return Mock(execute=AsyncMock(side_effect=execute))


async def _drain(flow, limit=20):
    """줄 선 작업을 워커 대신 차례로 끝까지 돌린다"""
    for _ in range(limit):
        await asyncio.sleep(0.01)
        if not flow.task_queue.qsize():
            return
        task = await asyncio.wait_for(flow.task_queue.get(flow._ready), 5)
        try:
            await flow._execute_task(task)
        finally:
            flow._queued_tasks.discard(task.key())


# --- 보류 ---
async def test_줄_서_있는_이슈를_보류하면_시작하지_않는다(flow, api):
    n = flow.github.add("stage/pending")
    await flow.process_stage("pending", n, R)
    assert (await _move(api, n, "pending")).status_code == 200
    assert flow.task_queue.qsize() == 0 and not flow._queued_tasks and not flow._issue_seq
    assert HOLD_LABEL in flow.github.issues[n]["labels"] and flow.github.has(n, HOLD_NOTE)
    # 어떤 경로로 다시 줄을 서도(순찰, 다음 차례 시작) 보류를 지킨다
    await flow.process_stage("pending", n, R)
    await _drain(flow)
    assert "stage/pending" in flow.github.issues[n]["labels"]
    assert await flow.recover([R]) == []


async def test_보류를_풀면_라벨을_떼고_다시_시작한다(flow, api):
    n = flow.github.add("stage/pending")
    await _move(api, n, "pending")
    await _move(api, n, "kickoff")
    assert HOLD_LABEL not in flow.github.issues[n]["labels"]
    with patch.object(flow, "_start_delivery"), patch("agents.development.DevelopmentAgent", return_value=_developer(flow)):
        await _drain(flow)
    assert "stage/qa" in flow.github.issues[n]["labels"]


async def test_보류한_뒤_다른_코멘트가_달려도_라벨_없는_옛_보류를_지킨다(flow):
    n = flow.github.add("stage/pending")
    flow.github.add_comment(R, n, "⏸️ **보류**: 옛 문구로 남긴 보류예요.")
    flow.github.add_comment(R, n, "메모: 다음 주에")
    assert await flow.recover([R]) == []
    # 그 뒤 서버가 시작한 적이 있으면 보류가 아니다
    flow.github.add_comment(R, n, f"{KICKOFF_STARTED}: 시작")
    assert await flow.recover([R]) == [f"{R}#{n}:pending"]


async def test_개발_중에_보류하면_PR은_두고_감시하지_않는다(flow, api):
    n = flow.github.add("stage/development")
    flow.github.add_comment(R, n, KICKOFF_STARTED)

    async def hold(_n):
        await _move(api, n, "pending")
    with patch.object(flow, "_start_delivery") as watch, patch.object(flow, "get_agent", return_value=_developer(flow, during=hold)):
        await flow._execute_task(_task(n))
        watch.assert_not_called()
        assert "stage/pending" in flow.github.issues[n]["labels"] and "PR #100" in flow.github.comments[n][-1]["body"]
        # 보류를 풀면 그 PR을 이어 간다
        await _move(api, n, "qa")
        await _drain(flow)
    assert watch.call_args.args[2]["pr_number"] == 100


async def test_개발_중에_보류했는데_실패하면_다시_시작하지도_실패를_남기지도_않는다(flow, api):
    n = flow.github.add("stage/development")
    flow.github.add_comment(R, n, KICKOFF_STARTED)

    async def hold(_n):
        await _move(api, n, "pending")
    agent = _developer(flow, {"status": "error", "message": "실패"}, hold)
    with patch.object(flow, "get_agent", return_value=agent):
        await flow._execute_task(_task(n))
        await _drain(flow)
    assert agent.execute.await_count == 1 and not flow.github.has(n, "## ⚠️")


async def test_대기에서_멈춘_이슈의_다시_진행은_보류가_아니라_실행이다(flow, api):
    n = flow.github.add("stage/pending", STOPPED_LABEL, body=project_flow.PLAN_MARKER)
    with patch.object(flow, "start_project_advance") as advance:
        await _move(api, n, "pending")
        await _drain(flow)
    advance.assert_called_once_with(R, n)
    assert HOLD_LABEL not in flow.github.issues[n]["labels"] and STOPPED_LABEL not in flow.github.issues[n]["labels"]


@pytest.mark.parametrize("stage", ["kickoff", "development", "qa"])
async def test_계획_이슈는_어느_칸으로_옮겨도_프로젝트_준비를_이어_간다(flow, api, stage):
    n = flow.github.add("stage/pending", body=project_flow.PLAN_MARKER)
    with patch.object(flow, "start_project_advance") as advance, patch.object(flow, "get_agent") as agent:
        await _move(api, n, stage)
        await _drain(flow)
    advance.assert_called_once_with(R, n)
    agent.assert_not_called()
    assert "stage/pending" in flow.github.issues[n]["labels"]


# --- 착수 중 이동 ---
@pytest.mark.parametrize("reply", ["NONE", ASKING])
@pytest.mark.parametrize("stage", ["closed", "pending", "development"])
async def test_착수_모델이_도는_사이_카드를_옮기면_결과를_반영하지_않는다(flow, api, reply, stage):
    n = flow.github.add("stage/kickoff")

    async def chat(*_a, **_k):
        await _move(api, n, stage)
        return reply
    flow.llm.chat = AsyncMock(side_effect=chat)
    await flow._execute_task(_task(n, Stage.KICKOFF))
    assert f"stage/{stage}" in flow.github.issues[n]["labels"]
    assert not flow.github.has(n, QUESTION_HEADER) and not flow.github.has(n, KICKOFF_DONE)
    assert get_approval_queue().get_approval_status(n, "kickoff", R) is None


# --- 작업 폴더 잠금 ---
async def test_개발과_PR_수정과_봇_PR_수정이_같은_폴더에서_겹치지_않는다(flow):
    a, b = flow.github.add("stage/qa"), flow.github.add("stage/development")
    flow.github.add_comment(R, b, KICKOFF_STARTED)
    running, most = [], []

    async def work(*_a):
        running.append(1)
        most.append(len(running))
        await asyncio.sleep(0.02)
        running.pop()
        return "nochange"
    with patch.object(flow, "get_agent", return_value=_developer(flow, during=work)), patch.object(flow, "_start_delivery"):
        jobs = [flow._execute_task(_task(b)), flow.tracked_fixer(R, a, work)(), flow.tracked_fixer(R, 900, work, card=False)()]
        # 교착이면 시간 초과로 실패한다
        results = await asyncio.wait_for(asyncio.gather(*jobs), 5)
    # 수정 함수의 값은 그대로 넘긴다
    assert most == [1, 1, 1] and results[1:] == ["nochange", "nochange"]
    assert not flow.workspace_lock(R).locked() and not flow._fixing


async def test_작업_폴더를_쓰는_동안_같은_저장소의_개발은_미루고_다른_저장소는_한다(flow):
    async with flow.workspace_lock(R):
        assert flow._ready(_task(1)) is False
        flow._blocked_since[_task(1).key()] = time.time() - 99999
        assert flow._ready(_task(1)) is False
        assert flow._ready(Task(Stage.DEVELOPMENT, 1, "o", "other")) is True
        assert flow._ready(_task(1, Stage.KICKOFF)) is True
    assert flow._ready(_task(1)) is True


async def test_폴더를_기다리는_사이_보류하거나_취소된_수정은_시작하지_않는다(flow):
    n = flow.github.add("stage/qa")
    fixer = AsyncMock(return_value=True)
    async with flow.workspace_lock(R):
        moved = asyncio.create_task(flow.tracked_fixer(R, n, fixer)())
        cancelled = asyncio.create_task(flow.tracked_fixer(R, n, fixer)())
        await asyncio.sleep(0.01)
        cancelled.cancel()
        flow.github.replace_label_group(R, n, "stage/", "stage/pending")
    assert await asyncio.wait_for(moved, 5) is False
    with pytest.raises(asyncio.CancelledError):
        await cancelled
    await asyncio.sleep(0.01)
    fixer.assert_not_awaited()
    assert not flow.workspace_lock(R).locked()


async def test_디자인_QA_캡처는_개발이_끝나기를_기다린다(flow, monkeypatch):
    import design_ref
    n = flow.github.add("stage/qa")
    raw = json.dumps({"target": "responsive", "desktop": {"background": "rgb(0, 0, 0)"}})
    capture = Mock(return_value=None)
    monkeypatch.setattr(design_ref, "capture_app", capture)
    monkeypatch.setattr(design_ref, "passed_before", lambda *_a: None)
    flow.github.branch_head_sha = lambda *_a: "s"
    with patch.object(flow.github, "read_file", return_value=raw), patch.object(flow, "get_agent", return_value=Mock()):
        check = flow._design_checker(R, n, "메인 화면", "b", AsyncMock())
        async with flow.workspace_lock(R):
            job = asyncio.create_task(check())
            await asyncio.sleep(0.05)
            capture.assert_not_called()
        assert await asyncio.wait_for(job, 5) is None
    capture.assert_called_once()


async def test_개발하는_동안_온_취소를_기억하고_실패_코멘트를_남기지_않는다(flow):
    n = flow.github.add("stage/development")
    flow.github.add_comment(R, n, KICKOFF_STARTED)

    async def cancel(_n):
        assert agent_runner.cancel(f"{R}#{n}")
    with patch.object(flow, "get_agent", return_value=_developer(flow, RuntimeError("취소"), cancel)):
        with pytest.raises(RuntimeError):
            await flow._execute_task(_task(n))
    assert not flow.github.has(n, "## ⚠️") and not agent_runner.is_cancelled(f"{R}#{n}")


async def test_실패_코멘트에서_토큰을_가린다(flow):
    n = flow.github.add("stage/development")
    flow.github.add_comment(R, n, KICKOFF_STARTED)
    result = {"status": "error", "message": "fatal: https://x:ghp_abcdefgh1234@github.com/o/r"}
    with patch.object(flow, "get_agent", return_value=_developer(flow, result)):
        await flow._execute_task(_task(n))
    assert "ghp_" not in flow.github.comments[n][-1]["body"] and "개발 단계를" in flow.github.comments[n][-1]["body"]


# --- 순찰 ---
async def test_순찰은_PR_감시를_먼저_붙이고_나머지를_번호순으로_줄_세운다(flow):
    qa, second, high = flow.github.add("stage/qa"), flow.github.add("stage/development"), flow.github.add("stage/pending", "priority/높음")
    third = flow.github.add("stage/pending")
    flow.github.pull(qa)
    gate = asyncio.Event()

    async def watch(*_a):
        await gate.wait()
    with patch.object(flow, "_deliver", new=watch):
        restarted = await flow.recover([R])
        await asyncio.sleep(0)
        assert restarted == [f"{R}#{qa}:delivery", f"{R}#{high}:pending", f"{R}#{second}:development", f"{R}#{third}:pending"]
        # 앞 PR을 감시하는 동안 뒤 이슈의 개발은 시작하지 않는다
        assert flow._ready(_task(second)) is False
        gate.set()
        await asyncio.sleep(0.01)


async def test_순찰은_이슈_하나를_읽지_못해도_나머지를_이어_간다(flow):
    flow.github.add("stage/qa")
    good = flow.github.add("stage/kickoff")
    with patch.object(flow.github, "open_agent_pull", side_effect=RuntimeError("502")):
        assert await flow.recover([R]) == [f"{R}#{good}:kickoff"]


async def test_종료_라벨인데_열려_있는_이슈를_닫고_다음_차례를_시작한다(flow):
    first = flow.github.add("stage/closed", body="<!-- plan-item: parent=9 order=1 -->")
    second = flow.github.add("stage/pending", body="<!-- plan-item: parent=9 order=2 -->")
    flow.github.add_comment(R, first, MERGED_HEADER)
    assert f"{R}#{first}:closed" in await flow.recover([R])
    assert flow.github.issues[first]["state"] == "closed" and flow.github.heads(first) == [MERGED_HEADER]
    assert f"{R}:pending:{second}" in flow._queued_tasks


async def test_답을_기다리는_이슈에는_멈춤을_붙이지_않는다(flow, monkeypatch):
    n = flow.github.add("stage/kickoff")
    get_approval_queue().request_approval(n, "kickoff", R)
    monkeypatch.setattr("recovery.asyncio.sleep", AsyncMock())
    await flow._warn_give_up(R, n, "kickoff")
    assert STOPPED_LABEL not in flow.github.issues[n]["labels"] and not flow.github.comments[n]
    get_approval_queue().cancel_approval(n, "kickoff", R)
    await flow._warn_give_up(R, n, "kickoff")
    assert STOPPED_LABEL in flow.github.issues[n]["labels"] and "착수 단계를" in flow.github.comments[n][0]["body"]


# --- 병합 판단 ---
async def _finish(flow):
    for job in list(flow._deliveries.values()):
        await job


@pytest.mark.parametrize("llm", ["healthy", "unhealthy"])
async def test_사람이_직접_병합했으면_LLM이_꺼져_있어도_종료한다(flow, monkeypatch, llm):
    monkeypatch.setattr("health.check_llm_connection", lambda *a: {"status": llm})
    n = flow.github.add("stage/qa")
    flow.github.add_comment(R, n, DEV_STARTED)
    flow.github.pull(n, "closed", merged=True)
    assert await flow.recover([R]) == [f"{R}#{n}:after-merge"]
    await _finish(flow)
    assert flow.github.issues[n]["state"] == "closed" and flow.github.has(n, DEPLOYED_HEADER)
    # 서버가 QA를 통과시켜 병합한 것처럼 적지 않는다
    last = flow.github.comments[n][-1]["body"]
    assert last.startswith(MERGED_HEADER) and "PR이 병합되어 있어" in last and "QA를 통과해" not in last


async def test_재작업_PR이_병합_없이_닫혔으면_지난_배포_코멘트로_종료하지_않는다(flow):
    n = flow.github.add("stage/qa")
    flow.github.add_comment(R, n, DEV_STARTED)
    flow.github.pull(n, "closed", merged=True)
    for body in (DEPLOYED_HEADER, MERGED_HEADER, DEV_STARTED):
        flow.github.add_comment(R, n, body)
    # 새 개발을 시작한 뒤 PR을 올리기 전에 끊긴 경우도 지난 병합으로 보지 않는다
    assert await flow._resume_after_merge(R, n) is False
    flow.github.pull(n, "closed")
    await flow._execute_task(_task(n, Stage.QA))
    assert "stage/development" in flow.github.issues[n]["labels"] and flow.github.issues[n]["state"] == "open"


async def test_종료한_이슈를_개발로_다시_옮긴_뒤_끊기면_종료하지_않고_개발한다(flow, api):
    n = flow.github.add("stage/closed", state="closed")
    flow.github.pull(n, "closed", merged=True)
    flow.github.add_comment(R, n, DEPLOYED_HEADER)
    await _move(api, n, "development")
    await asyncio.sleep(0.01)
    flow.drop_queued(R, n)
    assert await flow.recover([R]) == [f"{R}#{n}:development"]


async def test_옛_자동_QA가_실패한_이슈는_개발로_보내고_확인_중이던_이슈는_종료한다(flow):
    failed, checking = flow.github.add("stage/qa"), flow.github.add("stage/qa")
    for n in (failed, checking):
        flow.github.pull(n, "closed", merged=True)
        flow.github.add_comment(R, n, DEPLOYED_HEADER)
        flow.github.add_comment(R, n, "🔎 **자동 QA**: 병합된 기본 브랜치의 CI를 확인하고 있어요.")
    flow.github.add_comment(R, failed, "## 🔧 자동 QA: 병합 뒤 기본 브랜치 CI가 실패했어요\n\nlint")
    await flow._execute_task(_task(failed, Stage.QA))
    await flow._execute_task(_task(checking, Stage.QA))
    await _finish(flow)
    assert "stage/development" in flow.github.issues[failed]["labels"]
    assert flow.github.issues[checking]["state"] == "closed" and "QA를 통과해" in flow.github.comments[checking][-1]["body"]


@pytest.mark.parametrize("external, note", [(False, "QA를 통과해 PR을 병합했어요"), (True, "PR이 병합되어 있어 종료했어요")])
async def test_감시하던_PR의_종료_코멘트는_누가_병합했는지에_맞춘다(flow, external, note):
    n = flow.github.add("stage/qa")
    result = DeliveryResult(True, "병합")
    result.external = external
    flow._chain_counts[f"{R}#{n}:development"] = 2
    with patch("delivery.DeliveryPipeline.run", new=AsyncMock(return_value=result)):
        await flow._deliver(_task(n), R, {"pr_number": 100, "branch": "b"})
    assert note in flow.github.comments[n][-1]["body"]
    # 자동 종료에서도 기록을 정리한다
    assert not flow._chain_counts


@pytest.mark.parametrize("stage", ["pending", "kickoff"])
async def test_감시가_실패로_끝났을_때_카드가_다른_칸이면_멈춤을_붙이지_않는다(flow, stage):
    n = flow.github.add("stage/qa")

    async def run(*_a, **_k):
        flow.github.replace_label_group(R, n, "stage/", f"stage/{stage}")
        return DeliveryResult(False, "수정본을 푸시하지 못했어요")
    with patch("delivery.DeliveryPipeline.run", new=run):
        await flow._deliver(_task(n), R, {"pr_number": 100, "branch": "b"})
    assert STOPPED_LABEL not in flow.github.issues[n]["labels"] and not flow.github.has(n, "## ⚠️")


async def test_안내_코멘트를_남기지_못해도_PR_감시는_이어_간다(flow):
    n = flow.github.add("stage/qa")
    flow.github.fail["add_comment"] = True
    with patch("delivery.DeliveryPipeline.run", new=AsyncMock(return_value=DeliveryResult(False, "", aborted=True))) as run:
        await flow._deliver(_task(n), R, {"pr_number": 100, "branch": "b"})
    run.assert_awaited_once()


async def test_병합_뒤_재점검을_기다리는_사이_옮긴_점검_이슈는_닫지도_멈추지도_않는다(flow):
    body = "<!-- inspection: CI 실패 -->"
    n = flow.github.add("stage/qa", body=body)

    async def moved(*_a, **_k):
        flow.github.replace_label_group(R, n, "stage/", "stage/pending")
        return False
    with patch("inspection_fix.still_present", new=moved):
        await flow._finish_after_merge(R, n, body, "abc")
    assert flow.github.issues[n]["state"] == "open" and not flow.github.comments[n]


# --- 온보딩 ---
async def test_기록할_문답이_없으면_PR_없이_닫고_다음_문서로_넘어간다(flow):
    n = flow.github.add("stage/development", body=onboarding.issue_spec(1, 7)["body"])
    flow.github.add_comment(R, n, KICKOFF_STARTED)
    agent = _developer(flow, {"status": "success", "message": "", "data": {"close_onboarding": True}})
    with patch.object(flow, "get_agent", return_value=agent), patch.object(flow, "create_onboarding_issue", new=AsyncMock()) as nxt:
        await flow._execute_task(_task(n))
    assert flow.github.issues[n]["state"] == "closed" and flow.github.has(n, "## ✅ 기록할 문답이 없어")
    nxt.assert_awaited_once_with(R, 2, 7)


@pytest.mark.parametrize("stage, starts", [("stage/pending", True), ("stage/development", False), ("stage/closed", False)])
async def test_온보딩이_끝나도_이미_시작한_첫_이슈를_대기로_되돌리지_않는다(flow, stage, starts):
    parent = flow.github.add(stage)
    await flow.finish_onboarding_step(R, onboarding.issue_spec(3, parent)["body"])
    assert bool(flow.task_queue.qsize()) is starts and flow.github.has(parent, "## ▶️") is starts


async def test_준비에_실패한_첫_이슈는_멈춰_두고_다시_진행하면_착수한다(flow, api):
    from routers import issues
    n = flow.github.add()
    with patch.object(flow, "create_onboarding_issue", new=AsyncMock(side_effect=RuntimeError("권한 없음"))):
        await issues._setup_new_project(R, n, None)
    assert STOPPED_LABEL in flow.github.issues[n]["labels"] and "다시 진행" in flow.github.comments[n][0]["body"]
    assert await flow.recover([R]) == []
    await _move(api, n, "pending")
    await flow._execute_task(await asyncio.wait_for(flow.task_queue.get(), 5))
    assert "stage/kickoff" in flow.github.issues[n]["labels"]


# --- 착수 에이전트 (옛 test_planner.py의 동작 검사) ---
async def _kickoff(flow, *comments, replies=("NONE",), **issue):
    n = flow.github.add("stage/kickoff", **issue)
    for body in comments:
        flow.github.add_comment(R, n, body)
    flow.llm.chat = AsyncMock(side_effect=list(replies))
    return n, await KickoffAgent(flow.llm, flow.github).execute({"repo": R, "issue_number": n})


async def test_답을_기다리는_중이면_다시_묻지_않는다(flow):
    n, result = await _kickoff(flow, KICKOFF_STARTED, kickoff.render_question_comment(QUESTIONS))
    assert result["status"] == "waiting" and result["data"]["questions"] == QUESTIONS
    flow.llm.chat.assert_not_awaited()
    assert len(flow.github.comments[n]) == 2


async def test_질문_표식이_깨졌으면_기다리지_않고_다시_묻는다(flow):
    _, result = await _kickoff(flow, f"{QUESTION_HEADER}\n\n표식 없음", replies=[ASKING])
    assert result["status"] == "waiting" and result["data"]["questions"] == QUESTIONS


async def test_답을_받으면_다시_묻지_않고_개발로_넘긴다(flow):
    n, result = await _kickoff(flow, KICKOFF_STARTED, kickoff.render_question_comment(QUESTIONS),
                               kickoff.render_answer_comment(QUESTIONS, ["페이지 번호"]))
    assert result["status"] == "success" and "stage/development" in flow.github.issues[n]["labels"]
    flow.llm.chat.assert_not_awaited()
    # 이어 가는 것이라 시작 표시는 또 남기지 않고 마친 표시만 남긴다
    assert [h.split("**")[1] for h in flow.github.heads(n) if "**" in h] == ["착수", "착수 완료"]


@pytest.mark.parametrize("issue", [
    {"body": "<!-- inspection: main 브랜치 CI 실패 -->\n점검"},
    {"title": project_flow.DESIGN_ITEM[0]},
    {"body": onboarding.issue_spec(2)["body"]},
    {"body": "<!-- plan-item: parent=1 order=1 -->"},
])
async def test_점검_디자인_토큰_문서_ROADMAP_작업은_묻지_않는다(flow, issue):
    n, result = await _kickoff(flow, replies=[ASKING], **issue)
    assert result["status"] == "success" and "stage/development" in flow.github.issues[n]["labels"]
    flow.llm.chat.assert_not_awaited()


async def test_규칙_문답은_AGENTS_md를_보고_묻고_없으면_오류를_돌려준다(flow):
    body = onboarding.issue_spec(1)["body"]
    _, result = await _kickoff(flow, replies=[ASKING], body=body)
    assert result["status"] == "waiting" and "# 규칙" in flow.llm.chat.await_args.args[0][1]["content"]
    n, result = await _kickoff(flow, body=body)
    assert result["status"] == "success" and "stage/development" in flow.github.issues[n]["labels"]
    with patch.object(flow.github, "get_agents_md", return_value=""):
        assert (await _kickoff(flow, body=body))[1]["status"] == "error"


@pytest.mark.parametrize("target, view", [("responsive", "desktop"), ("mobile", "mobile")])
async def test_화면_작업은_화면_대상에_맞는_레퍼런스_값을_보고_묻는다(flow, target, view):
    raw = json.dumps({"target": target, view: {"background": "rgb(27, 27, 27)", "header_height": 74, "regions": [{"h": 74, "imgs": 1}]}})
    with patch.object(flow.github, "read_file", return_value=raw):
        await _kickoff(flow, title="메인 화면")
    system = flow.llm.chat.await_args.args[0][0]["content"]
    assert "디자인 레퍼런스" in system and "74px" in system


@pytest.mark.parametrize("empty", ["", "<think>생각만 하다 끊김"])
async def test_빈_응답이면_한_번_더_묻고_그래도_비면_질문_없음으로_넘기지_않는다(flow, empty):
    n, result = await _kickoff(flow, replies=[empty, ASKING])
    assert result["status"] == "waiting" and "생각은 짧게" in flow.llm.chat.await_args.args[0][1]["content"]
    n, result = await _kickoff(flow, replies=[empty, empty])
    assert result["status"] == "error" and "stage/kickoff" in flow.github.issues[n]["labels"]


# --- 답변 API ---
async def _ask(flow):
    n = flow.github.add("stage/kickoff")
    flow.github.add_comment(R, n, kickoff.render_question_comment(QUESTIONS))
    get_approval_queue().request_approval(n, "kickoff", R)
    return n


async def test_동시에_두_번_답해도_하나만_성공한다(flow, api):
    n = await _ask(flow)
    codes = await asyncio.gather(*(api.post("/api/kickoff/answer", json={"repo": R, "issue_number": n, "answers": [a]}) for a in ("가", "나")))
    assert sorted(r.status_code for r in codes) == [200, 409]
    assert sum(h == ANSWER_HEADER for h in flow.github.heads(n)) == 1


async def test_답변을_남기지_못하면_다시_답할_수_있다(flow, api):
    n = await _ask(flow)
    body = {"repo": R, "issue_number": n, "answers": ["가"]}
    flow.github.fail["add_comment"] = True
    assert (await api.post("/api/kickoff/answer", json=body)).status_code == 502
    flow.github.fail.clear()
    assert (await api.post("/api/kickoff/answer", json={**body, "answers": ["가", "나"]})).status_code == 400
    assert (await api.post("/api/kickoff/answer", json=body)).status_code == 200


async def test_늦게_보이는_질문을_빈_목록으로_기억하지_않는다(flow, api):
    n = flow.github.add("stage/kickoff")
    get_approval_queue().request_approval(n, "kickoff", R)
    assert (await api.get("/api/kickoff/questions")).json()["questions"] == []
    flow.github.add_comment(R, n, kickoff.render_question_comment(QUESTIONS))
    assert len((await api.get("/api/kickoff/questions")).json()["questions"]) == 1


# --- 대표 결정 기록 ---
def test_대표_결정은_결정_절_안에_서식에_맞게_넣는다(tmp_path):
    path = tmp_path / "AGENTS.md"
    path.write_text("# 규칙\n")
    kickoff.record_decisions(tmp_path, 1, "하나", "1. 색?\n   - 답: 파랑")
    path.write_text(path.read_text() + "\n## 문답 기록\n\n기록\n")
    kickoff.record_decisions(tmp_path, 2, "둘", "1. 수?\n   - 답: 2")
    text = path.read_text()
    assert text.index("### #2 둘") < text.index("## 문답 기록") and text.endswith("## 문답 기록\n\n기록\n")
    # 제목 앞뒤가 비어 있지 않으면 저장소의 prettier --check가 실패한다
    assert f"{kickoff.DECISIONS_HEADER}\n\n" in text and "\n\n### #2 둘\n\n1. 수?" in text
    assert "답: 여러 줄" in kickoff.render_answer_comment(QUESTIONS, ["여러\n줄"])


# --- 소요 시간과 수정 횟수 ---
def _line(*marks):
    comments = [{"created_at": f"2026-12-23T{m // 60:02}:{m % 60:02}:00+00:00", "body": b} for m, b in marks]
    stages = durations.timeline("2026-12-23T00:00:00+00:00", "2026-12-23T03:00:00+00:00", comments)["stages"]
    return {k: v // 60 for k, v in stages.items() if v}


OPENED, RESUMED = "🔎 **PR 감시**: PR #5을 올렸어요. CI를", "🔎 **PR 감시**: PR #5 감시를 이어서 하고 있어요"


@pytest.mark.parametrize("marks, expected", [
    # 착수를 마친 뒤 앞 작업을 기다린 시간은 대기
    ([(0, KICKOFF_STARTED), (2, KICKOFF_DONE), (60, DEV_STARTED), (90, OPENED)], {"kickoff": 2, "pending": 58, "development": 30, "qa": 90}),
    # 문서 이슈는 개발 시작 표식이 없다
    ([(0, KICKOFF_STARTED), (2, KICKOFF_DONE), (60, OPENED)], {"kickoff": 2, "development": 58, "qa": 120}),
    # 착수로 옮겨도 열린 PR을 이어 가면 QA, PR을 올린 직후 서버가 꺼진 경우도 같다
    ([(0, DEV_STARTED), (30, OPENED), (60, KICKOFF_STARTED), (61, RESUMED)], {"development": 30, "qa": 149, "kickoff": 1}),
    ([(0, DEV_STARTED), (30, RESUMED)], {"development": 30, "qa": 150}),
    # 보류한 시간은 대기
    ([(0, DEV_STARTED), (10, HOLD_NOTE), (120, DEV_STARTED)], {"development": 70, "pending": 110}),
    # 아직 기다리는 중
    ([(0, KICKOFF_STARTED), (2, KICKOFF_DONE)], {"kickoff": 2, "pending": 178}),
])
def test_소요_시간을_단계에_맞게_센다(marks, expected):
    assert _line(*marks) == expected


def test_수정_횟수는_디자인_수정을_빼고_이어_감시한_PR도_센다():
    fixes = [{"body": "🔎 **PR 감시**: 수정 2회차: CI 실패 1건"}, {"body": "🔎 **PR 감시**: 디자인 QA 80점: 고치고 있어요(디자인 수정 3회차)."}]
    assert fix_rounds_so_far([{"body": OPENED}, *fixes], 5) == 2
    assert fix_rounds_so_far([{"body": RESUMED}, *fixes], 5) == 2
    # 감시를 이어 해도 앞서 센 횟수는 남는다
    assert fix_rounds_so_far([{"body": OPENED}, *fixes, {"body": RESUMED}], 5) == 2


async def test_연쇄_멈춤_안내는_한국어_단계_이름을_쓴다(flow):
    n = flow.github.add("stage/development")
    for _ in range(4):
        await flow.process_stage("development", n, R, chained=True)
        flow._queued_tasks.clear()
    assert flow.github.comments[n][-1]["body"].startswith("⚠️ 개발 단계가")


# --- 이슈 목록 ---
@pytest.fixture
def listing(monkeypatch):
    from routers import issues
    monkeypatch.setattr(issues.common, "all_repos", lambda: [R])
    monkeypatch.setattr(issues, "ISSUES_CACHE_SECONDS", 60)
    monkeypatch.setattr(issues, "_last_issues", {}, raising=False)
    issues._issues_cache.update(at=0.0, body=None)
    yield issues
    issues._issues_cache.update(at=0.0, body=None)


async def _stages(api):
    return [i["stage"] for i in (await api.get("/api/issues")).json()["issues"]]


async def test_서버가_다시_옮긴_칸을_대표가_옮긴_칸으로_가리지_않는다(flow, api, listing):
    n = flow.github.add("stage/pending")
    await _move(api, n, "development")
    # 착수를 거치지 않아 서버가 착수로 돌린다
    await flow._execute_task(await asyncio.wait_for(flow.task_queue.get(), 5))
    assert await _stages(api) == ["kickoff"]


async def test_착수에서_개발로_넘어간_것을_알린다(flow):
    n = flow.github.add("stage/kickoff")
    with patch("websocket.manager.broadcast", new=AsyncMock()) as sent:
        await flow._execute_task(_task(n, Stage.KICKOFF))
    assert {"type": "issue_updated", "issue_id": n, "repo": R, "new_stage": "development"} in [c.args[0] for c in sent.await_args_list]


async def test_읽는_사이_바뀐_목록은_저장하지_않는다(flow, api, listing):
    n = flow.github.add("stage/pending")
    real = listing._load_issue_list

    async def slow():
        body = await real()
        flow.github.replace_label_group(R, n, "stage/", "stage/qa")
        listing._on_broadcast({"type": "agent_finished"})
        return body
    with patch.object(listing, "_load_issue_list", slow):
        await _stages(api)
    assert await _stages(api) == ["qa"]


async def test_못_읽은_저장소는_알리고_앞서_읽은_목록을_남긴다(flow, api, listing):
    flow.github.add("stage/qa")
    assert (await api.get("/api/issues")).json()["failed_repos"] == []
    listing._on_broadcast({"type": "agent_finished"})
    flow.github.fail["get_issues"] = True
    body = (await api.get("/api/issues")).json()
    assert body["failed_repos"] == [R] and [i["stage"] for i in body["issues"]] == ["qa"]
    # 실패한 결과는 저장하지 않아 다음에 바로 다시 읽는다
    flow.github.fail.clear()
    assert (await api.get("/api/issues")).json()["failed_repos"] == []


async def test_단계를_옮기면_줄을_세운_뒤_알린다(flow, api):
    n = flow.github.add("stage/pending")
    seen = []

    async def sent(message):
        # 화면은 알림을 받은 다음 현황을 읽으므로 한 차례 양보한 뒤의 줄을 본다
        await asyncio.sleep(0)
        seen.append((message["type"], flow.status()["queued"]))
    with patch("websocket.manager.broadcast", new=sent):
        await _move(api, n, "kickoff")
    assert ("issue_updated", [f"{R}#{n}"]) in seen
