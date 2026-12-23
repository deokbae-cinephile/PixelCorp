"""QA 갈래 수정(v2.0.0 점검): PR 감시·병합·점검 판정·디자인 기준 글"""
import json
import time
from unittest.mock import AsyncMock, Mock, patch

import pytest
from github import Github, GithubException, RateLimitExceededException

import design_ref
import inspection_fix as fix
from delivery import DeliveryPipeline
from git_client.client import GitHubClient
from tests.test_delivery import FAIL, NO_CI, OK, _client_with, make_github

OPEN = {"head_sha": "abc", "branch": "b", "state": "open", "merged": False, "mergeable": True}
CONFLICT = {**OPEN, "mergeable": False}
MAJOR = {"id": 5, "path": "a.py", "line": 3, "body": "None 처리 필요"}


@pytest.fixture(autouse=True)
def fast_timing(monkeypatch):
    for name, value in (("POLL_SECONDS", "0"), ("CI_GRACE_SECONDS", "0"), ("REVIEW_TIMEOUT_SECONDS", "5"),
                        ("CI_TIMEOUT_SECONDS", "5"), ("MAX_FIX_ROUNDS", "2")):
        monkeypatch.setenv(f"DELIVERY_{name}", value)


def feedback(*items):
    """제외 목록(exclude_ids)을 지키는 리뷰 지적 조회"""
    return Mock(side_effect=lambda repo, pr, who, seen: [f for f in items if f["id"] not in seen])


async def deliver(gh, fixer=None, start_round=0, sleep=None, **kw):
    fixer = fixer or AsyncMock(return_value=True)
    return await DeliveryPipeline(gh, fixer, sleep=sleep or AsyncMock(), **kw).run("o/r", 1, 10, "b", start_round=start_round)


# ---- 리뷰 지적 ----

@pytest.mark.asyncio
async def test_CI를_다시_돌리는_사이_리뷰_지적을_잃지_않는다():
    gh = make_github([FAIL, OK])
    gh.rerun_failed_ci = Mock(return_value=True)
    gh.get_review_feedback = feedback(MAJOR)
    fixer = AsyncMock(return_value=True)
    result = await deliver(gh, fixer)
    assert result.merged
    fixer.assert_awaited_once_with("o/r", "b", 1, [], [MAJOR])


@pytest.mark.asyncio
async def test_고칠_것이_없다고_본_지적은_PR에_남기고_병합한다():
    gh = make_github([OK])
    gh.get_review_feedback = feedback(MAJOR)
    fixer = AsyncMock(return_value="nochange")
    check = AsyncMock(return_value=(95, []))
    result = await deliver(gh, fixer, design_check=check)
    assert result.merged and result.fix_rounds == 0
    fixer.assert_awaited_once()
    check.assert_awaited_once()


@pytest.mark.asyncio
async def test_CI_실패가_있는데_바뀐_것이_없으면_수정_실패다():
    gh = make_github([FAIL])
    result = await deliver(gh, AsyncMock(return_value="nochange"))
    assert not result.merged and "수정본" in result.message


def test_해결됐거나_지난_코드의_지적은_다시_주지_않는다():
    def comment(cid):
        return Mock(id=cid, path="a.py", body="x", user=Mock(login="coderabbitai[bot]"), raw_data={"line": 1})
    gh = _client_with(comments=[comment(1), comment(2), comment(3)])

    def thread(cid, resolved, outdated):
        return {"isResolved": resolved, "isOutdated": outdated, "comments": {"nodes": [{"databaseId": cid}]}}
    threads = {"nodes": [thread(1, True, False), thread(2, False, True), thread(3, False, False)]}
    gh.client.requester.graphql_query.return_value = ({}, {"data": {"repository": {"pullRequest": {"reviewThreads": threads}}}})
    assert [f["id"] for f in gh.get_review_feedback("o/r", 5)] == [3]
    # 해결 여부를 읽지 못하면 모두 남아 있는 것으로 본다
    gh.client.requester.graphql_query.side_effect = GithubException(502, {}, {})
    assert [f["id"] for f in gh.get_review_feedback("o/r", 5)] == [1, 2, 3]


# ---- 병합 ----

def _merge_client(pr):
    gh = GitHubClient()
    gh.client = Mock()
    gh.client.get_repo.return_value.get_pull.side_effect = pr if isinstance(pr, list) else lambda n: pr
    return gh


