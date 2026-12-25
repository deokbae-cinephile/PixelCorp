"""
새 프로젝트 자동 진행: 대시보드에서 저장소를 요청하면 사람 없이 끝까지 간다 (Orchestrator가 물려받는다)

  저장소 생성(라우터) → 기본 설정 → 개발 뼈대 PR(CI 통과 뒤 병합) → AGENTS.md → 문서 온보딩(ROADMAP·기본 문서)
  → ROADMAP을 작은 이슈로 쪼개 디자인 기준부터 한 번에 하나씩 개발·배포

진행은 "프로젝트 계획" 이슈 하나가 맡는다. 단계마다 완료 코멘트를 남기므로, 서버가 다시 켜지면 복구 순찰이 그 이슈를
대기로 다시 시작하고 끝난 단계는 건너뛰며 이어 간다.
"""

import asyncio
import json
import os
import re
import shutil
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

import agent_runner
import app_name
import design_ref
import onboarding
import inspection_fix
import mac_notify
from logger import get_logger
from task_types import HOLD_LABEL, MERGED_HEADER, STOPPED_LABEL, Stage, has_header, issue_is_closed, normalize_header
from project_setup import ProjectForm, render_agents_md

logger = get_logger("orchestrator")

# 프로젝트 계획 이슈 표식과, 양식 값을 본문에 담아 두는 표식 (서버를 다시 켜도 이어 가려고)
PLAN_MARKER = "<!-- project-plan -->"
FORM_RE = re.compile(r"<!--\s*project-form:\s*(\{.*?\})\s*-->", re.S)
# ROADMAP 작업 이슈 표식: 어느 계획에서 몇 번째인지 (차례 실행에 쓴다)
ITEM_RE = re.compile(r"<!--\s*plan-item:\s*parent=(\d+)\s+order=(\d+)\s*-->")

# 단계별 완료 코멘트 머리말 (이어 갈 때 끝난 단계를 알아보는 표식)
SETUP_DONE = "## 🏗️ 저장소 설정을 마쳤어요"
SCAFFOLD_DONE = "## 🏗️ 개발 뼈대를 병합했어요"
AGENTS_DONE = "## 🏗️ AGENTS.md를 준비했어요"
BASE_DOCS_DONE = "## 🏗️ 기본 문서를 준비했어요"
DESIGN_DOC_DONE = "## 🎨 디자인 기준을 정했어요"
DOCS_STARTED = "## 🏗️ 프로젝트 문서를 작성하고 있어요"
PLAN_DONE = "## 🗺️ 로드맵 작업을 등록했어요"
# 1단계(프로토타입)가 끝났다는 알림. 옛 이름(MVP)으로 남긴 알림도 알아본다
ALL_DONE = "## 🎉 고도화까지 모든 단계를 마쳤어요"
# 대표가 대시보드에서 다음 단계(2단계 MVP·3단계 고도화)를 시작하면 계획 이슈에 남기는 표식
_STAGE_STARTED = re.compile(r"^## 🚀 (\d)단계 작업을 등록했어요")
# 대표가 한 단계의 마지막 작업을 손으로 종료해 다음 단계를 만들지 않았다는 알림 (상세 창의 다음 단계 시작 버튼이 이 뒤에 보인다)
STAGE_PAUSED = "## ⏸️ 이 단계의 작업을 모두 닫았어요"
# 다음 단계를 시작하지 못했다는 알림 (원인을 고친 뒤 같은 버튼으로 다시 시작한다)
STAGE_FAILED = "## ⚠️ 다음 단계를 시작하지 못했어요"
# 한 단계에서 만드는 작업 이슈 최대 수 (모든 단계 같은 기준. 2026-12-22 대표 결정: 풀스택은 작업이 더 많아 12 → 15)
MAX_STAGE_ITEMS = 15
SCAFFOLD_BRANCH_PREFIX = "chore/scaffold-"

# 한 번에 만드는 작업 이슈 최대 수 (너무 큰 ROADMAP은 앞부분부터)
MAX_PLAN_ITEMS = int(os.getenv("MAX_PLAN_ITEMS", "30"))
# 이 말이 들어간 절은 이번 범위가 아니다 (백로그·미정)
_SKIP_SECTION = re.compile(r"백로그|backlog|out of scope|미정|마일스톤 요약|변경 이력|history|changelog", re.I)
# 1단계(프로토타입) 뒤 단계는 처음에 작업 이슈로 만들지 않고, 앞 단계가 끝나면 _finish_stage가 이어서 만든다 (2026-12-19 대표 결정)
# "운영"·"출시" 같은 흔한 낱말은 보지 않는다: "운영자 화면"처럼 MVP 절 제목에도 나올 수 있다
_ADVANCED_SECTION = re.compile(r"고도화|베타|정식 출시", re.I)
# 절 제목의 단계 번호 (옛 Phase 표기도 알아본다). 먼저 나온 것만 본다: "1단계. 프로토타입 (백엔드는 2단계)"는 1단계다. "1~3단계"는 번호가 아니다
_STAGE_NUMBER = re.compile(r"(?<![\d~\-–])(\d)\s*단계|phase\s*(\d)", re.I)
_DESIGN_TASK = re.compile(r"디자인\s*시스템|디자인\s*토큰|design\s*system|design\s*token", re.I)
# 화면이 없는 작업(구조·품질·테스트·CI·데이터 등): 브라우저 없는 이미지에서 레퍼런스 분석 없이 개발한다
_DEV_TASK = re.compile(
    # "프로토타입"의 타입, "통합 검색"의 통합은 화면 작업 이름이다
    r"아키텍처|구조|기반|품질|린트|포맷|테스트|빌드|문서|데이터\s*(?:모델|계층|연결)|상태\s*관리|(?<!프로토)타입|성능|관측|모니터링|로깅|"
    # 데이터 접근 한 곳(목 데이터)·라우트도 화면이 없다: 화면 작업으로 분류돼 사전 비교·디자인 QA에서 44점으로 막혔다 (2026-12-22)
    r"데이터\s*접근|목\s*데이터|라우트|라우팅|"
    r"인프라|설정|환경|의존성|보안|백엔드|데이터베이스|인증|인가|세션|권한|스키마|마이그레이션|서버|"
    # 외부 서비스 연동·데이터 수집도 화면이 없다 ("외부 연동: TMDB…"가 화면 작업으로 분류됨)
    r"연동|통합(?!\s*검색)|파이프라인|수집|캐싱|동기화|"
    # 문서 오타·서버 오류 수정 (대표가 등록한 이슈에는 분류가 없어 제목 전체로 본다)
    r"readme|changelog|오타|(?<!\d)[45]\d\d\s*(?:오류|에러|error)|"
    r"\b(?:lint|tests?|ci|cd|build|docs|seo|api|db|auth|integration|sync)\b",
    re.I,
)
# 제목이 화면을 만드는 말이면 분류와 상관없이 화면 작업이다 ("회원 인증: 로그인 화면"). "화면 테스트"·"화면 코드"처럼 다른 일의 대상인 것은 뺀다
_SCREEN_TITLE = re.compile(r"화면\s*(?:$|[):,·(]|과\s|와\s|및\s|구현|개발|제작|추가|구성|레이아웃)")
_NEVER_SCREEN = re.compile(r"테스트|품질|문서|린트|\b(?:ci|e2e|tests?|docs)\b", re.I)
# 디자인 기준은 준비 단계에서 DESIGN.md로 정했다: 이 작업은 그 값을 코드로 옮기기만 한다 (질문 없음).
# 작업 이름이 "디자인 기준 정하기"이면 기준을 다시 정하며 레퍼런스의 파랑을 보라로 바꿨다
DESIGN_ITEM = (
    "디자인 토큰·공통 컴포넌트 구현 (DESIGN.md 그대로)",
    "준비 단계에서 디자인 레퍼런스를 분석해 정한 `docs/DESIGN.md`의 값(색·글꼴·간격·레이아웃)을 그대로 코드의 디자인 토큰"
    "(CSS 변수·Tailwind 설정)과 공통 컴포넌트(버튼·입력·카드 등)로 옮깁니다. `docs/DESIGN.md`의 값은 바꾸지 않습니다. "
    "이후의 모든 화면은 이 토큰과 컴포넌트를 씁니다.",
)


