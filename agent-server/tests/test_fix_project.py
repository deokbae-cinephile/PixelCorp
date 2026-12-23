"""v2.0.0 점검에서 찾은 버그: ROADMAP 읽기·작업 등록·온보딩 문서·개발 지시"""
import itertools
import json
import re
import subprocess
from unittest.mock import AsyncMock, Mock, patch

import pytest

import onboarding
import project_flow as pf
from orchestrator import Orchestrator
from project_setup import ProjectForm
from task_types import HOLD_LABEL, STOPPED_LABEL

HEAD = "| 대분류 | 작업 | 상태 | 비고 |\n|--|--|--|--|\n"


class FakeGitHub:
    """메모리 GitHub (이슈·코멘트·파일만)"""

    def __init__(self, files=None):
        self.issues, self.comments, self.files = {}, {}, dict(files or {})
        self._numbers, self.created, self.fail_at, self.put = itertools.count(1), 0, None, []

    def create_issue(self, repo, title, body, labels=None):
        self.created += 1
        if self.fail_at == self.created:
            raise RuntimeError("GitHub 502")
        n = next(self._numbers)
        self.issues[n] = {"number": n, "title": title, "body": body, "labels": list(labels or []), "state": "open", "closed_at": None}
        return dict(self.issues[n])

    def get_issue(self, repo, n):
        return dict(self.issues[n])

    def get_issues(self, repo, state="open", labels=None, limit=None):
        return [dict(i) for i in self.issues.values() if state == "all" or i["state"] == state]

    def get_comments(self, repo, n):
        return [{"body": b} for b in self.comments.get(n, [])]

    def add_comment(self, repo, n, body):
        self.comments.setdefault(n, []).append(body)

    def replace_label_group(self, repo, n, prefix, label):
        self.issues[n]["labels"] = [x for x in self.issues[n]["labels"] if not x.startswith(prefix)] + [label]

    def set_issue_state(self, repo, n, state):
        self.issues[n]["state"] = state

    def read_file(self, repo, path):
        return self.files.get(path, "")

    def default_branch(self, repo):
        return "main"

    def create_branch(self, *args):
        pass

    def put_file(self, repo, path, content, message, branch):
        self.put.append(path)

    def create_pr(self, *args):
        return {"number": 90}

    def squash_merge_pr(self, *args):
        return {"merged": True}

    def close(self, n):
        self.set_issue_state("", n, "closed")
        self.replace_label_group("", n, "stage/", "stage/closed")


@pytest.fixture
def flow():
    """(오케스트레이터, 가짜 GitHub, 시작한 작업 목록)"""
    orch, gh = Orchestrator(), FakeGitHub()
    started = []

    async def process(stage, number, repo, chained=False):
        started.append((stage, number))
    with patch.object(orch, "github", gh), patch.object(orch, "process_stage", new=process), patch("mac_notify.notify"), \
            patch("websocket.manager.broadcast", new=AsyncMock()):
        yield orch, gh, started


def _plan(gh, project_type="frontend", closed=False):
    n = gh.create_issue("o/r", "계획", pf.plan_body({"project_type": project_type}, "x"), ["stage/pending"])["number"]
    if closed:
        gh.close(n)
        gh.add_comment("o/r", n, pf.PLAN_DONE)
    return n


def _titles(gh, plan):
    return [i["title"] for i in gh.issues.values() if pf.item_of(i["body"]) and pf.item_of(i["body"])[0] == plan]


# --- ROADMAP 읽기 ---
def test_2단계_안의_하위_제목_작업은_1단계로_등록하지_않는다():
    md = f"### 1단계. 프로토타입\n{HEAD}| 메인 | 진열 | TODO | |\n### 2단계. MVP\n#### 백엔드\n{HEAD}| API | 주문 | TODO | |\n"
    assert [t for t, _ in pf.plan_items(md, backend=True)] == ["메인: 진열"]
    assert [t for t, _ in pf.stage_items(md, 2)] == ["API: 주문"]


def test_1단계_제목에_2단계라는_말이_있어도_1단계_작업이다():
    md = f"### 1단계. 프로토타입 (백엔드는 2단계, 고도화 전)\n{HEAD}| 메인 | 진열 | TODO | |\n### 2단계. MVP\n{HEAD}| API | 주문 | TODO | |\n"
    assert [t for t, _ in pf.plan_items(md, backend=True)] == ["메인: 진열"]
    assert pf.stage_section(md, 2).startswith("### 2단계")


