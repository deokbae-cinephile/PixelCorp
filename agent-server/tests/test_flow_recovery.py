"""계획 흐름 복구 (2026-12-22): 손으로 종료한 단계, 화면 작업 분류, 다음 단계 복구, 1단계 넘친 작업, 취소된 PR 수정, PR 감시 일시 오류"""
import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest

from task_types import MERGED_HEADER
import project_flow as pf
from delivery import DeliveryPipeline
from orchestrator import Orchestrator, Stage, Task

ROADMAP = """# ROADMAP
## 1단계: 프로토타입
- [ ] 화면 A
## 2단계: MVP
- [ ] 백엔드 기반: DB 스키마와 API
"""


def _item(number, order, state="closed", closed_at="2026-12-22T00:00:00"):
    return {"number": number, "body": f"<!-- plan-item: parent=1 order={order} -->", "state": state, "closed_at": closed_at}


# --- 1. 손으로 종료하면 같은 단계의 다음 차례만 시작하고, 다음 단계는 만들지 않는다 ---
@pytest.mark.asyncio
async def test_손으로_마지막_작업을_종료하면_다음_단계를_만들지_않는다():
    orch = Orchestrator()
    gh = Mock()
    gh.get_issues.return_value = []
    gh.get_comments.return_value = [{"body": pf.PLAN_DONE}]
    gh.read_file.return_value = ROADMAP
    with patch.object(orch, "github", gh), patch.object(orch, "start_stage", new=AsyncMock()) as start, \
            patch("mac_notify.notify"):
        await orch.start_next_plan_item("o/r", _item(3, 2)["body"], merged=False)
    start.assert_not_awaited()
    gh.create_issue.assert_not_called()


@pytest.mark.asyncio
async def test_손으로_종료해도_같은_단계의_다음_차례는_시작한다():
    orch = Orchestrator()
    gh = Mock(get_issues=Mock(return_value=[_item(4, 3, state="open")]))
    with patch.object(orch, "github", gh), patch.object(orch, "process_stage", new=AsyncMock()) as process:
        await orch.start_next_plan_item("o/r", _item(3, 2)["body"], merged=False)
    process.assert_awaited_once_with("pending", 4, "o/r")


# --- 2. 디자인 토큰·데이터 접근 작업은 화면 작업이 아니다 ---
@pytest.mark.parametrize("title", [
    pf.DESIGN_ITEM[0],
    "디자인 시스템: Tailwind CSS 4 @theme 토큰",
    "데이터 접근 한 곳: 목 데이터 저장소",
    "목 데이터: 영화 목록 JSON",
    "라우트: 페이지 경로 정의",
])
def test_디자인_토큰과_데이터_접근_작업은_화면_작업이_아니다(title):
    assert pf.is_screen_task(title) is False


# --- 3. 순찰이 닫힌 계획 이슈의 멈춘 단계 전환을 복구한다 ---
def _plan():
    return {"number": 1, "body": pf.PLAN_MARKER, "state": "closed", "closed_at": "2026-12-21T00:00:00"}


@pytest.mark.asyncio
async def test_마지막_작업이_병합으로_끝났는데_다음_단계가_없으면_순찰이_시작한다():
    orch = Orchestrator()
    gh = Mock()
    gh.get_issues.return_value = [_plan(), _item(2, 1, closed_at="2026-12-22T01:00:00"), _item(3, 2, closed_at="2026-12-22T02:00:00")]
    gh.get_comments.side_effect = lambda _r, n: [{"body": MERGED_HEADER}] if n == 3 else [{"body": pf.PLAN_DONE}]
    with patch.object(orch, "github", gh), patch.object(orch, "_finish_stage", new=AsyncMock()) as finish:
        await orch.recover_stages("o/r")
    finish.assert_awaited_once_with("o/r", 1, merged=True)


@pytest.mark.asyncio
async def test_마지막_작업을_손으로_닫았거나_열린_작업이_있으면_순찰은_다음_단계를_시작하지_않는다():
    orch = Orchestrator()
    gh = Mock()
    gh.get_comments.return_value = [{"body": "## 종료"}]
    gh.get_issues.return_value = [_plan(), _item(2, 1), _item(3, 2)]
    with patch.object(orch, "github", gh), patch.object(orch, "_finish_stage", new=AsyncMock()) as finish:
        await orch.recover_stages("o/r")
        gh.get_comments.return_value = [{"body": MERGED_HEADER}]
        gh.get_issues.return_value = [_plan(), _item(2, 1), _item(3, 2, state="open")]
        await orch.recover_stages("o/r")
    finish.assert_not_awaited()


def test_순찰이_계획_단계_복구를_부른다():
    orch = Orchestrator()
    with patch.object(orch.github, "get_issues", return_value=[]), \
         patch("health.check_llm_connection", return_value={"status": "healthy"}), \
         patch.object(orch, "recover_stages", new=AsyncMock(return_value=[])) as stages:
        asyncio.run(orch.recover(["o/r"]))
    stages.assert_awaited_once_with("o/r")


# --- 4. 1단계 작업이 상한(15개)을 넘으면 넘친 작업을 미뤄 두었다가 2단계 전에 만든다 ---
# 디자인 토큰 작업(1) + 화면 작업 (상한 + 2)개 = 상한보다 3개 많다
LAST = pf.MAX_STAGE_ITEMS + 2
OVER = "## 1단계\n" + "".join(f"- [ ] 화면 작업 {i}\n" for i in range(1, LAST + 1))


