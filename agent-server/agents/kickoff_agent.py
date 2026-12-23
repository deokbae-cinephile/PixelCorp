"""
PixelCorp 착수 (개발자가 맡는다, v2.0.0)

대표가 등록한 이슈를 개발하기 전에 거치는 단계다.
1. 개발자가 이슈와 프로젝트 규칙을 읽고, 꼭 확인할 것이 있으면 대표에게 객관식으로 묻는다 (이슈마다 한 차례, 10문항까지).
   답을 기다리는 동안 이슈는 착수 칸에 머물고 다른 이슈는 계속 진행된다.
2. 답을 받았거나 물을 것이 없으면 개발로 넘긴다. 기획서는 쓰지 않는다: 개발자가 이슈와 대표 답변을 직접 읽고 구현한다
   (2026-12-23 대표 결정: 기획서·디자인 명세가 개발 지시의 79%를 차지해 화면 작업이 40분 안에 끝나지 않았다).
ROADMAP 작업·점검 이슈·디자인 토큰 작업에는 묻지 않는다. 규칙 문답 이슈(처음 보는 저장소)는 AGENTS.md의 빈 곳을 같은 방식으로 묻는다.
"""

from typing import Any, Dict, List, Optional

import inspection_fix
import kickoff
import onboarding
import project_flow
from task_types import HOLD_LABEL, KICKOFF_DONE, KICKOFF_STARTED, issue_is_closed, stage_of
from .base import BaseAgent, load_skill
from logger import get_logger

logger = get_logger("kickoff")

# 질문 프롬프트에 넣는 이슈 본문·앞선 결정의 최대 글자 수 (모델 문맥을 넘지 않게)
TEXT_LIMIT = 6000
# 생각만 하다 끊겨 답이 비었을 때 다시 물으며 붙이는 말
ASK_RETRY_NOTE = "생각은 짧게 하고 바로 답하세요. 물을 것이 없으면 NONE만 쓰세요."
NO_REPLY = {"status": "error", "message": "이슈를 확인하지 못했어요(모델 응답이 비어 있음).", "data": None}
MOVED = {"status": "info", "message": "확인하는 사이 카드가 다른 칸으로 옮겨져 결과를 반영하지 않았어요.", "data": None}