def test_백로그의_하위_제목_작업은_등록하지_않는다():
    md = f"### 1단계. 프로토타입\n{HEAD}| 메인 | 진열 | TODO | |\n## 백로그\n### 아이디어\n- [ ] 다국어\n"
    assert [t for t, _ in pf.plan_items(md, backend=True)] == ["메인: 진열"]


def test_배포라는_말이_든_화면_작업은_버리지_않고_웹_배포_작업만_뺀다():
    md = (f"### 1단계. 프로토타입\n{HEAD}| 쿠폰 | 쿠폰 배포 화면 | TODO | |\n| 배포 | 도메인 연결 | TODO | |\n"
          "| CI/CD·배포 | 파이프라인 | TODO | |\n| 운영 | Vercel 연결 | TODO | |\n| 운영 | 프로덕션 배포 | TODO | |\n")
    assert [t for t, _ in pf.plan_items(md, backend=True)] == ["쿠폰: 쿠폰 배포 화면"]


def test_ROADMAP_비고를_작업_이슈_본문에_넣는다():
    md = f"### 1단계. 프로토타입\n{HEAD}| 메인 | 진열 | TODO | 레퍼런스 영역 배치 그대로 |\n"
    assert "비고: 레퍼런스 영역 배치 그대로" in pf.plan_items(md, backend=True)[0][1]


@pytest.mark.parametrize("title, screen", [
    ("통합 검색: 검색 결과 화면", True), ("통합 검색: 결과 목록", True), ("회원 인증: 로그인 화면", True), ("설정: 알림 설정 화면", True),
    ("프로토타입: 메인 진열", True), ("프로젝트 기반 설정 2: 화면 테스트(Playwright)", False), ("데이터 연결: 화면 코드는 두고 실제 API로 교체", False),
    ("테스트: 로그인 화면", False), ("README 오타 수정", False), ("로그인 500 오류 수정", False), ("로그인 버튼 색 수정", True),
])
def test_화면_작업을_제목으로_가른다(title, screen):
    assert pf.is_screen_task(title) is screen


# --- 작업 이슈 등록 ---
@pytest.mark.asyncio
async def test_작업_등록이_중간에_실패해도_다시_하면_두_번_만들지_않는다(flow):
    orch, gh, started = flow
    plan = _plan(gh)
    gh.files["docs/ROADMAP.md"] = f"### 1단계. 프로토타입\n{HEAD}| 메인 | 상단 | TODO | |\n| 메인 | 하단 | TODO | |\n"
    gh.fail_at = gh.created + 3
    with pytest.raises(RuntimeError):
        await orch._create_plan_items("o/r", plan)
    await orch._create_plan_items("o/r", plan)
    assert _titles(gh, plan) == [pf.DESIGN_ITEM[0], "메인: 상단", "메인: 하단"]
    assert [pf.item_of(i["body"])[1] for i in gh.issues.values() if i["number"] != plan] == [1, 2, 3]
    assert started == [("pending", 2)]
    assert all("docs/ROADMAP.md에서" not in i["body"] for i in gh.issues.values() if i["number"] != plan)


@pytest.mark.asyncio
async def test_등록_완료_코멘트_뒤_닫기_전에_끊겼으면_마저_닫고_첫_작업을_시작한다(flow):
    orch, gh, started = flow
    plan = _plan(gh)
    for h in (pf.SETUP_DONE, pf.SCAFFOLD_DONE, pf.AGENTS_DONE, pf.BASE_DOCS_DONE, pf.DESIGN_DOC_DONE, pf.DOCS_STARTED, pf.PLAN_DONE):
        gh.add_comment("o/r", plan, h)
    item = gh.create_issue("o/r", "메인", f"<!-- plan-item: parent={plan} order=1 -->", ["stage/pending"])["number"]
    await orch._project_steps("o/r", plan)
    assert gh.issues[plan]["state"] == "closed" and "stage/closed" in gh.issues[plan]["labels"]
    assert started == [("pending", item)] and gh.comments[plan].count(pf.PLAN_DONE) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("project_type, roadmap", [("backend", "### 1단계. API\n- 도메인 모델\n"), ("frontend", "")])
