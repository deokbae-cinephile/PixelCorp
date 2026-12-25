"""
점검 이슈 자동 처리: 점검 탭에서 등록한 `[점검]` 이슈를 사람 손 없이 끝까지 처리한다.

- 시작할 때 다시 점검해 이미 해결됐으면 바로 닫는다
- 설정으로 고치는 항목(Dependabot 경고 켜기, 빠진 릴리스)은 서버가 GitHub API로 직접 고친다
- 사람만 할 수 있는 항목(오래 열린 PR 정리 등)은 그 칸에 멈추고 대표에게 알린다
- 나머지(코드로 고치는 항목)는 평소처럼 착수 → 개발 → QA로 보내고, 병합 뒤 다시 점검해 해결됐으면 닫는다
"""

import asyncio
import json
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Optional

from delivery import _cfg
from logger import get_logger
from repo_health import STALE_PR_DAYS, _days_since, assess

logger = get_logger("inspection_fix")

# 점검 이슈 본문 표식 (화면 RepoHealthPanel이 넣는다)
MARKER = re.compile(r"<!--\s*inspection:\s*(.+?)\s*-->")

# 처리 결과
RESOLVED = "resolved"      # 해결 확인 → 닫기
HANDED_OFF = "handed_off"  # 고칠 주체(GitHub Dependabot 등)에 넘김 → 닫기 (남으면 자동 점검이 다시 등록)
MANUAL = "manual"          # 대표 조치 필요 → 그 칸에 둔 채 멈춤 (대표가 조치 뒤 종료로 옮김)
PROCEED = "proceed"        # 코드로 고친다 → 개발부터 평소대로

# 설정을 고친 뒤 다시 점검하기 전에 기다리는 시간(초)들
RECHECK_WAITS = (0, 5, 15)

# 해결·조치 필요 코멘트 머리말
RESOLVED_HEADER = "## ✅ 점검 항목이 해결됐어요"
MANUAL_HEADER = "## 🙋 대표 조치가 필요해요"
HANDED_OFF_HEADER = "## ✅ 자동으로 조치했어요"

# 서버가 Dependabot 보안 업데이트를 켠 시각 (저장소 → time.time()).
# 켠 직후에는 GitHub가 아직 PR을 만들기 전이라, 이 시간 동안은 "PR 없음"을 대표 조치로 보지 않는다
# 서버를 다시 켜도 유지되도록 파일에도 남긴다
SECURITY_UPDATE_GRACE_SECONDS = 86400


def _enabled_file() -> str:
    return os.getenv("SECURITY_ENABLED_FILE", "security_updates_enabled.json")


def _load_enabled() -> dict:
    try:
        with open(_enabled_file(), encoding="utf-8") as f:
            return {k: float(v) for k, v in json.load(f).items()}
    except (OSError, ValueError):
        return {}


def mark_security_updates_enabled(repo: str) -> None:
    """보안 업데이트를 켠 시각을 남긴다 (자동 점검이 Dependabot이 고치는 PR을 올릴 때까지 24시간 기다린다)"""
    _mark_enabled(repo)


def _mark_enabled(repo: str) -> None:
    _security_enabled_at[repo] = time.time()
    try:
        with open(_enabled_file(), "w", encoding="utf-8") as f:
            json.dump(_security_enabled_at, f)
    except OSError as e:
        logger.warning(f"보안 업데이트 켠 시각을 저장하지 못했습니다 (메모리에만 둠): {e}")


def forget_repo(repo: str) -> None:
    """지워진 저장소의 기록을 지운다"""
    if _security_enabled_at.pop(repo, None) is None:
        return
    try:
        with open(_enabled_file(), "w", encoding="utf-8") as f:
            json.dump(_security_enabled_at, f)
    except OSError as e:
        logger.warning(f"보안 업데이트 기록을 정리하지 못했습니다 (무시): {e}")


_security_enabled_at: dict = _load_enabled()


