"""에이전트 품질 고도화 테스트: CI 로그 전달, 저장소 구조 전달, 자동 릴리스, 캐시 정리"""

from unittest.mock import Mock, patch

import pytest

from git_client.client import GitHubClient


def _log(lines):
    return "\n".join(f"2026-12-14T06:26:36.7984447Z {l}" for l in lines)


def test_actions_log_tail_strips_time_and_color_and_keeps_end():
    """잡 로그에서 시각·색 문자를 지우고 끝부분만 남긴다 (실패 원인은 마지막 줄들에 있다)"""
    gh = GitHubClient()
    gh.token = "t"
    text = _log([f"줄{i}" for i in range(200)] + ["\x1b[31merror This project's package.json defines yarn@4.5.0\x1b[0m"])
    with patch("git_client.client.requests.get", return_value=Mock(status_code=200, text=text)):
        tail = gh.actions_log_tail("o/r", 5)
    assert tail.endswith("error This project's package.json defines yarn@4.5.0")
    assert "2026-12-14T" not in tail and "\x1b" not in tail
    assert len(tail.splitlines()) == GitHubClient.LOG_TAIL_LINES


def test_actions_log_tail_returns_empty_on_failure():
    gh = GitHubClient()
    gh.token = "t"
    with patch("git_client.client.requests.get", return_value=Mock(status_code=404, text="")):
        assert gh.actions_log_tail("o/r", 5) == ""
    with patch("git_client.client.requests.get", side_effect=OSError("network")):
        assert gh.actions_log_tail("o/r", 5) == ""


def test_failed_actions_check_includes_log_tail():
    """실패한 GitHub Actions 검사는 실패 정보에 로그 끝부분이 붙는다"""
    gh = GitHubClient()
    run = Mock(status="completed", conclusion="failure", id=9, app=Mock(slug="github-actions"), output=None)
    run.name = "검증"
    commit = Mock()
    commit.get_check_runs.return_value = [run]
    commit.get_combined_status.return_value = Mock(statuses=[])
    gh.client = Mock()
    gh.client.get_repo.return_value.get_commit.return_value = commit
    with patch.object(gh, "actions_log_tail", return_value="yarn 1.22 오류"):
        result = gh.get_ci_status("o/r", "sha")
    assert result["ci"] == "failure"
    assert "yarn 1.22 오류" in result["failures"][0]


def _repo_with_changelog(text, existing_release=False):
    from github import GithubException
    repo = Mock(default_branch="main")
    repo.get_contents.return_value = Mock(decoded_content=text.encode())
    if existing_release:
        repo.get_release.return_value = Mock()
    else:
        repo.get_release.side_effect = GithubException(404, {}, None)
    repo.get_branch.return_value = Mock(commit=Mock(sha="abc"))
    return repo


def test_release_from_changelog_creates_top_version_once():
    """CHANGELOG 맨 위 버전에 릴리스가 없으면 그 절을 본문으로 만들고, 있으면 건너뛴다"""
    gh = GitHubClient()
    text = "# Changelog\n\n## [0.2.0] - 2026-12-14\n\n### Added\n- 벽면 UI\n\n## [0.1.0] - 2026-12-13\n- 시작\n"
    repo = _repo_with_changelog(text)
    gh.client = Mock(get_repo=Mock(return_value=repo))
    assert gh.release_from_changelog("o/r") == "v0.2.0"
    tag, name, notes = repo.create_git_release.call_args.args
    assert (tag, name) == ("v0.2.0", "v0.2.0") and "벽면 UI" in notes and "시작" not in notes
    assert repo.create_git_release.call_args.kwargs == {"target_commitish": "abc"}

    gh.client = Mock(get_repo=Mock(return_value=_repo_with_changelog(text, existing_release=True)))
    assert gh.release_from_changelog("o/r") == ""


