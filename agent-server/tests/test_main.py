"""
FastAPI 엔드포인트 테스트
"""
import os
import pytest
from unittest.mock import Mock, AsyncMock, MagicMock, patch
from fastapi.testclient import TestClient

# 테스트용 API Key (auth.py의 기본값과 동일하게 설정)
TEST_API_KEY = "test-api-key-for-unit-tests"
os.environ["PIXELCORP_API_KEY"] = TEST_API_KEY

from main import app


@pytest.fixture
def client():
    """테스트 클라이언트 픽스처"""
    return TestClient(app)


@pytest.fixture
def auth_headers():
    """인증 헤더 픽스처"""
    return {"X-API-Key": TEST_API_KEY}


MOCK_HEALTHY_STATUS = {
    "status": "healthy",
    "timestamp": 0,
    "components": {
        "llm": {"status": "healthy"},
        "github": {"status": "healthy"},
    },
}


def test_root_endpoint(client):
    """루트 엔드포인트 테스트"""
    response = client.get("/")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["service"] == "PixelCorp Agent Server"


def test_health_endpoint(client):
    """헬스 체크 엔드포인트 테스트 (외부 의존성은 목킹)"""
    with patch("routers.system.get_health_status", return_value=MOCK_HEALTHY_STATUS):
        response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"


def test_health_endpoint_degraded(client):
    """일부 컴포넌트 실패 시 503 반환"""
    degraded = {
        "status": "degraded",
        "timestamp": 0,
        "components": {
            "llm": {"status": "healthy"},
            "github": {"status": "unhealthy"},
        },
    }
    with patch("routers.system.get_health_status", return_value=degraded):
        response = client.get("/health")
    assert response.status_code == 503


def test_update_stage_invalid_input(client, auth_headers):
    """잘못된 입력으로 단계 변경 시도"""
    response = client.post("/api/update-stage", json={}, headers=auth_headers)
    assert response.status_code == 400


def test_update_stage_invalid_stage(client, auth_headers):
    """유효하지 않은 단계명"""
    response = client.post("/api/update-stage", json={
        "issue_id": 1,
        "stage": "invalid-stage"
    }, headers=auth_headers)
    assert response.status_code == 400