def finding_key(text: str) -> str:
    """점검 항목 글에서 종류만 남긴다 (화면 findingKey와 같은 규칙: ':'·'(' 앞까지, 숫자는 N)"""
    head = re.split(r"[:(]", text, maxsplit=1)[0]
    return re.sub(r"\d+(\.\d+)*", "N", head).strip()


def marker_key(body: Optional[str]) -> Optional[str]:
    """이슈 본문의 점검 표식 종류 (점검 이슈가 아니면 None)"""
    m = MARKER.search(body or "")
    return m.group(1) if m else None


def kind_of(key: str) -> str:
    """항목 종류 → 처리 방법 ("dependabot_alerts", "release", "manual", "code")"""
    if key.startswith("Dependabot 보안 경고가 꺼져"):
        return "dependabot_alerts"
    # 취약한 의존성은 모델이 잠금 파일을 다시 쓰는 대신 GitHub Dependabot 보안 업데이트가 고치는 PR을 올리게 한다
    if key.startswith("의존성 보안 경고"):
        return "dependency_alerts"
    if key.startswith("CHANGELOG ") and "릴리스" in key:
        return "release"
    if "넘게 열린 PR" in key:
        return "stale_prs"
    # "점검하지 못했습니다"는 권한·네트워크 문제라 코드로 못 고친다
    if key.startswith("점검하지 못했습니다"):
        return "manual"
    return "code"


def _ci_kind(key: str) -> str:
    """기본 브랜치 CI 항목이면 "failure"(CI 실패)·"missing"(CI 없음), 아니면 빈 문자열 (문구는 repo_health.assess)"""
    if "브랜치 CI 실패" in key:
        return "failure"
    return "missing" if "브랜치에 CI 검사가 없습니다" in key else ""


async def _ci_still_bad(github: Any, repo: str, missing: bool, sha: str, wait: bool) -> bool:
    """그 커밋(없으면 기본 브랜치 최신)의 CI가 끝난 뒤 판정한다. 끝내 알 수 없으면 해결로 보지 않는다(True)"""
    cfg = _cfg()
    start = time.monotonic()
    sha = sha or await asyncio.to_thread(github.branch_head_sha, repo)
    while True:
        try:
            ci = (await asyncio.to_thread(github.get_ci_status, repo, sha, False)).get("ci")
        except Exception as e:
            # 기다리는 동안의 일시 오류 한 번으로 확인을 끝내지 않는다
            logger.warning(f"기본 브랜치 CI를 읽지 못했습니다 ({repo}): {e}")
            ci = "unknown"
        if missing and ci not in ("none", "unknown"):
            return False
        if ci in ("success", "failure"):
            return ci == "failure"
        elapsed = time.monotonic() - start
        # 병합 직후에는 검사가 아직 등록되지 않았을 수 있어 잠깐은 "없음"으로 보지 않는다
        if not wait or elapsed >= (cfg["ci_grace"] if ci == "none" else cfg["ci_timeout"]):
            logger.warning(f"기본 브랜치 CI로 해결을 확인하지 못했습니다 ({repo}, {sha[:7]}, {ci})")
            return True
        if ci == "cancelled":
            # 뒤이은 푸시가 이 커밋의 CI를 취소했으면 그 최신 커밋으로 본다
            sha = await asyncio.to_thread(github.branch_head_sha, repo)
        await asyncio.sleep(cfg["poll"])


async def still_present(github: Any, repo: str, key: str, sha: str = "", wait: bool = True) -> bool:
    """지금 다시 점검해도 그 항목이 남아 있는지. CI 항목은 sha(병합 커밋)의 CI가 끝날 때까지 기다린다 (wait=False면 한 번만 본다)"""
    ci = _ci_kind(key)
    if ci:
        return await _ci_still_bad(github, repo, ci == "missing", sha, wait)
    snap = await asyncio.to_thread(github.repo_snapshot, repo)
    return any(finding_key(f["text"]) == key for f in assess(snap)["findings"])


async def _apply(github: Any, repo: str, kind: str) -> str:
    """설정 항목을 API로 고친다 (무엇을 했는지 한 줄)"""
    if kind == "dependabot_alerts":
        await asyncio.to_thread(github.enable_vulnerability_alerts, repo)
        return "Dependabot 보안 경고를 켰어요."
    tag = await asyncio.to_thread(github.release_from_changelog, repo)
    return f"릴리스 `{tag}`를 발행했어요." if tag else "발행할 릴리스가 없었어요."


