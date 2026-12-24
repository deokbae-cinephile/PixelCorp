"""
디자인 기준 작성: qwen이 브라우저로 디자인 레퍼런스를 직접 열어 전체 레이아웃을 캡처하고 구조를 분석해
docs/DESIGN.md를 쓴다 (v2.0.0, docs/WORKFLOW.md "새 프로젝트 자동 진행").

개발자(.env의 개발자 모델)가 새 프로젝트 준비 단계에서 직접 본다 (v2.0.0: 에이전트는 개발자 하나).
화면 작업에서 레퍼런스를 다시 보는 일은 개발 에이전트가 같은 캡처 순서(reference_steps)로 직접 한다.
모델이 파일을 안 쓰고 답변으로만 결과를 내도 agent_runner가 마지막 답변을 결과로 받는다.
"""

import os
import re
import subprocess
import threading
from pathlib import Path
from typing import List, Optional

import agent_runner
from agents.base import BaseAgent
from logger import get_logger
from workspace import WorkspaceManager

logger = get_logger("design_doc")

DESIGN_PATH = "docs/DESIGN.md"

# 모든 지시 맨 앞·맨 끝에 둔다 (모델이 한국어 지시에도 영어로 답한 적이 있다)
_KOREAN = "중요: 모든 글은 한국어로 씁니다. 영어 문장으로 쓰지 마세요(색 값·코드·고유명사만 원문)."


def reference_steps(refs: List[str], target: str = "responsive") -> str:
    """디자인 레퍼런스를 직접 열어 전체 레이아웃을 캡처하고 구조를 분석하는 순서 (디자인 기준 작성과 화면 작업이 함께 쓴다).
    캡처는 /task/shots/ 아래에 저장되고, 모델이 상대 경로로 못 찾은 적이 있어 절대 경로로 열게 한다.
    화면 대상(target)이 PC Only·Mobile Only면 그 크기로만 찍게 한다"""
    if not refs:
        return ""
    steps = [
        "browser_resize로 창을 " + ("390x844(모바일)" if target == "mobile" else "1440x900") + "으로 맞춥니다.",
        "browser_navigate로 주소를 엽니다.",
        # 스크롤하지 않고 찍어 아래 목록이 빈 채로 찍혔다 (지연 로딩)
        "browser_evaluate로 페이지를 **끝까지** 천천히 스크롤해(예: 화면 높이만큼 내리고 0.3초 기다리기를 반복) 아래 목록·그림을 모두 불러온 뒤 맨 위로 돌아옵니다.",
        "browser_take_screenshot을 fullPage로 찍어 첫 화면부터 푸터까지 **전체 레이아웃**을 남기고, 저장된 이미지(/task/shots/ 아래 절대 경로)를 Read로 열어 직접 봅니다.",
        *(["browser_resize로 390x844(모바일)로 바꿔 같은 방법으로 다시 찍어 봅니다."] if target == "responsive" else []),
        "캡처를 보고 구조를 분석합니다: 영역 배치(첫 화면부터 푸터까지 위에서 아래, 왼쪽에서 오른쪽 순서와 대략의 비율), 배경 처리, 주요 색(16진수 값), "
        "글꼴 계열과 굵기·크기 단계, 둥근 정도·테두리·그림자, 핵심 요소(이 사이트를 알아보게 하는 것 3가지 이상)"
        + (", 모바일에서 바뀌는 점." if target == "responsive" else "."),
    ]
    ref_lines = "\n".join(f"- {r}" for r in refs)
    return "\n".join([
        f"디자인 레퍼런스:\n{ref_lines}",
        "브라우저 도구로 레퍼런스를 직접 보세요. 주소마다 순서:",
        *(f"{n}. {step}" for n, step in enumerate(steps, 1)),
        "레퍼런스의 로고·이미지·문구를 그대로 가져오지 말고, 구조와 시각 언어를 이 프로젝트의 내용으로 옮기세요.",
    ])


def model() -> str:
    # 디자인 기준(DESIGN.md)도 개발자가 쓴다 (.env의 개발자 모델)
    import settings
    return settings.model_for("developer")


