"""새 프로젝트 자동 진행: ROADMAP 쪼개기, 차례 실행, 단계 이어 가기, 프로젝트 등록 API"""
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest

import project_flow as pf
from project_setup import ProjectForm
from orchestrator import Orchestrator, Stage, Task

TABLE_ROADMAP = """# ROADMAP
## 1. 마일스톤 요약
| Phase | 목표 | 상태 |
| :--- | :--- | :--- |
| **Phase 0** | 기반 | `완료` |

### Phase 0. 기반
| WBS ID | 대분류 | 작업 항목 (Task) | 담당 | 상태 |
| :--- | :--- | :--- | :--- | :--- |
| **0.1** | 아키텍처 | 초기 세팅 | @fe | `DONE` |
| **0.2** | 디자인 시스템 | 컬러·타이포그래피 토큰 | @fe | `TODO` |

### Phase 1. MVP
| WBS ID | 대분류 | 작업 항목 (Task) | 담당 | 상태 |
| :--- | :--- | :--- | :--- | :--- |
| **1.1** | 목록 | 목록 조회와 `필터` | @fe | `IN_PROGRESS` |

## 3. 향후 백로그 (Backlog)
- [ ] 다국어 지원
"""

CHECK_ROADMAP = """# ROADMAP
## Phase 0 — 세팅 (완료)
- [x] Vite 구조
- [ ] Sass 전역 변수
## Phase 1 — 벽면
- [ ] 전체 화면 레이아웃
## Phase 3 — 다음 단계 (미정)
- [ ] 효과음
"""


def test_parse_table_roadmap_takes_unfinished_tasks_and_skips_backlog():
    assert pf.parse_roadmap(TABLE_ROADMAP) == [
        ("Phase 0. 기반", "디자인 시스템: 컬러·타이포그래피 토큰"),
        ("Phase 1. MVP", "목록: 목록 조회와 필터"),
    ]


def test_parse_checklist_roadmap_skips_done_and_undecided():
    assert pf.parse_roadmap(CHECK_ROADMAP) == [
        ("Phase 0 — 세팅 (완료)", "Sass 전역 변수"),
        ("Phase 1 — 벽면", "전체 화면 레이아웃"),
    ]


def test_design_item_goes_first_only_when_roadmap_has_none():
    assert pf.plan_items(CHECK_ROADMAP)[0][0] == pf.DESIGN_ITEM[0]
    # 표 ROADMAP에는 디자인 시스템 작업이 있어 따로 넣지 않는다
    assert pf.plan_items(TABLE_ROADMAP)[0][0].endswith("컬러·타이포그래피 토큰")


def test_only_the_first_open_item_of_a_plan_runs():
    issues = [
        {"number": 11, "body": "<!-- plan-item: parent=5 order=2 -->"},
        {"number": 10, "body": "<!-- plan-item: parent=5 order=1 -->"},
        {"number": 12, "body": "<!-- plan-item: parent=5 order=3 -->"},
        {"number": 20, "body": "일반 이슈"},
    ]
    assert pf.waiting_items(issues) == {11, 12}


def test_form_round_trips_through_plan_body():
    body = pf.plan_body({"stack": ["Vue"], "package_manager": "pnpm", "design_refs": ["https://a.example"]}, "영화 앱")
    assert pf.is_plan(body)
    form = pf.form_of(body)
    assert form.stack == ["Vue", "TypeScript"] and form.package_manager == "pnpm" and form.design_refs == ["https://a.example"]


def _github(comments, opened=(), package_json="", roadmap=""):
    gh = Mock()
    gh.get_issue = Mock(return_value={"number": 5, "body": pf.plan_body({"stack": ["React"]}, "설명")})
    gh.get_comments = Mock(return_value=[{"body": c} for c in comments])
    gh.get_issues = Mock(return_value=list(opened))
    gh.read_file = Mock(side_effect=lambda repo, path: package_json if path == "package.json" else roadmap)
    gh.create_issue = Mock(side_effect=lambda repo, title, body, labels: {"number": 100 + len(gh.create_issue.call_args_list)})
    return gh


@pytest.mark.asyncio
async def test_resume_skips_finished_steps_and_starts_docs():
    """설정·뼈대·AGENTS.md가 끝났으면 문서 온보딩(2단계)부터 이어 간다"""
    orch = Orchestrator()
    gh = _github([pf.SETUP_DONE + "\n\nx", pf.SCAFFOLD_DONE + "\n\nx", pf.AGENTS_DONE + "\n\nx", pf.BASE_DOCS_DONE + "\n\nx"])
    with patch.object(orch, "github", gh), \
         patch.object(orch, "create_onboarding_issue", new=AsyncMock(return_value={"number": 7})) as onboard, \
         patch.object(orch, "_ensure_scaffold", new=AsyncMock()) as scaffold:
        await orch._project_steps("o/r", 5)
    scaffold.assert_not_awaited()
    onboard.assert_awaited_once_with("o/r", 2, 5)
    assert gh.add_comment.call_args.args[2].startswith(pf.DOCS_STARTED)


@pytest.mark.asyncio
async def test_after_docs_roadmap_becomes_items_and_first_starts():
    orch = Orchestrator()
    done = [h + "\n\nx" for h in (pf.SETUP_DONE, pf.SCAFFOLD_DONE, pf.AGENTS_DONE, pf.BASE_DOCS_DONE, pf.DOCS_STARTED)]
    gh = _github(done, roadmap=CHECK_ROADMAP)
    with patch.object(orch, "github", gh), \
         patch.object(orch, "process_stage", new=AsyncMock()) as process, \
         patch.object(orch, "_close_without_qa", new=AsyncMock()) as close:
        await orch._project_steps("o/r", 5)
    titles = [c.args[1] for c in gh.create_issue.call_args_list]
    assert titles[0] == pf.DESIGN_ITEM[0] and len(titles) == 3
    assert "plan-item: parent=5 order=1" in gh.create_issue.call_args_list[0].args[2]
    process.assert_awaited_once_with("pending", 101, "o/r")
    assert close.await_args.args[2] == pf.PLAN_DONE


