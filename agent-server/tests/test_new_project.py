"""새 프로젝트 양식 → AGENTS.md 생성, 온보딩 이어가기 테스트"""

import pytest
from unittest.mock import AsyncMock, Mock, patch

import onboarding
from project_setup import ProjectForm, render_agents_md


def test_render_frontend_project_with_pnpm():
    """고른 스택·패키지 매니저에 맞춰 역할·검사 명령·저장소 주소를 채운다"""
    form = ProjectForm.parse({
        "overview": "옛 비디오 대여점 스타일의 영화 OTT",
        "stack": ["React", "TypeScript", "Tailwind CSS", "Vitest", "Playwright", "Vercel"],
        "package_manager": "pnpm",
        "features": "작품 탐색\n\n검색",
        "design_refs": ["https://example.com"],
    })
    text = render_agents_md("o/movie", form)
    assert "10년 차 시니어 프론트엔드 개발자(React, TypeScript, Tailwind CSS 전문가)" in text
    assert "https://github.com/o/movie" in text
    for cmd in ("`pnpm lint`", "`pnpm typecheck`", "`pnpm test`", "`pnpm test:e2e`", "`pnpm build`"):
        assert cmd in text
    assert "  - 작품 탐색\n  - 검색" in text
    assert "**배포**: Vercel" in text
    assert "커스텀 훅(`hooks/`)" in text
    assert "{{" not in text


def test_render_vue_and_empty_fields():
    """Vue는 컴포저블. 빈 칸은 작업하면서 정한다고 적는다. 언어는 고르지 않아도 TypeScript로 고정된다"""
    text = render_agents_md("o/r", ProjectForm.parse({"stack": ["Vue", "vanilla-extract"], "package_manager": "yarn"}))
    assert "프론트엔드 개발자(Vue, TypeScript, vanilla-extract 전문가)" in text and "컴포저블(`composables/`)" in text
    assert "**서비스 개요**: 작업하면서 정합니다" in text
    assert "`yarn typecheck`" in text  # TypeScript 고정이라 타입 검사 명령도 항상 들어간다


def test_parse_cleans_untrusted_input():
    """줄바꿈·모르는 패키지 매니저·과한 개수는 정리한다"""
    form = ProjectForm.parse({"overview": "a\n# 주입", "package_manager": "rush", "stack": [f"s{i}" for i in range(50)]})
    assert form.overview == "a # 주입"
    assert form.package_manager == "npm"
    assert len(form.stack) == 30
    # 언어는 TypeScript로 고정이라 빈 양식에도 들어간다
    assert ProjectForm.parse(None).stack == ["TypeScript"]


def test_marker_carries_parent_issue():
    body = onboarding.issue_spec(2, parent=7)["body"]
    assert (onboarding.step_of(body), onboarding.parent_of(body)) == (2, 7)
    assert onboarding.parent_of(onboarding.issue_spec(1)["body"]) == 0


def test_roadmap_step_asks_backend_tasks_with_owner_and_estimate():
    """ROADMAP 지시는 백엔드가 있으면 서버 작업을 @backend 담당으로 공수·일정에 넣게 한다"""
    body = onboarding.issue_spec(2)["body"]
    assert "@backend" in body and "공수(MD)" in body and "목 데이터" in body


@pytest.mark.asyncio
async def test_finish_onboarding_creates_next_then_starts_first_issue():
    """1·2단계가 끝나면 다음 온보딩을(첫 이슈 번호를 이어 받아), 3단계가 끝나면 기다리던 첫 이슈를 시작한다"""
    from orchestrator import Orchestrator

    orch = Orchestrator()
    orch.github = Mock()
    orch.create_onboarding_issue = AsyncMock()
    orch.process_stage = AsyncMock()

    await orch.finish_onboarding_step("o/r", onboarding.issue_spec(1, parent=5)["body"])
    orch.create_onboarding_issue.assert_awaited_once_with("o/r", 2, 5)

    await orch.finish_onboarding_step("o/r", onboarding.issue_spec(3, parent=5)["body"])
    orch.process_stage.assert_awaited_once_with("pending", 5, "o/r")

    # 첫 이슈가 없는 온보딩(직접 시작)은 마지막에 아무것도 시작하지 않는다
    orch.process_stage.reset_mock()
    await orch.finish_onboarding_step("o/r", onboarding.issue_spec(3)["body"])
    orch.process_stage.assert_not_awaited()


