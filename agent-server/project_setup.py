"""
새 프로젝트 양식(기술 스택·서비스 개요·주요 기능·디자인 레퍼런스)으로 그 저장소의 AGENTS.md를 만든다.
틀은 templates/AGENTS.md이며, 모델 없이 양식 값을 그대로 채운다(같은 입력이면 같은 결과).
"""

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List

import onboarding
from workspace import commit_author

# 값 하나의 최대 길이와 목록 최대 개수 (양식은 사람이 입력하는 외부 값이므로 제한한다)
MAX_TEXT = 1000
MAX_ITEM = 200
MAX_ITEMS = 30

PACKAGE_MANAGERS = {"npm": "npm run", "pnpm": "pnpm", "yarn": "yarn", "bun": "bun run"}
# Java 빌드 도구 (Spring Boot일 때만, 패키지 매니저와 따로 고른다). 값은 (테스트, 전체 빌드) 명령
JAVA_BUILD = {"Gradle": ("./gradlew test", "./gradlew build"), "Maven": ("./mvnw test", "./mvnw verify")}

# 레파지토리 양식의 선택지 (2026-12-22 대표 결정). 모르는 값은 버린다
PROJECT_TYPES = {"frontend", "backend", "fullstack", "monorepo"}
TARGETS = {"responsive", "pc", "mobile"}
CHOICES = {
    "monorepo_tool": {"Turborepo", "Nx"},
    "frontend": {"React", "Next.js", "Vue"},
    "style": {"Tailwind CSS", "vanilla-extract", "Sass"},
    "state": {"TanStack Query", "Zustand", "Jotai", "Pinia"},
    "backend_framework": {"Spring Boot", "NestJS"},
    "baas": {"Supabase", "목 데이터(MSW)"},
    "db": {"PostgreSQL", "MySQL", "MongoDB"},
    "orm": {"Prisma", "Drizzle ORM", "Spring Data JPA", "MyBatis"},
    "build_tool": set(JAVA_BUILD),
    # 컴포넌트 문서 도구는 고를 때만 넣는다 (2026-12-22 대표 결정: 자동으로 넣으면 기반 설정이 길어진다)
    "component_docs": {"Storybook", "Histoire", "넣지 않음"},
}
# 유형마다 보이는 항목 (유형에 맞지 않는 값은 버린다)
_FRONT_FIELDS = {"frontend", "style", "state", "component_docs"}
_BACK_FIELDS = {"backend_framework", "db", "orm", "build_tool"}
TYPE_FIELDS = {
    # BaaS는 백엔드가 없는 프론트엔드 유형만 고른다 (2026-12-22 대표 결정: 풀스택·모노레포는 백엔드가 서버를 맡는다)
    "frontend": _FRONT_FIELDS | {"baas"},
    "backend": _BACK_FIELDS,
    "fullstack": _FRONT_FIELDS | _BACK_FIELDS,
    "monorepo": _FRONT_FIELDS | _BACK_FIELDS | {"monorepo_tool"},
}
JAVA_ORM = {"Spring Data JPA", "MyBatis"}
# 고르지 않으면 만들지 않는 칸과 화면 라벨 (화면 projectForm.ts missingChoices와 같은 순서·규칙)
REQUIRED_LABELS = {
    "monorepo_tool": "모노레포 도구", "frontend": "프론트엔드 프레임워크", "style": "스타일", "state": "상태 관리",
    "baas": "BaaS / 간이 서버", "backend_framework": "백엔드 프레임워크", "db": "DB", "orm": "ORM / 데이터 접근",
    "build_tool": "Java 빌드 도구",
}

# 컴포저블을 쓰는 프레임워크 (나머지는 커스텀 훅)
VUE_STACK = {"Vue"}
DEPLOY_TARGETS = {"Vercel", "Netlify", "Cloudflare Pages", "GitHub Pages"}
# 양식의 백엔드 묶음 (고르면 역할이 풀스택이 되고 ROADMAP에 API·DB 작업이 들어간다)
BACKEND_STACK = {"Next.js Route Handlers", "Supabase", "PostgreSQL", "MySQL", "MongoDB", "NestJS", "Spring Boot",
                 "Prisma", "Drizzle ORM", "Spring Data JPA", "MyBatis", "Auth.js", "Spring Security", "Spring Web"}
