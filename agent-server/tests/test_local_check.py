"""푸시 전 검사: CI와 같은 순서로 Docker 안에서 돌리고, 실패하면 모델이 고친 뒤 다시 검사하는지"""
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest

import local_check


def _pkg(tmp_path: Path, scripts: dict, lockfile: str = "pnpm-lock.yaml") -> Path:
    (tmp_path / "package.json").write_text(json.dumps({"scripts": scripts}))
    (tmp_path / lockfile).write_text("x")
    return tmp_path


def test_script_runs_install_then_only_existing_scripts_in_ci_order(tmp_path):
    repo = _pkg(tmp_path, {"build": "next build", "lint": "eslint .", "dev": "next dev"})
    script = local_check.check_script(repo)
    assert "pnpm install --frozen-lockfile" in script
    assert script.index("pnpm lint") < script.index("pnpm build")
    assert "typecheck" not in script and "pnpm dev" not in script


def test_source_is_mounted_read_only_into_named_container(tmp_path):
    repo = _pkg(tmp_path, {"test": "vitest run"}, "package-lock.json")
    cmd = local_check.docker_command(repo, "pixelcorp-check-x")
    mount = cmd[cmd.index("--mount") + 1]
    assert mount.endswith(",dst=/src,readonly") and "npm ci" in cmd[-1]
    # 시간이 초과되면 이 이름으로 컨테이너를 지운다
    assert cmd[cmd.index("--name") + 1] == "pixelcorp-check-x"


def test_staged_source_excludes_git_and_secrets(tmp_path):
    """컨테이너에는 .git(토큰이 든 origin 주소)과 .env를 뺀 사본만 넘긴다. 커밋 전 새 파일과 .env.example은 넘긴다"""
    import subprocess
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "remote", "add", "origin", "https://x-access-token:ghp_FAKE@github.com/o/r.git"], cwd=repo, check=True)
    for name, text in {"package.json": "{}", ".env": "TOKEN=1", "apps/.env.local": "x", ".env.example": "TOKEN=", "src/new.ts": "x"}.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    staged = local_check.stage_source(repo)
    try:
        files = sorted(str(p.relative_to(staged)) for p in staged.rglob("*") if p.is_file())
        assert files == [".env.example", "package.json", "src/new.ts"]
        assert not any("ghp_FAKE" in p.read_text() for p in staged.rglob("*") if p.is_file())
    finally:
        import shutil
        shutil.rmtree(staged)


def test_broken_package_json_is_a_check_failure(tmp_path, monkeypatch):
    """깨진 package.json은 예외가 아니라 검사 실패로 돌려줘 모델이 고치게 한다"""
    import subprocess
    monkeypatch.setenv("LOCAL_CHECK", "1")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "package.json").write_text("{")
    with patch("local_check.shutil.which", return_value="/usr/bin/docker"):
        ok, report = local_check.run(tmp_path)
    assert not ok and "package.json" in report


