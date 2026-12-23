"""Development Agent 테스트"""

from pathlib import Path

import pytest
from unittest.mock import Mock, AsyncMock, patch
from agents.development import DevelopmentAgent


@pytest.fixture
def mock_llm_client():
    """LLM 클라이언트 목"""
    client = Mock()
    client.chat = AsyncMock(return_value="===FILE: test.py===\nprint('test')\n===END_FILE===")
    return client


@pytest.fixture
def mock_github_client():
    """GitHub 클라이언트 목"""
    client = Mock()
    client.get_issue = Mock(return_value={"title": "Test Issue", "body": "Test Body"})
    client.add_labels = Mock()
    client.get_comments = Mock(return_value=[])
    client.open_agent_pull = Mock(return_value=None)
    client.open_agent_pull = Mock(return_value=None)
    client.default_branch = Mock(return_value="main")
    return client


@pytest.fixture
def development_agent(mock_llm_client, mock_github_client):
    """Development Agent 인스턴스 (저장소 클론 대신 고정된 구조 요약을 돌려준다)"""
    agent = DevelopmentAgent(mock_llm_client, mock_github_client)
    agent._overview_for = lambda owner, name, token: "### 파일 목록\nindex.html\nsrc/api/http.ts"
    return agent


class TestDevelopmentAgent:
    """DevelopmentAgent 테스트"""

    def test_agent_initialization(self, mock_llm_client, mock_github_client):
        """에이전트 초기화 테스트"""
        agent = DevelopmentAgent(mock_llm_client, mock_github_client)

        assert agent.llm is mock_llm_client
        assert agent.github is mock_github_client
        assert agent.workspace is not None

    @pytest.mark.asyncio
    async def test_execute_with_valid_repo(self, development_agent):
        """유효한 저장소로 작업 실행"""
        # Given
        task = {
            "issue_number": 1,
            "repo": "test/repo",
            "previous_results": {}
        }

        # When
        result = await development_agent.execute(task)

        # Then
        assert result["status"] == "error"

    @pytest.mark.asyncio
    async def test_execute_with_invalid_repo_format(self, development_agent):
        """잘못된 저장소 형식으로 작업 실행"""
        # Given
        task = {
            "issue_number": 1,
            "repo": "invalid-repo",
            "previous_results": {}
        }

        # When
        result = await development_agent.execute(task)

        # Then
        assert result["status"] == "error"
        assert "형식" in result["message"]

    @pytest.mark.asyncio
    async def test_execute_with_missing_repo(self, development_agent):
        """저장소 정보 없이 작업 실행"""
        # Given
        task = {
            "issue_number": 1,
            "previous_results": {}
        }

        # When
        result = await development_agent.execute(task)

        # Then
        assert result["status"] == "error"
        assert "정보" in result["message"]

    @pytest.mark.asyncio
    async def test_execute_with_incomplete_data(self, development_agent):
        """데이터 불완전으로 작업 실행"""
        # Given
        task = {
            "issue_number": 1,
            "repo": "test/repo"
        }

        # When
        result = await development_agent.execute(task)

        # Then
        assert result["status"] == "error"

    @pytest.mark.asyncio
    async def test_execute_with_zero_issue_number(self, development_agent):
        """이슈 번호 1로 작업 실행"""
        # Given
        task = {
            "issue_number": 1,
            "repo": "test/repo",
            "previous_results": {}
        }

        # When
        result = await development_agent.execute(task)

        # Then
        assert result["status"] == "error"