# 양식에서 고르지 않아도 함께 넣는 테스트·문서 도구
TEST_TOOLS = {"Vitest", "Playwright", "Storybook", "Histoire", "JUnit 5"}


def _clean(value: Any, limit: int) -> str:
    """한 줄 값으로 정리한다 (줄바꿈·앞뒤 공백 제거, 길이 제한)"""
    return " ".join(str(value or "").split())[:limit]


def _lines(value: Any) -> List[str]:
    """여러 줄 입력이나 목록을 항목 목록으로 바꾼다 (빈 줄 제외, 개수·길이 제한)"""
    items = value if isinstance(value, list) else str(value or "").splitlines()
    cleaned = [_clean(v, MAX_ITEM) for v in items]
    return [v for v in cleaned if v][:MAX_ITEMS]


# 키처럼 보이는 값(영문과 숫자가 섞인 20자 이상, 주소 경로의 일부가 아닌 것. `api_key=`·`?key=` 뒤의 값도 포함). 양식 값은 공개 저장소의 이슈·AGENTS.md에 들어가므로 지운다
_SECRET = re.compile(r"(?<![\w/.-])(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[\w-]{20,}(?![\w/.-])")
SECRET_REMOVED = "[키 삭제됨]"


def _apis(value: Any) -> List[str]:
    """외부 API 칸: 이름·문서 주소만 남기고 키처럼 보이는 값은 지운다"""
    items = value if isinstance(value, list) else str(value or "").splitlines()
    # 길이를 자르기 전에 지운다 (먼저 자르면 경계에 걸린 키의 앞부분이 남는다)
    return _lines([_SECRET.sub(SECRET_REMOVED, str(v)) for v in items])


