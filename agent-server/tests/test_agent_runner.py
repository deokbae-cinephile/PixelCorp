import pytest
"""에이전트 실행기: OpenCode를 컨테이너에서 돌리고, 사본의 변경(수정·새 파일·삭제·이름 바꿈)을 작업 폴더에 반영하는지"""
import subprocess
from pathlib import Path
from unittest.mock import Mock, patch

import agent_runner


def _git(cwd: Path, *args: str):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _repo(path: Path, files: dict) -> Path:
    path.mkdir()
    _git(path, "init", "-q")
    _git(path, "config", "user.email", "t@t")
    _git(path, "config", "user.name", "t")
    for name, text in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text)
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "base")
    return path


def test_apply_back_copies_changes_and_deletions_but_not_ignored(tmp_path):
    """바뀐·새 파일은 복사하고, 지운 파일은 지우고, 이름 바꾼 파일은 옮긴다. node_modules 같은 무시 파일은 가져오지 않는다"""
    files = {".gitignore": "node_modules/\n", "a.ts": "old", "gone.ts": "x", "old-name.ts": "same"}
    repo = _repo(tmp_path / "repo", files)
    staged = _repo(tmp_path / "staged", files)
    (staged / "a.ts").write_text("new")
    (staged / "src").mkdir()
    (staged / "src" / "new.ts").write_text("added")
    (staged / "gone.ts").unlink()
    (staged / "node_modules").mkdir()
    (staged / "node_modules" / "x.js").write_text("dep")
    _git(staged, "mv", "old-name.ts", "renamed.ts")

    changed = agent_runner.apply_back(staged, repo)

    assert (repo / "a.ts").read_text() == "new" and (repo / "src" / "new.ts").read_text() == "added"
    assert not (repo / "gone.ts").exists() and not (repo / "old-name.ts").exists() and (repo / "renamed.ts").exists()
    assert not (repo / "node_modules").exists()
    assert set(changed) == {"a.ts", "src/new.ts", "gone.ts", "old-name.ts", "renamed.ts"}


def test_config_allows_tools_but_denies_commit_and_push():
    cfg = agent_runner.opencode_config("qwen4-35b-a3b-mlx")
    assert cfg["model"] == "lmstudio/qwen4-35b-a3b-mlx"
    rules = {(r["action"], r["resource"]): r["effect"] for r in cfg["permissions"]}
    assert rules[("shell", "*")] == "allow" and rules[("edit", "*")] == "allow"
    assert rules[("shell", "git commit *")] == "deny" and rules[("shell", "git push *")] == "deny"


def test_script_makes_base_commit_installs_then_runs_opencode():
    script = agent_runner.run_script("pnpm")
    assert script.index("git commit -qm base") < script.index("pnpm install --frozen-lockfile") < script.index("opencode run")


def test_disabled_without_docker(monkeypatch):
    monkeypatch.setenv("AGENT_RUNNER", "1")
    with patch("agent_runner.shutil.which", return_value=None):
        assert agent_runner.enabled() is False


def test_designer_gets_browser_tool_without_code_mode():
    """브라우저 역할(디자인 기준 작성)에만 브라우저 도구를 주고, 코드 모드는 끈다 (도구를 직접 부르게)"""
    assert "mcp" not in agent_runner.opencode_config("qwen", "developer")
    server = agent_runner.opencode_config("google/gemma-4-26b-a4b", "design-doc")["mcp"]["servers"]["playwright"]
    assert server["codemode"] is False and server["command"][0] == "playwright-mcp" and "--headless" in server["command"]


def test_final_answer_takes_last_reply_without_thoughts():
    log = "\n".join([
        "> build · gemma", "→ Read /task/shots/a.png",
        "> build · gemma", "<thought>", "속으로 생각", "</thought>", "", "# 디자인 문서", "- 색: 검정",
    ])
    assert agent_runner.final_answer(log) == "# 디자인 문서\n- 색: 검정"


def test_final_answer_is_empty_when_last_step_was_a_tool_call():
    assert agent_runner.final_answer("> build · gemma\n$ ls /task\nout.log") == ""
    assert agent_runner.final_answer("설치 로그만 있음") == ""