@pytest.mark.asyncio
async def test_existing_agents_md_is_not_overwritten():
    """저장소에 AGENTS.md가 있으면 PR을 만들지 않는다"""
    import project_flow

    github = Mock()
    github.get_agents_md.return_value = "# 기존 규칙"
    note = await project_flow.commit_agents_md(github, "o/r", ProjectForm())
    assert "그대로" in note
    github.create_pr.assert_not_called()


@pytest.mark.asyncio
async def test_agents_md_goes_through_pr_and_merge():
    """AGENTS.md가 없으면 브랜치에 올리고 PR을 만들어 squash 병합한다"""
    import project_flow

    github = Mock()
    github.get_agents_md.return_value = ""
    github.default_branch.return_value = "main"
    github.create_pr.return_value = {"number": 3}
    github.squash_merge_pr.return_value = {"merged": True}
    note = await project_flow.commit_agents_md(github, "o/r", ProjectForm(stack=["React"]))
    path, content = github.put_file.call_args.args[1:3]
    assert path == "AGENTS.md" and "React" in content
    assert "PR #3" in note


@pytest.mark.asyncio
async def test_merged_onboarding_closes_without_qa():
    """온보딩 PR이 병합되면 QA로 보내지 않고 닫은 뒤 다음 차례로 넘어간다"""
    from orchestrator import Orchestrator, Task, Stage
    from delivery import DeliveryResult

    orch = Orchestrator()
    orch.github = Mock()
    orch.github.get_issue.return_value = {"body": onboarding.issue_spec(2, parent=5)["body"], "labels": []}
    orch.get_agent = Mock(return_value=Mock())
    orch.finish_onboarding_step = AsyncMock()
    orch.process_stage = AsyncMock()
    orch._notify = AsyncMock()
    orch._broadcast_stage = AsyncMock()
    pipeline = Mock(run=AsyncMock(return_value=DeliveryResult(True, "병합됨")))

    with patch("delivery.DeliveryPipeline", return_value=pipeline):
        await orch._deliver(Task(Stage.DEVELOPMENT, 9, "o", "r"), "o/r", {"pr_number": 1, "branch": "b"})

    orch.github.set_issue_state.assert_called_once_with("o/r", 9, "closed")
    orch.finish_onboarding_step.assert_awaited_once()
    orch.process_stage.assert_not_awaited()


@pytest.mark.asyncio
async def test_1단계_작업_PR은_리뷰를_받지_않는다고_안내한다():
    """단계 끝 전체 리뷰는 없앴으므로 '나중에 한 번에 리뷰' 같은 안내를 하지 않는다"""
    from orchestrator import Orchestrator, Task, Stage
    from delivery import DeliveryResult

    orch = Orchestrator()
    orch.github = Mock()
    orch.github.get_issue.return_value = {"title": "기반 설정", "body": "<!-- plan-item: parent=1 order=2 -->\n기반 설정", "labels": []}
    orch.github.read_file.return_value = ""
    orch.get_agent = Mock(return_value=Mock())
    orch._notify = AsyncMock()
    orch._broadcast_stage = AsyncMock()
    orch.process_stage = AsyncMock()
    pipeline = Mock(run=AsyncMock(return_value=DeliveryResult(False, "멈춤")))

    with patch("delivery.DeliveryPipeline", return_value=pipeline):
        try:
            await orch._deliver(Task(Stage.DEVELOPMENT, 9, "o", "r"), "o/r", {"pr_number": 1, "branch": "b"})
        except Exception:
            pass

    first = next(c.args[2] for c in orch.github.add_comment.call_args_list if "PR #1을 올렸어요" in c.args[2])
    assert "리뷰는 받지 않아요" in first
    assert "한 번에 받아요" not in first


