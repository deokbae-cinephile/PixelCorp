"""온보딩(문답 → ROADMAP → 기본 문서) 규칙 테스트"""

import onboarding
import kickoff
from agents.development import DevelopmentAgent


def test_step_marker_and_next():
    body = onboarding.issue_spec(1)["body"]
    assert onboarding.step_of(body) == 1
    assert onboarding.next_step(body) == 2
    assert onboarding.next_step(onboarding.issue_spec(3)["body"]) == 0
    assert onboarding.step_of("일반 이슈") == 0


def test_templates_present():
    assert "WBS" in onboarding.templates_text(2)
    assert "README.md" in onboarding.templates_text(3)


def test_qna_record_and_append_keep_existing():
    """착수 단계의 객관식 문답을 AGENTS.md 문답 기록으로 옮긴다 (기존 내용은 그대로)"""
    questions = [{"question": "사용자는 누구인가요?", "options": ["혼자 쓴다", "팀이 쓴다"], "recommended": 0}]
    comments = [
        {"body": kickoff.render_question_comment(questions)},
        {"body": kickoff.render_answer_comment(questions, ["혼자 쓴다"])},
    ]
    record = onboarding.build_qna_record(comments)
    assert "사용자는 누구인가요" in record and "혼자 쓴다" in record and "kickoff-questions" not in record
    out = onboarding.append_qna("# 규칙\n내용\n", record, "2026-12-13")
    assert out.startswith("# 규칙\n내용")
    assert "## 문답 기록" in out and "혼자 쓴다" in out


def test_qna_record_keeps_old_free_text_rounds():
    """v3.0.0 전의 서술형 문답 코멘트도 기록으로 옮긴다"""
    comments = [
        {"body": "## ❓ 프로젝트 질문 (1차)\n\n1. 사용자는 누구인가요?"},
        {"body": "## ↩️ 대기로 돌려보냈어요\n\n대표가 ...\n\n**사유:** 1인 사용자"},
    ]
    record = onboarding.build_qna_record(comments)
    assert "사용자는 누구인가요" in record and "1인 사용자" in record


def test_fix_docs_moves_to_docs_and_fixes_claude():
    changes = [
        {"path": "DEPLOYMENT.md", "content": "d"},
        {"path": "README.md", "content": "r"},
        {"path": "CLAUDE.md", "content": "마음대로"},
    ]
    fixed = {c["path"]: c["content"] for c in DevelopmentAgent._fix_onboarding_docs(changes, 3)}
    assert "docs/DEPLOYMENT.md" in fixed and "DEPLOYMENT.md" not in fixed
    assert fixed["CLAUDE.md"] == "@AGENTS.md\n"
