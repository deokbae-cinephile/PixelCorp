"""
디자인 고정과 디자인 QA (2026-12-19 대표 결정)

1. 레퍼런스를 데이터로 고정: 서버가(모델 없이) 브라우저 이미지 안의 Playwright로 레퍼런스 첫 화면을 데스크톱·모바일로 찍고,
   계산된 스타일(배경·글자·포인트 색, 글꼴, 헤더 높이)과 영역 배치를 docs/design/reference.json에 남긴다.
   docs/DESIGN.md와 docs/design/은 이후 작업이 바꾸지 못한다(개발 단계가 커밋 전에 되돌린다).
2. 디자인 QA: 화면 작업 PR마다 앱을 같은 크기로 찍어 같은 값을 뽑고 레퍼런스와 기계로 비교한다(비전 모델 없음).
   공통 값(색·글꼴·헤더)은 모든 화면 작업에서, 영역 배치는 첫 화면 작업에서만 본다(레퍼런스는 첫 화면 하나뿐).
"""

import json
import math
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import container_guard
import local_check
from logger import get_logger

logger = get_logger("design_ref")

# 대상 저장소 안의 위치 (이후 작업이 바꾸지 못하는 파일)
DESIGN_DOC = "docs/DESIGN.md"
DESIGN_DIR = "docs/design/"
REFERENCE_JSON = "docs/design/reference.json"
# 이 점수(100점 만점) 미만이면 차이 목록을 주고 고치게 한다
# 최소 통과 점수 (2026-12-22 대표 결정: 목표와 같은 90점)
PASS_SCORE = int(os.getenv("DESIGN_QA_PASS_SCORE", "90"))
# 디자인 QA로 고치는 최대 횟수 (그래도 미달이면 멈춘다)
MAX_DESIGN_FIXES = int(os.getenv("DESIGN_QA_MAX_FIXES", "2"))
TIMEOUT_SECONDS = int(os.getenv("DESIGN_QA_TIMEOUT_SECONDS", "900"))
VIEWPORTS = (("desktop", 1440, 900), ("mobile", 390, 844))
# 화면 대상(레파지토리 양식, v4.0.0): PC Only는 데스크톱만, Mobile Only는 모바일만 찍고 비교한다
TARGET_NAMES = {"responsive": "반응형 웹(데스크톱 1440·모바일 390)", "pc": "PC Only(데스크톱 1440만)", "mobile": "Mobile Only(모바일 390만)"}


def target_views(target: str) -> list:
    """이 화면 대상에서 찍는 화면 (desktop·mobile)"""
    return {"pc": ["desktop"], "mobile": ["mobile"]}.get(target, ["desktop", "mobile"])


def score_view(target: str) -> str:
    """점수를 매기는 화면 (모바일 전용만 모바일, 나머지는 데스크톱)"""
    return "mobile" if target == "mobile" else "desktop"
# 디자인 QA가 개발자에게 넘기는 차이 표식 (CI 실패와 구분해 "레퍼런스와 다른 점"으로 지시한다)
DESIGN_MARKER = "[디자인 QA]"
# 첫 화면(레퍼런스와 같은 화면)을 만드는 작업: 영역 배치까지 비교한다.
# "헤더"만으로는 첫 화면 작업이 아니다 (공통 헤더 작업에 아직 없는 배너·목록까지 채점됐다)
_HOME = re.compile(r"메인|홈|첫\s*화면|랜딩|\b(?:home|main|landing)\b", re.I)


def is_home_task(title: str) -> bool:
    return bool(_HOME.search(title or ""))


def is_top_task(title: str) -> bool:
    """화면을 위·아래로 나눈 작업 중 위쪽 작업 (아래 목록은 다음 '(하단)' 작업이 만든다)"""
    return "상단" in (title or "")


def same_font(a: str, b: str) -> bool:
    """첫 글꼴 이름이 같거나 한쪽이 다른 쪽의 변형(예: 'Pretendard Variable'과 'Pretendard')이면 같은 계열"""
    x, y = first_font(a), first_font(b)
    return bool(x) and (x == y or x.startswith(y + " ") or y.startswith(x + " "))


def qa_dir(repo: str, issue_number: int) -> Path:
    """디자인 QA 캡처를 남기는 곳 (상세 창에서 레퍼런스와 나란히 보여 준다)"""
    root = Path(os.getenv("DESIGN_QA_DIR", str(Path(__file__).resolve().parent / "logs" / "design-qa")))
    return root / repo.replace("/", "__") / str(issue_number)


