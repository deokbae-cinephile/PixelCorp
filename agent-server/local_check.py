"""
푸시 전 검사: CI와 같은 순서(설치 → lint → typecheck → test → build)를 Docker 컨테이너 안에서 먼저 돌린다.

모델이 쓴 코드를 실행하는 일이라 맥에서 직접 돌리지 않는다. 작업 폴더는 읽기 전용으로만 넘기고
컨테이너 안에 복사해서 쓰므로, 모델 코드가 맥의 파일을 바꿀 수 없다. 의존성 내려받기 캐시는 Docker 볼륨에 둔다.
Docker가 없거나 LOCAL_CHECK=0이면 건너뛴다(그때는 지금처럼 CI가 확인한다).
"""

import json
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import List, Optional, Tuple

import container_guard
from logger import get_logger

logger = get_logger("local_check")

# CI(scaffold.ci_workflow)와 같은 Node 버전
IMAGE = os.getenv("LOCAL_CHECK_IMAGE", "node:22-bookworm")
# Java가 있는 저장소는 Node와 JDK 21이 함께 든 개발 실행 이미지에서 검사한다 (agent_runner.IMAGE와 같은 값.
# agent_runner가 이 모듈을 불러 순환을 피하려고 환경변수를 직접 읽는다)
JAVA_IMAGE = os.getenv("LOCAL_CHECK_JAVA_IMAGE", os.getenv("AGENT_IMAGE", "pixelcorp-agent:2.5.1-jdk21"))
# Java 빌드 도구 wrapper별 검사 명령 (CI와 같은 것)
JAVA_BUILDS = (("gradlew", "sh ./gradlew build --no-daemon"), ("mvnw", "sh ./mvnw -B verify"))
TIMEOUT_SECONDS = int(os.getenv("LOCAL_CHECK_TIMEOUT_SECONDS", "1200"))
# 모델에게 돌려줄 실패 출력 길이 (끝부분이 오류라 끝에서 자른다)
REPORT_CHARS = 6000
SCRIPTS = ("lint", "typecheck", "test", "build")
# 풀스택·모노레포의 서버 코드 폴더 (Java 뼈대와 같은 server/, NestJS는 2단계 작업이 만든다)
SERVER_DIR = "server"
INSTALL = {"npm": "npm ci", "yarn": "yarn install --frozen-lockfile", "pnpm": "pnpm install --frozen-lockfile", "bun": "bun install --frozen-lockfile"}
RUN = {"npm": "npm run", "yarn": "yarn", "pnpm": "pnpm", "bun": "bun run"}
# 패키지 매니저별 내려받기 캐시 위치 (Docker 볼륨으로 이어 써서 다음 검사가 빨라진다)
CACHE_VOLUMES = ["pixelcorp-pnpm-store:/root/.local/share/pnpm/store", "pixelcorp-npm-cache:/root/.npm", "pixelcorp-yarn-cache:/usr/local/share/.cache/yarn",
                 "pixelcorp-gradle-cache:/root/.gradle", "pixelcorp-maven-cache:/root/.m2",
                 # corepack이 받은 pnpm·yarn을 이어 쓴다 (재테스트 #9: 실행마다 pnpm을 다시 내려받았다)
                 "pixelcorp-corepack-cache:/root/.cache/node/corepack"]
# pnpm 저장소 볼륨은 /app과 다른 파일 시스템이라 하드링크가 안 된다. 그러면 pnpm이 이 볼륨을 버리고 새 저장소를 만들어
# 매번 다 내려받으므로(재테스트 #9: reused 0, downloaded 345) 저장소 위치를 못 박고 복사로 가져오게 한다
CACHE_ENV = ["-e", "npm_config_store_dir=/root/.local/share/pnpm/store", "-e", "npm_config_package_import_method=copy"]


def enabled() -> bool:
    """검사를 할 수 있는지 (끄지 않았고 Docker가 있다)"""
    return os.getenv("LOCAL_CHECK", "1") != "0" and shutil.which("docker") is not None


def package_manager(repo_path: Path, default: str = "npm") -> str:
    """잠금 파일로 패키지 매니저를 정한다 (없으면 default)"""
    for lockfile, pm in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lock", "bun"), ("bun.lockb", "bun"), ("package-lock.json", "npm")):
        if (repo_path / lockfile).exists():
            return pm
    return default


