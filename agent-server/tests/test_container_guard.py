"""모델 코드 컨테이너가 이 맥의 대시보드 같은 서비스에 닿지 못하게 막는 규칙"""
import subprocess

import pytest

import agent_runner
import container_guard
import design_ref
import local_check


def _host(monkeypatch, context="colima", fail=""):
    """docker·colima 명령을 흉내 내고 부른 명령을 모은다 (fail이 든 명령은 실패)"""
    calls = []

    def run(cmd, input="", **_):
        calls.append((" ".join(cmd), input))
        if fail and fail in " ".join(cmd):
            return subprocess.CompletedProcess(cmd, 1, "", "권한 없음")
        out = {"show": f"{context}\n", "host.lima.internal": "192.168.5.2     host.lima.internal\n"}.get(cmd[-1], "")
        return subprocess.CompletedProcess(cmd, 0, out, "")
    monkeypatch.setattr(container_guard.subprocess, "run", run)
    monkeypatch.setattr(container_guard.shutil, "which", lambda name: f"/bin/{name}")
    return calls


def test_이_맥으로는_LM_Studio_포트만_연다(monkeypatch):
    calls = _host(monkeypatch)
    assert container_guard.network_args() == ["--network", "pixelcorp"]
    restored = next(text for cmd, text in calls if "iptables-restore" in cmd).splitlines()
    allow, reject = [i for i, line in enumerate(restored) if "192.168.5.2" in line]
    assert "--dport 1234 -j RETURN" in restored[allow] and restored[reject].endswith("-d 192.168.5.2 -j REJECT") and allow < reject
    # 다른 Docker 작업은 막지 않게 PixelCorp 네트워크에만 건다
    assert any("-i br-pixelcorp -j PIXELCORP" in cmd for cmd, _ in calls)


def test_이름이_다른_Colima에도_그_가상_머신에_건다(monkeypatch):
    calls = _host(monkeypatch, context="colima-work")
    container_guard.network_args()
    assert all("ssh -p work --" in cmd for cmd, _ in calls if cmd.startswith("colima"))


@pytest.mark.parametrize("fail", ["network", "iptables-restore", "iptables -C"])
def test_규칙을_걸지_못하면_모델_코드를_돌리지_않는다(monkeypatch, tmp_path, fail):
    calls = _host(monkeypatch, fail=fail)
    with pytest.raises(container_guard.GuardError):
        container_guard.network_args()
    monkeypatch.setattr(local_check, "enabled", lambda: True)
    monkeypatch.setattr(local_check, "stage_source", lambda path: path / "staged")
    monkeypatch.setattr(agent_runner, "make_base", lambda staged: None)
    repo = tmp_path / "repo"
    (repo / "staged").mkdir(parents=True)
    (repo / "package.json").write_text("{}")
    result = agent_runner._run_once(repo, "일", "m", "developer")
    assert not result.ok and "네트워크를 준비하지 못했습니다" in result.summary
    (repo / "staged").mkdir(exist_ok=True)
    (repo / "staged" / "package.json").write_text("{}")
    assert local_check.run(repo) == (True, "")
    assert design_ref._run(tmp_path, "true") is False
    assert not any(cmd.startswith("docker run") for cmd, _ in calls)