def test_run_retries_once_when_model_failed_to_load(monkeypatch):
    monkeypatch.setattr(agent_runner, "LOAD_RETRY_SECONDS", 0)
    failed = agent_runner.RunResult(False, "Error: Failed to load model \"g\"")
    done = agent_runner.RunResult(True, "끝", ["a.ts"])
    with patch.object(agent_runner, "_run_once", side_effect=[failed, done]) as once:
        assert agent_runner.run(Path("."), "작업", "m") is done
    assert once.call_count == 2
    # 다른 실패는 다시 하지 않는다
    with patch.object(agent_runner, "_run_once", return_value=agent_runner.RunResult(False, "검사 실패")) as once:
        agent_runner.run(Path("."), "작업", "m")
    assert once.call_count == 1


def test_designer_script_nudges_once_when_no_result():
    script = agent_runner.run_script("pnpm", "design-doc")
    assert "opencode run --continue" in script and "/task/result.md" in script
    # 개발자는 결과 재촉이 없고, 서버의 바로잡는 지시가 있을 때만 이어 간다
    assert "/task/result.md" not in agent_runner.run_script("pnpm")


def test_script_links_task_dir_for_relative_paths_and_hides_it_from_git():
    script = agent_runner.run_script("pnpm", "design-doc")
    assert "ln -sfn /task /app/task" in script and ".git/info/exclude" in script


def test_cleanup_removes_only_old_leftovers(tmp_path):
    import os, time
    old, new = tmp_path / ".agent-cfg-old", tmp_path / ".check-repo-new"
    old.mkdir(), new.mkdir()
    past = time.time() - agent_runner.TIMEOUT_SECONDS - 3600
    os.utime(old, (past, past))
    agent_runner._cleanup_stale(tmp_path)
    assert not old.exists() and new.exists()


def test_screen_and_designer_roles_get_browser_without_starting_app():
    """화면 작업(screen)·디자인 기준(design-doc)은 브라우저 도구를 받고, 개발 서버는 띄우지 않는다 (검수 단계 없음, v2.0.0)"""
    for role in ("screen", "design-doc"):
        assert "playwright" in agent_runner.opencode_config("q", role)["mcp"]["servers"]
        assert "nohup" not in agent_runner.run_script("pnpm", role)
    assert "mcp" not in agent_runner.opencode_config("q", "developer")
    # 결과를 다시 요구하는 재촉은 디자인 기준 작성에만 쓴다
    assert "--continue \"아직 결과가 없습니다" in agent_runner.run_script("pnpm", "design-doc")
    assert "아직 결과가 없습니다" not in agent_runner.run_script("pnpm", "screen")


def test_every_role_uses_the_same_context_limit():
    """모델은 qwen 하나(LM Studio 문맥 131072)라 역할마다 문맥 한도가 같다"""
    limits = {role: agent_runner.opencode_config("q", role)["providers"]["lmstudio"]["models"]["q"]["limit"]["context"]
              for role in ("developer", "screen", "design-doc")}
    assert len(set(limits.values())) == 1 and limits["developer"] == agent_runner.CONTEXT_TOKENS


def test_final_answer_strips_thought_tag_broken_by_newline():
    log = "> build · g\n<thought\n>\n생각\n</thought>\n# 결과"
    assert agent_runner.final_answer(log) == "# 결과"


def test_timeout_keeps_changes_made_so_far(tmp_path, monkeypatch):
    """시간이 다 돼도 그때까지 바꾼 파일은 가져온다"""
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(agent_runner.local_check, "stage_source", lambda p: tmp_path / "staged")
    (tmp_path / "staged").mkdir()
    monkeypatch.setattr(agent_runner.local_check, "package_manager", lambda p: "pnpm")
    monkeypatch.setattr(agent_runner, "RUN_LOGS", tmp_path / "logs")
    monkeypatch.setattr(agent_runner, "apply_back", lambda staged, repo_path: ["src/a.ts"])

    monkeypatch.setattr(agent_runner, "_watch", lambda cmd, cfg, role, time_limit=None, key="": "timeout")
    monkeypatch.setattr(agent_runner.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0))
    result = agent_runner._run_once(repo, "작업", "m", "developer")
    assert result.changed == ["src/a.ts"] and not result.ok and "끝내지 못했습니다" in result.summary


def test_script_continues_same_conversation_when_server_steers():
    script = agent_runner.run_script("pnpm")
    assert "/task/steer" in script and 'opencode run --continue "$(cat /task/steer.now)"' in script