def test_skips_when_disabled(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_CHECK", "0")
    assert local_check.run(_pkg(tmp_path, {"lint": "x"})) == (True, "")


def test_docker_daemon_problem_is_not_a_code_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_CHECK", "1")
    failed = Mock(returncode=125, stdout="", stderr="Cannot connect to the Docker daemon at unix:///var/run/docker.sock")
    repo = _pkg(tmp_path, {"lint": "x"})
    with patch("local_check.shutil.which", return_value="/usr/bin/docker"), \
         patch("local_check.stage_source", return_value=repo), patch("local_check.shutil.rmtree"), \
         patch("local_check.subprocess.run", return_value=failed):
        assert local_check.run(repo) == (True, "")


@pytest.mark.asyncio
async def test_failed_check_is_fixed_by_model_then_pushed(tmp_path):
    """검사가 실패하면 출력을 모델에게 보여 주고, 고친 뒤 다시 검사해 통과하면 푸시한다"""
    from agents.development import DevelopmentAgent
    agent = DevelopmentAgent(Mock(), Mock())
    agent.workspace = Mock()
    agent._ask = AsyncMock(return_value="===FILE: package.json===\n{}\n===END_FILE===")
    checks = iter([(False, "Error: Cannot find module scripts/noop.mjs"), (True, "")])
    with patch.object(agent, "_prepare_branch", return_value=tmp_path), \
         patch("agents.development.local_check.enabled", return_value=True), \
         patch("agents.development.local_check.run", side_effect=lambda _p: next(checks)), \
         patch("agents.development.refresh_lockfile", return_value=None):
        changed = await agent._publish("o", "r", "", "b", [{"path": "a.ts", "content": "x"}], "feat: x", False, "역할")
    assert changed == ["a.ts", "package.json"]
    assert "noop.mjs" in agent._ask.await_args.args[0][1]["content"]
    agent.workspace.push_branch.assert_called_once()


def test_ignored_builds_parses_names_without_versions():
    report = "Error: ERR_PNPM_IGNORED_BUILDS\n  ╰─▶ Ignored build scripts: @swc/core@1.16.30, esbuild@0.11.23, esbuild@0.14.54, evil-pkg@1.0.0\n"
    assert local_check.ignored_builds(report) == ["@swc/core", "esbuild", "evil-pkg"]


def test_allow_builds_replaces_obsolete_keys_and_only_trusts_known_tools(tmp_path):
    """옛 onlyBuiltDependencies는 지우고, 알려진 빌드 도구만 true, 모르는 패키지는 false(스크립트를 돌리지 않음)"""
    (tmp_path / "pnpm-workspace.yaml").write_text("# 설명\nonlyBuiltDependencies:\n  - '@swc/core'\n  - esbuild\npackages:\n  - '.'\n")
    assert local_check.allow_builds(tmp_path, ["@swc/core", "esbuild", "evil-pkg"]) is True
    text = (tmp_path / "pnpm-workspace.yaml").read_text()
    assert "onlyBuiltDependencies" not in text and "packages:\n  - '.'" in text
    assert "'@swc/core': true" in text and "'esbuild': true" in text and "'evil-pkg': false" in text
    # 다시 해도 바뀌는 것이 없다
    assert local_check.allow_builds(tmp_path, ["esbuild"]) is False


@pytest.mark.asyncio
async def test_mechanical_fix_does_not_use_model_rounds(tmp_path):
    """서버가 기계적으로 고칠 수 있는 실패(allowBuilds)는 모델을 부르지 않고 고쳐 다시 검사한다"""
    from agents.development import DevelopmentAgent
    import subprocess
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    agent = DevelopmentAgent(Mock(), Mock())
    agent.workspace = Mock()
    agent._ask = AsyncMock()
    checks = iter([(False, "ERR_PNPM_IGNORED_BUILDS\nIgnored build scripts: esbuild@0.1.0"), (True, "")])
    with patch.object(agent, "_prepare_branch", return_value=tmp_path), \
         patch("agents.development.local_check.enabled", return_value=True), \
         patch("agents.development.local_check.run", side_effect=lambda _p: next(checks)), \
         patch("agents.development.refresh_lockfile", return_value=None):
        changed = await agent._publish("o", "r", "", "b", [{"path": "a.ts", "content": "x"}], "feat: x", False, "역할")
    agent._ask.assert_not_awaited()
    assert "pnpm-workspace.yaml" in changed and "'esbuild': true" in (tmp_path / "pnpm-workspace.yaml").read_text()



def test_ci_scripts_follow_repository_workflow_order_without_e2e(tmp_path):
    """모델이 CI에 더한 단계(format:check 등)도 같은 순서로 돌린다. e2e는 뺀다"""
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "ci.yml").write_text(
        "jobs:\n  verify:\n    steps:\n"
        "      - run: pnpm install --frozen-lockfile\n"
        "      - name: 린트\n        run: pnpm lint\n"
        "      - run: |\n          pnpm format:check\n          pnpm run typecheck\n"
        "      - run: pnpm test:e2e\n      - run: pnpm build\n"
    )
    scripts = {"lint": "", "format:check": "", "typecheck": "", "test:e2e": "", "build": "", "dev": ""}
    assert local_check.ci_scripts(tmp_path, scripts) == ["lint", "format:check", "typecheck", "build"]


def test_ci_scripts_read_if_present_and_bun_runs(tmp_path):
    """새 저장소 CI는 `npm run --if-present lint` 꼴로 부른다. 플래그를 건너뛰고 스크립트 이름을 읽는다"""
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "ci.yml").write_text("      - run: npm run --if-present format:check\n      - run: pnpm run --if-present build\n"
                               "      - run: bun run lint\n")
    scripts = {"lint": "", "format:check": "", "build": ""}
    assert local_check.ci_scripts(tmp_path, scripts) == ["format:check", "build", "lint"]