def test_get_repos(client, auth_headers):
    """저장소 목록 조회 — GitHubClient.get_repos() 목킹"""
    mock_repos = [
        {"name": "repo1", "full_name": "owner/repo1", "private": False},
        {"name": "repo2", "full_name": "owner/repo2", "private": True}
    ]
    with patch("main.orchestrator.github.get_repos", return_value=mock_repos):
        response = client.get("/api/repos", headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert data["repos"] == mock_repos
    assert len(data["repos"]) == 2


def test_create_issue_success(client, auth_headers):
    """이슈 생성 성공 — GitHubClient.create_issue() 목킹"""
    mock_issue = {"number": 1, "title": "test issue", "body": "test desc"}
    with patch("main.orchestrator.github.create_issue", return_value=mock_issue) as mock_create:
        response = client.post("/api/issues", json={
            "repo": "owner/repo",
            "title": "test issue",
            "description": "test desc"
        }, headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    assert data["issue"]["number"] == 1
    mock_create.assert_called_once()


def test_create_issue_missing_repo(client, auth_headers):
    """repo 없이 이슈 생성 시도"""
    response = client.post("/api/issues", json={
        "title": "test"
    }, headers=auth_headers)
    assert response.status_code == 400


def test_create_issue_missing_title(client, auth_headers):
    """title 없이 이슈 생성 시도"""
    response = client.post("/api/issues", json={
        "repo": "owner/repo"
    }, headers=auth_headers)
    assert response.status_code == 400


def test_update_stage_success(client, auth_headers):
    """단계 변경 성공 — GitHubClient 메서드 목킹"""
    with patch("main.orchestrator.github.replace_label_group", return_value=["stage/development"]), \
         patch("main.orchestrator.github.set_issue_state"), \
         patch("main.orchestrator.github.add_comment") as comment, \
         patch("common.start_agent"):
        response = client.post("/api/update-stage", json={
            "issue_id": 1,
            "stage": "development"
        }, headers=auth_headers)
    assert response.status_code == 200
    # 개발로 옮기면 PR 수정 횟수를 새로 세도록 "다시 진행" 표시를 남긴다
    from task_types import MANUAL_RESTART_NOTE
    assert comment.call_args.args[2] == MANUAL_RESTART_NOTE
    data = response.json()
    assert data["status"] == "success"
    assert data["new_stage"] == "development"
    assert data["issue_id"] == 1


def test_update_stage_fails_when_restart_note_cannot_be_saved(client, auth_headers):
    """다시 진행 표시를 남기지 못하면 성공으로 알리지 않고 에이전트도 시작하지 않는다"""
    with patch("main.orchestrator.github.replace_label_group", return_value=["stage/development"]), \
         patch("main.orchestrator.github.set_issue_state"), \
         patch("main.orchestrator.github.add_comment", side_effect=RuntimeError("GitHub 오류")), \
         patch("common.start_agent") as start:
        response = client.post("/api/update-stage", json={"issue_id": 1, "stage": "development"}, headers=auth_headers)
    assert response.status_code == 502 and "다시 진행 표시" in response.json()["detail"]
    start.assert_not_called()


def test_create_issue_saves_priority_label(client, auth_headers):
    """등록 시 고른 우선순위가 priority/* 라벨로 GitHub에 전달된다"""
    mock_issue = {"number": 2, "title": "t", "body": ""}
    with patch("main.orchestrator.github.create_issue", return_value=mock_issue) as mock_create:
        response = client.post("/api/issues", json={
            "repo": "owner/repo", "title": "t", "priority": "높음"
        }, headers=auth_headers)
    assert response.status_code == 200
    assert mock_create.call_args.args[3] == ["priority/높음"]


def test_create_issue_invalid_priority(client, auth_headers):
    """허용되지 않은 우선순위는 400"""
    response = client.post("/api/issues", json={
        "repo": "owner/repo", "title": "t", "priority": "긴급"
    }, headers=auth_headers)
    assert response.status_code == 400


def test_update_priority_success(client, auth_headers):
    """우선순위 변경은 priority/ 라벨 그룹을 교체한다"""
    with patch("main.orchestrator.github.replace_label_group", return_value=[]) as mock_replace:
        response = client.post("/api/update-priority", json={
            "issue_id": 3, "repo": "owner/repo", "priority": "낮음"
        }, headers=auth_headers)
    assert response.status_code == 200
    mock_replace.assert_called_once_with("owner/repo", 3, "priority/", "priority/낮음")


def test_update_priority_requires_repo_and_valid_value(client, auth_headers):
    """repo 누락, 잘못된 값은 400"""
    r1 = client.post("/api/update-priority", json={"issue_id": 3, "priority": "높음"}, headers=auth_headers)
    r2 = client.post("/api/update-priority", json={"issue_id": 3, "repo": "o/r", "priority": "x"}, headers=auth_headers)
    assert r1.status_code == 400
    assert r2.status_code == 400


def test_update_priority_requires_auth(client):
    """API 키 없이는 거부"""
    response = client.post("/api/update-priority", json={"issue_id": 3, "repo": "o/r", "priority": "높음"})
    assert response.status_code == 403


def test_websocket_receives_priority_broadcast_and_pong(client, auth_headers):
    """WebSocket 연결 후 ping에는 pong, 우선순위 변경 시 방송을 받는다"""
    with client.websocket_connect("/ws") as ws:
        ws.send_text('{"type": "ping"}')
        assert ws.receive_json() == {"type": "pong"}
        with patch("main.orchestrator.github.replace_label_group", return_value=[]):
            client.post("/api/update-priority", json={
                "issue_id": 5, "repo": "o/r", "priority": "높음"
            }, headers=auth_headers)
        assert ws.receive_json()["type"] == "priority_updated"


def test_github_client_has_add_comment():
    """에이전트가 호출하는 add_comment가 실제 GitHubClient에 존재한다"""
    from git_client.client import GitHubClient
    assert callable(getattr(GitHubClient, "add_comment", None))


def test_issue_list_includes_body(client, auth_headers):
    """이슈 목록에 상세 내용(body)이 포함된다"""
    issues = [{"number": 5, "title": "t", "body": "상세 내용", "state": "open", "repo": "o/r", "labels": ["stage/qa"]}]
    with patch("main.orchestrator.github.get_issues", return_value=issues), \
         patch("common.GITHUB_REPOS", ["o/r"]):
        response = client.get("/api/issues", headers=auth_headers)
    assert response.json()["issues"][0]["body"] == "상세 내용"


def test_github_client_excludes_pull_requests():
    """GitHub 이슈 API가 함께 돌려주는 PR은 목록에서 제외한다"""
    from unittest.mock import MagicMock
    from git_client.client import GitHubClient

    def fake_issue(number, is_pr):
        i = MagicMock()
        i.number, i.title, i.body, i.state = number, f"t{number}", "", "open"
        i.labels = []
        i.pull_request = object() if is_pr else None
        return i

    gh = GitHubClient()
    gh.client = MagicMock()
    gh.client.get_repo.return_value.get_issues.return_value = [fake_issue(1, False), fake_issue(2, True)]
    assert [i["number"] for i in gh.get_issues("o/r")] == [1]


# ---- QA 단계: 대표가 종료(이슈 닫기) 또는 대기(재작업)로 응답 ----

QUESTIONS = [{"question": "목록을 어떻게 나눌까요?", "options": ["페이지 번호", "더 보기 버튼"], "recommended": 0}]


def _asked(repo, number):
    """기획자가 질문하고 답을 기다리는 상태를 만든다 (돌려주는 값은 그 이슈의 코멘트 목록)"""
    import kickoff
    from approval import get_approval_queue
    get_approval_queue().request_approval(number, "kickoff", repo)
    return [{"body": "▶️ **착수**: 기획자가 이슈를 확인하고 있어요."}, {"body": kickoff.render_question_comment(QUESTIONS)}]


def test_kickoff_questions_are_listed_as_multiple_choice(client, auth_headers):
    """답을 기다리는 착수 질문을 보기와 추천과 함께 준다. 같은 요청은 GitHub에서 한 번만 읽는다"""
    comments = _asked("o/list", 901)
    with patch("main.orchestrator.github.get_comments", return_value=comments) as read:
        for _ in range(3):
            response = client.get("/api/kickoff/questions", headers=auth_headers)
    item = next(q for q in response.json()["questions"] if q["issue_number"] == 901)
    assert item["repo"] == "o/list" and item["questions"] == QUESTIONS
    # 다른 테스트가 남긴 대기 질문도 함께 읽히므로 이 이슈를 읽은 횟수만 센다
    assert [c.args for c in read.call_args_list].count(("o/list", 901)) == 1


def test_kickoff_answer_is_saved_as_comment_and_resumes_kickoff(client, auth_headers):
    """대표가 답하면 질문과 답을 이슈 코멘트로 남기고 착수를 이어 간다 (기획자가 기획서를 쓴다)"""
    comments = _asked("o/answer", 902)
    with patch("main.orchestrator.github.get_comments", return_value=comments), \
         patch("main.orchestrator.github.add_comment", return_value=True) as comment, \
         patch("common.start_agent") as start:
        response = client.post("/api/kickoff/answer", json={"repo": "o/answer", "issue_number": 902, "answers": ["더 보기 버튼"]}, headers=auth_headers)
        again = client.post("/api/kickoff/answer", json={"repo": "o/answer", "issue_number": 902, "answers": ["더 보기 버튼"]}, headers=auth_headers)
    assert response.status_code == 200
    body = comment.call_args.args[2]
    assert body.startswith("## 💬 대표 답변") and "목록을 어떻게 나눌까요?" in body and "더 보기 버튼" in body
    start.assert_called_once_with("kickoff", 902, "o/answer")
    # 이미 답한 질문에 또 답하면 착수를 다시 시작하지 않는다 (이중 클릭 방지)
    assert again.status_code == 409 and comment.call_count == 1


def test_kickoff_answer_must_cover_every_question(client, auth_headers):
    comments = _asked("o/partial", 903)
    with patch("main.orchestrator.github.get_comments", return_value=comments), \
         patch("main.orchestrator.github.add_comment") as comment, \
         patch("common.start_agent") as start:
        too_many = client.post("/api/kickoff/answer", json={"repo": "o/partial", "issue_number": 903, "answers": ["가", "나"]}, headers=auth_headers)
        blank = client.post("/api/kickoff/answer", json={"repo": "o/partial", "issue_number": 903, "answers": [" "]}, headers=auth_headers)
    assert too_many.status_code == 400 and blank.status_code == 400
    comment.assert_not_called()
    start.assert_not_called()


def test_moving_issue_manually_withdraws_question_and_clears_stopped_mark(client, auth_headers):
    """대표가 카드를 옮기면 답을 기다리던 착수 질문을 거두고 멈춤 표시를 지운다 (다시 진행하라는 뜻)"""
    with patch("main.orchestrator.github.replace_label_group", return_value=[]), \
         patch("main.orchestrator.github.set_issue_state"), \
         patch("main.orchestrator.github.add_comment"), \
         patch("main.orchestrator.github.remove_label") as unmark, \
         patch("common.start_agent"), \
         patch("approval.ApprovalQueue.cancel_approval") as mock_cancel:
        client.post("/api/update-stage", json={"issue_id": 4, "stage": "development", "repo": "o/r"}, headers=auth_headers)
    mock_cancel.assert_called_once_with(4, "kickoff", "o/r")
    unmark.assert_called_once_with("o/r", 4, "status/stopped")


def test_moving_to_closed_closes_issue_and_others_reopen(client, auth_headers):
    """종료로 옮기면 GitHub 이슈를 닫고, 다른 단계로 옮기면 다시 연다"""
    with patch("main.orchestrator.github.replace_label_group", return_value=[]), \
         patch("main.orchestrator.github.set_issue_state") as mock_state, \
         patch("common.start_agent"):
        client.post("/api/update-stage", json={"issue_id": 4, "stage": "closed", "repo": "o/r"}, headers=auth_headers)
        client.post("/api/update-stage", json={"issue_id": 4, "stage": "qa", "repo": "o/r"}, headers=auth_headers)
    assert [c.args for c in mock_state.call_args_list] == [("o/r", 4, "closed"), ("o/r", 4, "open")]


def test_removed_stages_are_no_longer_accepted(client, auth_headers):
    """없앤 단계(옛 기획 및 디자인·배포)로는 옮길 수 없다 (단계는 대기·착수·개발·QA·종료)"""
    for old in ("planning", "deploy"):
        res = client.post("/api/update-stage", json={"issue_id": 4, "stage": old, "repo": "o/r"}, headers=auth_headers)
        assert res.status_code == 400


def test_moving_to_pending_holds_without_starting(client, auth_headers):
    """대기로 직접 옮기면 보류: 시작하지 않고, 복구 순찰도 건너뛰게 보류 표시를 남긴다 (v2.0.0)"""
    from task_types import HOLD_NOTE
    with patch("main.orchestrator.github.replace_label_group", return_value=[]), \
         patch("main.orchestrator.github.set_issue_state"), \
         patch("main.orchestrator.github.add_comment") as comment, \
         patch("common.start_agent") as mock_start:
        client.post("/api/update-stage", json={"issue_id": 4, "stage": "pending", "repo": "o/r"}, headers=auth_headers)
    mock_start.assert_not_called()
    assert comment.call_args.args[2] == HOLD_NOTE


def test_moving_to_qa_resumes_pr_watch_with_fresh_fix_count(client, auth_headers):
    """QA로 옮기면 그 단계(열린 PR 감시)를 실행하고, PR 수정 횟수를 새로 세도록 다시 진행 표시를 남긴다"""
    from task_types import MANUAL_RESTART_NOTE
    with patch("main.orchestrator.github.replace_label_group", return_value=[]), \
         patch("main.orchestrator.github.set_issue_state"), \
         patch("main.orchestrator.github.add_comment") as comment, \
         patch("common.start_agent") as mock_start:
        client.post("/api/update-stage", json={"issue_id": 4, "stage": "qa", "repo": "o/r"}, headers=auth_headers)
    mock_start.assert_called_once_with("qa", 4, "o/r")
    assert comment.call_args.args[2] == MANUAL_RESTART_NOTE


def test_invalid_json_is_400(client, auth_headers):
    """형식이 틀린 JSON 요청은 500이 아니라 400으로 알린다"""
    res = client.post("/api/update-stage", content=b'{"issue_id": 1 "stage"}', headers={**auth_headers, "Content-Type": "application/json"})
    assert res.status_code == 400


def test_create_issue_starts_right_away(client, auth_headers):
    """이슈를 등록하면 대기 단계를 시작한다 (서버가 바로 개발로 보낸다, 대기 검토 없음)"""
    with patch("main.orchestrator.github.create_issue", return_value={"number": 12, "title": "t", "body": ""}), \
         patch("common.start_agent") as mock_start:
        client.post("/api/issues", json={"repo": "o/r", "title": "t"}, headers=auth_headers)
    mock_start.assert_called_once_with("pending", 12, "o/r")


def test_issue_list_includes_closed_issues(client, auth_headers):
    """종료(닫힌) 이슈도 목록에 포함한다"""
    def fake_get_issues(repo, state="open", labels=None, limit=None):
        if state == "open":
            return [{"number": 1, "title": "open", "body": "", "state": "open", "repo": repo, "labels": ["stage/planning"]}]
        return [{"number": 2, "title": "done", "body": "", "state": "closed", "repo": repo, "labels": ["stage/closed"]}]
    with patch("main.orchestrator.github.get_issues", side_effect=fake_get_issues), \
         patch("common.GITHUB_REPOS", ["o/r"]):
        response = client.get("/api/issues", headers=auth_headers)
    stages = {i["id"]: i["stage"] for i in response.json()["issues"]}
    assert stages == {1: "planning", 2: "closed"}


def test_new_repo_holds_first_issue_until_onboarding(client, auth_headers, monkeypatch):
    """처음 보는 저장소의 첫 이슈는 바로 대기 검토하지 않고, 양식과 함께 새 프로젝트 준비(AGENTS.md → 온보딩)를 시작한다"""
    monkeypatch.setenv("ONBOARDING_AUTO", "1")
    project = {"overview": "영화 OTT", "stack": ["React"], "package_manager": "pnpm"}
    with patch("main.orchestrator.github.create_issue", return_value={"number": 1, "title": "첫 이슈", "body": ""}), \
         patch("routers.issues.remember_repo", return_value=True), \
         patch("routers.issues._setup_new_project", new_callable=AsyncMock) as setup, \
         patch("common.start_agent") as start:
        client.post("/api/issues", json={"repo": "o/brandnew", "title": "첫 이슈", "project": project}, headers=auth_headers)
    start.assert_not_called()
    repo, parent, form = setup.call_args.args
    assert (repo, parent, form.package_manager, form.stack) == ("o/brandnew", 1, "pnpm", ["React", "TypeScript"])


def test_repo_list_marks_known_repos(client, auth_headers):
    """저장소 목록은 대시보드가 이미 아는 저장소인지 표시한다 (모르면 새 프로젝트 양식을 띄운다)"""
    repos = [{"name": "a", "full_name": "o/a", "private": False}, {"name": "b", "full_name": "o/b", "private": False}]
    with patch("main.orchestrator.github.get_repos", return_value=repos), patch("common.all_repos", return_value=["o/a"]):
        res = client.get("/api/repos", headers=auth_headers)
    assert [r["known"] for r in res.json()["repos"]] == [True, False]


def test_repo_list_hides_app_repo(client, auth_headers):
    """이 대시보드 자신의 저장소(git 원격의 저장소 이름)는 이슈 등록 목록에 넣지 않는다"""
    own = "my-dashboard"
    repos = [{"name": own, "full_name": f"o/{own}", "private": False}, {"name": "b", "full_name": "o/b", "private": False}]
    with patch("main.orchestrator.github.get_repos", return_value=repos), patch("app_name.repo", return_value=own):
        res = client.get("/api/repos", headers=auth_headers)
    assert [r["name"] for r in res.json()["repos"]] == ["b"]


@pytest.mark.parametrize("url, expected", [
    ("https://github.com/o/Board.git\n", "Board"),
    ("git@github.com:o/Board\n", "Board"),
    ("", None),
])
def test_app_repo_name_comes_from_git_remote(url, expected):
    """폴더 이름이 저장소 이름과 다른 곳(작업용 사본)에서도 자기 저장소를 알아본다. 원격이 없으면 폴더 이름"""
    import app_name
    app_name.repo.cache_clear()
    with patch("app_name.subprocess.run", return_value=Mock(stdout=url)):
        assert app_name.repo() == (expected or app_name.folder())
    app_name.repo.cache_clear()


def test_status_reports_llm_and_orchestrator_state(client, auth_headers):
    """비서용 현황은 LLM 상태와 실행 중·대기·PR 감시 작업을 함께 돌려준다"""
    import main

    state = {"current": {"repo": "o/r", "issue": 1, "stage": "development", "started_at": 0}, "queued": ["o/r#2"], "deliveries": ["o/r#3"]}
    with patch("health.check_llm_connection", return_value={"status": "healthy"}), \
         patch.object(main.orchestrator, "status", return_value=state):
        res = client.get("/api/status", headers=auth_headers)
    assert res.status_code == 200
    assert res.json() == {"llm": "healthy", **state}


def test_orchestrator_status_lists_running_and_queued():
    """작업 현황: 실행 중 작업이 없으면 None, 줄 선 작업은 저장소#번호로 보여 준다"""
    from orchestrator import Orchestrator

    orch = Orchestrator()
    assert orch.status() == {"current": None, "queued": [], "deliveries": [], "fixing": [], "verifying": [], "preparing": [], "designing": [], "delivery_since": {}, "github_remaining": None}
    orch._queued_tasks.add("o/r:development:5")
    assert orch.status()["queued"] == ["o/r#5"]


def test_previous_results_do_not_leak_between_repos():
    """같은 번호라도 다른 저장소 이슈의 이전 결과와 잠금을 공유하지 않는다"""
    from orchestrator import Orchestrator

    orch = Orchestrator()
    orch.issue_results[Orchestrator.issue_key("o/a", 1)] = {"planning": {"status": "success"}}
    assert orch.issue_results.get(Orchestrator.issue_key("o/b", 1)) is None
    assert orch._get_issue_lock("o/a", 1) is not orch._get_issue_lock("o/b", 1)


def test_rate_limit_floor_fails_fast_without_sleeping():
    """남은 요청이 거의 없으면 기다리지 않고 바로 실패한다"""
    from github import Github
    from git_client.client import GitHubClient

    gh = GitHubClient()
    gh.client = MagicMock(spec=Github)
    gh.client.rate_limiting = (3, 5000)
    # 아직 풀리지 않은 한도 (풀리는 시각이 지났으면 새 값을 받으려고 요청을 보낸다)
    gh.client.rate_limiting_resettime = 9_999_999_999
    with patch("git_client.client.time.sleep") as sleep, pytest.raises(Exception, match="한도"):
        gh._check_rate_limit()
    sleep.assert_not_called()


def test_root_reports_project_version(client):
    """서버가 알리는 버전은 frontend/package.json의 프로젝트 버전과 같다"""
    import json
    from pathlib import Path
    version = json.loads((Path(__file__).resolve().parents[2] / "frontend" / "package.json").read_text())["version"]
    assert client.get("/").json()["version"] == version


def test_방금_옮긴_카드는_GitHub가_옛_라벨을_돌려줘도_옮긴_칸에_보인다(monkeypatch):
    """GitHub 목록이 잠깐 옛 라벨을 돌려줘 카드가 되돌아갔다가 한참 뒤 옮겨지던 문제 (PC·모바일)"""
    from routers import issues as r
    monkeypatch.setattr(r, "_recent_moves", {("o/r", 5): ("qa", r.time.time())})
    body = r._apply_recent_moves({"issues": [{"repo": "o/r", "id": 5, "stage": "pending"}, {"repo": "o/r", "id": 6, "stage": "pending"}]})
    assert [i["stage"] for i in body["issues"]] == ["qa", "pending"]
    # GitHub가 따라오면 기록을 지운다
    r._apply_recent_moves({"issues": [{"repo": "o/r", "id": 5, "stage": "qa"}]})
    assert r._recent_moves == {}
    # 오래된 기록은 쓰지 않는다
    r._recent_moves[("o/r", 5)] = ("qa", r.time.time() - 120)
    assert r._apply_recent_moves({"issues": [{"repo": "o/r", "id": 5, "stage": "pending"}]})["issues"][0]["stage"] == "pending"


def test_계획_작업을_종료로_옮기면_다음_차례를_바로_시작한다(client, auth_headers):
    """#11을 건너뛰려고 종료로 옮겼더니 #12가 복구 순찰(최대 10분)까지 시작하지 않았다"""
    from unittest.mock import AsyncMock
    body = "<!-- plan-item: parent=1 order=3 -->\n백엔드 기반"
    with patch("main.orchestrator.github.replace_label_group"), \
         patch("main.orchestrator.github.set_issue_state"), \
         patch("main.orchestrator.github.remove_label"), \
         patch("main.orchestrator.github.get_issue", return_value={"number": 11, "body": body, "labels": []}), \
         patch("main.orchestrator.start_next_plan_item", new=AsyncMock()) as nxt:
        response = client.post("/api/update-stage", json={"issue_id": 11, "stage": "closed", "repo": "o/r"}, headers=auth_headers)
    assert response.status_code == 200
    # 손으로 종료한 것이라 같은 단계의 다음 차례만 시작하고 다음 단계는 만들지 않는다 (2026-12-22 대표 결정)
    nxt.assert_awaited_once_with("o/r", body, merged=False)