class TestDevelopmentDelivery:
    """PR 생성 결과와 PR 수정 라운드"""

    @pytest.mark.asyncio
    async def test_execute_returns_pr_number_and_does_not_move_stage(self, development_agent, mock_github_client):
        """PR을 올리면 번호를 돌려주고, 단계 라벨은 병합된 뒤에 서버가 옮기므로 여기서는 옮기지 않는다"""
        mock_github_client.create_pr = Mock(return_value={"number": 42, "url": "https://x/pull/42"})
        with patch.object(development_agent, "_publish", return_value=["test.py"]):
            result = await development_agent.execute({"issue_number": 1, "repo": "test/repo"})

        assert result["status"] == "success"
        assert result["data"]["pr_number"] == 42
        assert result["data"]["branch"].startswith("agent/issue-1-")
        mock_github_client.replace_label_group.assert_not_called()

    @pytest.mark.asyncio
    async def test_execute_reports_error_when_pr_creation_fails(self, development_agent, mock_github_client):
        mock_github_client.create_pr = Mock(side_effect=Exception("422"))
        with patch.object(development_agent, "_publish", return_value=["test.py"]):
            result = await development_agent.execute({"issue_number": 1, "repo": "test/repo"})
        assert result["status"] == "error"
        assert "PR 생성 실패" in result["message"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("previous_results", [None, {"planning": {"message": "기획 완료"}}])
    async def test_모델에_보내는_메시지의_content는_문자열이다(self, development_agent, mock_github_client, previous_results):
        """프롬프트가 튜플이면 content가 배열이 되어 LM Studio가 400으로 거부하고, 이전 결과가 있으면 튜플이 글자 그대로 들어간다"""
        mock_github_client.create_pr = Mock(return_value={"number": 42, "url": "https://x/pull/42"})
        with patch.object(development_agent, "_publish", return_value=["test.py"]):
            await development_agent.execute(
                {"issue_number": 1, "repo": "test/repo", "previous_results": previous_results}
            )

        messages = development_agent.llm.chat.call_args.args[0]
        for message in messages:
            assert isinstance(message["content"], str)
        user = messages[1]["content"]
        assert "('" not in user and ",)" not in user

    @pytest.mark.asyncio
    async def test_fix_pull_request_applies_changes_to_existing_branch(self, development_agent, tmp_path):
        """지적과 CI 실패를 프롬프트에 넣어 고치고 같은 브랜치에 푸시한다"""
        (tmp_path / "a.py").write_text("x = 1\n")
        with patch.object(development_agent, "_checkout_for_fix", return_value=tmp_path), \
             patch.object(development_agent, "_publish", return_value=["a.py"]) as publish:
            ok = await development_agent.fix_pull_request(
                "test/repo", "agent/issue-1-x", 1,
                ["test: 1 failed"], [{"id": 1, "path": "a.py", "line": 1, "body": "상수를 이름 있는 값으로"}],
            )

        assert ok is True
        prompt = development_agent.llm.chat.call_args.args[0][1]["content"]
        assert "test: 1 failed" in prompt and "상수를 이름 있는 값으로" in prompt and "x = 1" in prompt
        assert publish.call_args.args[3] == "agent/issue-1-x"
        assert publish.call_args.args[6] is True  # 기존 브랜치를 이어서 고침

    @pytest.mark.asyncio
    async def test_fix_pull_request_returns_false_without_changes(self, development_agent, tmp_path):
        development_agent.llm.chat = AsyncMock(return_value="고칠 게 없습니다")
        with patch.object(development_agent, "_checkout_for_fix", return_value=tmp_path), \
             patch.object(development_agent, "_publish") as publish:
            ok = await development_agent.fix_pull_request("test/repo", "b", 1, ["x"], [])
        assert ok is False
        publish.assert_not_called()

    def test_read_files_skips_paths_outside_the_repo(self, development_agent, tmp_path):
        (tmp_path / "a.txt").write_text("안")
        outside = tmp_path.parent / "secret.txt"
        outside.write_text("비밀")
        text = development_agent._read_files(tmp_path, ["a.txt", "../secret.txt", "없는파일"])
        assert "안" in text and "비밀" not in text


class TestCiBootstrapPrompt:
    @pytest.mark.asyncio
    async def test_ci_request_includes_project_files(self, development_agent, tmp_path):
        """CI 구축 요청이면 모델이 명령을 지어내지 않도록 설정 파일과 파일 목록을 프롬프트에 넣는다"""
        from delivery import NO_CI_REQUEST
        (tmp_path / "package.json").write_text('{"scripts": {"build": "vite build"}}')
        with patch.object(development_agent, "_checkout_for_fix", return_value=tmp_path), \
             patch.object(development_agent, "_publish", return_value=[".github/workflows/ci.yml"]):
            ok = await development_agent.fix_pull_request("test/repo", "b", 1, [NO_CI_REQUEST], [])
        assert ok is True
        prompt = development_agent.llm.chat.call_args.args[0][1]["content"]
        assert ".github/workflows/ci.yml" in prompt and "vite build" in prompt and "저장소 구조와 설정 파일" in prompt


@pytest.mark.asyncio
async def test_first_development_prompt_includes_repo_structure(development_agent, mock_github_client):
    """첫 개발 때도 저장소 구조를 보여 줘 진입점 같은 필수 파일을 빠뜨리지 않게 한다"""
    from unittest.mock import AsyncMock, patch
    mock_github_client.get_issue.return_value = {"number": 1, "title": "시작", "body": "본문", "labels": []}
    mock_github_client.get_agents_md.return_value = ""
    development_agent.llm.chat = AsyncMock(return_value="")
    with patch.object(development_agent, "_publish", return_value=[]):
        await development_agent.execute({"repo": "o/r", "issue_number": 1})
    user = development_agent.llm.chat.call_args[0][0][1]["content"]
    assert "현재 저장소 구조와 설정 파일" in user and "src/api/http.ts" in user


def test_issue_context_gives_full_plan_design_and_rework_reasons():
    """개발 프롬프트용 문맥: 최신 기획·디자인 문서 전문과 모든 재작업 사유 (결과 객체의 "완료" 한 줄이 아니라)"""
    comments = [
        {"body": "## 📋 설계 문서\n\n옛 설계"},
        {"body": "## 📋 설계 문서\n\n" + "새 설계 " * 200},
        {"body": "## 🎨 디자인 문서\n\n버튼은 초록"},
        {"body": "## ↩️ 대기로 이동\n\n...\n\n**사유:** 검색이 안 됩니다"},
        {"body": "🚚 진행 안내"},
    ]
    text = DevelopmentAgent._issue_context(comments)
    assert "새 설계" in text and "옛 설계" not in text
    assert "버튼은 초록" in text
    assert "- 검색이 안 됩니다" in text and "반드시 반영" in text
    assert DevelopmentAgent._issue_context([]) == ""


@pytest.mark.asyncio
async def test_screen_task_is_not_reviewed_per_task(development_agent, mock_github_client):
    """디자인 검수는 작업마다 하지 않는다 (ROADMAP이 끝난 뒤 한 번): 디자인 지시가 있어도 PR까지 바로 간다"""
    mock_github_client.get_comments = Mock(return_value=[{"body": "## 🎨 디자인 문서\n\n카드 3열"}])
    mock_github_client.create_pr = Mock(return_value={"number": 9, "url": "u"})
    publish = AsyncMock(return_value=["src/List.tsx"])
    with patch("agent_runner.enabled", return_value=True), patch.object(development_agent, "_publish", publish):
        result = await development_agent.execute({"issue_number": 3, "repo": "test/repo"})
    assert result["status"] == "success" and publish.await_count == 1


AGENTS_WITH_REF = "## 5. 기능\n- **디자인 레퍼런스**:\n  - https://ref.example/\n- **배포**: 나중에\n"


def _screen_setup(gh, title):
    gh.get_issue = Mock(return_value={"title": title, "body": "본문"})
    gh.get_agents_md = Mock(return_value=AGENTS_WITH_REF)
    gh.create_pr = Mock(return_value={"number": 9, "url": "u"})


@pytest.mark.asyncio
async def test_screen_task_captures_reference_and_runs_with_browser(development_agent, mock_github_client):
    """화면 작업은 레퍼런스 URL을 직접 열어 전체 레이아웃을 캡처·분석하라는 지시와 브라우저 역할로 개발한다 (v2.0.0)"""
    _screen_setup(mock_github_client, "메인 화면: 테이프 진열")
    publish = AsyncMock(return_value=["a.ts"])
    with patch("agent_runner.enabled", return_value=True), patch.object(development_agent, "_publish", publish):
        result = await development_agent.execute({"issue_number": 3, "repo": "test/repo"})
    assert result["status"] == "success"
    task = publish.await_args.args[8]
    assert "https://ref.example/" in task and "fullPage" in task and "구조를 분석" in task
    assert publish.await_args.kwargs["role"] == "screen"


@pytest.mark.asyncio
async def test_non_screen_task_has_no_reference_step(development_agent, mock_github_client):
    _screen_setup(mock_github_client, "외부 연동: TMDB 수집")
    publish = AsyncMock(return_value=["a.ts"])
    with patch("agent_runner.enabled", return_value=True), patch.object(development_agent, "_publish", publish):
        await development_agent.execute({"issue_number": 3, "repo": "test/repo"})
    assert "https://ref.example/" not in publish.await_args.args[8]
    assert publish.await_args.kwargs["role"] == "developer"


@pytest.mark.asyncio
async def test_screen_task_stops_when_browser_image_is_missing(development_agent, mock_github_client, monkeypatch):
    """레퍼런스를 보는 것이 화면 작업의 핵심이라, 브라우저 이미지가 없으면 레퍼런스 없이 진행하지 않고 멈춘다 (대표 결정)"""
    monkeypatch.setenv("AGENT_RUNNER", "1")
    _screen_setup(mock_github_client, "메인 화면: 테이프 진열")
    publish = AsyncMock(return_value=["a.ts"])
    with patch("agent_runner.enabled", side_effect=lambda role="developer": role != "screen"), \
         patch("agent_runner.problems", return_value=["실행 이미지 `pixelcorp-designer`가 없어요"]), \
         patch("mac_notify.notify"), patch.object(development_agent, "_publish", publish):
        result = await development_agent.execute({"issue_number": 3, "repo": "test/repo"})
    assert result["status"] == "error" and "pixelcorp-designer" in result["message"]
    publish.assert_not_called()


def test_agent_task_gives_overview_and_speed_rules():
    task = DevelopmentAgent._agent_task(9, {"title": "기반 설정", "body": "본문"}, "", "### 파일 목록\npackage.json")
    assert "### 파일 목록" in task and "다시 읽지 마세요" in task and "node_modules" in task
    # ROADMAP 상태는 서버가 바꾸므로 모델에게 시키지 않는다
    assert "서버가 바꾸니 건드리지 마세요" in task and "상태를 완료로 바꾸세요" not in task
    # 시작할 때 인수인계를 읽고, 끝낼 때 꼭 갱신한다
    assert "인수인계를 믿고" in task and "꼭 갱신하세요" in task
    # 화면 테스트(E2E)는 직접 돌리지 않고 CI에 맡긴다 (wavve-copy-5 #9: webServer 120초 시간 초과로 두 번 헛돌았다)
    assert "E2E" in task and "CI에 맡기세요" in task


def test_server_marks_roadmap_row_done(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "ROADMAP.md").write_text("| 작업 | 상태 |\n|---|---|\n| 기반 설정 | TODO |\n", encoding="utf-8")
    assert DevelopmentAgent._mark_roadmap(tmp_path, "기반 설정") == ["docs/ROADMAP.md"]
    assert "| 기반 설정 | DONE |" in (tmp_path / "docs" / "ROADMAP.md").read_text(encoding="utf-8")
    assert DevelopmentAgent._mark_roadmap(tmp_path, "없는 작업") == []


@pytest.mark.asyncio
async def test_merge_conflicts_are_handed_to_the_agent(development_agent, tmp_path):
    """합칠 때 충돌한 파일은 개발 지시에 붙여 양쪽 변경을 모두 살려 해결하게 한다"""
    development_agent.workspace = Mock(merge_default=Mock(return_value=["index.html"]))
    run_agent = AsyncMock(return_value=["index.html"])
    with patch.object(development_agent, "_prepare_branch", return_value=tmp_path), \
         patch.object(development_agent, "_run_agent", run_agent), \
         patch.object(development_agent, "_check_and_fix", AsyncMock(side_effect=lambda p, c, *a: c)):
        await development_agent._publish("o", "r", "t", "agent/issue-3-x", [], "feat: x", True, "", "작업 지시",
                                         merge_default=True)
    task = run_agent.await_args.args[1]
    assert task.startswith("작업 지시") and "index.html" in task and "<<<<<<<" in task


@pytest.mark.asyncio
async def test_conflict_request_merges_default_branch_for_the_agent(development_agent, tmp_path):
    """PR이 기본 브랜치와 충돌하면 PR 브랜치에 기본 브랜치를 합치고 에이전트가 충돌을 해결한다 (잠금 파일 지름길은 쓰지 않음)"""
    from delivery import CONFLICT_REQUEST
    with patch.object(development_agent, "_checkout_for_fix", return_value=tmp_path), \
         patch("agents.development.refresh_lockfile", return_value=True) as lockfile, \
         patch("agent_runner.enabled", return_value=True), \
         patch.object(development_agent, "_publish", AsyncMock(return_value=["index.html"])) as publish:
        ok = await development_agent.fix_pull_request("test/repo", "b", 1, [CONFLICT_REQUEST], [])
    assert ok is True
    lockfile.assert_not_called()
    assert publish.await_args.kwargs["merge_default"] is True


@pytest.mark.asyncio
async def test_PR_수정이_실패하면_이유를_이슈에_남긴다(development_agent, mock_github_client, tmp_path):
    """멈춤 코멘트만으로는 왜 못 고쳤는지 알 수 없어 서버 로그를 뒤져야 했다 (wavve-copy-4 #9)"""
    mock_github_client.get_issue = Mock(return_value={"title": "기반 설정", "body": "본문"})
    mock_github_client.add_comment = Mock()
    with patch.object(development_agent, "_checkout_for_fix", return_value=tmp_path), \
         patch("agents.development.refresh_lockfile", return_value=False), \
         patch("agent_runner.enabled", return_value=True), \
         patch.object(development_agent, "_publish", AsyncMock(side_effect=RuntimeError("바뀐 것이 없어요: 테스트"))):
        assert await development_agent.fix_pull_request("test/repo", "b", 1, ["린트 실패"], []) is False
    body = mock_github_client.add_comment.call_args.args[2]
    assert "수정하지 못했어요" in body and "바뀐 것이 없어요: 테스트" in body


@pytest.mark.asyncio
async def test_conflict_request_without_agent_fails(development_agent, tmp_path):
    """옛 방식(에이전트 없음)은 충돌을 풀 수 없어 실패로 돌려준다 (PR 감시가 멈추고 알림)"""
    from delivery import CONFLICT_REQUEST
    with patch.object(development_agent, "_checkout_for_fix", return_value=tmp_path), \
         patch("agent_runner.enabled", return_value=False), \
         patch.object(development_agent, "_publish", AsyncMock()) as publish:
        assert await development_agent.fix_pull_request("test/repo", "b", 1, [CONFLICT_REQUEST], []) is False
    publish.assert_not_called()


@pytest.mark.asyncio
async def test_agent_runs_even_if_package_json_has_conflict_markers(development_agent, tmp_path):
    """충돌 표시가 남은 package.json도 에이전트가 고칠 수 있게 실행한다 (리허설: JSON 오류로 충돌 해결이 바로 실패)"""
    (tmp_path / "package.json").write_text('{\n<<<<<<< HEAD\n  "name": "a"\n=======\n  "name": "b"\n>>>>>>> main\n}\n')
    run = Mock(return_value=Mock(ok=True, changed=["package.json"]))
    with patch("agent_runner.run", run):
        assert await development_agent._run_agent(tmp_path, "검사: {checks}") == ["package.json"]
    assert "저장소의 검사 스크립트" in run.call_args.args[1]


def _git_repo(path):
    """워크플로가 있는 작은 git 저장소"""
    import subprocess
    (path / ".github/workflows").mkdir(parents=True)
    (path / ".github/workflows/ci.yml").write_text("name: CI\n")
    (path / "README.md").write_text("old\n")
    for cmd in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"]):
        subprocess.run(["git", *cmd], cwd=path, check=True)


@pytest.mark.asyncio
async def test_agent_workflow_changes_are_reverted_unless_ci_task(development_agent, tmp_path):
    """CI와 상관없는 작업에서 에이전트가 고친 워크플로는 커밋 전에 되돌린다 (test-web #5: ROADMAP 작업이 ci.yml을 깨뜨려 멈춤)"""
    _git_repo(tmp_path)

    async def run_agent(repo_path, *a, **k):
        (repo_path / ".github/workflows/ci.yml").write_text("broken\n")
        (repo_path / ".github/workflows/new.yml").write_text("new\n")
        (repo_path / "README.md").write_text("new\n")
        return [".github/workflows/ci.yml", ".github/workflows/new.yml", "README.md"]

    development_agent.workspace = Mock()
    with patch.object(development_agent, "_prepare_branch", return_value=tmp_path), \
         patch.object(development_agent, "_run_agent", run_agent), \
         patch.object(development_agent, "_check_and_fix", AsyncMock(side_effect=lambda p, c, *a: c)):
        changed = await development_agent._publish("o", "r", "t", "b", [], "feat: x", False, "", "작업 지시")
    assert changed == ["README.md"]
    assert (tmp_path / ".github/workflows/ci.yml").read_text() == "name: CI\n"
    assert not (tmp_path / ".github/workflows/new.yml").exists()


@pytest.mark.asyncio
async def test_ci_task_may_change_workflows(development_agent, tmp_path):
    """CI를 만들거나 고치는 작업은 워크플로를 바꿀 수 있다"""
    _git_repo(tmp_path)

    async def run_agent(repo_path, *a, **k):
        (repo_path / ".github/workflows/ci.yml").write_text("fixed\n")
        return [".github/workflows/ci.yml"]

    development_agent.workspace = Mock()
    with patch.object(development_agent, "_prepare_branch", return_value=tmp_path), \
         patch.object(development_agent, "_run_agent", run_agent), \
         patch.object(development_agent, "_check_and_fix", AsyncMock(side_effect=lambda p, c, *a: c)):
        changed = await development_agent._publish("o", "r", "t", "b", [], "fix: x", False, "", "작업 지시",
                                                   allow_workflows=True)
    assert changed == [".github/workflows/ci.yml"]
    assert (tmp_path / ".github/workflows/ci.yml").read_text() == "fixed\n"


def _design_repo(path, prettier: bool):
    """서버가 고정한 디자인 기준 파일이 있는 작은 git 저장소 (prettier=True면 Prettier를 쓰는 저장소)"""
    import subprocess
    (path / "docs/design").mkdir(parents=True)
    (path / "docs/DESIGN.md").write_text("# 디자인\n")
    (path / "docs/design/reference.json").write_text('{"a":1}\n')
    (path / "package.json").write_text('{"devDependencies": {"prettier": "^3"}}\n' if prettier else '{}\n')
    for cmd in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"]):
        subprocess.run(["git", *cmd], cwd=path, check=True)


@pytest.mark.asyncio
async def test_보호_파일은_푸시_전_검사보다_먼저_되돌린다(development_agent, tmp_path):
    """검사가 실제로 푸시할 코드를 봐야 한다 (wavve-copy-4 #9: 되돌리기 전에 검사해 통과했지만 CI는 실패)"""
    _design_repo(tmp_path, prettier=False)
    seen = {}

    async def run_agent(repo_path, *a, **k):
        (repo_path / "docs/DESIGN.md").write_text("# 서식을 고침\n")
        (repo_path / "app.ts").write_text("x\n")
        return ["docs/DESIGN.md", "app.ts"]

    async def check(repo_path, changed, *a):
        seen["design"] = (repo_path / "docs/DESIGN.md").read_text()
        return changed

    development_agent.workspace = Mock()
    with patch.object(development_agent, "_prepare_branch", return_value=tmp_path), \
         patch.object(development_agent, "_run_agent", run_agent), \
         patch.object(development_agent, "_check_and_fix", check):
        changed = await development_agent._publish("o", "r", "t", "b", [], "feat: x", False, "", "작업 지시")
    assert seen["design"] == "# 디자인\n"
    assert changed == ["app.ts"]


@pytest.mark.asyncio
async def test_Prettier를_쓰면_보호_파일을_서식_검사에서_뺀다(development_agent, tmp_path):
    """서버가 고정한 파일은 아무도 고칠 수 없으니 서식 검사가 보지 않게 한다 (wavve-copy-4 #9: prettier --check가 DESIGN.md에서 실패해 멈춤)"""
    _design_repo(tmp_path, prettier=True)

    async def run_agent(repo_path, *a, **k):
        (repo_path / "app.ts").write_text("x\n")
        return ["app.ts"]

    development_agent.workspace = Mock()
    with patch.object(development_agent, "_prepare_branch", return_value=tmp_path), \
         patch.object(development_agent, "_run_agent", run_agent), \
         patch.object(development_agent, "_check_and_fix", AsyncMock(side_effect=lambda p, c, *a: c)):
        changed = await development_agent._publish("o", "r", "t", "b", [], "feat: x", False, "", "작업 지시")
    ignore = (tmp_path / ".prettierignore").read_text().splitlines()
    assert "docs/DESIGN.md" in ignore and "docs/design/" in ignore
    assert ".prettierignore" in changed


@pytest.mark.asyncio
async def test_보호_파일만_바꿨으면_커밋하지_않고_이유를_알린다(development_agent, tmp_path):
    """되돌리고 나서 바뀐 것이 없으면 git 오류(nothing to commit) 대신 이유가 분명한 실패로 돌려준다"""
    _design_repo(tmp_path, prettier=False)

    async def run_agent(repo_path, *a, **k):
        (repo_path / "docs/DESIGN.md").write_text("# 서식을 고침\n")
        return ["docs/DESIGN.md"]

    development_agent.workspace = Mock()
    with patch.object(development_agent, "_prepare_branch", return_value=tmp_path), \
         patch.object(development_agent, "_run_agent", run_agent), \
         patch.object(development_agent, "_check_and_fix", AsyncMock(side_effect=lambda p, c, *a: c)):
        with pytest.raises(RuntimeError, match="바꿀 수 없는 파일"):
            await development_agent._publish("o", "r", "t", "b", [], "fix: x", True, "", "작업 지시")
    development_agent.workspace.commit_changes.assert_not_called()


def test_agent_tasks_forbid_workflow_changes():
    """개발·PR 수정 지시 모두 워크플로를 바꾸지 말라고 알린다"""
    issue = {"title": "x", "body": ""}
    assert ".github/workflows" in DevelopmentAgent._agent_task(1, issue, "")
    assert ".github/workflows" in DevelopmentAgent._agent_fix_task(1, issue, ["lint 실패"], [])


@pytest.mark.asyncio
async def test_development_stops_instead_of_falling_back_when_runner_is_down(development_agent, mock_github_client, monkeypatch):
    """실행기를 못 쓰면 옛 방식(파일 전체를 한 번에 씀)으로 조용히 넘어가지 않고 멈춘다 (test-web·test-2: Colima가 꺼진 채 옛 방식으로 돌았다)"""
    monkeypatch.setenv("AGENT_RUNNER", "1")
    _screen_setup(mock_github_client, "README 제목 수정")
    publish = AsyncMock(return_value=["a.ts"])
    with patch("agent_runner.enabled", return_value=False), \
         patch("agent_runner.problems", return_value=["Docker(Colima)에 연결할 수 없어요"]), \
         patch("mac_notify.notify"), patch.object(development_agent, "_publish", publish):
        result = await development_agent.execute({"issue_number": 3, "repo": "test/repo"})
    assert result["status"] == "error" and "Docker" in result["message"]
    publish.assert_not_called()


@pytest.mark.asyncio
async def test_pr_fix_stops_instead_of_falling_back_when_runner_is_down(development_agent, monkeypatch, tmp_path):
    """PR 수정도 실행기를 못 쓰면 옛 방식으로 고치지 않고 실패로 돌려준다 (PR 감시가 멈추고 알림)"""
    monkeypatch.setenv("AGENT_RUNNER", "1")
    development_agent.gh = AsyncMock(return_value={"title": "x", "body": ""})
    with patch.object(development_agent, "_checkout_for_fix", return_value=tmp_path), \
         patch("agents.development.refresh_lockfile", return_value=False), \
         patch("agent_runner.enabled", return_value=False), \
         patch("agent_runner.problems", return_value=["Docker(Colima)에 연결할 수 없어요"]), \
         patch("mac_notify.notify"), patch.object(development_agent, "_ask", AsyncMock()) as ask:
        assert await development_agent.fix_pull_request("o/r", "b", 3, ["lint 실패"], []) is False
    ask.assert_not_called()


@pytest.mark.asyncio
async def test_docs_task_keeps_only_markdown_changes(development_agent, tmp_path):
    """문서 작업(프로젝트 설정 문서)은 .md 변경만 남긴다 (test-web #5: ROADMAP 작업이 package.json·.node-version까지 바꿨다)"""
    _git_repo(tmp_path)
    (tmp_path / "package.json").write_text("{}\n")
    import subprocess
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "pkg"], cwd=tmp_path, check=True)

    async def run_agent(repo_path, *a, **k):
        (repo_path / "package.json").write_text('{"x": 1}\n')
        (repo_path / ".node-version").write_text("22\n")
        (repo_path / "docs").mkdir()
        (repo_path / "docs/ROADMAP.md").write_text("# 계획\n")
        (repo_path / "README.md").write_text("new\n")
        return ["package.json", ".node-version", "docs/ROADMAP.md", "README.md"]

    development_agent.workspace = Mock()
    with patch.object(development_agent, "_prepare_branch", return_value=tmp_path), \
         patch.object(development_agent, "_run_agent", run_agent), \
         patch.object(development_agent, "_check_and_fix", AsyncMock(side_effect=lambda p, c, *a: c)):
        changed = await development_agent._publish("o", "r", "t", "b", [], "docs: x", False, "", "작업 지시", docs_only=True)
    assert sorted(changed) == ["README.md", "docs/ROADMAP.md"]
    assert (tmp_path / "package.json").read_text() == "{}\n"
    assert not (tmp_path / ".node-version").exists()