def test_issue_activity_endpoint(monkeypatch):
    """상세 창용 진행 기록 API는 최근 코멘트와 에이전트 PR을 돌려준다"""
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setenv("PIXELCORP_API_KEY", "test-api-key-for-unit-tests")
    data = {"comments": [{"user": "a", "body": "🚚 PR #9", "created_at": "t"}], "pulls": [{"number": 9, "url": "u", "state": "merged"}]}
    with patch.object(main.orchestrator.github, "issue_activity", return_value=data) as act:
        res = TestClient(main.app).get("/api/issue-activity?repo=o/r&number=1", headers={"X-API-Key": "test-api-key-for-unit-tests"})
    assert res.status_code == 200 and res.json() == data
    act.assert_called_once_with("o/r", 1)


def test_issue_activity_filters_agent_pulls():
    """이 이슈의 에이전트 브랜치 PR만 고르고 병합 여부를 표시한다"""
    from datetime import datetime
    gh = GitHubClient()
    comment = Mock(body="본문", created_at=datetime(2026, 12, 14))
    comment.user.login = "bot"
    mine = Mock(number=9, html_url="u9", merged_at=datetime(2026, 12, 14), state="closed")
    mine.head.ref = "agent/issue-1-시작"
    mine.head.repo.full_name = "o/r"
    other = Mock(number=10, html_url="u10", merged_at=None, state="open")
    other.head.ref = "agent/issue-12-다른"
    repo = Mock()
    repo.get_issue.return_value.get_comments.return_value = [comment]
    repo.get_pulls.return_value = [mine, other]
    gh.client = Mock(get_repo=Mock(return_value=repo))
    act = gh.issue_activity("o/r", 1)
    assert act["pulls"] == [{"number": 9, "url": "u9", "state": "merged"}]
    assert act["comments"][0]["user"] == "bot"


def test_issue_list_is_cached_until_a_change_is_broadcast(monkeypatch):
    """몇 초 안의 반복 요청은 GitHub를 다시 부르지 않고, 목록이 바뀌는 알림이 나가면 새로 읽는다"""
    import asyncio
    import main
    from fastapi.testclient import TestClient
    monkeypatch.setenv("PIXELCORP_API_KEY", "k")
    import common
    from routers import issues as issues_router
    from websocket import manager
    monkeypatch.setattr(issues_router, "ISSUES_CACHE_SECONDS", 60)
    issues_router._issues_cache.update(at=0.0, body=None)
    calls = []
    monkeypatch.setattr(common, "all_repos", lambda: ["o/r"])

    def fake(repo, state="open", labels=None, limit=None):
        calls.append(state)
        return []
    with patch.object(main.orchestrator.github, "get_issues", side_effect=fake):
        client = TestClient(main.app)
        client.get("/api/issues", headers={"X-API-Key": "k"})
        client.get("/api/issues", headers={"X-API-Key": "k"})
        assert len(calls) == 2  # 열린·닫힌 목록 한 번씩
        asyncio.run(manager.broadcast({"type": "delivery_update"}))
        client.get("/api/issues", headers={"X-API-Key": "k"})
        assert len(calls) == 2  # 목록이 바뀌지 않는 알림은 캐시를 유지
        asyncio.run(manager.broadcast({"type": "issue_updated"}))
        client.get("/api/issues", headers={"X-API-Key": "k"})
        assert len(calls) == 4
    issues_router._issues_cache.update(at=0.0, body=None)


def test_forget_issue_clears_only_that_issue(tmp_path):
    """종료한 이슈의 결과·잠금·연쇄 횟수·DB 기록만 지우고 다른 저장소의 같은 번호는 남긴다"""
    from cache.sqlite_cache import SQLiteCache, AgentResult
    from orchestrator import Orchestrator
    orch = Orchestrator()
    orch.cache = SQLiteCache(db_path=str(tmp_path / "r.db"))
    for repo in ("o/a", "o/b"):
        orch.issue_results[Orchestrator.issue_key(repo, 1)] = {"planning": {}}
        orch._get_issue_lock(repo, 1)
        orch._chain_counts[f"{repo}#1:planning"] = 2
        orch.cache.save(AgentResult(issue_number=1, stage="planning", status="success", output={}, repo=repo))
    orch.forget_issue("o/a", 1)
    assert Orchestrator.issue_key("o/a", 1) not in orch.issue_results
    assert Orchestrator.issue_key("o/b", 1) in orch.issue_results
    assert list(orch._chain_counts) == ["o/b#1:planning"]
    assert orch.cache.get(1, "planning", repo="o/a") is None
    assert orch.cache.get(1, "planning", repo="o/b") is not None


