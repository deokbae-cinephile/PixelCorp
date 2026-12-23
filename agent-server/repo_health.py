"""
저장소 점검 판정: repo_snapshot이 모은 원자료로 이상 항목과 등급(심각·경고·주의·정상)을 정한다.
GitHub를 부르지 않는 순수 함수라 규칙을 테스트로 고정할 수 있다.
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

# 등급 (앞일수록 무겁다). 저장소 전체 등급은 항목 중 가장 무거운 것
LEVELS = ["심각", "경고", "주의", "정상"]

# 이 기간(일)보다 오래 열려 있는 PR은 멈춘 것으로 본다
STALE_PR_DAYS = 7


def _days_since(iso: str, now: datetime) -> float:
    """ISO 시각으로부터 지난 일수 (시간대가 없으면 UTC로 본다)"""
    t = datetime.fromisoformat(iso)
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return (now - t).total_seconds() / 86400


def _version(release: Optional[str], changelog: Optional[str]) -> Optional[str]:
    """화면에 보일 현재 버전: CHANGELOG 맨 위 버전이 있으면 그것, 없으면 최신 릴리스 태그"""
    if changelog:
        return changelog
    return release.lstrip("v") if release else None


def assess(snap: Dict[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    """원자료 → 화면용 결과 {repo, url, version, release, open_pull_count, latest_pull, level, findings}"""
    now = now or datetime.now(timezone.utc)
    findings: List[Dict[str, str]] = []

    def add(level: str, text: str):
        findings.append({"level": level, "text": text})

    # CI: 기본 브랜치 최신 커밋 기준
    branch = snap.get("default_branch", "main")
    if snap.get("ci") == "failure":
        names = ", ".join(snap.get("ci_failures") or []) or "검사"
        add("심각", f"{branch} 브랜치 CI 실패 ({names})")
    elif snap.get("ci") == "none":
        add("경고", f"{branch} 브랜치에 CI 검사가 없습니다 (자동 병합의 안전장치가 없음)")

    # 의존성: Dependabot 경고 (기능이 꺼져 있으면 알 수 없음)
    alerts = snap.get("dependabot_alerts")
    if alerts is None:
        add("주의", "Dependabot 보안 경고가 꺼져 있어 의존성 취약점을 알 수 없습니다")
    else:
        severe = alerts.get("critical", 0) + alerts.get("high", 0)
        if severe:
            add("심각", f"의존성 보안 경고 높음 이상 {severe}건")
        if alerts.get("medium", 0):
            add("경고", f"의존성 보안 경고 보통 {alerts['medium']}건")
        if alerts.get("low", 0):
            add("주의", f"의존성 보안 경고 낮음 {alerts['low']}건")
    if not snap.get("dependabot_config"):
        add("주의", "의존성 자동 업데이트 설정(.github/dependabot.yml)이 없습니다")

    # 버전: CHANGELOG에 적은 버전의 릴리스가 없으면 릴리스를 빠뜨린 것
    changelog, release = snap.get("changelog_version"), snap.get("release")
    if changelog and release and release.lstrip("v") != changelog:
        add("경고", f"CHANGELOG {changelog}의 릴리스가 없습니다 (최신 릴리스 {release})")
    elif changelog and not release:
        add("경고", f"CHANGELOG {changelog}이 있지만 릴리스가 하나도 없습니다")

    # PR: 오래 열려 있는 PR
    stale = [p for p in snap.get("open_pulls", []) if _days_since(p["created_at"], now) > STALE_PR_DAYS]
    if stale:
        add("주의", f"{STALE_PR_DAYS}일 넘게 열린 PR {len(stale)}건: " + ", ".join(f"#{p['number']}" for p in stale))

    findings.sort(key=lambda f: LEVELS.index(f["level"]))
    level = findings[0]["level"] if findings else "정상"
    return {
        "repo": snap["repo"],
        "url": snap.get("url", ""),
        "version": _version(release, changelog),
        "release": release,
        "open_pull_count": len(snap.get("open_pulls", [])),
        "latest_pull": snap.get("latest_pull"),
        "ci": snap.get("ci"),
        # 같은 커밋의 CI 실패를 한 번만 알리는 데 쓴다
        "head_sha": snap.get("head_sha"),
        "level": level,
        "findings": findings,
    }