def test_브랜치를_지우지_못해도_병합은_성공이다():
    pr = Mock(merged=False, mergeable=True)
    pr.merge.return_value = Mock(merged=True, message="ok", sha="m1")
    pr.delete_branch.side_effect = GithubException(422, {"message": "Reference does not exist"}, {})
    assert _merge_client(pr).squash_merge_pr("o/r", 5) == {"merged": True, "message": "ok", "sha": "m1"}
    # 병합 요청이 브랜치 삭제까지 맡으면 삭제 실패가 병합 실패로 보인다
    assert "delete_branch" not in pr.merge.call_args.kwargs
    pr.delete_branch.assert_called_once()


def test_병합_응답을_못_받아도_실제로_병합됐으면_성공이다():
    pr = Mock(merged=False, mergeable=True)
    pr.merge.side_effect = ConnectionError("끊김")
    assert _merge_client([pr, Mock(merged=True, merge_commit_sha="m2")]).squash_merge_pr("o/r", 5)["sha"] == "m2"
    with pytest.raises(ConnectionError):
        _merge_client([pr, Mock(merged=False)]).squash_merge_pr("o/r", 5)


def test_GitHub가_병합을_거절하면_사유를_돌려준다():
    pr = Mock(merged=False, mergeable=True)
    pr.merge.side_effect = GithubException(405, {"message": "Pull Request is not mergeable"}, {})
    result = _merge_client([pr, Mock(merged=False)]).squash_merge_pr("o/r", 5)
    assert result["merged"] is False and "not mergeable" in result["message"]


@pytest.mark.asyncio
async def test_사람이_먼저_병합했는지_알려_준다():
    gh = make_github([OK])
    result = await deliver(gh)
    assert result.merged and result.external is False
    gh.get_pr_info = Mock(return_value={**OPEN, "state": "closed", "merged": True, "merge_sha": "m"})
    result = await deliver(gh)
    assert result.merged and result.external is True and result.merge_sha == "m"
    # CI를 다 기다린 뒤 병합하려는 순간에 이미 병합돼 있던 경우
    gh.get_pr_info = Mock(side_effect=[OPEN, OPEN, {**OPEN, "state": "closed", "merged": True, "merge_sha": "m"}])
    gh.squash_merge_pr.reset_mock()
    result = await deliver(gh)
    assert result.merged and result.external is True and result.merge_sha == "m"
    gh.squash_merge_pr.assert_not_called()


# ---- 일시 오류 ----

@pytest.mark.asyncio
async def test_감시_중_일시_오류는_기다렸다_다시_시도한다():
    gh = make_github([OK])
    gh.get_pr_info = Mock(side_effect=[Exception("끊김"), Exception("끊김")] + [OPEN] * 9)
    sleep = AsyncMock()
    assert (await deliver(gh, sleep=sleep)).merged
    waits = [c.args[0] for c in sleep.await_args_list][:2]
    assert waits[0] < waits[1]


@pytest.mark.asyncio
async def test_오류가_계속되면_다섯_번_다시_해_보고_멈춘다():
    gh = make_github([OK])
    gh.get_pr_info = Mock(side_effect=Exception("끊김"))
    with pytest.raises(Exception, match="끊김"):
        await deliver(gh)
    assert gh.get_pr_info.call_count == 6


@pytest.mark.asyncio
async def test_요청_한도를_넘기면_풀릴_때까지_기다린다():
    from git_client.client import RateLimited
    gh = make_github([OK])
    gh.get_pr_info = Mock(side_effect=[RateLimited("한도", 1800)] + [OPEN] * 9)
    sleep = AsyncMock()
    assert (await deliver(gh, sleep=sleep)).merged
    assert 1800 <= sleep.await_args_list[0].args[0] < 1900


@pytest.mark.asyncio
async def test_한도로_쉰_시간은_CI_제한_시간에_넣지_않는다(monkeypatch):
    import delivery
    from git_client.client import RateLimited
    clock = [0.0]
    monkeypatch.setattr(delivery.time, "monotonic", lambda: clock[0])

    async def sleep(seconds):
        clock[0] += seconds
    pending = {"ci": "pending", "review": "none", "failures": []}
    states = [RateLimited("한도", 1800), pending, OK]
    gh = make_github([OK])
    gh.get_ci_status = Mock(side_effect=states)
    assert (await deliver(gh, sleep=sleep, use_review=False)).merged