@pytest.mark.asyncio
async def test_pr_fix_of_project_docs_issue_keeps_only_markdown(development_agent, tmp_path):
    """프로젝트 설정 문서 이슈의 PR 수정도 .md 변경만 남긴다"""
    development_agent.gh = AsyncMock(return_value={"title": "[프로젝트 설정] 전체 작업 계획 작성 (ROADMAP)", "body": "<!-- onboarding:2 -->"})
    with patch.object(development_agent, "_checkout_for_fix", return_value=tmp_path), \
         patch("agents.development.refresh_lockfile", return_value=False), \
         patch("agent_runner.enabled", return_value=True), \
         patch.object(development_agent, "_publish", AsyncMock(return_value=["docs/ROADMAP.md"])) as publish:
        assert await development_agent.fix_pull_request("o/r", "b", 5, ["lint 실패"], []) is True
    assert publish.await_args.kwargs["docs_only"] is True


@pytest.mark.asyncio
async def test_시간_초과로_끝난_수정은_버리지_않고_검사_고치기로_넘긴다(development_agent, tmp_path):
    """재테스트 #9: 시간 초과 뒤 검사 실패면 앞서 고친 것까지 전부 버렸다. 이제 변경을 남기고 검사는 _check_and_fix가 한 번만 돌린다"""
    timed_out = Mock(ok=False, changed=["a.ts"], timed_out=True, summary="시간 초과", result="")
    check = Mock(return_value=(False, "lint 실패"))
    with patch("agent_runner.run", Mock(return_value=timed_out)), \
         patch("local_check.enabled", return_value=True), \
         patch("local_check.run", check):
        assert await development_agent._run_agent(tmp_path, "고쳐", time_limit=1200) == ["a.ts"]
    check.assert_not_called()


