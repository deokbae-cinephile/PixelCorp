"""
PixelCorp Development Agent (Full-Stack)
프론트엔드 + 백엔드 통합 개발 에이전트

LLM에게 받은 코드 변경안을 대상 저장소 워크스페이스에 실제로 적용하고,
브랜치를 만들어 커밋·푸시한 뒤 PR을 생성한다.
"""

import os
import re
import asyncio
import time
from datetime import date, datetime, timedelta, timezone
from .base import BaseAgent, load_skill
from typing import Dict, Any, List, Optional, Union
import policy
import onboarding
import subprocess
from pathlib import Path
from delivery import CONFLICT_MARKER, NO_CI_MARKER
from workspace import WorkspaceManager, refresh_lockfile
import design_ref
import local_check
import tempfile
import shutil
import agent_runner
import design_doc
import project_flow
import kickoff
from redact import redact
from task_types import DEV_STARTED, issue_is_closed
import mac_notify
from logger import get_logger

# print 대신 구조화 로거로 남겨 logs/backend.log에서 찾을 수 있게 한다
logger = get_logger("development")


# 푸시 전 검사가 실패했을 때 모델에게 고치게 하는 최대 횟수 (그 뒤에는 그대로 푸시하고 CI·PR 감시가 이어받는다)
LOCAL_FIX_ROUNDS = int(os.getenv("LOCAL_FIX_ROUNDS", "2"))
# QA 수정(CI 실패·리뷰 지적) 한 번의 제한 시간. 40분을 다 쓰고 바뀐 파일 0개로 회차를 잃어 멈췄다 (wavve-copy #15, 2026-12-19 대표 결정)
FIX_TIME_LIMIT = int(os.getenv("AGENT_FIX_TIMEOUT_SECONDS", "1200"))

# 빈 응답 뒤 다시 물을 때 붙이는 지시 (생각을 끝없이 이어 가다 한도에 걸린 경우)
BRIEF_RETRY = (
    "\n\n[중요] 앞선 시도에서 생각이 너무 길어져 답을 내지 못했습니다. 생각은 몇 줄로 끝내고, "
    "라이브러리는 공식 문서의 기본 예제 방식을 그대로 쓰며, 곧바로 ===FILE: 형식으로 파일 변경만 출력하세요."
)


ONLY_LOCKED = "바뀐 것이 없어요: 바꿀 수 없는 파일(디자인 기준·워크플로 등)만 건드려 모두 되돌렸어요"

# 작업 사이 인수인계 문서와 절 이름 (다음 작업이 소스를 처음부터 다시 뒤지지 않게 하는 핵심)
HANDOFF_FILE = "DEVELOPMENT.md"
HANDOFF_HEADER = "## 인수인계"

# 모든 개발 지시에 넣는 규칙
# wavve-copy-5 #9: E2E를 직접 돌리다 webServer 120초 시간 초과로 두 번 헛돌아 40분 한도를 넘겼다 (재테스트 #9는 고치기 회차에서 13번 돌림)
E2E_RULE = "- 화면 테스트(Playwright E2E)는 테스트 파일만 쓰고 직접 실행하지 마세요. 실행은 CI에 맡기세요(실패하면 서버가 알려 줍니다)."
# 재테스트 #9: webfetch가 꺼져 셸 curl로 문서·GitHub 이슈 검색을 30번 조회하며 20분을 썼다
WEB_RULE = "- 셸(curl·wget)로 웹 문서나 GitHub 이슈를 찾지 마세요. 공식 문서의 일반적인 사용법대로 쓰고, 막히면 더 단순한 방법을 고르세요."


# 화면 작업 PR 전 사전 비교에서 미달일 때 그 자리에서 고치는 최대 횟수 (0이면 사전 비교 안 함)
DESIGN_SELF_ROUNDS = int(os.getenv("DESIGN_SELF_CHECK_ROUNDS", "2"))
class Cancelled(RuntimeError):
    """대표가 카드를 옮겨 실행을 멈췄다 (실패가 아니다)"""


class NoChange(RuntimeError):
    """에이전트가 정상으로 끝났지만 바꾼 파일이 없다"""


