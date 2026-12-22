"""
새 프로젝트 기본 문서: 양식과 package.json만으로 정확히 만들 수 있는 문서는 모델 없이 서버가 만든다
(모델에게 맡기면 형식이 어긋나고 리뷰 지적이 많아져 시간이 오래 걸린다. 모델은 ROADMAP만 쓴다)

README.md, CHANGELOG.md(v0.1.0), CLAUDE.md(@AGENTS.md 한 줄), docs/DEVELOPMENT.md, docs/DEPLOYMENT.md
"""

import json
from datetime import date
from typing import Dict, List, Optional

from project_setup import ProjectForm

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


def _run_prefix(pm: str) -> str:
    return {"npm": "npm run", "pnpm": "pnpm", "yarn": "yarn"}.get(pm, "npm run")


def _scripts(package_json: Optional[str]) -> List[str]:
    try:
        return list(json.loads(package_json or "{}").get("scripts", {}))
    except ValueError:
        return []


def _command_rows(pm: str, scripts: List[str]) -> str:
    run = _run_prefix(pm)
    rows = [f"| `{pm} install` | 의존성 설치 |"]
    rows += [f"| `{run} {name}` | {_SCRIPT_NOTES.get(name, '스크립트')} |" for name in scripts]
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
    commands = _command_rows(pm, scripts)
    run = _run_prefix(pm)

    readme = f"""# {name}

{form.overview or "서비스 설명은 작업하면서 채웁니다."}

## 주요 기능
{_bullets(form.features, "작업하면서 정합니다")}

## 기술 스택
{stack} (패키지 매니저: {pm})

## 시작하기
```bash
{pm} install
{run} dev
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
- Node.js 22 이상
- {pm}

## 명령
{commands}

## 규칙
- 프로젝트 규칙은 [AGENTS.md](../AGENTS.md)를 따릅니다(커밋 규칙, 버전, 테스트, 접근성 등).
- `main`에 직접 커밋하지 않고 작업 브랜치 → PR → CI 통과 → 병합 순서로 진행합니다.
- PR마다 `package.json`과 `CHANGELOG.md`의 버전을 함께 올립니다.

## 인수인계
작업마다 새로 시작하는 개발 에이전트가 소스를 처음부터 다시 뒤지지 않도록, 작업을 끝낼 때마다 아래를 짧게 갱신합니다.
만든 것과 파일 위치, 정한 구조와 라이브러리 사용법, 다음 작업이 지킬 규칙·주의점, 남은 문제.

- (아직 없음: 첫 작업이 채웁니다)
"""

    checks = [s for s in ("lint", "typecheck", "test", "build") if s in scripts]
    deployment = f"""# 배포 가이드

## CI
`.github/workflows/ci.yml`이 PR과 `main` 푸시마다 의존성 설치 후 {", ".join(f"`{run} {c}`" for c in checks) or "빌드"}을(를) 실행합니다. CI가 통과한 PR만 병합합니다.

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