@pytest.mark.asyncio
async def test_waits_while_docs_onboarding_is_open():
    orch = Orchestrator()
    done = [h + "\n\nx" for h in (pf.SETUP_DONE, pf.SCAFFOLD_DONE, pf.AGENTS_DONE, pf.BASE_DOCS_DONE, pf.DOCS_STARTED)]
    gh = _github(done, opened=[{"number": 8, "body": "<!-- onboarding:3 parent:5 -->"}])
    with patch.object(orch, "github", gh):
        await orch._project_steps("o/r", 5)
    gh.create_issue.assert_not_called()


@pytest.mark.asyncio
async def test_existing_package_json_skips_scaffold():
    orch = Orchestrator()
    gh = _github([], package_json='{"name": "x"}')
    with patch.object(orch, "github", gh):
        await orch._ensure_scaffold("o/r", 5, pf.ProjectForm.parse({}))
    assert gh.add_comment.call_args.args[2].startswith(pf.SCAFFOLD_DONE)
    gh.create_pr.assert_not_called()


@pytest.mark.asyncio
async def test_closing_an_item_starts_the_next_one():
    orch = Orchestrator()
    gh = Mock(get_issues=Mock(return_value=[
        {"number": 12, "body": "<!-- plan-item: parent=5 order=3 -->"},
        {"number": 11, "body": "<!-- plan-item: parent=5 order=2 -->"},
    ]))
    with patch.object(orch, "github", gh), patch.object(orch, "process_stage", new=AsyncMock()) as process:
        await orch.start_next_plan_item("o/r", "<!-- plan-item: parent=5 order=1 -->")
    process.assert_awaited_once_with("pending", 11, "o/r")


@pytest.mark.asyncio
async def test_plan_issue_in_pending_runs_project_flow_not_kickoff():
    orch = Orchestrator()
    task = Task(stage=Stage.PENDING, issue_number=5, repo_owner="o", repo_name="r")
    agent = AsyncMock()
    with patch.object(orch.github, "get_issue", return_value={"number": 5, "body": pf.plan_body({}, "")}), \
         patch.object(orch, "start_project_advance") as advance, \
         patch.object(orch, "get_agent", return_value=agent):
        await orch._execute_task(task)
    advance.assert_called_once_with("o/r", 5)
    agent.execute.assert_not_awaited()


def test_project_api_rejects_bad_repo_name_before_creating_anything():
    from fastapi.testclient import TestClient
    import main
    from auth import verify_api_key
    main.app.dependency_overrides[verify_api_key] = lambda: True
    try:
        with patch.object(main.orchestrator.github, "create_repo") as create:
            res = TestClient(main.app).post("/api/projects", json={"name": "나쁜 이름!"})
        assert res.status_code == 400
        create.assert_not_called()
    finally:
        main.app.dependency_overrides.clear()


def test_project_api_creates_public_repo_and_plan_issue():
    from fastapi.testclient import TestClient
    import main
    import common
    from auth import verify_api_key
    main.app.dependency_overrides[verify_api_key] = lambda: True
    try:
        with patch.object(main.orchestrator.github, "create_repo", return_value="me/movie") as create, \
             patch.object(main.orchestrator.github, "create_issue", return_value={"number": 1}) as issue, \
             patch.object(common, "start_agent") as start:
            res = TestClient(main.app).post("/api/projects", json={
                "name": "movie", "description": "영화 앱",
                "project": {"stack": ["Vue", "TypeScript"], "design_refs": ["https://ref.example"]},
            })
        assert res.status_code == 200 and res.json()["repo"] == "me/movie"
        # 공개 여부를 안 보내면 공개로 만든다
        create.assert_called_once_with("movie", "영화 앱", False)
        assert issue.call_args.args[1] == "[프로젝트 설정] 준비와 계획"
        body = issue.call_args.args[2]
        assert pf.is_plan(body) and pf.form_of(body).design_refs == ["https://ref.example"]
        start.assert_called_once_with("pending", 1, "me/movie")
    finally:
        main.app.dependency_overrides.clear()


def test_plan_item_titles_have_no_prefix():
    """ROADMAP 작업 이슈 제목에는 절 제목 같은 접두사를 붙이지 않는다 (절은 본문에 남긴다)"""
    for title, body in pf.plan_items(CHECK_ROADMAP):
        assert not title.startswith("[")
    assert "Phase 1 — 벽면" in pf.plan_items(CHECK_ROADMAP)[2][1]


def test_pr_title_drops_issue_prefix_and_picks_type_by_files():
    """PR 제목은 이슈의 [..] 접두사를 빼고, 문서만 바뀌면 docs:, 아니면 feat:"""
    from agents.development import DevelopmentAgent
    title = DevelopmentAgent._pr_title
    assert title("[프로젝트 설정] 전체 작업 계획 작성 (ROADMAP)", ["docs/ROADMAP.md", "CHANGELOG.md"]) == "docs: 전체 작업 계획 작성 (ROADMAP)"
    assert title("[점검] 의존성 자동 업데이트 설정이 없습니다", [".github/dependabot.yml"]) == "feat: 의존성 자동 업데이트 설정이 없습니다"
    assert title("목록 화면", ["src/App.tsx", "README.md"]) == "feat: 목록 화면"


@pytest.mark.asyncio
async def test_base_docs_are_made_by_server_in_one_pr_before_roadmap():
    """기본 문서 5종은 모델 없이 서버가 한 PR로 만들고, 그다음 ROADMAP만 모델에게 맡긴다"""
    orch = Orchestrator()
    gh = _github([h + "\n\nx" for h in (pf.SETUP_DONE, pf.SCAFFOLD_DONE, pf.AGENTS_DONE)], package_json='{"scripts": {"dev": "vite", "build": "vite build", "lint": "oxlint"}}')
    gh.default_branch = Mock(return_value="main")
    gh.create_pr = Mock(return_value={"number": 9})
    gh.squash_merge_pr = Mock(return_value={"merged": True})
    with patch.object(orch, "github", gh), \
         patch.object(orch, "create_onboarding_issue", new=AsyncMock(return_value={"number": 10})) as onboard:
        await orch._project_steps("o/r", 5)
    paths = [c.args[1] for c in gh.put_file.call_args_list]
    assert paths == ["README.md", "CHANGELOG.md", "CLAUDE.md", "docs/DEVELOPMENT.md", "docs/DEPLOYMENT.md"]
    readme = gh.put_file.call_args_list[0].args[2]
    assert "npm run lint" in readme and "npm run dev" in readme
    onboard.assert_awaited_once_with("o/r", 2, 5)


