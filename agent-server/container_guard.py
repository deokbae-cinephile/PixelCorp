"""
모델 코드를 돌리는 컨테이너의 네트워크: 인터넷과 LM Studio만 쓰고, 이 맥의 다른 서비스에는 닿지 못하게 한다.

Colima에서는 컨테이너가 host.docker.internal로 이 맥의 127.0.0.1 전용 서비스에 그대로 닿는다(2026-12-25 실측).
대시보드(8080)는 API 키를 자동으로 붙여 주므로, 막지 않으면 컨테이너 안의 코드가 이슈를 만들고 단계를 옮길 수 있다.
PixelCorp 컨테이너만 전용 네트워크에 두고 그 네트워크에만 규칙을 걸어, 다른 Docker 작업에는 영향을 주지 않는다.
"""
import os
import shutil
import subprocess
from typing import List
from urllib.parse import urlsplit

from logger import get_logger

logger = get_logger("container_guard")

NETWORK = "pixelcorp"
# 규칙이 이 이름으로 PixelCorp 컨테이너를 알아본다 (리눅스 인터페이스 이름은 15자까지)
BRIDGE = "br-pixelcorp"
CHAIN = "PIXELCORP"


class GuardError(RuntimeError):
    """막는 규칙을 걸지 못했다: 모델 코드를 돌리지 않는다"""


def _run(cmd: List[str], stdin: str = "") -> str:
    try:
        done = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GuardError(f"컨테이너 네트워크를 준비하지 못했습니다: {e}") from e
    if done.returncode != 0:
        raise GuardError(f"컨테이너 네트워크를 준비하지 못했습니다: {(done.stderr or done.stdout).strip()[:300]}")
    return done.stdout


def _network_ready() -> bool:
    """전용 네트워크가 있는지. 이름만 같고 규칙이 걸리지 않는 네트워크면 GuardError"""
    found = subprocess.run(["docker", "network", "inspect", "-f", '{{index .Options "com.docker.network.bridge.name"}}', NETWORK],
                           capture_output=True, text=True, timeout=30)
    if found.returncode != 0:
        return False
    if found.stdout.strip() != BRIDGE:
        raise GuardError(f"Docker 네트워크 {NETWORK}가 다른 설정으로 만들어져 있습니다. `docker network rm {NETWORK}`로 지우면 다시 만듭니다")
    return True


def _ensure_network() -> None:
    if _network_ready():
        return
    try:
        _run(["docker", "network", "create", "-o", f"com.docker.network.bridge.name={BRIDGE}", NETWORK])
    except GuardError:
        # 함께 시작한 다른 작업(디자인 QA 등)이 먼저 만들었으면 그대로 쓴다
        if not _network_ready():
            raise


def rules(host_ip: str, llm_port: int) -> str:
    """iptables-restore에 넣을 규칙: 이 맥으로는 LM Studio 포트만 (그 밖의 인터넷은 그대로 지나간다)"""
    return "\n".join([
        "*filter",
        # 체인을 비우고 다시 채우는 것을 한 번에 한다 (규칙이 잠깐 비는 틈이 없게)
        f":{CHAIN} - [0:0]",
        f"-A {CHAIN} -d {host_ip} -p tcp --dport {llm_port} -j RETURN",
        f"-A {CHAIN} -d {host_ip} -j REJECT",
        "COMMIT",
        "",
    ])


def network_args() -> List[str]:
    """docker run에 붙일 네트워크 인자. 규칙은 가상 머신을 다시 켜면 사라지므로 실행할 때마다 확인한다. 걸지 못하면 GuardError"""
    import agent_runner

    try:
        _ensure_network()
        context = _run(["docker", "context", "show"]).strip()
    except subprocess.TimeoutExpired as e:
        raise GuardError(f"컨테이너 네트워크를 준비하지 못했습니다: {e}") from e
    if not context.startswith("colima"):
        # Docker Desktop 등은 가상 머신에 규칙을 걸 방법이 없다
        logger.warning("Colima가 아니라 컨테이너가 이 맥의 다른 서비스에 닿는 것을 막지 못합니다", context=context)
        return ["--network", NETWORK]
    if not shutil.which("colima"):
        raise GuardError("컨테이너 네트워크를 준비하지 못했습니다: Colima를 쓰는데 colima 명령을 찾지 못했습니다(PATH 확인)")
    vm = ["colima", "ssh", *(["-p", context.removeprefix("colima-")] if context != "colima" else []), "--"]
    host_ip = _run([*vm, "getent", "hosts", "host.lima.internal"]).split()[0]
    _run([*vm, "sudo", "iptables-restore", "--noflush"], rules(host_ip, urlsplit(agent_runner.LLM_URL).port or 80))
    # 이미 걸려 있으면 또 걸지 않는다
    jump = f"DOCKER-USER -i {BRIDGE} -j {CHAIN}"
    _run([*vm, "sudo", "sh", "-c", f"iptables -C {jump} 2>/dev/null || iptables -I {jump}"])
    return ["--network", NETWORK]