@pytest.mark.asyncio
async def test_검사_실패_고치기는_짧은_지시와_20분_한도로_돌린다(development_agent, tmp_path):
    """재테스트 #9: 고치기 회차가 처음 작업 지시 전체를 다시 받아 문서를 다시 읽고 40분 한도로 32분을 썼다"""
    from agents.development import FIX_TIME_LIMIT
    development_agent._last_result = "로그인 화면을 만들었습니다"
    development_agent._run_agent = AsyncMock(return_value=["a.ts"])
    with patch("local_check.enabled", return_value=True), \
         patch("agents.development.refresh_lockfile", return_value=False), \
         patch("local_check.run", side_effect=[(False, "### lint\nerror in a.ts"), (True, "")]), \
         patch("local_check.fix_known_failure", return_value=""), \
         patch("agents.development.subprocess.run", return_value=Mock(stdout=" a.ts | 3 ++-\n")):
        await development_agent._check_and_fix(tmp_path, ["a.ts"], "", "## 작업: 긴 처음 지시 " + "x" * 5000)
    retry = development_agent._run_agent.await_args.args[1]
    assert "긴 처음 지시" not in retry
    assert "error in a.ts" in retry and "a.ts | 3" in retry and "로그인 화면을 만들었습니다" in retry
    assert "{checks}" in retry and "E2E" in retry and "curl" in retry
    assert development_agent._run_agent.await_args.kwargs["time_limit"] == FIX_TIME_LIMIT == 1200


