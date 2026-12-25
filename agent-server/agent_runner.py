"""
에이전트 실행기: 개발자(`DEVELOPMENT_MODEL`)를 OpenCode로 돌려, 작업 폴더 사본에서 직접 읽고·고치고·명령을 실행하게 한다.
화면 작업과 디자인 기준 작성은 브라우저가 든 이미지에서 돌려 디자인 레퍼런스를 직접 열고 캡처해 보게 한다(v2.0.0).

대표가 OpenCode로 하던 방식 그대로다(v1.0.0 다시 설계, docs/WORKFLOW.md "개발 자세히"). 모델이 맥에서 명령을 실행하지 않도록 Docker 안에서만 돌리고,
작업 폴더는 깨끗한 사본(.git·.env* 제외)으로만 넘긴다. 끝나면 바뀐·새·지운 파일만 작업 폴더로 가져온다.
Docker나 이미지가 없으면 enabled()가 False라 호출한 쪽이 예비 방식을 쓴다.
"""

import json
import os
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set

import container_guard
import local_check
import policy
from llm.client import MODEL_LOCK, free_other_models, reload_if_stale
from logger import get_logger
from redact import redact

logger = get_logger("agent_runner")

IMAGE = os.getenv("AGENT_IMAGE", "pixelcorp-agent:2.5.1-jdk21")
# 브라우저가 든 이미지를 쓰는 실행 방식 (design-doc: 준비 단계의 디자인 기준 작성, screen: 레퍼런스를 보며 하는 화면 작업 개발)
BROWSER_ROLES = ("design-doc", "screen")
# 개발하는 역할 (헤맴 바로잡기와 끼어들기 대상)
DEVELOPER_ROLES = ("developer", "screen")
# 브라우저 이미지: Playwright MCP가 들어 있어 화면 작업·디자인 기준 작성에서 레퍼런스를 직접 열고 캡처해서 본다 (환경변수 이름은 호환을 위해 그대로)
DESIGNER_IMAGE = os.getenv("DESIGNER_IMAGE", "pixelcorp-designer:2.5.1-jdk21")
# 컨테이너에서 맥의 LM Studio에 닿는 주소
LLM_URL = os.getenv("AGENT_LLM_URL", "http://host.docker.internal:1234/v1")
TIMEOUT_SECONDS = int(os.getenv("AGENT_TIMEOUT_SECONDS", "2400"))
# 모델에게 돌려줄 실행 기록 끝부분 길이
LOG_TAIL_CHARS = 4000
# 모델 적재 실패 표식과 다시 하기 전 기다리는 시간 (앞 모델이 내려갈 여유)
_LOAD_FAILED = "Failed to load model"
LOAD_RETRY_SECONDS = int(os.getenv("AGENT_LOAD_RETRY_SECONDS", "30"))
# 안 쓰는 OpenCode 도구 (대표 설정: webfetch·task·todo·question·skill·plan·batch 끔. execute는 코드 모드)
_UNUSED_TOOLS = ("webfetch", "websearch", "subagent", "task", "todowrite", "todoread", "question", "skill",
                 "plan_enter", "plan_exit", "batch", "execute")
# OpenCode에 알려 줄 문맥 한도(토큰). 너무 작으면 요약이 잦아 파일을 다시 읽느라 느려지고(60000에서 확인),
# 너무 크면 LM Studio가 메모리 부족으로 거절한다(88k에서 colima 16GB일 때). colima 8GB 기준 100000
CONTEXT_TOKENS = int(os.getenv("AGENT_CONTEXT_TOKENS", "100000"))


def _compaction_buffer() -> str:
    """OpenCode가 대화를 요약하기 시작할 지점: 문맥 한도의 AGENT_COMPACT_AT_PERCENT%(기본 50).
    OpenCode는 '비워 둘 몫(buffer)'으로 받으므로 100에서 뺀 값을 넘긴다
    (2026-12-23 실측: 문맥이 6만 토큰을 넘으면 요청당 48초, 4만 이하는 13~22초라 75에서 50으로 낮춤)"""
    try:
        at = int(os.getenv("AGENT_COMPACT_AT_PERCENT", "50"))
    except ValueError:
        at = 50
    # 1~99%만 받는다 (OpenCode의 buffer 형식). 벗어나면 기본값
    if not 1 <= at <= 99:
        at = 50
    return f"{100 - at}%"