@pytest.mark.asyncio
async def test_failed_task_does_not_stay_queued():
    """에이전트가 예외로 끝나도 대기열 표시가 지워져, 같은 작업을 다시 시작할 수 있고 비서도 멈춤을 안다"""
    import asyncio
    from unittest.mock import AsyncMock
    from orchestrator import Orchestrator
    orch = Orchestrator()
    orch._execute_task = AsyncMock(side_effect=RuntimeError("LLM 꺼짐"))
    orch.running = True
    worker = asyncio.create_task(orch._worker())
    await orch.process_stage("development", 5, "o/r")
    await asyncio.wait_for(orch.task_queue.join(), timeout=5)
    orch.running = False
    await worker
    assert orch.status()["queued"] == []


def test_진행_기록에는_기획서를_넣지_않는다():
    """v2.0.0: 기획서는 없앴다 (옛 이슈에 남은 기획서도 상세 창에 내려주지 않는다)"""
    from datetime import datetime
    gh = GitHubClient()
    old = Mock(body="## 📋 기획서\n\n옛 기획", created_at=datetime(2026, 12, 14))
    new = Mock(body="## 📋 기획서\n\n### 목표\n검색 화면", created_at=datetime(2026, 12, 15))
    other = Mock(body="🔎 **QA**: 진행", created_at=datetime(2026, 12, 16))
    for c in (old, new, other):
        c.user.login = "bot"
    repo = Mock()
    repo.get_issue.return_value.get_comments.return_value = [old, new, other]
    repo.get_pulls.return_value = []
    gh.client = Mock(get_repo=Mock(return_value=repo))
    activity = gh.issue_activity("o/r", 1)
    assert "plan" not in activity and "design_spec" not in activity


def test_진행_기록에_디자인_QA_결과와_캡처_주소를_넣고_캡처를_내려준다(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    import json
    import main
    monkeypatch.setenv("PIXELCORP_API_KEY", "k")
    monkeypatch.setenv("DESIGN_QA_DIR", str(tmp_path))
    qa = tmp_path / "o__r" / "1"
    qa.mkdir(parents=True)
    (qa / "result.json").write_text(json.dumps({"score": 63, "diffs": ["헤더 없음"]}), encoding="utf-8")
    (qa / "app-desktop.png").write_bytes(b"\x89PNG-app")
    (qa / "reference-desktop.png").write_bytes(b"\x89PNG-ref")
    data = {"comments": [], "pulls": []}
    client = TestClient(main.app)
    with patch.object(main.orchestrator.github, "issue_activity", return_value=data):
        res = client.get("/api/issue-activity?repo=o/r&number=1", headers={"X-API-Key": "k"})
    qa_info = res.json()["design_qa"]
    assert qa_info["score"] == 63 and qa_info["diffs"] == ["헤더 없음"]
    assert qa_info["images"]["app-desktop"] == "/api/design-qa/o/r/1/app-desktop.png"
    assert "app-mobile" not in qa_info["images"]
    img = client.get("/api/design-qa/o/r/1/app-desktop.png", headers={"X-API-Key": "k"})
    assert img.status_code == 200 and img.content == b"\x89PNG-app"
    # 정해진 캡처 이름이 아니면 내려주지 않는다 (경로를 벗어나는 요청 막기)
    assert client.get("/api/design-qa/o/r/1/result.json", headers={"X-API-Key": "k"}).status_code == 404