@pytest.mark.asyncio
async def test_roadmap_is_the_last_doc_step_for_new_projects():
    """새 프로젝트는 ROADMAP(2단계)이 끝나면 3단계를 만들지 않고 계획 이슈를 이어서 진행한다"""
    import onboarding
    orch = Orchestrator()
    with patch.object(orch, "_is_project_plan", new=AsyncMock(return_value=True)), \
         patch.object(orch, "create_onboarding_issue", new=AsyncMock()) as create, \
         patch.object(orch.github, "add_comment"), \
         patch.object(orch, "process_stage", new=AsyncMock()) as process:
        await orch.finish_onboarding_step("o/r", onboarding.issue_spec(2, parent=5)["body"])
    create.assert_not_awaited()
    process.assert_awaited_once_with("pending", 5, "o/r")


def test_base_docs_content_uses_form_and_scripts():
    import project_docs
    form = pf.ProjectForm.parse({"overview": "영화 앱", "stack": ["Vue"], "package_manager": "pnpm", "features": ["검색"]})
    docs = project_docs.base_docs("o/movie", form, '{"scripts": {"dev": "vite", "test": "vitest"}}', today="2026-12-15")
    assert docs["CLAUDE.md"] == "@AGENTS.md\n"
    assert "## 0.1.0 - 2026-12-15" in docs["CHANGELOG.md"]
    assert "# movie" in docs["README.md"] and "영화 앱" in docs["README.md"] and "- 검색" in docs["README.md"]
    assert "`pnpm test`" in docs["docs/DEVELOPMENT.md"] and "Vue, TypeScript" in docs["README.md"]


def test_put_file_updates_an_existing_file():
    """이미 있는 파일(뼈대가 만든 README 등)은 sha를 넣어 고친다 (없으면 새로 만든다)"""
    from github import GithubException
    from git_client.client import GitHubClient
    gh = GitHubClient()
    gh._check_rate_limit = lambda: None
    repo = Mock()
    repo.get_contents = Mock(return_value=Mock(sha="abc"))
    gh.client = Mock(get_repo=Mock(return_value=repo))
    gh.put_file("o/r", "README.md", "새 내용", "docs: x", "b")
    repo.update_file.assert_called_once_with("README.md", "docs: x", "새 내용", "abc", branch="b")
    repo.create_file.assert_not_called()

    repo.get_contents = Mock(side_effect=GithubException(404, {}, None))
    gh.put_file("o/r", "NEW.md", "내용", "docs: y", "b")
    repo.create_file.assert_called_once_with("NEW.md", "docs: y", "내용", branch="b")


@pytest.mark.asyncio
async def test_base_docs_step_skips_when_docs_already_exist():
    """기본 문서(CHANGELOG)가 이미 있으면 덮어쓰지 않고 건너뛴다 (옛 흐름으로 문서를 만든 저장소)"""
    gh = _github([], package_json="{}")
    gh.read_file = Mock(side_effect=lambda repo, path: "# Changelog" if path == "CHANGELOG.md" else "{}")
    note = await pf.commit_base_docs(gh, "o/r", pf.ProjectForm.parse({}))
    assert "그대로" in note
    gh.create_pr.assert_not_called()


def _item(number, order, stage="pending", parent=5):
    return {"number": number, "body": f"<!-- plan-item: parent={parent} order={order} -->", "labels": [f"stage/{stage}"]}


def test_planning_ahead_is_gone():
    """v2.0.0: 다음 작업의 디자인 지시를 미리 쓰던 기능은 없다 (디자인 단계가 없다)"""
    assert not hasattr(Orchestrator, "prepare_next_plan_item")


@pytest.mark.asyncio
async def test_item_waits_before_development_until_its_turn():
    """ROADMAP 작업은 차례가 오기 전에는 개발로 넘어가지 않는다 (코드는 한 번에 하나씩)"""
    orch = Orchestrator()
    task = Task(stage=Stage.PENDING, issue_number=11, repo_owner="o", repo_name="r")
    gh = Mock(
        get_issue=Mock(return_value=_item(11, 2, "development")),
        get_issues=Mock(return_value=[_item(10, 1, "development"), _item(11, 2, "development")]),
    )
    with patch.object(orch, "github", gh), patch.object(orch, "process_stage", new=AsyncMock()) as process:
        await orch._advance(task, "o/r", {})
    process.assert_not_awaited()


@pytest.mark.asyncio
async def test_next_item_resumes_from_its_current_stage():
    """앞 작업이 끝나면 다음 작업은 지금 단계부터 이어 간다 (이미 개발로 옮겨져 있으면 바로 개발)"""
    orch = Orchestrator()
    gh = Mock(get_issues=Mock(return_value=[_item(11, 2, "development"), _item(12, 3)]))
    with patch.object(orch, "github", gh), patch.object(orch, "process_stage", new=AsyncMock()) as process:
        await orch.start_next_plan_item("o/r", _item(10, 1)["body"])
    process.assert_awaited_once_with("development", 11, "o/r")


def test_plan_items_drop_foreign_letters_and_deploy_tasks():
    """모델이 쓴 ROADMAP의 다른 나라 글자(예: 인пут)는 지우고, 아직 하지 않는 배포 작업은 넣지 않는다"""
    md = "## Phase 1\n- [ ] 공통 컴포넌트(버튼·인пут) 구축\n- [ ] Vercel 프로덕션 배포 파이프라인\n- [ ] 목록 화면\n"
    titles = [t for t, _ in pf.plan_items(md)]
    assert titles[1] == "공통 컴포넌트(버튼·인) 구축"  # 0번은 디자인 기준 작업
    assert all("п" not in t for t in titles)
    assert not any("배포" in t for t in titles)
    assert "목록 화면" in titles