async def test_1단계_작업을_하나도_못_읽으면_완료로_처리하지_않는다(flow, project_type, roadmap):
    orch, gh, started = flow
    plan = _plan(gh, project_type)
    gh.files["docs/ROADMAP.md"] = roadmap
    with pytest.raises(RuntimeError, match="1단계 작업"):
        await orch._create_plan_items("o/r", plan)
    assert gh.issues[plan]["state"] == "open" and not started and _titles(gh, plan) == []


@pytest.mark.asyncio
async def test_미룬_작업_등록이_끊겨도_끝난_작업을_다시_만들지_않는다(flow):
    orch, gh, started = flow
    plan = _plan(gh, closed=True)
    gh.add_comment("o/r", plan, pf.deferred_comment([("가", "가"), ("나", "나"), ("다", "다")]))
    gh.fail_at = gh.created + 3
    await orch._finish_stage("o/r", plan)
    assert _titles(gh, plan) == ["가", "나"]
    for n in (2, 3):
        gh.close(n)
    await orch._finish_stage("o/r", plan)
    assert _titles(gh, plan) == ["가", "나", "다"] and started == [("pending", 4)]


@pytest.mark.asyncio
async def test_2단계도_상한을_넘으면_미뤘다가_3단계보다_먼저_만든다(flow):
    orch, gh, started = flow
    plan = _plan(gh, closed=True)
    gh.files["docs/ROADMAP.md"] = (f"### 1단계. 프로토타입\n{HEAD}| 메인 | 진열 | DONE | |\n### 2단계. MVP\n{HEAD}"
                                   + "".join(f"| 기능 | 작업 {i} | TODO | |\n" for i in range(1, 19)) + f"### 3단계. 고도화\n{HEAD}| 성능 | 최적화 | TODO | |\n")
    await orch._finish_stage("o/r", plan)
    assert len(_titles(gh, plan)) == pf.MAX_STAGE_ITEMS
    assert any(c.startswith("## ⏳ 2단계") and "작업 18" in c for c in gh.comments[plan])
    for n in list(gh.issues):
        gh.close(n)
    await orch._finish_stage("o/r", plan)
    assert _titles(gh, plan)[-3:] == ["기능: 작업 16", "기능: 작업 17", "기능: 작업 18"]
    # 미룬 작업도 2단계 작업이라 리뷰를 받는다
    assert pf.item_stage(list(gh.issues.values())[-1]["body"]) == 2
    for n in list(gh.issues):
        gh.close(n)
    await orch._finish_stage("o/r", plan)
    assert _titles(gh, plan)[-1] == "성능: 최적화"


@pytest.mark.asyncio
@pytest.mark.parametrize("roadmap", ["", "### 1단계. 프로토타입\n- [x] 메인\n### 2단계. MVP\n- 표도 체크리스트도 아닌 작업\n"])
async def test_다음_단계_작업을_못_읽으면_완성으로_알리지_않고_다시_시작할_수_있게_한다(flow, roadmap):
    orch, gh, _ = flow
    plan = _plan(gh, closed=True)
    gh.files["docs/ROADMAP.md"] = roadmap
    assert await orch._finish_stage("o/r", plan) is False
    heads = gh.comments[plan]
    assert not any(h.startswith((pf.ALL_DONE, pf.stage_started(2))) for h in heads)
    assert "시작하지 못했어요" in heads[-1] and pf.stage_paused(heads)


@pytest.mark.asyncio
async def test_방금_닫은_작업이_목록에_남아_있어도_다음_단계를_바로_시작한다(flow):
    orch, gh, started = flow
    plan = _plan(gh, closed=True)
    gh.files["docs/ROADMAP.md"] = f"### 2단계. MVP\n{HEAD}| API | 주문 | TODO | |\n"
    item = gh.create_issue("o/r", "메인", f"<!-- plan-item: parent={plan} order=1 -->", ["stage/qa"])["number"]
    stale = gh.get_issues("o/r")
    gh.close(item)
    fresh = gh.get_issues
    gh.get_issues = lambda repo, state="open", *a: stale if state == "open" else fresh(repo, state)
    await orch.start_next_plan_item("o/r", gh.issues[item]["body"])
    assert "API: 주문" in _titles(gh, plan) and started == [("pending", 3)]