def is_design_task(title: str) -> bool:
    """디자인 토큰·시스템 작업인지 (서버가 넣은 작업이든 모델이 ROADMAP에 넣은 작업이든): DESIGN.md를 코드로 옮기는 일이라 묻지 않는다"""
    return title == DESIGN_ITEM[0] or bool(_DESIGN_TASK.search(title or ""))


def plan_body(form_data: Dict[str, Any], description: str) -> str:
    """프로젝트 계획 이슈 본문 (양식 값을 숨은 표식으로 담는다)"""
    return (
        f"{PLAN_MARKER}\n<!-- project-form: {json.dumps(form_data, ensure_ascii=False)} -->\n"
        # 사람이 읽는 부분은 짧게: 무엇을 만드는지와 진행 순서 한 줄 (양식 값은 위 숨은 표식에 있다)
        f"**서비스:** {description or '(없음)'}\n\n"
        "서버가 자동 진행: 저장소 설정 → 개발 뼈대 → AGENTS.md → 기본 문서 → 디자인 기준 → ROADMAP → ROADMAP 작업 차례로 개발\n"
    )


def _stage_label(issue: Dict[str, Any]) -> Optional[str]:
    return next((l.split("/", 1)[1] for l in issue.get("labels", []) if l.startswith("stage/")), None)


def form_of(body: Optional[str]) -> Optional[ProjectForm]:
    m = FORM_RE.search(body or "")
    if not m:
        return None
    try:
        return ProjectForm.parse(json.loads(m.group(1)))
    except ValueError:
        return None


def is_plan(body: Optional[str]) -> bool:
    return PLAN_MARKER in (body or "")