@pytest.mark.asyncio
async def test_병합을_다시_시도하기_전에_대표가_옮겼는지_확인한다():
    from git_client.client import RateLimited
    gh = make_github([OK])
    moved = []

    def merge(*_):
        if not moved:
            moved.append(1)  # 한도로 쉬는 사이 대표가 카드를 옮긴다
            raise RateLimited("한도", 1800)
        return {"merged": True, "message": "ok"}
    gh.squash_merge_pr = Mock(side_effect=merge)

    async def active():
        return not moved
    result = await deliver(gh, is_active=active)
    assert result.aborted and not result.merged and gh.squash_merge_pr.call_count == 1
    # 옮기지 않았으면 이어서 병합한다
    assert (await deliver(gh)).merged


def test_요청_한도_오류는_풀리는_시각을_알려_준다():
    from git_client.client import RateLimited
    gh = GitHubClient()
    with pytest.raises(RateLimited) as e:
        # PyGithub은 응답 헤더 이름을 소문자로 준다
        gh._handle_github_error(RateLimitExceededException(403, {}, {"x-ratelimit-reset": str(int(time.time()) + 600)}), "조회")
    assert 590 <= e.value.wait <= 600
    with pytest.raises(RateLimited) as e:
        gh._handle_github_error(RateLimitExceededException(403, {}, {"retry-after": "30", "x-ratelimit-reset": "9999999999"}), "조회")
    assert e.value.wait == 30


def test_한도가_풀리는_시각이_지나면_다시_요청한다():
    """남은 횟수는 직전 응답 값이라, 요청을 막아 두면 재설정된 뒤에도 옛 값 그대로여서 영영 막혔다"""
    from git_client.client import RateLimited
    gh = GitHubClient()
    gh.client = Mock(spec=Github, rate_limiting=(3, 5000), rate_limiting_resettime=int(time.time()) + 100)
    with pytest.raises(RateLimited):
        gh._check_rate_limit()
    gh.client.rate_limiting_resettime = int(time.time()) - 1
    gh._check_rate_limit()


# ---- 충돌·CI 추가·한도 ----

@pytest.mark.asyncio
@pytest.mark.parametrize("infos", [
    [OPEN, CONFLICT, CONFLICT],                                  # CI를 기다리는 사이 충돌
    [OPEN, OPEN, CONFLICT, CONFLICT],                            # 병합 직전에 충돌
    [{**OPEN, "mergeable": None}, CONFLICT],                     # GitHub가 아직 계산 중
])
async def test_늦게_드러난_충돌도_개발자가_해결한다(infos):
    from delivery import CONFLICT_REQUEST
    gh = make_github([OK])
    fixed = []
    gh.get_pr_info = Mock(side_effect=lambda *a: OPEN if fixed else (infos.pop(0) if len(infos) > 1 else infos[0]))
    gh.update_pr_branch = Mock(return_value=False)
    gh.squash_merge_pr = Mock(side_effect=lambda *a: {"merged": bool(fixed), "message": "충돌 등으로 병합할 수 없습니다"})

    async def fixer(repo, branch, number, failures, _feedback):
        fixed.append(failures)
        return True
    result = await deliver(gh, fixer)
    assert result.merged and fixed == [[CONFLICT_REQUEST]]


@pytest.mark.asyncio
async def test_충돌과_정상이_번갈아_나와도_끝없이_돌지_않는다():
    gh = make_github([OK])
    n = [0]

    def flap(*_):
        n[0] += 1
        return CONFLICT if n[0] % 2 == 0 else OPEN
    gh.get_pr_info = Mock(side_effect=flap)
    result = await deliver(gh)
    assert not result.merged and "충돌" in result.message and n[0] < 50


@pytest.mark.asyncio
async def test_충돌_해결과_CI_추가는_수정_횟수에_넣지_않는다():
    gh = make_github([OK])
    infos = [CONFLICT]
    gh.get_pr_info = Mock(side_effect=lambda *a: infos.pop() if infos else OPEN)
    gh.update_pr_branch = Mock(return_value=False)
    assert (await deliver(gh, start_round=2)).merged
    result = await deliver(make_github([NO_CI, OK]), start_round=2)
    assert result.merged and result.fix_rounds == 2


