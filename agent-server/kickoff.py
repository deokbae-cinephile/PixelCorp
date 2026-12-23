"""
착수 단계의 문답 형식: 개발자의 객관식 질문, 대표 답변, 지금 어디까지 왔는지 (모델·GitHub 호출 없는 순수 함수)

- 질문은 한 번에 MAX_QUESTIONS개까지, 문항마다 보기 MIN_OPTIONS~MAX_OPTIONS개와 개발자 추천 하나.
- 질문 코멘트에는 사람이 읽는 목록과, 화면이 그대로 읽는 숨은 표식(JSON)을 함께 둔다.
- 답변 코멘트는 질문과 고른 답을 짝지어 남긴다 (개발 지시와 AGENTS.md 문답 기록이 이것을 읽는다).
"""

import json
import re
from typing import Any, Dict, List, Optional

from task_types import ANSWER_HEADER, KICKOFF_DONE, KICKOFF_STARTED, PLAN_HEADER, QUESTION_HEADER, has_header

MAX_QUESTIONS = 10
MIN_OPTIONS = 2
MAX_OPTIONS = 4
# 재작업으로 돌려보낸 코멘트 머리말 (다시 착수하면 시작 표시를 새로 남긴다)
REWORK_HEADER = "## ↩️ 대기로 돌려보냈어요"

_MARK = re.compile(r"<!--\s*kickoff-questions:\s*(.*?)\s*-->", re.S)
# 끝맺지 못하고 끊긴 생각 블록도 걷어 낸다 (답이 빈 것으로 알아보게)
_THINK = re.compile(r"<think>.*?(?:</think>|\Z)", re.S)


def clean_response(text: str) -> str:
    """모델 응답에서 생각 블록과 코드 울타리를 걷어 낸다"""
    text = _THINK.sub("", text or "").strip()
    fenced = re.match(r"^```[a-zA-Z]*\n(.*)\n```$", text, re.S)
    return fenced.group(1).strip() if fenced else text


def _valid(raw: Any) -> List[Dict[str, Any]]:
    """질문 목록을 규칙에 맞게 다듬는다 (보기가 모자란 문항은 버리고, 넘치는 것은 자른다)"""
    questions: List[Dict[str, Any]] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("question") or "").strip()
        options = [str(o).strip() for o in item.get("options") or [] if str(o).strip()] if isinstance(item.get("options"), list) else []
        # 같은 보기가 두 번 나오면 하나만 남긴다 (순서 유지)
        options = list(dict.fromkeys(options))[:MAX_OPTIONS]
        if not text or len(options) < MIN_OPTIONS:
            continue
        recommended = item.get("recommended")
        recommended = recommended if isinstance(recommended, int) and 0 <= recommended < len(options) else 0
        questions.append({"question": text, "options": options, "recommended": recommended})
        if len(questions) == MAX_QUESTIONS:
            break
    return questions


def parse_model_questions(response: str) -> List[Dict[str, Any]]:
    """모델 응답(JSON 배열 또는 NONE)에서 질문을 읽는다. 읽지 못하면 질문 없음으로 본다(막지 않고 개발로 넘어간다)"""
    text = clean_response(response)
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        return []
    try:
        questions = _valid(json.loads(text[start:end + 1]))
    except ValueError:
        return []
    # 추천 보기를 맨 앞에 둔다 (대표가 가장 먼저 보게, 2026-12-18 대표 요청). 나머지는 모델이 쓴 순서 그대로
    return [{**q, "options": [q["options"][q["recommended"]], *(o for n, o in enumerate(q["options"]) if n != q["recommended"])],
             "recommended": 0} for q in questions]


def render_question_comment(questions: List[Dict[str, Any]], intro: str = "") -> str:
    """질문 코멘트: 사람이 읽는 목록 + 화면이 읽는 숨은 표식"""
    lines = [QUESTION_HEADER, "", intro or "개발자가 개발 전에 확인할 것이 있어요. 대시보드의 **착수 질문**에서 보기를 골라 주세요.", ""]
    for n, q in enumerate(questions, 1):
        lines.append(f"{n}. {q['question']}")
        for i, option in enumerate(q["options"]):
            lines.append(f"   - {option}{' (추천)' if i == q['recommended'] else ''}")
    # 표식 안에 주석 끝(-->)이 생기지 않게 >를 유니코드로 적는다
    payload = json.dumps(questions, ensure_ascii=False).replace(">", "\\u003e")
    lines += ["", f"<!-- kickoff-questions: {payload} -->"]
    return "\n".join(lines)