@dataclass
class ProjectForm:
    """새 프로젝트 양식 값"""
    overview: str = ""
    stack: List[str] = field(default_factory=list)
    package_manager: str = "npm"
    features: List[str] = field(default_factory=list)
    design_refs: List[str] = field(default_factory=list)
    # 쓸 외부 API(이름·문서 주소). 키는 받지 않는다: 코드는 환경변수로 읽고 실제 키는 대표가 배포처·Secrets에 넣는다
    apis: List[str] = field(default_factory=list)
    # 레파지토리 양식: 프로젝트 유형·화면 대상과 고른 스택 값 (stack은 이 값들과 호환 도구로 만든다)
    project_type: str = "frontend"
    target: str = "responsive"
    choices: Dict[str, str] = field(default_factory=dict)

    @classmethod
    def parse(cls, data: Any) -> "ProjectForm":
        """요청 본문의 project 값을 검사해 양식으로 만든다 (모르는 값은 기본값)"""
        if not isinstance(data, dict):
            data = {}
        pm = data.get("package_manager")
        project_type = data.get("project_type") if data.get("project_type") in PROJECT_TYPES else "frontend"
        target = data.get("target") if data.get("target") in TARGETS else "responsive"
        # 유형에 맞는 항목의 알려진 값만 남긴다 (외부 입력)
        # 저장된 양식(계획 이슈 본문)은 고른 값이 choices 안에 있다: 다시 읽어도 같게 합친다
        source = {**(data.get("choices") if isinstance(data.get("choices"), dict) else {}), **data}
        # 옛 양식은 Gradle·Maven을 패키지 매니저 칸에서 골랐다: 빌드 도구로 옮긴다
        if pm in JAVA_BUILD and not source.get("build_tool"):
            source["build_tool"] = pm
        choices = {k: source[k] for k in TYPE_FIELDS[project_type] if source.get(k) in CHOICES.get(k, set())}
        # 백엔드 유형은 프레임워크를 고르지 않았으면 Spring Boot (2026-12-22 대표 결정, 화면 기본값과 같다)
        if project_type == "backend":
            choices.setdefault("backend_framework", "Spring Boot")
        _drop_mismatched(choices)
        # 빌드 도구는 Spring Boot일 때만 두고, 고르지 않았으면 Gradle
        if choices.get("backend_framework") == "Spring Boot":
            choices.setdefault("build_tool", "Gradle")
        else:
            choices.pop("build_tool", None)
        if project_type == "backend":
            target = "responsive"
        # 고른 값이 있으면 스택은 그 값과 호환 도구로 만든다 (옛 양식은 stack 목록을 그대로 쓴다)
        stack = _lines(data.get("stack"))
        if choices:
            # 고른 값과 호환 도구 뒤에 직접 적은 기타 스택을 붙인다
            base = _stack_of(choices, project_type)
            stack = (base + [s for s in stack if s not in base])[:MAX_ITEMS]
        # 언어는 TypeScript로 고정한다 (양식에서 고르지 않는다). 프레임워크 바로 뒤에 넣어 역할 설명이 "React, TypeScript …" 순이 되게 한다
        # Spring Boot 백엔드만인 프로젝트는 JS/TS 코드가 없어 넣지 않는다
        if "TypeScript" not in stack and not _java_only(project_type, choices):
            stack.insert(1 if stack else 0, "TypeScript")
            stack = stack[:MAX_ITEMS]
        return cls(
            overview=_clean(data.get("overview"), MAX_TEXT),
            stack=stack,
            package_manager=pm if pm in PACKAGE_MANAGERS else "npm",
            project_type=project_type,
            target=target,
            choices=choices,
            features=_lines(data.get("features")),
            # 화면이 없는 백엔드는 디자인 레퍼런스를 쓰지 않는다
            design_refs=[] if project_type == "backend" else _lines(data.get("design_refs")),
            apis=_apis(data.get("apis")),
        )


def missing_required(form: ProjectForm) -> List[str]:
    """고르지 않은 필수 칸의 라벨 (컴포넌트 문서는 기본 '넣지 않음'이 있어 빼고, 기본값이 채워진 칸은 비지 않는다)"""
    choices, fields = form.choices, TYPE_FIELDS[form.project_type]
    # Spring Boot + MongoDB는 서버가 Spring Data MongoDB를 넣어 ORM을 묻지 않는다
    no_orm = choices.get("backend_framework") == "Spring Boot" and choices.get("db") == "MongoDB"
    # 빌드 도구는 Spring Boot일 때만 있다 (parse가 Gradle을 기본으로 채운다)
    skip = {"component_docs", *({"orm"} if no_orm else set()),
            *(set() if choices.get("backend_framework") == "Spring Boot" else {"build_tool"})}
    return [label for key, label in REQUIRED_LABELS.items() if key in fields and key not in skip and not choices.get(key)]


def _drop_mismatched(choices: Dict[str, str]) -> None:
    """프레임워크·DB에 맞지 않는 값을 버린다 (화면 projectForm.ts와 같은 규칙):
    Zustand·Jotai는 React 계열, Pinia는 Vue 전용. ORM은 백엔드 언어에 맞는 것만, MongoDB면 Prisma만(Spring Boot는 Spring Data MongoDB라 묻지 않음)"""
    state, front = choices.get("state"), choices.get("frontend")
    if (state == "Pinia" and front != "Vue") or (state in ("Zustand", "Jotai") and front == "Vue"):
        choices.pop("state")
    # Histoire는 Vue 전용 컴포넌트 문서 도구다
    if choices.get("component_docs") == "Histoire" and front != "Vue":
        choices.pop("component_docs")
    orm, back, db = choices.get("orm"), choices.get("backend_framework"), choices.get("db")
    if orm:
        allowed = JAVA_ORM if back == "Spring Boot" else {"Prisma", "Drizzle ORM"}
        if db == "MongoDB":
            allowed = set() if back == "Spring Boot" else {"Prisma"}
        if orm not in allowed:
            choices.pop("orm")