# --- 다음 차례 ---
def _items(gh, *labels):
    return [gh.create_issue("o/r", f"작업 {k}", f"<!-- plan-item: parent=99 order={k} -->", list(ls))["number"] for k, ls in enumerate(labels, 1)]


@pytest.mark.asyncio
@pytest.mark.parametrize("label", [HOLD_LABEL, STOPPED_LABEL])
async def test_보류하거나_멈춘_다음_작업은_시작하지_않는다(flow, label):
    orch, gh, started = flow
    first, *_ = _items(gh, ["stage/closed"], ["stage/pending", label], ["stage/pending"])
    gh.close(first)
    await orch.start_next_plan_item("o/r", gh.issues[first]["body"])
    assert started == []


@pytest.mark.asyncio
async def test_차례가_아닌_작업을_닫으면_가장_앞선_열린_작업을_이어_간다(flow):
    orch, gh, started = flow
    _, second, third, _ = _items(gh, ["stage/closed"], ["stage/pending"], ["stage/pending"], ["stage/pending"])
    gh.close(1)
    gh.close(third)
    await orch.start_next_plan_item("o/r", gh.issues[third]["body"], merged=False)
    assert started == [("pending", second)]


# --- 디자인 기준 ---
def _design(gh, content, captured=None):
    return (patch("agent_runner.enabled", return_value=True), patch("design_doc.write_design_doc", return_value=content),
            patch.object(pf.ProjectMixin, "_capture_reference", return_value=(captured or {}, "값")))


@pytest.mark.asyncio
async def test_디자인_기준을_못_써도_찍은_레퍼런스_값은_올리고_오류로_멈춘다(flow):
    orch, gh, _ = flow
    a, b, c = _design(gh, None, {"docs/design/reference.json": b"{}"})
    with a, b, c as capture, pytest.raises(RuntimeError, match="디자인 기준"):
        await orch._commit_design_doc("o/r", ProjectForm.parse({"design_refs": ["차분한 느낌", "참고 https://a.com/x"]}))
    assert gh.put == ["docs/design/reference.json"]
    # 설명이 먼저 있어도 주소를 찍는다
    assert capture.call_args.args[0] == "https://a.com/x"


@pytest.mark.asyncio
async def test_디자인_기준을_다시_쓸_때는_이미_올린_레퍼런스_값을_쓴다(flow):
    orch, gh, _ = flow
    gh.files["docs/design/reference.json"] = json.dumps({"target": "responsive", "desktop": {"background": "rgb(1, 2, 3)"}})
    a, b, c = _design(gh, "# 디자인\n" + "값 " * 200)
    with a, b as write, c as capture:
        await orch._commit_design_doc("o/r", ProjectForm.parse({"design_refs": ["https://a.com"]}))
    capture.assert_not_called()
    assert "rgb(1, 2, 3)" in write.call_args.kwargs["reference_values"] and gh.put == ["docs/DESIGN.md"]


@pytest.mark.parametrize("target, there, gone", [("pc", "1440x900", "390x844"), ("mobile", "390x844", "1440x900"), ("responsive", "390x844", "없는 말")])
def test_레퍼런스는_화면_대상의_크기로만_찍게_한다(target, there, gone):
    import design_doc
    for text in (design_doc.reference_steps(["https://a.com"], target), design_doc.design_doc_task(["https://a.com"], target=target)):
        assert there in text and gone not in text


# --- 온보딩 지시·기본 문서·뼈대 ---
def _agents(**form):
    from project_setup import render_agents_md
    return render_agents_md("o/r", ProjectForm.parse(form))


BACKEND = {"project_type": "backend", "backend_framework": "Spring Boot", "db": "PostgreSQL", "orm": "MyBatis", "features": ["주문 결제", "쿠폰 발급"]}


def test_백엔드_ROADMAP은_기능이_2단계에_있어도_통과하고_화면_작업을_요구하지_않는다():
    stage1 = f"### 1단계. API 설계와 기반\n{HEAD}| 도메인 | 모델과 계약 | TODO | |\n### 2단계. 핵심 기능\n{HEAD}"
    good = stage1 + "| 주문 | 주문 결제 | TODO | |\n| 쿠폰 | 쿠폰 발급 | TODO | |\n"
    assert onboarding.roadmap_problems(good, _agents(**BACKEND)) == []
    problems = onboarding.roadmap_problems(stage1 + "| 주문 | 주문 결제 | TODO | |\n", _agents(**BACKEND))
    assert len(problems) == 1 and "쿠폰 발급" in problems[0] and "화면" not in problems[0]