# 한 번 답의 출력 한도(생각 포함). qwen이 본문 없이 생각만 한도까지 이어 가는 일이 있어(리허설 #11, 16384토큰에 약 5분)
# 짧게 둔다. 한도에 닿으면 OpenCode가 "작게 나눠 하라"며 이어서 진행한다
OUTPUT_TOKENS = int(os.getenv("AGENT_OUTPUT_TOKENS", "8192"))
# 실행 기록 보관 기간(일)과 위치
RUN_LOG_DAYS = 30
RUN_LOGS = Path(os.getenv("AGENT_RUN_LOGS", str(Path(__file__).resolve().parent / "logs" / "agent-runs")))
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


@dataclass
class RunResult:
    ok: bool
    summary: str
    changed: List[str] = field(default_factory=list)
    # 에이전트가 /task/result.md에 남긴 글 (디자인 기준처럼 파일이 아닌 결과)
    result: str = ""
    # 제한 시간이 다 돼 끊었는지 (그때까지 바꾼 파일은 changed에 있다)
    timed_out: bool = False


# 돌고 있는 실행의 key(저장소#번호)와 취소 표시. 대표가 카드를 종료로 옮기면 orchestrator가 cancel(key)를 부른다
_RUNNING: Set[str] = set()
_CANCELLED: Set[str] = set()
CANCELLED_SUMMARY = "대표가 이슈를 종료로 옮겨 실행을 멈췄습니다(바꾼 파일은 가져오지 않음)."


def cancel(key: str) -> bool:
    """그 key로 도는 실행을 멈추게 표시한다 (감시 루프가 보고 컨테이너를 멈춘다). 돌고 있지 않으면 표시하지 않고 False"""
    if key not in _RUNNING:
        return False
    _CANCELLED.add(key)
    logger.info(f"실행 취소를 요청했습니다({key})")
    return True


def begin(key: str) -> None:
    """한 작업(개발·PR 수정)의 시작. end까지는 실행기가 돌지 않는 틈(푸시 전 검사·캡처)에 온 취소도 기억한다"""
    _CANCELLED.discard(key)
    _RUNNING.add(key)


def end(key: str) -> None:
    """작업이 끝났다: 취소 표시를 지운다"""
    _RUNNING.discard(key)
    _CANCELLED.discard(key)


def is_cancelled(key: str) -> bool:
    return bool(key) and key in _CANCELLED


# 컨테이너가 끝났는지 확인하는 간격(초). 헤맴 확인(STEER_POLL_SECONDS)보다 짧게 둬 끝나면 바로 넘어간다
WAIT_POLL_SECONDS = 5.0


