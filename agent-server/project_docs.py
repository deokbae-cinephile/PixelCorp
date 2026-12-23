"""
새 프로젝트 기본 문서: 양식과 package.json만으로 정확히 만들 수 있는 문서는 모델 없이 서버가 만든다
(모델에게 맡기면 형식이 어긋나고 리뷰 지적이 많아져 시간이 오래 걸린다. 모델은 ROADMAP만 쓴다)

README.md, CHANGELOG.md(v0.1.0), CLAUDE.md(@AGENTS.md 한 줄), docs/DEVELOPMENT.md, docs/DEPLOYMENT.md
"""

import json
from datetime import date
from typing import Dict, List, Optional, Tuple

from project_setup import JAVA_BUILD, PACKAGE_MANAGERS, ProjectForm, java_only, uses_java

# 스크립트별 설명 (README·DEVELOPMENT의 명령 표)
_SCRIPT_NOTES = {
    "dev": "개발 서버 실행",
    "build": "배포용 빌드",
    "preview": "빌드 결과 미리 보기",
    "start": "빌드 결과 실행",
    "lint": "린트",
    "typecheck": "타입 검사",
    "test": "테스트",
}


def _scripts(package_json: Optional[str]) -> List[str]:
    try:
        return list(json.loads(package_json or "{}").get("scripts", {}))
    except ValueError:
        return []


def _java_commands(form: ProjectForm) -> List[Tuple[str, str]]:
    """Spring Boot 실행·테스트·빌드 명령과 설명 (풀스택·모노레포는 server/에서). Java가 없으면 빈 목록"""
    if not uses_java(form):
        return []
    tool = form.choices.get("build_tool", "Gradle")
    test, build = JAVA_BUILD[tool]
    folder = "" if java_only(form) else "cd server && "
    run = "./gradlew bootRun" if tool == "Gradle" else "./mvnw spring-boot:run"
    return [(folder + run, "서버 실행"), (folder + test, "서버 테스트"), (folder + build, "서버 테스트와 빌드")]


def _command_rows(form: ProjectForm, scripts: List[str]) -> str:
    pm, run = form.package_manager, PACKAGE_MANAGERS[form.package_manager]
    rows = [] if java_only(form) else [f"| `{pm} install` | 의존성 설치 |"]
    rows += [f"| `{run} {name}` | {_SCRIPT_NOTES.get(name, '스크립트')} |" for name in scripts]
    rows += [f"| `{command}` | {note} |" for command, note in _java_commands(form)]
    return "| 명령 | 설명 |\n| :--- | :--- |\n" + "\n".join(rows)


def _bullets(items: List[str], empty: str) -> str:
    return "\n".join(f"- {i}" for i in items) if items else f"- {empty}"


def base_docs(repo: str, form: ProjectForm, package_json: Optional[str], today: Optional[str] = None) -> Dict[str, str]:
    """경로 → 내용. 기본 문서 5종"""
    name = repo.split("/")[-1]
    today = today or date.today().isoformat()
    scripts = _scripts(package_json)
    pm = form.package_manager
    stack = ", ".join(form.stack) or "TypeScript"
    commands = _command_rows(form, scripts)
    run = PACKAGE_MANAGERS[pm]
    java, js = _java_commands(form), not java_only(form)
    # 실제로 있는 개발 실행 스크립트로 안내한다 (NestJS는 dev가 아니라 start:dev다)
    dev = next((name for name in ("dev", "start:dev", "start") if name in scripts), "")
    start = "\n".join([*([f"{pm} install"] if js else []), *([f"{run} {dev}"] if dev else []), *([java[0][0]] if java else [])])
    tool = form.choices.get("build_tool", "Gradle")
    managers = ", ".join([*([f"패키지 매니저: {pm}"] if js else []), *([f"Java 빌드 도구: {tool}"] if java else [])])
    needs = "\n".join([*([f"- Node.js 22 이상\n- {pm}"] if js else []), *(["- JDK 21"] if java else [])])
    # 버전을 적는 파일: Java만이면 package.json이 없다
    version_files = "`package.json`과 `CHANGELOG.md`" if js else "`CHANGELOG.md`"

    readme = f"""# {name}

{form.overview or "서비스 설명은 작업하면서 채웁니다."}

## 주요 기능
{_bullets(form.features, "작업하면서 정합니다")}

## 기술 스택
{stack} ({managers})

## 시작하기
```bash
{start}
```

{commands}

## 관련 문서
- [AGENTS.md](AGENTS.md): 프로젝트 규칙(에이전트·개발자 공통)
- [docs/ROADMAP.md](docs/ROADMAP.md): 전체 작업 계획
- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md): 개발 환경과 규칙
- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md): CI와 배포
- [CHANGELOG.md](CHANGELOG.md): 변경 기록
"""

    changelog = f"""# Changelog

이 프로젝트의 모든 주요 변경 사항은 이 파일에 기록됩니다.
형식은 [Keep a Changelog](https://keepachangelog.com/ko/1.1.0/)를 기반으로 하며, 버전 관리는 [Semantic Versioning](https://semver.org/lang/ko/)을 따릅니다.

## 0.1.0 - {today}

### 추가
- 프로젝트 시작: 개발 뼈대({stack}), CI, Dependabot·CodeRabbit 설정, 기본 문서
"""

    development = f"""# 개발 가이드

## 준비물
{needs}

## 명령
{commands}

## 규칙
- 프로젝트 규칙은 [AGENTS.md](../AGENTS.md)를 따릅니다(커밋 규칙, 버전, 테스트, 접근성 등).
- `main`에 직접 커밋하지 않고 작업 브랜치 → PR → CI 통과 → 병합 순서로 진행합니다.
- PR마다 {version_files}의 버전을 함께 올립니다.

## 인수인계
작업마다 새로 시작하는 개발 에이전트가 소스를 처음부터 다시 뒤지지 않도록, 작업을 끝낼 때마다 아래를 짧게 갱신합니다.
만든 것과 파일 위치, 정한 구조와 라이브러리 사용법, 다음 작업이 지킬 규칙·주의점, 남은 문제.

- (아직 없음: 첫 작업이 채웁니다)
"""

    checks = [f"`{run} {s}`" for s in ("lint", "typecheck", "test", "build") if s in scripts] + ([f"`{java[2][0]}`"] if java else [])
    deployment = f"""# 배포 가이드

## CI
`.github/workflows/ci.yml`이 PR과 `main` 푸시마다 의존성 설치 후 {", ".join(checks) or "빌드"}을(를) 실행합니다. CI가 통과한 PR만 병합합니다.

## 의존성 관리
- Dependabot 보안 경고·보안 업데이트가 켜져 있고, `.github/dependabot.yml`이 매주 업데이트 PR을 만듭니다(주 버전 업그레이드는 제외).
- 코드 리뷰는 CodeRabbit이 맡습니다(`.coderabbit.yaml`).

## 배포
실제 웹 배포는 아직 설정하지 않았습니다. 지금은 `main` 병합이 배포 단위이며, 병합하면 `CHANGELOG.md`의 버전으로 릴리스를 만듭니다.
"""

    return {
        "README.md": readme,
        "CHANGELOG.md": changelog,
        "CLAUDE.md": "@AGENTS.md\n",
        "docs/DEVELOPMENT.md": development,
        "docs/DEPLOYMENT.md": deployment,
    }