@pytest.mark.asyncio
async def test_두_번째_고치기_회차도_원래_작업_요약을_받는다(development_agent, tmp_path):
    """첫 고치기 회차의 요약이 _last_result를 덮어써 두 번째 회차가 원래 작업 요약을 잃었다"""
    development_agent._last_result = "로그인 화면을 만들었습니다"

    async def run(path, task, *a, **k):
        development_agent._last_result = "lint 하나 고침"
        return ["a.ts"]

    development_agent._run_agent = AsyncMock(side_effect=run)
    with patch("local_check.enabled", return_value=True), \
         patch("agents.development.refresh_lockfile", return_value=False), \
         patch("local_check.run", side_effect=[(False, "lint"), (False, "lint"), (True, "")]), \
         patch("local_check.fix_known_failure", return_value=""), \
         patch("agents.development.subprocess.run", return_value=Mock(stdout="")):
        await development_agent._check_and_fix(tmp_path, ["a.ts"], "", "작업")
    second = development_agent._run_agent.await_args_list[1].args[1]
    assert "로그인 화면을 만들었습니다" in second and "lint 하나 고침" not in second


@pytest.mark.asyncio
async def test_시간_초과한_PR_수정이_끝내_검사에_실패하면_버리고_실패로_돌려준다(development_agent, tmp_path):
    """시간 초과 뒤 고치기 회차까지 검사에 실패한 PR 수정을 그대로 푸시하고 성공으로 돌려줬다"""
    development_agent._last_timed_out = True
    development_agent._run_agent = AsyncMock(return_value=["a.ts"])
    with patch("local_check.enabled", return_value=True), \
         patch("agents.development.refresh_lockfile", return_value=False), \
         patch("local_check.run", return_value=(False, "lint")), \
         patch("local_check.fix_known_failure", return_value=""), \
         patch("agents.development.subprocess.run", return_value=Mock(stdout="")), \
         patch.object(development_agent, "_revert_paths") as revert:
        with pytest.raises(RuntimeError, match="버렸"):
            await development_agent._check_and_fix(tmp_path, ["a.ts"], "", "작업", True)
    revert.assert_called_once()


