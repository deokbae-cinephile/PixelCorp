"""v4.0.0: 디자인 단계(디자이너), 역할별 모델·preset 설정, 레파지토리 양식(유형·화면 대상·호환 도구), 유형별 뼈대 명령, 화면 대상별 캡처"""
import json
from unittest.mock import AsyncMock, Mock

import pytest

import design_ref
import scaffold
import settings
from project_setup import ProjectForm, auto_tools, render_agents_md
from task_types import DESIGN_SPEC_HEADER, DESIGN_STARTED


# --- 디자이너 ---
@pytest.mark.asyncio
async def test_디자이너는_명세를_남기고_개발로_넘긴다(monkeypatch):
    from agents.design_spec import DesignerAgent
    monkeypatch.setenv("SETTINGS_FILE", "/nonexistent/settings.json")
    gh = Mock()
    gh.get_issue = Mock(return_value={"number": 7, "title": "메인: 헤더·배너", "body": "헤더", "labels": []})
    gh.get_comments = Mock(return_value=[{"body": "## 📋 기획서\n\n헤더를 만든다"}])
    gh.get_agents_md = Mock(return_value="# 규칙")
    ref = {"target": "pc", "desktop": {"background": "rgb(27, 27, 27)", "header_height": 74, "content_left": 100}}
    gh.read_file = Mock(side_effect=lambda repo, path: json.dumps(ref) if path == design_ref.REFERENCE_JSON else "# DESIGN")
    llm = Mock(chat=AsyncMock(return_value="### 대상 영역\n헤더 74px"))
    result = await DesignerAgent(llm, gh).execute({"repo": "o/r", "issue_number": 7})
    bodies = [c.args[2] for c in gh.add_comment.call_args_list]
    assert bodies[0].startswith(DESIGN_STARTED) and bodies[1] == f"{DESIGN_SPEC_HEADER}\n\n### 대상 영역\n헤더 74px"
    gh.replace_label_group.assert_called_once_with("o/r", 7, "stage/", "stage/development")
    # PC Only면 데스크톱 측정값만 넘기고, 기획서·DESIGN.md를 함께 준다
    sent = llm.chat.await_args.args[0][1]["content"]
    assert "[desktop]" in sent and "[mobile]" not in sent and "헤더를 만든다" in sent and "PC Only" in sent
    assert result["status"] == "success"


@pytest.mark.asyncio
async def test_디자이너가_명세를_못_써도_개발로_넘긴다(monkeypatch):
    from agents.design_spec import DesignerAgent
    monkeypatch.setenv("SETTINGS_FILE", "/nonexistent/settings.json")
    gh = Mock(get_issue=Mock(return_value={"number": 7, "title": "메인", "body": ""}), get_comments=Mock(return_value=[]),
              get_agents_md=Mock(return_value=""), read_file=Mock(return_value=""))
    llm = Mock(chat=AsyncMock(side_effect=RuntimeError("모델 꺼짐")))
    await DesignerAgent(llm, gh).execute({"repo": "o/r", "issue_number": 7})
    gh.replace_label_group.assert_called_once_with("o/r", 7, "stage/", "stage/development")
    assert not any(c.args[2].startswith(DESIGN_SPEC_HEADER) for c in gh.add_comment.call_args_list)


# --- 설정 ---
def test_역할별_설정을_저장하고_모르는_값은_버린다(monkeypatch, tmp_path):
    monkeypatch.setenv("SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.delenv("PLANNER_MODEL", raising=False)
    monkeypatch.setenv("DEVELOPMENT_MODEL", "qwen4-35b-a3b-mlx")
    monkeypatch.setenv("LLM_REQUIRED_PRESET", "")
    settings.save({"planner": {"model": "gemma-4", "preset": "Gemma"}, "hacker": {"model": "x"}, "designer": {"model": "a" * 300}})
    roles = settings.roles()
    assert roles["planner"] == {"model": "gemma-4", "preset": "Gemma"}
    assert roles["designer"] == {"model": "qwen4-35b-a3b-mlx", "preset": settings.DEFAULT_PRESET}
    assert "hacker" not in json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))