def enabled(role: str = "developer") -> bool:
    """실행기를 쓸 수 있는지 (끄지 않았고, Docker와 그 역할의 이미지가 있다)"""
    if os.getenv("AGENT_RUNNER", "1") == "0" or not shutil.which("docker"):
        return False
    image = DESIGNER_IMAGE if role in BROWSER_ROLES else IMAGE
    try:
        return subprocess.run(["docker", "image", "inspect", image], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def problems() -> List[str]:
    """시작 전 점검: 실행기를 쓸 수 없는 이유 목록 (빈 목록이면 정상).
    일부러 끈 경우(AGENT_RUNNER=0)는 옛 방식을 쓰겠다는 뜻이라 점검하지 않는다"""
    if os.getenv("AGENT_RUNNER", "1") == "0":
        return []
    if not shutil.which("docker"):
        return ["docker 명령이 없어요"]
    try:
        # 데몬이 꺼져 있으면(Colima 종료 등) 이미지 확인도 실패하므로 연결부터 본다
        if subprocess.run(["docker", "info"], capture_output=True, timeout=30).returncode != 0:
            return ["Docker(Colima)에 연결할 수 없어요. `colima start`로 켜 주세요"]
        return [f"실행 이미지 `{image}`가 없어요" for image in (IMAGE, DESIGNER_IMAGE)
                if subprocess.run(["docker", "image", "inspect", image], capture_output=True, timeout=30).returncode != 0]
    except (OSError, subprocess.TimeoutExpired) as e:
        return [f"Docker 상태를 확인하지 못했어요: {e}"]


def opencode_config(model: str, role: str = "developer") -> dict:
    """OpenCode 설정: LM Studio 모델, 읽기·쓰기·명령 허용, commit·push 거부 (커밋·푸시는 서버가 한다).
    브라우저 역할에는 브라우저 도구를 준다. 코드 모드를 끄면 모델이 도구를 직접 부른다(켜면 모델이 도구 사용법을 헷갈린 적이 있다)"""
    cfg = {
        "$schema": "https://opencode.ai/config.json",
        "model": f"lmstudio/{model}",
        "providers": {"lmstudio": {"settings": {"baseURL": LLM_URL, "apiKey": "{env:LMSTUDIO_API_KEY}"}}},
        "permissions": [
            {"action": "shell", "resource": "*", "effect": "allow"},
            {"action": "edit", "resource": "*", "effect": "allow"},
            {"action": "read", "resource": "*", "effect": "allow"},
            {"action": "shell", "resource": "git commit *", "effect": "deny"},
            {"action": "shell", "resource": "git push *", "effect": "deny"},
            # 대표의 OpenCode 설정처럼 안 쓰는 도구를 끈다. 도구 설명이 매 요청에 붙어 문맥을 키운다
            *({"action": t, "resource": "*", "effect": "deny"} for t in _UNUSED_TOOLS),
        ],
        # 문맥 한도를 알려야 OpenCode가 넘기 전에 대화를 요약한다(없으면 요약하지 않아 88k 토큰까지 불어나
        # LM Studio가 메모리 부족으로 요청을 계속 거절했다, 리허설)
        "compaction": {"auto": True, "buffer": _compaction_buffer()},
    }
    # 역할과 관계없이 같은 모델이라 같은 문맥 한도를 알린다 (AGENT_CONTEXT_TOKENS는 LM Studio 문맥 길이보다 작게)
    cfg["providers"]["lmstudio"]["models"] = {model: {"limit": {"context": CONTEXT_TOKENS, "input": CONTEXT_TOKENS, "output": OUTPUT_TOKENS}}}
    # LM Studio는 모델 기본 preset을 API 요청에 적용하지 않아(2026-12-17 실측) OpenCode가 보내는 요청마다 preset을 싣는다
    # 개발자 설정의 preset (화면 구현·DESIGN.md 작성도 개발자 설정을 쓴다)
    import settings
    # LM Studio에 없는 preset은 싣지 않는다 (싣으면 모든 요청이 거절된다)
    if preset := settings.request_preset("developer"):
        cfg["providers"]["lmstudio"]["settings"]["extraBody"] = {"preset": preset}
    if role in BROWSER_ROLES:
        cfg["mcp"] = {"servers": {"playwright": {
            "type": "local", "codemode": False,
            "command": ["playwright-mcp", "--headless", "--no-sandbox", "--browser", "chromium", "--output-dir", "/task/shots"],
        }}}
    return cfg


# 디자인 기준 작성이 결과 없이 끝났을 때 같은 대화를 이어 보내는 재촉 (리허설에서 캡처만 하고 빈 답변으로 끝난 적이 있다)
NUDGE = ("아직 결과가 없습니다. 캡처를 찍었다면 /task/shots/ 아래 이미지를 Read로 열어 보고, "
         "지시한 결과를 한국어로 /task/result.md에 저장한 뒤 마지막 답변으로도 그대로 출력하세요.")


def run_script(pm: str, role: str = "developer") -> str:
    """컨테이너 안에서 돌릴 순서: 기준 커밋(에이전트가 git diff로 자기 변경을 보게) → 의존성 설치 → OpenCode.
    디자인 기준 작성(design-doc)은 result.md도 DESIGN.md도 없이 끝나면 같은 세션을 한 번 이어서 결과를 요구한다"""
    nudge = [
        '[ -f /task/result.md ] || [ -n "$(git status --porcelain docs/DESIGN.md)" ] || '
        f'opencode run --continue "{NUDGE}" >>/task/out.log 2>&1',
    ] if role == "design-doc" else []
    return "\n".join([
        "cd /app",
        "git init -q && git add -A -f && git commit -qm base",
        # 모델이 /task를 상대 경로(task/shots, task/result.md)로 쓰는 일이 잦아 /app/task를 /task로 잇는다. git에서 빼 저장소로 가져오지 않는다
        # 맨 위의 링크만 무시한다(/task). 저장소에 진짜 task 폴더가 있으면 링크를 걸지 않는다
        "[ -e /app/task ] || { ln -sfn /task /app/task && echo /task >> .git/info/exclude; }",
        "corepack enable >/dev/null 2>&1 || true",
        # 디자인 기준 작성은 코드를 고치지 않아 설치하지 않는다 (패키지 344개를 받느라 시간을 썼다)
        *([] if role == "design-doc" else [f"{local_check.INSTALL[pm]} >/task/install.log 2>&1 || echo '의존성 설치 실패(에이전트가 직접 고친다)' >>/task/out.log"]),
        # OpenCode를 띄워 두고, 서버가 /task/steer에 바로잡는 지시를 남기면 지금 실행을 멈추고 같은 대화를 그 지시로 이어 간다
        # (사람이 OpenCode를 보다가 헤매면 끊고 방향을 잡아 주는 것과 같다)
        'opencode run "$(cat /task/task.txt)" >>/task/out.log 2>&1 &',
        "pid=$!",
        "while kill -0 $pid 2>/dev/null; do",
        "  if [ -f /task/steer ]; then",
        "    kill $pid; wait $pid 2>/dev/null",
        "    mv /task/steer /task/steer.now",
        '    echo "[서버 지시] $(cat /task/steer.now)" >>/task/out.log',
        '    opencode run --continue "$(cat /task/steer.now)" >>/task/out.log 2>&1 &',
        "    pid=$!",
        "  fi",
        "  sleep 3",
        "done",
        "wait $pid; echo $? >/task/exit",
        *nudge,
    ])


_STEP = "> build · "
# 도구·명령 실행 줄 (읽기·쓰기·명령·실패·생각 표시)
_TOOL_LINE = re.compile(r"^(⚙|→|←|✗|\$ |thought$)")
# 생각 블록 (<thought\n> 처럼 태그가 줄바꿈으로 끊겨 나오기도 한다)
_THOUGHT = re.compile(r"<thought\s*>.*?</thought\s*>", re.S)


def final_answer(log: str) -> str:
    """OpenCode 실행 기록에서 모델의 마지막 답변만 꺼낸다 (마지막 '> build ·' 줄 뒤, 생각 블록 제외).
    모델이 지시와 달리 파일을 쓰지 않고 답변으로만 결과를 냈을 때 서버가 그 답변을 결과로 쓴다"""
    lines = log.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith(_STEP)]
    if not starts:
        return ""
    tail = lines[starts[-1] + 1:]
    # 마지막 단계가 도구 호출로 끝났으면 답변이 아니다
    if any(_TOOL_LINE.match(line) for line in tail):
        return ""
    return _THOUGHT.sub("", "\n".join(tail)).strip()


