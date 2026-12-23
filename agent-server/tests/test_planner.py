"""착수 단계의 기획자(agents/planner.py): 객관식 질문 → 답 대기 → 기획서 → 개발로"""
import json

import pytest
from unittest.mock import AsyncMock, Mock

import kickoff
import onboarding
from agents.planner import PlannerAgent
from task_types import KICKOFF_STARTED, PLAN_HEADER, QUESTION_HEADER

QUESTIONS = [{"question": "목록을 어떻게 나눌까요?", "options": ["페이지 번호", "더 보기 버튼"], "recommended": 0}]
PLAN = "### 목표\n검색 결과를 본다\n### 할 일\n1. 목록"
TASK = {"repo": "o/r", "issue_number": 5}


def _github(body="검색 결과 화면을 만든다", comments=()):
    gh = Mock()
    gh.get_issue = Mock(return_value={"number": 5, "title": "검색 결과", "body": body, "labels": []})
    gh.get_comments = Mock(return_value=[{"body": c} for c in comments])
    gh.get_agents_md = Mock(return_value="# 규칙")
    return gh


def _comments(gh):
    return [call.args[2] for call in gh.add_comment.call_args_list]


@pytest.mark.asyncio
async def test_asks_multiple_choice_and_waits_in_kickoff():
    """확인할 것이 있으면 객관식으로 묻고, 답이 올 때까지 착수 칸에 둔다 (단계를 옮기지 않는다)"""
    gh = _github()
    llm = Mock(chat=AsyncMock(return_value=json.dumps(QUESTIONS, ensure_ascii=False)))
    result = await PlannerAgent(llm, gh).execute(TASK)
    assert result["status"] == "waiting" and result["data"]["questions"] == QUESTIONS
    start, question = _comments(gh)
    assert start.startswith(KICKOFF_STARTED) and question.startswith(QUESTION_HEADER) and "페이지 번호 (추천)" in question
    gh.replace_label_group.assert_not_called()
    assert llm.chat.await_count == 1


@pytest.mark.asyncio
async def test_writes_plan_and_hands_over_when_nothing_to_ask():
    gh = _github()
    llm = Mock(chat=AsyncMock(side_effect=["NONE", f"<think>생각</think>{PLAN}"]))
    result = await PlannerAgent(llm, gh).execute(TASK)
    assert result["status"] == "success"
    assert _comments(gh)[-1] == f"{PLAN_HEADER}\n\n{PLAN}"
    # "검색 결과"는 화면 작업이라 v4.0.0부터 디자인 단계로 넘긴다
    gh.replace_label_group.assert_called_once_with("o/r", 5, "stage/", "stage/design")


@pytest.mark.asyncio
async def test_화면이_없는_작업은_기획서_뒤_바로_개발로_넘긴다():
    gh = _github()
    gh.get_issue = Mock(return_value={"number": 5, "title": "CI 캐시 설정", "body": "CI를 빠르게", "labels": []})
    llm = Mock(chat=AsyncMock(side_effect=["NONE", PLAN]))
    await PlannerAgent(llm, gh).execute(TASK)
    gh.replace_label_group.assert_called_once_with("o/r", 5, "stage/", "stage/development")


@pytest.mark.asyncio
async def test_answer_is_used_for_the_plan_without_asking_again():
    """답을 받으면 다시 묻지 않고(질문은 한 차례), 답을 결정 사항으로 넣어 기획서를 쓴다"""
    answered = [f"{KICKOFF_STARTED}: 시작", kickoff.render_question_comment(QUESTIONS), kickoff.render_answer_comment(QUESTIONS, ["더 보기 버튼"])]
    gh = _github(comments=answered)
    llm = Mock(chat=AsyncMock(return_value=PLAN))
    await PlannerAgent(llm, gh).execute(TASK)
    assert llm.chat.await_count == 1 and "더 보기 버튼" in llm.chat.await_args.args[0][1]["content"]
    # 답을 받고 이어 가는 것이라 시작 표시를 또 남기지 않는다
    assert [c.split("\n")[0] for c in _comments(gh)] == [PLAN_HEADER]