def test_1단계_작업은_모두_돌려주고_디자인_작업이_맨_앞이다():
    """12개를 넘는 뒤쪽은 _create_plan_items가 미뤄 둔다 (2026-12-22 대표 결정, test_flow_recovery.py)"""
    md = "## Phase 1\n" + "".join(f"- [ ] 화면 작업 {i}\n" for i in range(1, 15))
    items = pf.plan_items(md)
    assert len(items) == 15
    assert items[0][0] == pf.DESIGN_ITEM[0]


def test_상한으로_자를_때_뒤에_있던_디자인_작업을_빼지_않는다():
    """ROADMAP의 13번째가 디자인 토큰 작업이면 잘려서 디자인 작업 없이 화면을 만들게 된다 (CodeRabbit 지적)"""
    md = "## Phase 1\n" + "".join(f"- [ ] 화면 작업 {i}\n" for i in range(1, 13)) + "- [ ] 디자인 토큰 구현\n"
    titles = [t for t, _ in pf.plan_items(md)][:pf.MAX_STAGE_ITEMS]
    assert any("디자인 토큰" in t for t in titles)


@pytest.mark.parametrize("title, screen", [
    ("아키텍처: src/ 하위 폴더 구조 및 라우트 그룹 정의", False),
    ("코드 품질: ESLint 10 + Prettier 포맷터 규칙 통일", False),
    ("테스트: Playwright E2E 환경 구성", False),
    ("CI/CD: GitHub Actions CI 잡 정리", False),
    ("데이터 모델: 테이프 타입 정의 및 목 데이터", False),
    # CineHouse #12는 분류가 "외부 연동"이라 화면 작업으로 분류됐다
    ("외부 연동: TMDB API 연동 및 데이터 수집·캐싱 파이프라인 구축", False),
    ("결제 통합: 토스페이먼츠 연동", False),
    # 디자인 토큰은 DESIGN.md 값을 코드로 옮기는 일이라 화면 비교를 하지 않는다 (2026-12-22: 44점으로 막힘)
    ("디자인 시스템: Tailwind CSS 4 @theme 토큰", False),
    ("진열: 홈 랜딩 페이지", True),
    ("검색: 검색·필터 및 URL 상태 동기화", True),
])
def test_only_screen_work_captures_the_design_reference(title, screen):
    """화면 작업만 브라우저 이미지에서 레퍼런스를 캡처·분석하며 개발한다 (모든 작업은 바로 개발로 간다)"""
    assert pf.is_screen_task(title) is screen


@pytest.mark.asyncio
async def test_plan_item_goes_to_kickoff_like_any_issue():
    """ROADMAP 작업도 차례가 오면 다른 이슈처럼 착수부터 거친다"""
    orch = Orchestrator()
    task = Task(stage=Stage.PENDING, issue_number=8, repo_owner="o", repo_name="r")
    issue = {"number": 8, "title": "메인 화면: 진열", "body": "<!-- plan-item: parent=1 order=1 -->", "labels": ["stage/pending"]}
    with patch.object(orch.github, "get_issue", return_value=issue), \
         patch.object(orch.github, "get_issues", return_value=[issue]), \
         patch.object(orch.github, "replace_label_group") as relabel, \
         patch.object(orch, "get_agent") as get_agent, \
         patch.object(orch, "process_stage", new=AsyncMock()) as process, \
         patch("websocket.manager.broadcast", new=AsyncMock()):
        await orch._execute_task(task)
    get_agent.assert_not_called()
    relabel.assert_called_once_with("o/r", 8, "stage/", "stage/kickoff")
    process.assert_awaited_once_with("kickoff", 8, "o/r", chained=True)


@pytest.mark.asyncio
async def test_development_waits_when_earlier_plan_item_is_open():
    """복구 순찰 등으로 개발이 다시 시작돼도 앞 차례 작업이 열려 있으면 개발하지 않는다"""
    orch = Orchestrator()
    task = Task(stage=Stage.DEVELOPMENT, issue_number=8, repo_owner="o", repo_name="r")
    me = {"number": 8, "title": "테스트 기반", "body": "<!-- plan-item: parent=1 order=2 -->", "labels": ["stage/development"]}
    earlier = {"number": 7, "body": "<!-- plan-item: parent=1 order=1 -->", "labels": ["stage/development"]}
    with patch.object(orch.github, "get_issue", return_value=me), \
         patch.object(orch.github, "get_issues", return_value=[earlier, me]), \
         patch.object(orch, "get_agent") as get_agent:
        await orch._execute_task(task)
    get_agent.assert_not_called()


@pytest.mark.asyncio
async def test_next_item_skips_just_closed_issue_still_in_open_list():
    """방금 닫은 작업이 열린 목록에 잠깐 남아 있어도(GitHub 목록 지연) 다음 차례를 바로 시작한다"""
    orch = Orchestrator()
    just_closed = {"number": 8, "body": "<!-- plan-item: parent=1 order=2 -->", "labels": ["stage/closed"]}
    nxt = {"number": 9, "body": "<!-- plan-item: parent=1 order=3 -->", "labels": ["stage/development"]}
    gh = Mock(get_issues=Mock(return_value=[just_closed, nxt]))
    with patch.object(orch, "github", gh), patch.object(orch, "process_stage", new=AsyncMock()) as process:
        await orch.start_next_plan_item("o/r", just_closed["body"])
    process.assert_awaited_once_with("development", 9, "o/r")


@pytest.mark.asyncio
async def test_turn_check_rechecks_earlier_issue_that_is_actually_closed():
    """앞 차례가 목록에는 열려 있어도 이슈를 다시 조회해 닫혔으면 지금 차례로 본다"""
    orch = Orchestrator()
    earlier = {"number": 8, "body": "<!-- plan-item: parent=1 order=2 -->"}
    gh = Mock(get_issues=Mock(return_value=[earlier]), get_issue=Mock(return_value={"number": 8, "state": "closed"}))
    with patch.object(orch, "github", gh):
        assert await orch.is_plan_item_turn("o/r", "<!-- plan-item: parent=1 order=3 -->") is True
    gh.get_issue.return_value = {"number": 8, "state": "open"}
    with patch.object(orch, "github", gh):
        assert await orch.is_plan_item_turn("o/r", "<!-- plan-item: parent=1 order=3 -->") is False


