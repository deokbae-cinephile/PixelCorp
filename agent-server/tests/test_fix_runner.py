"""v2.0.0 점검에서 찾은 실행기·설정·스크립트 버그 (2026-12-23)"""
import base64
import http.server
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest

import agent_runner
import local_check
import policy
import settings
import workspace
from workspace import WorkspaceManager

ROOT = Path(__file__).resolve().parents[2]
SERVERS = ROOT / "scripts" / "start-servers.sh"
TOKEN = "FAKETOKEN1234567890"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]


def git(cwd: Path, *args: str) -> str:
    return subprocess.run([*GIT, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def make_repo(path: Path, files: dict) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    for name, text in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text)
    git(path, "add", "-A", "-f")
    git(path, "commit", "-q", "-m", "base")
    return path


# --- 1. 토큰 ---
def test_클론이_실패해도_명령과_오류와_로그에_토큰이_없다(tmp_path, monkeypatch):
    """클론 실패 문구가 공개 저장소의 이슈 코멘트와 로그에 토큰째 남았다"""
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    seen = []

    def fake(cmd, **kw):
        seen.append(" ".join(cmd))
        # 옛 git이 오류에 주소를 그대로 적는 경우까지 가린다
        return subprocess.CompletedProcess(cmd, 128, "", f"fatal: https://x-access-token:{TOKEN}@github.com/o/r.git")
    monkeypatch.setattr(workspace.subprocess, "run", fake)
    with pytest.raises(workspace.WorkspaceError) as error:
        WorkspaceManager(root=str(tmp_path / "w")).ensure_repo("o", "r", TOKEN)
    assert seen and TOKEN not in " ".join(seen) and TOKEN not in str(error.value)


def test_토큰은_github_com에만_보낸다():
    env = {**os.environ, **workspace.auth_env(TOKEN)}

    def header(url):
        return subprocess.run(["git", "config", "--get-urlmatch", "http.extraheader", url], env=env, capture_output=True, text=True).stdout
    encoded = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
    assert encoded in header("https://github.com/o/r.git")
    for url in ("https://example.com/o/r.git", "https://github.com.evil.io/o/r.git", "http://github.com/o/r.git"):
        assert encoded not in header(url)
    assert workspace.auth_env("") == {}


def test_다른_서버로_가는_git_요청에는_토큰이_실리지_않는다():
    got = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            got.append(self.headers.get("Authorization"))
            self.send_error(404)

        def log_message(self, *args):
            pass
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        subprocess.run(["git", "ls-remote", f"http://127.0.0.1:{server.server_port}/o/r.git"], capture_output=True,
                       env={**os.environ, **workspace.auth_env(TOKEN)})
    finally:
        server.shutdown()
    assert got and not any(got)


def test_이미_있던_git_설정_환경변수를_덮어쓰지_않는다(monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    env = workspace.auth_env(TOKEN)
    assert env["GIT_CONFIG_COUNT"] == "2" and "GIT_CONFIG_KEY_1" in env and "GIT_CONFIG_KEY_0" not in env


def test_로컬_저장소로_클론_가져오기_푸시가_되고_토큰이_남지_않는다(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    seed = make_repo(tmp_path / "seed", {"a.txt": "1"})
    git(seed, "push", "-q", str(remote), "main")
    # github.com 주소를 로컬 저장소로 돌려 실제 git으로 시험한다
    config = tmp_path / "gitconfig"
    config.write_text(f'[url "{remote}"]\n\tinsteadOf = https://github.com/o/r.git\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    manager = WorkspaceManager(root=str(tmp_path / "w"))
    path = manager.ensure_repo("o", "r", TOKEN)
    # 옛 버전이 남긴 토큰이 든 origin은 다음에 쓸 때 지운다
    git(path, "remote", "set-url", "origin", f"https://x-access-token:{TOKEN}@github.com/o/r.git")
    manager.ensure_repo("o", "r", TOKEN)
    manager.create_branch(path, "agent/x")
    (path / "a.txt").write_text("2")
    manager.commit_changes(path, "feat: 시험")
    manager.push_branch(path, "agent/x", TOKEN)
    manager.checkout_remote_branch(path, "agent/x")
    assert git(remote, "show", "agent/x:a.txt") == "2"
    assert git(path, "config", "remote.origin.url").strip() == "https://github.com/o/r.git"
    assert not any(TOKEN in f.read_text(errors="replace") for f in (path / ".git").rglob("*") if f.is_file())


def test_로그에_토큰을_남기지_않는다(tmp_path, monkeypatch, capsys):
    from logger import StructuredLogger
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    monkeypatch.setenv("LOG_FILE", str(tmp_path / "logs" / "s.log"))
    encoded = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
    StructuredLogger("t").warning(f"실패 {TOKEN}", error=f"https://u:{TOKEN}@github.com", detail={"header": f"AUTHORIZATION: basic {encoded}"})
    text = (tmp_path / "logs" / "s.log").read_text(encoding="utf-8")
    for out in (text, capsys.readouterr().out):
        assert TOKEN not in out and encoded not in out
    assert json.loads(text)["error"] == "https://***@github.com"


def test_잠금_파일_명령에는_비밀값을_넘기지_않는다(tmp_path, monkeypatch):
    """저장소 .npmrc의 ${GITHUB_TOKEN} 같은 표기가 서버 비밀값을 읽어 다른 서버로 보낼 수 있었다"""
    for name in ("GITHUB_TOKEN", "PIXELCORP_API_KEY", "LLM_API_KEY", "NPM_TOKEN", "DB_PASSWORD"):
        monkeypatch.setenv(name, TOKEN)
    out = workspace._run([sys.executable, "-c", "import os; print(dict(os.environ))"], tmp_path, env={"YARN_IGNORE_PATH": "1"})
    assert TOKEN not in out and "YARN_IGNORE_PATH" in out and "HOME" in out


# --- 2~4. 실행기 사본 ---
def staged_of(repo: Path) -> Path:
    staged = local_check.stage_source(repo)
    agent_runner.make_base(staged)
    return staged


def test_이름이_task인_폴더의_새_파일도_가져온다(tmp_path):
    """무시 규칙이 모든 깊이의 task를 빼 FSD의 entities/task가 조용히 사라졌다"""
    repo = make_repo(tmp_path / "o" / "r", {"a.ts": "a"})
    staged = staged_of(repo)
    (staged / "task").symlink_to(tmp_path)  # 컨테이너가 /task로 거는 링크
    (staged / "src/entities/task").mkdir(parents=True)
    (staged / "src/entities/task/model.ts").write_text("x")
    assert agent_runner.apply_back(staged, repo) == ["src/entities/task/model.ts"]


def test_저장소에_진짜_task_폴더가_있으면_링크를_걸지_않는다(tmp_path):
    line = next(l for l in agent_runner.run_script("pnpm").splitlines() if "/app/task" in l).replace("/app", str(tmp_path / "app"))
    app = tmp_path / "app"
    for real in (False, True):
        subprocess.run(["rm", "-rf", str(app)])
        app.mkdir()
        git(app, "init", "-q")
        if real:
            (app / "task").mkdir()
        subprocess.run(["sh", "-c", line], cwd=app, check=True)
        assert (app / "task").is_symlink() is not real
        assert not real or list((app / "task").iterdir()) == []


def test_추적_중인_무시_파일의_수정도_가져온다(tmp_path):
    repo = make_repo(tmp_path / "o" / "r", {".gitignore": ".env*\n", ".env.example": "A="})
    staged = staged_of(repo)
    (staged / ".env.example").write_text("A=\nB=")
    assert agent_runner.apply_back(staged, repo) == [".env.example"]


def test_심볼릭_링크는_가져오지_않고_링크를_지나_밖에_쓰지_않는다(tmp_path):
    """링크를 따라가 맥의 파일 내용을 저장소로 복사했다"""
    secret = tmp_path / "secret"
    secret.write_text("HOST-SECRET")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.txt").write_text("HOST-SECRET")
    repo = make_repo(tmp_path / "o" / "r", {"a.ts": "a", "dir/x.txt": "x"})
    (repo / "out").symlink_to(outside)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "링크")
    staged = staged_of(repo)
    (staged / "notes.txt").symlink_to(secret)
    (staged / "a.ts").unlink()
    (staged / "a.ts").symlink_to(secret)
    (staged / "dir/x.txt").unlink()
    (staged / "dir").rmdir()
    (staged / "dir").symlink_to(outside)
    (staged / "out").mkdir()
    (staged / "out/new.txt").write_text("밖에 쓰기")
    agent_runner.apply_back(staged, repo)
    assert not (repo / "notes.txt").exists() and (repo / "a.ts").read_text() == "a"
    assert not (outside / "new.txt").exists() and (outside / "x.txt").exists()
    assert "HOST-SECRET" not in "".join(p.read_text() for p in repo.glob("*.t*"))


def test_사본을_만들_때도_저장소_밖을_가리키는_링크는_뺀다(tmp_path):
    secret = tmp_path / "secret"
    secret.write_text("HOST-SECRET")
    repo = make_repo(tmp_path / "o" / "r", {"AGENTS.md": "규칙"})
    (repo / "CLAUDE.md").symlink_to("AGENTS.md")
    (repo / "leak").symlink_to(secret)
    staged = local_check.stage_source(repo)
    assert (staged / "CLAUDE.md").read_text() == "규칙" and not (staged / "leak").exists()


def test_서식_정리도_링크를_따라가지_않는다(tmp_path, monkeypatch):
    secret = tmp_path / "secret"
    secret.write_text("HOST-SECRET")
    repo = make_repo(tmp_path / "o" / "r", {"package.json": '{"scripts": {"format": "x"}}', "package-lock.json": "{}", "a.ts": "a", "b.ts": "b"})
    real = subprocess.run

    def fake(cmd, **kw):
        if cmd[0] != "docker":
            return real(cmd, **kw)
        staged = Path(next(a for a in cmd if a.startswith("type=bind")).split("src=")[1].split(",")[0])
        (staged / "a.ts").unlink()
        (staged / "a.ts").symlink_to(secret)
        (staged / "b.ts").write_text("b;")
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(local_check.subprocess, "run", fake)
    assert local_check.run_format(repo) == ["b.ts"] and (repo / "a.ts").read_text() == "a"


def test_컨테이너가_만든_git_설정을_맥에서_실행하지_않는다(tmp_path):
    """사본의 .git/config는 모델이 바꿀 수 있어, 맥에서 그 저장소로 git을 부르면 적힌 명령이 실행된다"""
    repo = make_repo(tmp_path / "o" / "r", {"a.ts": "a"})
    staged = staged_of(repo)
    git(staged, "init", "-q")
    git(staged, "config", "core.fsmonitor", f"touch {tmp_path / 'ran'}; true")
    # 모델이 직접 커밋해도 변경을 잃지 않는다
    (staged / "a.ts").write_text("b")
    git(staged, "-c", "core.fsmonitor=false", "add", "-A")
    git(staged, "-c", "core.fsmonitor=false", "commit", "-qm", "모델 커밋")
    assert agent_runner.apply_back(staged, repo) == ["a.ts"] and not (tmp_path / "ran").exists()


def _run_with_docker(tmp_path, monkeypatch, script: str, key: str = ""):
    """docker run 자리에 가짜 명령을 넣어 _run_once를 끝까지 돌린다"""
    outer = make_repo(tmp_path / "outer", {"README.md": "바깥", ".gitignore": "workspaces\n"})
    repo = make_repo(outer / "workspaces" / "o" / "r", {"README.md": "대상"})
    (outer / "README.md").unlink()
    real = subprocess.Popen
    monkeypatch.setattr(agent_runner.subprocess, "Popen",
                        lambda cmd, **kw: real(["sh", "-c", script] if cmd[0] == "docker" else cmd, **kw))
    monkeypatch.setattr(agent_runner, "RUN_LOGS", tmp_path / "logs")
    return agent_runner._run_once(repo, "작업", "m", "developer", key=key), repo


def test_컨테이너가_뜨지_못하면_바깥_저장소를_읽지_않고_원인을_남긴다(tmp_path, monkeypatch):
    """사본에 .git이 없어 상위 PixelCorp 저장소의 상태를 읽고 대상 저장소의 README.md를 지웠다"""
    result, repo = _run_with_docker(tmp_path, monkeypatch, "echo 'docker: Error response from daemon: no space' >&2; exit 125")
    assert not result.ok and result.changed == [] and "no space" in result.summary
    assert (repo / "README.md").exists()
    assert "no space" in "".join(f.read_text() for f in (tmp_path / "logs").glob("*.log"))
    assert [p.name for p in repo.parent.iterdir()] == ["r"]


def test_오래된_실행_기록만_지운다(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_runner, "RUN_LOGS", tmp_path)
    old, new = tmp_path / "old.log", tmp_path / "new.log"
    old.write_text("x"), new.write_text("x")
    past = time.time() - 31 * 86400
    os.utime(old, (past, past))
    agent_runner._prune_logs()
    assert not old.exists() and new.exists()


# --- 5. 취소 구간 ---
def test_실행_사이에_온_취소도_다음_실행을_막는다():
    key = "o/r#77"
    done = agent_runner.RunResult(True, "끝", ["a.ts"])
    agent_runner.begin(key)
    try:
        with patch.object(agent_runner, "_run_once", return_value=done) as once:
            assert agent_runner.run(Path("."), "작업", "m", key=key) is done
            assert agent_runner.cancel(key) is True
            result = agent_runner.run(Path("."), "고치기", "m", key=key)
            assert once.call_count == 1 and not result.ok and result.summary == agent_runner.CANCELLED_SUMMARY
            assert agent_runner.is_cancelled(key)
    finally:
        agent_runner.end(key)
    assert not agent_runner.is_cancelled(key) and agent_runner.cancel(key) is False


# --- 6. 모델 ---
def _lms(monkeypatch):
    from llm import client
    calls = []
    monkeypatch.setattr(client.subprocess, "run", lambda cmd, **kw: calls.append(cmd[1:]) or subprocess.CompletedProcess(cmd, 0, "[]", ""))
    monkeypatch.setattr(client, "_last_reload", None)
    monkeypatch.setattr(client, "_last_model", None)
    monkeypatch.setenv("MODEL_RELOAD_HOURS", "3")
    return client, calls


def test_모델을_바꾸면_시간이_안_지났어도_정한_문맥_길이로_올린다(monkeypatch):
    client, calls = _lms(monkeypatch)
    assert client.reload_if_stale("old") is True
    calls.clear()
    assert client.reload_if_stale("old") is False and calls == []
    assert client.reload_if_stale("new") is True
    assert calls[-1][:3] == ["load", "new", "--context-length"]


@pytest.mark.asyncio
async def test_착수의_모델_호출도_정한_문맥_길이로_올리고_잠금을_잡은_채_한다(monkeypatch):
    client, calls = _lms(monkeypatch)
    llm = client.LLMClient()
    held = []
    monkeypatch.setattr(client, "reload_if_stale", lambda model: held.append((model, client.MODEL_LOCK.locked())))
    llm._stream = AsyncMock(return_value="ok")
    assert await llm.chat([{"role": "user", "content": "hi"}], model="m", preset="") == "ok"
    # 실행기가 모델을 쓰는 동안은 잠금을 기다리므로 작업 중인 모델을 내리지 않는다
    assert held == [("m", True)]


# --- 7. .env ---
def test_서버는_다른_모듈보다_먼저_env를_읽는다(tmp_path):
    """모듈을 불러올 때 읽는 값(복구 순찰 주기·로그 위치·LM Studio 폴더)은 .env에 적어도 듣지 않았다"""
    code = ("import os, dotenv\n"
            "real = {'RECOVERY_INTERVAL_SECONDS': '11', 'LOG_MAX_BYTES': '777', 'LMSTUDIO_HOME': '/tmp/lm-test', 'RECOVERY_START_DELAY_SECONDS': '12'}\n"
            "dotenv.load_dotenv = lambda *a, **k: [os.environ.setdefault(n, v) for n, v in real.items()]\n"
            "import main, task_types, orchestrator, llm.client as c\n"
            "print('값', task_types.RECOVERY_INTERVAL_SECONDS, task_types.RECOVERY_START_DELAY_SECONDS, orchestrator.logger.max_bytes, c.LMSTUDIO_HOME)")
    env = {k: v for k, v in os.environ.items() if k not in ("LOG_MAX_BYTES", "LMSTUDIO_HOME", "RECOVERY_INTERVAL_SECONDS")}
    # 이미 정해진 환경변수가 .env보다 먼저다
    env["RECOVERY_START_DELAY_SECONDS"] = "5"
    out = subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT / "agent-server", env=env, capture_output=True, text=True)
    assert "값 11.0 5.0 777 /tmp/lm-test" in out.stdout, out.stderr[-800:]


# --- 8. 설정·검사·보호 경로 ---
@pytest.mark.parametrize("body", ['{"developer": "gemma"}', '{"developer": {"model": 5, "preset": []}}', "[]", "{깨짐"])
def test_설정_파일_형식이_어긋나면_기본값을_쓴다(tmp_path, monkeypatch, body):
    monkeypatch.setenv("SETTINGS_FILE", str(tmp_path / "settings.json"))
    (tmp_path / "settings.json").write_text(body, encoding="utf-8")
    assert settings.model_for("developer") == settings.DEFAULT_MODEL
    assert settings.preset_for("developer") == settings.DEFAULT_PRESET
    settings.save({"developer": {"model": "gemma"}})
    assert settings.model_for("developer") == "gemma" and [p.name for p in tmp_path.iterdir()] == ["settings.json"]


def test_형식이_다른_preset_파일은_파일_이름으로_보인다(tmp_path, monkeypatch):
    monkeypatch.setenv("LMSTUDIO_PRESETS_DIR", str(tmp_path))
    (tmp_path / "a.preset.json").write_text("[]")
    assert settings.presets() == ["a"]


def test_CI_명령을_이어_쓴_것까지_읽고_끝나지_않는_명령은_뺀다(tmp_path):
    folder = tmp_path / ".github" / "workflows"
    folder.mkdir(parents=True)
    (folder / "ci.yml").write_text(
        "jobs:\n a:\n  steps:\n   - run: pnpm lint && pnpm test\n   - run: |-\n       pnpm typecheck\n"
        "   - run: pnpm start &\n   - run: pnpm start:e2e-server\n   - run: pnpm dev; pnpm format:check\n"
        "   - run: |\n       cd server\n       pnpm build\n   - run: \"CI=true pnpm unit\"\n")
    names = ("lint", "test", "typecheck", "build", "start", "dev", "format:check", "unit", "start:e2e-server")
    assert local_check.ci_scripts(tmp_path, {n: "x" for n in names}) == ["lint", "test", "typecheck", "format:check", "unit"]


@pytest.mark.parametrize("path, protected", [
    ("server.key", True), ("cert.pem", True), ("certs/a.pem", True), ("apps/web/secrets/x", True), (".npmrc", True), ("apps/x/.npmrc", True),
    ("src/keyboard.ts", False), ("src/secrets.ts", False), (".env.example", False), (".github/workflows/ci.yml", False)])
def test_비밀값과_패키지_매니저_설정은_하위_폴더까지_보호한다(path, protected):
    assert policy.is_protected_path(path) is protected


# --- 9. 스크립트 (서버를 띄우지 않고 필요한 조각만 돌린다) ---
def _function(script: Path, name: str) -> str:
    """셸 스크립트에서 함수 하나만 떼어 낸다 (한 줄 함수 또는 맨 앞 }로 끝나는 함수)"""
    lines = script.read_text(encoding="utf-8").splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith(f"{name}()"))
    if lines[start].rstrip().endswith("}"):
        return lines[start]
    end = next(i for i in range(start, len(lines)) if lines[i] == "}")
    return "\n".join(lines[start:end + 1])


def _bash(code: str, cwd: Path, **env):
    return subprocess.run(["/bin/bash", "-c", code], cwd=cwd, capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(cwd), **env})