def test_preset_목록은_LM_Studio_폴더에서_바로_읽는다(monkeypatch, tmp_path):
    (tmp_path / "Qwen4 35B A3B.preset.json").write_text(json.dumps({"name": "Qwen4 35B A3B"}), encoding="utf-8")
    (tmp_path / "새 preset.preset.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("LMSTUDIO_PRESETS_DIR", str(tmp_path))
    assert settings.presets() == ["Qwen4 35B A3B", "새 preset"]


def test_모델_목록에서_임베딩_모델은_뺀다(monkeypatch):
    """임베딩 모델은 대화를 못 하므로 설정 창에서 고를 수 없게 한다"""
    import io
    import urllib.request
    body = json.dumps({"data": [{"id": "qwen4-35b-a3b-mlx"}, {"id": "text-embedding-nomic-embed-text-v1.5"}]}).encode()
    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout=3: io.BytesIO(body))
    assert settings.models("http://lm") == ["qwen4-35b-a3b-mlx"]


def test_lms_목록에서도_임베딩_모델은_뺀다(monkeypatch):
    import subprocess
    import urllib.request

    def fail(url, timeout=3):
        raise OSError("꺼짐")
    items = [{"modelKey": "gemma-4", "type": "llm"}, {"modelKey": "nomic-embed", "type": "embedding"}]
    monkeypatch.setattr(urllib.request, "urlopen", fail)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: Mock(stdout=json.dumps(items)))
    assert settings.models("http://lm") == ["gemma-4"]


