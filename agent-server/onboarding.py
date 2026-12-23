"""
새 프로젝트 온보딩: 저장소에 AGENTS.md만 올리면 이슈 3개를 순서대로 만들어 문서 체계를 갖춘다.
  1. AGENTS.md를 읽고 질문 → 답변을 AGENTS.md "문답 기록"에 반영
  2. 문답을 바탕으로 docs/ROADMAP.md(WBS) 작성
  3. CHANGELOG/CLAUDE/DEPLOYMENT/DEVELOPMENT/README를 v0.1.0 기준으로 생성
틀 문서는 이 저장소의 templates/ 폴더(TEMPLATES_DIR로 바꿀 수 있음)에서 읽어 에이전트에게 전달한다.
"""

import os
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from task_types import has_header

# 이슈 본문 맨 위에 넣는 표식: 몇 번째 온보딩 이슈인지, 끝난 뒤 이어서 시작할 첫 이슈(parent)가 몇 번인지 서버가 알아보는 데 쓴다
MARKER_RE = re.compile(r"<!--\s*onboarding:(\d)(?:\s+parent:(\d+))?\s*-->")
LAST_STEP = 3

# v3.0.0 전의 서술형 문답 머리말: 이미 남은 코멘트도 문답 기록으로 옮길 수 있게 알아본다
# (지금 문답은 착수 단계의 객관식 질문·답변 코멘트다: kickoff.py)
OLD_QUESTION_HEADERS = ("## ❓ 프로젝트 질문", "## ❓ 온보딩 질문")
# 옛 방식에서 대표 답변은 '대기' 사유 코멘트로 남았다
OLD_ANSWER_HEADER = "## ↩️ 대기로 돌려보냈어요"
QNA_SECTION = "## 문답 기록"

# 3번 이슈가 만들 문서: 틀 이름 → 저장소 안 경로 (DEPLOYMENT·DEVELOPMENT는 docs/로 옮긴다)
DOC_PATHS: Dict[str, str] = {
    "CHANGELOG.md": "CHANGELOG.md",
    "CLAUDE.md": "CLAUDE.md",
    "DEPLOYMENT.md": "docs/DEPLOYMENT.md",
    "DEVELOPMENT.md": "docs/DEVELOPMENT.md",
    "README.md": "README.md",
}
# CLAUDE.md는 AGENTS.md를 불러오는 한 줄로 고정하고 이후 고치지 않는다
CLAUDE_MD = "@AGENTS.md\n"

_TITLES = {
    # 번호(1/3 등)는 넣지 않는다: 새 프로젝트 흐름은 문답(1)을 건너뛰어 "2/3"부터 보이면 헷갈린다. 차례는 본문 표식이 맡는다.
    # 접두사는 초기 세팅 이슈 모두 [프로젝트 설정]으로 통일한다 (계획 이슈와 같다)
    1: "[프로젝트 설정] 규칙 문답 (AGENTS.md)",
    2: "[프로젝트 설정] 전체 작업 계획 작성 (ROADMAP)",
    3: "[프로젝트 설정] 기본 문서 작성 (README 등 5종)",
}