@pytest.mark.parametrize("lines, idle, elapsed, expected", [
    (["$ cat node_modules/a/x.js", "$ sed -n 1,9p node_modules/a/y.js", "$ grep x node_modules/b"], 0, 60, "dig"),
    (["$ pnpm exec prettier --check a.md"] * 4, 0, 60, "format"),
    (["✗ pnpm test failed"] * 3, 0, 60, "repeat"),
    (["→ Read a.ts"], 600, 700, "no_write"),
    (["← Write a.ts"], 0, 1900, "time"),
    (["→ Read a.ts", "← Write a.ts"], 30, 120, ""),
    # 재테스트 #9: webfetch가 꺼져 셸 curl로 문서·GitHub 이슈 검색을 30번 조회했다
    (["$ curl -s https://mswjs.io/docs", "$ curl -s https://api.github.com/search/issues?q=msw", "$ wget -qO- https://x"], 0, 60, "web"),
])
def test_detect_stray(lines, idle, elapsed, expected):
    assert agent_runner.detect_stray(lines, idle, elapsed, {}) == expected


def test_같은_이유는_일정_시간이_지나야_다시_보낸다():
    assert agent_runner.detect_stray(["→ Read a"], 600, 700, {"no_write": 650}) == ""
    assert agent_runner.detect_stray(["→ Read a"], 600, 700 + agent_runner.STEER_REPEAT_SECONDS, {"no_write": 700}) == "no_write"


def test_마무리_지시는_횟수_한도와_상관없이_한_번_보낸다():
    """재테스트 #9: 초반 6분에 바로잡기 2번을 다 써서 이후 감시가 꺼지고 마무리 지시가 한 번도 안 나갔다"""
    full = agent_runner.MAX_STEERS
    assert agent_runner.detect_stray(["→ Read a"], 600, 1900, {}, steers=full) == "time"
    assert agent_runner.detect_stray(["→ Read a"], 600, 1900, {"time": 1850}, steers=full) == ""
    assert agent_runner.detect_stray(["→ Read a"], 600, 1900, {"time": 1850}, steers=full - 1) == "no_write"


def test_컨테이너가_pnpm_저장소를_복사로_쓰고_corepack_내려받기를_캐시한다(tmp_path, monkeypatch):
    """재테스트 #9: 하드링크가 안 돼 pnpm 저장소를 안 쓰고(reused 0, downloaded 345) corepack이 실행마다 pnpm을 받았다"""
    import local_check
    seen = {}
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "staged").mkdir()
    monkeypatch.setattr(agent_runner.local_check, "stage_source", lambda p: tmp_path / "staged")
    monkeypatch.setattr(agent_runner.local_check, "package_manager", lambda p: "pnpm")
    monkeypatch.setattr(agent_runner, "RUN_LOGS", tmp_path / "logs")
    monkeypatch.setattr(agent_runner, "apply_back", lambda staged, repo_path: [])
    monkeypatch.setattr(agent_runner, "_watch", lambda cmd, cfg, role, time_limit=None, key="": seen.setdefault("cmd", cmd) and "done")
    agent_runner._run_once(repo, "작업", "m", "developer")
    for cmd in (seen["cmd"], local_check.docker_command(tmp_path, "c")):
        joined = " ".join(cmd)
        assert "npm_config_package_import_method=copy" in joined and "npm_config_store_dir=" in joined
        assert "/root/.cache/node/corepack" in joined


def test_config_sends_required_preset_in_every_request(monkeypatch, tmp_path):
    """OpenCode 요청에도 preset을 싣는다(LM Studio가 모델 기본 preset을 API에 적용하지 않음)"""
    import json
    # LM Studio에 그 preset이 있어야 싣는다
    (tmp_path / "q.preset.json").write_text(json.dumps({"name": "Qwen4 35B A3B"}), encoding="utf-8")
    monkeypatch.setenv("LMSTUDIO_PRESETS_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_REQUIRED_PRESET", "Qwen4 35B A3B")
    settings = agent_runner.opencode_config("q")["providers"]["lmstudio"]["settings"]
    assert settings["extraBody"] == {"preset": "Qwen4 35B A3B"}
    # v4.0.0: 정하지 않아도 기본 preset을 싣고, 설정 창에서 고른 역할 preset이 먼저다
    monkeypatch.setenv("LLM_REQUIRED_PRESET", "")
    monkeypatch.setenv("SETTINGS_FILE", "/nonexistent/settings.json")
    assert agent_runner.opencode_config("q")["providers"]["lmstudio"]["settings"]["extraBody"] == {"preset": "Qwen4 35B A3B"}


