"""개발자 preset, 레파지토리 양식(유형·화면 대상·호환 도구), 유형별 뼈대 명령, 화면 대상별 캡처"""
import json
from unittest.mock import Mock

import pytest

import design_ref
import scaffold
import settings
from project_setup import ProjectForm, auto_tools, render_agents_md


def test_preset_목록은_LM_Studio_폴더에서_바로_읽는다(monkeypatch, tmp_path):
    (tmp_path / "Qwen4 35B A3B.preset.json").write_text(json.dumps({"name": "Qwen4 35B A3B"}), encoding="utf-8")
    (tmp_path / "새 preset.preset.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("LMSTUDIO_PRESETS_DIR", str(tmp_path))
    assert settings.presets() == ["Qwen4 35B A3B", "새 preset"]


def test_LM_Studio에_없는_preset은_요청에_싣지_않는다(monkeypatch, tmp_path):
    """없는 preset을 실으면 LM Studio가 모든 요청을 거절한다(Cannot find preset) → 다른 맥에 옮기면 아무 작업도 돌지 않았다"""
    monkeypatch.setenv("LMSTUDIO_PRESETS_DIR", str(tmp_path / "presets"))
    monkeypatch.delenv("LLM_REQUIRED_PRESET", raising=False)
    assert settings.request_preset("developer") == ""
    (tmp_path / "presets").mkdir()
    (tmp_path / "presets" / "q.preset.json").write_text(json.dumps({"name": settings.DEFAULT_PRESET}), encoding="utf-8")
    assert settings.request_preset("developer") == settings.DEFAULT_PRESET


def test_에이전트와_OpenCode는_있는_preset만_싣는다(monkeypatch, tmp_path):
    import agent_runner
    from agents.kickoff_agent import KickoffAgent
    monkeypatch.setenv("LMSTUDIO_PRESETS_DIR", str(tmp_path / "없음"))
    assert KickoffAgent(Mock(), Mock()).preset == ""
    cfg = agent_runner.opencode_config("qwen", "developer")
    assert "extraBody" not in cfg["providers"]["lmstudio"].get("settings", {})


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