def test_env_example_is_allowed_but_real_env_is_protected():
    """비밀값이 없는 .env.example은 만들 수 있고, 실제 .env와 .env.local은 계속 막는다"""
    from policy import is_protected_path

    assert not is_protected_path(".env.example")
    assert not is_protected_path("apps/web/.env.example")
    assert is_protected_path(".env")
    assert is_protected_path(".env.local")
    assert is_protected_path("apps/web/.env")


def test_every_agent_reads_its_skill_file():
    """에이전트 지침은 skills/<이름>/SKILL.md의 지침 절에서 오고, 사람용 개요·머리말은 모델에게 보내지 않는다"""
    from agents.base import load_skill
    from agents.planner import PlannerAgent

    # v3.0.0: 에이전트는 기획자와 개발자 둘. 기획자 지침은 하는 일(질문·기획서·규칙 문답)마다 절이 따로 있다
    texts = [load_skill("development")] + [load_skill("planner", section) for section in ("질문 지침", "기획서 지침", "규칙 문답 지침")]
    for text in texts:
        assert text.strip() and "## 개요" not in text and "description:" not in text
    # 질문은 객관식(JSON)으로만 하고, 물을 것이 없으면 NONE이라고 답하게 한다
    assert "NONE" in PlannerAgent.ASK and "options" in PlannerAgent.ASK and "NONE" in PlannerAgent.RULES_ASK
    assert "완료 기준" in PlannerAgent.PLAN
    assert "===FILE:" in load_skill("development")


def test_missing_skill_section_fails_fast():
    from agents.base import load_skill
    with pytest.raises(ValueError, match="없습니다"):
        load_skill("development", "없는 절")


@pytest.mark.parametrize("path", ["/etc/passwd", "../x.txt", "src/../../x", "~/.ssh/config", "C:\\\\x", "a\\\\b", ""])
def test_paths_outside_repo_are_rejected(path):
    """모델이 저장소 밖을 가리키는 경로를 내면 정책 검사에서 막는다"""
    from policy import validate_changes
    ok, reason = validate_changes([{"path": path, "content": "x"}])
    assert not ok and "저장소 밖" in reason


def test_apply_changes_never_writes_outside(tmp_path):
    """정책 검사를 건너뛰어도 실제 쓰기 단계에서 작업 폴더 밖 경로를 거부한다"""
    from agents.development import DevelopmentAgent
    repo = tmp_path / "repo"
    repo.mkdir()
    agent = DevelopmentAgent.__new__(DevelopmentAgent)
    with pytest.raises(ValueError):
        agent._apply_changes(repo, [{"path": "../escape.txt", "content": "x"}])
    assert not (tmp_path / "escape.txt").exists()
    assert agent._apply_changes(repo, [{"path": "src/a.ts", "content": "x"}]) == ["src/a.ts"]


def test_pr_body_does_not_auto_close_issue():
    """PR 본문에 closes/fixes 키워드가 없어 병합 순간 이슈가 닫히지 않는다 (닫는 것은 QA 종료)"""
    import re
    from agents.development import DevelopmentAgent
    body = DevelopmentAgent.__new__(DevelopmentAgent)._pr_body(7, ["a.ts"])
    assert "#7" in body
    assert not re.search(r"\b(close[sd]?|fix(e[sd])?|resolve[sd]?)\s+#7", body, re.I)


def test_too_many_files_are_rejected():
    """한 번에 상한보다 많은 파일을 바꾸면 막는다"""
    from policy import MAX_CHANGED_FILES, validate_changes
    ok, reason = validate_changes([{"path": f"f{i}.ts", "content": "x"} for i in range(MAX_CHANGED_FILES + 1)])
    assert not ok and "상한" in reason


def test_onboarding_titles_have_no_step_numbers_or_onboarding_word():
    """새 프로젝트 흐름은 문답을 건너뛰어 '2/3'부터 보이면 헷갈리므로 제목에 번호와 '온보딩'을 쓰지 않는다"""
    for step in (1, 2, 3):
        title = onboarding.issue_spec(step)["title"]
        assert "/3" not in title and "온보딩" not in title
        # 초기 세팅 이슈는 모두 같은 접두사를 쓴다
        assert title.startswith("[프로젝트 설정] ")