_BODIES = {
    1: (
        "저장소 루트의 `AGENTS.md`를 정독하고, 이 프로젝트에 대해 궁금한 것이 있으면 질문하세요.\n\n"
        "- 개발자가 착수 단계에서 객관식으로 질문합니다(한 차례, 10문항까지). 카드는 답을 기다리는 동안 착수 칸에 있습니다.\n"
        "- 대표는 대시보드의 **착수 질문**에서 보기를 고르거나 직접 적어 답하세요. 물을 것이 없으면 바로 넘어갑니다.\n"
        "- 모든 문답은 `AGENTS.md`의 `## 문답 기록`에 추가합니다 (기존 내용은 고치지 않습니다).\n"
        "- 문답 기록 PR이 병합되면 자동으로 종료되고 다음 문서 작성으로 넘어갑니다."
    ),
    2: (
        "`AGENTS.md`(문답 기록 포함)를 바탕으로 프로젝트 전체 WBS를 만들어 `docs/ROADMAP.md`로 저장합니다.\n\n"
        "- 틀은 `templates/ROADMAP.md`(아래 첨부)의 **절과 표 형식만** 따릅니다. 틀의 예시 행, `<…>` 자리표시, `YYYY`는 그대로 두지 말고 이 프로젝트 내용으로 바꿉니다(기준 일자는 오늘). "
        "**화면이 있는 유형은 1단계에 AGENTS.md의 주요 기능마다 화면 작업**이, **백엔드 유형은 2단계에 주요 기능마다 기능 작업**이 있어야 합니다(서버가 확인하고, 빠지면 다시 쓰게 합니다).\n"
        "- 실제 웹 배포(Vercel·Netlify 등)는 아직 하지 않으므로 배포 작업은 넣지 않습니다(배포는 나중에 따로 계획).\n"
        "- **단계는 셋이고, `AGENTS.md`의 프로젝트 유형에 맞게 정합니다**(2026-12-22 대표 결정, 절 제목은 `### 1단계. …`·`### 2단계. …`·`### 3단계. …` 형식 그대로).\n"
        "  - **프론트엔드**: 1단계 프로토타입(기반 설정과 화면·흐름, 목 데이터) → 2단계 MVP(정해진 방향대로 화면 수정, **기능 구현**, 데이터 연결) → 3단계 고도화(성능·접근성·SEO·운영).\n"
        "  - **백엔드**: 1단계 API 설계와 기반(도메인 모델·DB 스키마·API 계약(OpenAPI)·헬스 체크·테스트 기반) → 2단계 핵심 기능(도메인 로직·인증·DB 연동·통합 테스트) → 3단계 운영 준비(성능·보안·관측성·배포 준비). 화면 작업은 넣지 않습니다.\n"
        "  - **풀스택**: 1단계 프로토타입(화면·흐름, 목 데이터) → 2단계 MVP(API·DB·인증 연결과 기능 구현, 화면 수정) → 3단계 고도화(성능·접근성·보안·운영).\n"
        "  - **모노레포**: 1단계 기반과 프로토타입(워크스페이스·공통 패키지(타입·UI)·앱 화면, 목 데이터) → 2단계 MVP(API 앱·공유 타입 연결과 기능 구현) → 3단계 고도화(빌드 캐시·성능·운영).\n"
        "- **프론트엔드 유형에는 백엔드 작업**(`@backend`, 틀의 '백엔드 기반' 행)을 넣지 않습니다(데이터는 외부 API나 목 데이터로). "
        "풀스택·모노레포는 1단계에 백엔드 작업을 넣지 않고 2단계에 `@backend` 담당으로 두며, 공수(MD)에 서버 작업 시간도 넣습니다. "
        "1단계의 데이터는 목 데이터로 만들되 **한 곳**(예: `src/lib/data/`)에서만 읽고 실제 데이터와 같은 타입으로 둡니다(2단계에서 그 한 곳만 실제 API로 바꿉니다).\n"
        "- 백엔드가 Spring Boot면 서버가 만든 Java 뼈대(백엔드 유형은 저장소 맨 위, 풀스택·모노레포는 `server/`)가 이미 있으니 새로 만들지 말고 그 위에 작업을 계획합니다. 풀스택·모노레포의 NestJS 서버도 `server/` 폴더에 만듭니다(서버가 그 폴더를 검사·CI에 넣습니다).\n"
        "- `AGENTS.md`의 **화면 대상**이 PC Only면 데스크톱 화면만, Mobile Only면 모바일 화면만 계획합니다(다른 크기 대응 작업을 넣지 않습니다).\n"
        "- 작업은 굵게 묶습니다. 각 작업은 이슈 하나가 되어 차례로 진행되고, 작업마다 PR·CI·리뷰에 고정 시간이 들기 때문입니다.\n"
        "  - 개발 환경·설정은 **두 작업**으로 나눠 각각 약 20~30분에 끝나게 합니다(한 작업에 모든 도구를 넣으면 40분 제한을 넘습니다): "
        "**\"프로젝트 기반 설정 1: 린트·포맷·단위 테스트·CI·환경변수\"**, "
        "**\"프로젝트 기반 설정 2: 화면 테스트(Playwright)·목 데이터(MSW)\"**(AGENTS.md 스택에 Storybook이나 Histoire가 있으면 여기에 함께). "
        "스택에 없는 도구는 넣지 않습니다.\n"
        "  - 디자인 기준은 준비 단계에서 `docs/DESIGN.md`로 이미 정했습니다. 디자인을 정하는 작업은 넣지 않습니다"
        "(서버가 DESIGN.md를 코드의 토큰·공통 컴포넌트로 옮기는 작업을 맨 앞에 넣습니다).\n"
        "  - 백엔드 기반(DB 스키마·인증·API 뼈대)은 **하나**로 묶습니다.\n"
        "  - 화면·기능은 AGENTS.md의 주요 기능 하나 단위(그 기능의 화면·컴포넌트·상태·테스트 포함)로 둡니다.\n"
        "  - **화면은 영역 2~3개로 나눠** 작업 하나가 약 20~30분에 끝나게 합니다(예: 메인 화면 → \"메인: 헤더·배너\", \"메인: 카테고리 목록\"). "
        "화면 둘을 한 작업에 넣지 않습니다(wavve-copy 측정: 화면 하나 작업이 38분~1시간 45분 걸렸다).\n"
        "  - 헤더·내비게이션·푸터처럼 **모든 화면의 공통 영역은 첫 화면 작업**에 넣습니다(wavve-copy: 헤더가 마지막 작업에 들어가 끝내 화면에 없었다).\n"
        "- **1단계를 먼저 뽑습니다.** 화면이 있는 유형은 1단계에 기반 설정과 핵심 사용자 흐름이 브라우저에서 끝까지 보이는 데 꼭 필요한 화면 작업만 넣습니다. 서버는 1단계부터 작업 이슈로 만들고, "
        "한 단계가 끝나면 다음 단계 작업을 자동으로 이어서 만듭니다.\n"
        "  - **단계마다 작업은 15개**를 넘기지 않고, 2·3단계 작업도 1단계처럼 작업 하나가 약 20~30분에 끝나게 나눕니다. 화면이 아닌 설정·기반 작업은 굵게 묶습니다(작업마다 문서 읽기·검사·PR·CI에 고정 시간이 든다).\n"
        "- 이 문서는 작업이 진행될 때 계속 업데이트합니다.\n"
        "- PR이 병합되면 자동으로 종료되고 다음 문서 작성으로 넘어갑니다."
    ),
    3: (
        "`CHANGELOG.md`, `CLAUDE.md`, `docs/DEPLOYMENT.md`, `docs/DEVELOPMENT.md`, `README.md`를 `v0.1.0` 기준으로 생성합니다.\n\n"
        "- **이미 있는 문서는 고치지 않고** 없는 것만 만듭니다.\n"
        "- 틀은 아래 첨부 문서를 그대로 따르고, 내용만 이 프로젝트에 맞게 채웁니다.\n"
        "- `CLAUDE.md`는 `@AGENTS.md` 한 줄로 고정하고 이후 고치지 않습니다.\n"
        "- `DEPLOYMENT.md`, `DEVELOPMENT.md`는 `docs/`에 둡니다. 경로가 바뀌므로 `README.md`의 링크도 맞춥니다.\n"
        "- PR이 병합되면 자동으로 종료됩니다."
    ),
}