def test_1단계_작업을_읽을_수_없는_ROADMAP은_다시_쓰게_한다():
    assert any("작업 표" in p for p in onboarding.roadmap_problems("### 1단계. 프로토타입\n- 메인 화면\n### 2단계. MVP\n", ""))


def test_Spring_Boot_기본_문서는_Java_명령을_안내한다():
    import project_docs
    docs = project_docs.base_docs("o/r", ProjectForm.parse(BACKEND), "")
    text = "\n".join(docs.values())
    assert "./gradlew bootRun" in docs["README.md"] and "./gradlew build" in docs["docs/DEPLOYMENT.md"] and "JDK 21" in docs["docs/DEVELOPMENT.md"]
    assert "npm" not in text and "Node.js" not in text and "package.json" not in docs["docs/DEVELOPMENT.md"]
    maven = project_docs.base_docs("o/r", ProjectForm.parse({**BACKEND, "build_tool": "Maven"}), "")
    assert "./mvnw spring-boot:run" in maven["README.md"]


def test_풀스택_Spring_Boot_문서는_화면과_서버_명령을_함께_안내한다():
    import project_docs
    form = ProjectForm.parse({**BACKEND, "project_type": "fullstack", "frontend": "React", "package_manager": "bun"})
    docs = project_docs.base_docs("o/r", form, '{"scripts": {"dev": "vite"}}')
    assert "bun run dev" in docs["README.md"] and "cd server && ./gradlew bootRun" in docs["README.md"]
    assert "Node.js 22" in docs["docs/DEVELOPMENT.md"] and "JDK 21" in docs["docs/DEVELOPMENT.md"]


def test_시작_명령은_저장소에_있는_스크립트로_안내한다():
    import project_docs
    form = ProjectForm.parse({"project_type": "backend", "backend_framework": "NestJS"})
    readme = project_docs.base_docs("o/r", form, '{"scripts": {"start": "nest start", "start:dev": "nest start --watch"}}')["README.md"]
    assert "npm run start:dev" in readme and "npm run dev" not in readme


def test_bun_CI에는_setup_node가_모르는_cache를_넣지_않는다():
    """actions/setup-node의 cache는 npm·pnpm·yarn만 받아 bun을 주면 CI가 늘 실패했다"""
    import scaffold
    assert "cache:" not in scaffold.ci_workflow("bun")
    assert "cache: pnpm" in scaffold.ci_workflow("pnpm")


def test_ROADMAP_상태는_서버가_바꾼다고_규칙에_적는다():
    assert "작업 상태는 서버가" in _agents(project_type="frontend")


# --- 개발 지시 ---
from agents.development import Cancelled, DevelopmentAgent, NoChange  # noqa: E402  (아래 시험만 쓴다)

LONG = " / ".join(f"아주 긴 다른 작업 제목 {i}: 화면 아래쪽 목록과 상세 정보 영역 전체" for i in range(20))


@pytest.mark.parametrize("target", ["responsive", "pc", "mobile"])
def test_화면_작업_규칙은_필요한_것을_모두_담고_800자를_넘지_않는다(target):
    rules = DevelopmentAgent._work_rules("메인 (상단): 헤더", True, target, LONG.split(" / "))
    assert len(rules) <= 800
    for word in ("맡은", "지어내지", "아주 긴 다른 작업", "lorem ipsum", "max-width", "초점", "로딩", "완료 기준", "한자"):
        assert word in rules, word
    assert re.search(r"오늘은 20\d\d-\d\d-\d\d", rules)
    assert {"pc": "PC Only", "mobile": "Mobile Only", "responsive": "데스크톱과 모바일"}[target] in rules


def test_화면이_아닌_작업에는_화면_규칙을_넣지_않는다():
    rules = DevelopmentAgent._work_rules("백엔드 기반: DB 스키마", False, "responsive", [])
    assert "max-width" not in rules and "lorem ipsum" not in rules and "다른 작업의 몫" not in rules and "완료 기준" in rules
    # 목 데이터를 만드는 작업에는 목 데이터 규칙이 필요하다
    assert "lorem ipsum" in DevelopmentAgent._work_rules("목 데이터: 영화 목록", False, "responsive", [])