def _base_dir(staged: Path) -> Path:
    """사본의 기준 git 폴더. 컨테이너에 연결하지 않는 사본 옆에 둔다"""
    return staged.parent / f"{staged.name}.git"


def _base_git(staged: Path, *args: str) -> str:
    # 맥의 전역 설정(서명·훅·무시 목록)이 끼어들지 않게 한다. 사본 안의 .git은 쓰지 않는다: 모델이 적은 설정(fsmonitor 등)이 맥에서 실행될 수 있다
    return subprocess.run(["git", f"--git-dir={_base_dir(staged)}", f"--work-tree={staged}", "-c", "safe.directory=*", "-c", "core.hooksPath=/dev/null",
                           "-c", "core.excludesFile=/dev/null",
                           "-c", "commit.gpgsign=false", "-c", "user.name=base", "-c", "user.email=base@localhost", *args],
                          cwd=staged, capture_output=True, text=True, check=True).stdout


def make_base(staged: Path) -> None:
    """실행 전 사본의 상태를 기록한다 (끝난 뒤 무엇이 바뀌었는지 비교할 기준). 무시 규칙에 걸리지만 추적 중인 파일도 넣는다"""
    _base_git(staged, "init", "-q")
    _base_git(staged, "add", "-A", "-f")
    _base_git(staged, "commit", "-q", "--allow-empty", "-m", "base")
    # 컨테이너가 /task로 거는 링크는 변경으로 보지 않는다 (맨 위만)
    if not (staged / "task").exists():
        (_base_dir(staged) / "info").mkdir(parents=True, exist_ok=True)
        (_base_dir(staged) / "info" / "exclude").write_text("/task\n", encoding="utf-8")


