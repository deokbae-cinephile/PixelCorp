"""
PixelCorp Designer Agent (디자이너: 디자인 단계, v4.0.0)

화면 작업만 거친다. 기획서·DESIGN.md·레퍼런스 측정값으로 그 작업 영역의 디자인 명세를 이슈 코멘트로 남기고 개발로 넘긴다.
개발자가 레퍼런스 구현도 90점 이상(디자인 QA)을 맞출 수 있게 값으로 쓴다. 대표에게 묻지 않는다.
"""

import json
from typing import Any, Dict

import design_ref
import kickoff
import project_flow
from task_types import DESIGN_SPEC_HEADER, DESIGN_STARTED, PLAN_HEADER
from .base import BaseAgent, load_skill
from logger import get_logger

logger = get_logger("designer")

# 모델에게 보내는 문서 하나의 최대 글자 수 (모델 문맥을 넘지 않게)
TEXT_LIMIT = 6000


class DesignerAgent(BaseAgent):
    """디자인 단계의 디자이너"""

    MODEL_ENV = "DESIGNER_MODEL"
    ROLE = "designer"
    SPEC = load_skill("designer")

    async def execute(self, task: Dict[str, Any]) -> Dict[str, Any]:
        repo = task.get("repo", "")
        number = task.get("issue_number")
        issue = await self.gh("get_issue", repo, number)
        comments = await self.gh("get_comments", repo, number)
        await self.gh("add_comment", repo, number, f"{DESIGN_STARTED}: 디자이너가 화면 명세를 쓰고 있어요.")
        rules = await self.project_rules(repo)
        spec = ""
        try:
            spec = await self._write_spec(repo, issue, comments, rules)
        except Exception as e:
            # 명세를 못 써도 개발은 막지 않는다 (개발 지시에 레퍼런스 요약이 원래대로 들어간다)
            logger.warning(f"디자인 명세를 쓰지 못했습니다 (명세 없이 개발로): {e}")
        if spec:
            await self.gh("add_comment", repo, number, f"{DESIGN_SPEC_HEADER}\n\n{spec}")
        await self.gh("replace_label_group", repo, number, "stage/", "stage/development")
        message = "디자인 명세를 쓰고 개발로 넘겼어요." if spec else "디자인 명세를 쓰지 못해 명세 없이 개발로 넘겼어요."
        return {"status": "success", "message": message, "data": {"spec": spec[:2000]}}

    async def _write_spec(self, repo: str, issue: Dict[str, Any], comments: list, rules: str) -> str:
        bodies = [(c.get("body") or "").strip() for c in comments]
        plan = next((b[len(PLAN_HEADER):].strip() for b in reversed(bodies) if b.startswith(PLAN_HEADER)), "")
        design_doc = await self.gh("read_file", repo, design_ref.DESIGN_DOC)
        target = await project_flow.screen_target(self.github, repo, issue.get("body"))
        reference = ""
        try:
            raw = await self.gh("read_file", repo, design_ref.REFERENCE_JSON)
            data = json.loads(raw) if raw and raw.strip() else {}
            # 화면 대상에 맞는 측정값만 준다 (PC Only면 데스크톱, Mobile Only면 모바일)
            views = design_ref.target_views(target)
            reference = "\n".join(f"[{v}]\n{design_ref.summary(data[v])}" for v in views if data.get(v))
        except Exception as e:
            logger.warning(f"레퍼런스 측정값을 읽지 못했습니다 (DESIGN.md만으로): {e}")
        parts = [
            f"# 이슈 #{issue.get('number')}: {issue.get('title')}\n{(issue.get('body') or '').strip()[:TEXT_LIMIT]}",
            f"# 기획서\n{plan[:TEXT_LIMIT] or '(없음)'}",
            f"# 화면 대상\n{design_ref.TARGET_NAMES.get(target, target)}",
            f"# docs/DESIGN.md\n{(design_doc or '(없음)')[:TEXT_LIMIT]}",
            f"# 레퍼런스 측정값 (docs/design/reference.json)\n{reference or '(없음)'}",
        ]
        response = await self.llm.chat(
            [{"role": "system", "content": self.system_with_rules(self.SPEC, rules)}, {"role": "user", "content": "\n\n".join(parts)}],
            model=self.model, preset=self.preset,
        )
        return kickoff.clean_response(response)

    async def validate_output(self, task: Dict[str, Any], result: Dict[str, Any]) -> bool:
        return result.get("status") == "success"