def _scripts(repo_path: Path) -> dict:
    """package.json의 scripts (깨졌으면 ValueError)"""
    scripts = json.loads((repo_path / "package.json").read_text(encoding="utf-8")).get("scripts", {})
    if not isinstance(scripts, dict):
        raise ValueError("package.json의 scripts가 객체가 아닙니다")
    return scripts


# 끝나지 않는 스크립트 (E2E가 앱을 띄울 때 쓴다)
_LONG_RUNNING = ("start", "dev", "preview", "serve")
_RUN_LINE = re.compile(r"^\s*(?:-\s*)?run:\s*(.*)$")


def ci_scripts(repo_path: Path, scripts: dict) -> List[str]:
    """저장소 CI(.github/workflows/*.yml)가 부르는 패키지 스크립트를 순서대로 뽑는다. 모델이 CI에 단계를 더해도
    (예: format:check) 푸시 전 검사가 같은 것을 돌리게 한다. 브라우저·서버가 필요한 e2e는 뺀다. 없으면 기본 목록"""
    found: List[str] = []
    workflows = repo_path / ".github" / "workflows"
    for wf in sorted(workflows.glob("*.y*ml")) if workflows.is_dir() else []:
        # 단계(run)마다 명령 줄 묶음 하나
        steps, block = [], None
        for line in wf.read_text(encoding="utf-8", errors="replace").splitlines():
            m = _RUN_LINE.match(line)
            if m:
                cmd = m.group(1).strip()
                # "run: |"(|-, >+ 등도) 아래 들여쓴 줄들이 명령이다
                block = len(line) - len(line.lstrip()) if re.fullmatch(r"[|>][-+\d]*", cmd) else None
                steps.append([] if block is not None else [cmd.strip("\"'")])
            elif block is not None and line.strip():
                if len(line) - len(line.lstrip()) > block:
                    steps[-1].append(line.strip())
                else:
                    block = None
        for step in steps:
            for cmd in re.split(r"&&|\|\||;|\n", "\n".join(step)):
                # CI=true 같은 앞쪽 환경변수와 --if-present 같은 플래그는 건너뛰고 스크립트 이름만 본다
                tokens = [t for t in cmd.split() if not t.startswith("-") and not re.match(r"^[A-Z_][A-Z0-9_]*=", t)]
                if tokens[:1] == ["cd"]:
                    # 여기부터는 다른 폴더의 스크립트다
                    break
                if len(tokens) < 2 or tokens[0] not in ("pnpm", "npm", "yarn", "bun"):
                    continue
                name = tokens[2] if tokens[1] == "run" and len(tokens) > 2 else tokens[1]
                # 끝나지 않는 서버 명령을 검사로 돌리면 시간 초과까지 멈춘다
                if name in scripts and "e2e" not in name and name.split(":")[0] not in _LONG_RUNNING and name not in found:
                    found.append(name)
    return found or [s for s in SCRIPTS if s in scripts]


def java_build(repo_path: Path) -> Optional[Tuple[str, str]]:
    """Java 뼈대의 (폴더, 빌드 명령). 맨 위나 server/의 wrapper로 찾는다 (없으면 None)"""
    for folder in ("", "server"):
        for wrapper, command in JAVA_BUILDS:
            if (repo_path / folder / wrapper).exists():
                return folder, command
    return None


def has_project(repo_path: Path) -> bool:
    """검사할 것이 있는 저장소 (맨 위나 server/의 package.json, 또는 Java wrapper)"""
    return ((repo_path / "package.json").exists() or (repo_path / SERVER_DIR / "package.json").exists()
            or java_build(repo_path) is not None)


def image_for(repo_path: Path) -> str:
    # 검사 이미지(node:22)에는 JDK·bun이 없어, Java나 bun 저장소는 둘 다 든 개발 실행 이미지에서 검사한다
    if java_build(repo_path) or package_manager(repo_path) == "bun":
        return JAVA_IMAGE
    return IMAGE


