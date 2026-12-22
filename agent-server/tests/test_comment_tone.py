"""코멘트를 해요체로 바꾼 뒤에도 옛 문구로 달린 코멘트를 같은 표식으로 알아보는지"""

import auto_qa
from orchestrator import fix_rounds_so_far
from task_types import DEPLOYED_HEADER, has_header, normalize_header


def test_old_and_new_headers_are_the_same_marker():
    assert has_header("## ✅ 배포를 마쳤어요\n\n본문", DEPLOYED_HEADER)
    assert has_header("## ✅ 배포 완료\n\n본문", DEPLOYED_HEADER)
    assert not has_header("## ✅ 자동 종료", DEPLOYED_HEADER)


def test_old_project_step_titles_count_as_done():
    assert normalize_header("## 🏗️ 문서 작성 시작") == "## 🏗️ 프로젝트 문서를 작성하고 있어요"
    assert normalize_header("## 📋 설계 문서") == "## 📋 설계 문서"


def test_fix_rounds_count_after_old_or_new_pr_opened_comment():
    old = [{"body": "PR #3을 올렸습니다. 감시"}, {"body": "수정 2회차: CI 실패"}]
    new = [{"body": "PR #3을 올렸어요. 감시"}, {"body": "수정 1회차: CI 실패"}]
    assert fix_rounds_so_far(old, 3) == 2 and fix_rounds_so_far(new, 3) == 1


def test_auto_qa_rework_count_includes_old_wording():
    comments = [{"body": "자동 QA: 병합 뒤 기본 브랜치 CI가 실패했습니다."}, {"body": f"{auto_qa.FAILED_NOTE}."}]
    assert auto_qa.rework_count(comments) == 2


import pytest
from unittest.mock import AsyncMock, patch


@pytest.mark.asyncio
async def test_auto_qa_is_listed_as_verifying_while_running():
    """자동 QA가 도는 동안만 현황의 verifying에 오른다 (대시보드가 QA 담당자의 테스트로 보인다)"""
    from orchestrator import Orchestrator
    orch = Orchestrator()
    seen = []

    async def steps(repo, number, merge_sha=""):
        seen.append(orch.status()["verifying"])

    with patch.object(orch, "_auto_qa_steps", side_effect=steps), patch.object(orch.github, "remaining_requests", return_value=None):
        await orch._run_auto_qa("o/r", 32)
        assert seen == [["o/r#32"]] and orch.status()["verifying"] == []


def test_manual_restart_resets_fix_round_count():
    """대표가 카드를 개발로 다시 옮기면 그 뒤부터 수정 횟수를 새로 센다 (한도를 다 쓴 PR도 다시 진행)"""
    from task_types import MANUAL_RESTART_NOTE
    comments = [{"body": "PR #3을 올렸어요."}, {"body": "수정 3회차: CI 실패"}, {"body": MANUAL_RESTART_NOTE}]
    assert fix_rounds_so_far(comments, 3) == 0
    assert fix_rounds_so_far(comments + [{"body": "수정 1회차: CI 실패"}], 3) == 1