@pytest.mark.asyncio
async def test_넘친_1단계_작업은_목록을_알리고_나중에_만든다():
    orch = Orchestrator()
    gh = Mock()
    gh.read_file.return_value = OVER
    gh.get_issue.return_value = {"number": 1, "body": pf.plan_body({}, "")}
    gh.create_issue.side_effect = [{"number": 100 + i} for i in range(30)]
    # 이미 만든 작업이 있는지 먼저 본다 (두 번 만들지 않게)
    gh.get_issues.return_value = []
    comments = []
    gh.add_comment.side_effect = lambda _r, _n, body: comments.append({"body": body})
    gh.get_comments.side_effect = lambda *_: comments
    with patch.object(orch, "github", gh), patch.object(orch, "process_stage", new=AsyncMock()), \
            patch.object(orch, "_close_without_qa", new=AsyncMock()) as close:
        await orch._create_plan_items("o/r", 1)
        assert gh.create_issue.call_count == pf.MAX_STAGE_ITEMS
        assert f"화면 작업 {LAST}" in comments[0]["body"] and f"화면 작업 {LAST - 2}" in comments[0]["body"]
        assert f"화면 작업 {LAST - 3}" not in comments[0]["body"]
        assert "3개" in close.await_args.args[3]
        # 만든 작업이 모두 끝나면 2단계보다 남은 1단계 작업을 먼저 만든다
        gh.get_issues.return_value = [_item(100 + i, i + 1) for i in range(pf.MAX_STAGE_ITEMS)]
        comments.insert(0, {"body": pf.PLAN_DONE})
        await orch._finish_stage("o/r", 1, merged=True)
    titles = [c.args[1] for c in gh.create_issue.call_args_list[pf.MAX_STAGE_ITEMS:]]
    assert titles == [f"화면 작업 {LAST - 2}", f"화면 작업 {LAST - 1}", f"화면 작업 {LAST}"]
    assert f"plan-item: parent=1 order={pf.MAX_STAGE_ITEMS + 1}" in gh.create_issue.call_args_list[pf.MAX_STAGE_ITEMS].args[2]
    assert any(c["body"].startswith(pf.DEFERRED_STARTED) for c in comments)


@pytest.mark.asyncio
async def test_남은_1단계_작업을_만든_뒤에는_다음_단계로_간다():
    orch = Orchestrator()
    gh = Mock()
    gh.read_file.return_value = ROADMAP
    gh.get_issues.return_value = []
    gh.get_comments.return_value = [{"body": pf.PLAN_DONE}, {"body": pf.deferred_comment([("화면 X", "화면 X")])},
                                    {"body": pf.DEFERRED_STARTED}]
    with patch.object(orch, "github", gh), patch.object(orch, "start_stage", new=AsyncMock()) as start:
        await orch._finish_stage("o/r", 1, merged=True)
    assert start.await_args.args[2] == 2


def test_백엔드_유형에는_디자인_토큰_작업을_넣지_않는다():
    md = "## 1단계\n- [ ] 회원 API\n"
    assert pf.plan_items(md)[0][0] == pf.DESIGN_ITEM[0]
    assert [t for t, _ in pf.plan_items(md, backend=True)] == ["회원 API"]


# --- 5. 종료로 취소된 PR 수정이 실제로 끝날 때까지 같은 저장소의 다음 개발을 시작하지 않는다 ---
@pytest.mark.asyncio
async def test_취소된_PR_수정이_끝날_때까지_같은_저장소의_개발을_미룬다():
    orch = Orchestrator()
    orch.github = Mock(get_issue=Mock(return_value={"state": "open", "labels": ["stage/qa"]}))
    release = asyncio.Event()

    async def fixer():
        # 스레드의 Docker 실행기처럼 취소돼도 끝까지 돈다
        await asyncio.shield(release.wait())

    job = asyncio.create_task(orch.tracked_fixer("o/r", 1, fixer)())
    await asyncio.sleep(0)
    job.cancel()
    await asyncio.sleep(0)
    dev = Task(stage=Stage.DEVELOPMENT, issue_number=2, repo_owner="o", repo_name="r")
    assert orch._ready(dev) is False
    release.set()
    # 카드 위치를 스레드에서 읽으므로 끝날 때까지 기다린다 (최대 2초)
    for _ in range(200):
        if orch._ready(dev):
            break
        await asyncio.sleep(0.01)
    assert orch._ready(dev) is True


# --- 6. 진행 여부 확인이 GitHub 일시 오류로 실패하면 다시 읽고, 끝내 모르면 진행하지 않는다 ---
@pytest.mark.asyncio
async def test_진행_여부_확인은_다시_읽고_끝내_모르면_예외로_끝낸다():
    once = DeliveryPipeline(Mock(), AsyncMock(), is_active=AsyncMock(side_effect=[RuntimeError("502"), True]), sleep=AsyncMock())
    assert await once._left() is False
    down = DeliveryPipeline(Mock(), AsyncMock(), is_active=AsyncMock(side_effect=RuntimeError("502")), sleep=AsyncMock())
    with pytest.raises(RuntimeError):
        await down._left()