def test_역할_설정의_preset을_요청에_싣는다(monkeypatch, tmp_path):
    import json
    path = tmp_path / "settings.json"
    # 에이전트는 개발자 하나라 디자인 기준 작성도 개발자 preset을 싣는다 (옛 designer 설정은 쓰지 않는다)
    path.write_text(json.dumps({"developer": {"preset": "빠른 개발"}, "designer": {"preset": "디자인"}}), encoding="utf-8")
    monkeypatch.setenv("SETTINGS_FILE", str(path))
    # 두 preset이 LM Studio에 있어야 싣는다 (없는 preset은 요청이 거절돼 싣지 않는다)
    presets = tmp_path / "presets"
    presets.mkdir()
    for name in ("빠른 개발", "디자인"):
        (presets / f"{name}.preset.json").write_text(json.dumps({"name": name}), encoding="utf-8")
    monkeypatch.setenv("LMSTUDIO_PRESETS_DIR", str(presets))
    assert agent_runner.opencode_config("q", "screen")["providers"]["lmstudio"]["settings"]["extraBody"] == {"preset": "빠른 개발"}
    assert agent_runner.opencode_config("q", "design-doc")["providers"]["lmstudio"]["settings"]["extraBody"] == {"preset": "빠른 개발"}


def test_problems_reports_docker_down_and_missing_images(monkeypatch):
    """시작 전 점검: Docker 연결과 실행 이미지 두 개를 확인한다 (일부러 끈 AGENT_RUNNER=0이면 점검하지 않는다)"""
    monkeypatch.setenv("AGENT_RUNNER", "1")
    down = Mock(returncode=1)
    with patch("agent_runner.shutil.which", return_value="/bin/docker"), patch("agent_runner.subprocess.run", return_value=down):
        assert any("Docker" in p for p in agent_runner.problems())
    def only_agent(cmd, **k):
        return Mock(returncode=0 if cmd[1] == "info" or cmd[-1] == agent_runner.IMAGE else 1)
    with patch("agent_runner.shutil.which", return_value="/bin/docker"), patch("agent_runner.subprocess.run", side_effect=only_agent):
        assert agent_runner.problems() == [f"실행 이미지 `{agent_runner.DESIGNER_IMAGE}`가 없어요"]
    monkeypatch.setenv("AGENT_RUNNER", "0")
    assert agent_runner.problems() == []


def test_디자인_기준_작성은_의존성을_설치하지_않는다():
    """디자인 기준은 코드를 고치지 않아 설치가 필요 없다 (test-4: 설치에 패키지 344개를 받으며 시간을 썼다)"""
    import local_check
    assert local_check.INSTALL["pnpm"] not in agent_runner.run_script("pnpm", "design-doc")
    assert local_check.INSTALL["pnpm"] in agent_runner.run_script("pnpm", "developer")
    assert local_check.INSTALL["pnpm"] in agent_runner.run_script("pnpm", "screen")


def test_마무리_지시는_정해진_제한_시간의_4분의_3에서_보낸다():
    """QA 수정은 20분 제한이라 30분 기준 마무리 지시가 오기 전에 끝나 버린다 (wavve-copy #15: 40분 다 쓰고 바뀐 파일 0개)"""
    assert agent_runner.detect_stray(["← Write a.ts"], 0, 950, {}, wrap_up=900) == "time"
    assert agent_runner.detect_stray(["← Write a.ts"], 0, 850, {}, wrap_up=900) == ""


def test_실행에_제한_시간을_따로_줄_수_있다():
    done = agent_runner.RunResult(True, "끝", ["a.ts"])
    with patch.object(agent_runner, "_run_once", return_value=done) as once:
        agent_runner.run(Path("."), "작업", "m", time_limit=1200)
    assert once.call_args.kwargs.get("time_limit") == 1200