@pytest.mark.asyncio
async def test_setup_records_when_security_updates_were_enabled():
    """새 프로젝트 설정에서 보안 업데이트를 켜면 켠 시각을 남긴다 (자동 점검이 Dependabot 수정 PR을 24시간 기다리게)"""
    orch = Orchestrator()
    gh = Mock(get_issue=Mock(return_value={"number": 1, "body": pf.plan_body({}, "")}), get_comments=Mock(return_value=[]),
              enable_vulnerability_alerts=Mock(), enable_security_updates=Mock(), add_comment=Mock(),
              read_file=Mock(side_effect=RuntimeError("설정 다음 단계에서 멈춤")))
    with patch.object(orch, "github", gh), patch("project_flow.inspection_fix.mark_security_updates_enabled") as mark:
        with pytest.raises(Exception):
            await orch._project_steps("o/r", 1)
    mark.assert_called_once_with("o/r")


def test_roadmap_asks_for_bundled_tasks():
    """ROADMAP 지시는 단계마다 15개(2026-12-22 대표 결정: 풀스택은 작업이 더 많다)까지, 설정을 묶고, 화면은 영역 단위(약 20~30분)로 나누며, 고도화는 Phase 2 이후로 쓰게 한다.
    wavve-copy: 화면 하나 작업이 38분~1시간 45분 걸려 영역 단위로 나누기로 했다 (2026-12-19 대표 결정)"""
    import onboarding
    body = onboarding.issue_spec(2)["body"]
    assert "프로젝트 기반 설정" in body and "2단계" in body
    assert "영역" in body and "20~30분" in body and "15개" in body
    # 헤더 같은 공통 영역은 첫 화면 작업에 (wavve-copy: 헤더가 마지막 작업에 들어가 끝내 화면에 없었다)
    assert "공통 영역" in body
    # 디자인 기준은 준비 단계에서 정했으니 ROADMAP에 다시 넣지 않는다
    assert "DESIGN.md" in body
    # 기반 설정은 둘로 나눈다 (wavve-copy-5: 한 작업에 모든 도구를 넣어 40분 제한을 넘었다, 2026-12-22 대표 결정)
    assert "프로젝트 기반 설정 1" in body and "프로젝트 기반 설정 2" in body


def test_ROADMAP_틀의_기반_설정_예시는_아직_안_한_작업이다():
    """틀의 예시 상태가 DONE이면 모델이 베껴 parse_roadmap이 기반 설정 작업을 건너뛴다"""
    from pathlib import Path
    from project_flow import parse_roadmap
    template = (Path(__file__).resolve().parents[2] / "templates" / "ROADMAP.md").read_text(encoding="utf-8")
    tasks = " ".join(task for _, task in parse_roadmap(template))
    assert "프로젝트 기반 설정 1" in tasks and "프로젝트 기반 설정 2" in tasks


def test_프론트엔드_유형_ROADMAP에는_백엔드_작업을_넣지_않는다():
    """'화면이 있는 유형은 2단계에 @backend' 지시가 프론트엔드만 프로젝트에도 백엔드 작업을 넣게 했다"""
    import onboarding
    from pathlib import Path
    body = onboarding.issue_spec(2)["body"]
    assert "프론트엔드 유형에는 백엔드 작업" in body
    template = (Path(__file__).resolve().parents[2] / "templates" / "ROADMAP.md").read_text(encoding="utf-8")
    backend_row = next(line for line in template.splitlines() if "@backend" in line)
    assert "풀스택·모노레포만" in backend_row


@pytest.mark.parametrize("title", ["프로젝트 기반 설정: 린트·포맷·테스트·CI·환경변수·문서", "프로젝트 기반 설정 1: 린트·포맷·단위 테스트·CI·환경변수", "프로젝트 기반 설정 2: 화면 테스트(Playwright)·목 데이터(MSW)", "백엔드 기반: Supabase 스키마·인증", "품질 고도화: 성능·접근성·SEO", "데이터 계층: 도메인 타입 정의 및 상태 관리 훅"])
def test_bundled_setup_tasks_are_not_screen_work(title):
    assert pf.is_screen_task(title) is False


def test_mark_roadmap_done_changes_only_that_row():
    md = (
        "## 1. 기반\n\n| 대분류 | 작업 | 상태 |\n|---|---|---|\n"
        "| 기반 설정 | Next.js 세팅 | TODO |\n| 디자인 시스템 | 토큰 만들기 | TODO |\n\n"
        "## 2. 기타\n- [ ] 접근성 점검\n"
    )
    done = pf.mark_roadmap_done(md, "디자인 시스템: 토큰 만들기")
    assert "| 디자인 시스템 | 토큰 만들기 | DONE |" in done and "| 기반 설정 | Next.js 세팅 | TODO |" in done
    assert "- [x] 접근성 점검" in pf.mark_roadmap_done(md, "접근성 점검")
    # 못 찾으면 그대로
    assert pf.mark_roadmap_done(md, "없는 작업") == md
    # 다시 표시한 작업은 표에서 빠진다 (다음 작업 목록에도 안 나옴)
    assert "디자인 시스템: 토큰 만들기" not in [t for _, t in pf.parse_roadmap(done)]


def test_base_development_doc_has_handoff_section():
    """첫 작업부터 인수인계를 어디에 적을지 알도록 기본 DEVELOPMENT 문서에 절을 미리 둔다"""
    import project_docs
    from project_setup import ProjectForm
    docs = project_docs.base_docs("o/r", ProjectForm.parse({"package_manager": "pnpm"}), '{"scripts": {"test": "vitest"}}')
    assert "## 인수인계" in docs["docs/DEVELOPMENT.md"]


def test_roadmap_history_section_is_not_a_task():
    """ROADMAP의 변경 이력 절 문장을 작업으로 읽지 않는다 (CineHouse #18이 이렇게 생김)"""
    md = "## Phase 1\n- [ ] 기반 설정\n\n## 4. 변경 이력 (Roadmap History)\n- [ ] 백엔드 작업을 화면 작업 앞에 배치\n"
    assert [t for _, t in pf.parse_roadmap(md)] == ["기반 설정"]