# AGENTS.md "- **기능**:" 아래 목록 (templates/AGENTS.md 5절)
_FEATURES = re.compile(r"^\s*-\s*\*\*기능\*\*:?\s*\n((?:[ \t]+-[^\n]*\n?)+)", re.M)
# 틀(templates/ROADMAP.md)에서 그대로 남으면 안 되는 자리표시 문구
_TEMPLATE_LEFTOVERS = ("YYYY", "예시입니다", "<주요 기능", "[████░░░░░░] 40%")
# 기능 이름에 흔해서 작업에 있는지 가르는 데 쓰지 않는 낱말
_GENERIC_WORDS = {"영화", "화면", "기능", "페이지", "서비스", "보기", "관리"}


def features_of(agents_md: str) -> List[str]:
    """AGENTS.md의 주요 기능 목록 (없거나 '작업하면서 정합니다'면 빈 목록)"""
    m = _FEATURES.search(agents_md or "")
    items = [line.strip()[1:].strip() for line in m.group(1).splitlines() if line.strip().startswith("-")] if m else []
    return [i for i in items if i and "정합니다" not in i]


def roadmap_problems(roadmap: str, agents_md: str) -> List[str]:
    """ROADMAP이 틀을 베꼈거나 주요 기능 작업이 없으면 고칠 점 목록 (wavve-copy-7: 틀 예시 행만 남아 1단계가 메인 화면뿐이었다).
    화면이 있는 유형은 1단계에 화면 작업이, 백엔드 유형은 어느 단계든 기능 작업이 있어야 한다"""
    import project_flow

    problems = [f"틀의 자리표시 문구 `{w}`가 남아 있어요. 이 프로젝트의 값으로 바꾸거나 지우세요."
                for w in _TEMPLATE_LEFTOVERS if w in (roadmap or "")]
    m = re.search(r"^#{2,4}\s*1단계.*?(?=^#{2,4}\s*2단계|\Z)", roadmap or "", re.M | re.S)
    # 백엔드의 기능은 2단계에 있다: 1단계부터 끝까지 본다
    backend = project_flow.SCREENLESS_MARK in (agents_md or "")
    text = (roadmap[m.start():] if backend else m.group(0)) if m else ""
    if not project_flow.plan_items(roadmap or "", backend=True):
        problems.append("1단계 절(`### 1단계. …`)에서 작업을 읽지 못했어요. 틀과 같은 작업 표로 적으세요.")
    for feature in features_of(agents_md):
        words = [w for w in re.split(r"[\s·/,()]+", feature) if len(w) >= 2 and w not in _GENERIC_WORDS]
        if words and not any(w in text for w in words):
            problems.append(f"주요 기능 '{feature}' 작업이 없어요. 이 기능 작업을 2단계에 넣으세요." if backend else
                            f"1단계에 주요 기능 '{feature}' 작업이 없어요. 이 기능의 화면 작업을 1단계에 넣으세요.")
    return problems


