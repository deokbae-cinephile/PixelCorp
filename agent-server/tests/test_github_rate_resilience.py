"""GitHub 요청 한도에 걸려도 서버가 멈추지 않는다 (v4.1.5, 2026-12-22 11:51 백엔드가 37분 넘게 응답하지 못했다)"""

import asyncio
import time
from unittest.mock import AsyncMock, patch

import pytest

import main
from git_client.client import GitHubClient, github_retry, make_github


def test_한도_오류에는_잠들지_않고_서버_오류만_다시_시도한다():
    retry = github_retry()
    assert 403 not in retry.status_forcelist and 429 not in retry.status_forcelist
    assert {500, 502, 503, 504} <= set(retry.status_forcelist)
    assert retry.total <= 3
    # 만들기(POST)·고치기(PATCH)는 다시 보내지 않는다: 처리됐는데 응답만 실패했으면 이슈·코멘트가 두 번 생긴다
    assert retry.is_retry("GET", 502) and not retry.is_retry("POST", 502) and not retry.is_retry("PATCH", 502)


def test_서버의_GitHub_클라이언트는_모두_같은_재시도_설정을_쓴다():
    with patch("git_client.client.Github") as gh:
        make_github("t", per_page=100)
    kwargs = gh.call_args.kwargs
    assert kwargs["per_page"] == 100 and kwargs["retry"].status_forcelist == github_retry().status_forcelist
    with patch.dict("os.environ", {"GITHUB_TOKEN": "t"}), patch("git_client.client.Github") as gh:
        GitHubClient()
    assert "retry" in gh.call_args.kwargs


@pytest.mark.asyncio
async def test_시작할_때_GitHub_헬스_체크를_기다리지_않는다():
    def slow_health():
        time.sleep(3)
        return {"status": "healthy"}

    with patch.object(main, "get_health_status", slow_health), \
         patch.object(main.orchestrator, "start", new=AsyncMock()), patch.object(main.orchestrator, "stop", new=AsyncMock()), \
         patch.object(main.inspection, "auto_inspect_loop", new=AsyncMock()):
        started = time.monotonic()
        async with main.lifespan(main.app):
            assert time.monotonic() - started < 1


def test_남은_한도가_10퍼센트_아래로_떨어지면_재설정_주기마다_한_번_경고한다():
    from unittest.mock import Mock
    from github import Github
    import git_client.client as gc

    client = GitHubClient.__new__(GitHubClient)
    client.client = Mock(spec=Github)
    client.client.rate_limiting = (400, 5000)
    client.client.rate_limiting_resettime = time.time() + 600
    with patch.object(gc.logger, "warning") as warn:
        client._check_rate_limit()
        client._check_rate_limit()
    assert warn.call_count == 1 and "400" in warn.call_args.args[0]
    client.client.rate_limiting = (4000, 5000)
    with patch.object(gc.logger, "warning") as warn:
        client._check_rate_limit()
    warn.assert_not_called()