def test_project_rules_template_requires_real_e2e_and_static_public_env():
    """새 프로젝트 규칙: E2E는 h1만 보지 않고 흐름을 검사, 공개 환경변수는 정적으로 읽기 (CineHouse: 테스트는 통과했지만 브라우저에서 깨짐)"""
    text = (Path(__file__).resolve().parents[2] / "templates" / "AGENTS.md").read_text(encoding="utf-8")
    assert "주요 기능 흐름" in text and "h1" in text
    assert "정적으로" in text and "process.env[name]" in text


def test_final_design_review_is_gone():
    """v2.0.0: 마지막 디자인 검수는 없다 (화면 작업마다 개발자가 레퍼런스를 직접 분석한다)"""
    assert not hasattr(pf.ProjectMixin, "_final_review")


@pytest.mark.asyncio
async def test_design_doc_stops_when_browser_runner_is_down(monkeypatch):
    """디자인 기준은 실행기를 못 쓰면 건너뛰지 않고 멈춘다 (test-2: Colima가 꺼져 DESIGN.md 없이 진행됐다)"""
    monkeypatch.setenv("AGENT_RUNNER", "1")
    flow = pf.ProjectMixin.__new__(pf.ProjectMixin)
    flow.github = Mock(read_file=Mock(return_value=""))
    with patch("agent_runner.enabled", return_value=False), \
         patch("agent_runner.problems", return_value=["Docker(Colima)에 연결할 수 없어요"]), \
         pytest.raises(RuntimeError, match="Docker"):
        await flow._commit_design_doc("o/r", ProjectForm.parse({}))


@pytest.mark.asyncio
async def test_base_docs_publish_first_release():
    """기본 문서(CHANGELOG 0.1.0)를 병합하면 v0.1.0 릴리스도 만든다 (test-web: 생성 직후 "릴리스가 하나도 없습니다" 점검 경고)"""
    gh = _github([], package_json="{}")
    gh.read_file = Mock(return_value="")
    gh.default_branch = Mock(return_value="main")
    gh.create_pr = Mock(return_value={"number": 4})
    gh.squash_merge_pr = Mock(return_value={"merged": True})
    gh.release_from_changelog = Mock(return_value="v0.1.0")
    note = await pf.commit_base_docs(gh, "o/r", pf.ProjectForm.parse({}))
    gh.release_from_changelog.assert_called_once_with("o/r")
    assert "v0.1.0" in note


def test_plan_items_take_only_mvp_phases():
    """MVP(Phase 0·1)만 작업 이슈로 만든다. 고도화·출시(Phase 2 이후)는 MVP를 보고 방향을 정한 뒤 한다 (2026-12-17 대표 결정)"""
    md = """## 2. 작업 분해 구조 (WBS)
### Phase 0. 프로젝트 기반 구축
| WBS ID | 대분류 (Epic) | 작업 항목 (Task) | 담당 | 상태 |
| --- | --- | --- | --- | --- |
| 0.1 | 기반 | 개발 환경·디자인 시스템 설정 | @frontend | `TODO` |
### Phase 1. MVP 핵심 기능 개발
| WBS ID | 대분류 (Epic) | 작업 항목 (Task) | 담당 | 상태 |
| --- | --- | --- | --- | --- |
| 1.1 | 메인 | 메인 화면과 검색 | @frontend | `TODO` |
### Phase 2. 베타 오픈 및 고도화
| WBS ID | 대분류 (Epic) | 작업 항목 (Task) | 담당 | 상태 |
| --- | --- | --- | --- | --- |
| 2.1 | 성능 | 성능·접근성·SEO 정비 | @frontend | `TODO` |
"""
    titles = [t for t, _ in pf.plan_items(md)]
    assert any("메인 화면" in t for t in titles)
    assert not any("성능" in t for t in titles)


@pytest.mark.asyncio
async def test_앞_작업이_QA에_들어가면_다음_작업의_착수를_미리_시작한다():
    """리뷰를 기다리는 동안 모델이 놀지 않게 다음 작업의 질문·기획서를 미리 한다 (test-4: QA 동안 착수가 멈춰 있었다).
    개발은 지금처럼 앞 작업이 끝난 뒤 시작한다"""
    orch = Orchestrator()
    gh = Mock(
        get_issue=Mock(return_value=_item(10, 1, "qa")),
        get_issues=Mock(return_value=[_item(10, 1, "qa"), _item(11, 2), _item(12, 3)]),
    )
    with patch.object(orch, "github", gh), patch.object(orch, "process_stage", new=AsyncMock()) as process, \
         patch("websocket.manager.broadcast", new=AsyncMock()):
        await orch.kickoff_next_plan_item("o/r", 10)
    process.assert_awaited_once_with("kickoff", 11, "o/r")


@pytest.mark.asyncio
async def test_미리_착수하면_라벨도_착수로_옮겨_화면_착수_칸에_보인다():
    """wavve-copy #10: 미리 착수한 이슈가 stage/pending 그대로라 화면 대기 칸에 보였다"""
    orch = Orchestrator()
    gh = Mock(
        get_issue=Mock(return_value=_item(10, 1, "qa")),
        get_issues=Mock(return_value=[_item(10, 1, "qa"), _item(11, 2)]),
    )
    with patch.object(orch, "github", gh), patch.object(orch, "process_stage", new=AsyncMock()), \
         patch("websocket.manager.broadcast", new=AsyncMock()) as broadcast:
        await orch.kickoff_next_plan_item("o/r", 10)
    gh.replace_label_group.assert_called_once_with("o/r", 11, "stage/", "stage/kickoff")
    broadcast.assert_awaited()


@pytest.mark.asyncio
async def test_다음_작업이_이미_착수를_지났으면_미리_시작하지_않는다():
    orch = Orchestrator()
    gh = Mock(
        get_issue=Mock(return_value=_item(10, 1, "qa")),
        get_issues=Mock(return_value=[_item(10, 1, "qa"), _item(11, 2, "development")]),
    )
    with patch.object(orch, "github", gh), patch.object(orch, "process_stage", new=AsyncMock()) as process:
        await orch.kickoff_next_plan_item("o/r", 10)
        # 계획 작업이 아닌 이슈는 아무것도 하지 않는다
        gh.get_issue.return_value = {"number": 3, "body": "일반 이슈", "labels": ["stage/qa"]}
        await orch.kickoff_next_plan_item("o/r", 3)
    process.assert_not_awaited()