def issue_spec(step: int, parent: int = 0) -> Dict[str, str]:
    """온보딩 n번 이슈의 제목과 본문 (본문 맨 위에 표식 포함). parent는 온보딩이 끝나면 시작할 첫 이슈 번호"""
    marker = f"<!-- onboarding:{step} parent:{parent} -->" if parent else f"<!-- onboarding:{step} -->"
    note = f"\n\n프로젝트 문서 작성이 모두 끝나면 #{parent}을(를) 자동으로 이어서 진행합니다." if parent else ""
    return {"title": _TITLES[step], "body": f"{marker}\n{_BODIES[step]}{note}"}


def parent_of(body: Optional[str]) -> int:
    """온보딩이 끝나면 이어서 시작할 첫 이슈 번호 (없으면 0)"""
    m = MARKER_RE.search(body or "")
    return int(m.group(2)) if m and m.group(2) else 0


def step_of(body: Optional[str]) -> int:
    """이슈 본문이 온보딩 이슈면 단계 번호(1~3), 아니면 0"""
    m = MARKER_RE.search(body or "")
    return int(m.group(1)) if m else 0


def next_step(body: Optional[str]) -> int:
    """이 온보딩 이슈가 끝난 뒤 이어서 만들 단계 번호 (없으면 0)"""
    step = step_of(body)
    return step + 1 if 0 < step < LAST_STEP else 0


def step_docs(step: int) -> List[str]:
    """이 온보딩 단계가 새로 만드는 문서 경로 (문답 단계는 없음)"""
    return {2: ["docs/ROADMAP.md"], 3: list(DOC_PATHS.values())}.get(step, [])


def templates_dir() -> Path:
    return Path(os.getenv("TEMPLATES_DIR") or Path(__file__).resolve().parent.parent / "templates")


def read_template(name: str) -> str:
    """틀 문서 하나를 읽는다 (없으면 빈 문자열)"""
    try:
        return (templates_dir() / name).read_text(encoding="utf-8")
    except OSError:
        return ""


def templates_text(step: int, skip: Iterable[str] = ()) -> str:
    """2·3번 이슈에서 개발 에이전트에게 보여 줄 틀 문서 모음. skip: 저장소에 이미 있어 만들지 않는 문서의 경로"""
    names: List[str] = ["ROADMAP.md"] if step == 2 else [n for n, path in DOC_PATHS.items() if n != "CLAUDE.md" and path not in skip]
    parts = []
    for name in names:
        text = read_template(name)
        if text:
            parts.append(f"=== 틀: templates/{name} ===\n{text}\n=== 틀 끝 ===")
    return "\n\n".join(parts)


def build_qna_record(comments: List[Dict[str, str]]) -> str:
    """이슈 코멘트에서 문답을 모아 AGENTS.md에 덧붙일 기록을 만든다 (모델 없이 그대로 옮긴다).
    착수 단계의 답변 코멘트는 질문과 답이 이미 짝지어 있어 그대로 쓰고, 옛 서술형 문답은 질문·답변을 차례로 옮긴다"""
    import kickoff

    lines: List[str] = []
    for c in comments:
        body = (c.get("body") or "").strip()
        old = next((h for h in OLD_QUESTION_HEADERS if body.startswith(h)), "")
        if old:
            lines.append("**질문**\n" + body[len(old):].strip())
        elif has_header(body, OLD_ANSWER_HEADER) and "**사유:**" in body:
            lines.append("**답변**\n" + body.split("**사유:**", 1)[1].strip())
    answers = kickoff.answers_text(comments)
    if answers:
        lines.append(answers)
    return "\n\n".join(lines)


def append_qna(agents_md: str, record: str, date: str) -> str:
    """AGENTS.md 맨 끝 `## 문답 기록`에 이번 문답을 덧붙인다 (기존 내용은 그대로, 섹션이 없으면 만든다)"""
    base = agents_md.rstrip("\n")
    if QNA_SECTION not in base:
        base += f"\n\n{QNA_SECTION}\n"
    return f"{base}\n\n### {date}\n\n{record}\n"