def item_of(body: Optional[str]) -> Optional[Tuple[int, int]]:
    """작업 이슈면 (계획 이슈 번호, 차례)"""
    m = ITEM_RE.search(body or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def is_screen_task(title: str) -> bool:
    """화면 작업인지 (디자인 기준·화면 작업이면 True: 브라우저 이미지에서 레퍼런스를 캡처·분석하며 개발한다).
    분류(대분류: 작업) 앞부분으로 판단하고, 분류가 없으면 제목 전체로 본다. "…화면"으로 끝나는 작업은 분류에 다른 낱말이 있어도 화면 작업이다.
    디자인 토큰·시스템 작업은 DESIGN.md 값을 코드로 옮기는 일이라 화면 작업이 아니다 (레퍼런스와 비교할 화면이 없어 44점으로 막혔다)"""
    if is_design_task(title):
        return False
    category = title.split(":", 1)[0] if ":" in title else title
    if _SCREEN_TITLE.search(title) and not _NEVER_SCREEN.search(category):
        return True
    return not _DEV_TASK.search(category)


# 백엔드 유형 저장소의 AGENTS.md 표시 (templates/AGENTS.md의 {{TARGET}}이 "화면 없음"으로 채워진다)
SCREENLESS_MARK = "**화면 대상**: 화면 없음"


def screen_task(title: str, rules: str = "") -> bool:
    """이 저장소에서 화면 작업인지: 화면이 없는 저장소(백엔드)면 제목이 '회원: 로그인 API'처럼 보여도 아니다 (2026-12-22 점검)"""
    return SCREENLESS_MARK not in (rules or "") and is_screen_task(title)


def target_of(rules: str) -> str:
    """AGENTS.md에 적힌 화면 대상 (pc·mobile, 적혀 있지 않으면 반응형)"""
    m = re.search(r"\*\*화면 대상\*\*:\s*(PC|Mobile) Only", rules or "")
    return m.group(1).lower() if m else "responsive"


def waiting_items(issues: List[Dict[str, Any]]) -> set:
    """차례가 아직 안 온 작업 이슈 번호 (같은 계획에서 앞 차례가 열려 있는 것). 복구 순찰이 건너뛴다"""
    first: Dict[int, int] = {}
    for i in issues:
        item = item_of(i.get("body"))
        if item:
            first[item[0]] = min(first.get(item[0], item[1]), item[1])
    return {
        i["number"] for i in issues
        if (item := item_of(i.get("body"))) and item[1] > first[item[0]]
    }


def _clean_cell(text: str) -> str:
    return re.sub(r"[*`]", "", text).strip()


def _heading_stage(text: str) -> Optional[int]:
    """절 제목이 몇 단계인지 (단계 이름이 없으면 None, 옛 Phase 0은 1단계로 본다)"""
    m = _STAGE_NUMBER.search(text)
    return max(1, int(m.group(1) or m.group(2))) if m else None


def _roadmap_rows(md: str) -> List[Dict[str, Any]]:
    """ROADMAP의 작업 행(표·체크리스트). 하위 제목은 위 제목의 단계·건너뛰기를 물려받는다 ("### 2단계" 아래 "#### 백엔드"도 2단계)"""
    rows: List[Dict[str, Any]] = []
    # 지금 절을 감싸는 제목들: (깊이, 단계, 건너뛸 절인지)
    parents: List[Tuple[int, Optional[int], bool]] = []
    section, cols = "", None
    for raw in md.splitlines():
        line = raw.strip()
        heading = re.match(r"^(#{2,4})\s+(.*)", line)
        if heading:
            level, section, cols = len(heading.group(1)), _clean_cell(heading.group(2)), None
            parents = [p for p in parents if p[0] < level]
            stage, skip = _heading_stage(section), bool(_SKIP_SECTION.search(section))
            if stage is None:
                stage = parents[-1][1] if parents else None
                skip = skip or bool(parents and parents[-1][2])
                # 번호 없이 "고도화"라고만 쓴 절도 1단계가 아니다
                stage = stage or (3 if _ADVANCED_SECTION.search(section) else None)
            parents.append((level, stage, skip))
            continue
        stage, skip = parents[-1][1:] if parents else (None, False)
        if skip:
            continue
        if line.startswith("|"):
            cells = [_clean_cell(c) for c in line.strip("|").split("|")]
            if cols is None:
                # 머리 행: 열 위치를 찾는다
                find = lambda pattern: next((i for i, c in enumerate(cells) if re.search(pattern, c, re.I)), None)
                cols = {"task": find(r"작업|task"), "status": find(r"상태|status"), "epic": find(r"대분류|epic"), "note": find(r"비고|note")}
                if cols["task"] is None:
                    cols = None
                continue
            if set("".join(cells)) <= set(":- "):
                continue
            cell = {k: cells[i] if i is not None and i < len(cells) else "" for k, i in cols.items()}
            if cell["task"]:
                # 대분류(예: 디자인 시스템)를 앞에 붙여 제목만 보고도 무슨 작업인지 알게 한다
                rows.append({"section": section, "stage": stage, "epic": cell["epic"], "note": cell["note"],
                             "task": f"{cell['epic']}: {cell['task']}" if cell["epic"] else cell["task"],
                             "done": bool(re.search(r"DONE|완료", cell["status"], re.I))})
            continue
        check = re.match(r"^[-*]\s+\[( |x|X)\]\s+(.*)", line)
        if check and _clean_cell(check.group(2)):
            rows.append({"section": section, "stage": stage, "epic": "", "note": "", "task": _clean_cell(check.group(2)), "done": check.group(1) != " "})
    return rows


def parse_roadmap(md: str) -> List[Tuple[str, str]]:
    """ROADMAP에서 아직 안 한 작업 (절 제목, 작업) 목록"""
    return [(r["section"], r["task"]) for r in _roadmap_rows(md) if not r["done"]][:MAX_PLAN_ITEMS]


# 한국어·영어·숫자·문장부호가 아닌 글자 (모델이 섞어 쓴 키릴·한자 등). 제목·본문에서 지운다
_FOREIGN = re.compile(r"[\u0400-\u04FF\u4E00-\u9FFF\u3040-\u30FF\u0600-\u06FF\u0E00-\u0E7F]+")
# 실제 웹 배포는 아직 하지 않으므로(2026-12-15 대표 결정) 배포 작업은 이슈로 만들지 않는다
# "쿠폰 배포 화면"처럼 서비스 기능인 배포는 남겨야 하므로, 대분류가 배포이거나 웹 배포를 뜻하는 말일 때만 뺀다
_DEPLOY_EPIC = re.compile(r"(?:^|[·/,&]\s*|및\s*)배포(?=$|[\s·/,&(])|deploy", re.I)
_DEPLOY_TASK = re.compile(r"\bdeploy|vercel|netlify|cloudflare|github pages|(?:웹|프로덕션|운영|서버|자동)\s*배포|배포\s*(?:파이프라인|자동화|설정|환경|준비)", re.I)


def mark_roadmap_done(md: str, title: str) -> str:
    """ROADMAP에서 이 작업(이슈 제목) 행의 상태를 DONE으로 바꾼 글을 돌려준다(못 찾으면 그대로).
    모델이 매번 ROADMAP 상태·진행률을 고치느라 요청을 여러 번 써서 서버가 기계적으로 한다"""
    want = _clean_text(title)[:120]
    lines = md.splitlines()
    task_col = status_col = epic_col = None
    for i, raw in enumerate(lines):
        line = raw.strip()
        if re.match(r"^#{2,4}\s+", line):
            task_col = status_col = epic_col = None
            continue
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if task_col is None:
                for idx, c in enumerate(cells):
                    if re.search(r"작업|task", c, re.I) and task_col is None:
                        task_col = idx
                    if re.search(r"상태|status", c, re.I):
                        status_col = idx
                    if re.search(r"대분류|epic", c, re.I):
                        epic_col = idx
                continue
            if set("".join(cells)) <= set(":- ") or status_col is None or max(task_col, status_col) >= len(cells):
                continue
            task = _clean_cell(cells[task_col])
            epic = _clean_cell(cells[epic_col]) if epic_col is not None and epic_col < len(cells) else ""
            name = _clean_text(f"{epic}: {task}" if epic else task)[:120]
            if name == want:
                # 상태 칸만 바꾸고 나머지 칸과 표 모양은 그대로 둔다
                cells[status_col] = "DONE"
                indent = raw[: len(raw) - len(raw.lstrip())]
                lines[i] = indent + "| " + " | ".join(cells) + " |"
                break
            continue
        check = re.match(r"^(\s*[-*]\s+)\[ \](\s+)(.*)", raw)
        if check and _clean_text(_clean_cell(check.group(3)))[:120] == want:
            lines[i] = f"{check.group(1)}[x]{check.group(2)}{check.group(3)}"
            break
    return "\n".join(lines) + ("\n" if md.endswith("\n") else "")


def _clean_text(text: str) -> str:
    return re.sub(r"\s{2,}", " ", _FOREIGN.sub("", text)).strip()


def _todo(md: str, n: int) -> List[Tuple[str, str]]:
    """n단계에서 아직 안 한 작업 (제목, 설명): 다른 나라 글자는 지우고 웹 배포 작업은 뺀다. 단계를 적지 않은 절은 1단계로 본다"""
    items = []
    for r in _roadmap_rows(md):
        task = _clean_text(r["task"])
        if r["done"] or (r["stage"] or 1) != n or not task or _DEPLOY_EPIC.search(r["epic"]) or _DEPLOY_TASK.search(task):
            continue
        # 제목에는 접두사 없이 작업 내용만 쓰고, 어느 절의 작업인지는 숨은 표식으로 남긴다 (모델은 읽는다)
        note = f"\n\n비고: {_clean_text(r['note'])}" if _clean_text(r["note"]) else ""
        items.append((task[:120].strip(), f"<!-- roadmap-section: {_clean_text(r['section'])} -->\n{task}{note}"))
    return items[:MAX_PLAN_ITEMS]


def plan_items(md: str, backend: bool = False) -> List[Tuple[str, str]]:
    """만들 1단계 작업 (제목, 설명) 전부. 디자인 기준 작업이 없으면 맨 앞에 넣는다(화면이 없는 백엔드 유형은 빼고).
    MAX_STAGE_ITEMS개를 넘는 뒤쪽은 만드는 쪽이 미뤄 둔다"""
    items = _todo(md, 1)
    if not backend and not any(_DESIGN_TASK.search(t) for t, _ in items):
        items.insert(0, DESIGN_ITEM)
    # 미룰 자리 뒤에 디자인 작업이 있으면 맨 앞으로 옮긴다 (밀리면 디자인 토큰 없이 화면을 만들게 된다)
    design = next((i for i, (t, _) in enumerate(items) if _DESIGN_TASK.search(t)), None)
    if design is not None and design >= MAX_STAGE_ITEMS:
        items.insert(0, items.pop(design))
    return items


# 상한을 넘친 작업: 계획 이슈 코멘트에 목록과 숨은 표식으로 남겼다가 만든 작업이 끝나면 다음 단계보다 먼저 만든다 (2026-12-22 대표 결정)
DEFERRED_STARTED = "## 🚀 1단계 남은 작업을 등록했어요"
_DEFERRED_HEAD = re.compile(r"^## ⏳ (\d)단계 작업이 많아")
_DEFERRED_DONE = re.compile(r"^## 🚀 (\d)단계 남은 작업을 등록했어요")
_DEFERRED_RE = re.compile(r"<!--\s*deferred-items:\s*(\[.*?\])\s*-->", re.S)


def deferred_comment(items: List[Tuple[str, str]], n: int = 1) -> str:
    """미룬 작업 알림 코멘트 (설명 속 `-->`가 표식을 끊지 않게 `>`를 JSON 이스케이프로 적는다)"""
    listing = "\n".join(f"- {t}" for t, _ in items)
    data = json.dumps([list(i) for i in items], ensure_ascii=False).replace(">", "\\u003e")
    return (
        f"## ⏳ {n}단계 작업이 많아 일부를 나중 차례로 미뤘어요\n\n한 번에 {MAX_STAGE_ITEMS}개까지만 만들어, 아래 {len(items)}개는 지금 만든 작업이 모두 끝나면 "
        f"{f'{n + 1}단계보다 먼저 ' if n < 3 else ''}만들어요.\n\n{listing}\n<!-- deferred-items: {data} -->"
    )


def deferred_items(comment_heads: List[str]) -> Tuple[int, List[Tuple[str, str]]]:
    """아직 만들지 않은 미룬 작업 (단계, 작업들). 없으면 (0, [])"""
    made = {int(m.group(1)) for h in comment_heads if (m := _DEFERRED_DONE.match(h))}
    for h in comment_heads:
        head, m = _DEFERRED_HEAD.match(h), _DEFERRED_RE.search(h)
        n = int(head.group(1)) if head and m else 0
        # 단계 작업을 다 등록하지 못하고 끊겼으면 그 단계 등록부터 마저 한다
        if not n or n in made or (n > 1 and not any(c.startswith(stage_started(n)) for c in comment_heads)):
            continue
        try:
            return n, [(str(t), str(d)) for t, d in json.loads(m.group(1))]
        except ValueError:
            continue
    return 0, []


def ordinal(n: int) -> str:
    """몇 번째를 우리말로: 첫 번째, 두 번째, … (100부터는 숫자 그대로)"""
    if n == 1:
        return "첫 번째"
    if n >= 100:
        return f"{n}번째"
    tens, ones = divmod(n, 10)
    word = ("", "열", "스물", "서른", "마흔", "쉰", "예순", "일흔", "여든", "아흔")[tens] + \
        ("", "한", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉")[ones]
    return f"{'스무' if n == 20 else word} 번째"


def item_stage(body: Optional[str]) -> Optional[int]:
    """작업 이슈가 몇 단계 작업인지 (2단계부터 본문에 "계획 N단계의"가 붙는다). 작업 이슈가 아니면 None"""
    if not item_of(body):
        return None
    m = re.search(r"계획 (\d)단계의", body or "")
    return int(m.group(1)) if m else 1


def stage_started(n: int) -> str:
    return f"## 🚀 {n}단계 작업을 등록했어요"


def stage_section(md: str, n: int) -> str:
    """n단계 작업 절 글: 제목 줄부터 다음 같은·높은 제목이나 `---` 전까지 (없으면 빈 문자열)"""
    lines = md.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#{2,4})\s+(.*)", line.strip())
        if not m or _heading_stage(m.group(2)) != n:
            continue
        end = len(lines)
        for j in range(i + 1, len(lines)):
            head = re.match(r"^(#{1,6})\s", lines[j].strip())
            if (head and len(head.group(1)) <= len(m.group(1))) or lines[j].strip() == "---":
                end = j
                break
        return "\n".join(lines[i:end]).strip() + "\n"
    return ""


def stage_items(md: str, n: int) -> List[Tuple[str, str]]:
    """n단계 절에서 아직 안 한 작업 이슈 (제목, 설명) 전부. 상한을 넘는 뒤쪽은 만드는 쪽이 미뤄 둔다"""
    return _todo(stage_section(md, n), n)


def next_stage(comment_heads: List[str], open_items: int, md: str) -> Optional[int]:
    """계획 이슈에서 지금 시작할 수 있는 다음 단계 번호 (없으면 None).
    작업을 등록한 계획 이슈이고, 열린 작업이 없고, ROADMAP에 그 단계 절이 있어야 한다"""
    if open_items or not any(h.startswith(PLAN_DONE) for h in comment_heads):
        return None
    started = [int(m.group(1)) for h in comment_heads if (m := _STAGE_STARTED.match(h))]
    n = max(started, default=1) + 1
    return n if stage_section(md, n) else None


def stage_paused(comment_heads: List[str]) -> bool:
    """손으로 종료했거나 다음 단계를 시작하지 못해 멈춘 단계가 있고, 그 뒤로 다음 단계·미룬 작업 등록이나 완성 알림이 없는지 (대표가 다음 단계를 시작할 수 있는지)"""
    paused = [i for i, h in enumerate(comment_heads) if h.startswith((STAGE_PAUSED, STAGE_FAILED))]
    if not paused:
        return False
    moved = [i for i, h in enumerate(comment_heads) if _STAGE_STARTED.match(h) or _DEFERRED_DONE.match(h) or h.startswith(ALL_DONE)]
    return paused[-1] > max(moved, default=-1)


class ProjectMixin:
    """새 프로젝트 진행 (self.github, self.process_stage, self.create_onboarding_issue 등 Orchestrator의 속성을 쓴다)"""

    def start_project_advance(self, repo: str, issue_number: int):
        """프로젝트 계획을 백그라운드로 진행한다 (CI를 기다리는 동안 작업 큐를 붙잡지 않고, 도는 동안 작업 중으로 표시)"""
        self._plan_job(repo, issue_number, self._advance_project(repo, issue_number))

    def _plan_job(self, repo: str, issue_number: int, work):
        """계획 이슈의 오래 걸리는 일(새 프로젝트 준비)을 백그라운드로 돌린다 (같은 계획에서 이미 돌고 있으면 하지 않는다)"""
        key = self.issue_key(repo, issue_number)
        if key in self._deliveries and not self._deliveries[key].done():
            work.close()
            return
        job = asyncio.create_task(work)
        self._deliveries[key] = job
        self._delivery_since[key] = time.time()
        self._preparing.add(key)

        def _done(_j, k=key):
            self._deliveries.pop(k, None)
            self._delivery_since.pop(k, None)
            self._preparing.discard(k)

        job.add_done_callback(_done)

    async def _advance_project(self, repo: str, issue_number: int):
        try:
            await self._project_steps(repo, issue_number)
        except Exception as e:
            logger.warning(f"새 프로젝트 진행 실패 ({repo}#{issue_number}): {e}")
            await asyncio.to_thread(
                self.github.add_comment, repo, issue_number,
                f"## ⚠️ 새 프로젝트 진행이 멈췄어요\n\n{e}\n\n복구 순찰이 끊긴 단계부터 다시 시도해요(3번까지).",
            )
            mac_notify.notify(f"작업 멈춤: {repo.split('/')[-1]} 새 프로젝트", str(e), key=f"project:{repo}")

    async def _say(self, repo: str, issue_number: int, header: str, note: str):
        await asyncio.to_thread(self.github.add_comment, repo, issue_number, f"{header}\n\n{note}")

    async def _project_steps(self, repo: str, issue_number: int):
        """끝나지 않은 단계부터 차례로 진행한다 (각 단계는 다시 해도 안전하다)"""
        github = self.github
        issue = await asyncio.to_thread(github.get_issue, repo, issue_number)
        form = form_of(issue.get("body")) or ProjectForm.parse({})
        # 옛 제목으로 달린 단계 코멘트도 끝난 단계로 본다
        done = {normalize_header(c.get("body", "").split("\n", 1)[0]) for c in await asyncio.to_thread(github.get_comments, repo, issue_number)}

        if SETUP_DONE not in done:
            notes = []
            for label, fn in (("Dependabot 보안 경고", github.enable_vulnerability_alerts), ("Dependabot 보안 업데이트", github.enable_security_updates)):
                try:
                    await asyncio.to_thread(fn, repo)
                    notes.append(f"- {label}를 켰어요.")
                    if fn == github.enable_security_updates:
                        # 켠 시각을 남겨야 자동 점검이 Dependabot의 수정 PR을 24시간 기다린다 (없으면 곧바로 "대표 조치 필요"로 올렸다)
                        inspection_fix.mark_security_updates_enabled(repo)
                except Exception as e:
                    notes.append(f"- {label}를 켜지 못했어요: {e} (자동 점검이 다시 시도해요)")
            await self._say(repo, issue_number, SETUP_DONE, "\n".join(notes))

        if SCAFFOLD_DONE not in done:
            await self._ensure_scaffold(repo, issue_number, form)

        if AGENTS_DONE not in done:
            note = await commit_agents_md(github, repo, form)
            await self._say(repo, issue_number, AGENTS_DONE, note)

        if BASE_DOCS_DONE not in done:
            # 양식과 package.json만으로 정확히 만들 수 있는 기본 문서는 모델 없이 서버가 만든다 (빠르고 리뷰 지적이 적다)
            note = await commit_base_docs(github, repo, form)
            await self._say(repo, issue_number, BASE_DOCS_DONE, note)

        if DESIGN_DOC_DONE not in done:
            # qwen이 레퍼런스를 브라우저로 직접 열어 전체 레이아웃을 캡처·분석하고 docs/DESIGN.md를 쓴다 (이후 모든 화면의 기준)
            # 디자인 기준을 쓰는 동안 현황에 따로 알린다 (지금 하는 일에 '디자인 기준 작성'으로 보이게)
            key = self.issue_key(repo, issue_number)
            self._designing.add(key)
            try:
                note = await self._commit_design_doc(repo, form)
            finally:
                self._designing.discard(key)
            await self._say(repo, issue_number, DESIGN_DOC_DONE, note)

        if DOCS_STARTED not in done:
            # 문답(1단계)은 양식이, 기본 문서(3단계)는 위 단계가 대신하므로 ROADMAP(2단계)만 모델이 쓴다.
            # 끝나면 이 이슈를 대기로 다시 시작한다 (finish_onboarding_step이 3단계를 건너뜀)
            step = await self.create_onboarding_issue(repo, 2, issue_number)
            await self._say(repo, issue_number, DOCS_STARTED, f"#{step.get('number')}에서 전체 작업 계획(`docs/ROADMAP.md`)을 만들고 있어요.")
            return

        if PLAN_DONE not in done:
            opened = await asyncio.to_thread(github.get_issues, repo, "open")
            if any(onboarding.parent_of(i.get("body")) == issue_number for i in opened):
                return  # 문서 온보딩이 아직 진행 중
            await self._create_plan_items(repo, issue_number)
        elif not issue_is_closed(issue):
            # 완료 코멘트를 남기고 닫기 전에 끊겼다: 마저 닫고 첫 작업을 시작한다
            await asyncio.to_thread(github.replace_label_group, repo, issue_number, "stage/", "stage/closed")
            await asyncio.to_thread(github.set_issue_state, repo, issue_number, "closed")
            await self._broadcast_stage(issue_number, repo, "closed")
            await self._start_first(repo, await self._plan_issues(repo, issue_number))

    async def _ensure_scaffold(self, repo: str, issue_number: int, form: ProjectForm):
        """개발 뼈대: 이미 있으면 건너뛰고, 열린 뼈대 PR이 있으면 이어서 감시하고, 없으면 만들어 PR을 올린다"""
        from delivery import DeliveryPipeline
        import scaffold

        github = self.github
        # JS/TS(package.json)나 Java(build.gradle·pom.xml) 뼈대 파일이 하나라도 있으면 그대로 쓴다
        for build_file in scaffold.SCAFFOLD_FILES:
            if scaffold.has_scaffold(await asyncio.to_thread(github.read_file, repo, build_file)):
                await self._say(repo, issue_number, SCAFFOLD_DONE, f"기본 브랜치에 이미 개발 뼈대({build_file})가 있어 그대로 써요.")
                return
        pulls = await asyncio.to_thread(github.repo_snapshot, repo)
        existing = next((p for p in pulls.get("open_pulls", []) if p["title"].startswith("chore: 개발 뼈대")), None)
        if existing:
            pr_number = existing["number"]
            branch = (await asyncio.to_thread(github.get_pr_info, repo, pr_number))["branch"]
        else:
            owner, name = repo.split("/", 1)
            branch = f"{SCAFFOLD_BRANCH_PREFIX}{int(time.time())}"
            token = os.getenv("GITHUB_TOKEN", "")
            agent = self.get_agent(Stage.DEVELOPMENT)
            workspace = agent.workspace

            def build() -> bool:
                path = workspace.ensure_repo(owner, name, token)
                # 차례를 기다리는 사이 다른 작업이 뼈대를 병합했으면 그 설정을 덮어쓰지 않는다
                if any((path / f).is_file() and scaffold.has_scaffold((path / f).read_text(encoding="utf-8")) for f in scaffold.SCAFFOLD_FILES):
                    return False
                workspace.create_branch(path, branch)
                scaffold.build_scaffold(path, form)
                # Java만이면 패키지 매니저 대신 빌드 도구를 적는다
                tool = form.choices.get("build_tool", "Gradle") if scaffold.java_dir(form) == "" else form.package_manager
                workspace.commit_changes(path, f"chore: 개발 뼈대 ({scaffold.framework_of(form)}, {tool})")
                workspace.push_branch(path, branch, token)
                return True

            # 개발·PR 수정과 같은 작업 폴더를 쓴다: 겹치면 서로의 변경을 지운다
            async with self.workspace_lock(repo):
                built = await asyncio.to_thread(build)
            if not built:
                await self._say(repo, issue_number, SCAFFOLD_DONE, "기본 브랜치에 이미 개발 뼈대가 있어 그대로 써요.")
                return
            base = await asyncio.to_thread(github.default_branch, repo)
            pr = await asyncio.to_thread(
                github.create_pr, repo, f"chore: 개발 뼈대 ({scaffold.framework_of(form)})",
                f"관련 이슈: #{issue_number}\n\n공식 생성 도구로 만든 개발 뼈대와 CI, `dependabot.yml`입니다({app_name.get()}가 자동으로 만듦).",
                branch, base,
            )
            pr_number = pr["number"]

        async def progress(message: str):
            await asyncio.to_thread(github.add_comment, repo, issue_number, f"🏗️ **개발 뼈대**: {message}")

        await progress(f"PR #{pr_number}의 CI를 기다리고 있어요(리뷰는 기다리지 않아요). 실패하면 개발 에이전트가 고쳐요.")
        # 서버가 정해진 방식으로 만든 뼈대라 CodeRabbit 리뷰는 기다리지 않고 CI만 본다
        fixer = self.tracked_fixer(repo, issue_number, self.get_agent(Stage.DEVELOPMENT).fix_pull_request)
        result = await DeliveryPipeline(github, fixer, progress, None, use_review=False).run(repo, issue_number, pr_number, branch)
        if not result.merged:
            raise RuntimeError(f"개발 뼈대 PR #{pr_number}을 병합하지 못했어요: {result.message}")
        await self._say(repo, issue_number, SCAFFOLD_DONE, f"PR #{pr_number}을 병합했어요. {result.message}")

    async def _commit_design_doc(self, repo: str, form: ProjectForm) -> str:
        """qwen이 레퍼런스를 분석해 쓴 DESIGN.md를 PR로 올려 바로 병합한다 (문서라 리뷰를 기다리지 않는다). 이미 있으면 그대로 쓴다"""
        import design_doc

        github = self.github
        # 화면이 없는 백엔드 프로젝트는 디자인 기준이 필요 없다 (모델·캡처 시간을 쓰지 않는다, 2026-12-22 점검)
        if form.project_type == "backend":
            return "화면이 없는 백엔드 프로젝트라 디자인 기준을 만들지 않아요."
        if (await asyncio.to_thread(github.read_file, repo, design_doc.DESIGN_PATH)).strip():
            return f"저장소에 `{design_doc.DESIGN_PATH}`가 이미 있어 그대로 써요."
        content = None
        # 서버가 레퍼런스 첫 화면을 찍고 계산된 값을 뽑아 둔다 (모델 없이, 이후 작업이 바꾸지 못하는 기준. 2026-12-19 대표 결정)
        captured: Dict[str, bytes] = {}
        values = ""
        if await asyncio.to_thread(agent_runner.enabled, "design-doc"):
            # 앞선 시도에서 이미 올린 값이 있으면 다시 찍지 않는다
            fixed, _ = design_ref.reference_of(await asyncio.to_thread(github.read_file, repo, design_ref.REFERENCE_JSON))
            url = design_doc.first_url(form.design_refs)
            if fixed:
                values = design_ref.summary(fixed)
            elif url:
                captured, values = await asyncio.to_thread(self._capture_reference, url, form.target)
            content = await asyncio.to_thread(design_doc.write_design_doc, repo, form.design_refs, reference_values=values, target=form.target)
        elif os.getenv("AGENT_RUNNER", "1") != "0":
            # 실행기가 꺼진 것(Colima 종료 등)은 건너뛰지 않고 멈춘다: 디자인 기준 없이 이후 작업이 모두 진행된다
            reasons = " / ".join(await asyncio.to_thread(agent_runner.problems)) or "브라우저 실행 이미지를 쓸 수 없어요"
            raise RuntimeError(f"디자인 기준을 쓰지 못했어요: {reasons}")
        else:
            return "실행기를 꺼 두어 디자인 기준 없이 진행해요."
        # 문서를 못 썼어도 찍은 레퍼런스 값은 올린다: 이 값이 없으면 이후 화면 비교가 모두 꺼진다
        files = {**({design_doc.DESIGN_PATH: content} if content else {}), **captured}
        pr = await self._merge_design_files(repo, files) if files else None
        if not content:
            raise RuntimeError("디자인 기준을 쓰지 못했어요: 모델이 쓸 수 있는 문서를 내지 못했어요")
        return f"디자인 레퍼런스를 직접 보고 `{design_doc.DESIGN_PATH}`를 써서 PR #{pr}로 병합했어요."

    async def _merge_design_files(self, repo: str, files: Dict[str, Any]) -> int:
        """디자인 기준·레퍼런스 캡처를 한 PR로 올려 바로 병합한다 (PR 번호)"""
        github = self.github
        base = await asyncio.to_thread(github.default_branch, repo)
        branch = f"docs/design-{int(time.time())}"
        await asyncio.to_thread(github.create_branch, repo, base, branch)
        for path, data in files.items():
            await asyncio.to_thread(github.put_file, repo, path, data, f"docs: 디자인 기준 추가 ({path.rsplit('/', 1)[-1]})", branch)
        pr = await asyncio.to_thread(
            github.create_pr, repo, "docs: 디자인 기준 추가",
            "개발자가 디자인 레퍼런스를 브라우저로 열어 구조를 분석해 쓴 디자인 기준과, 서버가 찍은 레퍼런스 값입니다.", branch, base,
        )
        merged = await asyncio.to_thread(github.squash_merge_pr, repo, pr["number"])
        if not merged.get("merged"):
            raise RuntimeError(f"디자인 기준 PR #{pr['number']}을 병합하지 못했어요: {merged.get('message')}")
        return pr["number"]

    @staticmethod
    def _capture_reference(url: str, target: str = "responsive") -> Tuple[Dict[str, bytes], str]:
        """레퍼런스를 찍어 저장소에 올릴 파일(경로 → 내용)과 지시에 넣을 값 요약을 돌려준다. 실패하면 빈 값 (디자인 기준 작성은 막지 않는다)"""
        import design_ref
        import design_doc
        work = design_doc.capture_root() / f".ref-{uuid.uuid4().hex[:8]}"
        work.mkdir(parents=True, exist_ok=True)
        try:
            values = design_ref.capture_reference(url, work, target)
            if not values:
                return {}, ""
            files = {f"{design_ref.DESIGN_DIR}{p.name}": p.read_bytes() for p in sorted((work / "design").iterdir()) if p.is_file()}
            return files, design_ref.summary(values)
        except OSError as e:
            logger.warning(f"레퍼런스 캡처 파일을 읽지 못했습니다 (없이 진행): {e}")
            return {}, ""
        finally:
            shutil.rmtree(work, ignore_errors=True)

    async def _plan_issues(self, repo: str, plan_number: int) -> List[Dict[str, Any]]:
        """이 계획의 작업 이슈 전부 (닫힌 것도, 차례순)"""
        everything = await asyncio.to_thread(self.github.get_issues, repo, "all")
        return sorted((i for i in everything if (it := item_of(i.get("body"))) and it[0] == plan_number), key=lambda i: item_of(i["body"])[1])

    async def _create_items(self, repo: str, plan_number: int, items: List[Tuple[str, str]], n: int) -> List[Dict[str, Any]]:
        """n단계 작업을 같은 계획의 다음 차례로 이슈로 만든다. 등록하다 끊겨 다시 하는 것이면 이미 만든 작업은 그대로 쓴다"""
        existing = await self._plan_issues(repo, plan_number)
        made = [i for i in existing if item_stage(i["body"]) == n]
        order = item_of(existing[-1]["body"])[1] if existing else 0
        result = []
        for k, (title, desc) in enumerate(items, 1):
            same = next((i for i in made if i.get("title") == title), None)
            if same:
                # 제목이 같은 작업이 둘이면 하나씩 짝짓는다
                made.remove(same)
                result.append(same)
                continue
            order += 1
            where = f"#{plan_number} 계획의 {ordinal(order)} 작업" if n == 1 else f"#{plan_number} 계획 {n}단계의 {ordinal(k)} 작업"
            body = f"<!-- plan-item: parent={plan_number} order={order} -->\n{desc}\n\n{where}"
            result.append(await asyncio.to_thread(self.github.create_issue, repo, title, body, ["priority/보통", "stage/pending"]))
        return result

    async def _start_first(self, repo: str, issues: List[Dict[str, Any]]):
        """차례순 작업 가운데 가장 앞선 열린 것을 지금 단계부터 시작한다. 보류·멈춤이면 시작하지 않는다 (대표가 카드를 옮겨야 이어 간다)"""
        nxt = next((i for i in issues if not issue_is_closed(i)), None)
        if not nxt or self._is_active(repo, nxt["number"]) or {HOLD_LABEL, STOPPED_LABEL} & set(nxt.get("labels") or []):
            return
        await self.process_stage(_stage_label(nxt) or "pending", nxt["number"], repo)

    async def _defer(self, repo: str, plan_number: int, items: List[Tuple[str, str]], n: int) -> List[Tuple[str, str]]:
        """상한을 넘는 작업은 목록을 알려 두고 나중 차례로 미룬다. 지금 만들 작업을 돌려준다"""
        rest = items[MAX_STAGE_ITEMS:]
        if rest:
            comments = await asyncio.to_thread(self.github.get_comments, repo, plan_number)
            if not any((m := _DEFERRED_HEAD.match(c.get("body") or "")) and int(m.group(1)) == n for c in comments):
                await asyncio.to_thread(self.github.add_comment, repo, plan_number, deferred_comment(rest, n))
        return items[:MAX_STAGE_ITEMS]

    async def _create_plan_items(self, repo: str, issue_number: int):
        """ROADMAP을 작업 이슈로 쪼개고 첫 작업을 시작한 뒤, 계획 이슈를 닫는다"""
        roadmap = await asyncio.to_thread(self.github.read_file, repo, "docs/ROADMAP.md")
        plan = await asyncio.to_thread(self.github.get_issue, repo, issue_number)
        form = form_of(plan.get("body"))
        everything = plan_items(roadmap, backend=bool(form and form.project_type == "backend"))
        # 읽은 작업이 없는데 닫으면 아무 일도 하지 않은 채 끝난 것처럼 보인다 (서버가 넣은 디자인 토큰 작업은 세지 않는다)
        if all(item == DESIGN_ITEM for item in everything):
            raise RuntimeError("`docs/ROADMAP.md`에서 1단계 작업을 찾지 못했어요. 1단계 절에 작업 표나 체크리스트가 있는지 확인해 주세요")
        # 상한까지만 먼저 만들고 넘친 작업은 나중 차례로 미룬다 (서버가 넣은 디자인 토큰 작업 때문에 넘쳐도 같다)
        items = await self._defer(repo, issue_number, everything, 1)
        rest = len(everything) - len(items)
        created = await self._create_items(repo, issue_number, items, 1)
        listing = "\n".join(f"{n}. #{i['number']}" for n, i in enumerate(created, 1))
        later = f"넘친 1단계 작업 {rest}개는 이 작업들이 끝나면 2단계보다 먼저 만들어요.\n\n" if rest else ""
        await self._close_without_qa(
            repo, issue_number, PLAN_DONE,
            f"`docs/ROADMAP.md`에서 1단계 작업 {len(created)}개를 이슈로 만들었어요. 한 번에 하나씩 차례로 진행하고 있어요.\n\n{listing}\n\n{later}"
            "1단계가 끝나면 2단계, 그다음 3단계 작업을 자동으로 이어서 만들어요.",
        )
        await self._start_first(repo, created)

    async def start_next_plan_item(self, repo: str, closed_body: Optional[str], merged: bool = True):
        """작업 이슈 하나가 끝나면 같은 계획의 다음 차례를 시작한다 (이미 단계가 옮겨져 있으면 그 단계부터 이어 간다).
        merged=False(대표가 손으로 종료)면 그 단계가 모두 끝나도 다음 단계는 만들지 않는다 (2026-12-22 대표 결정)"""
        item = item_of(closed_body)
        if not item:
            return
        opened = await asyncio.to_thread(self.github.get_issues, repo, "open")
        others = sorted((i for i in opened if (it := item_of(i.get("body"))) and it[0] == item[0] and it[1] != item[1]),
                        key=lambda i: item_of(i["body"])[1])
        for other in others:
            # 방금 닫은 이슈가 목록에 잠깐 남아 있을 수 있어(GitHub 목록 지연) 하나씩 다시 본다
            if issue_is_closed(await asyncio.to_thread(self.github.get_issue, repo, other["number"])):
                continue
            # 가장 앞선 열린 작업만 본다: 차례가 아닌 작업을 닫았을 때 그 뒤 작업이 앞질러 나오지 않게
            await self._start_first(repo, [other])
            return
        # 같은 계획의 열린 작업이 더 없으면 그 단계가 끝난 것이다
        await self._finish_stage(repo, item[0], merged=merged)

    async def _finish_stage(self, repo: str, plan_number: int, merged: bool = True) -> bool:
        """한 단계의 작업이 모두 끝났다: 미룬 1단계 작업이 있으면 먼저 만들고, 마지막 작업이 병합으로 끝났으면 다음 단계를 시작하거나
        완성을 알린다 (대표 확인 없이, 2026-12-19 대표 결정). 같은 계획에서 이미 도는 중이면 하지 않는다 (순찰과 겹쳐 두 번 만들지 않게)"""
        key = self.issue_key(repo, plan_number)
        if key in self._finishing_stages:
            return False
        self._finishing_stages.add(key)
        try:
            return await self._advance_stage(repo, plan_number, merged)
        except Exception as e:
            logger.warning(f"다음 단계 시작 실패 ({repo}#{plan_number}): {e}")
            await asyncio.to_thread(
                self.github.add_comment, repo, plan_number,
                f"{STAGE_FAILED}\n\n{e}\n\n원인을 해결한 뒤 대시보드에서 이 이슈의 상세 창을 열고 **다음 단계 시작**을 눌러 주세요.",
            )
            mac_notify.notify(f"작업 멈춤: {repo.split('/')[-1]} 다음 단계", str(e), key=f"stage:{repo}")
            return False
        finally:
            self._finishing_stages.discard(key)

    async def _advance_stage(self, repo: str, plan_number: int, merged: bool = True) -> bool:
        """_finish_stage의 본체. 무언가 했으면 True (이미 완성을 알렸거나 열린 작업이 있으면 False)"""
        comments = await asyncio.to_thread(self.github.get_comments, repo, plan_number)
        heads = [c.get("body") or "" for c in comments]
        if any(h.startswith(ALL_DONE) for h in heads):
            return False
        # 넘쳐서 미룬 작업은 같은 단계라 손으로 종료했어도 만든다
        stage, rest = deferred_items(heads)
        if rest:
            await self._start_deferred(repo, plan_number, stage, rest)
            return True
        if not merged:
            await asyncio.to_thread(
                self.github.add_comment, repo, plan_number,
                f"{STAGE_PAUSED}\n\n마지막 작업을 손으로 종료해 다음 단계는 시작하지 않았어요. "
                "이어 가려면 대시보드에서 이 이슈의 상세 창을 열고 **다음 단계 시작**을 눌러 주세요.",
            )
            return True
        # 막 만든 다음 단계 작업을 못 보고 또 만들지 않게 열린 작업을 본다. 목록에는 방금 닫은 이슈가 남기도 해 하나씩 다시 확인한다
        opened = await asyncio.to_thread(self.github.get_issues, repo, "open")
        for i in opened:
            it = item_of(i.get("body"))
            if it and it[0] == plan_number and not issue_is_closed(i) and not issue_is_closed(
                    await asyncio.to_thread(self.github.get_issue, repo, i["number"])):
                return False
        roadmap = await asyncio.to_thread(self.github.read_file, repo, "docs/ROADMAP.md")
        if not (roadmap or "").strip():
            raise RuntimeError("`docs/ROADMAP.md`를 찾지 못했어요")
        n = next_stage(heads, 0, roadmap)
        if n:
            # 절은 있는데 작업을 하나도 못 읽으면 다 끝난 것이 아니라 형식이 다른 것이다
            if not _roadmap_rows(stage_section(roadmap, n)):
                raise RuntimeError(f"`docs/ROADMAP.md`의 {n}단계 절에서 작업을 찾지 못했어요. 작업 표나 체크리스트가 있는지 확인해 주세요")
            await self.start_stage(repo, plan_number, n, roadmap)
            return True
        await asyncio.to_thread(
            self.github.add_comment, repo, plan_number,
            f"{ALL_DONE}\n\n`docs/ROADMAP.md`의 모든 단계 작업이 끝났어요. 더 할 일은 이슈로 등록해 주세요.",
        )
        mac_notify.notify(f"완성: {repo.split('/')[-1]}", "고도화까지 모든 단계가 끝났어요.", key=f"done:{repo}")
        return True

    async def _start_deferred(self, repo: str, plan_number: int, n: int, items: List[Tuple[str, str]]):
        """미뤄 둔 n단계 작업을 같은 계획의 다음 차례로 만들고 첫 작업을 시작한다"""
        created = await self._create_items(repo, plan_number, items, n)
        listing = "\n".join(f"{k}. #{i['number']}" for k, i in enumerate(created, 1))
        await asyncio.to_thread(
            self.github.add_comment, repo, plan_number,
            f"## 🚀 {n}단계 남은 작업을 등록했어요\n\n미뤄 둔 {n}단계 작업 {len(created)}개를 이슈로 만들었어요. 끝나면 다음으로 넘어가요.\n\n{listing}",
        )
        await self._start_first(repo, created)

    async def recover_stages(self, repo: str) -> List[str]:
        """복구 순찰: 닫힌 계획 이슈에서 작업이 모두 닫혔고 마지막 작업이 병합으로 끝났으면 다음 단계를 이어 간다.
        병합 뒤 처리 중에 서버가 꺼지면 다음 단계 전환이 끊겼다 (계획 이슈는 닫혀 있어 열린 이슈 순찰이 보지 못했다)"""
        everything = await asyncio.to_thread(self.github.get_issues, repo, "all")
        resumed: List[str] = []
        for plan in everything:
            if plan.get("state") != "closed" or not is_plan(plan.get("body")):
                continue
            items = [i for i in everything if (it := item_of(i.get("body"))) and it[0] == plan["number"]]
            if not items or any(i.get("state") != "closed" for i in items):
                # 단계가 진행 중이면 다음 경계에서 다시 세도록 시도 횟수를 지운다
                self._recovery_attempts.pop(f"{repo}#{plan['number']}:next-stage", None)
                continue
            last = max(items, key=lambda i: i.get("closed_at") or "")
            comments = await asyncio.to_thread(self.github.get_comments, repo, last["number"])
            if not any(has_header(c.get("body") or "", MERGED_HEADER) for c in comments):
                continue
            # 실패가 되풀이돼도 순찰마다 실패 코멘트를 쌓지 않게 3번까지만 (이미 완성한 계획도 3번 뒤에는 읽지 않는다)
            if not self._take_attempt(repo, plan["number"], "next-stage"):
                continue
            # 이미 완성을 알린 계획은 아무것도 하지 않으므로 다시 시작한 목록에 넣지 않는다
            if await self._finish_stage(repo, plan["number"], merged=True):
                resumed.append(f"{repo}#{plan['number']}:next-stage")
        return resumed

    async def start_stage(self, repo: str, plan_number: int, n: int, roadmap: str):
        """ROADMAP의 n단계 작업을 같은 계획의 다음 차례로 이슈로 만들고 첫 작업을 시작한다"""
        created = await self._create_items(repo, plan_number, await self._defer(repo, plan_number, stage_items(roadmap, n), n), n)
        listing = "\n".join(f"{k}. #{i['number']}" for k, i in enumerate(created, 1)) or "(ROADMAP의 이 단계 작업이 이미 모두 끝나 있어요)"
        await asyncio.to_thread(
            self.github.add_comment, repo, plan_number,
            f"{stage_started(n)}\n\n{n - 1}단계 작업을 모두 마쳐 {n}단계 작업 {len(created)}개를 이슈로 만들었어요. 한 번에 하나씩 차례로 진행해요.\n\n{listing}",
        )
        mac_notify.notify(f"{n}단계 시작: {repo.split('/')[-1]}", f"{n - 1}단계가 끝나 {n}단계 작업 {len(created)}개를 시작해요.", key=f"stage{n}:{repo}")
        if created:
            await self._start_first(repo, created)
        else:
            # 그 단계 절에 남은 작업이 없으면 다음 단계(또는 완성)로 바로 넘어간다 (이미 _finish_stage 안이라 잠금 없이 부른다)
            await self._advance_stage(repo, plan_number)

    async def is_plan_item_turn(self, repo: str, body: Optional[str]) -> bool:
        """작업 이슈가 지금 차례인지 (같은 계획에서 앞 차례가 열려 있지 않음). 작업 이슈가 아니면 항상 True"""
        item = item_of(body)
        if not item:
            return True
        opened = await asyncio.to_thread(self.github.get_issues, repo, "open")
        for i in opened:
            if (it := item_of(i.get("body"))) and it[0] == item[0] and it[1] < item[1]:
                # 목록에는 방금 닫힌 이슈가 잠깐 남을 수 있어, 이슈 하나를 다시 조회해 정말 열려 있는지 본다
                if not issue_is_closed(await asyncio.to_thread(self.github.get_issue, repo, i["number"])):
                    return False
        return True


async def commit_base_docs(github: Any, repo: str, form: ProjectForm) -> str:
    """기본 문서 5종을 한 PR로 올려 바로 병합한다 (서버가 만든 문서라 리뷰를 기다리지 않는다)"""
    import project_docs

    # 이미 기본 문서가 있으면(옛 흐름이나 사람이 만든 저장소) 덮어쓰지 않는다. CHANGELOG로 알아본다
    if (await asyncio.to_thread(github.read_file, repo, "CHANGELOG.md")).strip():
        return "저장소에 기본 문서(CHANGELOG.md)가 이미 있어 그대로 써요."
    package_json = await asyncio.to_thread(github.read_file, repo, "package.json")
    files = project_docs.base_docs(repo, form, package_json)
    base = await asyncio.to_thread(github.default_branch, repo)
    branch = f"docs/base-docs-{int(time.time())}"
    await asyncio.to_thread(github.create_branch, repo, base, branch)
    for path, content in files.items():
        await asyncio.to_thread(github.put_file, repo, path, content, f"docs: 기본 문서 {path}", branch)
    pr = await asyncio.to_thread(
        github.create_pr, repo, "docs: 기본 문서 (README·CHANGELOG·CLAUDE·DEVELOPMENT·DEPLOYMENT)",
        "양식과 package.json으로 서버가 만든 기본 문서입니다(v0.1.0).", branch, base,
    )
    merged = await asyncio.to_thread(github.squash_merge_pr, repo, pr["number"])
    if not merged.get("merged"):
        raise RuntimeError(f"기본 문서 PR #{pr['number']}을 병합하지 못했어요: {merged.get('message')}")
    note = f"기본 문서 {len(files)}종({', '.join(files)})을 PR #{pr['number']}로 올려 병합했어요."
    # CHANGELOG 0.1.0의 릴리스도 만든다: 없으면 생성 직후 점검이 "릴리스가 하나도 없습니다" 경고를 낸다
    try:
        tag = await asyncio.to_thread(github.release_from_changelog, repo)
        if tag:
            note += f" 첫 릴리스 `{tag}`도 발행했어요."
    except Exception as e:
        # 릴리스는 부가 작업이라 실패해도 준비는 이어 간다 (점검 경고로 다시 드러난다)
        logger.warning(f"첫 릴리스를 만들지 못했습니다 ({repo}): {e}")
    return note


async def commit_agents_md(github: Any, repo: str, form: ProjectForm) -> str:
    """양식으로 만든 AGENTS.md를 PR로 올려 병합한다. 이미 있으면 덮어쓰지 않는다 (결과 안내 문구 반환)"""
    if (await asyncio.to_thread(github.get_agents_md, repo)).strip():
        return "저장소에 있던 `AGENTS.md`를 그대로 써요(양식 내용으로 덮어쓰지 않음)."
    content = render_agents_md(repo, form)
    if not content:
        raise RuntimeError("templates/AGENTS.md 틀을 읽지 못했어요")
    base = await asyncio.to_thread(github.default_branch, repo)
    # 다시 시도해도 이름이 겹치지 않도록 시각을 붙인다
    branch = f"chore/agents-md-{int(time.time())}"
    await asyncio.to_thread(github.create_branch, repo, base, branch)
    await asyncio.to_thread(github.put_file, repo, "AGENTS.md", content, "docs: 프로젝트 설정 양식으로 AGENTS.md 추가", branch)
    pr = await asyncio.to_thread(
        github.create_pr, repo, "docs: 프로젝트 설정 양식으로 AGENTS.md 추가",
        "대시보드의 프로젝트 설정 양식(기술 스택, 서비스 개요, 주요 기능, 디자인 레퍼런스)으로 만든 에이전트 규칙입니다.", branch, base
    )
    merged = await asyncio.to_thread(github.squash_merge_pr, repo, pr["number"])
    if not merged.get("merged"):
        raise RuntimeError(f"AGENTS.md PR #{pr['number']}을 병합하지 못했어요: {merged.get('message')}")
    return f"양식으로 만든 `AGENTS.md`를 PR #{pr['number']}로 올려 병합했어요."