class KickoffAgent(BaseAgent):
    """착수 단계의 개발자"""

    ASK = load_skill("development", "착수 질문 지침")
    RULES_ASK = load_skill("development", "규칙 문답 지침")

    async def execute(self, task: Dict[str, Any]) -> Dict[str, Any]:
        repo = task.get("repo", "")
        number = task.get("issue_number")
        issue = await self.gh("get_issue", repo, number)
        comments = await self.gh("get_comments", repo, number)
        now = kickoff.state(comments)

        # 답을 기다리는 중이면 다시 묻지 않는다 (서버 재시작·복구 순찰로 다시 들어온 경우)
        if now["waiting"]:
            questions = kickoff.read_questions(now["question"])
            if questions:
                return self._waiting(questions)
            # 질문 표식이 깨져 화면에 보일 수 없다: 답을 영영 기다리지 않게 다시 묻는다
            now["asked"] = False

        # 답변을 받고 이어 가는 것이 아니면 착수를 시작했다고 남긴다 (소요 시간 계산의 기준)
        if now["last"] != "answer":
            await self.gh("add_comment", repo, number, f"{KICKOFF_STARTED}: 개발자가 이슈를 확인하고 있어요.")

        step = onboarding.step_of(issue.get("body"))
        if step == 1:
            return await self._rules_qna(repo, number, now)

        # 질문은 이슈마다 한 차례. ROADMAP 작업(계획이 범위를 정했다)·점검 이슈(본문이 항목을 정해 두었다)·문서 작업·디자인 토큰 작업은 묻지 않는다
        # (wavve-copy #9: 디자인 토큰 작업에서 색을 물어 레퍼런스 색이 바뀌었다)
        if (not now["asked"] and not step and not project_flow.item_of(issue.get("body")) and not inspection_fix.marker_key(issue.get("body"))
                and not project_flow.is_design_task(issue.get("title", ""))):
            rules = await self._rules_with_reference(repo, issue)
            questions = await self._ask(self.ASK, rules, self._issue_text(issue))
            if questions is None:
                return NO_REPLY
            if questions:
                return await self._question(repo, number, questions)
        return await self._to_development(repo, number)

    async def _rules_with_reference(self, repo: str, issue: Dict[str, Any]) -> str:
        """질문할 때 함께 보는 규칙: AGENTS.md, 화면 작업이면 레퍼런스 기준 (레퍼런스에 있는 것을 묻지 않게)"""
        rules = await self.project_rules(repo)
        if project_flow.screen_task(issue.get("title", ""), rules):
            reference = await self._reference_values(repo)
            if reference:
                rules = f"{rules}\n\n## 디자인 레퍼런스에서 뽑은 기준 (docs/design/reference.json)\n{reference}"
        return rules

    async def _rules_qna(self, repo: str, number: int, now: Dict[str, Any]) -> Dict[str, Any]:
        """규칙 문답 이슈: AGENTS.md의 빈 곳을 묻고, 답을 받았거나 물을 것이 없으면 개발로 넘긴다(문답 기록 PR은 개발 단계가 만든다)"""
        if not now["asked"]:
            rules = await self.project_rules(repo)
            if not rules.strip():
                return {"status": "error", "message": "저장소 루트에 AGENTS.md가 없어요. 먼저 올려 주세요.", "data": None}
            questions = await self._ask(self.RULES_ASK, "", f"# AGENTS.md\n{rules}")
            if questions is None:
                return NO_REPLY
            if questions:
                return await self._question(repo, number, questions,
                                            "프로젝트 규칙에서 확인할 것이 있어요. 대시보드의 **착수 질문**에서 보기를 골라 주세요.")
        return await self._to_development(repo, number)

    async def _reference_values(self, repo: str) -> str:
        """저장소에 고정된 레퍼런스 값 요약 (없거나 읽지 못하면 빈 문자열)"""
        import design_ref
        try:
            raw = await self.gh("read_file", repo, design_ref.REFERENCE_JSON)
            # 화면 대상에 맞는 값을 쓴다 (Mobile Only 저장소에는 데스크톱 값이 없다)
            values, _ = design_ref.reference_of(raw if isinstance(raw, str) else "")
            return design_ref.summary(values) if values else ""
        except (ValueError, KeyError, TypeError) as e:
            logger.warning(f"레퍼런스 값을 읽지 못했습니다 (없이 진행): {e}")
            return ""

    async def _ask(self, instruction: str, rules: str, text: str) -> Optional[List[Dict[str, Any]]]:
        """질문 목록 (물을 것이 없으면 빈 목록). 생각만 하다 끊겨 답이 비면 한 번 더 묻고, 그래도 비면 None"""
        system = self.system_with_rules(instruction, rules)
        for user in (text, f"{text}\n\n{ASK_RETRY_NOTE}"):
            response = await self.llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": user}], model=self.model, preset=self.preset,
            )
            if kickoff.clean_response(response):
                return kickoff.parse_model_questions(response)
            logger.warning("착수 확인의 모델 응답이 비었습니다")
        return None

    async def _moved(self, repo: str, number: int) -> bool:
        """모델이 도는 사이 대표가 카드를 옮겼거나 보류·종료했는지 (그러면 질문도 단계 이동도 남기지 않는다)"""
        issue = await self.gh("get_issue", repo, number)
        return issue_is_closed(issue) or HOLD_LABEL in (issue.get("labels") or []) or stage_of(issue) not in ("", "kickoff")

    async def _question(self, repo: str, number: int, questions: List[Dict[str, Any]], intro: str = "") -> Dict[str, Any]:
        if await self._moved(repo, number):
            return MOVED
        await self.gh("add_comment", repo, number, kickoff.render_question_comment(questions, intro))
        return self._waiting(questions)

    @staticmethod
    def _issue_text(issue: Dict[str, Any]) -> str:
        return f"# 이슈 #{issue.get('number')}: {issue.get('title')}\n{(issue.get('body') or '').strip()[:TEXT_LIMIT]}"

    async def _to_development(self, repo: str, number: int) -> Dict[str, Any]:
        """착수를 마치고 개발로 넘긴다 (개발자는 이슈와 대표 답변을 직접 읽는다)"""
        if await self._moved(repo, number):
            return MOVED
        # 이 표식부터 개발 시작까지는 앞 작업을 기다린 대기로 센다
        await self.gh("add_comment", repo, number, f"{KICKOFF_DONE}: 확인을 마쳤어요. 차례가 오면 개발을 시작할게요.")
        await self.gh("replace_label_group", repo, number, "stage/", "stage/development")
        return {"status": "success", "message": "착수를 마치고 개발로 넘겼어요.", "data": None}

    @staticmethod
    def _waiting(questions: List[Dict[str, Any]]) -> Dict[str, Any]:
        return {"status": "waiting", "message": f"대표에게 질문 {len(questions)}개를 하고 답을 기다리고 있어요.", "data": {"questions": questions}}

    async def validate_output(self, task: Dict[str, Any], result: Dict[str, Any]) -> bool:
        return all(key in result for key in ["status", "message"])