def test_bun_저장소는_bun이_든_실행_이미지에서_검사하고_서식을_정리한다(tmp_path, monkeypatch):
    """검사 이미지(node:22)에는 bun이 없어 bun 저장소는 실행 이미지에서 돈다. 서식 정리도 KeyError 없이 bunx를 쓴다"""
    repo = _pkg(tmp_path, {"build": "vite build"}, "bun.lock")
    assert local_check.image_for(repo) == local_check.JAVA_IMAGE
    assert "bun install --frozen-lockfile" in local_check.check_script(repo)
    (repo / "package.json").write_text(json.dumps({"scripts": {}, "devDependencies": {"prettier": "3"}}))
    monkeypatch.setattr(local_check, "stage_source", lambda p: p)
    runs = []
    monkeypatch.setattr(local_check.subprocess, "run", lambda cmd, **k: runs.append(cmd) or Mock(returncode=1, stdout="", stderr=""))
    monkeypatch.setattr(local_check.shutil, "rmtree", lambda *a, **k: None)
    assert local_check.run_format(repo) == []
    docker = next(c for c in runs if c[0] == "docker")
    assert local_check.JAVA_IMAGE in docker and "bunx prettier --write ." in docker[-1]


def test_ci_scripts_fall_back_to_default_without_workflow(tmp_path):
    assert local_check.ci_scripts(tmp_path, {"build": "", "lint": "", "dev": ""}) == ["lint", "build"]


def test_failed_step_is_last_header():
    assert local_check.failed_step("### 의존성 설치\nok\n### lint\nok\n### format:check\n[warn] a.ts") == "format:check"


def test_format_failure_is_fixed_by_formatter(tmp_path):
    with patch("local_check.run_format", return_value=["src/a.ts", "src/b.ts"]) as fmt:
        assert local_check.fix_known_failure(tmp_path, "### format:check\n[warn] src/a.ts") == "서식을 정리했습니다(2개 파일)"
    fmt.assert_called_once()


@pytest.mark.asyncio
async def test_화면_작업은_PR_전에_레퍼런스와_비교해_미달이면_그_자리에서_고친다(tmp_path):
    """디자인 QA 전에 개발자가 레퍼런스대로 만든다 (2026-12-19 대표 결정, wavve-copy-3 #12)"""
    import json
    import design_ref
    from agents.development import DevelopmentAgent
    ref = {"background": "rgb(27, 27, 27)", "font": "Pretendard", "header_height": 74, "content_left": 100,
           "nav_count": 7, "nav_labels": ["예능"], "nav_icons": 2}
    (tmp_path / "docs" / "design").mkdir(parents=True)
    (tmp_path / "docs" / "design" / "reference.json").write_text(json.dumps({"desktop": ref}), encoding="utf-8")
    bad = {**ref, "content_left": 20, "nav_count": 2, "nav_icons": 0}
    agent = DevelopmentAgent(Mock(), Mock())
    agent._run_agent = AsyncMock(return_value=["src/app/page.tsx"])
    agent._check_and_fix = AsyncMock(side_effect=lambda path, changed, *a, **k: changed)
    with patch("design_ref.capture_app", side_effect=[bad, dict(ref)]):
        changed, verdict = await agent._design_self_check(tmp_path, ["a.tsx"], "목록 화면", "할 일", "", None)
    assert verdict[0] >= design_ref.PASS_SCORE
    retry = agent._run_agent.await_args.args[1]
    # 처음 작업 지시 전체가 아니라 차이 목록만 주는 짧은 지시로 고친다
    assert not retry.startswith("할 일") and "본문 시작 위치" in retry
    assert set(changed) == {"a.tsx", "src/app/page.tsx"}


def test_풀스택_server_폴더에_package_json이_있으면_그_폴더도_검사한다(tmp_path):
    """NestJS 서버(server/)는 맨 위 package.json 검사로는 돌지 않아 서버 코드가 검사 없이 푸시됐다"""
    repo = _pkg(tmp_path, {"lint": "eslint ."})
    (repo / "server").mkdir()
    (repo / "server" / "package.json").write_text(json.dumps({"scripts": {"build": "nest build"}}))
    script = local_check.check_script(repo)
    # 잠금 파일이 없으면(워크스페이스) 맨 위 패키지 매니저로, 스크립트는 있는 것만 돈다
    assert "(cd /app/server && pnpm install --frozen-lockfile)" in script
    for name in ("lint", "typecheck", "test", "build"):
        assert f"(cd /app/server && pnpm run --if-present {name})" in script
    assert script.index("pnpm lint") < script.index("/app/server")


def test_server_폴더의_잠금_파일로_패키지_매니저를_정하고_없으면_검사하지_않는다(tmp_path):
    repo = _pkg(tmp_path, {"lint": "eslint ."})
    assert "/app/server" not in local_check.check_script(repo)
    (repo / "server").mkdir()
    (repo / "server" / "package.json").write_text(json.dumps({"scripts": {}}))
    (repo / "server" / "package-lock.json").write_text("{}")
    script = local_check.check_script(repo)
    assert "(cd /app/server && npm ci)" in script and "(cd /app/server && npm run --if-present test)" in script