def test_Tailscale_주소가_없어도_시작은_성공으로_끝난다(tmp_path):
    """마지막 줄의 [ ] && echo가 1로 끝나 watchdog이 성공한 재시작을 실패로 셌다"""
    lines = SERVERS.read_text(encoding="utf-8").splitlines()
    start = next(i for i, l in enumerate(lines) if "모든 서버가 시작되었습니다" in l)
    end = next(i for i in range(start, len(lines)) if lines[i].strip() == ";;")
    result = _bash("set -e\ncase x in\nx)\n" + "\n".join(lines[start:end + 1]) + "\nesac", tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr


def test_끌_때_번호만_같은_다른_프로세스는_건드리지_않는다(tmp_path):
    """재부팅 뒤 남은 backend.pid의 번호를 다른 프로그램이 쓰면 그 프로그램을 강제로 껐다"""
    from tests.test_watchdog_script import _servers
    other = subprocess.Popen(["sleep", "30"])
    try:
        logs = tmp_path / "proj" / "logs"
        logs.mkdir(parents=True)
        for name in ("backend.pid", "caddy.pid"):
            (logs / name).write_text(str(other.pid))
        result, _ = _servers(tmp_path, "stop", "--force")
        assert result.returncode == 0 and other.poll() is None
        assert list(logs.glob("*.pid")) == []
    finally:
        other.kill()
        other.wait()


@pytest.mark.parametrize("script", ["start-servers.sh", "ensure-models.sh"])
@pytest.mark.parametrize("env_text, setting, expected", [
    ("DEVELOPMENT_MODEL=env-model\n", '{"developer": {"model": "picked"}}', "picked"),
    ("DEVELOPMENT_MODEL=env-model\n", None, "env-model"),
    ("DEVELOPMENT_MODEL=env-model\n", '{"developer": "깨짐"}', "env-model"),
    ("AGENT_MODEL=agent\nDEFAULT_MODEL=old\n", None, "agent"),
    ("", None, ""),
])
def test_스크립트도_설정_창에서_고른_모델을_먼저_본다(tmp_path, script, env_text, setting, expected):
    server = tmp_path / "agent-server"
    server.mkdir()
    (server / ".env").write_text(env_text)
    if setting:
        (server / "settings.json").write_text(setting, encoding="utf-8")
    path = ROOT / "scripts" / script
    code = "\n".join(["set -e", f'PROJECT_DIR="{tmp_path}"', f'ENV_FILE="{server}/.env"', _function(path, "env_value"),
                      _function(path, "current_model"), 'echo "[$(current_model)]"'])
    result = _bash(code, tmp_path)
    assert result.stdout.strip() == f"[{expected}]", result.stderr


def test_PR_감시만_있으면_막지_않고_알려만_준다(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "curl").write_text('#!/bin/bash\nprintf \'%s\' "$FAKE"\n')
    (bin_dir / "curl").chmod(0o755)
    code = "\n".join(["set -e", "FORCE=0", f'PROJECT_DIR="{tmp_path}"', _function(SERVERS, "busy_work"), _function(SERVERS, "guard_busy"),
                      "guard_busy", "echo 계속"])
    path = f"{bin_dir}:{Path(sys.executable).parent}:/usr/bin:/bin"
    watching = _bash(code, tmp_path, PATH=path, FAKE='{"current": null, "queued": [], "fixing": [], "deliveries": ["o/r#3"]}')
    assert watching.returncode == 0 and "o/r#3" in watching.stdout and "계속" in watching.stdout
    working = _bash(code, tmp_path, PATH=path, FAKE='{"current": {"repo": "o/r", "issue": 1, "stage": "development"}}')
    assert working.returncode == 2 and "계속" not in working.stdout


def test_상태_표시는_이미지_태그까지_본다():
    text = SERVERS.read_text(encoding="utf-8")
    assert "docker image inspect" in text and agent_runner.IMAGE in text and agent_runner.DESIGNER_IMAGE in text


def test_감시는_켜기_직전에_일부러_끔_표시를_다시_본다():
    """Colima를 켜는 몇 분 사이 사람이 끄면 서버가 다시 켜졌다"""
    text = (ROOT / "scripts" / "watchdog.sh").read_text(encoding="utf-8")
    assert text.index("colima start") < text.rindex('logs/.stopped" ]') < text.index("start-servers.sh\" restart")


_spec = importlib.util.spec_from_file_location("rehearsal_fix", ROOT / "scripts" / "rehearsal.py")
rehearsal = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rehearsal)