def check_script(repo_path: Path) -> str:
    """컨테이너 안에서 돌릴 셸 명령. 단계마다 머리말을 찍고, 실패하면 거기서 멈춘다 (package.json이 깨졌으면 ValueError)"""
    steps: List[str] = []
    if (repo_path / "package.json").exists():
        pm = package_manager(repo_path)
        scripts = _scripts(repo_path)
        steps += ["echo '### 의존성 설치'", INSTALL[pm]]
        for name in ci_scripts(repo_path, scripts):
            steps += [f"echo '### {name}'", f"{RUN[pm]} {name}"]
    server = repo_path / SERVER_DIR
    if (server / "package.json").exists():
        # 풀스택 NestJS 서버: 새 저장소 CI(scaffold.ci_workflow)처럼 있는 스크립트만 --if-present로 돌린다.
        # 잠금 파일이 없으면 맨 위 워크스페이스의 패키지 매니저를 쓴다 (yarn·bun의 run에는 --if-present가 없어 npm run)
        spm = package_manager(server, package_manager(repo_path))
        run_if = "pnpm run --if-present" if spm == "pnpm" else "npm run --if-present"
        steps += [f"echo '### {SERVER_DIR}/ 의존성 설치'", f"(cd /app/{SERVER_DIR} && {INSTALL[spm]})"]
        for name in SCRIPTS:
            steps += [f"echo '### {SERVER_DIR}/ {name}'", f"(cd /app/{SERVER_DIR} && {run_if} {name})"]
    java = java_build(repo_path)
    if java:
        # 하위 셸에서 그 폴더로 들어가 빌드한다 (다음 단계의 위치를 바꾸지 않게)
        folder, command = java
        steps += ["echo '### Java 빌드'", f"(cd /app/{folder} && {command})" if folder else command]
    # node_modules 없이 복사해 맥의 작업 폴더와 섞이지 않게 한다
    return "set -e; cp -a /src/. /app; cd /app; rm -rf node_modules; corepack enable >/dev/null 2>&1 || true; " + "; ".join(steps)


def _is_secret(rel: str) -> bool:
    """컨테이너에 넘기지 않을 비밀값 파일 (.env, .env.* — 변수 이름만 적는 .env.example은 넘긴다)"""
    name = Path(rel).name
    return (name == ".env" or name.startswith(".env.")) and name != ".env.example"


def inside(path: Path, root: Path) -> bool:
    """링크를 모두 따라간 실제 경로가 root 안인지"""
    return path.resolve().is_relative_to(root.resolve())


def stage_source(repo_path: Path) -> Path:
    """컨테이너에 넘길 깨끗한 사본을 만든다: git이 아는 파일(커밋 전 새 파일 포함, 무시 파일 제외)만 복사하고
    .git(토큰이 든 origin 주소가 있다)과 비밀값 파일은 뺀다. colima가 홈 폴더만 연결하므로 작업 폴더 옆에 만든다"""
    out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                         cwd=repo_path, capture_output=True, text=True, check=True).stdout
    staged = repo_path.parent / f".check-{repo_path.name}-{uuid.uuid4().hex[:8]}"
    for rel in filter(None, out.split("\0")):
        src = repo_path / rel
        # 저장소 밖을 가리키는 링크는 맥의 다른 파일이라 넘기지 않는다 (안을 가리키는 링크는 내용을 넘긴다)
        if rel.startswith(".git/") or _is_secret(rel) or not src.is_file() or not inside(src, repo_path):
            continue
        dst = staged / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    return staged


def docker_command(source: Path, container: str) -> List[str]:
    cmd = ["docker", "run", "--rm", "--name", container, *container_guard.network_args(), "-e", "CI=true", "-e", "YARN_IGNORE_PATH=1", *CACHE_ENV,
           "--mount", f"type=bind,src={source.resolve()},dst=/src,readonly", "-w", "/app"]
    for volume in CACHE_VOLUMES:
        cmd += ["-v", volume]
    return cmd + [image_for(source), "sh", "-c", check_script(source)]


