"""
새 프로젝트 개발 뼈대: 양식에서 고른 프레임워크로 공식 생성 도구를 서버가 직접 실행해 만든다 (모델에게 맡기지 않는다)

- React·Vue: create-vite (react-ts, vue-ts 템플릿)
- Next.js: create-next-app (App Router, TypeScript, ESLint, src/)
- Spring Boot: Spring Initializr (Java 21, v4.1.0). 백엔드 유형이면 맨 위, 풀스택·모노레포면 server/
그 뒤 고른 패키지 매니저로 설치해 잠금 파일을 만들고, 있는 스크립트만 도는 CI와 dependabot.yml(주 버전 제외)을 넣는다.
나머지 스택(상태 관리, 테스트 도구 등)은 ROADMAP 첫 작업에서 개발 에이전트가 붙인다.
"""

import glob
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import app_name
from logger import get_logger
from project_setup import ProjectForm, java_only, uses_java

logger = get_logger("scaffold")

# 생성 도구 실행·설치 제한 시간(초)
COMMAND_TIMEOUT = int(os.getenv("SCAFFOLD_TIMEOUT_SECONDS", "600"))
# 생성 결과에서 옮기지 않을 것: git 기록·설치물, 그리고 우리 양식으로 따로 만드는 AGENTS.md·CLAUDE.md(create-next-app이 자체 AGENTS.md를 만든다)
SKIP = {".git", "node_modules", "AGENTS.md", "CLAUDE.md"}
# 기본 브랜치 맨 위에 이 중 하나가 있으면 뼈대가 이미 있다 (JS/TS 또는 Java)
SCAFFOLD_FILES = ["package.json", "build.gradle", "build.gradle.kts", "pom.xml"]
# Java 뼈대 (2026-12-22 대표 결정: Java 21, 실행 이미지·CI와 같은 버전)
JAVA_VERSION = "21"
INITIALIZR_URL = os.getenv("SPRING_INITIALIZR_URL", "https://start.spring.io")
# 빌드 도구별 (Initializr 형식, CI 빌드 명령, setup-java 캐시·Dependabot 생태계 이름)
JAVA_TOOLS = {"Gradle": ("gradle-project", "./gradlew build", "gradle"), "Maven": ("maven-project", "./mvnw -B verify", "maven")}


def framework_of(form: ProjectForm) -> str:
    """양식의 스택에서 프레임워크 (Java만이면 Spring Boot, 없으면 React)"""
    if java_only(form):
        return "Spring Boot"
    for name in ("Next.js", "Vue", "React"):
        if name in form.stack:
            return name
    return "React"


# 외부 생성 도구에 넘기지 않는 환경변수 (workspace.py의 규칙과 같다)
_SECRET_ENV = re.compile(r"TOKEN|SECRET|PASSWORD|CREDENTIAL|API_KEY")


def _env() -> Dict[str, str]:
    """생성 도구가 쓸 환경: 서버가 launchd로 켜져 PATH에 node가 없을 수 있어 nvm의 node를 찾아 붙인다"""
    env = {k: v for k, v in os.environ.items() if not _SECRET_ENV.search(k)}
    if not shutil.which("npm", path=env.get("PATH")):
        candidates = sorted(glob.glob(os.path.expanduser("~/.nvm/versions/node/*/bin")))
        if candidates:
            env["PATH"] = f"{candidates[-1]}:{env.get('PATH', '')}"
    # 대화형 질문·텔레메트리를 끈다
    env.update({"CI": "1", "NEXT_TELEMETRY_DISABLED": "1", "npm_config_yes": "true"})
    return env


def _run(args: List[str], cwd: Path, env: Dict[str, str]) -> str:
    result = subprocess.run(args, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=COMMAND_TIMEOUT)
    if result.returncode != 0:
        tail = (result.stderr or result.stdout)[-800:]
        raise RuntimeError(f"명령 실패 ({' '.join(args[:4])}...): {tail}")
    return result.stdout


