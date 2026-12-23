"""
PixelCorp Planner Agent (기획자: 기획 단계)

이슈를 개발하기 전에 반드시 거치는 단계다.
1. 이슈와 프로젝트 규칙을 읽고, 꼭 확인할 것이 있으면 대표에게 객관식으로 묻는다 (이슈마다 한 차례, 3문항까지).
   답을 기다리는 동안 이슈는 기획 칸에 머물고 다른 이슈는 계속 진행된다.
2. 답(또는 질문 없음)을 반영해 기획서를 이슈 코멘트로 남기고 개발로 넘긴다. 개발자는 그 기획서대로 구현한다.
점검 이슈와 프로젝트 설정 문서 이슈에는 묻지 않는다. 규칙 문답 이슈(처음 보는 저장소)는 AGENTS.md의 빈 곳을 같은 방식으로 묻는다.
"""

from typing import Any, Dict, List

import inspection_fix
import kickoff
import onboarding
from task_types import KICKOFF_STARTED, PLAN_HEADER
from .base import BaseAgent, load_skill
from logger import get_logger

logger = get_logger("planner")

# 기획서에 넣는 앞선 기획서·이슈 본문의 최대 글자 수 (모델 문맥을 넘지 않게)
TEXT_LIMIT = 6000
# 기획서를 쓰다 생각만 하고 끊겼을 때 다시 물으며 붙이는 말
PLAN_RETRY_NOTE = "생각은 짧게 하고 바로 기획서를 쓰세요"
# 서버가 틀대로 만드는 문서 작업(ROADMAP·기본 문서)의 기획서: 이슈 본문이 이미 할 일을 다 정해 두었다
DOCS_PLAN = (
    "### 목표\n이슈 본문에 적힌 프로젝트 문서를 틀대로 작성합니다.\n\n"
    "### 할 일\n1. 이슈 본문의 지시와 첨부된 틀을 그대로 따라 문서를 작성합니다.\n\n"
    "### 하지 않는 것\n문서(`.md`)가 아닌 파일은 바꾸지 않습니다.\n\n"
    "### 완료 기준\n- 이슈 본문에 적힌 문서가 틀의 형식대로 만들어져 있습니다.\n\n"
    "### 결정 사항\n- 서버가 정한 틀을 따르는 작업이라 대표에게 묻지 않았습니다."
)