def save_result(repo: str, issue_number: int, repo_path: Path, score: int, diffs: List[str], sha: str = "",
                target: str = "responsive") -> None:
    """디자인 QA 결과(점수·차이, 비교한 커밋)와 비교한 레퍼런스 캡처를 앱 캡처 옆에 남긴다"""
    keep = qa_dir(repo, issue_number)
    keep.mkdir(parents=True, exist_ok=True)
    (keep / "result.json").write_text(json.dumps({"score": score, "diffs": diffs, "sha": sha, "target": target}, ensure_ascii=False), encoding="utf-8")
    for name in ("reference-desktop.png", "reference-mobile.png"):
        source = repo_path / DESIGN_DIR / name
        if source.is_file():
            shutil.copy2(source, keep / name)


def passed_before(repo: str, issue_number: int, sha: str) -> Optional[Tuple[int, List[str]]]:
    """같은 커밋이 PR 전 사전 비교를 통과했으면 그 (점수, 차이). 아니면 None (QA가 다시 찍는다)"""
    try:
        data = json.loads((qa_dir(repo, issue_number) / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if sha and data.get("sha") == sha and int(data.get("score") or 0) >= PASS_SCORE:
        return int(data["score"]), data.get("diffs") or []
    return None


def reference_of(raw: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """reference.json 글에서 (점수를 매길 화면의 값, 화면 대상). 읽지 못하면 (None, 반응형)"""
    try:
        data = json.loads(raw) if raw and raw.strip() else {}
    except ValueError:
        return None, "responsive"
    target = data.get("target") if data.get("target") in TARGET_NAMES else "responsive"
    return data.get(score_view(target)), target


def locked(path: str) -> bool:
    """레퍼런스에서 뽑은 기준 파일인지 (한 작업이 DESIGN.md의 파랑을 보라로 고쳐 썼다)"""
    return path == DESIGN_DOC or path.startswith(DESIGN_DIR)


PRETTIER_IGNORE = ".prettierignore"


def ignore_in_formatter(repo_path: Path) -> List[str]:
    """저장소가 Prettier를 쓰면 기준 파일을 .prettierignore에 넣는다. 바꿨으면 [.prettierignore], 아니면 [].
    기준 파일은 아무도 고칠 수 없으므로, 서식 검사가 보면 CI가 영영 실패한다"""
    root = Path(repo_path)
    pkg = root / "package.json"
    uses = (pkg.is_file() and "prettier" in pkg.read_text(encoding="utf-8", errors="replace")) \
        or any(root.glob(".prettierrc*")) or any(root.glob("prettier.config.*"))
    if not uses:
        return []
    path = root / PRETTIER_IGNORE
    # 링크면 따라가 쓰지 않는다 (저장소에 올린 링크로 서버 권한의 다른 파일을 고치게 할 수 있다)
    if path.is_symlink():
        return []
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    have = {line.strip() for line in text.splitlines()}
    missing = [p for p in (DESIGN_DOC, DESIGN_DIR) if p not in have]
    if not missing:
        return []
    # 원래 내용 뒤에 덧붙인다 (마지막 줄바꿈이 없으면 먼저 넣는다)
    head = text if not text or text.endswith("\n") else text + "\n"
    path.write_text(head + "# 서버가 레퍼런스에서 고정한 디자인 기준 (고칠 수 없는 파일)\n" + "\n".join(missing) + "\n", encoding="utf-8")
    return [PRETTIER_IGNORE]


def rgb(color: str) -> Optional[Tuple[int, int, int]]:
    """'rgb(1, 2, 3)'·'rgba(1, 2, 3, 0.5)'를 (1, 2, 3)으로. 투명하거나 읽지 못하면 None"""
    nums = re.findall(r"[\d.]+", color or "")
    if len(nums) < 3 or (len(nums) >= 4 and float(nums[3]) == 0):
        return None
    return tuple(int(float(n)) for n in nums[:3])


def _dist(a: str, b: str) -> float:
    x, y = rgb(a), rgb(b)
    return math.dist(x, y) if x and y else 999.0


def first_font(family: str) -> str:
    """글꼴 계열 목록의 첫 이름 (따옴표·대소문자 무시)"""
    return (family or "").split(",")[0].strip().strip("\"'").lower()


def compare(ref: Dict[str, Any], app: Dict[str, Any], home: bool, top: bool = False) -> Tuple[int, List[str]]:
    """레퍼런스와 앱 값을 비교해 (점수 0~100, 고칠 차이 목록). home이면 첫 화면 영역 배치도 본다.
    top(위쪽 작업)이면 영역 배치와 첫 화면 아래는 보지 않는다 (다음 작업 몫인 아래 목록 때문에 감점됐다)"""
    got, total, diffs = 0.0, 0.0, []

    def part(weight: float, earned: float, diff: str = ""):
        nonlocal got, total
        total += weight
        got += earned
        if diff and earned < weight:
            diffs.append(diff)

    # 배경색: 화면 전체 인상을 정한다
    d = _dist(ref.get("background", ""), app.get("background", ""))
    part(20, 20 if d <= 30 else 10 if d <= 60 else 0,
         f"배경색: 레퍼런스 {ref.get('background')}, 지금 {app.get('background')}")
    d = _dist(ref.get("text", ""), app.get("text", ""))
    part(5, 5 if d <= 60 else 0, f"기본 글자 색: 레퍼런스 {ref.get('text')}, 지금 {app.get('text')}")
    # 포인트 색: 버튼·활성 메뉴·링크의 채도 높은 색 (레퍼런스에 없으면 보지 않는다)
    ref_acc, app_acc = ref.get("accents") or [], app.get("accents") or []
    if ref_acc:
        best = min((_dist(a, b) for a in ref_acc for b in app_acc), default=999.0)
        part(20, 20 if best <= 60 else 10 if best <= 100 else 0,
             f"포인트 색(버튼·활성 메뉴): 레퍼런스 {', '.join(ref_acc[:3])}, 지금 {', '.join(app_acc[:3]) or '없음'}")
    if ref.get("font"):
        same = same_font(ref["font"], app.get("font", ""))
        part(15, 15 if same else 0, f"글꼴: 레퍼런스 {ref['font']}, 지금 {app.get('font') or '알 수 없음'}")
    ref_h, app_h = int(ref.get("header_height") or 0), int(app.get("header_height") or 0)
    if ref_h:
        if not app_h:
            part(15, 0, f"헤더: 레퍼런스는 높이 {ref_h}px 헤더(로고·메뉴)가 화면 맨 위에 있는데 지금은 없음")
        else:
            close = abs(app_h - ref_h) / ref_h <= 0.25
            part(15, 15 if close else 7, f"헤더 높이: 레퍼런스 {ref_h}px, 지금 {app_h}px")
    # 본문 왼쪽 시작 위치: 가운데 좁은 본문인지 화면 끝까지 쓰는지를 가른다 (레퍼런스 100px, 앱 20px)
    if ref.get("content_left") is not None:
        ref_l, app_l = int(ref["content_left"]), app.get("content_left")
        width = _screen(ref)[1]
        gap = abs(ref_l - int(app_l)) if app_l is not None else 999
        part(20, 20 if gap <= 24 else 10 if gap <= 48 else 0,
             f"본문 시작 위치(좌우 여백): 레퍼런스 왼쪽 {ref_l}px(본문 폭 약 {width - 2 * ref_l}px 가운데), "
             f"지금 {str(app_l) + 'px' if app_l is not None else '알 수 없음'}")
    # 헤더 구성: 메뉴 수와 오른쪽 아이콘(검색·프로필 등) 수
    if ref.get("nav_count") is not None and ref_h:
        labels = ", ".join(ref.get("nav_labels") or [])
        ref_n, app_n = int(ref["nav_count"]), int(app.get("nav_count") or 0)
        part(8, 8 if abs(ref_n - app_n) <= 2 else 0,
             f"헤더 메뉴: 레퍼런스 {ref_n}개({labels}), 지금 {app_n}개({', '.join(app.get('nav_labels') or []) or '없음'})")
        ref_i, app_i = int(ref.get("nav_icons") or 0), int(app.get("nav_icons") or 0)
        part(7, 7 if ref_i == app_i else 0, f"헤더 오른쪽 아이콘(검색·프로필 등): 레퍼런스 {ref_i}개, 지금 {app_i}개")
        # 메뉴 사이 간격: 붙어 있으면 메뉴가 한 덩어리 글자로 보인다 (간격 값이 없는 옛 레퍼런스는 보지 않는다)
        if ref.get("nav_gap") is not None:
            ref_g, app_g = int(ref["nav_gap"]), app.get("nav_gap")
            narrow = app_g is None or app_g < 4 or app_g < ref_g / 2
            part(5, 0 if narrow else 5,
                 f"헤더 메뉴 간격: 레퍼런스 약 {ref_g}px, 지금 {str(int(app_g)) + 'px' if app_g is not None else '알 수 없음'}")
    if home:
        ref_hero, app_hero = ref.get("hero"), app.get("hero")
        if ref_hero:
            earned = 0
            if app_hero:
                # 배너 위치·크기·모서리: 둥근 카드인지 화면을 꽉 채운 띠인지를 가른다
                earned += 6 if abs(ref_hero["x"] - app_hero["x"]) <= 24 else 0
                earned += 6 if abs(ref_hero["w"] - app_hero["w"]) <= ref_hero["w"] * 0.1 else 0
                earned += 4 if abs(ref_hero["h"] - app_hero["h"]) <= ref_hero["h"] * 0.15 else 0
                earned += 4 if (ref_hero.get("radius", 0) > 2) == (app_hero.get("radius", 0) > 2) else 0
            part(20, earned, f"첫 화면 큰 그림(배너): 레퍼런스 {_box(ref_hero)}, 지금 {_box(app_hero) if app_hero else '없음'}")
        ref_r, app_r = ref.get("regions") or [], app.get("regions") or []
        if ref_r and not top:
            ratio = min(len(ref_r), len(app_r)) / max(len(ref_r), len(app_r))
            heights = "·".join(str(r.get("h")) for r in ref_r[:8])
            part(10, round(10 * ratio), f"첫 화면 영역: 레퍼런스는 위에서부터 {len(ref_r)}개(높이 {heights}px), 지금 {len(app_r)}개")

            def visual(regions):
                # 이미지가 여러 장 든 영역(배너·포스터 목록)의 비율
                return sum(1 for r in regions if (r.get("imgs") or 0) > 2) / len(regions) if regions else 0.0
            gap = abs(visual(ref_r) - visual(app_r))
            part(10, 10 if gap <= 0.25 else 5 if gap <= 0.5 else 0,
                 f"첫 화면의 이미지 영역(배너·포스터 목록) 비율: 레퍼런스 {visual(ref_r):.0%}, 지금 {visual(app_r):.0%}")
        # 첫 화면 아래(목록·프로모·푸터): 레퍼런스를 끝까지 찍은 값이 있을 때만 본다
        ref_b, app_b = below(ref), below(app)
        if ref_b and not top:
            ratio = min(len(ref_b), len(app_b)) / max(len(ref_b), len(app_b), 1)
            part(10, round(10 * ratio), f"첫 화면 아래 영역: 레퍼런스는 {len(ref_b)}개({_rows(ref_b)}), 지금 {len(app_b)}개"
                 + (f"({_rows(app_b)})" if app_b else ""))
            listy = lambda rows: sum(1 for r in rows if (r.get("imgs") or 0) > 2)
            part(5, 5 if abs(listy(ref_b) - listy(app_b)) <= 1 else 0,
                 f"첫 화면 아래 이미지 목록(포스터 행 등): 레퍼런스 {listy(ref_b)}개, 지금 {listy(app_b)}개")
    score = round(got / total * 100) if total else 100
    return score, diffs


def below(view: Dict[str, Any]) -> List[Dict[str, Any]]:
    """첫 화면(뷰포트 높이) 아래에서 시작하는 영역 (끝까지 스크롤해 찍은 sections에서)"""
    top = int(view.get("view_h") or 0)
    return [s for s in (view.get("sections") or []) if top and int(s.get("y") or 0) >= top]


def _rows(rows: List[Dict[str, Any]]) -> str:
    return ", ".join(f"{r.get('h')}px·{r.get('imgs')}장" for r in rows[:12])


def _box(hero: Dict[str, Any]) -> str:
    corner = f"둥근 모서리 {hero.get('radius')}px" if hero.get("radius", 0) > 2 else "각진 모서리"
    return f"왼쪽 {hero.get('x')}px·폭 {hero.get('w')}px·높이 {hero.get('h')}px·{corner}"


def _screen(view: Dict[str, Any]) -> Tuple[str, int]:
    """이 값을 잰 화면의 (이름, 폭). 잰 창 높이(view_h)로 가리고, 없는 옛 값은 데스크톱으로 본다"""
    names = {"desktop": "데스크톱", "mobile": "모바일"}
    name, width, _ = next((v for v in VIEWPORTS if v[2] == view.get("view_h")), VIEWPORTS[0])
    return names[name], width


def reference_text(raw: str, target: str = "") -> str:
    """reference.json 글 → 작업 지시에 넣을 값 요약. 화면 대상(target, 없으면 파일에 적힌 것)에서 만드는 화면만 담는다.
    읽지 못하면 빈 문자열"""
    try:
        data = json.loads(raw) if raw and raw.strip() else {}
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    views = [data.get(v) for v in target_views(target or str(data.get("target") or ""))]
    return "\n\n".join(f"[{_screen(v)[0]} {_screen(v)[1]}px]\n{summary(v)}" for v in views if isinstance(v, dict) and v)


def summary(ref: Dict[str, Any]) -> str:
    """작업 지시에 넣는 레퍼런스 값 요약 (모델이 이미지를 못 봐도 값으로 맞추게)"""
    lines = [
        f"- 배경색 {ref.get('background')}, 기본 글자 색 {ref.get('text')}",
        f"- 포인트 색(버튼·활성 메뉴): {', '.join(ref.get('accents') or []) or '없음'}",
        f"- 글꼴: {ref.get('font')}",
        f"- 헤더: {str(ref.get('header_height')) + 'px, 배경 ' + str(ref.get('header_bg')) if ref.get('header_height') else '없음'}",
    ]
    if ref.get("content_left") is not None:
        left = int(ref["content_left"])
        name, width = _screen(ref)
        lines.append(f"- 본문: {name} {width}px에서 왼쪽 {left}px부터 시작(본문 폭 약 {width - 2 * left}px, 가운데)")
    if ref.get("nav_count") is not None and ref.get("header_height"):
        lines.append(f"- 헤더 메뉴 {ref['nav_count']}개: {', '.join(ref.get('nav_labels') or [])} / 오른쪽 아이콘 {ref.get('nav_icons') or 0}개")
        if ref.get("nav_gap") is not None:
            lines.append(f"- 헤더 메뉴 간격 약 {ref['nav_gap']}px(앞 메뉴 오른쪽 끝과 다음 메뉴 왼쪽 끝 사이, 붙이지 않는다)")
    if ref.get("hero"):
        lines.append(f"- 첫 화면 큰 그림(배너): {_box(ref['hero'])}")
    regions = ref.get("regions") or []
    if regions:
        lines.append("- 첫 화면 영역(위에서부터 높이·이미지 수): " + ", ".join(f"{r.get('h')}px·{r.get('imgs')}장" for r in regions[:10]))
    rest = below(ref)
    if rest:
        lines.append(f"- 첫 화면 아래 영역(위에서부터 높이·이미지 수, 페이지 전체 높이 {ref.get('page_h')}px): {_rows(rest)}")
    footer = ref.get("footer")
    if footer:
        lines.append(f"- 푸터: 높이 {footer.get('h')}px, 배경 {footer.get('bg')}")
    return "\n".join(lines)


# 브라우저 이미지 안에서 돌리는 캡처 스크립트: 화면을 찍고 계산된 스타일과 영역 배치를 JSON으로 남긴다
CAPTURE_JS = r"""
const { chromium } = require(process.env.PW);
const fs = require("fs");
const VIEWPORTS = [["desktop", 1440, 900], ["mobile", 390, 844]].filter(([n]) => (process.env.VIEWS || "desktop,mobile").split(",").includes(n));
function extract() {
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none" && parseFloat(s.opacity) > 0.05; };
  const bgOf = (e) => { while (e) { const c = getComputedStyle(e).backgroundColor;
    if (c && c !== "transparent" && !/rgba\(.*,\s*0\)$/.test(c)) return c; e = e.parentElement; } return "rgb(255, 255, 255)"; };
  const sat = (c) => { const m = (c.match(/[\d.]+/g) || []).map(Number); if (m.length < 3 || m[3] === 0) return 0;
    const mx = Math.max(m[0], m[1], m[2]), mn = Math.min(m[0], m[1], m[2]); return mx === 0 ? 0 : (mx - mn) / mx; };
  const main = document.querySelector("main") || document.body;
  let header = [...document.querySelectorAll("header, [role=banner]")].find(vis);
  if (!header) header = [...document.querySelectorAll("body *")].find((e) => { const s = getComputedStyle(e); const r = e.getBoundingClientRect();
    return (s.position === "fixed" || s.position === "sticky") && r.top <= 2 && r.width >= innerWidth * 0.9 && r.height >= 30 && r.height <= 200; });
  const counts = {};
  for (const e of document.querySelectorAll("a, button, [role=button], [aria-current], [aria-selected=true]")) {
    if (!vis(e)) continue; const s = getComputedStyle(e);
    // 브라우저 기본 링크 색(스타일 없는 링크)은 디자인의 포인트 색이 아니다
    for (const c of [s.backgroundColor, s.color, s.borderBottomColor])
      if (sat(c) > 0.45 && !/^rgb\((0, 0, 238|85, 26, 139)\)$/.test(c)) counts[c] = (counts[c] || 0) + 1;
  }
  // sections: 페이지 끝(푸터)까지의 영역, regions: 그중 첫 화면 근처(화면 두 장 높이까지)
  const sections = [];
  const walk = (el, depth) => { for (const c of el.children) { if (!vis(c) || getComputedStyle(c).position === "fixed") continue;
    const r = c.getBoundingClientRect(); const y = r.top + scrollY;
    // 화면을 거의 다 채우는 감싸는 상자는 영역이 아니라 안으로 더 들어가 본다
    if (r.width >= innerWidth * 0.6 && r.height >= 40 && r.height < innerHeight * 0.9)
      sections.push({ tag: c.tagName.toLowerCase(), y: Math.round(y), h: Math.round(r.height), bg: bgOf(c),
        imgs: c.querySelectorAll("img, picture, video, [style*=background-image]").length });
    else if (depth < 6) walk(c, depth + 1); } };
  walk(document.body, 0);
  sections.sort((a, b) => a.y - b.y);
  const regions = sections.filter((s) => s.y <= innerHeight * 2);
  const foot = [...document.querySelectorAll("footer, [role=contentinfo]")].find(vis);
  // 본문 시작 위치: 화면 안에 다 보이는 글자·그림·버튼의 왼쪽 끝 중 두 번 이상 나오는 가장 작은 값 (8px 단위로 묶는다)
  const lefts = {};
  for (const e of document.querySelectorAll("img, svg, picture, video, a, button, h1, h2, h3, h4, p, span, input, li")) {
    if (!vis(e) || e.closest("svg") !== e && e.closest("svg")) continue; const r = e.getBoundingClientRect();
    if (r.top < 0 || r.top > innerHeight || r.left < 1 || r.right > innerWidth - 1 || r.width < 16 || r.width > innerWidth * 0.95) continue;
    const k = Math.round(r.left / 8) * 8; lefts[k] = (lefts[k] || 0) + 1; }
  const repeated = Object.keys(lefts).map(Number).filter((k) => lefts[k] >= 2).sort((a, b) => a - b);
  const content_left = repeated.length ? repeated[0] : null;
  // 헤더 구성: 글자가 있는 메뉴와 오른쪽 절반의 글자 없는 아이콘 버튼
  // 화면이 없는 메뉴는 링크가 아닌 글자(비활성)로 두기도 해서 메뉴 목록 항목도 센다 (7개 중 2개만 셌다)
  const NAV = "a, button, [role=link], [aria-disabled], nav li, ul li";
  let nav_labels = [], nav_icons = 0; const navRects = [];
  if (header) {
    for (const e of header.querySelectorAll(NAV)) {
      // 같은 메뉴를 두 번 세지 않게 가장 안쪽 항목만 본다 (li 안의 a는 a만)
      if (!vis(e) || e.querySelector(NAV)) continue; const t = (e.innerText || "").trim(); const r = e.getBoundingClientRect();
      // 오른쪽 절반의 그림 버튼은 아이콘 (화면에 안 보이는 접근성 글자가 있어도 센다)
      if (r.left > innerWidth / 2 && e.querySelector("svg, img")) nav_icons++;
      // 왼쪽 끝 로고 자리는 메뉴가 아니다
      else if (t && t.length <= 20 && r.left > innerWidth * 0.08) { nav_labels.push(t); navRects.push(r); } }
  }
  // 메뉴 간격: 같은 줄에서 이웃한 메뉴 사이(앞 항목 오른쪽 끝 ~ 다음 항목 왼쪽 끝) 거리의 중앙값
  navRects.sort((a, b) => a.left - b.left);
  const gaps = [];
  for (let i = 1; i < navRects.length; i++) { const p = navRects[i - 1], c = navRects[i];
    if (Math.abs(c.top - p.top) < Math.max(p.height, c.height) / 2) gaps.push(Math.max(0, c.left - p.right)); }
  gaps.sort((a, b) => a - b);
  const nav_gap = gaps.length ? Math.round(gaps[Math.floor(gaps.length / 2)]) : null;
  // 첫 화면 큰 그림: 헤더 아래에서 화면 안에 보이는 넓이가 가장 큰 그림(사진·영상·배경 그림)
  const headerBottom = header ? header.getBoundingClientRect().bottom : 0;
  let hero = null, best = innerWidth * innerHeight * 0.08;
  for (const e of document.querySelectorAll("body *")) {
    if (!vis(e)) continue; const s = getComputedStyle(e);
    if (!(e.matches("img, picture, video, canvas, svg") || s.backgroundImage !== "none")) continue;
    const r = e.getBoundingClientRect(); if (r.top < headerBottom - 4 || r.top > innerHeight) continue;
    const w = Math.min(r.right, innerWidth) - Math.max(r.left, 0), h = Math.min(r.bottom, innerHeight) - Math.max(r.top, 0);
    if (w <= 0 || h <= 0 || w * h <= best) continue;
    // 모서리는 그림과 그것을 잘라 내는 부모 세 겹까지 중 가장 둥근 값
    let radius = 0, p = e; for (let i = 0; i < 4 && p; i++, p = p.parentElement) radius = Math.max(radius, parseFloat(getComputedStyle(p).borderTopLeftRadius) || 0);
    best = w * h; hero = { x: Math.round(r.left), w: Math.round(r.width), h: Math.round(r.height), radius: Math.round(radius) }; }
  return { content_left, nav_count: nav_labels.length, nav_labels: nav_labels.slice(0, 12), nav_icons, nav_gap, hero, background: bgOf(main), text: getComputedStyle(main).color,
    font: getComputedStyle(document.body).fontFamily, accents: Object.entries(counts).sort((a, b) => b[1] - a[1]).slice(0, 5).map((x) => x[0]),
    header_height: header ? Math.round(header.getBoundingClientRect().height) : 0, header_bg: header ? bgOf(header) : "",
    regions: regions.slice(0, 15), sections: sections.slice(0, 40), view_h: innerHeight,
    page_h: Math.max(document.documentElement.scrollHeight, document.body.scrollHeight), footer: foot ? { h: Math.round(foot.getBoundingClientRect().height), bg: bgOf(foot) } : null };
}
(async () => {
  const browser = await chromium.launch();
  const out = {};
  for (const [name, width, height] of VIEWPORTS) {
    const page = await browser.newPage({ viewport: { width, height } });
    try { await page.goto(process.env.URL, { waitUntil: "networkidle", timeout: 45000 }); } catch (e) {}
    await page.waitForTimeout(2500);
    // 첫 화면을 가리는 이벤트 창을 닫는다 (연말 이벤트 창 등)
    await page.keyboard.press("Escape").catch(() => {});
    for (const sel of ["[aria-label*=닫기]", "[aria-label*=close i]", "button:has-text('닫기')"]) {
      const el = page.locator(sel).first(); if (await el.isVisible().catch(() => false)) await el.click({ timeout: 1000 }).catch(() => {});
    }
    // 그래도 남은, 화면의 40% 넘게 덮는 고정 요소(이벤트 창·덮개)는 숨긴다 (헤더처럼 작은 고정 요소는 둔다)
    await page.evaluate(() => { for (const e of document.querySelectorAll("body *")) { const s = getComputedStyle(e);
      if (s.position === "fixed") { const r = e.getBoundingClientRect(); if (r.width * r.height >= innerWidth * innerHeight * 0.4) e.style.display = "none"; } }
      document.documentElement.style.overflow = "auto"; document.body.style.overflow = "auto"; }).catch(() => {});
    // 끝까지 천천히 내려 지연 로딩 그림·목록을 불러온 뒤 맨 위로 돌아온다 (무한 스크롤 사이트를 위해 30000px까지).
    // html 높이가 화면 높이(900px)인 사이트는 그것만 보면 한 번도 내려가지 않았다 → body와 안쪽 스크롤 상자까지 함께 내린다
    await page.evaluate(async () => {
      const boxes = [...document.querySelectorAll("body *")].filter((e) => e.scrollHeight > e.clientHeight + 50 && /auto|scroll/.test(getComputedStyle(e).overflowY));
      const tall = Math.min(30000, Math.max(document.documentElement.scrollHeight, document.body.scrollHeight, ...boxes.map((e) => e.scrollHeight)));
      for (let y = 0; y < tall; y += Math.round(innerHeight * 0.8)) {
        window.scrollTo(0, y); document.body.scrollTop = y; for (const e of boxes) e.scrollTop = y;
        await new Promise((r) => setTimeout(r, 350)); }
      window.scrollTo(0, 0); document.body.scrollTop = 0; for (const e of boxes) e.scrollTop = 0; }).catch(() => {});
    await page.waitForTimeout(800);
    // 첫 화면 값은 원래 창 크기에서 잰다
    out[name] = await page.evaluate(extract);
    // 화면 밖 목록 그림을 다시 비우는 사이트가 있어, 창을 페이지 높이만큼 늘려 모든 영역이 한꺼번에 보이게 한 뒤 찍고 아래 영역을 다시 잰다
    const tall = Math.min(16000, Math.max(height, out[name].page_h || 0));
    await page.setViewportSize({ width, height: tall }).catch(() => {});
    await page.waitForTimeout(2500);
    const full = await page.evaluate(extract).catch(() => null);
    if (full && full.sections) out[name].sections = full.sections;
    await page.screenshot({ path: `${process.env.OUT}/${process.env.PREFIX}-${name}.png`, fullPage: true });
    await page.close();
  }
  fs.writeFileSync(`${process.env.OUT}/${process.env.PREFIX}.json`, JSON.stringify(out, null, 2));
  await browser.close();
})();
"""

# 이미지 안의 Playwright 위치 (playwright-mcp가 함께 설치한 것)
_PW = '$(npm root -g)/@playwright/mcp/node_modules/playwright'


def reference_script(url: str, target: str = "responsive") -> str:
    return f'PW={_PW} URL="{url}" VIEWS={",".join(target_views(target))} OUT=/out PREFIX=reference node /out/capture.js'


def app_script(pm: str, target: str = "responsive") -> str:
    """앱을 컨테이너 안에서 설치·운영 빌드로 띄운 뒤 첫 화면을 찍는다"""
    return "; ".join([
        "set -e", "cp -a /src/. /app", "cd /app", "corepack enable >/dev/null 2>&1 || true",
        f"{local_check.INSTALL[pm]} > /out/install.log 2>&1",
        # 운영 빌드로 띄운다 (개발 서버는 Next.js 개발 표시가 화면에 찍힌다). 빌드가 안 되면 개발 서버로 찍는다
        f"if {pm} run build > /out/build.log 2>&1; then (PORT=3000 {pm} run start > /out/serve.log 2>&1 || {pm} run preview > /out/serve.log 2>&1) & "
        f"else (PORT=3000 {pm} run dev > /out/serve.log 2>&1 &); fi",
        # 서버가 첫 화면을 그릴 때까지 기다린다 (최대 3분, Next 3000·Vite 개발 5173·Vite 미리보기 4173)
        "URL=''; for i in $(seq 1 90); do for p in 3000 5173 4173; do "
        "if node -e \"fetch('http://localhost:'+$p).then(r=>process.exit(r.status<500?0:1)).catch(()=>process.exit(1))\"; "
        "then URL=http://localhost:$p/; break 2; fi; done; sleep 2; done",
        'test -n "$URL"',
        f'PW={_PW} URL="$URL" VIEWS={",".join(target_views(target))} OUT=/out PREFIX=app node /out/capture.js',
    ])


def _run(out: Path, script: str, source: Optional[Path] = None) -> bool:
    """브라우저 이미지에서 스크립트를 돌린다 (모델이 쓴 앱 코드를 맥에서 직접 돌리지 않는다)"""
    import agent_runner
    (out / "capture.js").write_text(CAPTURE_JS, encoding="utf-8")
    try:
        network = container_guard.network_args()
    except container_guard.GuardError as e:
        logger.warning(f"디자인 캡처를 건너뜁니다: {e}")
        return False
    cmd = ["docker", "run", "--rm", "--name", f"pixelcorp-design-{uuid.uuid4().hex[:10]}", *network, "-e", "CI=true",
           "-v", f"{out.resolve()}:/out", "-w", "/app"]
    if source:
        cmd += ["--mount", f"type=bind,src={source.resolve()},dst=/src,readonly"]
        for volume in local_check.CACHE_VOLUMES:
            cmd += ["-v", volume]
    cmd += [agent_runner.DESIGNER_IMAGE, "sh", "-c", script]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        logger.warning("디자인 캡처가 제한 시간 안에 끝나지 않았습니다")
        return False
    if done.returncode != 0:
        logger.warning(f"디자인 캡처 실패: {(done.stderr or done.stdout)[-800:]}")
    return done.returncode == 0


def capture_reference(url: str, work_dir: Path, target: str = "responsive") -> Optional[Dict[str, Any]]:
    """레퍼런스 첫 화면을 찍어 work_dir/design/에 reference-desktop.png·reference-mobile.png·reference.json을 남긴다.
    데스크톱 값(dict)을 돌려준다. 실패하면 None (디자인 기준 작성은 막지 않는다)"""
    out = work_dir / f".design-{uuid.uuid4().hex[:8]}"
    out.mkdir(parents=True)
    try:
        if not _run(out, reference_script(url, target)) or not (out / "reference.json").exists():
            return None
        data = json.loads((out / "reference.json").read_text(encoding="utf-8"))
        folder = work_dir / "design"
        folder.mkdir(exist_ok=True)
        for name in ("reference-desktop.png", "reference-mobile.png"):
            if (out / name).exists():
                shutil.copy2(out / name, folder / name)
        (folder / "reference.json").write_text(json.dumps({"url": url, "target": target, **data}, ensure_ascii=False, indent=2), encoding="utf-8")
        return data.get(score_view(target))
    except (OSError, ValueError) as e:
        logger.warning(f"레퍼런스 캡처 결과를 읽지 못했습니다: {e}")
        return None
    finally:
        shutil.rmtree(out, ignore_errors=True)


def capture_app(repo_path: Path, keep_dir: Path, target: str = "responsive") -> Optional[Dict[str, Any]]:
    """앱 첫 화면을 레퍼런스와 같은 크기로 찍어 keep_dir에 app-desktop.png·app-mobile.png를 남기고 데스크톱 값을 돌려준다"""
    staged = local_check.stage_source(repo_path)
    out = repo_path.parent / f".design-{uuid.uuid4().hex[:8]}"
    out.mkdir()
    try:
        if not _run(out, app_script(local_check.package_manager(repo_path), target), source=staged) or not (out / "app.json").exists():
            return None
        keep_dir.mkdir(parents=True, exist_ok=True)
        for name in ("app-desktop.png", "app-mobile.png", "app.json"):
            if (out / name).exists():
                shutil.copy2(out / name, keep_dir / name)
        return json.loads((out / "app.json").read_text(encoding="utf-8")).get(score_view(target))
    except (OSError, ValueError) as e:
        logger.warning(f"앱 캡처 결과를 읽지 못했습니다: {e}")
        return None
    finally:
        shutil.rmtree(out, ignore_errors=True)
        shutil.rmtree(staged, ignore_errors=True)
