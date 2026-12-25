"""
PixelCorp GitHub Client
GitHub API 클라이언트 (이슈, 라벨, PR)
Rate limit 및 토큰 만료 감지 로직 포함
"""

import os
import re
import time
from itertools import islice

import requests
from github import Github, GithubException, RateLimitExceededException
from typing import List, Dict, Any, Optional, Union
from urllib3.util.retry import Retry

from logger import get_logger
from redact import redact

logger = get_logger("github")


def github_retry() -> Retry:
    """GitHub 서버 오류(5xx)만 짧게 다시 시도한다. PyGithub 기본 재시도(GithubRetry)는 요청 한도(403·429)에 걸리면
    재설정 시각까지 잠들어, 서버 시작과 API가 수십 분 멈췄다(2026-12-22). 한도는 _check_rate_limit이 따로 막는다.
    다시 보내도 같은 결과인 요청(GET·PUT·DELETE 등, urllib3 기본)만 재시도한다: POST를 다시 보내면 이슈·코멘트가 두 번 생길 수 있다"""
    return Retry(total=3, backoff_factor=1, status_forcelist=[500, 502, 503, 504], raise_on_status=False)


class RateLimited(Exception):
    """GitHub 요청 한도에 걸렸다. wait초 뒤에 풀린다 (기다릴지는 부른 쪽이 정한다)"""

    def __init__(self, message: str, wait: float):
        super().__init__(message)
        self.wait = wait


def _clean(body: Any) -> Any:
    """GitHub에 올리는 글에서 토큰을 가린다 (글이 아니면 그대로)"""
    return redact(body) if isinstance(body, str) else body


# 저장소에 쓸 수 있을지 모르는 사람 (GitHub의 author_association). 읽기만 하는 협업자·조직원도 있어 권한을 따로 읽는다.
# 공개 저장소에는 누구나 이슈와 코멘트를 달 수 있다
INSIDERS = {"MEMBER", "COLLABORATOR"}
WRITE_PERMISSIONS = {"admin", "maintain", "write"}
# 서버가 흐름을 정하는 데 쓰는 숨은 표식 (계획·작업 순서·점검 등)
_HIDDEN_MARK = re.compile(r"<!--.*?(-->|\Z)", re.S)


def _is_reviewer(user: Any, reviewer: str) -> bool:
    """그 리뷰어의 계정인지. 이름이 비슷한 다른 계정의 글을 리뷰로 받아 개발자에게 넘기지 않게 정확히 비교한다"""
    return ((user.login if user else "") or "").lower() in (reviewer, f"{reviewer}[bot]")


def _own_agent_pull(pr: Any, repo: str, prefix: str) -> bool:
    """이 저장소에 올린 에이전트 브랜치의 PR인지. 포크에서 같은 이름의 브랜치로 연 PR은 에이전트의 것이 아니다"""
    source = pr.head.repo.full_name if pr.head.repo else ""
    return pr.head.ref.startswith(prefix) and source.lower() == repo.lower()


def make_github(token: str, **kwargs) -> Github:
    """서버의 모든 GitHub 클라이언트를 같은 재시도 설정으로 만든다"""
    return Github(token, retry=github_retry(), **kwargs)