async def handle_start(github: Any, repo: str, key: str) -> tuple:
    """점검 이슈를 시작할 때의 처리 → (결과, 이슈에 남길 설명)"""
    try:
        # 모델 작업 줄에서 도는 확인이라 CI가 끝나기를 기다리지 않는다 (도는 중이면 해결로 보지 않고 평소대로 진행)
        if not await still_present(github, repo, key, "", False):
            return RESOLVED, "다시 점검해 보니 이 항목이 더 이상 나오지 않아요."
    except Exception as e:
        # 점검 자체가 안 되면 판단하지 않고 평소 흐름으로 보낸다
        logger.warning(f"점검 이슈 재점검 실패 ({repo}): {e}")
        return PROCEED, ""

    kind = kind_of(key)
    if kind == "code":
        return PROCEED, ""
    if kind == "dependency_alerts":
        try:
            return await _handle_dependency_alerts(github, repo)
        except Exception as e:
            return MANUAL, f"의존성 보안 경고를 처리하지 못했어요: {e}"
    if kind == "stale_prs":
        try:
            return await _handle_stale_prs(github, repo)
        except Exception as e:
            return MANUAL, f"오래 열린 PR을 정리하지 못했어요: {e}"
    if kind == "manual":
        return MANUAL, "코드나 설정으로 자동 처리할 수 없는 항목이에요. 저장소에서 직접 확인한 뒤 보드에서 카드를 종료 칸으로 옮겨 주세요."
    try:
        done = await _apply(github, repo, kind)
    except Exception as e:
        # 토큰 권한 부족 등: 사람이 저장소 설정에서 해야 한다
        return MANUAL, f"서버가 직접 고치지 못했어요: {e}\n\n저장소 설정에서 직접 고친 뒤 보드에서 카드를 종료 칸으로 옮겨 주세요."
    # GitHub에 설정이 반영되기까지 몇 초 걸릴 수 있어 잠깐씩 기다리며 몇 번 다시 본다
    for wait in RECHECK_WAITS:
        await asyncio.sleep(wait)
        try:
            if not await still_present(github, repo, key):
                return RESOLVED, f"{done} 다시 점검해 해결을 확인했어요."
        except Exception as e:
            logger.warning(f"조치 뒤 재점검 실패 ({repo}): {e}")
    return MANUAL, f"{done} 그런데 다시 점검해도 항목이 남아 있어요. 저장소에서 확인해 주세요."


async def tidy_pulls(github: Any, repo: str, min_days: float = 0) -> tuple:
    """열린 PR 정리 → (병합한 번호, 에이전트 PR 번호, 남은 PR 설명, 고칠 봇 PR [(번호, 브랜치, 원인 "conflict"|"ci")])

    min_days보다 오래 열린 PR만 본다. 봇 PR(Dependabot 등)은 CI가 통과했으면 병합하고, 에이전트 PR은 복구 순찰에 맡긴다(이슈가 닫혔으면 순찰이 보지 않으므로 남긴다).
    사람이 연 PR이나 CI가 통과하지 않은 봇 PR은 남긴다.
    """
    snap = await asyncio.to_thread(github.repo_snapshot, repo)
    now = datetime.now(timezone.utc)
    pulls = [p for p in snap.get("open_pulls", []) if _days_since(p["created_at"], now) >= min_days]
    merged, agent, left, failing = [], [], [], []
    for p in pulls:
        info = await asyncio.to_thread(github.get_pr_info, repo, p["number"])
        if info["branch"].startswith("agent/issue-"):
            number = int(info["branch"].split("-")[1])
            if (await asyncio.to_thread(github.get_issue, repo, number)).get("state") == "closed":
                left.append(f"#{p['number']} (이슈 #{number}이 이미 종료돼 이어 갈 작업이 없어요. 필요 없으면 PR을 닫아 주세요)")
            else:
                agent.append(p["number"])
            continue
        if not (p.get("author") or "").endswith("[bot]"):
            left.append(f"#{p['number']} (사람이 연 PR이라 병합·닫기를 대표가 정해야 해요)")
            continue
        # 기본 브랜치와 충돌하면 CI가 돌지 않아 결과가 없다: 고치는 쪽(PR 감시)이 먼저 기본 브랜치를 합쳐 넣는다
        if info.get("mergeable") is False:
            left.append(f"#{p['number']} (기본 브랜치와 충돌)")
            failing.append((p["number"], info["branch"], "conflict"))
            continue
        ci = (await asyncio.to_thread(github.get_ci_status, repo, info["head_sha"], False)).get("ci")
        if ci != "success":
            left.append(f"#{p['number']} (봇 PR인데 CI가 {ci}라 병합하지 않았어요)")
            if ci == "failure":
                failing.append((p["number"], info["branch"], "ci"))
            continue
        result = await asyncio.to_thread(github.squash_merge_pr, repo, p["number"], info["head_sha"])
        if result.get("merged"):
            merged.append(p["number"])
        else:
            left.append(f"#{p['number']} ({result.get('message')})")
    return merged, agent, left, failing