@pytest.mark.asyncio
async def test_still_waiting_does_not_ask_or_comment_again():
    """답을 기다리는 중에 다시 들어와도(서버 재시작·복구 순찰) 코멘트도 모델 호출도 없다"""
    gh = _github(comments=[f"{KICKOFF_STARTED}: 시작", kickoff.render_question_comment(QUESTIONS)])
    llm = Mock(chat=AsyncMock())
    result = await PlannerAgent(llm, gh).execute(TASK)
    assert result["status"] == "waiting" and result["data"]["questions"] == QUESTIONS
    gh.add_comment.assert_not_called()
    llm.chat.assert_not_awaited()


@pytest.mark.asyncio
async def test_rework_replans_with_reasons_without_new_questions():
    """재작업으로 다시 착수하면 질문 없이, 돌려보낸 사유와 앞선 기획서를 보고 기획서를 다시 쓴다"""
    history = [kickoff.render_question_comment(QUESTIONS), kickoff.render_answer_comment(QUESTIONS, ["페이지 번호"]),
               f"{PLAN_HEADER}\n\n옛 기획", "## ↩️ 대기로 돌려보냈어요\n\n**사유:** 기본 브랜치 CI 실패"]
    gh = _github(comments=history)
    llm = Mock(chat=AsyncMock(return_value=PLAN))
    await PlannerAgent(llm, gh).execute(TASK)
    prompt = llm.chat.await_args.args[0][1]["content"]
    assert llm.chat.await_count == 1 and "기본 브랜치 CI 실패" in prompt and "옛 기획" in prompt
    assert _comments(gh)[0].startswith(KICKOFF_STARTED)


@pytest.mark.asyncio
async def test_inspection_issue_is_planned_without_questions():
    gh = _github(body="<!-- inspection: main 브랜치 CI 실패 -->\n점검 항목")
    llm = Mock(chat=AsyncMock(return_value=PLAN))
    result = await PlannerAgent(llm, gh).execute(TASK)
    assert result["status"] == "success" and llm.chat.await_count == 1
    assert not any(c.startswith(QUESTION_HEADER) for c in _comments(gh))


@pytest.mark.asyncio
async def test_project_docs_issue_passes_without_model():
    """틀이 할 일을 정해 둔 프로젝트 문서 이슈는 모델 없이 기획서를 남기고 개발로 넘어간다"""
    gh = _github(body=onboarding.issue_spec(2)["body"])
    llm = Mock(chat=AsyncMock())
    result = await PlannerAgent(llm, gh).execute(TASK)
    assert result["status"] == "success" and _comments(gh)[-1].startswith(PLAN_HEADER)
    llm.chat.assert_not_awaited()
    gh.replace_label_group.assert_called_once_with("o/r", 5, "stage/", "stage/development")


@pytest.mark.asyncio
async def test_rules_qna_asks_about_agents_md_then_moves_on():
    """규칙 문답 이슈: AGENTS.md의 빈 곳을 객관식으로 묻고, 물을 것이 없거나 답을 받으면 개발로 넘긴다"""
    body = onboarding.issue_spec(1)["body"]
    gh = _github(body=body)
    llm = Mock(chat=AsyncMock(return_value=json.dumps(QUESTIONS, ensure_ascii=False)))
    assert (await PlannerAgent(llm, gh).execute(TASK))["status"] == "waiting"
    assert "# 규칙" in llm.chat.await_args.args[0][1]["content"]

    gh = _github(body=body, comments=[kickoff.render_question_comment(QUESTIONS), kickoff.render_answer_comment(QUESTIONS, ["페이지 번호"])])
    await PlannerAgent(Mock(chat=AsyncMock()), gh).execute(TASK)
    gh.replace_label_group.assert_called_once_with("o/r", 5, "stage/", "stage/development")

    gh = _github(body=body)
    gh.get_agents_md = Mock(return_value="")
    assert (await PlannerAgent(Mock(chat=AsyncMock()), gh).execute(TASK))["status"] == "error"