class PlannerAgent(BaseAgent):
    """착수 단계의 기획자"""

    # 지금은 개발자와 같은 모델이지만 따로 둘 수 있게 설정 이름을 나눈다
    MODEL_ENV = "PLANNER_MODEL"
    ROLE = "planner"

    ASK = load_skill("planner", "질문 지침")
    PLAN = load_skill("planner", "기획서 지침")
    RULES_ASK = load_skill("planner", "규칙 문답 지침")

    async def execute(self, task: Dict[str, Any]) -> Dict[str, Any]:
        repo = task.get("repo", "")
        number = task.get("issue_number")
        issue = await self.gh("get_issue", repo, number)
        comments = await self.gh("get_comments", repo, number)
        now = kickoff.state(comments)

        # 답을 기다리는 중이면 다시 묻지 않는다 (서버 재시작·복구 순찰로 다시 들어온 경우)
        if now["waiting"]:
            return self._waiting(kickoff.read_questions(now["question"]))

        # 답변을 받고 이어 가는 것이 아니면 착수를 시작했다고 남긴다 (소요 시간 계산의 기준)
        if now["last"] != "answer":
            await self.gh("add_comment", repo, number, f"{KICKOFF_STARTED}: 기획자가 이슈를 확인하고 있어요.")

        step = onboarding.step_of(issue.get("body"))
        if step == 1:
            return await self._rules_qna(repo, number, now)
        if step:
            # ROADMAP·기본 문서: 틀이 할 일을 정해 두어 모델 없이 기획서를 남기고 넘긴다
            return await self._hand_over(repo, number, DOCS_PLAN)

        rules = await self.project_rules(repo)
        # 같은 계획의 앞선 이슈에서 대표가 정한 것: 아직 AGENTS.md에 병합되지 않았어도 다시 묻지 않게 함께 보여 준다
        earlier = await self._earlier_decisions(repo, issue)
        if earlier:
            rules = f"{rules}\n\n## 앞선 이슈에서 대표가 정한 것 (다시 묻지 말고 따를 것)\n{earlier}".strip()
        # 같은 계획의 다른 작업: 그 작업이 맡는 범위와 구현을 이 작업에서 묻지 않게 함께 보여 준다
        # (wavve-copy #10이 #11의 Supabase 연결을, #12가 #14의 상세 화면을 물었다)
        others = await self._other_plan_items(repo, issue)
        if others:
            rules = f"{rules}\n\n## 같은 계획의 다른 작업 (각자 따로 진행한다. 이 작업 범위가 아니므로 그 내용·구현은 묻지 말 것)\n{others}"
        import project_flow
        # 질문은 이슈마다 한 차례, 대표가 등록한 이슈와 ROADMAP 작업에만 한다 (점검 이슈는 본문이 항목을 정해 두었다).
        # 디자인 기준 작업도 묻지 않는다: 준비 단계의 DESIGN.md를 코드로 옮기는 일이다 (wavve-copy #9: 색을 물어 레퍼런스 색이 바뀌었다)
        # 화면 작업: 레퍼런스에서 뽑은 기준을 함께 보여 주고 추천 보기가 레퍼런스 구조를 따르게 한다 (wavve-copy-2 #12가 '상단 메뉴 없음'을 추천)
        if project_flow.screen_task(issue.get("title", ""), rules):
            reference = await self._reference_values(repo)
            if reference:
                rules = (f"{rules}\n\n## 디자인 레퍼런스에서 뽑은 기준 (docs/design/reference.json)\n{reference}\n"
                         "레퍼런스에 이미 있는 것(헤더 메뉴 이름·오른쪽 아이콘·배너 모양과 크기·본문 폭·영역 순서)은 묻지 말고 레퍼런스대로 기획서에 가정으로 적으세요. "
                         "그래도 물어야 하면 추천 보기는 이 레퍼런스 구조를 그대로 따르는 쪽으로 고르세요(wavve-copy-3 #11이 메뉴를 레퍼런스와 다르게 추천했다).")
        if (not now["asked"] and not inspection_fix.marker_key(issue.get("body"))
                and not project_flow.is_design_task(issue.get("title", ""))):
            questions = await self._ask(self.ASK, rules, self._issue_text(issue))
            if questions:
                await self.gh("add_comment", repo, number, kickoff.render_question_comment(questions))
                return self._waiting(questions)

        plan = await self._write_plan(rules, issue, comments)
        if not plan:
            return {"status": "error", "message": "기획자가 기획서를 쓰지 못했어요(모델 응답이 비어 있음).", "data": None}
        return await self._hand_over(repo, number, plan, issue.get("title", ""), rules)

    async def _rules_qna(self, repo: str, number: int, now: Dict[str, Any]) -> Dict[str, Any]:
        """규칙 문답 이슈: AGENTS.md의 빈 곳을 묻고, 답을 받았거나 물을 것이 없으면 개발로 넘긴다(문답 기록 PR은 개발 단계가 만든다)"""
        if not now["asked"]:
            rules = await self.project_rules(repo)
            if not rules.strip():
                return {"status": "error", "message": "저장소 루트에 AGENTS.md가 없어요. 먼저 올려 주세요.", "data": None}
            questions = await self._ask(self.RULES_ASK, "", f"# AGENTS.md\n{rules}")
            if questions:
                intro = "프로젝트 규칙에서 확인할 것이 있어요. 대시보드의 **착수 질문**에서 보기를 골라 주세요."
                await self.gh("add_comment", repo, number, kickoff.render_question_comment(questions, intro))
                return self._waiting(questions)
        await self.gh("add_comment", repo, number,
                      f"{PLAN_HEADER}\n\n### 목표\n문답을 `AGENTS.md`의 `## 문답 기록`에 덧붙입니다.\n\n"
                      "### 완료 기준\n- 기존 내용은 그대로 두고 문답만 추가돼 있습니다.")
        await self.gh("replace_label_group", repo, number, "stage/", "stage/development")
        return {"status": "success", "message": "문답 완료, 개발 단계로 이동", "data": None}

    async def _earlier_decisions(self, repo: str, issue: Dict[str, Any]) -> str:
        """같은 ROADMAP 계획의 다른 작업 이슈에 남은 대표 답변을 모은다 (계획 작업이 아니거나 읽지 못하면 빈 문자열)"""
        import project_flow
        item = project_flow.item_of(issue.get("body"))
        if not item:
            return ""
        try:
            issues = await self.gh("get_issues", repo, "all", None, 30)
            parts = []
            for other in sorted(issues, key=lambda i: i.get("number", 0)):
                it = project_flow.item_of(other.get("body"))
                if not it or it[0] != item[0] or other.get("number") == issue.get("number"):
                    continue
                answers = kickoff.answers_text(await self.gh("get_comments", repo, other["number"]))
                if answers:
                    parts.append(f"### #{other['number']} {other.get('title', '')}\n{answers}")
            return "\n\n".join(parts)[:TEXT_LIMIT]
        except Exception as e:
            logger.warning(f"앞선 결정을 읽지 못했습니다 (없이 진행): {e}")
            return ""

    async def _reference_values(self, repo: str) -> str:
        """저장소에 고정된 레퍼런스 값 요약 (없거나 읽지 못하면 빈 문자열)"""
        import json
        import design_ref
        try:
            raw = await self.gh("read_file", repo, design_ref.REFERENCE_JSON)
            data = json.loads(raw) if isinstance(raw, str) and raw.strip() else {}
            return design_ref.summary(data["desktop"]) if data.get("desktop") else ""
        except (ValueError, KeyError, TypeError) as e:
            logger.warning(f"레퍼런스 값을 읽지 못했습니다 (없이 진행): {e}")
            return ""

    async def _other_plan_items(self, repo: str, issue: Dict[str, Any]) -> str:
        """같은 ROADMAP 계획의 다른 작업 이슈 제목 목록 (차례 순, 계획 작업이 아니거나 읽지 못하면 빈 문자열)"""
        import project_flow
        item = project_flow.item_of(issue.get("body"))
        if not item:
            return ""
        try:
            issues = await self.gh("get_issues", repo, "all", None, 30)
            rows = sorted((
                (it[1], other) for other in issues
                if (it := project_flow.item_of(other.get("body"))) and it[0] == item[0] and other.get("number") != issue.get("number")
            ), key=lambda row: row[0])
            return "\n".join(f"- #{other['number']} {other.get('title', '')}" for _, other in rows)[:TEXT_LIMIT]
        except Exception as e:
            logger.warning(f"같은 계획의 다른 작업을 읽지 못했습니다 (없이 진행): {e}")
            return ""

    async def _ask(self, instruction: str, rules: str, text: str) -> List[Dict[str, Any]]:
        response = await self.llm.chat(
            [{"role": "system", "content": self.system_with_rules(instruction, rules)}, {"role": "user", "content": text}],
            model=self.model, preset=self.preset,
        )
        return kickoff.parse_model_questions(response)

    async def _write_plan(self, rules: str, issue: Dict[str, Any], comments: List[Dict[str, Any]]) -> str:
        parts = [self._issue_text(issue)]
        answers = kickoff.answers_text(comments)
        if answers:
            parts.append(f"# 대표의 답변 (결정 사항)\n{answers}")
        reasons = kickoff.rework_reasons(comments)
        if reasons:
            # 재작업: 앞선 기획서와 돌려보낸 사유를 함께 보여 무엇이 모자랐는지 알게 한다
            parts.append("# 재작업 사유 (반드시 반영)\n" + "\n".join(f"- {r}" for r in reasons))
            previous = kickoff.latest_plan(comments)
            if previous:
                parts.append(f"# 앞선 기획서\n{previous[:TEXT_LIMIT]}")
        system = self.system_with_rules(self.PLAN, rules)
        user = "\n\n".join(parts)
        response = await self.llm.chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                                       model=self.model, preset=self.preset)
        plan = kickoff.clean_response(response)
        # 생각만 하다 끊겨 비었으면 짧게 생각하라며 한 번 더 쓴다 (전에는 바로 멈춰 대표가 '다시 진행'을 눌러야 했다)
        if not plan and getattr(self.llm, "think_cut", False) is True:
            logger.warning("기획서를 쓰다 생각만 하고 끊겨 한 번 더 씁니다")
            response = await self.llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": f"{user}\n\n{PLAN_RETRY_NOTE}"}],
                model=self.model, preset=self.preset)
            plan = kickoff.clean_response(response)
        return plan

    @staticmethod
    def _issue_text(issue: Dict[str, Any]) -> str:
        return f"# 이슈 #{issue.get('number')}: {issue.get('title')}\n{(issue.get('body') or '').strip()[:TEXT_LIMIT]}"

    async def _hand_over(self, repo: str, number: int, plan: str, title: str = "", rules: str = "") -> Dict[str, Any]:
        """기획서를 남기고 화면 작업이면 디자인으로, 아니면 개발로 넘긴다 (디자이너·개발자는 이 코멘트를 읽는다).
        화면이 없는 저장소(백엔드)는 늘 개발로"""
        import project_flow
        await self.gh("add_comment", repo, number, f"{PLAN_HEADER}\n\n{plan}")
        nxt, name = ("design", "디자인") if title and project_flow.screen_task(title, rules) else ("development", "개발")
        await self.gh("replace_label_group", repo, number, "stage/", f"stage/{nxt}")
        return {"status": "success", "message": f"기획서를 쓰고 {name}으로 넘겼어요.", "data": {"plan": plan[:2000]}}

    @staticmethod
    def _waiting(questions: List[Dict[str, Any]]) -> Dict[str, Any]:
        return {"status": "waiting", "message": f"대표에게 질문 {len(questions)}개를 하고 답을 기다리고 있어요.", "data": {"questions": questions}}

    async def validate_output(self, task: Dict[str, Any], result: Dict[str, Any]) -> bool:
        return all(key in result for key in ["status", "message"])