def _changes(staged: Path) -> List[tuple]:
    """기준과 비교해 바뀐 파일 목록 [(상태 D 또는 M, 경로)] (git이 무시하는 새 파일(node_modules 등)은 빠진다)"""
    if not _base_dir(staged).is_dir():
        # 기준 없이 git을 부르면 사본을 품은 바깥 저장소의 상태를 읽는다
        raise RuntimeError("실행 사본의 기준이 없어 바뀐 파일을 알 수 없습니다")
    out = _base_git(staged, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all")
    return [("D" if "D" in entry[:2] else "M", entry[3:]) for entry in out.split("\0") if len(entry) > 3]


def apply_back(staged: Path, repo_path: Path) -> List[str]:
    """사본의 변경을 작업 폴더에 반영한다 (바뀐·새 파일은 복사, 지운 파일은 삭제). 반영한 경로 목록.
    보호 경로(.env, 서버 실행 설정 등)·저장소 밖 경로·심볼릭 링크는 에이전트가 바꿔도 가져오지 않는다"""
    changed = []
    for status, path in _changes(staged):
        if policy.is_protected_path(path) or policy.is_outside_repo(path):
            logger.warning(f"보호 경로라 가져오지 않습니다: {path}")
            continue
        src, dst = staged / path, repo_path / path
        # 링크를 따라가면 맥의 다른 파일을 읽거나 저장소 밖에 쓰게 된다
        if src.is_symlink() or not local_check.inside(src, staged) or not local_check.inside(dst.parent, repo_path):
            logger.warning(f"심볼릭 링크라 가져오지 않습니다: {path}")
            continue
        if status == "D":
            if dst.is_file():
                dst.unlink()
            changed.append(path)
        elif src.is_file() and local_check.inside(dst, repo_path):
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            changed.append(path)
    return sorted(set(changed))


def run(repo_path: Path, task: str, model: str, role: str = "developer", time_limit: Optional[int] = None,
        key: str = "") -> RunResult:
    """작업 하나를 OpenCode로 돌리고 변경을 작업 폴더에 반영한다
    (role: developer=구현, screen=레퍼런스를 보며 하는 화면 구현, design-doc=디자인 기준 작성. 모델은 모두 qwen).
    모델을 쓰는 다른 일과 겹치지 않게 MODEL_LOCK을 잡고, 모델 적재가 실패하면 한 번 다시 한다.
    time_limit: 이 실행의 제한 시간(초). 없으면 AGENT_TIMEOUT_SECONDS (QA 수정은 짧게 준다).
    key: 저장소#번호. 주면 cancel(key)로 중간에 멈출 수 있다. begin(key)로 시작한 작업이면 표시는 end(key)가 지운다"""
    if is_cancelled(key):
        return RunResult(False, CANCELLED_SUMMARY)
    owned = bool(key) and key not in _RUNNING
    if owned:
        begin(key)
    try:
        # preset은 역할 설정 값을 요청마다 싣는다(opencode_config). LM Studio 기본 preset 확인은 하지 않는다 (v4.0.0)
        with MODEL_LOCK:
            # 잠금을 기다리는 사이 취소됐으면 시작하지 않는다
            if is_cancelled(key):
                return RunResult(False, CANCELLED_SUMMARY)
            # 오래 켜 둔 모델은 느려져 실행 전에 다시 올린다 (MODEL_RELOAD_HOURS)
            reload_if_stale(model)
            free_other_models(model)
            result = _run_once(repo_path, task, model, role, time_limit=time_limit, key=key)
            if not result.ok and _LOAD_FAILED in result.summary and not is_cancelled(key):
                logger.warning(f"모델 적재 실패로 다시 실행합니다({role})")
                time.sleep(LOAD_RETRY_SECONDS)
                free_other_models(model)
                result = _run_once(repo_path, task, model, role, time_limit=time_limit, key=key)
        return result
    finally:
        # 끝난 실행의 표시는 지운다 (같은 이슈를 다시 개발로 옮겼을 때 바로 멈추지 않게)
        if owned:
            end(key)


# 헤맴 감지 기준
STEER_POLL_SECONDS = int(os.getenv("AGENT_STEER_POLL_SECONDS", "20"))
NO_WRITE_SECONDS = int(os.getenv("AGENT_NO_WRITE_SECONDS", "480"))
WRAP_UP_SECONDS = int(os.getenv("AGENT_WRAP_UP_SECONDS", "1800"))
# 마무리(time) 말고 바로잡는 지시의 최대 횟수. 재테스트 #9: 2번을 초반 6분에 다 써서 남은 34분 동안 감시가 꺼졌다
MAX_STEERS = 4
# 같은 이유를 다시 보내기까지 기다리는 시간(초): 한 번 지시한 뒤에도 같은 헤맴이 이어지면 다시 바로잡는다
STEER_REPEAT_SECONDS = int(os.getenv("AGENT_STEER_REPEAT_SECONDS", "600"))
# 셸로 웹을 조회하는 명령 (webfetch는 꺼져 있어 모델이 curl로 문서·이슈 검색을 대신한다)
_WEB_COMMAND = re.compile(r"\b(curl|wget)\b")
# 상황별 바로잡는 지시
STEER = {
    "web": "셸(curl·wget)로 웹 문서나 GitHub 이슈를 찾는 것을 그만하세요. 공식 문서의 일반적인 사용법이나 더 단순한 방법으로 바로 구현하세요.",
    "dig": "라이브러리 내부 소스(node_modules)를 그만 읽으세요. 공식 문서의 일반적인 사용법이나 더 단순한 방법으로 바로 구현하세요.",
    "format": "서식(prettier) 비교는 그만하세요. 자동 정리 명령을 한 번 돌리고 다음 일로 넘어가세요. 남은 서식은 서버가 고칩니다.",
    "repeat": "같은 실패가 반복되고 있습니다. 같은 방법을 되풀이하지 말고 다른 방법을 쓰거나, 기능 범위를 좁혀 검사를 통과시키세요.",
    "no_write": "한동안 파일을 고치지 않고 살펴보기만 하고 있습니다. 지금 아는 것으로 바로 필요한 파일을 고치세요.",
    "time": "시간이 얼마 남지 않았습니다. 지금까지 만든 것으로 검사를 돌려 통과시키고, 핵심만 마무리한 뒤 요약하세요.",
}


def detect_stray(lines: List[str], idle_seconds: float, elapsed: float, used: Dict[str, float],
                 wrap_up: float = WRAP_UP_SECONDS, steers: int = 0) -> str:
    """실행 기록의 도구 줄로 헤매는지 판단한다. 바로잡을 이유(STEER의 키) 또는 빈 문자열.
    used: 이유별로 마지막에 보낸 경과 시간, steers: 지금까지 보낸 바로잡기 횟수(마무리 지시 제외).
    wrap_up: 마무리 지시를 보낼 경과 시간 (제한 시간이 짧은 실행은 더 일찍)"""
    recent = lines[-15:]
    checks = [
        ("time", elapsed >= wrap_up),
        ("dig", sum("node_modules" in l for l in recent) >= 3),
        ("format", sum("prettier" in l for l in recent) >= 4),
        ("web", sum(bool(_WEB_COMMAND.search(l)) for l in recent if l.startswith("$ ")) >= 3),
        ("repeat", any(recent.count(l) >= 3 for l in recent if l.startswith("✗"))),
        ("no_write", idle_seconds >= NO_WRITE_SECONDS),
    ]
    for key, hit in checks:
        if not hit:
            continue
        # 마무리 지시는 한 번만, 횟수 한도와 상관없이 보낸다
        if key == "time":
            if key not in used:
                return key
            continue
        # 같은 이유는 STEER_REPEAT_SECONDS가 지나야 다시 보낸다 (곧바로 되풀이해 대화를 끊지 않게)
        if steers < MAX_STEERS and (key not in used or elapsed - used[key] >= STEER_REPEAT_SECONDS):
            return key
    return ""


def _watch(cmd: List[str], cfg: Path, role: str, time_limit: Optional[int] = None, key: str = "") -> str:
    """컨테이너를 돌리며 실행 기록을 읽어 헤매면 바로잡는 지시를 남긴다(개발자만, 마무리 지시 말고 최대 MAX_STEERS번).
    결과: "done"(끝남), "timeout"(시간 초과), "cancelled"(key가 취소됨)"""
    limit = time_limit or TIMEOUT_SECONDS
    # 마무리 지시는 제한 시간의 4분의 3에서 보낸다 (기본 40분이면 30분, PR 수정 20분이면 15분)
    wrap_up = min(WRAP_UP_SECONDS, limit * 0.75)
    # docker가 컨테이너를 띄우지 못한 까닭이 여기에 남는다 (컨테이너 안 기록은 out.log)
    with open(cfg / "docker.log", "wb") as docker_log:
        proc = subprocess.Popen(cmd, stdout=docker_log, stderr=subprocess.STDOUT)
    start = last_write = last_steer = time.time()
    writes, steers, used = 0, 0, {}
    while True:
        try:
            proc.wait(timeout=WAIT_POLL_SECONDS)
            return "done"
        except subprocess.TimeoutExpired:
            pass
        if is_cancelled(key):
            # 컨테이너를 멈추면 docker run도 끝난다 (--rm이라 컨테이너는 지워진다)
            try:
                subprocess.run(["docker", "stop", cmd[cmd.index("--name") + 1]], capture_output=True, timeout=60)
            except (OSError, subprocess.TimeoutExpired) as e:
                logger.warning(f"컨테이너를 멈추지 못했습니다({key}): {e}")
            proc.kill()
            logger.info(f"취소 표시를 보고 실행기를 멈췄습니다({key})")
            return "cancelled"
        now = time.time()
        if now - start > limit:
            proc.kill()
            return "timeout"
        # 헤맴 확인은 실행 기록을 읽으므로 종료 확인보다 드물게 한다
        if now - last_steer < STEER_POLL_SECONDS:
            continue
        last_steer = now
        if role not in DEVELOPER_ROLES or (cfg / "steer").exists():
            continue
        log = _ANSI.sub("", (cfg / "out.log").read_text(encoding="utf-8", errors="replace")) if (cfg / "out.log").exists() else ""
        lines = [l.strip() for l in log.splitlines() if _TOOL_LINE.match(l)]
        count = sum(l.startswith("←") for l in lines)
        if count > writes:
            writes, last_write = count, now
        reason = detect_stray(lines, now - last_write, now - start, used, wrap_up, steers)
        if reason:
            used[reason] = now - start
            # 마무리 지시는 횟수에 넣지 않는다 (앞선 바로잡기가 한도를 다 써도 마무리 지시는 나가게)
            steers += reason != "time"
            # 지시 뒤에는 고친 것이 없어도 시계를 다시 잰다 (같은 이유로 곧바로 다시 끊지 않게)
            last_write = now
            (cfg / "steer").write_text(STEER[reason], encoding="utf-8")
            logger.info(f"에이전트가 헤매 바로잡는 지시를 보냈습니다({reason})")


def _cleanup_stale(folder: Path) -> None:
    """서버가 실행 중에 꺼져 남은 설정 폴더·사본을 지운다 (시간 한도보다 오래된 것만: 지금 도는 실행은 건드리지 않는다)"""
    limit = time.time() - TIMEOUT_SECONDS - 600
    for path in [*folder.glob(".agent-cfg-*"), *folder.glob(".check-*")]:
        try:
            if path.is_dir() and path.stat().st_mtime < limit:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


def _prune_logs() -> None:
    """RUN_LOG_DAYS일이 지난 실행 기록을 지운다"""
    limit = time.time() - RUN_LOG_DAYS * 86400
    for path in RUN_LOGS.glob("*.log"):
        try:
            if path.stat().st_mtime < limit:
                path.unlink()
        except OSError:
            pass


def _run_once(repo_path: Path, task: str, model: str, role: str, time_limit: Optional[int] = None,
              key: str = "") -> RunResult:
    _cleanup_stale(repo_path.parent)
    staged = local_check.stage_source(repo_path)
    cfg = repo_path.parent / f".agent-cfg-{uuid.uuid4().hex[:8]}"
    cfg.mkdir()
    container = f"pixelcorp-agent-{uuid.uuid4().hex[:12]}"
    try:
        make_base(staged)
        (cfg / "task.txt").write_text(task, encoding="utf-8")
        (cfg / "opencode.json").write_text(json.dumps(opencode_config(model, role), ensure_ascii=False), encoding="utf-8")
        (cfg / "run.sh").write_text(run_script(local_check.package_manager(repo_path), role), encoding="utf-8")
        try:
            network = container_guard.network_args()
        except container_guard.GuardError as e:
            # 이 맥의 다른 서비스에 닿는 채로 돌리지 않고 멈춰 알린다
            return RunResult(False, str(e))
        cmd = ["docker", "run", "--rm", "--name", container, *network, "-e", "CI=true", "-e", "YARN_IGNORE_PATH=1",
               "-e", f"LMSTUDIO_API_KEY={os.getenv('LLM_API_KEY', 'lm-studio')}", *local_check.CACHE_ENV,
               "--add-host", "host.docker.internal:host-gateway",
               "-v", f"{staged.resolve()}:/app", "-v", f"{cfg.resolve()}:/task",
               "-v", f"{(cfg / 'opencode.json').resolve()}:/root/.config/opencode/opencode.json:ro"]
        for volume in local_check.CACHE_VOLUMES:
            cmd += ["-v", volume]
        cmd += [DESIGNER_IMAGE if role in BROWSER_ROLES else IMAGE, "sh", "/task/run.sh"]
        outcome = _watch(cmd, cfg, role, time_limit, key=key)
        # 컨테이너가 끝나는 순간에 온 취소도 결과를 가져오지 않는다
        if outcome == "cancelled" or is_cancelled(key):
            # 종료로 옮긴 이슈의 변경은 작업 폴더로 가져오지 않는다 (apply_back 건너뜀)
            return RunResult(False, CANCELLED_SUMMARY)
        timed_out = outcome == "timeout"
        if timed_out:
            # 시간이 다 돼도 그때까지 한 작업은 버리지 않는다 (40분 작업을 통째로 버림). 푸시 전 검사가 이 변경을 이어받는다
            subprocess.run(["docker", "rm", "-f", container], capture_output=True, timeout=60)
        log = _ANSI.sub("", (cfg / "out.log").read_text(encoding="utf-8", errors="replace")) if (cfg / "out.log").exists() else ""
        exit_code = (cfg / "exit").read_text().strip() if (cfg / "exit").exists() else ("시간 초과" if timed_out else "없음")
        # 실행 기록은 임시 폴더와 함께 지워지므로 따로 남긴다 (실패 원인을 나중에 볼 수 있게)
        RUN_LOGS.mkdir(parents=True, exist_ok=True)
        _prune_logs()
        docker = (cfg / "docker.log").read_text(encoding="utf-8", errors="replace")[-3000:] if (cfg / "docker.log").exists() else ""
        install = (cfg / "install.log").read_text(encoding="utf-8", errors="replace")[-3000:] if (cfg / "install.log").exists() else ""
        (RUN_LOGS / f"{container}-{role}.log").write_text(
            redact(f"종료 코드: {exit_code}\n\n## Docker\n{docker}\n\n## 설치\n{install}\n\n## OpenCode\n{log}"), encoding="utf-8")
        if outcome == "done" and exit_code == "없음" and not (staged / ".git").exists():
            # 스크립트 첫 줄(git init)도 돌지 않았다: 컨테이너가 뜨지 못했다
            logger.warning(f"실행기 컨테이너를 시작하지 못했습니다({role}): {docker.strip()[-300:]}")
            return RunResult(False, f"실행기 컨테이너를 시작하지 못했습니다.\n{docker.strip()[-1000:]}")
        changed = apply_back(staged, repo_path)
        result = (cfg / "result.md").read_text(encoding="utf-8", errors="replace").strip() if (cfg / "result.md").exists() else ""
        # result.md를 안 썼으면 마지막 답변을 결과로 받는다 (모델이 지시를 다 따르지 않아도 결과를 잃지 않게)
        result = result or final_answer(log)
        ok = exit_code == "0" and bool(changed or result)
        if not ok:
            logger.warning(f"에이전트 실행 결과({role}): 종료 코드 {exit_code}, 바뀐 파일 {len(changed)}개")
        summary = log[-LOG_TAIL_CHARS:]
        if timed_out:
            summary = f"에이전트가 {(time_limit or TIMEOUT_SECONDS) // 60}분 안에 끝내지 못했습니다(그때까지 바꾼 파일 {len(changed)}개는 가져옴).\n{summary}"
        return RunResult(ok, summary, changed, result, timed_out)
    finally:
        shutil.rmtree(staged, ignore_errors=True)
        shutil.rmtree(_base_dir(staged), ignore_errors=True)
        shutil.rmtree(cfg, ignore_errors=True)