def test_문맥_한도의_50퍼센트에서_대화를_요약한다(monkeypatch):
    """OpenCode는 buffer(비워 둘 몫)만큼 남았을 때 요약한다: 50%에서 요약하려면 50%를 비워 둔다
    (2026-12-23 실측: 문맥이 6만 토큰을 넘으면 요청당 48초, 4만 이하는 13~22초)"""
    monkeypatch.delenv("AGENT_COMPACT_AT_PERCENT", raising=False)
    assert agent_runner.opencode_config("q")["compaction"] == {"auto": True, "buffer": "50%"}
    monkeypatch.setenv("AGENT_COMPACT_AT_PERCENT", "80")
    assert agent_runner.opencode_config("q")["compaction"]["buffer"] == "20%"
    # 잘못된 값은 기본 50%로
    monkeypatch.setenv("AGENT_COMPACT_AT_PERCENT", "120")
    assert agent_runner.opencode_config("q")["compaction"]["buffer"] == "50%"


def test_실행_전에_오래된_모델을_다시_올린다(monkeypatch):
    """LM Studio를 오래 켜 두면 느려져 개발 실행 전에 reload_if_stale을 부른다 (2026-12-23 실측 47 → 61토큰/초)"""
    seen = []
    monkeypatch.setattr(agent_runner, "reload_if_stale", lambda model: seen.append(model))
    with patch.object(agent_runner, "_run_once", return_value=agent_runner.RunResult(True, "끝", ["a.ts"])):
        agent_runner.run(Path("."), "작업", "qwen")
    assert seen == ["qwen"]


def _staged_run(tmp_path, monkeypatch, watch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "staged").mkdir()
    monkeypatch.setattr(agent_runner.local_check, "stage_source", lambda p: tmp_path / "staged")
    monkeypatch.setattr(agent_runner.local_check, "package_manager", lambda p: "pnpm")
    monkeypatch.setattr(agent_runner, "RUN_LOGS", tmp_path / "logs")
    applied = []
    monkeypatch.setattr(agent_runner, "apply_back", lambda staged, repo_path: applied.append(1) or ["src/a.ts"])
    monkeypatch.setattr(agent_runner, "_watch", watch)
    return repo, applied


def test_취소한_실행은_결과를_반영하지_않는다(tmp_path, monkeypatch):
    """대표가 카드를 종료로 옮기면 돌던 실행기를 멈추고 바꾼 파일을 작업 폴더로 가져오지 않는다"""
    repo, applied = _staged_run(tmp_path, monkeypatch, lambda cmd, cfg, role, time_limit=None, key="": "cancelled")
    result = agent_runner._run_once(repo, "작업", "m", "developer", key="o/r#1")
    assert not result.ok and result.changed == [] and applied == []


def test_감시_루프는_취소_표시를_보면_컨테이너를_멈춘다(tmp_path, monkeypatch):
    calls = []
    proc = Mock()
    proc.wait.side_effect = subprocess.TimeoutExpired("docker", 0)
    monkeypatch.setattr(agent_runner.subprocess, "Popen", lambda cmd, **kw: proc)
    monkeypatch.setattr(agent_runner.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0))
    monkeypatch.setattr(agent_runner, "WAIT_POLL_SECONDS", 0)
    agent_runner._RUNNING.add("o/r#1")
    try:
        assert agent_runner.cancel("o/r#1") is True
        cmd = ["docker", "run", "--rm", "--name", "pixelcorp-agent-x", "img"]
        assert agent_runner._watch(cmd, tmp_path, "developer", key="o/r#1") == "cancelled"
    finally:
        agent_runner._RUNNING.discard("o/r#1")
        agent_runner._CANCELLED.discard("o/r#1")
    assert ["docker", "stop", "pixelcorp-agent-x"] in calls


def test_돌지_않는_실행은_취소_표시를_남기지_않는다(monkeypatch):
    """끝난 실행의 취소 표시가 남으면 같은 이슈를 다시 개발로 옮겼을 때 바로 멈춘다"""
    assert agent_runner.cancel("o/r#9") is False
    with patch.object(agent_runner, "_run_once", return_value=agent_runner.RunResult(True, "끝", ["a.ts"])) as once:
        agent_runner.run(Path("."), "작업", "m", key="o/r#9")
    assert once.call_args.kwargs.get("key") == "o/r#9"
    assert "o/r#9" not in agent_runner._RUNNING and "o/r#9" not in agent_runner._CANCELLED