def auto_tools(choices: Dict[str, str], project_type: str = "frontend") -> List[str]:
    """고른 스택에 맞춰 함께 넣는 호환 도구 (대표가 정한 규칙, docs/WORKFLOW.md "레파지토리 양식")"""
    tools: List[str] = []
    front, back = choices.get("frontend"), choices.get("backend_framework")
    if front:
        tools += ["Vitest", "Playwright"]
        if choices.get("component_docs") in ("Storybook", "Histoire"):
            tools.append(choices["component_docs"])
        if choices.get("baas") == "목 데이터(MSW)":
            tools.append("MSW")
    if back == "Spring Boot":
        # Spring Boot면 인증은 Auth.js 대신 Spring Security, 테스트·웹은 JUnit 5·Spring Web
        tools += ["Spring Security", "JUnit 5", "Spring Web"]
    elif project_type in ("fullstack", "monorepo") and (front == "Next.js" or back == "NestJS"):
        # JS/TS 풀스택이면 인증은 Auth.js
        tools.append("Auth.js")
    return tools


def _stack_of(choices: Dict[str, str], project_type: str) -> List[str]:
    """고른 값과 호환 도구로 스택 목록을 만든다 (언어는 TypeScript, Java는 Spring Boot일 때)"""
    order = ["frontend", "backend_framework", "monorepo_tool", "style", "state", "baas", "db", "orm", "build_tool"]
    stack = [choices[k] for k in order if choices.get(k)]
    if not _java_only(project_type, choices):
        stack.insert(1 if stack else 0, "TypeScript")
    if choices.get("backend_framework") == "Spring Boot":
        stack.append("Java")
    for tool in auto_tools(choices, project_type):
        if tool not in stack:
            stack.append(tool)
    return stack[:MAX_ITEMS]


def _java_only(project_type: str, choices: Dict[str, str]) -> bool:
    """Spring Boot 백엔드만인 프로젝트 (JS/TS 코드가 없다)"""
    return project_type == "backend" and choices.get("backend_framework") == "Spring Boot"


def uses_java(form: "ProjectForm") -> bool:
    """Java(Spring Boot) 코드가 있는 프로젝트"""
    return form.choices.get("backend_framework") == "Spring Boot"


def java_only(form: "ProjectForm") -> bool:
    return _java_only(form.project_type, form.choices)


def _bullets(items: List[str], empty: str) -> str:
    """5절 하위 목록 (비어 있으면 작업하면서 정한다는 안내)"""
    return "\n".join(f"  - {i}" for i in items) if items else f"  - {empty}"


def _test_commands(form: ProjectForm) -> str:
    """패키지 매니저와 고른 도구에 맞는 검사 명령 (Java가 있으면 빌드 도구 명령을, server/에 있으면 그 폴더에서)"""
    rows = []
    if uses_java(form):
        test, build = JAVA_BUILD[form.choices.get("build_tool", "Gradle")]
        prefix = "" if java_only(form) else "cd server && "
        rows = [("Java 테스트", f"{prefix}{test}"), ("Java 빌드", f"{prefix}{build}")]
        if java_only(form):
            return "\n".join(f"  - **{name}**: `{cmd}`" for name, cmd in rows)
    run = PACKAGE_MANAGERS[form.package_manager]
    rows = [("린트", f"{run} lint"), *rows]
    if "TypeScript" in form.stack:
        rows.append(("타입 체크", f"{run} typecheck"))
    if "Vitest" in form.stack:
        rows.append(("단위 테스트", f"{run} test"))
    if "Playwright" in form.stack:
        rows.append(("E2E 테스트", f"{run} test:e2e"))
    rows.append(("프로덕션 빌드", f"{run} build"))
    return "\n".join(f"  - **{name}**: `{cmd}`" for name, cmd in rows)


