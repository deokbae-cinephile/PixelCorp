"""
PixelCorp Agent Base Interface
모든 에이전트가 상속받을 기본 클래스
"""

from abc import ABC, abstractmethod
from typing import Dict, Any
import os
import asyncio
from functools import lru_cache
from pathlib import Path
from logger import get_logger

# print 대신 구조화 로거로 남겨 logs/backend.log에서 찾을 수 있게 한다
logger = get_logger("agents")

# 에이전트별 역할 지침 폴더 (agent-server/skills/<이름>/SKILL.md)
SKILLS_DIR = Path(__file__).resolve().parent.parent / "skills"


@lru_cache(maxsize=None)
def load_skill(name: str, section: str = "지침") -> str:
    """SKILL.md에서 `## <section>` 절만 꺼내 모델용 지침으로 돌려준다

    개요(사람용 설명)와 머리말(frontmatter)은 모델에게 보내지 않는다.
    파일이나 절이 없으면 에이전트가 역할 없이 돌지 않도록 바로 실패시킨다.
    """
    text = (SKILLS_DIR / name / "SKILL.md").read_text(encoding="utf-8")
    lines = text.splitlines()
    try:
        start = lines.index(f"## {section}") + 1
    except ValueError:
        raise ValueError(f"skills/{name}/SKILL.md에 '## {section}' 절이 없습니다") from None
    # 다음 ## 제목 전까지가 이 절이다
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")), len(lines))
    return "\n" + "\n".join(lines[start:end]).strip() + "\n"


class BaseAgent(ABC):
    """에이전트 기본 클래스"""

    # 모델 환경변수 이름. 기획자는 PLANNER_MODEL, 디자이너는 DESIGNER_MODEL, 개발자는 DEVELOPMENT_MODEL (설정 창 값이 먼저)
    MODEL_ENV = "DEVELOPMENT_MODEL"
    # 설정 창의 역할 이름 (planner·designer·developer): 모델·preset을 여기서 고른다 (v4.0.0)
    ROLE = "developer"

    def __init__(self, llm_client, github_client):
        import settings
        self.llm = llm_client
        self.github = github_client
        self.model = settings.model_for(self.ROLE)
        # LM Studio에 없는 preset은 싣지 않는다 (싣으면 요청이 거절된다)
        self.preset = settings.request_preset(self.ROLE)

    @staticmethod
    def resolve_model(env_name: str = "") -> str:
        """모델 우선순위: 그 에이전트의 설정(env_name) → DEVELOPMENT_MODEL → AGENT_MODEL → DEFAULT_MODEL → 기본값.
        기획자 모델(PLANNER_MODEL)을 따로 정하지 않으면 개발자와 같은 모델을 쓴다"""
        import settings
        return (
            (os.getenv(env_name) if env_name else None)
            or os.getenv("DEVELOPMENT_MODEL")
            or os.getenv("AGENT_MODEL")
            or os.getenv("DEFAULT_MODEL")
            # 기본값은 설정 창과 같은 곳(settings.DEFAULT_MODEL)에서 가져온다 (두 곳이 달라 설치되지 않은 모델을 부를 수 있었다)
            or settings.DEFAULT_MODEL
        )
    
    async def project_rules(self, repo: str) -> str:
        """대상 저장소의 AGENTS.md를 읽어 온다. 없거나 읽지 못하면 빈 문자열(규칙 없이 진행).
        모델 문맥이 넘치지 않도록 AGENTS_MD_MAX_CHARS(기본 12000자)까지만 쓴다"""
        try:
            text = await asyncio.to_thread(self.github.get_agents_md, repo)
        except Exception as e:
            logger.info(f"AGENTS.md를 읽지 못했습니다 (규칙 없이 진행): {e}")
            return ""
        if not isinstance(text, str):
            return ""
        limit = int(os.getenv("AGENTS_MD_MAX_CHARS", "12000"))
        if len(text) > limit:
            text = text[:limit] + f"\n\n(… AGENTS.md가 길어 앞 {limit}자만 전달했습니다)"
        return text

    @staticmethod
    def system_with_rules(system: str, rules: str) -> str:
        """역할 지시(system)에 프로젝트 규칙을 덧붙인다 (규칙이 없으면 그대로)"""
        if not rules.strip():
            return system
        return f"{system.rstrip()}\n\n# 프로젝트 규칙 (이 저장소의 AGENTS.md — 반드시 따르세요)\n{rules}"

    async def gh(self, method: str, *args, **kwargs):
        """동기 GitHub 호출을 스레드로 보내 이벤트 루프(WebSocket·API)가 멈추지 않게 한다"""
        return await asyncio.to_thread(getattr(self.github, method), *args, **kwargs)

    @abstractmethod
    async def execute(self, task: Dict[str, Any]) -> Dict[str, Any]:
        """작업 실행 (서브클래스에서 구현)"""
        pass
    
    @abstractmethod
    async def validate_output(self, task: Dict[str, Any], result: Dict[str, Any]) -> bool:
        """출력 검증 (서브클래스에서 구현)"""
        pass
    
    async def run(self, task: Dict[str, Any]) -> Dict[str, Any]:
        """작업 실행 (검증 포함)"""
        result = await self.execute(task)
        
        if not await self.validate_output(task, result):
            raise ValueError("Agent output validation failed")
        
        return result
    
    # 앞 단계 결과를 다음 프롬프트에 넣는 최대 글자 수 (개발 단계의 문서 한도와 같게, 모델 문맥을 넘지 않게)
    PREVIOUS_LIMIT = 8000

    def _build_prompt(self, system: str, user: str, previous_results: Dict[str, Any] = None) -> list:
        """프롬프트 구성 (이전 단계 결과 포함)"""
        context = ""
        if previous_results:
            # 이전 단계의 결과를 컨텍스트로 추가
            context += "\n\n[이전 단계 결과]\n"
            for stage, result in previous_results.items():
                if stage != "design":  # design 단계는 별도로 처리
                    context += f"\n[{stage} 단계 결과]\n"
                    if isinstance(result, dict):
                        # 기획 결과는 data.design_document에 설계 문서 전문이 있다 (dict 문자열을 앞만 잘라 넘기면 문서가 끊긴다)
                        data = result.get('data') if isinstance(result.get('data'), dict) else {}
                        content = result.get('review', '') or result.get('code', '') or data.get('design_document', '') or str(result)
                        context += f"{content[:self.PREVIOUS_LIMIT]}\n"
                    else:
                        context += f"{str(result)[:self.PREVIOUS_LIMIT]}\n"
        
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": user + context}
        ]