def test_backend_choice_makes_fullstack_role_and_backend_line():
    """백엔드를 고르면 풀스택 역할과 백엔드 줄이 들어가고, 안 고르면 목 데이터로 만든다고 적는다"""
    text = render_agents_md("o/r", ProjectForm.parse({"stack": ["Next.js", "Supabase", "PostgreSQL"]}))
    assert "10년 차 시니어 풀스택 개발자(Next.js, TypeScript 전문가)" in text
    assert "**백엔드**: Supabase, PostgreSQL" in text
    plain = render_agents_md("o/r", ProjectForm.parse({"stack": ["Next.js"]}))
    assert "프론트엔드 개발자" in plain and "**백엔드**: 없음 (서버가 필요한 기능은 목 데이터로 만듭니다)" in plain


def test_api_field_keeps_names_and_links_but_drops_keys():
    """외부 API 칸은 이름·문서 주소만 남긴다. 키처럼 보이는 값은 공개 저장소에 남지 않게 지운다"""
    form = ProjectForm.parse({"apis": "TMDB https://developer.themoviedb.org/docs/getting-started\n"
                                      "OpenAI sk-proj-AbC123dEf456GhI789jKl0"})
    assert form.apis[0] == "TMDB https://developer.themoviedb.org/docs/getting-started"
    assert form.apis[1] == "OpenAI [키 삭제됨]"
    text = render_agents_md("o/r", form)
    assert "  - TMDB https://developer.themoviedb.org/docs/getting-started" in text and "sk-proj" not in text


def test_project_api_stores_cleaned_form_without_keys():
    """계획 이슈 본문에는 정리한 양식만 저장한다 (원본에 키나 모르는 값이 있어도 남지 않음)"""
    from fastapi.testclient import TestClient
    import main
    import common
    from auth import verify_api_key
    main.app.dependency_overrides[verify_api_key] = lambda: True
    try:
        with patch.object(main.orchestrator.github, "create_repo", return_value="me/new"), \
             patch.object(main.orchestrator.github, "create_issue", return_value={"number": 1}) as issue, \
             patch("agent_runner.problems", return_value=[]), \
             patch.object(common, "start_agent"):
            res = TestClient(main.app).post("/api/projects", json={
                "name": "new", "project": {"apis": "X ghp_A1b2C3d4E5f6G7h8I9j0K1", "evil": 1},
            })
        assert res.status_code == 200, res.text
        body = issue.call_args.args[2]
        assert "ghp_" not in body and "evil" not in body and "[키 삭제됨]" in body
    finally:
        main.app.dependency_overrides.clear()


def test_api_field_drops_assigned_keys_and_keys_at_the_length_limit():
    """`api_key=` 뒤의 키, 주소 쿼리의 키, 길이 제한 경계에 걸린 키도 지운다. 일반 문서 주소는 남긴다"""
    form = ProjectForm.parse({"apis": [
        "OpenAI api_key=AbC123dEf456GhI789jKl0",
        "Maps https://maps.example.com/js?key=AbC123dEf456GhI789jKl0&v=3",
        ("x" * 180) + " " + ("A1" * 10),
        "TMDB https://developer.themoviedb.org/reference/a1b2c3d4e5f6g7h8i9j0k1",
    ]})
    assert form.apis[0] == "OpenAI api_key=[키 삭제됨]"
    assert form.apis[1] == "Maps https://maps.example.com/js?key=[키 삭제됨]&v=3"
    assert "A1A1" not in form.apis[2]
    assert form.apis[3] == "TMDB https://developer.themoviedb.org/reference/a1b2c3d4e5f6g7h8i9j0k1"


