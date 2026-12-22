"""착수 단계의 문답 형식(kickoff.py): 객관식 질문, 답변, 진행 상태"""
import kickoff
from task_types import ANSWER_HEADER, KICKOFF_STARTED, PLAN_HEADER, QUESTION_HEADER

Q = [{"question": "목록을 어떻게 나눌까요?", "options": ["페이지 번호", "더 보기 버튼"], "recommended": 1}]


def test_model_questions_are_limited_and_cleaned():
    """질문은 10개까지(v4.0.0), 보기는 2~4개. 보기가 모자란 문항은 버리고 추천이 틀리면 첫 보기로 둔다"""
    raw = """<think>생각</think>```json
[{"question": "A?", "options": ["1", "2", "3", "4", "5"], "recommended": 9},
 {"question": "보기 하나", "options": ["1"]},
 {"question": "B?", "options": ["x", "x", "y"], "recommended": 1},
 {"question": "C?", "options": ["a", "b"]},
 {"question": "D?", "options": ["a", "b"]}]
```"""
    got = kickoff.parse_model_questions(raw)
    assert [q["question"] for q in got] == ["A?", "B?", "C?", "D?"]
    assert got[0]["options"] == ["1", "2", "3", "4"] and got[0]["recommended"] == 0
    assert got[1]["options"] == ["y", "x"] and got[1]["recommended"] == 0  # 추천 보기를 맨 앞으로


def test_no_questions_when_model_says_none_or_breaks_format():
    assert kickoff.parse_model_questions("NONE") == []
    assert kickoff.parse_model_questions("1. 그냥 서술형 질문?") == []
    assert kickoff.parse_model_questions("[{깨진 JSON") == []


def test_question_comment_round_trips_and_shows_recommendation():
    """질문 코멘트는 사람이 읽는 목록(추천 표시)과 화면이 읽는 표식을 함께 담는다"""
    tricky = [{"question": "화살표 --> 포함?", "options": ["a > b", "c"], "recommended": 0}]
    body = kickoff.render_question_comment(Q + tricky)
    assert body.startswith(QUESTION_HEADER) and "- 더 보기 버튼 (추천)" in body
    # 표식 밖에서 주석이 일찍 끝나지 않는다
    assert body.count("-->") == 2 and body.rstrip().endswith("-->")
    assert kickoff.read_questions(body) == Q + tricky
    assert kickoff.pending_from(body) == Q + tricky and kickoff.pending_from("다른 코멘트") == []


def test_state_follows_question_answer_plan_and_rework():
    c = lambda body: {"body": body}
    comments = [c(f"{KICKOFF_STARTED}: 시작")]
    assert kickoff.state(comments) == {"asked": False, "waiting": False, "question": "", "last": "start"}
    question = kickoff.render_question_comment(Q)
    comments.append(c(question))
    s = kickoff.state(comments)
    assert s["asked"] and s["waiting"] and s["question"] == question
    comments.append(c(kickoff.render_answer_comment(Q, ["더 보기 버튼"])))
    s = kickoff.state(comments)
    assert s["asked"] and not s["waiting"] and s["last"] == "answer"
    comments.append(c(f"{PLAN_HEADER}\n\n목표"))
    comments.append(c("## ↩️ 대기로 돌려보냈어요\n\n**사유:** CI 실패"))
    s = kickoff.state(comments)
    # 재작업으로 다시 착수해도 질문은 다시 하지 않는다
    assert s["asked"] and not s["waiting"] and s["last"] == "rework"
    assert kickoff.rework_reasons(comments) == ["CI 실패"] and kickoff.latest_plan(comments) == "목표"


def test_answer_comment_pairs_question_with_answer():
    body = kickoff.render_answer_comment(Q, [" 직접 적은 답 "])
    assert body.startswith(ANSWER_HEADER) and "1. 목록을 어떻게 나눌까요?" in body and "- 답: 직접 적은 답" in body
    assert "목록을 어떻게 나눌까요?" in kickoff.answers_text([{"body": body}])


def test_대표_답변을_AGENTS_md에_한_번만_쌓는다(tmp_path):
    """답한 결정을 저장소 규칙에 남겨 다음 이슈에서 같은 종류를 다시 묻지 않게 한다 (test-4: 질문 5개가 모두 프로젝트 전체 결정이었다)"""
    (tmp_path / "AGENTS.md").write_text("# 규칙\n")
    answers = "1. 다크 모드?\n   - 답: 라이트만"
    assert kickoff.record_decisions(tmp_path, 10, "디자인 시스템", answers) == ["AGENTS.md"]
    assert kickoff.record_decisions(tmp_path, 10, "디자인 시스템", answers) == []
    kickoff.record_decisions(tmp_path, 11, "데이터 계층", "1. 도메인?\n   - 답: 상품")
    text = (tmp_path / "AGENTS.md").read_text()
    assert text.count(kickoff.DECISIONS_HEADER) == 1
    assert "### #10 디자인 시스템" in text and "답: 라이트만" in text and "### #11 데이터 계층" in text
    assert kickoff.record_decisions(tmp_path, 12, "x", "") == []


def test_추천_보기는_맨_앞으로_옮긴다():
    """대표가 추천을 가장 먼저 보게 한다 (2026-12-18 대표 요청)"""
    q = kickoff.parse_model_questions('[{"question": "범위?", "options": ["A", "B", "C"], "recommended": 2}]')
    assert q == [{"question": "범위?", "options": ["C", "A", "B"], "recommended": 0}]


def test_질문은_10개까지만_받는다():
    import json
    raw = json.dumps([{"question": f"Q{i}?", "options": ["a", "b"]} for i in range(12)])
    assert len(kickoff.parse_model_questions(raw)) == 10