def java_dir(form: ProjectForm) -> Optional[str]:
    """Java 뼈대를 둘 폴더: 백엔드 유형은 맨 위(""), 풀스택·모노레포는 server (Java가 없으면 None)"""
    if not uses_java(form):
        return None
    return "" if java_only(form) else "server"


def _build_tool(form: ProjectForm) -> str:
    return form.choices.get("build_tool") if form.choices.get("build_tool") in JAVA_TOOLS else "Gradle"


def spring_dependencies(form: ProjectForm) -> List[str]:
    """Initializr 의존성: 웹·보안·검증은 늘, ORM·DB 드라이버는 고른 것. SQL DB면 H2를 함께 넣어
    DB 없이도 기본 테스트(contextLoads)가 돈다 (실제 DB 연결 설정은 2단계 작업이 한다)"""
    deps = ["web", "security", "validation"]
    db, orm = form.choices.get("db"), form.choices.get("orm")
    if db == "MongoDB":
        return deps + ["data-mongodb"]
    deps += {"Spring Data JPA": ["data-jpa"], "MyBatis": ["mybatis"]}.get(orm or "", [])
    deps += {"PostgreSQL": ["postgresql"], "MySQL": ["mysql"]}.get(db or "", [])
    if "data-jpa" in deps or "mybatis" in deps:
        deps.append("h2")
    return deps


def initializr_url(form: ProjectForm, boot_version: str = "") -> str:
    """Spring Initializr 뼈대 zip 주소 (비대화형, boot_version이 비면 Initializr 기본 버전)"""
    query = {
        "type": JAVA_TOOLS[_build_tool(form)][0], "language": "java", "javaVersion": JAVA_VERSION,
        "groupId": "com.example", "artifactId": "server", "name": "server", "packageName": "com.example.server",
        "dependencies": ",".join(spring_dependencies(form)),
    }
    if boot_version:
        query["bootVersion"] = boot_version
    return f"{INITIALIZR_URL}/starter.zip?{urllib.parse.urlencode(query)}"


def _download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=COMMAND_TIMEOUT) as response:
        return response.read()