def test_project_api_refuses_to_start_when_runner_is_not_ready():
    """Docker나 실행 이미지가 없으면 저장소를 만들기 전에 거부한다 (test-2: Colima가 꺼진 채 시작해 옛 방식으로 돌았다)"""
    from fastapi.testclient import TestClient
    import main
    from auth import verify_api_key
    main.app.dependency_overrides[verify_api_key] = lambda: True
    try:
        with patch("agent_runner.problems", return_value=["Docker(Colima)에 연결할 수 없어요"]), \
             patch.object(main.orchestrator.github, "create_repo") as create:
            res = TestClient(main.app).post("/api/projects", json={"name": "new"})
        assert res.status_code == 503 and "Docker" in res.json()["detail"]
        create.assert_not_called()
    finally:
        main.app.dependency_overrides.clear()


# --- 레파지토리 양식: BaaS 조건과 필수 칸 (2026-12-22 대표 결정) ---
def test_BaaS는_프론트엔드_유형만_받는다():
    """백엔드가 있는 풀스택·모노레포는 BaaS 값을 버린다 (화면도 그 유형에서는 BaaS 칸을 숨긴다)"""
    front = ProjectForm.parse({"project_type": "frontend", "frontend": "React", "baas": "Supabase"})
    assert front.choices.get("baas") == "Supabase"
    full = ProjectForm.parse({"project_type": "fullstack", "frontend": "React", "baas": "목 데이터(MSW)",
                              "backend_framework": "NestJS"})
    assert "baas" not in full.choices and "MSW" not in full.stack


def test_고르지_않은_필수_칸을_알려_준다():
    """컴포넌트 문서(기본 넣지 않음)와 기본값이 있는 Java 빌드 도구를 뺀 고르는 칸은 비어 있으면 안 된다"""
    from project_setup import missing_required
    assert missing_required(ProjectForm.parse({"project_type": "frontend", "frontend": "React"})) == ["스타일", "상태 관리", "BaaS / 간이 서버"]
    assert missing_required(ProjectForm.parse({"project_type": "monorepo"})) == [
        "모노레포 도구", "프론트엔드 프레임워크", "스타일", "상태 관리", "백엔드 프레임워크", "DB", "ORM / 데이터 접근"]
    # 백엔드 유형은 Spring Boot·Gradle이 기본이고, Spring Boot + MongoDB는 ORM을 묻지 않는다
    assert missing_required(ProjectForm.parse({"project_type": "backend"})) == ["DB", "ORM / 데이터 접근"]
    assert missing_required(ProjectForm.parse({"project_type": "backend", "db": "MongoDB"})) == []
    done = {"project_type": "frontend", "frontend": "Vue", "style": "Sass", "state": "Pinia", "baas": "Supabase"}
    assert missing_required(ProjectForm.parse(done)) == []


def test_프로젝트_API는_필수_칸이_비면_422로_거부한다():
    """화면 양식(project_type을 보낸 요청)에 고르지 않은 필수 칸이 있으면 저장소를 만들기 전에 거부한다"""
    from fastapi.testclient import TestClient
    import main
    from auth import verify_api_key
    main.app.dependency_overrides[verify_api_key] = lambda: True
    try:
        with patch("agent_runner.problems", return_value=[]), \
             patch.object(main.orchestrator.github, "create_repo") as create:
            res = TestClient(main.app).post("/api/projects", json={
                "name": "new", "project": {"project_type": "frontend", "frontend": "React", "style": "Sass"}})
        assert res.status_code == 422
        assert "상태 관리" in res.json()["detail"] and "BaaS / 간이 서버" in res.json()["detail"]
        create.assert_not_called()
    finally:
        main.app.dependency_overrides.clear()


def test_처음_보는_저장소의_이슈도_필수_칸이_비면_422로_거부한다():
    from fastapi.testclient import TestClient
    import main
    from auth import verify_api_key
    main.app.dependency_overrides[verify_api_key] = lambda: True
    try:
        with patch.object(main.orchestrator.github, "create_issue") as create:
            res = TestClient(main.app).post("/api/issues", json={
                "repo": "o/brandnew", "title": "첫 이슈", "project": {"project_type": "backend", "backend_framework": "NestJS"}})
        assert res.status_code == 422 and "DB" in res.json()["detail"]
        create.assert_not_called()
    finally:
        main.app.dependency_overrides.clear()