class DevGitHub(FakeGitHub):
    def open_agent_pull(self, repo, n):
        return None

    def get_agents_md(self, repo):
        return self.files.get("AGENTS.md", "")

    def create_pr(self, repo, title, body, head, base):
        return {"number": 9, "url": "u"}


def _agent(gh, answer=""):
    agent = DevelopmentAgent(Mock(chat=AsyncMock(return_value=answer)), gh)
    agent._overview_for = lambda *a: "### 파일 목록"
    return agent


@pytest.mark.asyncio
async def test_화면_작업_지시에_화면_대상과_남은_작업과_그_화면의_레퍼런스_값이_들어간다():
    gh = DevGitHub({"AGENTS.md": _agents(project_type="frontend", target="mobile", design_refs=["https://a.com"]),
                    "docs/design/reference.json": '{"target": "mobile", "mobile": {"background": "x"}}'})
    for k, title in enumerate(("기반 설정", "메인 (상단): 헤더", "메인 (하단): 목록"), 1):
        gh.create_issue("o/r", title, f"<!-- plan-item: parent=9 order={k} -->", ["stage/pending"])
    gh.close(1)
    agent = _agent(gh)
    # reference_text는 QA 갈래가 design_ref에 만든다 (합치기 전에도 이 시험이 돌게 create=True)
    with patch("agent_runner.enabled", return_value=True), patch.object(agent, "_publish", AsyncMock(return_value=["a.ts"])) as publish, \
            patch("design_ref.reference_text", return_value="모바일 측정값", create=True) as text:
        await agent.execute({"issue_number": 2, "repo": "o/r"})
    task = publish.await_args.args[8]
    assert "모바일 측정값" in task and text.call_args.args[1] == "mobile"
    assert "메인 (하단): 목록" in task and "기반 설정" not in task
    assert "390x844" in task and "1440x900" not in task and "Mobile Only" in task


# --- 온보딩 문서 ---
@pytest.mark.asyncio
async def test_규칙_문답에_기록할_것이_없으면_이슈를_닫고_넘기게_한다():
    gh = DevGitHub({"AGENTS.md": "# 규칙"})
    gh.create_issue("o/r", "규칙 문답", onboarding.issue_spec(1)["body"])
    result = await _agent(gh).execute({"issue_number": 1, "repo": "o/r"})
    assert result["status"] == "success" and result["data"] == {"close_onboarding": True}
    gh.files.clear()
    assert (await _agent(gh).execute({"issue_number": 1, "repo": "o/r"}))["status"] == "error"


@pytest.mark.asyncio
async def test_이미_있는_문서는_덮어쓰지_않고_없는_것만_만든다():
    gh = DevGitHub({"AGENTS.md": "# 규칙", "README.md": "# 손으로 쓴 소개", "CLAUDE.md": "내 규칙", "CHANGELOG.md": "# 기록"})
    gh.create_issue("o/r", "기본 문서", onboarding.issue_spec(3)["body"])
    names = ("README.md", "CHANGELOG.md", "docs/DEVELOPMENT.md", "docs/DEPLOYMENT.md")
    agent = _agent(gh, "\n".join(f"===FILE: {n}===\n# 새 글\n===END_FILE===" for n in names))
    with patch.object(agent, "_publish", AsyncMock(return_value=["docs/DEVELOPMENT.md"])) as publish:
        await agent.execute({"issue_number": 1, "repo": "o/r"})
    assert sorted(c["path"] for c in publish.await_args.args[4]) == ["docs/DEPLOYMENT.md", "docs/DEVELOPMENT.md"]
    assert "templates/README.md" not in agent.llm.chat.await_args.args[0][1]["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize("step", [2, 3])
async def test_만들_문서가_모두_있으면_모델을_부르지_않고_넘긴다(step):
    gh = DevGitHub({"AGENTS.md": "# 규칙", **{p: "# 있음" for p in onboarding.step_docs(step)}})
    gh.create_issue("o/r", "문서", onboarding.issue_spec(step)["body"])
    agent = _agent(gh)
    assert (await agent.execute({"issue_number": 1, "repo": "o/r"}))["data"] == {"close_onboarding": True}
    agent.llm.chat.assert_not_awaited()


# --- 작업 범위 되돌리기 ---
def _git(path, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=path, capture_output=True, text=True).stdout


def _repo(path):
    _git(path, "init", "-q", "-b", "main")
    for name, text in ((".github/workflows/ci.yml", "처음\n"), ("docs/DESIGN.md", "처음\n"), ("a.txt", "처음\n")):
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text)
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "init")
    return path