def _boot_versions() -> List[str]:
    """Initializr가 고를 수 있는 Spring Boot 버전 (최신부터)"""
    request = urllib.request.Request(INITIALIZR_URL, headers={"Accept": "application/vnd.initializr.v2.2+json"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return [v["id"] for v in json.loads(response.read())["bootVersion"]["values"]]


def starter_zip(form: ProjectForm) -> bytes:
    """뼈대 zip을 받는다. 고른 의존성이 기본 Boot 버전과 맞지 않으면(400, 예: MyBatis와 Boot 4.2) 정식 버전을
    최신부터 차례로 시도한다 (SNAPSHOT은 쓰지 않는다)"""
    try:
        return _download(initializr_url(form))
    except urllib.error.HTTPError as e:
        if e.code != 400:
            raise
        error = e
    for version in [v for v in _boot_versions() if "SNAPSHOT" not in v]:
        try:
            return _download(initializr_url(form, version))
        except urllib.error.HTTPError as e:
            if e.code != 400:
                raise
            error = e
    raise RuntimeError(f"Spring Initializr가 고른 의존성({', '.join(spring_dependencies(form))})으로 뼈대를 만들지 못했습니다: {error}")


def _write_java(form: ProjectForm, dest: Path) -> List[str]:
    """Initializr zip을 dest에 푼다. zip은 실행 권한을 잃으므로 wrapper(gradlew·mvnw)에 다시 준다"""
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(starter_zip(form))) as archive:
        archive.extractall(dest)
        names = {n.split("/", 1)[0] for n in archive.namelist()}
    for wrapper in ("gradlew", "mvnw"):
        if (dest / wrapper).exists():
            (dest / wrapper).chmod(0o755)
    # Initializr 안내문은 저장소 문서와 겹쳐 지운다
    (dest / "HELP.md").unlink(missing_ok=True)
    return sorted(names - {"HELP.md"})


def generator_command(form: ProjectForm, target: str) -> List[str]:
    """유형·프레임워크별 공식 생성 명령 (비대화형). 백엔드(NestJS)는 Nest CLI, 모노레포는 create-turbo·create-nx-workspace,
    프론트엔드·풀스택은 고른 프론트엔드 프레임워크 (풀스택의 백엔드는 로드맵 2단계 작업이 만든다, 2026-12-22 대표 결정)"""
    pm = form.package_manager if form.package_manager in ("npm", "pnpm", "yarn", "bun") else "npm"
    if form.project_type == "backend":
        # Nest CLI는 bun을 고를 수 없어 npm으로 만든다
        return ["npx", "--yes", "@nestjs/cli@latest", "new", target, "--package-manager", pm if pm != "bun" else "npm",
                "--skip-git", "--skip-install", "--strict"]
    if form.project_type == "monorepo":
        if form.choices.get("monorepo_tool") == "Nx":
            return ["npx", "--yes", "create-nx-workspace@latest", target, "--preset=apps", "--nxCloud=skip",
                    f"--packageManager={pm}", "--skipGit", "--interactive=false"]
        return ["npx", "--yes", "create-turbo@latest", target, "--package-manager", pm, "--skip-install"]
    framework = framework_of(form)
    if framework == "Next.js":
        tailwind = "--tailwind" if "Tailwind CSS" in form.stack else "--no-tailwind"
        return [
            "npx", "--yes", "create-next-app@latest", target,
            "--ts", "--eslint", "--app", "--src-dir", tailwind, "--import-alias", "@/*",
            f"--use-{pm}", "--skip-install", "--disable-git", "--yes",
        ]
    template = "vue-ts" if framework == "Vue" else "react-ts"
    return ["npm", "create", "--yes", "vite@latest", target, "--", "--template", template, "--no-interactive", "--no-immediate"]


def install_command(pm: str) -> List[str]:
    return {"npm": ["npm", "install"], "yarn": ["yarn", "install"], "pnpm": ["pnpm", "install"], "bun": ["bun", "install"]}.get(pm, ["npm", "install"])


def ci_workflow(pm: str, pnpm_version: str = "", java: Optional[Tuple[str, str]] = None) -> str:
    """설치 → lint → typecheck → test → build → (server/에 package.json이 있으면 그 폴더도) → E2E CI. 스크립트는 --if-present로 늘 넣어 뼈대 뒤에 더한 것도 돈다.
    pm이 비면 Node 작업을 빼고, java=(폴더, 빌드 도구)면 Java 작업을 더한다"""
    # yarn(classic)·bun의 run에는 --if-present가 없어 npm run으로 돌린다 (node_modules/.bin을 똑같이 쓴다)
    run = "pnpm run --if-present" if pm == "pnpm" else "npm run --if-present"
    install = {"npm": "npm ci", "yarn": "yarn install --frozen-lockfile", "pnpm": "pnpm install --frozen-lockfile",
               "bun": "bun install --frozen-lockfile"}.get(pm, "npm ci")
    head = (
        f"# 새 프로젝트 기본 CI ({app_name.get()}가 만듦): 패키지에 있는 스크립트와 Java 빌드를 돌린다\n"
        "name: CI\n\n"
        # 문서만 바뀐 PR도 필수 검사가 돌아야 병합이 막히지 않으므로 paths-ignore를 두지 않는다
        "on:\n  pull_request:\n  push:\n    branches: [main]\n\n"
        "permissions:\n  contents: read\n\n"
        # 새 푸시가 오면 PR의 이전 실행만 취소한다 (main 병합 커밋 CI는 끝까지 돈다)
        "concurrency:\n  group: ci-${{ github.ref }}\n  cancel-in-progress: ${{ github.event_name == 'pull_request' }}\n\n"
        "jobs:\n"
    )
    jobs = ""
    if java:
        folder, tool = java
        _, build, cache = JAVA_TOOLS.get(tool, JAVA_TOOLS["Gradle"])
        workdir = f"        working-directory: {folder}\n" if folder else ""
        jobs += (
            "  java:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@v4\n"
            f"      - uses: actions/setup-java@v4\n        with:\n          distribution: temurin\n"
            f"          java-version: {JAVA_VERSION}\n          cache: {cache}\n"
            f"      - name: Java 빌드·테스트\n{workdir}        run: {build}\n"
        )
    if not pm:
        return head + jobs
    steps = []
    if pm == "bun":
        steps.append("      - uses: oven-sh/setup-bun@v2\n")
    if pm == "pnpm":
        steps.append(f"      - uses: pnpm/action-setup@v4\n        with:\n          version: {pnpm_version or 'latest'}\n")
    # setup-node의 cache는 npm·pnpm·yarn만 받는다 (bun을 주면 이 단계가 실패한다)
    cache = "" if pm == "bun" else f"          cache: {pm}\n"
    steps.append(f"      - uses: actions/setup-node@v4\n        with:\n          node-version: 22\n{cache}")
    steps.append(f"      - name: 의존성 설치\n        run: {install}\n")
    names = {"lint": "린트", "typecheck": "타입 검사", "test": "테스트", "build": "빌드"}
    for script in ("lint", "typecheck", "test", "build"):
        steps.append(f"      - name: {names[script]}\n        run: {run} {script}\n")
    # 풀스택 NestJS 서버는 2단계 작업이 server/에 만든다: 뼈대 때는 없으니 package.json이 생기면 그 폴더도 같은 순서로 돌린다
    server_steps = "".join(f"            {run} {script}\n" for script in ("lint", "typecheck", "test", "build"))
    steps.append(
        "      - name: 서버(server/) 검사\n        run: |\n"
        "          if [ -f server/package.json ]; then\n"
        f"            cd server\n            {install}\n{server_steps}"
        "          fi\n"
    )
    # E2E는 매 PR마다 돈다. test:e2e가 있을 때만 Playwright 브라우저를 깔고 돌린다
    steps.append(
        "      - name: E2E 테스트\n        run: |\n"
        "          if node -e \"process.exit(require('./package.json').scripts?.['test:e2e'] ? 0 : 1)\"; then\n"
        "            npx playwright install --with-deps chromium\n"
        f"            {run} test:e2e\n"
        "          fi\n"
    )
    return head + "  verify:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@v4\n" + "".join(steps) + jobs


_DEPENDABOT_PACKAGES = """  - package-ecosystem: "{eco}"
    directory: "{folder}"
    schedule:
      interval: "weekly"
    open-pull-requests-limit: 5
    ignore:
      - dependency-name: "*"
        update-types: ["version-update:semver-major"]
    groups:
      minor-and-patch:
        update-types: ["minor", "patch"]
"""


def dependabot_yml(npm: bool = True, java: Optional[Tuple[str, str]] = None) -> str:
    """Dependabot: 의존성(npm·gradle·maven)과 GitHub Actions 업데이트 PR. 주 버전 업그레이드는 대개 코드 수정이
    필요해 CI가 깨지므로 자동 PR을 만들지 않는다"""
    text = f"# Dependabot: 의존성·GitHub Actions 업데이트 PR을 자동으로 만든다 ({app_name.get()}가 만듦)\nversion: 2\nupdates:\n"
    if npm:
        text += _DEPENDABOT_PACKAGES.format(eco="npm", folder="/")
    if java:
        folder, tool = java
        text += _DEPENDABOT_PACKAGES.format(eco=JAVA_TOOLS.get(tool, JAVA_TOOLS["Gradle"])[2], folder="/" + folder)
    return text + """  - package-ecosystem: "github-actions"
    directory: "/"
    schedule:
      interval: "weekly"
    ignore:
      - dependency-name: "*"
        update-types: ["version-update:semver-major"]
"""


# CodeRabbit 설정: 한국어로 리뷰하고, 사소한 지적을 줄이며(chill), 잠금 파일·문서는 리뷰하지 않는다 (PR 감시 시간을 줄이려고)
def coderabbit_yml() -> str:
    """CodeRabbit 리뷰 설정 (맨 위 줄에 이 서비스 이름을 남긴다)"""
    return f"# CodeRabbit 리뷰 설정 ({app_name.get()}가 만듦)\n" + _CODERABBIT_BODY


_CODERABBIT_BODY = """language: "ko-KR"
reviews:
  profile: chill
  path_filters:
    - "!**/package-lock.json"
    - "!**/pnpm-lock.yaml"
    - "!**/yarn.lock"
    - "!**/*.md"
"""


def build_scaffold(repo_path: Path, form: ProjectForm) -> List[str]:
    """작업 폴더(저장소 클론)에 뼈대를 만든다. 쓴 최상위 항목 목록을 돌려준다"""
    env = _env()
    written: List[str] = []
    java = (java_dir(form), _build_tool(form)) if uses_java(form) else None
    js = not java_only(form)
    if js:
        written += _write_js(repo_path, form, env)
    if java:
        # 백엔드 유형은 맨 위에, 풀스택·모노레포는 server/에 둔다
        names = _write_java(form, repo_path / java[0] if java[0] else repo_path)
        written += [java[0]] if java[0] else names

    pnpm_version = ""
    if js:
        # 잠금 파일을 만든다 (CI가 고정 설치를 하도록). 설치물은 커밋하지 않는다
        _run(install_command(form.package_manager), repo_path, env)
        pnpm_version = _run(["pnpm", "--version"], repo_path, env).strip() if form.package_manager == "pnpm" else ""

    workflows = repo_path / ".github" / "workflows"
    workflows.mkdir(parents=True, exist_ok=True)
    (workflows / "ci.yml").write_text(ci_workflow(form.package_manager if js else "", pnpm_version, java), encoding="utf-8")
    (repo_path / ".github" / "dependabot.yml").write_text(dependabot_yml(npm=js, java=java), encoding="utf-8")
    (repo_path / ".coderabbit.yaml").write_text(coderabbit_yml(), encoding="utf-8")
    if js:
        gitignore = repo_path / ".gitignore"
        if "node_modules" not in (gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""):
            with open(gitignore, "a", encoding="utf-8") as f:
                f.write("\nnode_modules/\n")
        shutil.rmtree(repo_path / "node_modules", ignore_errors=True)
    return written + [".github", ".coderabbit.yaml"]


def _write_js(repo_path: Path, form: ProjectForm, env: Dict[str, str]) -> List[str]:
    """JS/TS 공식 생성 도구를 임시 폴더에서 돌려 결과를 저장소로 옮긴다"""
    with tempfile.TemporaryDirectory(prefix="ihd-scaffold-") as tmp:
        _run(generator_command(form, "app"), Path(tmp), env)
        generated = Path(tmp) / "app"
        if not (generated / "package.json").exists():
            raise RuntimeError("생성 도구가 package.json을 만들지 않았습니다")
        written = []
        for item in generated.iterdir():
            if item.name in SKIP:
                continue
            dest = repo_path / item.name
            if dest.is_dir():
                shutil.rmtree(dest)
            elif dest.exists():
                dest.unlink()
            (shutil.copytree if item.is_dir() else shutil.copy2)(item, dest)
            written.append(item.name)
    return written


def has_scaffold(build_file: Optional[str]) -> bool:
    """기본 브랜치의 뼈대 파일(SCAFFOLD_FILES 중 하나) 내용이 있으면 뼈대가 이미 있는 것으로 본다"""
    return bool(build_file and build_file.strip())