def test_LM_Studio에_없는_preset은_요청에_싣지_않는다(monkeypatch, tmp_path):
    """없는 preset을 실으면 LM Studio가 모든 요청을 거절한다(Cannot find preset) → 다른 맥에 옮기면 아무 작업도 돌지 않았다"""
    monkeypatch.setenv("SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setenv("LMSTUDIO_PRESETS_DIR", str(tmp_path / "presets"))
    monkeypatch.delenv("LLM_REQUIRED_PRESET", raising=False)
    assert settings.request_preset("developer") == ""
    (tmp_path / "presets").mkdir()
    (tmp_path / "presets" / "q.preset.json").write_text(json.dumps({"name": settings.DEFAULT_PRESET}), encoding="utf-8")
    assert settings.request_preset("developer") == settings.DEFAULT_PRESET


def test_에이전트와_OpenCode는_있는_preset만_싣는다(monkeypatch, tmp_path):
    import agent_runner
    from agents.planner import PlannerAgent
    monkeypatch.setenv("SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setenv("LMSTUDIO_PRESETS_DIR", str(tmp_path / "없음"))
    assert PlannerAgent(Mock(), Mock()).preset == ""
    cfg = agent_runner.opencode_config("qwen", "developer")
    assert "extraBody" not in cfg["providers"]["lmstudio"].get("settings", {})


def test_설정_API는_역할과_목록을_돌려준다(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from main import app
    monkeypatch.setenv("SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(settings, "models", lambda base: ["qwen4-35b-a3b-mlx", "gemma-4"])
    monkeypatch.setattr(settings, "presets", lambda: ["Qwen4 35B A3B"])
    import auth
    app.dependency_overrides[auth.verify_api_key] = lambda: "test"
    try:
        client = TestClient(app)
        got = client.put("/api/settings", json={"roles": {"designer": {"model": "gemma-4"}}}).json()
    finally:
        app.dependency_overrides.clear()
    assert got["roles"]["designer"]["model"] == "gemma-4" and got["models"] == ["qwen4-35b-a3b-mlx", "gemma-4"]
    assert got["defaults"] == {"model": settings.DEFAULT_MODEL, "preset": settings.DEFAULT_PRESET}


# --- 레파지토리 양식 ---
def test_유형에_맞지_않는_값은_버리고_호환_도구를_더한다():
    form = ProjectForm.parse({"project_type": "frontend", "target": "pc", "frontend": "Next.js", "style": "Tailwind CSS",
                              "baas": "목 데이터(MSW)", "backend_framework": "NestJS", "db": "MySQL", "package_manager": "bun"})
    assert form.project_type == "frontend" and form.target == "pc" and form.package_manager == "bun"
    assert "NestJS" not in form.stack and "MySQL" not in form.stack
    for tool in ("Next.js", "TypeScript", "Vitest", "Playwright", "MSW"):
        assert tool in form.stack
    assert "Auth.js" not in form.stack
    # Storybook은 고를 때만 넣는다 (2026-12-22 대표 결정)
    assert "Storybook" not in form.stack


def test_Storybook은_컴포넌트_문서_칸에서_고를_때만_넣는다():
    picked = ProjectForm.parse({"project_type": "frontend", "frontend": "React", "component_docs": "Storybook"})
    assert "Storybook" in picked.stack
    none = ProjectForm.parse({"project_type": "frontend", "frontend": "React", "component_docs": "넣지 않음"})
    assert "Storybook" not in none.stack and "넣지 않음" not in none.stack
    # 화면이 없는 백엔드는 이 칸을 버린다
    back = ProjectForm.parse({"project_type": "backend", "backend_framework": "NestJS", "component_docs": "Storybook"})
    assert "Storybook" not in back.stack and "component_docs" not in back.choices


def test_Vue는_컴포넌트_문서로_Histoire를_고를_수_있다():
    vue = ProjectForm.parse({"project_type": "frontend", "frontend": "Vue", "component_docs": "Histoire"})
    assert "Histoire" in vue.stack
    # Histoire는 Vue 전용이라 React에서는 버린다
    react = ProjectForm.parse({"project_type": "frontend", "frontend": "React", "component_docs": "Histoire"})
    assert "Histoire" not in react.stack and "component_docs" not in react.choices


def test_JS_풀스택은_Auth_js_Spring_Boot는_Spring_Security():
    assert "Auth.js" in auto_tools({"frontend": "React", "backend_framework": "NestJS"}, "fullstack")
    spring = auto_tools({"frontend": "React", "backend_framework": "Spring Boot"}, "fullstack")
    assert "Auth.js" not in spring and {"Spring Security", "JUnit 5", "Spring Web"} <= set(spring)


def test_백엔드는_화면이_없다():
    java = ProjectForm.parse({"project_type": "backend", "backend_framework": "Spring Boot", "orm": "MyBatis", "target": "pc"})
    assert java.target == "responsive"


def test_저장한_양식을_다시_읽어도_고른_값이_남는다():
    import dataclasses
    form = ProjectForm.parse({"project_type": "monorepo", "monorepo_tool": "Turborepo", "frontend": "React"})
    again = ProjectForm.parse(dataclasses.asdict(form))
    assert again.choices == form.choices and again.project_type == "monorepo"


def test_AGENTS_md에_유형과_화면_대상을_적는다():
    form = ProjectForm.parse({"project_type": "backend", "backend_framework": "NestJS", "db": "PostgreSQL", "orm": "Prisma"})
    text = render_agents_md("o/r", form)
    assert "백엔드 개발자" in text and "프로젝트 유형**: 백엔드" in text and "화면 대상**: 화면 없음" in text


# --- 유형별 뼈대 ---
def test_유형별_공식_생성_도구를_쓴다():
    nest = scaffold.generator_command(ProjectForm.parse({"project_type": "backend", "backend_framework": "NestJS", "package_manager": "pnpm"}), "app")
    assert nest[:4] == ["npx", "--yes", "@nestjs/cli@latest", "new"] and "pnpm" in nest
    turbo = scaffold.generator_command(ProjectForm.parse({"project_type": "monorepo", "monorepo_tool": "Turborepo"}), "app")
    assert "create-turbo@latest" in turbo
    nx = scaffold.generator_command(ProjectForm.parse({"project_type": "monorepo", "monorepo_tool": "Nx"}), "app")
    assert "create-nx-workspace@latest" in nx
    vue = scaffold.generator_command(ProjectForm.parse({"project_type": "fullstack", "frontend": "Vue", "backend_framework": "NestJS"}), "app")
    assert "vite@latest" in vue and "vue-ts" in vue
    assert "bun install --frozen-lockfile" in scaffold.ci_workflow("bun")


@pytest.mark.parametrize("pm,run", [("npm", "npm run --if-present"), ("pnpm", "pnpm run --if-present"),
                                    ("yarn", "npm run --if-present"), ("bun", "npm run --if-present")])
def test_새_저장소_CI는_뼈대에_없던_스크립트도_있으면_돌린다(pm, run):
    """뼈대 때 build만 있던 저장소(vue-ts)도 나중에 더한 lint·typecheck·test를 CI가 돌린다"""
    ci = scaffold.ci_workflow(pm)
    for script in ("lint", "typecheck", "test", "build"):
        assert f"run: {run} {script}\n" in ci


def test_새_저장소_CI는_매_PR마다_E2E를_돌리고_main_병합_커밋은_취소하지_않는다():
    ci = scaffold.ci_workflow("npm")
    # test:e2e가 있을 때만 브라우저를 깔고 돌린다
    assert "scripts?.['test:e2e']" in ci and "npx playwright install --with-deps chromium" in ci and "npm run --if-present test:e2e" in ci
    assert "cancel-in-progress: ${{ github.event_name == 'pull_request' }}" in ci
    # 문서만 바뀐 PR도 필수 검사가 돌아 병합이 막히지 않게 paths-ignore를 두지 않는다
    assert "paths-ignore" not in ci


# --- 화면 대상 ---
def test_화면_대상별로_찍고_점수_화면을_고른다():
    assert design_ref.target_views("pc") == ["desktop"] and design_ref.target_views("mobile") == ["mobile"]
    assert "VIEWS=desktop " in design_ref.reference_script("https://x", "pc")
    assert "VIEWS=mobile " in design_ref.app_script("npm", "mobile")
    ref, target = design_ref.reference_of(json.dumps({"target": "mobile", "desktop": {"a": 1}, "mobile": {"b": 2}}))
    assert ref == {"b": 2} and target == "mobile"
    assert design_ref.reference_of("깨진 글") == (None, "responsive")


def test_고른_스택_뒤에_직접_적은_기타_스택을_붙인다():
    form = ProjectForm.parse({"project_type": "frontend", "frontend": "React", "stack": ["Three.js", "React"]})
    assert form.stack[0] == "React" and form.stack.count("React") == 1 and form.stack[-1] == "Three.js"


@pytest.mark.parametrize("pm,install,run", [("pnpm", "pnpm install --frozen-lockfile", "pnpm run --if-present"),
                                            ("npm", "npm ci", "npm run --if-present")])
def test_새_저장소_CI는_server_폴더에_package_json이_생기면_그_폴더도_검사한다(pm, install, run):
    """풀스택 NestJS는 2단계 작업이 server/에 만든다: 맨 위만 돌면 서버 코드가 CI 검사 없이 병합된다"""
    ci = scaffold.ci_workflow(pm)
    block = ci[ci.index("if [ -f server/package.json ]"):]
    assert "cd server" in block and install in block
    for script in ("lint", "typecheck", "test", "build"):
        assert f"{run} {script}" in block
    # E2E보다 앞에서 돈다
    assert ci.index("if [ -f server/package.json ]") < ci.index("E2E 테스트")