def read_questions(body: str) -> List[Dict[str, Any]]:
    """질문 코멘트의 숨은 표식에서 질문을 읽는다 (없거나 깨졌으면 빈 목록)"""
    m = _MARK.search(body or "")
    if not m:
        return []
    try:
        return _valid(json.loads(m.group(1)))
    except ValueError:
        return []


def render_answer_comment(questions: List[Dict[str, Any]], answers: List[str]) -> str:
    """답변 코멘트: 질문과 대표가 고른(또는 직접 적은) 답을 짝지어 남긴다"""
    lines = [ANSWER_HEADER, ""]
    for n, (q, answer) in enumerate(zip(questions, answers), 1):
        lines += [f"{n}. {q['question']}", f"   - 답: {' '.join(answer.split())}"]
    return "\n".join(lines)


def state(comments: List[Dict[str, Any]]) -> Dict[str, Any]:
    """착수가 어디까지 왔는지.
    asked: 질문한 적이 있는지(질문은 이슈마다 한 차례만), waiting: 답을 기다리는 중인지,
    question: 답을 기다리는 질문 코멘트 본문, last: 마지막 착수 관련 코멘트 종류(start·question·answer·done·plan·rework 또는 빈 문자열)"""
    asked, waiting, question, last = False, False, "", ""
    for c in comments:
        body = (c.get("body") or "").strip()
        if body.startswith(QUESTION_HEADER):
            asked, waiting, question, last = True, True, body, "question"
        elif body.startswith(ANSWER_HEADER):
            waiting, question, last = False, "", "answer"
        elif body.startswith(PLAN_HEADER):
            last = "plan"
        elif body.startswith(KICKOFF_STARTED):
            last = "start"
        elif body.startswith(KICKOFF_DONE):
            last = "done"
        elif has_header(body, REWORK_HEADER):
            last = "rework"
    return {"asked": asked, "waiting": waiting, "question": question, "last": last}


def answers_text(comments: List[Dict[str, Any]]) -> str:
    """지금까지의 대표 답변(질문과 답의 짝)을 모은다 (개발 지시와 AGENTS.md 문답 기록에 쓴다)"""
    parts = [(c.get("body") or "").strip()[len(ANSWER_HEADER):].strip() for c in comments
             if (c.get("body") or "").strip().startswith(ANSWER_HEADER)]
    return "\n\n".join(p for p in parts if p)


def rework_reasons(comments: List[Dict[str, Any]]) -> List[str]:
    """재작업으로 돌려보낸 사유들 (개발 지시에 넣는다)"""
    return [(c.get("body") or "").split("**사유:**", 1)[1].strip() for c in comments
            if has_header((c.get("body") or "").strip(), REWORK_HEADER) and "**사유:**" in (c.get("body") or "")]


def pending_from(body: Optional[str]) -> List[Dict[str, Any]]:
    """화면에 보낼 질문 목록 (질문 코멘트가 아니면 빈 목록)"""
    return read_questions(body or "") if (body or "").strip().startswith(QUESTION_HEADER) else []


DECISIONS_HEADER = "## 대표 결정 사항"


def record_decisions(repo_path, issue_number: int, title: str, answers: str) -> list:
    """대표 답변을 저장소 AGENTS.md의 `## 대표 결정 사항`에 덧붙인다 (같은 종류를 다음 이슈에서 다시 묻지 않게).
    이미 이 이슈의 기록이 있으면 그대로 둔다. 바꿨으면 ["AGENTS.md"], 아니면 []"""
    from pathlib import Path
    if not answers.strip():
        return []
    path = Path(repo_path) / "AGENTS.md"
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    marker = f"<!-- decision: #{issue_number} -->"
    if marker in text:
        return []
    # 제목 앞뒤에 빈 줄을 둔다: 없으면 저장소의 서식 검사(prettier --check)가 실패한다
    entry = f"{marker}\n\n### #{issue_number} {title.strip()}\n\n{answers.strip()}\n"
    section = re.search(rf"^{re.escape(DECISIONS_HEADER)}\s*$.*?(?=^## |\Z)", text, re.M | re.S)
    if section:
        # 뒤에 다른 절(문답 기록 등)이 있어도 결정 절의 끝에 넣는다
        rest = text[section.end():]
        text = text[:section.end()].rstrip("\n") + "\n\n" + entry + (f"\n{rest}" if rest else "")
    else:
        text = text.rstrip("\n") + f"\n\n{DECISIONS_HEADER}\n\n착수 질문에 대표가 답한 내용이에요. 개발자는 같은 종류를 다시 묻지 않고 이 결정을 따릅니다.\n\n" + entry
    path.write_text(text, encoding="utf-8")
    return ["AGENTS.md"]
