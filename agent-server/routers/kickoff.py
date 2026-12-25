"""
착수 질문 API: 개발자가 대표에게 한 객관식 질문 목록과 답변
"""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

import common
import kickoff
from auth import verify_api_key
from common import logger
from orchestrator import orchestrator
from websocket import manager

router = APIRouter()

STAGE = "kickoff"
# 답변 하나의 최대 글자 수 (직접 입력)
MAX_ANSWER_CHARS = 500
# 요청별 질문 목록 ((저장소, 번호, 요청 시각) → 질문들). 같은 요청은 GitHub에서 다시 읽지 않는다
_question_cache: dict = {}


async def _questions_of(repo: str, issue_number: int, requested_at) -> list:
    """이 이슈에서 답을 기다리는 질문들 (없으면 빈 목록)"""
    key = (repo, issue_number, requested_at)
    if key in _question_cache:
        return _question_cache[key]
    comments = await asyncio.to_thread(orchestrator.github.get_comments, repo, issue_number)
    questions = kickoff.pending_from(kickoff.state(comments)["question"])
    # 빈 결과는 기억하지 않는다 (방금 단 질문 코멘트가 GitHub 목록에 늦게 보이면 질문이 끝내 나오지 않는다)
    if not questions:
        return questions
    # 오래된 요청이 계속 쌓이지 않도록 일정 크기를 넘으면 비운다
    if len(_question_cache) > 200:
        _question_cache.clear()
    _question_cache[key] = questions
    return questions


@router.get("/api/kickoff/questions")
async def get_questions(api_key: str = Depends(verify_api_key)):
    """대표의 답을 기다리는 착수 질문 목록 (먼저 물은 것부터)"""
    from approval import get_approval_queue

    # 읽지 못한 이슈 (질문이 없는 것과 구분한다)
    failed = []
    pending = [a for a in get_approval_queue().get_pending_approvals() if a.get("stage") == STAGE and a.get("repo")]

    async def with_questions(item: dict):
        try:
            questions = await _questions_of(item["repo"], item["issue_number"], item.get("requested_at"))
        except Exception as e:
            logger.warning("착수 질문 조회 실패", repo=item["repo"], error=str(e))
            failed.append(f"{item['repo']}#{item['issue_number']}")
            return None
        # 질문 코멘트가 사라졌거나 이미 답한 요청은 보여 주지 않는다
        if not questions:
            return None
        return {"repo": item["repo"], "issue_number": item["issue_number"], "requested_at": item.get("requested_at"), "questions": questions}

    items = [i for i in await asyncio.gather(*(with_questions(a) for a in pending)) if i]
    return JSONResponse({"questions": items, "failed": failed})


@router.post("/api/kickoff/answer")
async def answer_questions(request: Request, api_key: str = Depends(verify_api_key)):
    """대표의 답변: 질문마다 고른 보기(또는 직접 적은 답)를 이슈 코멘트로 남기고 착수를 이어 간다"""
    from approval import get_approval_queue

    body = await common.read_json(request)
    repo, issue_number, answers = body.get("repo"), body.get("issue_number"), body.get("answers")
    if not repo or "/" not in str(repo) or not isinstance(issue_number, int):
        raise HTTPException(status_code=400, detail="repo와 issue_number는 필수입니다")
    if not isinstance(answers, list) or not all(isinstance(a, str) and a.strip() for a in answers):
        raise HTTPException(status_code=400, detail="질문마다 답을 하나씩 골라 주세요")

    queue = get_approval_queue()
    # 이미 답했거나 취소된 요청, 동시에 들어온 다른 답변이 먼저 맡은 요청이면 착수를 또 시작하지 않는다
    if not queue.claim_answer(issue_number, STAGE, repo):
        raise HTTPException(status_code=409, detail="답을 기다리는 질문이 없어요")

    try:
        comments = await asyncio.to_thread(orchestrator.github.get_comments, repo, issue_number)
        questions = kickoff.pending_from(kickoff.state(comments)["question"])
        if not questions:
            # 질문이 없는데 답을 기다리는 것으로 남으면 순찰도 건드리지 않아 멈춘다: 요청을 거둬 순찰이 착수를 이어 가게 한다
            queue.release_answer(issue_number, STAGE, repo, "cancelled")
            raise HTTPException(status_code=409, detail="답을 기다리는 질문이 없어요")
        if len(answers) != len(questions):
            raise HTTPException(status_code=400, detail=f"질문 {len(questions)}개에 모두 답해 주세요")
        answers = [a.strip()[:MAX_ANSWER_CHARS] for a in answers]
        await asyncio.to_thread(orchestrator.github.add_comment, repo, issue_number, kickoff.render_answer_comment(questions, answers))
    except HTTPException:
        queue.release_answer(issue_number, STAGE, repo)
        raise
    except Exception as e:
        queue.release_answer(issue_number, STAGE, repo)
        logger.error("착수 답변 처리 실패", repo=repo, issue_number=issue_number, error=str(e))
        raise HTTPException(status_code=502, detail=f"답변을 남기지 못했어요: {e}")

    queue.respond_to_approval(issue_number, STAGE, approved=True, comment="\n".join(answers), repo=repo)
    # 답을 받았으니 착수를 이어 가 개발로 넘긴다. 줄을 세운 뒤 알려 화면이 현황을 다시 읽을 때 보이게 한다
    common.start_agent(STAGE, issue_number, repo)
    await manager.broadcast({"type": "question_updated", "issue": issue_number, "repo": repo, "status": "answered"})
    logger.info("착수 답변 처리", repo=repo, issue_number=issue_number, count=len(answers))
    return JSONResponse({"status": "success"})


def cancel_question(repo: str, issue_number: int) -> None:
    """대표가 카드를 다른 칸으로 옮기면 답을 기다리던 질문은 거둔다 (목록에 남지 않도록)"""
    from approval import get_approval_queue

    get_approval_queue().cancel_approval(issue_number, STAGE, repo)