@pytest.mark.asyncio
async def test_수정_한도_뒤에_병합할_때도_디자인_QA를_거친다():
    gh = make_github([OK])
    gh.get_review_feedback = feedback(MAJOR)
    result = await deliver(gh, start_round=2, design_check=AsyncMock(return_value=(40, ["배경색"])))
    assert not result.merged and "디자인 QA" in result.message
    result = await deliver(gh, start_round=2, design_check=AsyncMock(return_value=(95, [])))
    assert result.merged and "남은 리뷰 지적 1건" in result.message


# ---- 점검 판정 ----

CI_RED = "main 브랜치 CI 실패"
CI_MISSING = "main 브랜치에 CI 검사가 없습니다"


def ci_github(*states):
    states = list(states)
    return Mock(get_ci_status=Mock(side_effect=lambda *a: {"ci": states.pop(0) if len(states) > 1 else states[0]}),
                branch_head_sha=Mock(return_value="head"),
                repo_snapshot=Mock(return_value={"repo": "o/r", "ci": "pending", "dependabot_alerts": {}, "dependabot_config": True}))


@pytest.mark.asyncio
@pytest.mark.parametrize("key, states, present", [
    (CI_RED, ("pending", "pending", "failure"), True),
    (CI_RED, ("pending", "success"), False),
    (CI_RED, ("none", "pending", "success"), False),
    (CI_MISSING, ("none", "pending", "failure"), False),
    (CI_MISSING, ("none",), True),
])
async def test_CI_항목은_그_커밋의_CI가_끝난_뒤_판정한다(monkeypatch, key, states, present):
    monkeypatch.setenv("DELIVERY_CI_GRACE_SECONDS", "0.05")
    gh = ci_github(*states)
    assert await fix.still_present(gh, "o/r", key, "merge1") is present
    assert gh.get_ci_status.call_args.args[1] == "merge1"


@pytest.mark.asyncio
async def test_CI가_끝내_끝나지_않으면_해결로_보지_않는다(monkeypatch):
    monkeypatch.setenv("DELIVERY_CI_TIMEOUT_SECONDS", "0")
    gh = ci_github("pending")
    assert await fix.still_present(gh, "o/r", CI_RED) is True
    # 커밋을 모르면 기본 브랜치 최신 커밋을 본다
    assert gh.get_ci_status.call_args.args[1] == "head"


@pytest.mark.asyncio
async def test_CI를_기다리다_오류가_한_번_나도_이어서_확인한다():
    gh = ci_github("success")
    gh.get_ci_status = Mock(side_effect=[Exception("끊김"), {"ci": "success"}])
    assert await fix.still_present(gh, "o/r", CI_RED, "merge1") is False


@pytest.mark.asyncio
async def test_뒤이은_푸시가_취소한_CI는_최신_커밋으로_판정한다():
    gh = ci_github("cancelled", "success")
    assert await fix.still_present(gh, "o/r", CI_RED, "merge1") is False
    assert gh.get_ci_status.call_args.args[1] == "head"


@pytest.mark.asyncio
async def test_점검_이슈를_시작할_때_CI가_도는_중이면_해결로_닫지_않고_기다리지도_않는다():
    gh = ci_github("pending")
    outcome, _ = await fix.handle_start(gh, "o/r", CI_RED)
    # 모델 작업 줄을 붙잡지 않게 한 번만 본다
    assert outcome == fix.PROCEED and gh.get_ci_status.call_count == 1


@pytest.mark.asyncio
async def test_닫힌_이슈의_에이전트_PR은_대표에게_넘긴다():
    snap = {"repo": "o/r", "ci": "success", "dependabot_alerts": {}, "dependabot_config": True,
            "open_pulls": [{"number": 5, "author": "me", "created_at": "2020-01-01T00:00:00+00:00"}]}
    gh = Mock(repo_snapshot=Mock(return_value=snap), get_pr_info=Mock(return_value={"branch": "agent/issue-9-a", "head_sha": "s"}),
              get_issue=Mock(return_value={"state": "closed"}))
    outcome, note = await fix.handle_start(gh, "o/r", "N일 넘게 열린 PR N건")
    assert outcome == fix.MANUAL and "#5" in note and "#9" in note