@pytest.mark.asyncio
async def test_empty_plan_is_an_error():
    gh = _github()
    llm = Mock(chat=AsyncMock(side_effect=["NONE", ""]))
    result = await PlannerAgent(llm, gh).execute(TASK)
    assert result["status"] == "error"
    gh.replace_label_group.assert_not_called()


def _cut_llm(replies):
    """생각만 하다 끊긴 응답("")을 흉내 내는 LLM: 빈 응답이면 think_cut을 켠다"""
    llm = Mock()

    async def chat(messages, **kw):
        reply = replies.pop(0)
        llm.think_cut = reply == ""
        return reply
    llm.chat = AsyncMock(side_effect=chat)
    return llm


@pytest.mark.asyncio
async def test_생각만_하다_끊기면_짧게_생각하라며_한_번_더_쓴다():
    """150초 생각만 하다 끊긴 빈 응답에 바로 실패하면 대표가 다시 진행을 눌러야 했다"""
    gh = _github()
    llm = _cut_llm(["NONE", "", PLAN])
    result = await PlannerAgent(llm, gh).execute(TASK)
    assert result["status"] == "success" and llm.chat.await_count == 3
    assert llm.chat.await_args.args[0][1]["content"].endswith("생각은 짧게 하고 바로 기획서를 쓰세요")


@pytest.mark.asyncio
async def test_다시_써도_비면_실패로_멈춘다():
    gh = _github()
    llm = _cut_llm(["NONE", "", ""])
    result = await PlannerAgent(llm, gh).execute(TASK)
    assert result["status"] == "error" and llm.chat.await_count == 3


def test_planner_model_falls_back_to_developer_model(monkeypatch):
    """기획자 모델을 따로 정하지 않으면 개발자 모델을 쓰고, 정하면 그 모델을 쓴다"""
    monkeypatch.setenv("DEVELOPMENT_MODEL", "qwen-dev")
    monkeypatch.delenv("PLANNER_MODEL", raising=False)
    assert PlannerAgent(Mock(), Mock()).model == "qwen-dev"
    monkeypatch.setenv("PLANNER_MODEL", "planner-x")
    assert PlannerAgent(Mock(), Mock()).model == "planner-x"


@pytest.mark.asyncio
async def test_기획자는_같은_계획의_앞선_결정을_규칙과_함께_본다():
    """앞 작업에서 대표가 정한 것은 아직 병합 전이어도 다시 묻지 않게 함께 보여 준다 (test-4)"""
    from agents.planner import PlannerAgent
    agent = PlannerAgent.__new__(PlannerAgent)
    issues = [
        {"number": 9, "title": "기반 설정", "body": "<!-- plan-item: parent=1 order=1 -->"},
        {"number": 10, "title": "디자인 시스템", "body": "<!-- plan-item: parent=1 order=2 -->"},
        {"number": 3, "title": "다른 이슈", "body": ""},
    ]
    comments = {9: [{"body": "## 💬 대표 답변\n\n1. CI 범위?\n   - 답: 전부"}], 10: []}

    async def gh(method, *a):
        return issues if method == "get_issues" else comments.get(a[1], [])
    agent.gh = gh
    text = await agent._earlier_decisions("o/r", issues[1])
    assert "#9 기반 설정" in text and "답: 전부" in text
    assert await agent._earlier_decisions("o/r", issues[2]) == ""


@pytest.mark.asyncio
async def test_기획자는_같은_계획의_다른_작업을_보고_그_범위는_묻지_않는다():
    """wavve-copy #10은 Supabase 연결을(#11 작업), #12는 카드 클릭 뒤 화면을(#14 작업) 물었다: 다른 작업 목록을 함께 보여 준다"""
    gh = _github(body="<!-- plan-item: parent=1 order=2 -->\n메인 화면")
    gh.get_issues = Mock(return_value=[
        {"number": 11, "title": "백엔드 기반: Supabase", "body": "<!-- plan-item: parent=1 order=1 -->"},
        {"number": 5, "title": "메인 화면", "body": "<!-- plan-item: parent=1 order=2 -->"},
        {"number": 14, "title": "상세/플레이 화면", "body": "<!-- plan-item: parent=1 order=4 -->"},
    ])
    llm = Mock(chat=AsyncMock(side_effect=["NONE", PLAN]))
    await PlannerAgent(llm, gh).execute(TASK)
    system = llm.chat.await_args_list[0].args[0][0]["content"]
    assert "같은 계획의 다른 작업" in system
    assert "#11 백엔드 기반: Supabase" in system and "#14 상세/플레이 화면" in system
    assert "#5 메인 화면" not in system