@pytest.mark.asyncio
async def test_PR_수정만_시간_초과면_검사_실패를_엄격히_본다(development_agent, tmp_path):
    """첫 구현은 시간 초과여도 변경을 남겨 고치기로 넘기고, PR 수정은 끝내 실패하면 버린다"""
    development_agent.workspace = Mock()
    development_agent._prepare_branch = Mock(return_value=tmp_path)

    async def timed_out_run(*a, **k):
        development_agent._last_timed_out = True
        return ["a.ts"]

    development_agent._run_agent = AsyncMock(side_effect=timed_out_run)
    check = AsyncMock(side_effect=lambda p, c, *a: c)
    with patch.object(development_agent, "_keep_in_scope", side_effect=lambda p, c, *a: c), \
         patch.object(development_agent, "_check_and_fix", check):
        await development_agent._publish("o", "r", "t", "b", [], "fix: x", True, "", "고쳐", discard_on_timeout=True)
        assert check.await_args.args[4] is True
        await development_agent._publish("o", "r", "t", "b", [], "feat: x", False, "", "만들어")
        assert check.await_args.args[4] is False


@pytest.mark.asyncio
async def test_자동_QA_실패는_기본_브랜치에서_새_브랜치로_고쳐_PR을_올린다(development_agent):
    development_agent.github.get_issue = Mock(return_value={"title": "로그인", "body": "본문", "state": "open", "labels": []})
    development_agent.github.default_branch = Mock(return_value="main")
    development_agent.github.create_pr = Mock(return_value={"number": 12, "url": "u"})
    development_agent.project_rules = AsyncMock(return_value="")
    with patch("agent_runner.enabled", return_value=True), \
         patch.object(development_agent, "_publish", AsyncMock(return_value=["a.ts"])) as publish:
        result = await development_agent.fix_main_ci("o/r", 3, ["test: 2 failed"])
    args, kwargs = publish.await_args.args, publish.await_args.kwargs
    # 기본 브랜치에서 새 브랜치를 만들고(existing=False) PR 수정 지시로 고친다
    assert args[6] is False and "test: 2 failed" in args[8] and kwargs["discard_on_timeout"] is True
    assert result["status"] == "success" and result["data"]["pr_number"] == 12
    assert development_agent.github.create_pr.call_args.kwargs["head"] == args[3]