@pytest.mark.asyncio
async def test_ROADMAP_진행_중에도_기본_브랜치_CI_실패는_커밋마다_한_번_알린다(monkeypatch):
    from repo_health import assess
    from routers import inspection, issues as issues_router

    def health(sha):
        snap = {"repo": "o/r", "ci": "failure", "ci_failures": ["test"], "head_sha": sha, "dependabot_alerts": {}, "dependabot_config": True}
        return {"checked_at": "t", "repos": [assess(snap)]}
    item = [{"number": 9, "body": "<!-- plan-item: parent=1 order=2 -->\n작업"}]
    monkeypatch.setattr(inspection.common, "all_repos", lambda: ["o/r"])
    monkeypatch.setattr(inspection.orchestrator.github, "get_issues", Mock(return_value=item))
    create = AsyncMock()
    monkeypatch.setattr(issues_router, "_create_issue", create)
    inspection._ci_alerted.clear()
    with patch("mac_notify.notify") as notify:
        for sha in ("a1", "a1", "b2"):
            monkeypatch.setattr(inspection, "_load", AsyncMock(return_value=health(sha)))
            await inspection.auto_inspect()
    assert notify.call_count == 2 and "CI" in notify.call_args.args[1]
    create.assert_not_awaited()


# ---- GitHub 클라이언트 ----

class EmptyPaged:
    """PyGithub의 빈 목록: 자르면 IndexError가 난다"""
    def __iter__(self):
        return iter([])

    def __getitem__(self, index):
        raise IndexError


def test_PR이_없는_저장소의_상세_창도_열린다():
    gh = _client_with()
    repo = gh.client.get_repo.return_value
    repo.get_pulls.return_value = EmptyPaged()
    repo.get_issue.return_value = Mock(get_comments=Mock(return_value=[]), created_at=None, closed_at=None)
    assert gh.issue_activity("o/r", 1)["pulls"] == []


def test_올리는_글에서_토큰만_가린다():
    gh = _client_with()
    repo = gh.client.get_repo.return_value
    secret = "실패: https://x-access-token:abc@github.com/o/r.git ghp_abcdefgh12345678"
    normal = ('<!-- project-form: {"design_refs": ["https://www.example.com/"], "api": "https://a.com/docs?q=1"} -->\n'
              "@coderabbitai review\n- `src/@types/a.ts` me@example.com https://github.com/@me #3")
    for body, expected in ((secret, "실패: https://***@github.com/o/r.git ***"), (normal, normal)):
        gh.add_comment("o/r", 1, body)
        assert repo.get_issue.return_value.create_comment.call_args.args[0] == expected
        gh.create_issue("o/r", "제목", body)
        assert repo.create_issue.call_args.kwargs["body"] == expected
        gh.create_pr("o/r", "제목", body, "b", "main")
        assert repo.create_pull.call_args.kwargs["body"] == expected


# ---- 디자인 기준 글 ----

VIEW = {"background": "rgb(1, 2, 3)", "text": "rgb(9, 9, 9)", "font": "A", "header_height": 50, "content_left": 20}
RAW = {"desktop": {**VIEW, "view_h": 900, "content_left": 100}, "mobile": {**VIEW, "view_h": 844}}


def test_모바일_값을_데스크톱_폭으로_적지_않는다():
    mobile = RAW["mobile"]
    _, diffs = design_ref.compare(mobile, {**mobile, "content_left": 200}, home=False)
    for text in (design_ref.summary(mobile), "\n".join(diffs)):
        assert "1440" not in text and "데스크톱" not in text and "본문 폭 약 350px" in text
    assert "데스크톱 1440px" in design_ref.summary(RAW["desktop"])


def test_화면_대상에_맞는_레퍼런스_값을_준다():
    text = design_ref.reference_text(json.dumps(RAW))
    assert "데스크톱 1440px" in text and "모바일 390px" in text
    pc = design_ref.reference_text(json.dumps({"target": "pc", **RAW}))
    assert "데스크톱 1440px" in pc and "모바일" not in pc
    # 저장소에는 모바일 값만 있다 (Mobile Only)
    mobile = design_ref.reference_text(json.dumps({"target": "mobile", "mobile": RAW["mobile"]}))
    assert "모바일 390px" in mobile and "데스크톱" not in mobile
    assert design_ref.reference_text(json.dumps(RAW), "mobile") == mobile
    for bad in ("", "{", "[]", "{}", '{"desktop": 1}'):
        assert design_ref.reference_text(bad) == ""