def run(repo_path: Path) -> Tuple[bool, str]:
    """검사를 돌린다. (통과 여부, 실패 출력의 끝부분). 검사할 수 없으면 통과로 본다(CI가 확인한다)"""
    if not enabled() or not has_project(repo_path):
        return True, ""
    source = stage_source(repo_path)
    container = f"pixelcorp-check-{uuid.uuid4().hex[:12]}"
    try:
        try:
            cmd = docker_command(source, container)
        except ValueError as e:
            # 깨진 package.json은 코드 문제다: 수정 루프로 넘겨 모델이 고치게 한다
            return False, f"package.json을 읽지 못했습니다: {e}"
        except container_guard.GuardError as e:
            # 막지 못한 채 모델 코드를 돌리지 않는다. Docker 문제와 같이 건너뛰고 CI에 맡긴다
            logger.warning(f"푸시 전 검사를 건너뜁니다: {e}")
            return True, ""
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        # docker 클라이언트만 끝나고 컨테이너는 계속 돌 수 있어 이름으로 지운다
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, timeout=60)
        return False, f"푸시 전 검사가 {TIMEOUT_SECONDS}초 안에 끝나지 않았습니다(무한 대기하는 테스트나 감시 모드가 있는지 확인)."
    except OSError as e:
        logger.warning(f"푸시 전 검사를 실행하지 못했습니다(건너뜀): {e}")
        return True, ""
    finally:
        shutil.rmtree(source, ignore_errors=True)
    if result.returncode == 0:
        return True, ""
    output = (result.stdout or "") + (result.stderr or "")
    # Docker 자체 문제(데몬 꺼짐 등)는 코드 문제가 아니므로 건너뛴다
    if "Cannot connect to the Docker daemon" in output or "docker: Error response from daemon" in output:
        logger.warning(f"Docker를 쓸 수 없어 푸시 전 검사를 건너뜁니다: {output.strip()[:200]}")
        return True, ""
    return False, output[-REPORT_CHARS:]


# pnpm 11+는 설치 스크립트가 있는 의존성을 allowBuilds에 적지 않으면 설치를 실패시킨다(ERR_PNPM_IGNORED_BUILDS).
# 널리 쓰이는 빌드 도구만 허용하고, 그 밖은 false로 적어 스크립트 없이 건너뛰게 한다 (모르는 패키지의 스크립트를 돌리지 않게)
TRUSTED_BUILDS = {
    "esbuild", "@swc/core", "sharp", "@tailwindcss/oxide", "lightningcss", "unrs-resolver", "@parcel/watcher", "fsevents",
}
# pnpm 11에서 없어지고 allowBuilds로 바뀐 옛 설정 (모델이 옛 문서대로 쓰는 일이 많다)
_OBSOLETE_BUILD_KEYS = ("onlyBuiltDependencies", "onlyBuiltDependenciesFile", "neverBuiltDependencies",
                        "ignoredBuiltDependencies", "ignoreDepScripts")
_IGNORED_BUILDS = re.compile(r"Ignored build scripts:\s*(.+)")


def ignored_builds(report: str) -> List[str]:
    """검사 출력의 "Ignored build scripts: a@1.0, @s/b@2.0"에서 패키지 이름만 뽑는다"""
    m = _IGNORED_BUILDS.search(report)
    if not m:
        return []
    names = []
    for item in (x.strip() for x in m.group(1).split(",")):
        # 버전을 뗀다: "@scope/name@1.2.3" → "@scope/name", "esbuild@0.1" → "esbuild"
        name = item.rsplit("@", 1)[0] if item.count("@") > (1 if item.startswith("@") else 0) else item
        if name and name not in names:
            names.append(name)
    return names


def allow_builds(repo_path: Path, names: List[str]) -> bool:
    """pnpm-workspace.yaml의 allowBuilds에 패키지를 적는다(믿을 만한 빌드 도구는 true, 나머지는 false).
    옛 설정은 지운다. 바꾼 것이 있으면 True"""
    path = repo_path / "pnpm-workspace.yaml"
    original = path.read_text(encoding="utf-8") if path.exists() else ""
    kept, skipping = [], False
    for line in original.splitlines():
        if any(line.startswith(f"{key}:") for key in _OBSOLETE_BUILD_KEYS):
            skipping = True
            continue
        # 옛 설정의 하위 줄(들여쓴 줄, 목록 항목)은 함께 지운다
        if skipping and (line.startswith((" ", "\t", "-")) or not line.strip()):
            continue
        skipping = False
        kept.append(line)
    if not any(line.startswith("allowBuilds:") for line in kept):
        kept += ["allowBuilds:"]
    at = next(i for i, line in enumerate(kept) if line.startswith("allowBuilds:"))
    existing = "\n".join(kept)
    for name in names:
        if f"'{name}':" in existing or f'"{name}":' in existing or f"\n  {name}:" in existing:
            continue
        kept.insert(at + 1, f"  '{name}': {'true' if name in TRUSTED_BUILDS else 'false'}")
    text = "\n".join(kept).strip() + "\n"
    if text == original:
        return False
    path.write_text(text, encoding="utf-8")
    return True