@pytest.mark.parametrize("error", [ConnectionResetError("끊김"), TimeoutError("늦음"), __import__("http.client").client.IncompleteRead(b"")])
def test_리허설은_연결이_끊기거나_늦어도_죽지_않는다(monkeypatch, error):
    monkeypatch.setattr(rehearsal, "call", Mock(side_effect=error))
    rehearsal.answer_questions("o/r", "k")
    assert isinstance(error, rehearsal.NETWORK_ERRORS)


def test_리허설은_100개가_넘는_이슈도_모두_읽는다(monkeypatch):
    pages = {1: [{"number": n, "updated_at": "", "comments": 0} for n in range(1, 101)], 2: [{"number": 101, "updated_at": "", "comments": 0}]}
    monkeypatch.setattr(rehearsal, "call", lambda url, token: pages[int(url.rsplit("page=", 1)[1])])
    assert len(rehearsal.snapshot("o/r", "t")) == 101


def test_리허설_정리는_디자인_작업_폴더와_따로_정한_작업_폴더도_지운다(tmp_path, monkeypatch):
    server = tmp_path / "agent-server"
    server.mkdir()
    (server / ".env").write_text(f'AGENT_WORKSPACE_ROOT="{tmp_path}/ws"\n')
    monkeypatch.setattr(rehearsal, "SERVER", server)
    monkeypatch.setattr(rehearsal, "ROOT", tmp_path)
    monkeypatch.setattr(rehearsal, "call", Mock())
    # design_doc.py와 같은 규칙: 디자인용 폴더는 작업 폴더 옆의 workspaces-designer
    folders = [tmp_path / "ws" / "o" / "r", tmp_path / "workspaces-designer" / "o" / "r"]
    for folder in folders:
        folder.mkdir(parents=True)
    rehearsal.cleanup("o/r", "t")
    assert not any(f.exists() for f in folders)


# --- 10. 문서와 테스트 환경 ---
def test_코드가_읽는_환경변수는_예시_파일에_모두_있다():
    import re
    files = [*(ROOT / "agent-server").glob("*.py"), *(ROOT / "agent-server" / "agents").glob("*.py"),
             *(ROOT / "agent-server" / "llm").glob("*.py"), *(ROOT / "agent-server" / "routers").glob("*.py")]
    used = {m for f in files for m in re.findall(r'getenv\(\s*"([A-Z][A-Z0-9_]+)"', f.read_text(encoding="utf-8"))}
    text = (ROOT / "agent-server" / ".env.example").read_text(encoding="utf-8")
    listed = set(re.findall(r"^#? ?([A-Z][A-Z0-9_]+)=", text, re.M))
    # GIT_CONFIG_COUNT는 git이 정한 이름이라 설정이 아니다
    assert used - listed == {"GIT_CONFIG_COUNT"} and not {"HOST", "PORT"} & listed


def test_테스트는_이_기기의_설정_파일을_읽지_않는다():
    assert Path(os.environ["SETTINGS_FILE"]).resolve() != (ROOT / "agent-server" / "settings.json").resolve()