class DevelopmentAgent(BaseAgent):
    """풀스택 개발 에이전트 (프론트엔드 + 백엔드 통합)"""
    def __init__(self, llm_client, github_client):
        super().__init__(llm_client, github_client)
        self.workspace = WorkspaceManager()
        # 역할 지침은 skills/development/SKILL.md에서 읽는다
        self.system_prompt = load_skill("development")

    async def execute(self, task: Dict[str, Any]) -> Dict[str, Any]:
        """작업 실행 (워크스페이스에서 코드 수정 → 커밋 → 푸시 → PR)"""
        issue_number = task.get("issue_number")
        repo = task.get("repo", "")

        # 저장소 정보 검증
        if not repo:
            return {"status": "error", "message": "저장소 정보가 없습니다. 'owner/repo' 형식이어야 합니다.", "data": None}
        if '/' not in repo:
            return {"status": "error", "message": "저장소 형식이 올바르지 않습니다. 'owner/repo' 형식이어야 합니다.", "data": None}

        # 이슈 번호 검증
        if not issue_number:
            return {"status": "info", "message": "이슈 번호가 없습니다. 작업을 진행할 수 없습니다.", "data": None}

        owner, name = repo.split('/', 1)

        # 이슈 내용 조회
        issue = await self.gh("get_issue", repo, issue_number)

        step = onboarding.step_of(issue.get("body"))

        # 이 이슈의 PR이 이미 열려 있으면 새로 만들지 않고 그 PR을 이어서 감시한다 (재시작·재시도로 중복 PR이 생기지 않게)
        open_pr = await self.gh("open_agent_pull", repo, issue_number)
        if open_pr:
            return {
                "status": "success",
                "message": f"열린 PR #{open_pr['number']}을 이어서 진행합니다",
                "data": {"branch": open_pr["branch"], "pr_url": open_pr["url"], "pr_number": open_pr["number"], "resumed": True},
            }

        # 개발을 실제로 시작한 시각을 남긴다: 착수 뒤 앞 작업을 기다린 시간과 개발 시간을 나눠 센다 (wavve-copy #11, 문서 이슈는 빼고)
        if step == 0:
            await self.gh("add_comment", repo, issue_number, f"{DEV_STARTED}: 개발자가 구현을 시작했어요.")

        # 이미 있는 문서는 덮어쓰지 않는다: 만들 문서가 모두 있으면 할 일이 없으니 닫고 다음으로 넘긴다
        docs = onboarding.step_docs(step)
        have = [path for path in docs if await self._has_file(repo, path)]
        if docs and len(have) == len(docs):
            return self._nothing_to_write("만들 문서가 저장소에 이미 있어요.")

        rules = await self.project_rules(repo)
        system = self.system_with_rules(self.system_prompt, rules)
        # 온보딩 2·3번: 틀 문서를 함께 보여 준다 (에이전트는 맥의 로컬 경로를 읽을 수 없다)
        templates = onboarding.templates_text(step, skip=have) if step in (2, 3) else ""
        if have:
            templates += f"\n\n이미 있어 만들지 않는 문서(출력하지 마세요): {', '.join(have)}"
        # 지금 저장소에 어떤 파일·설정이 있는지 먼저 보여 준다. 모르면 진입점 같은 필수 파일을 빠뜨리거나 있는 파일과 어긋나게 쓴다
        # 대표 답변과 재작업 사유는 이슈 코멘트에서 읽는다 (서버를 다시 켜도 남아 있다)
        comments = await self.gh("get_comments", repo, issue_number) if step == 0 else []
        if step == 0:
            context = self._issue_context(comments)
            if context:
                templates = f"{context}\n\n{templates}".strip()
        # 화면 작업은 브라우저 이미지에서 디자인 레퍼런스를 직접 캡처·분석하며 개발한다 (v2.0.0)
        # 화면이 없는 저장소(백엔드)는 제목과 상관없이 화면 작업이 아니다
        screen = step == 0 and project_flow.screen_task(issue["title"], rules)
        refs = design_doc.design_refs(rules) if screen else []
        target = project_flow.target_of(rules)
        ref_values = await self._reference_values(repo, target) if screen else ""
        overview = ""
        if step != 1:
            try:
                overview = await asyncio.to_thread(self._overview_for, owner, name, os.getenv("GITHUB_TOKEN", ""))
                templates = f"{templates}\n\n## 현재 저장소 구조와 설정 파일\n{overview}".strip()
            except Exception as e:
                logger.warning(f"저장소 구조를 읽지 못했습니다 (없이 진행): {e}")
        prompt = (
            f"이슈 #{issue_number}: {issue['title']}\n\n내용:\n{issue['body']}\n\n"
            f"{templates}\n\n"
            "위 이슈를 해결하는 코드를 작성해주세요. 변경할 파일과 내용을 아래 형식으로 출력하세요:\n\n"
            "===FILE: 파일경로===\n파일내용\n===END_FILE==="
        )

        agent_task = ""
        role = "screen" if screen else "developer"
        if step == 0 and os.getenv("AGENT_RUNNER", "1") != "0" and not await asyncio.to_thread(agent_runner.enabled, role):
            # 실행기를 못 쓰면 옛 방식(파일 전체를 한 번에 씀)으로 조용히 넘어가지 않고 멈춘다.
            # test-web·test-2: Colima가 꺼진 채 옛 방식으로 돌아 CI 설정을 깨뜨리고 검사 없이 푸시했다. 화면 작업은 레퍼런스도 볼 수 없다
            reasons = " / ".join(await asyncio.to_thread(agent_runner.problems)) or f"실행 이미지({role})를 쓸 수 없어요"
            message = f"개발 실행기를 쓸 수 없어 멈췄어요: {reasons}. 고친 뒤 카드를 개발로 다시 옮겨 주세요."
            mac_notify.notify(f"작업 멈춤: {name}#{issue_number}", message, key=f"stop:{repo}#{issue_number}")
            return {"status": "error", "message": message, "data": None}
        if step == 0 and await asyncio.to_thread(agent_runner.enabled, role):
            # 일반 작업은 OpenCode 에이전트가 직접 읽고·고치고·검사한다 (파일 전체를 한 번에 쓰게 하지 않는다)
            agent_task = self._agent_task(issue_number, issue, context, overview, refs, ref_values, screen=screen, target=target,
                                          later=await self._later_items(repo, issue))
            changes = []
        elif step == 1:
            # 문답 기록은 모델이 고쳐 쓰지 않고 코멘트를 그대로 AGENTS.md 끝에 덧붙인다 (기존 내용 보존)
            comments = await self.gh("get_comments", repo, issue_number)
            record = onboarding.build_qna_record(comments)
            agents_md = await asyncio.to_thread(self.github.get_agents_md, repo)
            if not agents_md:
                return {"status": "error", "message": "저장소 루트에 AGENTS.md가 없어 문답을 기록하지 못했어요.", "data": None}
            if not record:
                # 물을 것이 없었던 문답: PR로 올릴 것이 없다
                return self._nothing_to_write("기록할 문답이 없어요.")
            changes = [{"path": "AGENTS.md", "content": onboarding.append_qna(agents_md, record, date.today().isoformat())}]
        elif step == 2:
            # ROADMAP: 틀을 베꼈거나 주요 기능이 1단계에 없으면 다시 쓰게 한다 (wavve-copy-7)
            changes = await self._write_roadmap(system, prompt, rules)
        else:
            # chat은 메시지 목록을 받는다 (문자열을 넘기면 서버가 거부한다)
            response = await self._ask([{"role": "system", "content": system}, {"role": "user", "content": prompt}])

            # 응답에서 파일 변경 파싱
            changes = self._parse_changes(response)
            if step == 3 and changes:
                changes = [c for c in self._fix_onboarding_docs(changes, step) if c["path"] not in have]

        if not changes and not agent_task:
            saved = self._save_unparsed(repo, issue_number, locals().get("response", ""))
            logger.warning(f"모델 응답에서 파일 변경을 읽지 못했습니다: {saved}")
            return {"status": "error", "message": f"코드 변경이 없습니다. 모델 응답을 서버의 {saved}에 남겼습니다.", "data": None}

        # 정책 검증 (보호 경로, 파일 수 상한)
        validation_ok, reason = policy.validate_changes(changes)
        if not validation_ok:
            return {"status": "error", "message": f"정책 위반: {reason}", "data": None}

        token = os.getenv("GITHUB_TOKEN", "")
        # 재작업 때 병합된 옛 브랜치를 다시 쓰지 않도록 시각을 붙여 매번 새 브랜치를 최신 기본 브랜치에서 만든다
        branch_name = f"agent/issue-{issue_number}-{self._slug(issue['title'])}-{time.strftime('%m%d%H%M%S')}"

        try:
            # git 작업은 동기 서브프로세스라 스레드로 실행한다 (이벤트 루프를 막지 않도록)
            changed_files = await self._publish(
                owner, name, token, branch_name, changes,
                f"feat: 이슈 #{issue_number} {self._short_title(issue['title'])}", False, system, agent_task,
                # ROADMAP 작업 이슈면 서버가 ROADMAP 상태를 DONE으로 바꾼다
                issue["title"] if project_flow.item_of(issue.get("body")) else "",
                role=role,
                allow_workflows=self._is_ci_task(issue["title"]),
                # 프로젝트 설정 문서 이슈(문답·ROADMAP·기본 문서)는 문서만 바꾼다
                docs_only=step != 0,
                # 착수에서 받은 대표 답변 (이슈 번호, 제목, 답변)
                decisions=(issue_number, issue["title"], kickoff.answers_text(comments)) if step == 0 and kickoff.answers_text(comments) else (),
                design=(repo, issue_number, issue["title"]) if screen else (),
                key=f"{repo}#{issue_number}",
            )
        except Cancelled as e:
            return {"status": "info", "message": str(e), "data": None}
        except Exception as e:
            return {"status": "error", "message": f"워크스페이스 작업 실패: {redact(str(e))}", "data": None}

        # 실행기는 중간에 멈출 수 없어, 개발하는 사이 대표가 종료했으면 PR을 만들지 않는다 (브랜치만 남는다)
        try:
            closed = issue_is_closed(await self.gh("get_issue", repo, issue_number))
        except Exception as e:
            logger.warning(f"이슈 상태를 다시 읽지 못했습니다 (PR을 만듭니다): {e}")
            closed = False
        if closed:
            return {"status": "info", "message": f"개발하는 사이 이슈가 종료되어 PR을 만들지 않았어요 (브랜치 {branch_name})", "data": {"branch": branch_name}}

        # PR 생성 (CI·CodeRabbit 감시와 병합은 오케스트레이터가 이어받는다)
        try:
            # 기본 브랜치가 main이 아닌 저장소(master 등)도 있으므로 저장소에 물어본다
            base = await self.gh("default_branch", repo)
            pr_data = await self.gh("create_pr",
                repo,
                title=self._pr_title(issue["title"], changed_files),
                body=self._pr_body(issue_number, changed_files),
                head=branch_name,
                base=base,
            )
        except Exception as e:
            return {"status": "error", "message": f"PR 생성 실패: {str(e)} (브랜치 {branch_name}에는 푸시됨)", "data": {"branch": branch_name}}

        # 단계 라벨은 오케스트레이터가 배포로 옮기고 PR을 감시한다 (여기서는 옮기지 않는다)
        return {
            "status": "success",
            "message": f"PR 생성 완료 (브랜치: {branch_name}, 파일 {len(changed_files)}개)",
            "data": {
                "files_changed": changed_files,
                "branch": branch_name,
                "pr_url": pr_data.get("url", ""),
                "pr_number": pr_data.get("number"),
            },
        }

    @staticmethod
    def _nothing_to_write(message: str) -> Dict[str, Any]:
        """PR 없이 끝난 프로젝트 문서 이슈: 서버가 이슈를 닫고 다음 문서로 넘어간다"""
        return {"status": "success", "message": message, "data": {"close_onboarding": True}}

    async def _has_file(self, repo: str, path: str) -> bool:
        text = await self.gh("read_file", repo, path)
        return isinstance(text, str) and bool(text.strip())

    async def _later_items(self, repo: str, issue: Dict[str, Any]) -> List[str]:
        """같은 계획에서 이 작업 뒤에 할 작업 제목 (차례순, 계획 작업이 아니거나 읽지 못하면 빈 목록)"""
        item = project_flow.item_of(issue.get("body"))
        if not item:
            return []
        try:
            opened = await self.gh("get_issues", repo, "open")
            rows = [(it[1], i["title"]) for i in opened if (it := project_flow.item_of(i.get("body"))) and it[0] == item[0] and it[1] > item[1]]
            return [title for _, title in sorted(rows)]
        except Exception as e:
            logger.warning(f"같은 계획의 다른 작업을 읽지 못했습니다 (없이 진행): {e}")
            return []

    async def _write_roadmap(self, system: str, prompt: str, agents_md: str, rounds: int = 2) -> List[Dict[str, Any]]:
        """ROADMAP을 쓰게 하고, 틀 문구가 남았거나 1단계에 주요 기능 작업이 없으면 문제를 알려 다시 쓰게 한다 (최대 rounds번)"""
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        changes: List[Dict[str, Any]] = []
        for attempt in range(rounds + 1):
            response = await self._ask(messages)
            changes = self._fix_onboarding_docs(self._parse_changes(response), 2) if response else []
            roadmap = next((c.get("content", "") for c in changes if c.get("path") == "docs/ROADMAP.md"), "")
            problems = onboarding.roadmap_problems(roadmap, agents_md) if roadmap else ["docs/ROADMAP.md를 쓰지 않았어요."]
            if not problems or attempt == rounds:
                if problems:
                    logger.warning(f"ROADMAP 검사 미달인 채로 진행합니다: {problems}")
                return changes
            logger.info(f"ROADMAP 검사 미달, 다시 씁니다({attempt + 1}/{rounds}): {problems}")
            # 앞 답변을 보여 주고 고칠 점만 덧붙인다
            messages = messages[:2] + [
                {"role": "assistant", "content": response},
                {"role": "user", "content": "아래를 고쳐 docs/ROADMAP.md 전체를 같은 형식으로 다시 출력하세요. 틀의 예시 행과 자리표시 문구는 지우고 이 프로젝트의 작업으로 채웁니다.\n"
                 + "\n".join(f"- {p}" for p in problems)},
            ]
        return changes

    @staticmethod
    def _fix_onboarding_docs(changes: List[Dict[str, Any]], step: int) -> List[Dict[str, Any]]:
        """온보딩 2·3번 결과를 규칙대로 바로잡는다: ROADMAP·DEPLOYMENT·DEVELOPMENT는 docs/ 아래, CLAUDE.md는 고정 한 줄(3번)"""
        fixed: Dict[str, Dict[str, Any]] = {}
        for ch in changes:
            name = str(ch.get("path", "")).split("/")[-1]
            path = {"ROADMAP.md": "docs/ROADMAP.md"}.get(name) or onboarding.DOC_PATHS.get(name, ch.get("path"))
            fixed[path] = {**ch, "path": path}
        if step == 3:
            # 모델이 CLAUDE.md를 빠뜨려도 항상 만들고, 내용은 항상 고정 문구로 덮어쓴다
            fixed["CLAUDE.md"] = {"path": "CLAUDE.md", "content": onboarding.CLAUDE_MD}
        return list(fixed.values())

    async def _publish(self, owner: str, name: str, token: str, branch: str, changes: List[Dict[str, Any]], message: str,
                       existing: bool, system: str = "", agent_task: str = "", roadmap_title: str = "",
                       role: str = "developer", merge_default: bool = False,
                       allow_workflows: bool = False, docs_only: bool = False, decisions: tuple = (),
                       time_limit: Optional[int] = None, design: tuple = (), discard_on_timeout: bool = False,
                       key: str = "") -> List[str]:
        """key=저장소#번호: 실행기에 넘겨 대표가 종료로 옮기면 agent_runner.cancel(key)로 멈출 수 있게 한다.
        design=(저장소, 이슈 번호, 제목)이면 화면 작업이라 PR 전에 레퍼런스와 비교한다.
        discard_on_timeout=True(PR 수정)면 시간 초과로 끊긴 수정이 끝내 검사에 실패할 때 버리고 예외를 낸다.
        변경을 작업공간에 적용하고, 푸시 전 검사를 거쳐 커밋·푸시한다 (existing=True면 이미 원격에 있는 PR 브랜치를 이어서 고친다).
        agent_task가 있으면 변경을 받아 적는 대신 OpenCode 에이전트가 작업 폴더 사본에서 직접 작업한다(docs/WORKFLOW.md "개발 자세히")"""
        # 이 PR의 실행기 실행(처음·검사 고치기·사전 비교 고치기)이 모두 같은 key로 돈다
        self._run_key = key
        # git 작업은 동기 서브프로세스라 스레드로 실행한다 (이벤트 루프를 막지 않도록)
        repo_path = await asyncio.to_thread(self._prepare_branch, owner, name, token, branch, existing)
        if merge_default:
            conflicts = await asyncio.to_thread(self.workspace.merge_default, repo_path)
            # 충돌 표시가 남은 파일은 개발자가 양쪽 변경을 모두 살려 해결하게 한다 (리허설: 충돌한 PR이 배포에서 멈췄다)
            if conflicts and agent_task:
                agent_task += ("\n\n## 기본 브랜치와 충돌한 파일 (먼저 해결하세요)\n"
                               "멈춘 사이 다른 이슈가 병합되어 아래 파일에 충돌 표시(<<<<<<< ======= >>>>>>>)가 남아 있습니다. "
                               "양쪽 변경을 모두 살려 합치고 충돌 표시를 모두 지운 뒤 작업을 이어 가세요.\n"
                               + "\n".join(f"- {path}" for path in conflicts))
            elif conflicts:
                # 옛 방식(에이전트 없음)은 충돌을 풀 주체가 없어 합치기를 취소한다 (충돌 표시가 커밋되지 않게)
                await asyncio.to_thread(self.workspace.abort_merge, repo_path)
        strict = False
        if agent_task:
            self._last_timed_out = False
            changed = await self._run_agent(repo_path, agent_task, role, time_limit=time_limit)
            # PR 수정이 시간 초과로 끊겼으면 덜 고친 것을 푸시하지 않는다 (첫 구현은 남겨 CI·PR 감시의 고치기로 넘긴다)
            strict = discard_on_timeout and self._last_timed_out
            if roadmap_title:
                changed = sorted(set(changed) | set(self._mark_roadmap(repo_path, roadmap_title)))
        else:
            changed = await asyncio.to_thread(self._apply_changes, repo_path, changes)
        # 범위 밖 변경은 검사 전에 되돌린다: 검사가 실제로 푸시할 코드를 봐야 한다 (wavve-copy-4 #9: 되돌리기 전에 검사해 통과했지만 CI는 실패)
        changed = await asyncio.to_thread(self._keep_in_scope, repo_path, changed, docs_only, allow_workflows)
        if not changed and not await asyncio.to_thread(self._dirty_files, repo_path):
            # 되돌리고 나니 바뀐 것이 없다: 이유가 분명한 실패로 돌려준다
            raise NoChange(ONLY_LOCKED)
        if decisions:
            # 대표 답변을 AGENTS.md에 쌓아 같은 PR로 올린다 (다음 이슈부터 같은 종류를 다시 묻지 않게).
            # 검사가 실제로 푸시할 내용을 보도록 푸시 전 검사보다 먼저 넣는다
            changed = sorted(set(changed) | set(await asyncio.to_thread(kickoff.record_decisions, repo_path, *decisions)))
        changed = await self._check_and_fix(repo_path, changed, system or self.system_prompt, agent_task, strict)
        verdict = None
        if design and agent_task:
            # 화면 작업: PR 전에 레퍼런스와 비교해 최소 기준을 맞춰 온다 (디자인 QA는 같은 커밋을 다시 찍지 않는다)
            changed, verdict = await self._design_self_check(repo_path, changed, design[2], agent_task, system or self.system_prompt, time_limit)
        # 검사 중 고친 것이 다시 범위를 벗어났을 수 있어 커밋 직전에 한 번 더 되돌린다
        changed = await asyncio.to_thread(self._keep_in_scope, repo_path, changed, docs_only, allow_workflows)
        if not changed and not await asyncio.to_thread(self._dirty_files, repo_path):
            # git 오류(nothing to commit) 대신 이유가 분명한 실패로 돌려준다
            raise NoChange(ONLY_LOCKED)
        # 검사·캡처를 하는 사이 대표가 카드를 옮겼으면 올리지 않는다
        self._stop_if_cancelled()
        await asyncio.to_thread(self.workspace.commit_changes, repo_path, message)
        await asyncio.to_thread(self.workspace.push_branch, repo_path, branch, token)
        if verdict:
            # 비교한 커밋과 함께 남긴다: 이 커밋이 그대로 PR 머리면 디자인 QA가 결과를 그대로 쓴다
            sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_path, capture_output=True, text=True).stdout.strip()
            target = design_ref.reference_of((Path(repo_path) / design_ref.REFERENCE_JSON).read_text(encoding="utf-8"))[1] \
                if (Path(repo_path) / design_ref.REFERENCE_JSON).exists() else "responsive"
            await asyncio.to_thread(design_ref.save_result, design[0], design[1], repo_path, verdict[0], verdict[1], sha, target)
        return changed

    @staticmethod
    def _mark_roadmap(repo_path, title: str) -> List[str]:
        """ROADMAP에서 이 작업을 DONE으로 표시한다 (모델 대신 서버가). 바꿨으면 그 경로"""
        roadmap = repo_path / "docs" / "ROADMAP.md"
        if not roadmap.is_file():
            return []
        md = roadmap.read_text(encoding="utf-8")
        done = project_flow.mark_roadmap_done(md, title)
        if done == md:
            return []
        roadmap.write_text(done, encoding="utf-8")
        return ["docs/ROADMAP.md"]

    @staticmethod
    def _agent_task(issue_number: int, issue: Dict[str, Any], context: str, overview: str = "",
                    refs: List[str] = (), ref_values: str = "", screen: bool = False, target: str = "responsive",
                    later: List[str] = ()) -> str:
        """에이전트에게 줄 작업 지시. {checks}는 실행 직전에 저장소 CI의 검사 명령으로 바뀐다.
        시간 대부분이 모델의 생각과 탐색이라(CineHouse 측정: 작업당 요청 50번, 생성 시간이 전체의 80%) 그 둘을 줄이는 규칙을 둔다"""
        return "\n".join([
            "이 저장소의 AGENTS.md 규칙을 따르세요.",
            "",
            f"## 작업: 이슈 #{issue_number} {issue['title']}",
            (issue.get("body") or "").strip(),
            "",
            context if context else "",
            DevelopmentAgent._work_rules(issue["title"], screen, target, later),
            "",
            # 화면 작업: 레퍼런스를 직접 캡처·분석한 뒤 구현한다 (디자인 지시·검수 단계를 대신한다)
            "## 화면 작업: 디자인 레퍼런스를 먼저 분석하세요\n" + design_doc.reference_steps(list(refs), target)
            + "\n분석이 끝나면 그 구조(영역 배치·비율·색·글꼴·핵심 요소)와 docs/DESIGN.md를 함께 기준으로 삼아 이 작업의 화면을 구현하세요. "
            "구현한 화면이 레퍼런스의 어떤 구조를 옮긴 것인지 마지막 요약에 한 줄로 적으세요.\n" if refs else "",
            # 서버가 레퍼런스에서 뽑아 잠근 값: 이 값과 완성 화면을 PR마다 기계로 비교한다 (2026-12-19 대표 결정)
            "## 레퍼런스에서 뽑은 기준 값 (docs/design/reference.json)\n" + ref_values
            + "\n이 값(배경·글자·포인트 색, 글꼴, 헤더 높이, 첫 화면 영역 배치)에 맞추세요. 완성 화면은 PR마다 레퍼런스와 같은 크기로 찍어 "
            "이 값과 비교하고(디자인 QA), 차이가 크면 고치게 됩니다. docs/DESIGN.md와 docs/design/은 바꾸지 마세요(서버가 되돌립니다).\n"
            if ref_values else "",
            "## 해야 할 일",
            # 작업마다 새 대화로 시작하므로 앞 작업의 결과는 문서로 넘겨받는다 (소스를 처음부터 다시 뒤지지 않게)
            f"- 먼저 AGENTS.md, docs/ROADMAP.md, docs/{HANDOFF_FILE}의 '{HANDOFF_HEADER}' 절을 읽으세요. 앞 작업이 남긴 인수인계를 믿고, "
            "이번 작업에 필요한 파일만 여세요. 저장소 전체를 다시 살피지 마세요.",
            "- 필요한 파일을 고쳐서 작업을 끝까지 구현하세요. docs/DESIGN.md가 있으면 그 디자인 기준을 따르세요.",
            "- 패키지가 필요하면 패키지 매니저의 add 명령으로 설치하세요(잠금 파일도 함께 바뀝니다).",
            "- 끝내기 전에 {checks}를 직접 실행해 모두 통과시키세요. 실패하면 고치고 다시 실행하세요.",
            "- git commit과 git push는 하지 마세요(서버가 합니다).",
            # CI 작업이 아니면 서버가 워크플로 변경을 되돌리므로 미리 알려 헛수고를 막는다
            "- .github/workflows 아래 CI 설정은 바꾸지 마세요(CI 작업이 아니면 서버가 되돌립니다)." if not DevelopmentAgent._is_ci_task(issue["title"]) else "",
            "- 마지막에 바꾼 내용을 세 줄로 요약하세요.",
            "",
            "## 빠르게 끝내는 규칙",
            "- 생각은 짧게 하세요. 단계마다 몇 문장만 생각하고 바로 도구를 쓰세요.",
            "- 아래 '저장소 구조와 설정 파일'은 이미 읽은 것으로 보고 다시 읽지 마세요.",
            "- node_modules 안의 라이브러리 소스를 뒤지지 마세요. 공식 문서의 일반적인 사용법대로 쓰고, 막히면 더 단순한 방법을 고르세요.",
            # CineHouse #9: 문서 서식을 파일마다 비교하다 40분 한도를 넘겼다. 서식 검사 실패는 서버가 자동으로 고친다
            "- 서식 검사(prettier 등)는 자동 정리 명령을 한 번 돌리고 넘어가세요. 파일마다 서식을 비교하지 마세요. 남은 서식 문제는 서버가 고칩니다.",
            E2E_RULE,
            WEB_RULE,
            f"- 끝내기 전에 docs/{HANDOFF_FILE}의 '{HANDOFF_HEADER}' 절(없으면 만듦)을 꼭 갱신하세요. 다음 작업이 소스를 다시 뒤지지 않고 이어 갈 수 있게 "
            "짧은 목록으로: 이번에 만든 것과 파일 위치, 정한 구조와 라이브러리 사용법(설정 방법 포함), 다음 작업이 지켜야 할 규칙·주의점, 남은 문제.",
            "- CHANGELOG.md에 이번 변경을 짧게 적고 버전을 올리세요. docs/ROADMAP.md의 상태·진행률은 서버가 바꾸니 건드리지 마세요. "
            "README는 명령이나 폴더 구조가 바뀐 경우에만 고치세요.",
            f"\n## 저장소 구조와 설정 파일\n{overview}" if overview else "",
        ])

    @staticmethod
    def _work_rules(title: str, screen: bool, target: str, later: List[str]) -> str:
        """작업마다 지킬 짧은 규칙. 긴 기획서·명세가 개발을 느리게 해 없앴으므로 800자를 넘기지 않는다 (시험으로 묶어 둔다)"""
        today = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d")
        lines = [
            "## 작업 규칙",
            f"- 오늘은 {today}(한국 시간)입니다. 글은 한국어로만 쓰고 한자나 다른 문자를 섞지 마세요.",
            "- 이 이슈가 맡은 것만 만드세요. 요구하지 않은 기능을 지어내지 말고, 직접 정한 것은 요약에 적으세요.",
        ]
        if later:
            # 바로 뒤 작업일수록 겹치기 쉬워 앞에서부터 몇 개만 준다
            lines.append(f"- 다른 작업의 몫이니 만들지 말고, 필요하면 가장 단순하게 연결만 하세요: {' / '.join(t[:30] for t in later[:5])}")
        if screen or "데이터" in title:
            lines.append("- 목 데이터는 AGENTS.md의 서비스 개요와 레퍼런스의 영역 제목에 맞게 쓰세요. 상관없는 주제나 lorem ipsum은 쓰지 마세요.")
        if screen:
            size = {"pc": "PC Only입니다. 데스크톱(1440px) 화면만", "mobile": "Mobile Only입니다. 모바일(390px) 화면만"}.get(
                target, "반응형입니다. 데스크톱과 모바일(1440·390px)을 모두")
            lines += [
                f"- 화면 대상은 {size} 만드세요.",
                "- docs/DESIGN.md의 레이아웃 방식이 풀페이지면 max-width 컨테이너를 넣지 마세요.",
                "- 마우스 올림·초점 표시와 로딩·오류·빈 상태를 만드세요.",
            ]
        lines.append("- 완료 기준: " + ("맡은 영역이 브라우저에서 보이고 눌렀을 때 동작하며" if screen else "이슈에 적힌 것이 동작하고 테스트가 있으며")
                     + ", 아래 검사가 모두 통과합니다.")
        return "\n".join(lines)

    @staticmethod
    def _agent_fix_task(issue_number: int, issue: Dict[str, Any], failures: List[str], feedback: List[Dict[str, Any]]) -> str:
        """PR 수정 지시: 무엇을 하던 작업인지와 CI 실패·리뷰 지적"""
        lines = [
            "이 저장소의 AGENTS.md 규칙을 따르세요.",
            "",
            f"## 이 브랜치의 작업: 이슈 #{issue_number} {issue['title']}",
            (issue.get("body") or "").strip()[:1500],
            "",
            "## 이 작업의 PR에서 발견된 문제 (모두 고치세요)",
        ]
        # 디자인 QA 차이는 CI 실패가 아니라 레퍼런스와 다른 점이다 (docs/design/reference.json 값에 맞춘다)
        lines += [f"- 레퍼런스와 다른 점(디자인 QA, docs/design/reference.json 값에 맞출 것): {x[len(design_ref.DESIGN_MARKER):].strip()}"
                  if x.startswith(design_ref.DESIGN_MARKER) else f"- CI 실패: {x}" for x in failures]
        lines += [f"- 코드 리뷰 지적 {f.get('path')}:{f.get('line')}: {(f.get('body') or '')[:800]}" for f in feedback]
        lines += [
            "",
            "## 해야 할 일",
            "- 관련 파일을 직접 읽고 원인을 찾아 고치세요. 지적이 틀렸다고 판단되면 고치지 말고 요약에 이유를 적으세요.",
            "- 끝내기 전에 {checks}를 직접 실행해 모두 통과시키세요.",
            # E2E는 CI의 E2E 실패를 고칠 때만 확인용으로 한 번 돌린다 (재테스트 #9: 고치기 회차에서 13번 돌림)
            "- CI의 화면 테스트(E2E) 실패를 고치는 작업이니, 고친 뒤 E2E는 한 번만 실행해 확인하세요. 다시 실패해도 되풀이해 돌리지 말고 요약에 적으세요."
            if any(re.search(r"e2e|playwright", x, re.I) for x in failures) else E2E_RULE,
            WEB_RULE,
            "- git commit과 git push는 하지 마세요(서버가 합니다).",
            "- 마지막에 고친 내용을 세 줄로 요약하세요.",
        ]
        if not DevelopmentAgent._is_ci_task(issue["title"], failures):
            # test-web #5: CI 실패를 워크플로를 다시 쓰는 것으로 고치려다 CI 설정을 깨뜨리고 3번 헛돌았다
            lines.append("- .github/workflows 아래 CI 설정은 바꾸지 마세요(서버가 되돌립니다). CI 실패는 코드·설정 파일 쪽에서 고치고, "
                         "CI 설정 자체가 원인이면 고치지 말고 요약에 그렇게 적으세요.")
        return "\n".join(lines)

    async def _run_agent(self, repo_path, task: str, role: str = "developer", time_limit: Optional[int] = None) -> List[str]:
        """OpenCode 에이전트로 작업하고 바뀐 파일 목록을 돌려준다 (아무것도 바꾸지 못하면 예외: 실패 코멘트로 남는다).
        시간 초과로 끝나도 그때까지 고친 것은 버리지 않는다: 뒤이은 푸시 전 검사(_check_and_fix)가 검사하고 실패하면 이어서 고친다"""
        try:
            checks = local_check.ci_scripts(repo_path, local_check._scripts(repo_path)) if (repo_path / "package.json").exists() else []
        except ValueError:
            # 충돌 표시 등으로 package.json이 깨졌으면 에이전트가 고치도록 일반 안내로 대신한다 (JSONDecodeError도 ValueError)
            checks = []
        pm = local_check.package_manager(repo_path)
        full = task.replace("{checks}", ", ".join(f"{local_check.RUN[pm]} {c}" for c in checks) or "저장소의 검사 스크립트")
        self._stop_if_cancelled()
        result = await asyncio.to_thread(agent_runner.run, repo_path, full, self.model, role, time_limit=time_limit,
                                         key=getattr(self, "_run_key", ""))
        if result.summary == agent_runner.CANCELLED_SUMMARY:
            raise Cancelled(result.summary)
        if not result.changed:
            # 정상으로 끝나고 답도 있으면 고칠 것이 없다고 판단한 것이다 (시간 초과·비정상 종료는 실패)
            error = NoChange if result.ok is True and result.timed_out is not True else RuntimeError
            raise error(f"에이전트가 파일을 바꾸지 못했습니다. 실행 기록 끝부분:\n{result.summary[-1500:]}")
        # 검사 실패 고치기 회차에 앞 실행 요약으로 넘긴다 (처음 지시 전체를 다시 주지 않으려고)
        self._last_result = result.result if isinstance(result.result, str) else ""
        self._last_timed_out = result.timed_out is True
        if result.timed_out is True:
            # 재테스트 #9: 여기서 검사 실패면 앞서 고친 것까지 전부 버렸다. 이제는 남겨 두고 검사는 _check_and_fix가 한 번만 돌린다
            logger.info(f"시간 초과로 끊겼지만 그때까지 고친 파일 {len(result.changed)}개를 남기고 푸시 전 검사로 넘깁니다")
        return result.changed

    def _stop_if_cancelled(self) -> None:
        """실행기가 돌지 않는 틈(푸시 전 검사·캡처)에 대표가 카드를 옮겼으면 다음 일을 시작하지 않는다"""
        if agent_runner.is_cancelled(getattr(self, "_run_key", "")):
            raise Cancelled(agent_runner.CANCELLED_SUMMARY)

    @staticmethod
    def _agent_check_fix_task(report: str, diff_stat: str, summary: str) -> str:
        """푸시 전 검사 실패 고치기 지시: 검사 출력·바꾼 파일·앞 실행 요약만 준다 (재테스트 #9: 처음 지시를 다시 받아 문서부터 다시 읽었다)"""
        return "\n".join([
            "이 저장소의 AGENTS.md 규칙을 따르세요.",
            "",
            "## 앞 실행에서 한 작업 (요약)",
            summary.strip()[-1500:] or "(요약 없음)",
            "",
            "## 지금까지 바꾼 파일 (git diff --stat)",
            diff_stat.strip() or "(없음)",
            "",
            "## 서버의 최종 검사가 실패했습니다. 아래 출력의 문제만 고치세요",
            f"```\n{report[-3000:]}\n```",
            "",
            "## 해야 할 일",
            "- 작업은 이미 대부분 끝났습니다. AGENTS.md 말고 문서(ROADMAP·인수인계)는 다시 읽지 말고, 검사 출력에 나온 파일만 열어 고치세요.",
            "- 고친 뒤 {checks}를 실행해 통과시키세요.",
            E2E_RULE,
            WEB_RULE,
            "- git commit과 git push는 하지 마세요(서버가 합니다).",
            "- 마지막에 고친 내용을 세 줄로 요약하세요.",
        ])

    @staticmethod
    def _agent_design_fix_task(score: int, diffs: List[str], diff_stat: str, summary: str) -> str:
        """사전 비교 미달 고치기 지시: 레퍼런스와의 차이·바꾼 파일·앞 실행 요약만 준다"""
        return "\n".join([
            "이 저장소의 AGENTS.md 규칙을 따르세요.",
            "",
            "## 앞 실행에서 한 작업 (요약)",
            summary.strip()[-1500:] or "(요약 없음)",
            "",
            "## 지금까지 바꾼 파일 (git diff --stat)",
            diff_stat.strip() or "(없음)",
            "",
            f"## 레퍼런스와 비교했더니 {score}점입니다(기준 {design_ref.PASS_SCORE}점). 아래 차이를 레퍼런스 값대로 고치세요",
            *(f"- {d}" for d in diffs),
            "",
            "## 해야 할 일",
            "- 작업은 이미 대부분 끝났습니다. AGENTS.md 말고 문서(ROADMAP·인수인계)는 다시 읽지 말고, 차이에 해당하는 화면 파일만 열어 고치세요.",
            "- 기준 값은 docs/design/reference.json에 있습니다. docs/DESIGN.md와 docs/design/은 바꾸지 마세요(서버가 되돌립니다).",
            "- 고친 뒤 {checks}를 실행해 통과시키세요.",
            E2E_RULE,
            WEB_RULE,
            "- git commit과 git push는 하지 마세요(서버가 합니다).",
            "- 마지막에 고친 내용을 세 줄로 요약하세요.",
        ])

    @staticmethod
    def _is_ci_task(title: str, failures: List[str] = ()) -> bool:
        """워크플로를 바꿔도 되는 작업: CI를 새로 만들어 달라는 PR 수정 요청, 또는 제목에 CI가 든 작업(점검의 CI 실패·CI 없음 등)"""
        return any(f.startswith(NO_CI_MARKER) for f in failures) or bool(re.search(r"\bCI\b", title or ""))

    @classmethod
    def _keep_in_scope(cls, repo_path, changed: List[str], docs_only: bool, allow_workflows: bool) -> List[str]:
        """작업 범위 밖 변경을 되돌리고 남은 변경 목록을 돌려준다"""
        if docs_only:
            # 문서 작업은 .md만 바꾼다: 설정 파일을 건드려 CI를 깨뜨리지 않게 (test-web #5: ROADMAP 작업이 package.json·.node-version까지 바꿨다)
            # (CI를 추가해 달라는 요청이면 워크플로는 남긴다: 지우면 CI 없는 저장소의 문서 PR이 영영 병합되지 않는다)
            changed = cls._revert_paths(repo_path, changed, lambda p: not p.endswith(".md") and not (allow_workflows and p.startswith(".github/workflows/")), "문서 작업이 문서가 아닌 파일을 바꿔")
        elif not allow_workflows:
            # CI와 상관없는 작업이 워크플로를 고치면 되돌린다: 모델이 CI 설정을 깨뜨리면 수정 3번을 헛돌고 멈춘다 (test-web #5)
            changed = cls._revert_paths(repo_path, changed, lambda p: p.startswith(".github/workflows/"), "CI와 상관없는 작업이 워크플로를 바꿔")
        # 레퍼런스에서 뽑은 디자인 기준(DESIGN.md·docs/design/)은 어떤 작업도 바꾸지 못한다 (wavve-copy #9가 파랑을 보라로 고쳐 썼다)
        changed = cls._revert_paths(repo_path, changed, design_ref.locked, "레퍼런스에서 뽑은 디자인 기준 파일을 바꿔")
        if not docs_only:
            # 고칠 수 없는 기준 파일을 서식 검사가 보면 CI가 영영 실패하므로 서식 검사에서 뺀다 (wavve-copy-4 #9)
            changed = sorted(set(changed) | set(design_ref.ignore_in_formatter(repo_path)))
        return changed

    @classmethod
    def _revert_paths(cls, repo_path, changed: List[str], outside, why: str) -> List[str]:
        """작업 범위 밖(outside(경로)가 참) 변경을 커밋 전에 되돌리고(새 파일은 지움) 나머지 변경 목록을 돌려준다.
        커밋은 git add -A라 changed에 없는 파일도 들어가므로 git status로 찾는다"""
        # 기본 브랜치를 합치는 중이면 되돌릴 기준은 기본 브랜치다: 거기서 온 변경을 지우면 다른 작업의 결과가 사라진다
        base = "MERGE_HEAD" if cls._merging(repo_path) else "HEAD"
        dirty = [p for p in cls._dirty_files(repo_path) if outside(p) and not (base == "MERGE_HEAD" and cls._same_as(repo_path, base, p))]
        for path in dirty:
            # 기준에 있던 파일은 되돌리고, 새로 만든 파일은 지운다 (둘 중 해당하지 않는 명령은 조용히 실패한다)
            subprocess.run(["git", "checkout", base, "--", path], cwd=repo_path, capture_output=True)
            subprocess.run(["git", "clean", "-fq", "--", path], cwd=repo_path, capture_output=True)
        if dirty:
            logger.warning(f"{why} 되돌렸습니다: {', '.join(dirty)}")
        return [p for p in changed if not outside(p)]

    @staticmethod
    def _merging(repo_path) -> bool:
        return (Path(repo_path) / ".git" / "MERGE_HEAD").exists()

    @staticmethod
    def _same_as(repo_path, base: str, path: str) -> bool:
        """작업 폴더의 파일이 그 커밋의 내용과 같은지 (둘 다 없어도 같다)"""
        committed = subprocess.run(["git", "rev-parse", "-q", "--verify", f"{base}:{path}"], cwd=repo_path, capture_output=True, text=True).stdout.strip()
        if not (Path(repo_path) / path).is_file():
            return not committed
        return committed == subprocess.run(["git", "hash-object", "--", path], cwd=repo_path, capture_output=True, text=True).stdout.strip()

    @staticmethod
    def _dirty_files(repo_path) -> List[str]:
        """작업 폴더에서 바뀌었거나 새로 생긴 파일 (git status 기준)"""
        # --no-renames: 이름을 바꾼 파일도 옛 경로(지움)와 새 경로(추가)로 나눠 받는다
        # -uall: 새 폴더 안의 파일도 하나씩 보여 준다 (폴더 이름만 나오면 파일별로 되돌릴지 판단할 수 없다)
        out = subprocess.run(["git", "status", "--porcelain", "-z", "--no-renames", "-uall"], cwd=repo_path, capture_output=True, text=True).stdout
        return [entry[3:] for entry in out.split("\0") if len(entry) > 3]

    def _prepare_branch(self, owner: str, name: str, token: str, branch: str, existing: bool):
        repo_path = self.workspace.ensure_repo(owner, name, token)
        if existing:
            self.workspace.checkout_remote_branch(repo_path, branch)
        else:
            self.workspace.create_branch(repo_path, branch)
        return repo_path

    async def _check_and_fix(self, repo_path, changed: List[str], system: str, agent_task: str = "",
                             strict: bool = False) -> List[str]:
        """푸시 전 검사(Docker 안에서 설치·lint·typecheck·test·build): 실패하면 출력을 모델에게 보여 주고 고치게 한 뒤
        다시 검사한다(최대 LOCAL_FIX_ROUNDS번). 끝내 실패해도 푸시는 한다: CI와 PR 감시가 이어받는다.
        strict=True(시간 초과한 PR 수정)면 끝내 실패할 때 변경을 버리고 RuntimeError를 낸다"""
        if not local_check.enabled():
            return changed

        async def give_up(why: str) -> List[str]:
            if strict:
                # 덜 고친 수정을 푸시하면 PR이 더 망가진다: 버리고 수정 실패로 돌려준다
                if self._merging(repo_path):
                    await asyncio.to_thread(subprocess.run, ["git", "reset", "--hard", "HEAD"], cwd=repo_path, capture_output=True)
                await asyncio.to_thread(self._revert_paths, repo_path, [], lambda _p: True, "검사를 통과하지 못한 시간 초과 수정을")
                raise RuntimeError(f"제한 시간 안에 끝내지 못했고, 그때까지 고친 것이 푸시 전 검사를 통과하지 못해 버렸어요 ({why})")
            logger.warning(f"{why} 그대로 푸시합니다(CI·PR 감시가 이어받음)")
            return changed

        # 고치기 회차의 요약이 덮어쓰기 전에 원래 작업 요약을 잡아 둔다 (두 번째 회차도 원래 작업을 알게)
        summary = getattr(self, "_last_result", "")
        # 설치가 frozen-lockfile이라 잠금 파일을 먼저 맞춘다
        await asyncio.to_thread(refresh_lockfile, repo_path)
        round_no, mechanical = 0, 0
        while True:
            self._stop_if_cancelled()
            ok, report = await asyncio.to_thread(local_check.run, repo_path)
            if ok:
                logger.info(f"푸시 전 검사 통과 (모델 수정 {round_no}번, 서버 수정 {mechanical}번)")
                return changed
            # 설정 이름이 바뀐 것처럼 서버가 기계적으로 고칠 수 있는 실패는 모델 없이 고치고 다시 검사한다 (모델 수정 횟수에 넣지 않음)
            if mechanical < 3:
                done = await asyncio.to_thread(local_check.fix_known_failure, repo_path, report)
                if done:
                    mechanical += 1
                    logger.info(f"푸시 전 검사: {done}")
                    # 서버가 고친 파일도 커밋에 들어가도록 git이 본 변경을 모두 합친다
                    changed = sorted(set(changed) | set(await asyncio.to_thread(self._dirty_files, repo_path)))
                    await asyncio.to_thread(refresh_lockfile, repo_path)
                    continue
            if round_no == LOCAL_FIX_ROUNDS:
                return await give_up(f"푸시 전 검사가 {LOCAL_FIX_ROUNDS}번 고친 뒤에도 실패해")
            if agent_task:
                # 에이전트 방식: 처음 지시 대신 검사 출력·바뀐 파일·앞 실행 요약만 주는 짧은 지시로 다시 돌린다
                stat = await asyncio.to_thread(subprocess.run, ["git", "diff", "--stat", "HEAD"], cwd=repo_path,
                                               capture_output=True, text=True)
                # git diff는 새 파일을 보여 주지 않아 바뀐 파일 목록을 함께 준다
                diff_stat = f"{stat.stdout}\n바뀐 파일: {', '.join(changed)}"
                retry = self._agent_check_fix_task(report, diff_stat, summary)
                try:
                    # 고치기 회차는 20분 한도 (재테스트 #9: 처음 작업과 같은 40분 한도로 32분을 썼다)
                    changed = sorted(set(changed) | set(await self._run_agent(repo_path, retry, time_limit=FIX_TIME_LIMIT)))
                except Cancelled:
                    raise
                except RuntimeError as e:
                    return await give_up(f"최종 검사 실패를 에이전트가 고치지 못해({e})")
                await asyncio.to_thread(refresh_lockfile, repo_path)
                round_no += 1
                continue
            prompt = (
                "방금 만든 변경을 CI와 같은 순서(설치 → lint → typecheck → test → build)로 검사했더니 실패했습니다. "
                "실패를 고치는 변경만 출력하세요.\n\n"
                f"## 검사 출력 (끝부분)\n```\n{report}\n```\n\n"
                f"## 이번에 바꾼 파일의 현재 내용\n{await asyncio.to_thread(self._read_files, repo_path, changed)}\n\n"
                "고칠 파일의 전체 내용을 아래 형식으로 출력하세요:\n\n===FILE: 파일경로===\n파일내용\n===END_FILE==="
            )
            fixes = self._parse_changes(await self._ask([{"role": "system", "content": system}, {"role": "user", "content": prompt}]))
            if not fixes or not policy.validate_changes(fixes)[0]:
                return await give_up("푸시 전 검사 실패를 고칠 변경을 받지 못해")
            changed = sorted(set(changed) | set(await asyncio.to_thread(self._apply_changes, repo_path, fixes)))
            await asyncio.to_thread(refresh_lockfile, repo_path)
            round_no += 1

    async def _design_self_check(self, repo_path, changed: List[str], title: str, agent_task: str, system: str,
                                 time_limit: Optional[int]) -> tuple:
        """PR 전 사전 비교: 작업 폴더의 앱을 디자인 QA와 똑같이 찍어 비교하고, 미달이면 차이를 보여 주고 고치게 한다.
        (바뀐 파일, (점수, 차이) 또는 비교하지 못했으면 None)"""
        try:
            ref, target = design_ref.reference_of((Path(repo_path) / design_ref.REFERENCE_JSON).read_text(encoding="utf-8"))
        except OSError:
            ref, target = None, "responsive"
        if not ref or DESIGN_SELF_ROUNDS <= 0:
            return changed, None
        verdict = None
        # 고치기 회차가 요약을 덮어쓰기 전에 원래 작업 요약을 잡아 둔다
        summary = getattr(self, "_last_result", "")
        for round_no in range(DESIGN_SELF_ROUNDS + 1):
            self._stop_if_cancelled()
            keep = Path(tempfile.mkdtemp(prefix="design-self-"))
            try:
                app = await asyncio.to_thread(design_ref.capture_app, Path(repo_path), keep, target)
            finally:
                shutil.rmtree(keep, ignore_errors=True)
            if not app:
                logger.warning("사전 비교: 앱 화면을 찍지 못해 건너뜁니다 (디자인 QA가 이어받음)")
                return changed, verdict
            verdict = design_ref.compare(ref, app, home=design_ref.is_home_task(title), top=design_ref.is_top_task(title))
            score, diffs = verdict
            logger.info(f"사전 비교 {score}점 (기준 {design_ref.PASS_SCORE}점, {round_no}번 고친 뒤)")
            if score >= design_ref.PASS_SCORE or round_no == DESIGN_SELF_ROUNDS:
                return changed, verdict
            # 처음 작업 지시 전체 대신 차이·바꾼 파일·앞 실행 요약만 준다 (검사 고치기 회차와 같은 까닭: 문서부터 다시 읽지 않게)
            stat = await asyncio.to_thread(subprocess.run, ["git", "diff", "--stat", "HEAD"], cwd=repo_path,
                                           capture_output=True, text=True)
            retry = self._agent_design_fix_task(score, diffs, f"{stat.stdout}\n바뀐 파일: {', '.join(changed)}", summary)
            try:
                changed = sorted(set(changed) | set(await self._run_agent(repo_path, retry, "screen", time_limit=time_limit)))
            except Cancelled:
                raise
            except RuntimeError as e:
                logger.warning(f"사전 비교 차이를 고치지 못했습니다 (디자인 QA가 이어받음): {e}")
                return changed, verdict
            # 고친 뒤에도 검사(lint·타입·테스트·빌드)를 통과하게 한다
            changed = await self._check_and_fix(repo_path, changed, system, agent_task)
        return changed, verdict

    async def _reference_values(self, repo: str, target: str = "") -> str:
        """저장소에 고정된 레퍼런스 값(docs/design/reference.json) 가운데 이 화면 대상의 요약. 없거나 읽지 못하면 빈 문자열"""
        raw = await self.gh("read_file", repo, design_ref.REFERENCE_JSON)
        return design_ref.reference_text(raw, target) if isinstance(raw, str) and raw.strip() else ""

    async def fix_pull_request(self, repo: str, branch: str, issue_number: int, failures: List[str], feedback: List[Dict[str, Any]]) -> Union[bool, str]:
        """CI 실패와 CodeRabbit 지적을 읽고 코드를 고쳐 같은 PR 브랜치에 푸시한다. 푸시까지 성공하면 True, 실패하면 False,
        리뷰 지적만 있었고 고칠 것이 없다고 판단해 아무것도 바꾸지 않았으면 "nochange"(PR 감시가 실패로 보지 않는다)"""
        owner, name = repo.split('/', 1)
        token = os.getenv("GITHUB_TOKEN", "")
        issue = await self.gh("get_issue", repo, issue_number)

        # 지적된 파일의 현재 내용을 프롬프트에 넣는다 (파일 전체를 다시 쓰게 하므로 원문이 필요)
        paths = sorted({f["path"] for f in feedback if f.get("path")})
        repo_path = await asyncio.to_thread(self._checkout_for_fix, owner, name, token, branch)
        # 지름길: CI 실패가 잠금 파일 때문이면 모델 없이 잠금 파일만 맞춰 푸시한다 (모델 수정 한 바퀴 약 10분 → 몇 초).
        # 리뷰 지적이 함께 있으면 쓰지 않는다: 호출자는 지적을 처리한 것으로 기록하므로 건너뛰면 지적이 사라진다
        # CI를 새로 만들어 달라는 요청도 쓰지 않는다: 잠금 파일만 올리고 끝내면 CI 워크플로가 만들어지지 않는다
        ci_request = any(f.startswith(NO_CI_MARKER) for f in failures)
        # 충돌 해결 요청: 기본 브랜치를 합쳐 충돌을 풀어야 해서 잠금 파일 지름길을 쓰지 않는다
        conflict = any(f.startswith(CONFLICT_MARKER) for f in failures)
        # 디자인 QA 차이도 잠금 파일 지름길을 쓰지 않는다 (잠금 파일만 맞춰서는 화면이 바뀌지 않는다)
        design_fix = any(f.startswith(design_ref.DESIGN_MARKER) for f in failures)
        if failures and not feedback and not ci_request and not conflict and not design_fix and await asyncio.to_thread(refresh_lockfile, repo_path):
            try:
                await asyncio.to_thread(self.workspace.commit_changes, repo_path, "fix: 잠금 파일을 package.json에 맞춤")
                await asyncio.to_thread(self.workspace.push_branch, repo_path, branch, token)
            except Exception as e:
                # 모델 경로와 같이 실패를 알려 PR 감시가 수정 실패로 처리하게 한다
                logger.warning(f"PR 수정: 잠금 파일 푸시 실패: {e}")
                return False
            logger.info(f"PR 수정: 잠금 파일만 맞춰 모델 없이 푸시했습니다 ({repo}, {branch})")
            return True
        if os.getenv("AGENT_RUNNER", "1") != "0" and not await asyncio.to_thread(agent_runner.enabled):
            # 개발과 같이 옛 방식으로 넘어가지 않는다: 실패로 돌려주면 PR 감시가 멈추고 알린다
            reasons = " / ".join(await asyncio.to_thread(agent_runner.problems)) or "실행 이미지를 쓸 수 없어요"
            logger.warning(f"PR 수정: 개발 실행기를 쓸 수 없어 고치지 않아요 ({repo}#{issue_number}): {reasons}")
            mac_notify.notify(f"PR 수정 멈춤: {name}#{issue_number}", f"개발 실행기를 쓸 수 없어요: {reasons}", key=f"stop:{repo}#{issue_number}")
            return False
        if await asyncio.to_thread(agent_runner.enabled):
            # 에이전트 방식: 실패 기록과 지적을 주고 OpenCode가 직접 읽고 고치고 검사한다
            task = self._agent_fix_task(issue_number, issue, failures, feedback)
            system = self.system_with_rules(self.system_prompt, await self.project_rules(repo))
            try:
                await self._publish(owner, name, token, branch, [], "fix: CI 실패·코드 리뷰 지적 반영", True, system, task,
                                    merge_default=conflict, allow_workflows=self._is_ci_task(issue["title"], failures),
                                    docs_only=onboarding.step_of(issue.get("body")) != 0, time_limit=FIX_TIME_LIMIT,
                                    discard_on_timeout=True, key=f"{repo}#{issue_number}")
            except Cancelled:
                logger.info(f"PR 수정: 대표가 카드를 옮겨 멈췄습니다 ({repo}#{issue_number})")
                return False
            except Exception as e:
                if isinstance(e, NoChange) and feedback and not failures:
                    logger.info(f"PR 수정: 리뷰 지적에 고칠 것이 없다고 판단했습니다 ({repo}#{issue_number})")
                    return "nochange"
                logger.warning(f"PR 수정(에이전트) 실패: {e}")
                # 멈춤 코멘트만으로는 원인을 알 수 없어 이유를 이슈에 남긴다 (긴 git 출력은 앞부분만)
                try:
                    await self.gh("add_comment", repo, issue_number, f"🔎 **PR 감시**: 수정하지 못했어요. 이유: {redact(str(e))[:500]}")
                except Exception as comment_error:
                    logger.warning(f"PR 수정 실패 이유를 남기지 못했습니다: {comment_error}")
                return False
            return True
        if conflict:
            # 옛 방식(파일 전체를 다시 씀)은 충돌 표시를 풀 수 없어 실패로 돌려준다 (PR 감시가 멈추고 알림)
            logger.warning(f"PR 수정: 충돌 해결은 에이전트 실행기가 있어야 해요 ({repo}, {branch})")
            return False
        file_context = self._read_files(repo_path, paths)
        # CI를 새로 만들어야 하는 요청이면, 모델이 명령을 지어내지 않도록 저장소 구조와 설정 파일을 보여 준다
        if any(f.startswith(NO_CI_MARKER) for f in failures):
            file_context += "\n\n## 저장소 구조와 설정 파일\n" + await asyncio.to_thread(self._project_overview, repo_path)

        problems = ""
        if failures:
            problems += "## CI 실패\n" + "\n".join(f"- {x}" for x in failures) + "\n\n"
        if feedback:
            problems += "## 코드 리뷰 지적 (CodeRabbit)\n" + "\n".join(
                f"- {f.get('path')}:{f.get('line')} {f.get('body', '')[:600]}" for f in feedback
            ) + "\n\n"

        context = self._issue_context(await self.gh("get_comments", repo, issue_number))
        prompt = (
            f"이슈 #{issue_number}: {issue['title']}\n\n{issue['body'][:1500]}\n\n"
            f"{context}\n\n"
            f"이 이슈를 구현한 PR에서 아래 문제가 발견됐습니다. 문제를 고치는 변경만 출력하세요.\n\n"
            f"{problems}## 지적된 파일의 현재 내용\n{file_context}\n\n"
            f"고칠 파일의 전체 내용을 아래 형식으로 출력하세요:\n\n===FILE: 파일경로===\n파일내용\n===END_FILE==="
        )
        system = self.system_with_rules(self.system_prompt, await self.project_rules(repo))
        response = await self._ask([{"role": "system", "content": system}, {"role": "user", "content": prompt}])

        changes = self._parse_changes(response)
        if not changes:
            saved = self._save_unparsed(repo, issue_number, response)
            logger.warning(f"PR 수정: 모델 응답에서 파일 변경을 읽지 못했습니다: {saved}")
            return False
        ok, reason = policy.validate_changes(changes)
        if not ok:
            logger.warning(f"PR 수정: 정책 위반으로 푸시하지 않습니다: {reason}")
            return False
        try:
            await self._publish(owner, name, token, branch, changes, "fix: CI 실패·코드 리뷰 지적 반영", True, system,
                                allow_workflows=self._is_ci_task(issue["title"], failures),
                                docs_only=onboarding.step_of(issue.get("body")) != 0)
        except Exception as e:
            logger.warning(f"PR 수정 푸시 실패: {e}")
            return False
        return True

    @staticmethod
    def _issue_context(comments: List[Dict[str, str]]) -> str:
        """이슈 코멘트에서 착수 때 대표가 답한 것과 지금까지의 재작업 사유를 모은다 (없으면 빈 문자열).
        v2.0.0: 기획서·디자인 명세는 없앴다. 개발자가 이슈와 대표 답변을 직접 읽는다 (옛 이슈에 남은 문서도 넣지 않는다)"""
        parts = []
        answers = kickoff.answers_text(comments)
        if answers:
            # 착수에서 대표가 정한 것: 그대로 따른다
            parts.append(f"## 대표 답변 (착수에서 정함. 그대로 따를 것)\n{answers}")
        reasons = kickoff.rework_reasons(comments)
        if reasons:
            # 대표가 돌려보낸 이유: 이번 작업에서 반드시 고쳐야 한다
            parts.append("## 재작업 요청 (반드시 반영)\n" + "\n".join(f"- {r}" for r in reasons))
        return "\n\n".join(parts)

    # 프로젝트가 어떤 도구를 쓰는지 알려 주는 파일들 (CI 명령을 정할 근거)
    MANIFESTS = ["package.json", "pyproject.toml", "requirements.txt", "Makefile", "go.mod", "Cargo.toml", "pom.xml", "build.gradle", "Gemfile"]

    def _project_overview(self, repo_path, max_files: int = 200, per_file: int = 3000) -> str:
        """파일 목록(앞 200개)과 설정 파일 내용을 모아 돌려준다"""
        listing = ""
        try:
            out = subprocess.run(["git", "ls-files"], cwd=str(repo_path), capture_output=True, text=True, timeout=60).stdout
            listing = "\n".join(out.splitlines()[:max_files])
        except Exception as e:
            listing = f"(파일 목록을 읽지 못했습니다: {e})"
        parts = [f"### 파일 목록\n{listing}"]
        for name in self.MANIFESTS:
            f = repo_path / name
            if f.is_file():
                parts.append(f"### {name}\n```\n{f.read_text(encoding='utf-8', errors='replace')[:per_file]}\n```")
        return "\n\n".join(parts)

    def _overview_for(self, owner: str, name: str, token: str) -> str:
        """작업 폴더를 기본 브랜치 최신으로 맞추고 파일 목록·설정 파일을 모아 돌려준다"""
        return self._project_overview(self.workspace.ensure_repo(owner, name, token))

    def _checkout_for_fix(self, owner: str, name: str, token: str, branch: str):
        """작업공간을 최신으로 만들고 PR 브랜치로 이동한 뒤 경로를 돌려준다"""
        repo_path = self.workspace.ensure_repo(owner, name, token)
        self.workspace.checkout_remote_branch(repo_path, branch)
        return repo_path

    def _read_files(self, repo_path, paths: List[str], limit: int = 30000) -> str:
        """파일 내용을 모아 하나의 문자열로 (프롬프트가 너무 커지지 않게 전체 길이를 제한)"""
        parts, used = [], 0
        for rel in paths:
            f = (repo_path / rel).resolve()
            # 저장소 밖 경로나 없는 파일은 건너뛴다
            if repo_path.resolve() not in f.parents or not f.is_file():
                continue
            text = f.read_text(encoding="utf-8", errors="replace")
            if used + len(text) > limit:
                break
            parts.append(f"### {rel}\n```\n{text}\n```")
            used += len(text)
        return "\n\n".join(parts) or "(파일 내용 없음)"

    # 파일 블록: 모델이 "=== FILE: 경로 ===" 처럼 공백을 넣거나 경로를 `로 감싸도 읽는다
    _FILE_BLOCK = re.compile(r'===\s*FILE:\s*(.+?)\s*===[ \t]*\n(.*?)\n?===\s*END_FILE\s*===', re.DOTALL)
    # 내용 전체를 감싼 코드 블록 울타리 (```lang ... ```)
    _FENCE = re.compile(r'^\s*```[^\n]*\n(.*?)\n?```\s*$', re.DOTALL)

    def _parse_changes(self, response: str) -> List[Dict[str, Any]]:
        """LLM 응답에서 파일 변경 파싱"""
        changes = []
        # 생각 과정(<think>…</think>)에 적은 예시 블록을 변경으로 오해하지 않게 지운다
        response = re.sub(r"<think>.*?</think>", "", response or "", flags=re.DOTALL)
        for match in self._FILE_BLOCK.finditer(response):
            path = match.group(1).strip().strip("`").strip()
            content = match.group(2)
            fenced = self._FENCE.match(content)
            if fenced:
                content = fenced.group(1) + "\n"
            if path and content.strip():
                changes.append({"path": path, "content": content})
        return changes

    async def _ask(self, messages: List[Dict[str, str]]) -> str:
        """모델에 묻는다. 생각만 하다 출력 한도에 걸려 본문이 비면, 생각을 줄이라는 지시를 붙여 한 번 더 묻는다"""
        response = await self.llm.chat(messages, model=self.model, preset=self.preset)
        if (response or "").strip():
            return response
        logger.warning("개발 모델 응답이 비어 생각을 줄이라는 지시를 붙여 다시 요청합니다")
        retry = [*messages[:-1], {**messages[-1], "content": messages[-1]["content"] + BRIEF_RETRY}]
        return await self.llm.chat(retry, model=self.model, preset=self.preset)

    @staticmethod
    def _save_unparsed(repo: str, issue_number: int, response: str) -> str:
        """변경을 읽지 못한 모델 응답을 파일로 남긴다 (원인을 볼 수 있게). 저장한 경로"""
        folder = Path(os.getenv("LLM_TRACE_DIR", "logs/llm-responses"))
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{repo.replace('/', '_')}-{issue_number}-{time.strftime('%Y%m%d-%H%M%S')}.txt"
        path.write_text(response or "(빈 응답)", encoding="utf-8")
        return str(path)

    def _apply_changes(self, repo_path, changes: List[Dict[str, Any]]) -> List[str]:
        """변경된 파일을 워크스페이스에 적용"""
        changed = []
        root = repo_path.resolve()
        for change in changes:
            file_path = (repo_path / change['path']).resolve()
            # 정책 검사를 지나쳐도 작업 폴더 밖(심볼릭 링크 포함)에는 절대 쓰지 않는다
            if root not in file_path.parents:
                raise ValueError(f"저장소 밖 경로에는 쓸 수 없습니다: {change['path']}")

            # 하위 디렉토리가 없으면 생성
            file_path.parent.mkdir(parents=True, exist_ok=True)

            with open(file_path, 'w', encoding='utf-8') as f:
                f.write(change['content'])

            changed.append(change['path'])

        return changed

    @staticmethod
    def _pr_title(issue_title: str, changed_files: List[str]) -> str:
        """PR 제목: 이슈 제목 앞의 [..] 접두사는 빼고(PR 종류와 겹친다), 문서(.md)만 바뀌면 docs:, 아니면 feat:"""
        title = re.sub(r"^\s*\[[^\]]*\]\s*", "", issue_title).strip() or issue_title
        kind = "docs" if changed_files and all(f.lower().endswith(".md") for f in changed_files) else "feat"
        return f"{kind}: {title[:60]}"

    def _slug(self, title: str) -> str:
        """이슈 제목을 브랜치용 슬러그로 변환"""
        import unicodedata
        # 한글 등 유니코드 유지, 공백만 하이픈으로
        slug = unicodedata.normalize('NFC', title)
        slug = re.sub(r'[^\w\s-]', '', slug, flags=re.UNICODE)
        slug = re.sub(r'[\s]+', '-', slug).strip('-').lower()
        return slug[:30]

    def _short_title(self, title: str) -> str:
        """커밋 메시지용 짧은 제목"""
        return title[:50]

    def _pr_body(self, issue_number: int, changed_files: List[str]) -> str:
        """PR 본문 생성"""
        files_list = '\n'.join(f"- `{f}`" for f in changed_files)

        return f"""
## 이슈 #{issue_number} 완료

**변경된 파일:**
{files_list}

관련 이슈: #{issue_number}
(이슈는 PR이 병합되면 서버가 닫아요. closes 키워드를 쓰면 병합 순간 닫혀 병합 뒤 처리를 건너뛰어서 쓰지 않아요)
"""

    async def validate_output(self, task: Dict[str, Any], result: Dict[str, Any]) -> bool:
        """출력 검증"""
        required_keys = ["status", "files_changed"]

        return all(key in result for key in required_keys)