def failed_step(report: str) -> str:
    """검사 출력에서 실패한 단계 이름 (마지막 "### 단계" 머리말)"""
    heads = re.findall(r"^### (.+)$", report, re.M)
    return heads[-1].strip() if heads else ""


def run_format(repo_path: Path) -> List[str]:
    """컨테이너 안에서 서식 정리(format 스크립트, 없으면 prettier --write .)를 돌리고 바뀐 파일만 작업 폴더로 가져온다.
    모델 코드를 맥에서 돌리지 않도록 깨끗한 사본에서 돌린다. 가져온 파일 목록을 돌려준다"""
    scripts = _scripts(repo_path)
    pkg = json.loads((repo_path / "package.json").read_text(encoding="utf-8"))
    pm = package_manager(repo_path)
    if "format" in scripts:
        fmt = f"{RUN[pm]} format"
    elif "prettier" in {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}:
        fmt = {"npm": "npx", "yarn": "yarn", "pnpm": "pnpm exec", "bun": "bunx"}[pm] + " prettier --write ."
    else:
        return []
    staged = stage_source(repo_path)
    container = f"pixelcorp-format-{uuid.uuid4().hex[:12]}"
    listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                            cwd=repo_path, capture_output=True, text=True, check=True).stdout
    try:
        try:
            network = container_guard.network_args()
        except container_guard.GuardError as e:
            logger.warning(f"서식 정리를 건너뜁니다: {e}")
            return []
        cmd = ["docker", "run", "--rm", "--name", container, *network, "-e", "CI=true", "-e", "YARN_IGNORE_PATH=1",
               "--mount", f"type=bind,src={staged.resolve()},dst=/app", "-w", "/app"]
        for volume in CACHE_VOLUMES:
            cmd += ["-v", volume]
        cmd += [image_for(repo_path), "sh", "-c", f"set -e; corepack enable >/dev/null 2>&1 || true; {INSTALL[pm]}; {fmt}"]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "rm", "-f", container], capture_output=True, timeout=60)
            return []
        if result.returncode != 0:
            logger.warning(f"서식 정리를 하지 못했습니다: {(result.stdout + result.stderr)[-300:]}")
            return []
        changed = []
        # 작업 폴더에 있던 파일 가운데 내용이 바뀐 것만 가져온다 (node_modules 등은 가져오지 않는다)
        for rel in filter(None, listed.split("\0")):
            src, dst = staged / rel, repo_path / rel
            # 컨테이너가 링크로 바꿔 놓은 파일은 가져오지 않는다
            if src.is_symlink() or not inside(src, staged) or not inside(dst, repo_path):
                continue
            if src.is_file() and dst.is_file() and src.read_bytes() != dst.read_bytes():
                dst.write_bytes(src.read_bytes())
                changed.append(rel)
        return changed
    finally:
        shutil.rmtree(staged, ignore_errors=True)


def fix_known_failure(repo_path: Path, report: str) -> str:
    """모델 없이 고칠 수 있는 검사 실패면 고치고 무엇을 했는지 돌려준다 (고칠 것이 없으면 빈 문자열)"""
    if "ERR_PNPM_IGNORED_BUILDS" in report:
        names = ignored_builds(report)
        if names and allow_builds(repo_path, names):
            return f"pnpm-workspace.yaml의 allowBuilds에 {', '.join(names)}를 적었습니다"
    # 서식 검사 실패는 서식 정리 도구로 고친다 (모델이 손으로 맞추기 어렵다)
    if "format" in failed_step(report) or "prettier" in failed_step(report):
        files = run_format(repo_path)
        if files:
            return f"서식을 정리했습니다({len(files)}개 파일)"
    return ""