def test_PR_수정_지시도_E2E는_CI에_맡기고_E2E_실패를_고칠_때만_한_번_돌린다():
    issue = {"title": "목록", "body": ""}
    task = DevelopmentAgent._agent_fix_task(1, issue, ["lint 실패"], [])
    assert "CI에 맡기세요" in task and "curl" in task
    task = DevelopmentAgent._agent_fix_task(1, issue, ["e2e: Playwright 테스트 실패"], [])
    assert "한 번만" in task and "CI에 맡기세요" not in task


def test_작업_지시는_셸로_웹_문서를_찾지_말라고_한다():
    task = DevelopmentAgent._agent_task(9, {"title": "기반 설정", "body": ""}, "")
    assert "curl" in task


@pytest.mark.asyncio
async def test_제한_시간을_실행기에_넘긴다(development_agent, tmp_path):
    run = Mock(return_value=Mock(ok=True, changed=["a.ts"], timed_out=False))
    with patch("agent_runner.run", run):
        await development_agent._run_agent(tmp_path, "고쳐", time_limit=1200)
    assert run.call_args.kwargs.get("time_limit") == 1200


@pytest.mark.asyncio
async def test_PR_수정은_20분_제한으로_돌린다(development_agent, tmp_path):
    from agents.development import FIX_TIME_LIMIT
    assert FIX_TIME_LIMIT == 1200
    with patch.object(development_agent, "_checkout_for_fix", return_value=tmp_path), \
         patch("agent_runner.enabled", return_value=True), \
         patch.object(development_agent, "project_rules", AsyncMock(return_value="")), \
         patch.object(development_agent, "_publish", AsyncMock()) as publish:
        assert await development_agent.fix_pull_request("test/repo", "b", 1, ["test: 1 failed"], []) is True
    assert publish.await_args.kwargs.get("time_limit") == FIX_TIME_LIMIT


@pytest.mark.asyncio
async def test_개발을_시작하면_개발_시작_표식을_남긴다(development_agent, mock_github_client):
    """기획서 뒤 앞 작업을 기다린 시간과 실제 개발 시간을 나눠 세려고 남긴다 (wavve-copy #11)"""
    from task_types import DEV_STARTED
    mock_github_client.get_issue = Mock(return_value={"title": "목록 화면", "body": "내용", "labels": []})
    with patch("agent_runner.enabled", return_value=False), patch("agent_runner.problems", return_value=["Docker 꺼짐"]), \
         patch.object(development_agent, "project_rules", AsyncMock(return_value="")):
        await development_agent.execute({"issue_number": 5, "repo": "o/r"})
    bodies = [c.args[2] for c in mock_github_client.add_comment.call_args_list]
    assert any(b.startswith(DEV_STARTED) for b in bodies)


@pytest.mark.asyncio
async def test_디자인_기준_파일은_어떤_작업도_바꾸지_못한다(development_agent, tmp_path):
    """wavve-copy #9가 docs/DESIGN.md의 레퍼런스 파랑을 보라로 고쳐 써 이후 화면이 모두 달라졌다 (2026-12-19 대표 결정: 기준 잠금)"""
    import subprocess
    (tmp_path / "docs/design").mkdir(parents=True)
    (tmp_path / "docs/DESIGN.md").write_text("파랑 #0050FF\n")
    (tmp_path / "docs/design/reference.json").write_text("{}\n")
    for cmd in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"]):
        subprocess.run(["git", *cmd], cwd=tmp_path, check=True)

    async def run_agent(repo_path, *a, **k):
        (repo_path / "docs/DESIGN.md").write_text("보라 #7B2FF7\n")
        (repo_path / "docs/design/reference.json").write_text('{"x": 1}\n')
        (repo_path / "tokens.css").write_text(":root{}\n")
        return ["docs/DESIGN.md", "docs/design/reference.json", "tokens.css"]

    development_agent.workspace = Mock()
    with patch.object(development_agent, "_prepare_branch", return_value=tmp_path), \
         patch.object(development_agent, "_run_agent", run_agent), \
         patch.object(development_agent, "_check_and_fix", AsyncMock(side_effect=lambda p, c, *a: c)):
        changed = await development_agent._publish("o", "r", "t", "b", [], "feat: x", False, "", "작업 지시")
    assert changed == ["tokens.css"]
    assert (tmp_path / "docs/DESIGN.md").read_text() == "파랑 #0050FF\n"


