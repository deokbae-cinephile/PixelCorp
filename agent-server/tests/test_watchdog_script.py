"""scripts/watchdog.sh·start-servers.sh: 대시보드(8080)만 응답하지 않을 때 Caddy를 다시 켜고 다시 확인한 결과로 성공을 판단하는지,
일부러 끈 서버(logs/.stopped)는 다시 켜지 않는지.
실제 서버·잠금을 건드리지 않도록 복사본의 PATH와 /tmp 경로를 임시 폴더로 바꾸고 가짜 curl·caddy·osascript 등으로 돌린다"""
import os
import subprocess
from pathlib import Path

WATCHDOG = Path(__file__).resolve().parents[2] / "scripts" / "watchdog.sh"
SERVERS = Path(__file__).resolve().parents[2] / "scripts" / "start-servers.sh"

# 가짜 curl: 8000은 FAKE_BACKEND(없으면 200), 8080은 FAKE_DASHBOARD(공백으로 나눈 응답 코드)를 부를 때마다 차례로 낸다
FAKE_CURL = r"""#!/bin/bash
url="${@: -1}"
if [[ "$url" == *8000* ]]; then printf '%s' "${FAKE_BACKEND:-200}"; exit 0; fi
n=$(cat "$FAKE_DIR/dash_n" 2>/dev/null || echo 0)
codes=($FAKE_DASHBOARD)
printf '%s' "${codes[$n]:-${codes[${#codes[@]}-1]}}"
echo $((n + 1)) > "$FAKE_DIR/dash_n"
"""


def _watchdog(tmp_path: Path, dashboard: str, fails: str = "", backend: str = "200", stopped: bool = False):
    root = tmp_path / "proj"
    (root / "scripts").mkdir(parents=True)
    (root / "agent-server").mkdir()
    (root / "logs").mkdir()
    text = WATCHDOG.read_text(encoding="utf-8")
    text = text.replace('export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"',
                        f'export PATH="{tmp_path / "bin"}:/usr/bin:/bin"')
    text = text.replace("/tmp/pixelcorp-", f"{tmp_path}/pixelcorp-")
    (root / "scripts" / "watchdog.sh").write_text(text, encoding="utf-8")
    (root / "scripts" / "ensure-models.sh").write_text("#!/bin/bash\n")
    (root / "scripts" / "ensure-models.sh").chmod(0o755)
    # 가짜 start-servers.sh: 불리면 기록만 남긴다
    (root / "scripts" / "start-servers.sh").write_text('#!/bin/bash\necho "$*" >> "$FAKE_DIR/servers.log"\n')
    (root / "scripts" / "start-servers.sh").chmod(0o755)
    (root / "agent-server" / "venv" / "bin").mkdir(parents=True)
    (root / "agent-server" / "venv" / "bin" / "python").write_text("#!/bin/bash\n")
    (root / "agent-server" / "venv" / "bin" / "python").chmod(0o755)
    if stopped:
        (root / "logs" / ".stopped").write_text("")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fakes = {"curl": FAKE_CURL, "caddy": "#!/bin/bash\nexit 0\n",
             "osascript": '#!/bin/bash\necho "$*" >> "$FAKE_DIR/notify.log"\n'}
    for name, body in fakes.items():
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    if fails:
        (root / "logs" / "watchdog.failures").write_text(fails)
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "FAKE_DIR": str(tmp_path), "FAKE_DASHBOARD": dashboard,
           "FAKE_BACKEND": backend}
    result = subprocess.run(["bash", "scripts/watchdog.sh"], cwd=root, env=env, capture_output=True, text=True)
    return result, root


def test_Caddy를_다시_켜도_대시보드가_응답하지_않으면_실패로_세고_알린다(tmp_path):
    """다시 켜기 명령이 성공해도 8080이 200이 아니면 실패 횟수가 쌓여 3번째에 알림이 간다"""
    result, root = _watchdog(tmp_path, "502 502", fails="2")
    assert result.returncode != 0
    assert (root / "logs" / "watchdog.failures").read_text().strip() == "3"
    assert "감시 실패" in (tmp_path / "notify.log").read_text()


def test_Caddy를_다시_켜고_대시보드가_응답하면_실패_횟수를_지운다(tmp_path):
    result, root = _watchdog(tmp_path, "502 200", fails="2")
    assert result.returncode == 0
    assert not (root / "logs" / "watchdog.failures").exists()


def test_백엔드가_죽으면_서버를_다시_켠다(tmp_path):
    result, _ = _watchdog(tmp_path, "000", backend="000")
    assert result.returncode == 0
    assert "restart --force" in (tmp_path / "servers.log").read_text()


def test_일부러_끈_서버는_다시_켜지_않는다(tmp_path):
    """stop이 남긴 logs/.stopped가 있으면 백엔드·대시보드가 응답하지 않아도 켜지 않는다 (일시정지 중 2분 만에 켜진 사고)"""
    result, _ = _watchdog(tmp_path, "000", backend="000", stopped=True)
    assert result.returncode == 0
    assert not (tmp_path / "servers.log").exists()


def _servers(tmp_path: Path, *args: str):
    """start-servers.sh 복사본을 가짜 명령으로 돌린다. 가상환경이 없어 start는 백엔드를 띄우기 전에 끝난다"""
    root = tmp_path / "proj"
    (root / "scripts").mkdir(parents=True, exist_ok=True)
    (root / "agent-server").mkdir(exist_ok=True)
    text = SERVERS.read_text(encoding="utf-8").replace("/tmp/pixelcorp-", f"{tmp_path}/pixelcorp-")
    (root / "scripts" / "start-servers.sh").write_text(text, encoding="utf-8")
    (root / "scripts" / "ensure-models.sh").write_text("#!/bin/bash\n")
    (root / "scripts" / "ensure-models.sh").chmod(0o755)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    # 진짜 서버 프로세스를 찾거나 끄지 않게 pgrep·caddy·curl·docker를 가짜로 둔다
    for name in ("curl", "caddy", "pgrep", "docker"):
        (bin_dir / name).write_text("#!/bin/bash\nexit 0\n")
        (bin_dir / name).chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path)}
    return subprocess.run(["bash", str(root / "scripts" / "start-servers.sh"), *args], cwd=root, env=env,
                          capture_output=True, text=True), root


def test_stop은_일부러_끔_표시를_남기고_start는_지운다(tmp_path):
    result, root = _servers(tmp_path, "stop")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (root / "logs" / ".stopped").exists()
    _servers(tmp_path, "start")
    assert not (root / "logs" / ".stopped").exists()


def test_restart는_일부러_끔_표시를_남기지_않는다(tmp_path):
    _servers(tmp_path, "restart", "--force")
    assert not (tmp_path / "proj" / "logs" / ".stopped").exists()