class GitHubClient:
    """GitHub API 클라이언트 (에러 핸들링 포함)"""
    
    def __init__(self):
        self.token = os.getenv("GITHUB_TOKEN", "")
        # 한 쪽에 100개씩 받아 페이지 왕복을 줄인다 (기본 30개)
        self.client = make_github(self.token, per_page=100) if self.token else None
    
    # 남은 요청 수가 이보다 적으면 새 요청을 보내지 않는다
    RATE_LIMIT_FLOOR = 10

    def _check_rate_limit(self):
        """남은 요청 수가 거의 없으면 기다리지 않고 바로 실패시킨다

        값은 직전 응답 헤더에서 읽으므로 추가 호출이 없다(첫 요청 전에만 한 번 조회).
        재설정까지 sleep하면 작업 스레드가 길게는 한 시간 붙잡히므로 대기하지 않는다.
        """
        # 테스트용 가짜 클라이언트에는 이 값이 없다
        if not isinstance(self.client, Github):
            return
        remaining, limit = self.client.rate_limiting
        reset = self.client.rate_limiting_resettime
        # 한도가 10% 아래로 떨어지면 재설정 주기마다 한 번 경고한다 (바닥나기 전에 알 수 있게, 2026-12-22 계정 제한 뒤)
        if limit > 0 and 0 <= remaining < limit * 0.1 and getattr(self, "_warned_reset", None) != reset:
            self._warned_reset = reset
            logger.warning(f"GitHub API 요청 한도가 얼마 남지 않았습니다(남은 {remaining}/{limit}회, 약 {max(0, int(reset - time.time()))}초 후 재설정)")
        wait = int(reset - time.time())
        # 남은 횟수는 직전 응답 값이다: 풀리는 시각이 지났으면 요청을 보내야 새 값으로 바뀐다 (막아 두면 영영 막힌다)
        if 0 <= remaining < self.RATE_LIMIT_FLOOR and wait > 0:
            raise RateLimited(f"GitHub API 요청 한도가 거의 소진되었습니다(남은 {remaining}회, 약 {wait}초 후 재설정)", wait)
    
    def remaining_requests(self) -> Optional[int]:
        """직전 응답 기준 남은 GitHub API 요청 수 (모르면 None, 추가 호출 없음)"""
        if not isinstance(self.client, Github):
            return None
        try:
            remaining, limit = self.client._Github__requester.rate_limiting
            return remaining if limit > 0 else None
        except Exception:
            return None

    def _handle_github_error(self, e: GithubException, operation: str) -> None:
        """GitHub API 오류 핸들링"""
        if isinstance(e, RateLimitExceededException):
            # sleep으로 대기하면 서버 전체가 멈추므로, 재설정 시각만 알리고 즉시 실패시킨다
            # PyGithub은 헤더 이름을 소문자로 준다. 짧은 시간에 몰린 요청 제한은 retry-after로 알려 준다
            headers = {k.lower(): v for k, v in (e.headers or {}).items()}
            if headers.get("retry-after"):
                wait = int(headers["retry-after"])
            elif headers.get("x-ratelimit-reset"):
                wait = max(0, int(headers["x-ratelimit-reset"]) - int(time.time()))
            else:
                wait = 60
            raise RateLimited(f"Rate limit 초과로 {operation} 실패 (약 {wait}초 후 재설정)", wait)
        
        elif e.status == 401:
            # 토큰 만료 또는 무효
            raise Exception(f"GitHub 인증 실패. 토큰을 확인하세요: {operation}")
        
        elif e.status == 403:
            # 권한 부족 (token scopes 문제)
            raise Exception(f"GitHub 권한 부족: {operation}")
        
        elif e.status == 404:
            # 리소스 없음
            raise Exception(f"GitHub 리소스 없음: {operation}")
        
        else:
            # 기타 오류
            raise Exception(f"GitHub API 오류 ({operation}): {e}")
    
    def get_repos(self, max_count: int = 100) -> List[Dict[str, Any]]:
        """계정의 저장소 목록 조회 (업데이트 순)"""
        try:
            self._check_rate_limit()
            user = self.client.get_user()
            # type="owner"는 본인이 소유한 저장소만, sort="updated"는 최근 업데이트 순
            repos = user.get_repos(sort="updated", type="owner")

            result = []
            for repo in list(repos)[:max_count]:  # rate limit 고려
                result.append({
                    "name": repo.name,
                    "full_name": repo.full_name,
                    "private": repo.private
                })
            return result
        except GithubException as e:
            self._handle_github_error(e, "저장소 목록 조회")
            raise

    # 권한 캐시 ((저장소, 계정) → (읽은 시각, 쓸 수 있는지)). 코멘트마다 API를 부르지 않는다
    PERMISSION_TTL_SECONDS = 600

    def _can_write(self, repo: str, login: str) -> bool:
        """그 계정이 저장소에 쓸 수 있는지. 일시 오류는 예외로 알린다 (외부인으로 보면 대표의 보류를 놓친다)"""
        cache = self.__dict__.setdefault("_permissions", {})
        cached = cache.get((repo, login))
        if cached and time.time() - cached[0] < self.PERMISSION_TTL_SECONDS:
            return cached[1]
        try:
            allowed = self.client.get_repo(repo, lazy=True).get_collaborator_permission(login) in WRITE_PERMISSIONS
        except GithubException as e:
            # 협업자가 아니거나 토큰이 권한을 볼 수 없는 저장소
            if e.status not in (403, 404) or isinstance(e, RateLimitExceededException):
                raise
            allowed = False
        cache[(repo, login)] = (time.time(), allowed)
        return allowed

    def _trusted(self, repo: str, item: Any) -> bool:
        """이슈·코멘트를 저장소에 쓸 수 있는 사람이 썼는지"""
        # PyGithub 2.5에는 이 속성이 없고, raw_data는 항목마다 다시 조회하므로 목록 응답에 든 값을 바로 읽는다
        raw = getattr(item, "_rawData", None)
        association = raw.get("author_association") if isinstance(raw, dict) else None
        if association in INSIDERS:
            return bool(item.user) and self._can_write(repo, item.user.login)
        if association:
            return association == "OWNER"
        # 응답에 값이 없으면 토큰 계정이 쓴 것만 믿는다
        if not getattr(self, "_login", ""):
            self._login = self.client.get_user().login
        return bool(item.user) and item.user.login == self._login

    def _issue_body(self, issue: Any, trusted: bool) -> str:
        """이슈 본문. 외부인이 쓴 본문의 숨은 표식은 지운다 (계획 이슈나 다음 차례 작업으로 꾸미지 못하게)"""
        return (issue.body or "") if trusted else _HIDDEN_MARK.sub("", issue.body or "")

    # AGENTS.md 짧은 캐시 (저장소 → (읽은 시각, 내용)). 에이전트가 연달아 실행돼도 API 호출을 줄인다
    _agents_md_cache: Dict[str, tuple] = {}
    AGENTS_MD_TTL_SECONDS = 60

    def get_agents_md(self, repo: str) -> str:
        """저장소 루트의 AGENTS.md 내용을 읽는다 (없으면 빈 문자열). 에이전트들이 같은 프로젝트 규칙을 따르게 하기 위함"""
        cached = self._agents_md_cache.get(repo)
        if cached and time.time() - cached[0] < self.AGENTS_MD_TTL_SECONDS:
            return cached[1]
        text = ""
        try:
            self._check_rate_limit()
            content = self.client.get_repo(repo).get_contents("AGENTS.md")
            # 디렉터리거나(목록이 돌아옴) 파일이 아니면 무시
            if not isinstance(content, list):
                text = content.decoded_content.decode("utf-8", errors="replace")
        except GithubException as e:
            # 파일이 없는 저장소는 정상(규칙 없이 진행). 그 밖의 오류만 알린다
            if e.status != 404:
                self._handle_github_error(e, "AGENTS.md 조회")
                raise
        self._agents_md_cache[repo] = (time.time(), text)
        return text

    def read_file(self, repo: str, path: str) -> str:
        """기본 브랜치의 파일 내용 (없으면 빈 문자열)"""
        try:
            self._check_rate_limit()
            content = self.client.get_repo(repo).get_contents(path)
            if isinstance(content, list):
                return ""
            return content.decoded_content.decode("utf-8", errors="replace")
        except GithubException as e:
            if e.status == 404:
                return ""
            self._handle_github_error(e, f"{path} 조회")
            raise

    def create_repo(self, name: str, description: str = "", private: bool = False) -> str:
        """토큰 계정에 저장소를 만든다 (README로 main 브랜치와 첫 커밋을 만든다). 전체 이름(owner/name)을 돌려준다"""
        try:
            self._check_rate_limit()
            created = self.client.get_user().create_repo(name, description=description, private=private, auto_init=True)
            return created.full_name
        except GithubException as e:
            self._handle_github_error(e, "저장소 생성")
            raise

    def get_issue(self, repo: str, issue_number: int) -> Dict[str, Any]:
        """이슈 조회"""
        try:
            self._check_rate_limit()
            repo_obj = self.client.get_repo(repo)
            issue = repo_obj.get_issue(issue_number)
            trusted = self._trusted(repo, issue)
            return {
                "number": issue.number,
                "title": issue.title,
                "body": self._issue_body(issue, trusted),
                "trusted": trusted,
                "state": issue.state,
                "repo": repo,
                "labels": [label.name for label in issue.labels],
                # 소요 시간 기록에 쓴다
                "created_at": issue.created_at.isoformat() if issue.created_at else None,
                "closed_at": issue.closed_at.isoformat() if issue.closed_at else None,
            }
        except GithubException as e:
            self._handle_github_error(e, "이슈 조회")
            raise
    
    def get_issues(self, repo: str, state: str = "open", labels: List[str] = None, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """이슈 목록 조회 (limit이 있으면 앞에서부터 그 개수까지만 읽는다: 닫힌 이슈가 많을 때 API 호출을 줄이기 위함)"""
        try:
            self._check_rate_limit()
            # lazy=True: 저장소 정보 조회(GET /repos) 왕복 없이 바로 이슈 목록을 요청한다
            repo_obj = self.client.get_repo(repo, lazy=True)
            
            # labels가 None이면 전달하지 않음 (PyGithub는 None을 받지 않음)
            if labels is not None:
                issues = repo_obj.get_issues(state=state, labels=labels)
            else:
                issues = repo_obj.get_issues(state=state)
            
            result = []
            # GitHub 이슈 API는 PR도 이슈로 돌려주므로 PR은 제외한다
            for issue in issues:
                if issue.pull_request:
                    continue
                trusted = self._trusted(repo, issue)
                result.append({
                    "number": issue.number,
                    "title": issue.title,
                    "body": self._issue_body(issue, trusted),
                    # 저장소에 쓸 수 있는 사람이 등록했는지 (아니면 서버가 스스로 시작하지 않는다)
                    "trusted": trusted,
                    "state": issue.state,
                    "repo": repo,
                    "labels": [label.name for label in issue.labels],
                    # 대기 칸을 등록순으로 보여 주는 데 쓴다
                    "created_at": issue.created_at.isoformat() if issue.created_at else None,
                    "closed_at": issue.closed_at.isoformat() if issue.closed_at else None,
                })
                if limit is not None and len(result) >= limit:
                    break
            return result
        except GithubException as e:
            self._handle_github_error(e, "이슈 목록 조회")
            raise
    
    def create_issue(self, repo: str, title: str, body: str, labels: List[str] = None) -> Dict[str, Any]:
        """이슈 생성 (PyGithub은 labels=None 불가 → 빈 리스트로 변환해 전달)"""
        try:
            self._check_rate_limit()
            repo_obj = self.client.get_repo(repo)
            issue = repo_obj.create_issue(title=title, body=_clean(body), labels=labels or [])
            return {
                "number": issue.number,
                "title": issue.title,
                "body": issue.body or ""
            }
        except GithubException as e:
            self._handle_github_error(e, "이슈 생성")
            raise
    
    def get_comments(self, repo: str, issue_number: int) -> List[Dict[str, str]]:
        """이슈 코멘트 목록 (오래된 순). 진행 표식·대표 답변·온보딩 문답을 읽는 데 쓰므로, 저장소에 쓸 수 있는 사람의 것만 준다
        (외부인이 대표 답변이나 보류처럼 꾸민 코멘트로 흐름을 바꾸거나 개발 지시에 끼어들지 못하게)"""
        try:
            self._check_rate_limit()
            issue = self.client.get_repo(repo).get_issue(issue_number)
            return [{"user": c.user.login if c.user else "", "body": c.body or "",
                     "created_at": c.created_at.isoformat() if c.created_at else None} for c in issue.get_comments() if self._trusted(repo, c)]
        except GithubException as e:
            self._handle_github_error(e, "코멘트 조회")
            raise

    def issue_activity(self, repo: str, issue_number: int, limit: int = 5) -> Dict[str, Any]:
        """상세 창용: 최근 코멘트(새 것이 아래)와 이 이슈의 에이전트 PR(브랜치 agent/issue-<번호>-)"""
        try:
            self._check_rate_limit()
            repo_obj = self.client.get_repo(repo, lazy=True)
            issue = repo_obj.get_issue(issue_number)
            everything = list(issue.get_comments())
            comments = everything[-limit:]
            prefix = f"agent/issue-{issue_number}-"
            pulls = []
            # 최근 PR 30개만 본다 (오래된 PR까지 훑으면 호출이 늘어난다)
            for pr in islice(repo_obj.get_pulls(state="all", sort="created", direction="desc"), 30):
                if _own_agent_pull(pr, repo, prefix):
                    pulls.append({"number": pr.number, "url": pr.html_url, "state": "merged" if pr.merged_at else pr.state})
            return {
                "comments": [
                    {"user": c.user.login if c.user else "", "body": c.body or "", "url": c.html_url,  # 상세 창은 첫 줄만 보이고 자세한 내용은 이 주소로 연다
                     "created_at": c.created_at.isoformat()}
                    for c in comments
                ],
                "pulls": pulls,
                # 소요 시간 계산용: 이슈의 생성·종료 시각과 모든 코멘트의 시각·첫 줄
                "created_at": issue.created_at.isoformat() if issue.created_at else None,
                "closed_at": issue.closed_at.isoformat() if issue.closed_at else None,
                "marks": [{"created_at": c.created_at.isoformat(), "body": (c.body or "")[:120]} for c in everything],
            }
        except GithubException as e:
            self._handle_github_error(e, "이슈 진행 기록 조회")
            raise

    def add_comment(self, repo: str, issue_number: int, body: str) -> bool:
        """이슈에 코멘트 추가 (에이전트 결과·승인 요청 기록용)"""
        try:
            self._check_rate_limit()
            issue = self.client.get_repo(repo).get_issue(issue_number)
            issue.create_comment(_clean(body))
            return True
        except GithubException as e:
            self._handle_github_error(e, "코멘트 추가")
            raise

    def replace_label_group(self, repo: str, issue_number: int, prefix: str, new_label: str) -> List[str]:
        """prefix로 시작하는 라벨(stage/, priority/ 등)을 모두 지우고 new_label 하나만 남긴다.

        이슈를 한 번만 조회하고, 전체 라벨을 한 번에 덮어써 중간 실패로 라벨이 사라지는 일을 막는다.
        변경 후 전체 라벨 목록을 반환한다.
        """
        try:
            self._check_rate_limit()
            issue = self.client.get_repo(repo).get_issue(issue_number)
            kept = [label.name for label in issue.labels if not label.name.startswith(prefix)]
            new_labels = kept + [new_label]
            issue.set_labels(*new_labels)
            return new_labels
        except GithubException as e:
            self._handle_github_error(e, "라벨 교체")
            raise

    def add_label(self, repo: str, issue_number: int, label: str) -> None:
        """라벨 하나를 붙인다 (저장소에 없는 라벨이면 GitHub가 만든다)"""
        try:
            self._check_rate_limit()
            self.client.get_repo(repo).get_issue(issue_number).add_to_labels(label)
        except GithubException as e:
            self._handle_github_error(e, "라벨 추가")
            raise

    def remove_label(self, repo: str, issue_number: int, label: str) -> None:
        """라벨 하나를 뗀다 (붙어 있지 않으면 아무 일도 하지 않는다)"""
        try:
            self._check_rate_limit()
            issue = self.client.get_repo(repo).get_issue(issue_number)
            if any(l.name == label for l in issue.labels):
                issue.remove_from_labels(label)
        except GithubException as e:
            self._handle_github_error(e, "라벨 제거")
            raise

    def repo_exists(self, repo: str) -> bool:
        """저장소가 있는지 (지워진 저장소의 기록을 정리할 때 쓴다). 없다고 확인될 때만 False, 그 밖의 오류는 그대로 올린다"""
        try:
            self._check_rate_limit()
            self.client.get_repo(repo)
            return True
        except GithubException as e:
            if e.status == 404:
                return False
            self._handle_github_error(e, "저장소 조회")
            raise

    def set_issue_state(self, repo: str, issue_number: int, state: str) -> bool:
        """이슈를 열거나 닫는다 (이미 그 상태면 호출하지 않는다)"""
        try:
            self._check_rate_limit()
            issue = self.client.get_repo(repo).get_issue(issue_number)
            if issue.state != state:
                issue.edit(state=state)
            return True
        except GithubException as e:
            self._handle_github_error(e, "이슈 상태 변경")
            raise

    def create_branch(self, repo: str, base: str, new_branch: str) -> bool:
        """브랜치 생성"""
        try:
            self._check_rate_limit()
            repo_obj = self.client.get_repo(repo)
            base_branch = repo_obj.get_branch(base)
            repo_obj.create_git_ref(
                ref=f"refs/heads/{new_branch}",
                sha=base_branch.commit.sha
            )
            return True
        except GithubException as e:
            self._handle_github_error(e, "브랜치 생성")
            raise
    
    def default_branch(self, repo: str) -> str:
        """저장소의 기본 브랜치 이름 (보통 main)"""
        try:
            self._check_rate_limit()
            return self.client.get_repo(repo).default_branch
        except GithubException as e:
            self._handle_github_error(e, "기본 브랜치 조회")
            raise

    def put_file(self, repo: str, path: str, content: Union[str, bytes], message: str, branch: str) -> None:
        """브랜치에 파일을 커밋한다 (작업 공간 없이 API로 올린다). 이미 있으면 고치고(sha 필요), 없으면 새로 만든다"""
        try:
            self._check_rate_limit()
            r = self.client.get_repo(repo)
            try:
                existing = r.get_contents(path, ref=branch)
            except GithubException as e:
                if e.status != 404:
                    raise
                existing = None
            if existing is not None and not isinstance(existing, list):
                r.update_file(path, message, content, existing.sha, branch=branch)
            else:
                r.create_file(path, message, content, branch=branch)
            # 방금 올린 AGENTS.md를 바로 읽을 수 있도록 캐시를 비운다
            self._agents_md_cache.pop(repo, None)
        except GithubException as e:
            self._handle_github_error(e, "파일 올리기")
            raise

    def create_pr(self, repo: str, title: str, body: str, head: str, base: str) -> Dict[str, Any]:
        """PR 생성"""
        try:
            self._check_rate_limit()
            repo_obj = self.client.get_repo(repo)
            pr = repo_obj.create_pull(title=title, body=_clean(body), head=head, base=base)
            return {
                "number": pr.number,
                "title": pr.title,
                "url": pr.html_url
            }
        except GithubException as e:
            self._handle_github_error(e, "PR 생성")
            raise
    
    def branch_head_sha(self, repo: str, branch: Optional[str] = None) -> str:
        """브랜치(없으면 기본 브랜치)의 최신 커밋 SHA"""
        try:
            self._check_rate_limit()
            r = self.client.get_repo(repo)
            return r.get_branch(branch or r.default_branch).commit.sha
        except GithubException as e:
            self._handle_github_error(e, "브랜치 최신 커밋 조회")
            raise

    def security_updates_enabled(self, repo: str) -> bool:
        """Dependabot 보안 업데이트(취약한 의존성을 고치는 PR 자동 생성)가 켜져 있는지"""
        res = requests.get(
            f"https://api.github.com/repos/{repo}/automated-security-fixes",
            headers={"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json"},
            timeout=30,
        )
        return res.status_code == 200 and bool(res.json().get("enabled"))

    def enable_security_updates(self, repo: str) -> None:
        """Dependabot 보안 업데이트를 켠다 (GitHub가 취약한 의존성을 고치는 PR을 직접 올린다)"""
        res = requests.put(
            f"https://api.github.com/repos/{repo}/automated-security-fixes",
            headers={"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json"},
            timeout=30,
        )
        if res.status_code not in (200, 204):
            raise RuntimeError(f"Dependabot 보안 업데이트를 켜지 못했습니다 ({res.status_code}: {res.text[:200]})")

    def enable_vulnerability_alerts(self, repo: str) -> None:
        """저장소의 Dependabot 보안 경고를 켠다 (토큰에 저장소 관리 권한이 필요하다)"""
        try:
            self._check_rate_limit()
            if not self.client.get_repo(repo).enable_vulnerability_alert():
                raise RuntimeError("GitHub가 Dependabot 경고 켜기를 거부했습니다 (토큰 권한 확인)")
        except GithubException as e:
            self._handle_github_error(e, "Dependabot 경고 켜기")
            raise

    def has_workflows(self, repo: str) -> bool:
        """기본 브랜치에 GitHub Actions 워크플로 파일이 하나라도 있는지"""
        try:
            self._check_rate_limit()
            contents = self.client.get_repo(repo).get_contents(".github/workflows")
            files = contents if isinstance(contents, list) else [contents]
            return any(f.path.endswith((".yml", ".yaml")) for f in files)
        except GithubException as e:
            if e.status == 404:
                return False
            self._handle_github_error(e, "워크플로 확인")
            raise

    def update_pr_branch(self, repo: str, pr_number: int) -> bool:
        """PR 브랜치에 기본 브랜치를 합쳐 넣는다 (GitHub의 Update branch). 충돌로 못 합치면 False"""
        try:
            self._check_rate_limit()
            return bool(self.client.get_repo(repo).get_pull(pr_number).update_branch())
        except GithubException as e:
            # 422: 자동으로 합칠 수 없는 충돌
            if e.status == 422:
                return False
            self._handle_github_error(e, "PR 브랜치 갱신")
            raise

    def open_agent_pull(self, repo: str, issue_number: int) -> Optional[Dict[str, Any]]:
        """이 이슈로 에이전트가 올린 열린 PR (브랜치가 agent/issue-번호- 로 시작). 없으면 None"""
        try:
            self._check_rate_limit()
            prefix = f"agent/issue-{issue_number}-"
            for pr in self.client.get_repo(repo).get_pulls(state="open"):
                if _own_agent_pull(pr, repo, prefix):
                    return {"number": pr.number, "branch": pr.head.ref, "url": pr.html_url}
            return None
        except GithubException as e:
            self._handle_github_error(e, "열린 PR 조회")
            raise

    def last_agent_pull(self, repo: str, issue_number: int) -> Optional[Dict[str, Any]]:
        """이 이슈로 에이전트가 올린 가장 최근 PR (열림·닫힘·병합 모두). 없으면 None.
        배포 코멘트가 없어도(병합 직후 서버가 꺼짐, 사람이 직접 병합) 실제로 병합됐는지 판단하는 데 쓴다"""
        try:
            self._check_rate_limit()
            prefix = f"agent/issue-{issue_number}-"
            pulls = self.client.get_repo(repo).get_pulls(state="all", sort="created", direction="desc")
            for pr in islice(pulls, 100):
                if _own_agent_pull(pr, repo, prefix):
                    return {
                        "number": pr.number, "branch": pr.head.ref, "url": pr.html_url, "state": pr.state,
                        "merged": bool(pr.merged_at), "created_at": pr.created_at.isoformat(),
                        "merge_sha": (pr.merge_commit_sha or "") if pr.merged_at else "",
                    }
            return None
        except GithubException as e:
            self._handle_github_error(e, "에이전트 PR 조회")
            raise

    def get_pr_info(self, repo: str, pr_number: int) -> Dict[str, Any]:
        """PR 상태 요약 (감시용): 최신 커밋, 열림/병합 여부, 병합 가능 여부"""
        try:
            self._check_rate_limit()
            pr = self.client.get_repo(repo).get_pull(pr_number)
            return {
                "head_sha": pr.head.sha,
                "branch": pr.head.ref,
                "state": pr.state,
                "merged": pr.merged,
                "mergeable": pr.mergeable,
                # 병합된 PR의 병합 커밋 (점검 이슈의 병합 뒤 확인이 이 커밋의 CI를 본다)
                "merge_sha": pr.merge_commit_sha if pr.merged else "",
            }
        except GithubException as e:
            self._handle_github_error(e, "PR 정보 조회")
            raise

    def commit_time(self, repo: str, sha: str) -> str:
        """커밋 시각(ISO). 리뷰가 이 커밋 뒤에 온 것인지 가리는 기준으로 쓴다 (읽지 못하면 빈 문자열)"""
        try:
            self._check_rate_limit()
            moment = self.client.get_repo(repo).get_commit(sha).commit.committer.date
            if moment.tzinfo is None:
                from datetime import timezone
                moment = moment.replace(tzinfo=timezone.utc)
            return moment.isoformat()
        except GithubException:
            return ""

    # CI 로그에서 모델에게 보여 줄 끝부분 줄 수·글자 수 (프롬프트가 너무 커지지 않게)
    LOG_TAIL_LINES = 80
    LOG_TAIL_CHARS = 6000
    # 로그 줄 앞의 시각(2026-12-14T06:26:36.7984447Z)과 색 제어 문자
    _LOG_TIME = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z ")
    _ANSI = re.compile(r"\x1b\[[0-9;]*m")

    def actions_log_tail(self, repo: str, job_id: int) -> str:
        """GitHub Actions 잡 로그의 끝부분 (실패 원인은 대개 마지막 줄들에 있다). 받지 못하면 빈 문자열"""
        if not self.token:
            return ""
        try:
            res = requests.get(
                f"https://api.github.com/repos/{repo}/actions/jobs/{job_id}/logs",
                headers={"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json"},
                timeout=30,
            )
            if res.status_code != 200:
                return ""
            lines = [self._ANSI.sub("", self._LOG_TIME.sub("", l)) for l in res.text.splitlines()]
            # 그룹 표시 줄(##[group] 등 빈 껍데기)은 빼고 끝부분만 남긴다
            lines = [l for l in lines if l.strip() and not l.startswith("##[endgroup]")]
            return "\n".join(lines[-self.LOG_TAIL_LINES:])[-self.LOG_TAIL_CHARS:]
        except Exception:
            return ""

    def get_ci_status(self, repo: str, sha: str, with_logs: bool = True) -> Dict[str, Any]:
        """커밋의 CI 결과 요약.

        - ci: 일반 검사(테스트·빌드 등) 상태 success / failure / pending / cancelled(취소됨, 실패 없음) / none(검사 없음)
        - review: CodeRabbit 검사 상태 done / pending / none
        - failures: 실패한 검사 이름과 요약
        CodeRabbit는 코드 리뷰 도구라 CI 성공 여부와 분리해서 본다.
        """
        try:
            self._check_rate_limit()
            commit = self.client.get_repo(repo).get_commit(sha)
            ci_states: List[str] = []
            review_states: List[str] = []
            failures: List[str] = []

            for run in commit.get_check_runs():
                name = run.name or ""
                # Dependabot 업데이트 작업은 같은 커밋에 붙지만 프로젝트 CI가 아니다 (이 실패를 CI 실패로 보면 안 된다)
                if name.lower() == "dependabot":
                    continue
                is_review = "coderabbit" in name.lower()
                if run.status != "completed":
                    state = "pending"
                elif run.conclusion in ("success", "neutral", "skipped"):
                    state = "success"
                elif run.conclusion == "cancelled":
                    # 뒤이은 푸시가 취소한 실행(cancel-in-progress)은 실패가 아니다: 고칠 것이 없어 따로 구분한다
                    state = "cancelled"
                else:
                    state = "failure"
                    if not is_review:
                        summary = ((run.output.title or "") + " " + (run.output.summary or "")).strip() if run.output else ""
                        failure = f"{name}: {summary[:300]}" if summary else name
                        # GitHub Actions 검사는 요약이 거의 비어 있어 원인을 알 수 없으므로 잡 로그 끝부분을 붙인다
                        if with_logs and getattr(getattr(run, "app", None), "slug", "") == "github-actions":
                            tail = self.actions_log_tail(repo, run.id)
                            if tail:
                                failure += f"\n  로그 끝부분:\n```\n{tail}\n```"
                        failures.append(failure)
                (review_states if is_review else ci_states).append(state)

            combined = commit.get_combined_status()
            for st in combined.statuses:
                is_review = "coderabbit" in (st.context or "").lower()
                state = {"success": "success", "pending": "pending"}.get(st.state, "failure")
                if state == "failure" and not is_review:
                    failures.append(f"{st.context}: {(st.description or '')[:300]}")
                (review_states if is_review else ci_states).append(state)

            def summarize(states: List[str]) -> str:
                if not states:
                    return "none"
                if "failure" in states:
                    return "failure"
                if "pending" in states:
                    return "pending"
                if "cancelled" in states:
                    return "cancelled"
                return "success"

            review = summarize(review_states)
            return {
                "ci": summarize(ci_states),
                "review": {"success": "done", "failure": "done", "cancelled": "done"}.get(review, review),
                "failures": failures,
            }
        except GithubException as e:
            self._handle_github_error(e, "CI 상태 조회")
            raise

    def get_review_feedback(self, repo: str, pr_number: int, reviewer: str = "coderabbitai", exclude_ids: Optional[set] = None) -> List[Dict[str, Any]]:
        """PR의 인라인 리뷰 코멘트 중 특정 리뷰어(기본 CodeRabbit)의 것만 모은다 (이미 본 코멘트는 제외)"""
        try:
            self._check_rate_limit()
            pr = self.client.get_repo(repo).get_pull(pr_number)
            exclude_ids = exclude_ids or set()
            comments = [c for c in pr.get_review_comments()
                        if _is_reviewer(c.user, reviewer) and c.id not in exclude_ids]
            # 서버를 다시 켜면 exclude_ids가 비므로, 이미 고쳐 해결된 지적을 또 주지 않게 GitHub의 표시로 거른다
            settled = self._settled_comments(repo, pr_number) if comments else set()
            result = []
            for c in comments:
                if c.id in settled:
                    continue
                # PyGithub 2.5에는 line 속성이 없어 원본 응답에서 읽는다 (없으면 옛 위치)
                raw = getattr(c, "raw_data", None) or {}
                line = raw.get("line") or raw.get("original_line")
                result.append({"id": c.id, "path": c.path, "line": line, "body": c.body or ""})
            return result
        except GithubException as e:
            self._handle_github_error(e, "리뷰 코멘트 조회")
            raise

    _THREADS_QUERY = """query($owner: String!, $name: String!, $number: Int!) {
      repository(owner: $owner, name: $name) { pullRequest(number: $number) {
        reviewThreads(first: 100) { nodes { isResolved isOutdated comments(first: 50) { nodes { databaseId } } } } } } }"""

    def _settled_comments(self, repo: str, pr_number: int) -> set:
        """해결됐거나(resolved) 그 뒤 코드가 바뀐(outdated) 리뷰 스레드의 코멘트 id.
        REST는 해결 여부를 주지 않아 GraphQL로 읽는다. 읽지 못하면 모두 남은 것으로 본다"""
        owner, name = repo.split("/", 1)
        try:
            _, data = self.client.requester.graphql_query(self._THREADS_QUERY, {"owner": owner, "name": name, "number": pr_number})
            threads = data["data"]["repository"]["pullRequest"]["reviewThreads"]["nodes"]
            return {c["databaseId"] for t in threads if t["isResolved"] or t["isOutdated"] for c in t["comments"]["nodes"]}
        except Exception as e:
            logger.warning(f"해결된 리뷰 지적을 가리지 못했습니다 (모두 남은 것으로 봄): {e}")
            return set()

    def review_arrived(self, repo: str, pr_number: int, since: str, reviewer: str = "coderabbitai") -> bool:
        """since(ISO 시각) 뒤에 이 리뷰어가 리뷰를 마쳤는지: 리뷰를 제출했거나, PR 머리 커밋의 리뷰어 검사 실행이 성공으로 끝났는지로 본다.
        코멘트는 보지 않는다: 건너뜀 안내와 진행 중 표시도 같은 코멘트를 고쳐 쓰는 것이라 리뷰 없이 병합했다.
        검사 실행은 건너뛰면 skipped, 진행 중이면 미완료, 중단되면 cancelled이고 리뷰를 마쳤을 때만 success다"""
        try:
            self._check_rate_limit()
            from datetime import datetime, timezone
            started = datetime.fromisoformat(since)
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)

            repo_obj = self.client.get_repo(repo)
            pr = repo_obj.get_pull(pr_number)
            for review in pr.get_reviews():
                moment = review.submitted_at
                if not _is_reviewer(review.user, reviewer) or not moment:
                    continue
                if moment.tzinfo is None:
                    moment = moment.replace(tzinfo=timezone.utc)
                if moment >= started:
                    return True
            # 검사 실행 이름은 "CodeRabbit"이다 (get_ci_status와 같은 기준)
            for run in repo_obj.get_commit(pr.head.sha).get_check_runs():
                if "coderabbit" in (run.name or "").lower() and run.status == "completed" and run.conclusion == "success":
                    return True
            return False
        except GithubException as e:
            self._handle_github_error(e, "리뷰 도착 확인")
            raise

    def pr_reviewed(self, repo: str, pr_number: int, reviewer: str = "coderabbitai") -> bool:
        """이 PR에 리뷰어가 리뷰를 한 번이라도 제출했는지 (커밋과 상관없이)"""
        try:
            self._check_rate_limit()
            pr = self.client.get_repo(repo).get_pull(pr_number)
            return any(_is_reviewer(r.user, reviewer) for r in pr.get_reviews())
        except GithubException as e:
            self._handle_github_error(e, "리뷰 이력 확인")
            raise

    def review_in_progress(self, repo: str, pr_number: int) -> bool:
        """PR 머리 커밋에서 CodeRabbit 검사가 아직 도는 중인지 (queued·in_progress).
        리뷰하는 중에 제한 시간으로 멈추지 않으려고 본다 (멈추고 곧 리뷰가 왔다)"""
        try:
            self._check_rate_limit()
            repo_obj = self.client.get_repo(repo)
            pr = repo_obj.get_pull(pr_number)
            return any("coderabbit" in (run.name or "").lower() and run.status != "completed"
                       for run in repo_obj.get_commit(pr.head.sha).get_check_runs())
        except GithubException as e:
            self._handle_github_error(e, "리뷰 진행 확인")
            raise

    def rerun_failed_ci(self, repo: str, sha: str) -> bool:
        """커밋의 실패한 GitHub Actions 실행에서 실패한 잡만 다시 돌린다. 다시 돌린 실행이 있으면 True.
        불안정한 테스트(같은 코드가 PR에서는 통과하고 main에서는 실패)를 수정 횟수로 세기 전에 거르려고 쓴다"""
        try:
            self._check_rate_limit()
            rerun = False
            for run in self.client.get_repo(repo).get_workflow_runs(head_sha=sha):
                if run.conclusion == "failure":
                    run.rerun_failed_jobs()
                    rerun = True
            return rerun
        except GithubException as e:
            self._handle_github_error(e, "CI 다시 실행")
            raise

    def review_limit_minutes(self, repo: str, pr_number: int, since: str, reviewer: str = "coderabbitai") -> Optional[int]:
        """since 뒤에 리뷰어가 "리뷰 한도에 걸렸다"고 안내했으면 다음 리뷰까지 남은 분을 돌려준다 (없으면 None).
        CodeRabbit 무료 요금제는 시간당 리뷰 수가 정해져 있어, 다 쓰면 "Next included review available in 27 minutes"라고 알린다"""
        import re
        from datetime import datetime, timezone
        try:
            self._check_rate_limit()
            started = datetime.fromisoformat(since)
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            for c in self.client.get_repo(repo).get_issue(pr_number).get_comments():
                moment = c.updated_at or c.created_at
                if moment and moment.tzinfo is None:
                    moment = moment.replace(tzinfo=timezone.utc)
                body = c.body or ""
                if not _is_reviewer(c.user, reviewer) or not moment or moment < started or "review limit reached" not in body.lower():
                    continue
                hours = re.search(r"available in (\d+)\s*hours?", body, re.I)
                minutes = re.search(r"available in (?:\d+\s*hours?\s*(?:and\s*)?)?(\d+)\s*minutes?", body, re.I)
                total = (int(hours.group(1)) * 60 if hours else 0) + (int(minutes.group(1)) if minutes else 0)
                # 남은 시간을 읽지 못하면 한도가 보통 한 시간 단위로 풀리므로 30분으로 본다
                return total or 30
            return None
        except GithubException as e:
            self._handle_github_error(e, "리뷰 한도 확인")
            raise

    def squash_merge_pr(self, repo: str, pr_number: int, sha: str = "") -> Dict[str, Any]:
        """PR을 squash로 병합하고 브랜치를 지운다. sha를 주면 PR의 머리가 그 커밋일 때만 병합한다(확인한 뒤 올라온 커밋이 섞이지 않게). 충돌 등으로 병합할 수 없으면 사유를 돌려준다"""
        try:
            self._check_rate_limit()
            pr = self.client.get_repo(repo).get_pull(pr_number)
            if pr.merged:
                return {"merged": True, "message": "이미 병합됨", "sha": pr.merge_commit_sha or ""}
            if pr.mergeable is False:
                return {"merged": False, "message": "충돌 등으로 병합할 수 없습니다"}
            kwargs = {"merge_method": "squash"}
            if sha:
                kwargs["sha"] = sha
            try:
                result = pr.merge(**kwargs)
                done = {"merged": bool(result.merged), "message": result.message, "sha": result.sha or ""}
            except Exception as e:
                # 병합은 됐는데 응답만 못 받았을 수 있다: 실패로 보기 전에 PR을 다시 읽는다
                fresh = self.client.get_repo(repo).get_pull(pr_number)
                if fresh.merged:
                    done = {"merged": True, "message": "병합됨", "sha": fresh.merge_commit_sha or ""}
                elif isinstance(e, GithubException) and e.status in (405, 409):
                    # 병합할 수 없는 상태(보호 규칙·충돌·새 커밋)는 오류가 아니라 거절이다
                    reason = e.data.get("message") if isinstance(e.data, dict) else ""
                    return {"merged": False, "message": reason or "GitHub가 병합을 거절했습니다"}
                else:
                    raise
            if done["merged"]:
                try:
                    pr.delete_branch()
                except Exception as e:
                    # 저장소 설정이 이미 지웠거나 다른 PR이 쓰는 브랜치다. 병합은 끝났으므로 실패로 보지 않는다
                    logger.info(f"병합한 브랜치를 지우지 못했습니다 (무시, PR #{pr_number}): {e}")
            return done
        except GithubException as e:
            self._handle_github_error(e, "PR 병합")
            raise

    def repo_snapshot(self, repo: str) -> Dict[str, Any]:
        """점검 화면용 원자료: 버전(최신 릴리스·CHANGELOG), 열린 PR, 최신 PR, 기본 브랜치 CI, 의존성 점검 설정·경고

        판정(심각·경고·주의·정상)은 repo_health.assess가 한다. 여기서는 GitHub에서 읽기만 한다.
        """
        try:
            self._check_rate_limit()
            r = self.client.get_repo(repo)
            branch = r.default_branch

            def optional(fn):
                """없으면(404) None, 그 밖의 오류는 그대로 올린다"""
                try:
                    return fn()
                except GithubException as e:
                    if e.status == 404:
                        return None
                    raise

            release = optional(r.get_latest_release)
            changelog = optional(lambda: r.get_contents("CHANGELOG.md", ref=branch))
            head = self._CHANGELOG_HEAD.search(changelog.decoded_content.decode("utf-8", "replace")) if changelog else None
            dependabot_config = optional(lambda: r.get_contents(".github/dependabot.yml", ref=branch))

            # 앞에서 30개만 읽는다. PyGithub 목록을 [:30]으로 자르면 PR이 하나도 없는 새 저장소에서 IndexError가 난다
            pulls = list(islice(r.get_pulls(state="all", sort="created", direction="desc"), 30))
            open_pulls = [p for p in pulls if p.state == "open"]
            latest = pulls[0] if pulls else None

            sha = r.get_branch(branch).commit.sha
            ci = self.get_ci_status(repo, sha, with_logs=False)

            return {
                "repo": repo,
                "head_sha": sha,
                "url": r.html_url,
                "default_branch": branch,
                "pushed_at": r.pushed_at.isoformat() if r.pushed_at else None,
                "release": release.tag_name if release else None,
                "changelog_version": head.group(1) if head else None,
                "open_pulls": [
                    {"number": p.number, "title": p.title, "url": p.html_url, "created_at": p.created_at.isoformat(),
                     "author": p.user.login if p.user else ""}
                    for p in open_pulls
                ],
                "latest_pull": {
                    "number": latest.number, "title": latest.title, "url": latest.html_url,
                    "state": "merged" if latest.merged_at else latest.state, "created_at": latest.created_at.isoformat(),
                } if latest else None,
                "ci": ci["ci"],
                "ci_failures": [f.split(":")[0] for f in ci["failures"]],
                "dependabot_config": dependabot_config is not None,
                "dependabot_alerts": self._dependabot_alerts(repo),
            }
        except GithubException as e:
            self._handle_github_error(e, "저장소 점검")
            raise

    def _dependabot_alerts(self, repo: str) -> Optional[Dict[str, int]]:
        """열린 Dependabot 경고 수(심각도별). 저장소에서 경고 기능이 꺼져 있거나 조회할 수 없으면 None"""
        counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
        try:
            res = requests.get(
                f"https://api.github.com/repos/{repo}/dependabot/alerts",
                params={"state": "open", "per_page": 100},
                headers={"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json"},
                timeout=30,
            )
            if res.status_code != 200:
                return None
            for alert in res.json():
                level = (alert.get("security_advisory") or {}).get("severity", "low")
                counts[level] = counts.get(level, 0) + 1
            return counts
        except Exception:
            return None

    # CHANGELOG 버전 제목: "## [1.2.3] - 날짜" 또는 "## 1.2.3 - 날짜"
    _CHANGELOG_HEAD = re.compile(r"^## \[?(\d+\.\d+\.\d+)\]?.*$", re.M)

    def release_from_changelog(self, repo: str) -> str:
        """기본 브랜치 CHANGELOG.md 맨 위 버전에 릴리스가 없으면 만든다 (만든 태그, 없으면 빈 문자열)

        본문은 그 버전 절이다. 이미 있는 태그·CHANGELOG가 없는 저장소는 건너뛴다.
        """
        try:
            self._check_rate_limit()
            repo_obj = self.client.get_repo(repo)
            try:
                text = repo_obj.get_contents("CHANGELOG.md").decoded_content.decode("utf-8", errors="replace")
            except GithubException as e:
                if e.status == 404:
                    return ""
                raise
            heads = list(self._CHANGELOG_HEAD.finditer(text))
            if not heads:
                return ""
            tag = f"v{heads[0].group(1)}"
            try:
                repo_obj.get_release(tag)
                return ""
            except GithubException as e:
                if e.status != 404:
                    raise
            end = heads[1].start() if len(heads) > 1 else len(text)
            notes = text[heads[0].end():end].strip()
            branch = repo_obj.default_branch
            repo_obj.create_git_release(tag, tag, notes, target_commitish=repo_obj.get_branch(branch).commit.sha)
            return tag
        except GithubException as e:
            self._handle_github_error(e, "릴리스 만들기")
            raise