def test_충돌을_합치는_중에는_main에서_온_변경을_되돌리지_않는다(tmp_path):
    repo = _repo(tmp_path)
    _git(repo, "checkout", "-qb", "pr")
    (repo / "a.txt").write_text("PR\n")
    _git(repo, "commit", "-qam", "pr")
    _git(repo, "checkout", "-q", "main")
    for name in ("a.txt", ".github/workflows/ci.yml", "docs/DESIGN.md"):
        (repo / name).write_text("main\n")
    _git(repo, "commit", "-qam", "main")
    _git(repo, "checkout", "-q", "pr")
    _git(repo, "merge", "main")
    (repo / "a.txt").write_text("둘 다\n")
    # 모델이 기준 문서를 또 고쳤으면 main의 내용으로 되돌린다
    (repo / "docs/DESIGN.md").write_text("모델\n")
    DevelopmentAgent._keep_in_scope(repo, ["a.txt"], False, False)
    assert (repo / ".github/workflows/ci.yml").read_text() == "main\n" and (repo / "docs/DESIGN.md").read_text() == "main\n"
    assert (repo / "a.txt").read_text() == "둘 다\n"


def test_문서_이슈여도_CI를_추가해_달라는_요청이면_워크플로를_남긴다(tmp_path):
    repo = _repo(tmp_path)
    (repo / ".github/workflows/new.yml").write_text("name: CI\n")
    (repo / "app.ts").write_text("x\n")
    assert DevelopmentAgent._keep_in_scope(repo, [".github/workflows/new.yml", "app.ts"], True, True) == [".github/workflows/new.yml"]
    assert (repo / ".github/workflows/new.yml").exists() and not (repo / "app.ts").exists()


def test_이름을_바꾼_파일은_옛_경로도_온전히_읽는다(tmp_path):
    repo = _repo(tmp_path)
    _git(repo, "mv", "a.txt", "b.txt")
    assert sorted(DevelopmentAgent._dirty_files(repo)) == ["a.txt", "b.txt"]