def design_doc_task(refs: List[str], reference_values: str = "", target: str = "responsive") -> str:
    """프로젝트 준비: 레퍼런스를 캡처·분석해 DESIGN.md를 쓰게 하는 지시.
    reference_values: 서버가 브라우저로 직접 뽑은 레퍼런스 값 (모델이 다른 색으로 바꾸지 않게 그대로 쓰게 한다)"""
    fixed = (
        "## 서버가 레퍼런스에서 직접 뽑은 값 (그대로 쓰세요)\n"
        "아래 값은 `docs/design/reference.json`에도 저장되며 이후 작업이 바꾸지 못합니다. DESIGN.md의 색·글꼴·헤더·영역 배치는 이 값을 그대로 적고, "
        "다른 색으로 바꾸거나 새 색을 브랜드 색으로 정하지 마세요.\n"
        # 모델이 reference.json을 다시 만들어 작성이 30분을 넘겼다
        f"`reference.json`은 서버가 저장하니 만들지 마세요. 파일은 `{DESIGN_PATH}` 하나만 씁니다.\n" + reference_values
    ) if reference_values else ""
    return "\n\n".join(part for part in [
        _KOREAN,
        "당신은 이 프로젝트의 개발자이고, 지금은 개발 전에 디자인 기준을 정합니다. 먼저 AGENTS.md를 읽어 서비스와 기능을 파악하세요.",
        reference_steps(refs, target) or "디자인 레퍼런스가 없습니다. AGENTS.md의 서비스 성격에 맞게 정하세요.",
        fixed,
        # 레퍼런스는 화면 끝까지 쓰는데 고정 폭으로 옮겨 달라 보였다 → 레이아웃 방식을 값으로 판단해 적게 한다 (2026-12-22 대표 결정)
        ("레퍼런스가 **풀페이지**(배너·목록 같은 영역이 뷰포트 전체 폭을 쓰고 좌우 여백만 둠)인지, **고정 폭**(가운데 max-width 컨테이너)인지 판단하세요. "
         # 한 폭에서만 재면 넓은 고정 폭과 풀페이지를 구분하지 못한다 → 창 폭을 바꿔 영역 폭이 따라 늘어나는지 본다 (2026-12-22 대표 결정)
         "browser_resize로 창 폭을 1280, 1920, 2560px로 바꿔 가며, 폭마다 browser_evaluate로 주요 영역(헤더·첫 배너·목록)의 폭과 왼쪽 위치를 window.innerWidth와 함께 잽니다. "
         # 늘어나기만 해서는 '75% + max-width' 같은 고정 폭을 풀페이지로 잘못 본다 → 창 폭과 같은지와 max-width를 함께 본다
         "모든 창 폭에서 영역 폭이 창 폭과 거의 같고(좌우 여백만 뺀 값) getComputedStyle로 본 max-width가 none이면 풀페이지입니다. "
         "어느 폭에서 영역 폭이 멈추거나 max-width가 있으면 그 값이 최대 폭인 고정 폭입니다. "
         "아래쪽 영역 구성까지 한눈에 보려면 browser_evaluate로 document.body.style.zoom을 0.5로 낮춰 스크린샷 한 장을 더 찍고 1로 되돌립니다(재는 값은 zoom 1에서). "
         "다 재면 창 폭을 1440px로 되돌립니다. "
         # 모바일 화면만 만들면 넓은 창에서 잴 것이 없다
         if refs and target != "mobile" else
         # 레퍼런스가 없으면 잴 화면이 없으므로 서비스 성격에 맞게 정하게 한다
         "레이아웃 방식(풀페이지: 영역이 뷰포트 전체 폭 / 고정 폭: 가운데 max-width 컨테이너)을 서비스 성격에 맞게 정하세요. ")
        + "DESIGN.md의 레이아웃 구조 절 맨 앞에 '레이아웃 방식: 풀페이지(뷰포트 전체 폭, 좌우 여백 N px)' 또는 '고정 폭(최대 N px, 가운데 정렬)'을 "
        + {"pc": "데스크톱 기준으로", "mobile": "모바일(폭 390px) 기준으로"}.get(target, "데스크톱·모바일 각각") + " 적으세요.",
        # 값을 뽑는 browser_evaluate를 13번, 클릭까지 하며 25분이 걸렸다 → 필요한 만큼만 보게 한다 (2026-12-18 대표 결정)
        "브라우저는 꼭 필요한 만큼만 씁니다: 스크린샷은 주소마다 "
        + {"pc": "데스크톱 1장", "mobile": "모바일 1장"}.get(target, "데스크톱·모바일 1장씩") + "(레이아웃 판단용 축소 화면 1장은 따로), "
        + ("위에 적힌 값은 다시 뽑지 않고, 거기에 없는 값(간격, 글꼴 굵기·크기, 모바일 값)만 browser_evaluate 한두 번으로 뽑고, " if reference_values
           else "색·글꼴·간격 값은 browser_evaluate 한두 번으로 한꺼번에 뽑고, ")
        + "클릭으로 다른 화면에 가지 않습니다(같은 페이지를 끝까지 스크롤하는 것은 합니다).",
        # 기준이 "Inter Bold 혹은 Display font"처럼 일반론에 머물러 화면이 레퍼런스와 달라졌다 → 값으로 적게 한다
        f"분석한 것을 바탕으로 `{DESIGN_PATH}`를 작성하세요(파일 쓰기 도구로 저장). 절: 분위기, 레이아웃 구조(영역 배치와 비율, 데스크톱·모바일. "
        "영역 배치 표는 첫 화면부터 푸터까지 영역을 하나씩 적고 '5~n'처럼 뭉뚱그리지 않습니다. 같은 모양이 반복되면 행마다 제목·높이·이미지 수를 적거나 '× 개수'로 적습니다), "
        "색(16진수 값과 용도, 레퍼런스에서 뽑은 값), 글꼴(계열·굵기·크기 단계), 간격 단계, 주요 컴포넌트 모양(버튼·입력·카드·내비게이션), "
        "레퍼런스의 핵심 요소와 이 프로젝트에서 옮기는 방법, 모션, 접근성(대비 4.5:1 이상, 초점 표시). 일반론 대신 값으로 적고, 표 위주로 짧게(200줄 안쪽) 씁니다.",
        "코드는 고치지 말고, git commit과 push는 하지 마세요.",
        "끝나면 마지막 답변으로 DESIGN.md 전체 내용을 그대로 출력하세요.",
        _KOREAN,
    ] if part)