@pytest.mark.asyncio
async def test_디자인_기준_작업은_묻지_않는다():
    """준비 단계에서 정한 DESIGN.md를 코드로 옮기는 작업이라 물을 것이 없다 (wavve-copy #9: 색을 물어 레퍼런스 색이 바뀌었다)"""
    import project_flow
    gh = _github(body="<!-- plan-item: parent=1 order=0 -->\n" + project_flow.DESIGN_ITEM[1])
    gh.get_issue.return_value["title"] = project_flow.DESIGN_ITEM[0]
    gh.get_issues = Mock(return_value=[])
    llm = Mock(chat=AsyncMock(return_value=PLAN))
    result = await PlannerAgent(llm, gh).execute(TASK)
    assert result["status"] == "success" and llm.chat.await_count == 1
    assert not any(c.startswith(QUESTION_HEADER) for c in _comments(gh))


@pytest.mark.asyncio
async def test_모델이_ROADMAP에_넣은_디자인_시스템_작업도_묻지_않는다():
    """wavve-copy-2 #9: 모델이 '디자인 시스템 이식'을 직접 넣어 서버의 질문 없는 디자인 작업 대신 들어갔다"""
    gh = _github(body="<!-- plan-item: parent=1 order=1 -->\nDESIGN.md를 토큰으로")
    gh.get_issue.return_value["title"] = "디자인 시스템 이식: docs/DESIGN.md의 컬러·타이포그래피를 Tailwind 토큰으로"
    gh.get_issues = Mock(return_value=[])
    llm = Mock(chat=AsyncMock(return_value=PLAN))
    await PlannerAgent(llm, gh).execute(TASK)
    assert llm.chat.await_count == 1
    assert not any(c.startswith(QUESTION_HEADER) for c in _comments(gh))


@pytest.mark.asyncio
async def test_화면_작업은_레퍼런스_기준을_보고_추천한다():
    """wavve-copy-2 #12: 추천 보기가 '상단 메뉴 없음'이라 레퍼런스(헤더 메뉴 있음)와 반대였다"""
    gh = _github(body="<!-- plan-item: parent=1 order=2 -->\n메인 상단")
    gh.get_issue.return_value["title"] = "메인 화면 (상단): 헤더·배너"
    gh.get_issues = Mock(return_value=[])
    gh.read_file = Mock(return_value=json.dumps({"desktop": {"background": "rgb(27, 27, 27)", "header_height": 74, "regions": [{"h": 74, "imgs": 1}]}}))
    llm = Mock(chat=AsyncMock(side_effect=["NONE", PLAN]))
    await PlannerAgent(llm, gh).execute(TASK)
    system = llm.chat.await_args_list[0].args[0][0]["content"]
    assert "디자인 레퍼런스" in system and "74px" in system and "추천" in system


def test_모델을_정하지_않으면_설정과_같은_기본_모델을_쓴다(monkeypatch):
    # agents/base.py와 settings.py의 기본 모델이 달랐다(qwen2.5-coder-32b / qwen4-35b-a3b-mlx, 2026-12-22 점검)
    import settings
    from agents.base import BaseAgent
    for name in ("DEVELOPMENT_MODEL", "AGENT_MODEL", "DEFAULT_MODEL", "PLANNER_MODEL"):
        monkeypatch.delenv(name, raising=False)
    assert BaseAgent.resolve_model() == settings.DEFAULT_MODEL