@pytest.mark.asyncio
async def test_착수는_앞_차례가_QA이면_차례로_보지만_개발은_아니다():
    orch = Orchestrator()
    earlier = {"number": 10, "state": "open", "body": "<!-- plan-item: parent=5 order=1 -->", "labels": ["stage/qa"]}
    gh = Mock(get_issues=Mock(return_value=[earlier]), get_issue=Mock(return_value=earlier))
    body = "<!-- plan-item: parent=5 order=2 -->"
    with patch.object(orch, "github", gh):
        assert await orch.is_plan_item_turn("o/r", body, kickoff=True) is True
        assert await orch.is_plan_item_turn("o/r", body) is False
        earlier["labels"] = ["stage/development"]
        assert await orch.is_plan_item_turn("o/r", body, kickoff=True) is False


@pytest.mark.asyncio
async def test_디자인_기준은_서버가_찍은_레퍼런스_값과_캡처를_함께_올린다(tmp_path):
    """레퍼런스를 데이터로 고정한다: 서버가 뽑은 값을 지시에 넣고, 캡처·값 파일을 DESIGN.md와 같은 PR로 올린다 (2026-12-19 대표 결정)"""
    flow = pf.ProjectMixin.__new__(pf.ProjectMixin)
    gh = Mock(read_file=Mock(return_value=""), default_branch=Mock(return_value="main"),
              create_pr=Mock(return_value={"number": 6}), squash_merge_pr=Mock(return_value={"merged": True}))
    flow.github = gh
    form = ProjectForm.parse({"design_refs": "https://www.wavve.com/"})

    def fake_capture(url, work_dir, target="responsive"):
        (work_dir / "design").mkdir(parents=True)
        for name in ("reference-desktop.png", "reference-mobile.png"):
            (work_dir / "design" / name).write_bytes(b"\x89PNG")
        (work_dir / "design" / "reference.json").write_text('{"url": "x"}', encoding="utf-8")
        return {"background": "rgb(27, 27, 27)", "header_height": 74}
    write = Mock(return_value="# 디자인 기준\n" + "내용 " * 100)
    with patch("agent_runner.enabled", return_value=True), \
         patch("design_ref.capture_reference", side_effect=fake_capture), \
         patch("designer.write_design_doc", write), \
         patch("designer.capture_root", return_value=tmp_path):
        await flow._commit_design_doc("o/r", form)
    # 모델에게 서버가 뽑은 값을 넘긴다
    assert "rgb(27, 27, 27)" in write.call_args.kwargs.get("reference_values", "")
    paths = [c.args[1] for c in gh.put_file.call_args_list]
    assert "docs/DESIGN.md" in paths
    assert {"docs/design/reference-desktop.png", "docs/design/reference-mobile.png", "docs/design/reference.json"} <= set(paths)


def test_ROADMAP은_프로토타입_MVP_고도화_단계로_쓰고_백엔드는_2단계에_둔다():
    """MVP는 미완성 버전이다: 대표가 화면을 보고 방향을 정한 뒤 백엔드를 만든다 (2026-12-19 대표 결정, wavve-copy-2 #11)"""
    import onboarding
    body = onboarding.issue_spec(2)["body"]
    assert "1단계 프로토타입" in body and "2단계 MVP" in body and "3단계 고도화" in body
    # 백엔드를 골라도 1단계에는 넣지 않고, 데이터는 목 데이터를 한 곳에서 읽는다
    assert "목 데이터" in body and "한 곳" in body
    assert "백엔드" in body and "2단계" in body

# --- 단계 자동 이어 가기 (1단계 → 2단계 MVP → 3단계 고도화, 2026-12-19 대표 결정) ---
STAGED_ROADMAP = """# ROADMAP

### 1단계. 프로토타입
| WBS ID | 대분류 (Epic) | 작업 항목 (Task) | 상태 |
| :--- | :--- | :--- | :--- |
| 1.1 | 기반 설정 | 린트와 CI | `DONE` |

### 2단계. MVP (백엔드 연결)
| WBS ID | 대분류 (Epic) | 작업 항목 (Task) | 상태 |
| :--- | :--- | :--- | :--- |
| 2.1 | 백엔드 기반 | DB 스키마와 API | `TODO` |
| 2.2 | 데이터 연결 | 목 데이터를 실제 API로 교체 | `TODO` |

### 3단계. 고도화
| WBS ID | 대분류 (Epic) | 작업 항목 (Task) | 상태 |
| :--- | :--- | :--- | :--- |
| 3.1 | 성능 | 이미지 최적화 | `TODO` |

---

## 3. 향후 백로그
- [ ] 다국어
"""


def test_단계_절만_잘라_낸다():
    section = pf.stage_section(STAGED_ROADMAP, 2)
    assert section.startswith("### 2단계. MVP")
    assert "2.2" in section and "3.1" not in section and "1.1" not in section


def test_단계_작업은_그_단계_절의_남은_작업만():
    assert [t for t, _ in pf.stage_items(STAGED_ROADMAP, 2)] == ["백엔드 기반: DB 스키마와 API", "데이터 연결: 목 데이터를 실제 API로 교체"]
    assert [t for t, _ in pf.stage_items(STAGED_ROADMAP, 3)] == ["성능: 이미지 최적화"]
    assert pf.stage_items(STAGED_ROADMAP, 4) == []


def test_다음_단계는_계획이_끝나고_열린_작업이_없을_때만():
    done = [pf.PLAN_DONE + "\n..."]
    assert pf.next_stage(done, 0, STAGED_ROADMAP) == 2
    # 아직 1단계 작업이 열려 있으면 시작할 수 없다
    assert pf.next_stage(done, 1, STAGED_ROADMAP) is None
    # 계획 이슈가 아니면(작업 등록 표식 없음) 없다
    assert pf.next_stage(["아무 코멘트"], 0, STAGED_ROADMAP) is None
    # 2단계를 시작했으면 다음은 3단계, 3단계 절이 없으면 없다
    assert pf.next_stage(done + [pf.stage_started(2)], 0, STAGED_ROADMAP) == 3
    assert pf.next_stage(done + [pf.stage_started(3)], 0, STAGED_ROADMAP) is None