async def _handle_stale_prs(github: Any, repo: str) -> tuple:
    """점검의 "오래 열린 PR" 항목 처리: 정리하고 사람이 볼 PR만 대표에게 넘긴다"""
    merged, agent, left, _failing = await tidy_pulls(github, repo, min_days=STALE_PR_DAYS)
    lines = []
    if merged:
        lines.append("CI가 통과한 봇 PR을 병합했어요: " + ", ".join(f"#{n}" for n in merged))
    if agent:
        lines.append("에이전트 PR은 복구 순찰이 이어서 처리해요: " + ", ".join(f"#{n}" for n in agent))
    if left:
        return MANUAL, "\n".join(lines + ["대표 확인이 필요한 PR:"] + [f"- {x}" for x in left])
    return RESOLVED, "\n".join(lines) or "오래 열린 PR이 더 이상 없어요."


async def _handle_dependency_alerts(github: Any, repo: str) -> tuple:
    """의존성 보안 경고: Dependabot 보안 업데이트를 켜 GitHub가 고치는 PR을 올리게 한다 (자동 점검이 CI 통과한 봇 PR을 병합)"""
    if not await asyncio.to_thread(github.security_updates_enabled, repo):
        await asyncio.to_thread(github.enable_security_updates, repo)
        _mark_enabled(repo)
        return HANDED_OFF, (
            "Dependabot 보안 업데이트를 켰어요. GitHub가 취약한 의존성을 고치는 PR을 올리면, "
            "자동 점검이 CI 통과를 확인하고 병합할게요. 경고가 남아 있으면 자동 점검이 이슈를 다시 등록해요."
        )
    snap = await asyncio.to_thread(github.repo_snapshot, repo)
    bot_prs = [p for p in snap.get("open_pulls", []) if (p.get("author") or "").startswith("dependabot")]
    if bot_prs:
        return HANDED_OFF, (
            "Dependabot이 올린 수정 PR이 있어요: " + ", ".join(f"#{p['number']}" for p in bot_prs)
            + ". 자동 점검이 CI 통과를 확인하고 병합할게요."
        )
    if time.time() - _security_enabled_at.get(repo, 0) < SECURITY_UPDATE_GRACE_SECONDS:
        return HANDED_OFF, (
            "Dependabot 보안 업데이트를 최근에 켰어요. GitHub가 수정 PR을 만드는 중이며, "
            "자동 점검이 CI 통과를 확인하고 병합할게요. 경고가 남아 있으면 자동 점검이 이슈를 다시 등록해요."
        )
    return MANUAL, (
        "Dependabot 보안 업데이트가 켜져 있지만 고치는 PR이 없어요. 고친 버전이 아직 없거나, "
        "주 버전 업그레이드처럼 자동으로 올릴 수 없는 경고예요. GitHub의 Security 탭에서 경고를 확인해 주세요."
    )