def test_화면_작업_지시에_레퍼런스_값과_디자인_QA를_알린다():
    task = DevelopmentAgent._agent_task(5, {"title": "메인: 헤더·배너", "body": ""}, "", "", ["https://www.wavve.com/"],
                                        ref_values="- 배경색 rgb(27, 27, 27)")
    assert "rgb(27, 27, 27)" in task and "디자인 QA" in task and "docs/design/" in task


def test_디자인_QA_차이는_레퍼런스와_다른_점으로_지시한다():
    import design_ref
    task = DevelopmentAgent._agent_fix_task(5, {"title": "메인", "body": ""}, [f"{design_ref.DESIGN_MARKER} 헤더 없음"], [])
    assert "레퍼런스와 다른 점" in task and "헤더 없음" in task and "- CI 실패:" not in task


def test_PR_본문은_지금_흐름대로_이슈가_닫히는_때를_안내한다():
    # 대표가 종료하는 QA 단계는 v3.0.0에 없어졌다: 병합 뒤 자동 QA가 통과하면 서버가 닫는다
    from agents.development import DevelopmentAgent
    agent = DevelopmentAgent.__new__(DevelopmentAgent)
    body = agent._pr_body(7, ["a.py"])
    assert body and "자동 QA" in body and "QA에서 대표" not in body


@pytest.mark.asyncio
async def test_PR_수정_실패_이유에서_토큰을_가린다(development_agent, mock_github_client, tmp_path, monkeypatch):
    """git 명령 오류에는 토큰이 든 주소가 섞일 수 있다: 이슈 코멘트로 토큰이 공개되면 안 된다 (CodeRabbit 지적)"""
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secret123")
    mock_github_client.get_issue = Mock(return_value={"title": "기반 설정", "body": "본문"})
    mock_github_client.add_comment = Mock()
    err = RuntimeError("명령 실패: git remote set-url origin https://x-access-token:ghp_secret123@github.com/o/r.git")
    with patch.object(development_agent, "_checkout_for_fix", return_value=tmp_path), \
         patch("agents.development.refresh_lockfile", return_value=False), \
         patch("agent_runner.enabled", return_value=True), \
         patch.object(development_agent, "_publish", AsyncMock(side_effect=err)):
        await development_agent.fix_pull_request("test/repo", "b", 1, ["린트 실패"], [])
    body = mock_github_client.add_comment.call_args.args[2]
    assert "ghp_secret123" not in body and "x-access-token" not in body


def test_prettierignore가_심볼릭_링크면_쓰지_않는다(tmp_path):
    """저장소에 링크로 올린 .prettierignore를 따라가 서버 권한으로 다른 파일을 고치면 안 된다 (CodeRabbit 지적)"""
    import design_ref
    (tmp_path / "package.json").write_text('{"devDependencies": {"prettier": "^3"}}')
    target = tmp_path / "outside.txt"
    target.write_text("원래\n")
    (tmp_path / ".prettierignore").symlink_to(target)
    assert design_ref.ignore_in_formatter(tmp_path) == []
    assert target.read_text() == "원래\n"


@pytest.mark.asyncio
async def test_실행기에_이슈_key를_넘겨_종료로_옮기면_멈출_수_있게_한다(development_agent, tmp_path):
    """orchestrator가 agent_runner.cancel("저장소#번호")로 돌던 실행기를 멈춘다"""
    development_agent.workspace = Mock()
    run = Mock(return_value=Mock(ok=True, changed=["a.ts"], result="", timed_out=False))
    with patch.object(development_agent, "_prepare_branch", return_value=tmp_path), \
         patch("agent_runner.run", run), \
         patch.object(development_agent, "_check_and_fix", AsyncMock(side_effect=lambda p, c, *a: c)):
        await development_agent._publish("o", "r", "t", "agent/issue-3-x", [], "feat: x", True, "", "작업 지시", key="o/r#3")
    assert run.call_args.kwargs.get("key") == "o/r#3"


@pytest.mark.asyncio
async def test_사전_비교_고치기는_짧은_지시로_준다(tmp_path):
    """처음 작업 지시 전체를 다시 주면 문서부터 다시 읽는다: 차이·바꾼 파일·앞 실행 요약만 준다"""
    import json
    from agents.development import DevelopmentAgent
    ref = {"background": "rgb(27, 27, 27)", "font": "Pretendard", "header_height": 74, "content_left": 100,
           "nav_count": 7, "nav_labels": ["예능"], "nav_icons": 2}
    (tmp_path / "docs" / "design").mkdir(parents=True)
    (tmp_path / "docs" / "design" / "reference.json").write_text(json.dumps({"desktop": ref}), encoding="utf-8")
    agent = DevelopmentAgent(Mock(), Mock())
    agent._last_result = "헤더를 만들었습니다"
    agent._run_agent = AsyncMock(return_value=["src/app/page.tsx"])
    agent._check_and_fix = AsyncMock(side_effect=lambda path, changed, *a, **k: changed)
    with patch("design_ref.capture_app", side_effect=[{**ref, "content_left": 20, "nav_count": 2}, dict(ref)]):
        await agent._design_self_check(tmp_path, ["a.tsx"], "목록 화면", "처음 작업 지시 전체", "", None)
    retry = agent._run_agent.await_args.args[1]
    assert "처음 작업 지시 전체" not in retry
    assert "git diff --stat" in retry and "헤더를 만들었습니다" in retry and "CI에 맡기세요" in retry