# --- 대표 결정·PR 수정·취소 ---
@pytest.mark.asyncio
async def test_대표_결정은_푸시_전_검사_전에_기록한다(tmp_path):
    repo = _repo(tmp_path)
    (repo / "AGENTS.md").write_text("# 규칙\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "rules")
    agent, seen = _agent(DevGitHub()), {}
    agent.workspace = Mock()

    async def run(path, *a, **k):
        (path / "app.ts").write_text("x\n")
        return ["app.ts"]

    async def check(path, changed, *a):
        seen["agents"] = (path / "AGENTS.md").read_text()
        return changed
    with patch.object(agent, "_prepare_branch", return_value=repo), patch.object(agent, "_run_agent", run), patch.object(agent, "_check_and_fix", check):
        changed = await agent._publish("o", "r", "t", "b", [], "feat: x", False, "", "작업", decisions=(3, "제목", "1. 색?\n   - 답: 파랑"))
    assert "파랑" in seen["agents"] and "AGENTS.md" in changed


@pytest.mark.asyncio
@pytest.mark.parametrize("failures, feedback, expected", [
    ([], [{"path": "a", "line": 1, "body": "지적"}], "nochange"), (["lint"], [{"path": "a", "line": 1, "body": "지적"}], False), (["lint"], [], False)])
async def test_리뷰_지적만_있고_고칠_것이_없었으면_실패로_보지_않는다(tmp_path, failures, feedback, expected):
    gh = DevGitHub()
    gh.create_issue("o/r", "메인", "본문")
    agent = _agent(gh)
    with patch.object(agent, "_checkout_for_fix", return_value=tmp_path), patch("agents.development.refresh_lockfile", return_value=False), \
            patch("agent_runner.enabled", return_value=True), patch.object(agent, "_publish", AsyncMock(side_effect=NoChange("바뀐 것이 없어요"))):
        assert await agent.fix_pull_request("o/r", "b", 1, failures, feedback) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("ok, timed_out, error", [(True, False, NoChange), (False, False, RuntimeError), (False, True, RuntimeError)])
async def test_정상으로_끝났는데_바꾼_것이_없을_때만_고칠_것이_없었다고_본다(tmp_path, ok, timed_out, error):
    from agent_runner import RunResult
    with patch("agent_runner.run", return_value=RunResult(ok, "기록", [], "지적이 맞지 않음", timed_out)), pytest.raises(RuntimeError) as caught:
        await _agent(DevGitHub())._run_agent(tmp_path, "작업")
    assert type(caught.value) is error


@pytest.mark.asyncio
async def test_취소되면_검사와_캡처의_다음_회차를_시작하지_않고_이슈에_실패를_남기지_않는다(tmp_path):
    agent = _agent(DevGitHub())
    agent._run_key = "o/r#1"
    (tmp_path / "docs/design").mkdir(parents=True)
    (tmp_path / "docs/design/reference.json").write_text('{"desktop": {"background": "x"}}')
    with patch("agent_runner.is_cancelled", return_value=True), patch("local_check.enabled", return_value=True), \
            patch("agents.development.refresh_lockfile", return_value=False), patch("local_check.run") as check, patch("design_ref.capture_app") as capture:
        with pytest.raises(Cancelled):
            await agent._check_and_fix(tmp_path, ["a"], "", "작업")
        with pytest.raises(Cancelled):
            await agent._design_self_check(tmp_path, ["a"], "메인", "작업", "", None)
    check.assert_not_called()
    capture.assert_not_called()
    gh = DevGitHub()
    gh.create_issue("o/r", "기반 설정", "본문")
    agent = _agent(gh)
    with patch("agent_runner.enabled", return_value=True), patch.object(agent, "_publish", AsyncMock(side_effect=Cancelled("멈춤"))), \
            patch("agents.development.refresh_lockfile", return_value=False), patch.object(agent, "_checkout_for_fix", return_value=tmp_path):
        assert (await agent.execute({"issue_number": 1, "repo": "o/r"}))["status"] == "info"
        before = len(gh.comments[1])
        assert await agent.fix_pull_request("o/r", "b", 1, ["lint"], []) is False
    assert len(gh.comments[1]) == before


# --- 규칙 전달·모델 ---
@pytest.mark.asyncio
async def test_긴_AGENTS_md를_잘라도_대표_결정은_남긴다(monkeypatch):
    monkeypatch.setenv("AGENTS_MD_MAX_CHARS", "2000")
    text = "# 규칙\n" + "가" * 5000 + "\n\n## 대표 결정 사항\n\n### #3 메뉴\n\n1. 색?\n   - 답: 파랑\n\n## 문답 기록\n" + "나" * 3000
    rules = await _agent(DevGitHub({"AGENTS.md": text})).project_rules("o/r")
    assert "답: 파랑" in rules and rules.startswith("# 규칙") and len(rules) < 2200


def test_모델은_쓸_때_설정을_읽는다(monkeypatch):
    agent = _agent(DevGitHub())
    monkeypatch.setattr("settings.model_for", lambda role: "새 모델")
    monkeypatch.setattr("settings.request_preset", lambda role: "새 preset")
    assert agent.model == "새 모델" and agent.preset == "새 preset"


def test_지침은_개발자가_받지_않는_자료를_가리키지_않는다():
    from agents.base import load_skill
    text = load_skill("development") + load_skill("development", "착수 질문 지침")
    for gone in ("plan and design spec", "earlier comments", "같은 계획의 다른 작업"):
        assert gone not in text


def test_외부_생성_도구에는_토큰과_키를_넘기지_않는다(monkeypatch):
    import scaffold
    for name in ("GITHUB_TOKEN", "LLM_API_KEY", "MY_SECRET", "DB_PASSWORD"):
        monkeypatch.setenv(name, "비밀")
    monkeypatch.setenv("SCAFFOLD_KEEP", "그대로")
    env = scaffold._env()
    assert "비밀" not in env.values() and env["SCAFFOLD_KEEP"] == "그대로" and env["PATH"] and env["CI"] == "1"