def _stage_github(roadmap=STAGED_ROADMAP):
    gh = Mock()
    gh.read_file.return_value = roadmap
    # 1단계 작업 두 개(닫힘)가 있어 2단계는 3번째 차례부터 이어 간다
    gh.get_issues.return_value = [
        {"number": 2, "body": "<!-- plan-item: parent=1 order=1 -->", "state": "closed"},
        {"number": 3, "body": "<!-- plan-item: parent=1 order=2 -->", "state": "closed"},
    ]
    gh.default_branch.return_value = "main"
    gh.create_pr.return_value = {"number": 9}
    gh.squash_merge_pr.return_value = {"merged": True}
    gh.create_issue.side_effect = [{"number": 10 + i} for i in range(20)]
    return gh



def _stage_comments(*heads):
    return [{"body": h} for h in (pf.PLAN_DONE,) + heads]


@pytest.mark.asyncio
async def test_1단계가_끝나면_2단계_작업을_이어_만들고_시작한다():
    orch = Orchestrator()
    gh = _stage_github()
    gh.get_comments.return_value = _stage_comments()
    with patch.object(orch, "github", gh), patch("mac_notify.notify") as notify, \
         patch.object(orch, "process_stage", new=AsyncMock()) as process:
        await orch._finish_stage("o/r", 1)
    titles = [c.args[1] for c in gh.create_issue.call_args_list]
    assert titles == ["백엔드 기반: DB 스키마와 API", "데이터 연결: 목 데이터를 실제 API로 교체"]
    # 1단계 작업 두 개 뒤 차례로 이어 붙인다
    assert "plan-item: parent=1 order=3" in gh.create_issue.call_args_list[0].args[2]
    assert gh.add_comment.call_args.args[2].startswith(pf.stage_started(2))
    assert "2단계" in notify.call_args.args[0]
    process.assert_awaited_once_with("pending", 10, "o/r")


@pytest.mark.asyncio
async def test_마지막_단계가_끝나면_완성을_한_번만_알린다():
    orch = Orchestrator()
    gh = _stage_github()
    gh.get_comments.return_value = _stage_comments(pf.stage_started(2), pf.stage_started(3))
    with patch.object(orch, "github", gh), patch("mac_notify.notify") as notify:
        await orch._finish_stage("o/r", 1)
        gh.get_comments.return_value = _stage_comments(pf.stage_started(2), pf.stage_started(3), pf.ALL_DONE)
        await orch._finish_stage("o/r", 1)
    gh.create_issue.assert_not_called()
    assert gh.add_comment.call_count == 1 and gh.add_comment.call_args.args[2].startswith(pf.ALL_DONE)
    assert "완성" in notify.call_args.args[0]


@pytest.mark.asyncio
async def test_남은_작업이_없는_단계는_건너뛰고_다음_단계로_간다():
    orch = Orchestrator()
    gh = _stage_github(STAGED_ROADMAP.replace("`TODO` |\n| 2.2", "`DONE` |\n| 2.2").replace("교체 | `TODO`", "교체 | `DONE`"))
    comments = _stage_comments()
    gh.get_comments.side_effect = lambda *_: comments
    gh.add_comment.side_effect = lambda _r, _n, body: comments.append({"body": body})
    with patch.object(orch, "github", gh), patch("mac_notify.notify"), \
         patch.object(orch, "process_stage", new=AsyncMock()) as process:
        await orch._finish_stage("o/r", 1)
    assert [c.args[1] for c in gh.create_issue.call_args_list] == ["성능: 이미지 최적화"]
    process.assert_awaited_once()


@pytest.mark.asyncio
async def test_다음_단계를_시작하지_못하면_계획_이슈에_사유를_남긴다():
    orch = Orchestrator()
    gh = _stage_github()
    gh.get_comments.return_value = _stage_comments()
    gh.read_file.side_effect = RuntimeError("읽기 실패")
    with patch.object(orch, "github", gh), patch("mac_notify.notify") as notify:
        await orch._finish_stage("o/r", 1)
    assert "읽기 실패" in gh.add_comment.call_args.args[2]
    assert "멈춤" in notify.call_args.args[0]


# --- 1단계 작업은 리뷰 없이 CI만 보고, 단계가 끝나면 바로 다음 단계로 간다 ---
def test_작업_이슈의_단계를_본문으로_안다():
    assert pf.item_stage("<!-- plan-item: parent=1 order=2 -->\n작업\n\n#1 계획의 2번째 작업") == 1
    assert pf.item_stage("<!-- plan-item: parent=1 order=9 -->\n작업\n\n#1 계획 2단계의 1번째 작업") == 2
    assert pf.item_stage("그냥 이슈") is None


@pytest.mark.asyncio
async def test_1단계가_끝나면_리뷰_없이_바로_2단계로_간다():
    # v4.1.4: 단계 끝 전체 리뷰를 없앴다 (2026-12-22 대표 결정)
    orch = Orchestrator()
    gh = _stage_github()
    gh.get_comments.return_value = [{"body": pf.PLAN_DONE}]
    with patch.object(orch, "github", gh), patch.object(orch, "start_stage", new=AsyncMock()) as start:
        await orch._finish_stage("o/r", 1)
    assert start.await_args.args[2] == 2
    gh.create_pr.assert_not_called()


@pytest.mark.asyncio
async def test_디자인_기준을_쓰는_동안은_현황에_디자이너의_일로_알린다():
    # 새 프로젝트의 디자인 기준은 디자이너의 일이다 (2026-12-22 대표 요청: 화면이 기획자의 준비로 보였다)
    orch = Orchestrator()
    gh = _github([h + "\n\nx" for h in (pf.SETUP_DONE, pf.SCAFFOLD_DONE, pf.AGENTS_DONE, pf.BASE_DOCS_DONE)])
    seen = {}

    async def design(repo, form):
        seen["during"] = orch.status()["designing"]
        return "x"

    with patch.object(orch, "github", gh), patch.object(orch, "_commit_design_doc", new=design), \
         patch.object(orch, "create_onboarding_issue", new=AsyncMock(return_value={"number": 7})):
        await orch._project_steps("o/r", 5)
    assert seen["during"] == [orch.issue_key("o/r", 5)]
    assert orch.status()["designing"] == []