def render_agents_md(repo: str, form: ProjectForm) -> str:
    """양식 값으로 AGENTS.md를 만든다 (틀이 없으면 빈 문자열)"""
    template = onboarding.read_template("AGENTS.md")
    if not template:
        return ""

    stack = form.stack
    deploy = [s for s in stack if s in DEPLOY_TARGETS]
    tools = [s for s in stack if s in TEST_TOOLS or s == "MSW"]
    backend = [s for s in stack if s in BACKEND_STACK]
    main_stack = [s for s in stack if s not in DEPLOY_TARGETS and s not in BACKEND_STACK and s not in TEST_TOOLS and s != "MSW"]
    roles = {"frontend": "프론트엔드 개발자", "backend": "백엔드 개발자", "fullstack": "풀스택 개발자", "monorepo": "풀스택 개발자"}

    values: Dict[str, str] = {
        # 백엔드를 골랐으면 서버·DB까지 맡는 풀스택, 아니면 프론트엔드 개발자
        # 고른 유형으로 역할을 정한다 (옛 양식은 백엔드를 골랐으면 풀스택)
        "ROLE": roles[form.project_type] if form.choices else ("풀스택 개발자" if backend else "프론트엔드 개발자"),
        "PROJECT_TYPE": {"frontend": "프론트엔드", "backend": "백엔드", "fullstack": "풀스택", "monorepo": "모노레포"}[form.project_type],
        "TARGET": {"responsive": "반응형 웹 (데스크톱 1440·모바일 390 모두)", "pc": "PC Only (데스크톱만, 모바일 대응 안 함)",
                   "mobile": "Mobile Only (모바일만)"}[form.target] if form.project_type != "backend" else "화면 없음",
        "ROLE_STACK": ", ".join(main_stack[:4]) or "웹 프론트엔드",
        "GIT_NAME": commit_author()[0],
        "GIT_EMAIL": commit_author()[1],
        "REPO": repo,
        "STACK": ", ".join(main_stack) or "작업하면서 정합니다",
        # 백엔드가 없으면 서버가 필요한 기능을 목 데이터로 만든다고 분명히 적는다 (ROADMAP이 이 줄을 보고 작업을 나눈다)
        "BACKEND": ", ".join(backend) or "없음 (서버가 필요한 기능은 목 데이터로 만듭니다)",
        # Java만이면 빌드 도구, Java가 함께 있으면 둘 다
        "PACKAGE_MANAGER": (form.choices.get("build_tool", "Gradle") if java_only(form) else
                            f"{form.package_manager}, {form.choices.get('build_tool', 'Gradle')}(server/)" if uses_java(form)
                            else form.package_manager),
        # 린트·포맷은 어느 스택이든 두고, 고른 테스트 도구를 덧붙인다
        "QUALITY_TOOLS": ", ".join([*tools] if java_only(form) else [*tools, "ESLint", "Prettier"]),
        "TYPE_RULE": (
            "모든 코드는 엄격한 TypeScript 타입을 명시하며, **`any` 타입 사용을 절대 금지**합니다."
            if "TypeScript" in stack else
            "Java 타입을 분명히 적고 raw 타입·불필요한 형 변환을 쓰지 않으며, 외부 입력은 Bean Validation으로 검증합니다."
            if "Java" in stack else "함수 입력·출력의 형태를 JSDoc 등으로 분명히 적습니다."
        ),
        "REUSE_UNIT": "커스텀 컴포저블(`composables/`)" if any(s in VUE_STACK for s in stack) else "커스텀 훅(`hooks/`)",
        "OVERVIEW": form.overview or "작업하면서 정합니다",
        "FEATURES": _bullets(form.features, "작업하면서 정합니다"),
        "DESIGN_REFS": _bullets(form.design_refs, "없음"),
        "APIS": _bullets(form.apis, "없음"),
        "DEPLOY": ", ".join(deploy) or "미정",
        "TEST_COMMANDS": _test_commands(form),
    }
    for key, value in values.items():
        template = template.replace("{{" + key + "}}", value)
    return template
