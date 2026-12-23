"""저장소의 AGENTS.md를 모든 에이전트가 프로젝트 규칙으로 받는지 검증"""
import pytest
from unittest.mock import AsyncMock, Mock, patch
from github import GithubException

from agents.base import BaseAgent
from agents.development import DevelopmentAgent
from agents.kickoff_agent import KickoffAgent
from git_client.client import GitHubClient

RULES = "## 규칙\n- 반드시 한국어로 답한다\n- 버튼은 <button>을 쓴다"


def _github(rules=RULES):
    gh = Mock()
    gh.get_issue = Mock(return_value={"title": "버튼 추가", "body": "본문", "labels": []})
    gh.get_agents_md = Mock(return_value=rules)
    gh.add_comment = Mock()
    gh.replace_label_group = Mock()
    gh.get_comments = Mock(return_value=[])
    gh.open_agent_pull = Mock(return_value=None)
    gh.default_branch = Mock(return_value="main")
    return gh


def _system_messages(llm):
    """llm.chat이 받은 모든 호출의 system 메시지"""
    result = []
    for call in llm.chat.await_args_list:
        messages = call.args[0]
        assert isinstance(messages, list), "chat은 메시지 목록을 받아야 한다 (문자열 금지)"
        result.append(messages[0]["content"])
    return result


@pytest.mark.asyncio
async def test_kickoff_reads_repo_rules():
    """착수에서 개발자는 저장소 AGENTS.md를 규칙으로 받아 질문하고, 물을 것이 없으면 기획서 없이 개발로 넘긴다"""
    gh = _github()
    llm = Mock(chat=AsyncMock(return_value="NONE"))
    await KickoffAgent(llm, gh).execute({"repo": "o/r", "issue_number": 1})
    assert all(RULES in system for system in _system_messages(llm)) and llm.chat.await_count == 1
    gh.replace_label_group.assert_called_once_with("o/r", 1, "stage/", "stage/development")


@pytest.mark.asyncio
async def test_development_sends_message_list_with_rules():
    """개발 에이전트는 문자열이 아니라 메시지 목록으로 호출해야 하고(이전에는 문자열을 넘겨 실제 LLM에서 실패), 규칙을 포함한다"""
    llm = Mock(chat=AsyncMock(return_value="고칠 것 없음"))
    await DevelopmentAgent(llm, _github()).execute({"repo": "o/r", "issue_number": 1})
    assert RULES in _system_messages(llm)[0]


@pytest.mark.asyncio
async def test_fix_round_also_follows_rules(tmp_path):
    llm = Mock(chat=AsyncMock(return_value="없음"))
    agent = DevelopmentAgent(llm, _github())
    with patch.object(agent, "_checkout_for_fix", return_value=tmp_path):
        await agent.fix_pull_request("o/r", "b", 1, ["x"], [])
    assert RULES in _system_messages(llm)[0]


@pytest.mark.asyncio
async def test_missing_or_failing_rules_do_not_block_the_agent():
    """AGENTS.md가 없거나 읽기에 실패해도 규칙 없이 계속 진행한다"""
    for gh in (_github(rules=""), _github()):
        if gh.get_agents_md.return_value:
            gh.get_agents_md.side_effect = Exception("API 오류")
        llm = Mock(chat=AsyncMock(return_value="문서"))
        await DevelopmentAgent(llm, gh).execute({"repo": "o/r", "issue_number": 1})
        # 규칙 읽기가 실패해도 예외 없이 모델까지 불렀고, 규칙 절은 붙지 않았다
        assert llm.chat.await_count == 1
        assert "프로젝트 규칙" not in _system_messages(llm)[0]


@pytest.mark.asyncio
async def test_long_rules_are_truncated(monkeypatch):
    monkeypatch.setenv("AGENTS_MD_MAX_CHARS", "50")
    rules = await DevelopmentAgent(Mock(), _github(rules="가" * 500)).project_rules("o/r")
    assert rules.startswith("가" * 50) and "앞 50자만 전달" in rules and len(rules) < 200


def test_system_with_rules_keeps_system_when_empty():
    assert BaseAgent.system_with_rules("역할", "   ") == "역할"
    assert "# 프로젝트 규칙" in BaseAgent.system_with_rules("역할", "규칙")


# ---- GitHubClient.get_agents_md ----

def _client(content=None, error=None):
    gh = GitHubClient()
    repo = Mock()
    if error:
        repo.get_contents.side_effect = error
    else:
        repo.get_contents.return_value = content
    gh.client = Mock(get_repo=Mock(return_value=repo))
    GitHubClient._agents_md_cache.clear()
    return gh, repo


def test_get_agents_md_decodes_file_and_caches():
    gh, repo = _client(content=Mock(decoded_content="안녕\n규칙".encode("utf-8")))
    assert gh.get_agents_md("o/r") == "안녕\n규칙"
    assert gh.get_agents_md("o/r") == "안녕\n규칙"
    repo.get_contents.assert_called_once_with("AGENTS.md")  # 두 번째는 캐시


def test_get_agents_md_returns_empty_when_missing_or_directory():
    gh, _ = _client(error=GithubException(404, {"message": "Not Found"}, {}))
    assert gh.get_agents_md("o/r") == ""
    gh, _ = _client(content=[Mock()])  # 같은 이름의 디렉터리
    assert gh.get_agents_md("o/r") == ""