# 디자인 기준 작성 전용 클론 (개발자의 작업 폴더와 따로 둔다: 앞 작업의 PR 수정과 겹칠 수 있다)
_workspace = WorkspaceManager(root=os.getenv("DESIGNER_WORKSPACE_ROOT") or str(WorkspaceManager().root.parent / "workspaces-designer"))
# 한 번에 하나 (같은 클론을 쓰고, LM Studio도 한 번에 하나를 처리한다)
_lock = threading.Lock()


def _reset(repo_path: Path) -> None:
    """남긴 변경을 지운다 (결과는 이미 읽었고, 커밋은 서버가 API로 한다)"""
    subprocess.run(["git", "checkout", "-f", "--", "."], cwd=repo_path, capture_output=True)
    subprocess.run(["git", "clean", "-fdq"], cwd=repo_path, capture_output=True)


def _run(repo: str, task: str) -> agent_runner.RunResult:
    """전용 클론을 기본 브랜치 최신으로 맞추고 브라우저 이미지에서 OpenCode로 돌린다"""
    owner, name = repo.split("/", 1)
    with _lock:
        path = _workspace.ensure_repo(owner, name, os.getenv("GITHUB_TOKEN", ""))
        _reset(path)
        try:
            result = agent_runner.run(path, task, model(), role="design-doc")
            doc = path / DESIGN_PATH
            # DESIGN.md를 파일로 썼으면 그 내용을 결과로 쓴다 (지우기 전에 읽는다)
            if DESIGN_PATH in result.changed and doc.is_file():
                result.result = doc.read_text(encoding="utf-8")
            return result
        finally:
            _reset(path)


# 도구를 실제로 부르지 않고 호출을 글로 흉내 낸 흔적 (이 글이 그대로 DESIGN.md가 됐다)
_FAKE_TOOL = re.compile(r"<(?:playwright_browser_\w+|read|write|edit|bash|thought|system-update)\b", re.I)


def usable(text: str) -> bool:
    """결과로 쓸 수 있는 글인지: 도구 호출 흉내가 없고 마크다운 제목이 있다"""
    return bool(text) and not _FAKE_TOOL.search(text) and bool(re.search(r"^#{1,3} ", text, re.M))


def capture_root() -> Path:
    """레퍼런스 캡처를 잠깐 둘 곳 (colima가 홈 폴더만 연결하므로 디자인 작업 폴더 아래)"""
    _workspace.root.mkdir(parents=True, exist_ok=True)
    return _workspace.root


def write_design_doc(repo: str, refs: List[str], reference_values: str = "", target: str = "responsive") -> Optional[str]:
    """레퍼런스를 보고 DESIGN.md 내용을 만든다 (파일로 못 쓰면 마지막 답변). 쓸 수 없는 결과면 한 번 다시 하고, 그래도 안 되면 None"""
    for attempt in range(2):
        content = _run(repo, design_doc_task(refs, reference_values, target)).result.strip()
        # 너무 짧거나 도구 호출을 흉내 낸 글은 디자인 문서가 아니다
        if len(content) >= 300 and usable(content):
            return content + "\n"
        logger.warning(f"디자인 기준 결과를 쓸 수 없어 다시 합니다({attempt + 1}/2)")
    return None


# 대상 저장소 AGENTS.md의 "디자인 레퍼런스" 항목 (templates/AGENTS.md 5절). 다음 "- **" 항목 전까지
_REFS_SECTION = re.compile(r"^\s*-\s*\*\*디자인 레퍼런스\*\*:?(.*?)(?=^\s*-\s*\*\*|^#|\Z)", re.M | re.S)
_URL = re.compile(r"https?://[^\s)>\]]+")


def design_refs(agents_md: str) -> List[str]:
    """AGENTS.md의 디자인 레퍼런스 항목에서 주소만 뽑는다 (화면 작업 지시에 넘길 것)"""
    m = _REFS_SECTION.search(agents_md or "")
    return list(dict.fromkeys(u.rstrip(".,") for u in _URL.findall(m.group(1)))) if m else []


def first_url(refs: List[str]) -> str:
    """레퍼런스 칸(주소나 설명)에서 처음 나오는 주소 (서버가 찍을 것, 없으면 빈 문자열)"""
    return next((u.rstrip(".,") for r in refs for u in _URL.findall(r)), "")
