#!/usr/bin/env python3
"""
리허설: 버리는 새 프로젝트를 등록해 등록 → 준비 → ROADMAP 작업 N개 완료까지 자동으로 돌리고,
단계별 시각·걸린 시간·수정 횟수를 기록한다. 바꾼 뒤 실제 흐름이 끝까지 도는지 확인하는 용도다.

사용법: python3 scripts/rehearsal.py --name rehearsal-1215 [--items 3] [--timeout-min 180] [--delete] [--form 양식.json] [--until-stage 2] [--interval 120] [--stop-grace-min 30]
  --form: 레파지토리 양식(JSON, POST /api/projects의 project 값). 없으면 아래 FORM(할 일 앱)
  --until-stage N: 앞 작업 N개 대신, 계획 이슈에 'N단계 작업을 등록했어요'가 남을 때(앞 단계 작업이 끝남)를 성공으로 본다
  --stop-grace-min N: 이슈가 멈춰도 감시(진행 기록·착수 질문 자동 답변)를 이어 가고, 같은 멈춤이 N분 넘게 그대로일 때만 끝낸다
  --delete: 끝나면 테스트 저장소를 지운다(관리 목록·작업 폴더도 정리). 지우기 전에 이슈·PR 기록은 보고서에 남는다.
보고서: agent-server/logs/rehearsal-<이름>.md
"""

import argparse
import http.client
import json
import re
import shutil
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "agent-server"
API = "http://127.0.0.1:8000"
GITHUB = "https://api.github.com"
# 서버를 다시 켜는 중이거나 응답이 늦을 때 나는 오류 (URLError·연결 끊김·시간 초과는 OSError, 깨진 JSON은 ValueError)
NETWORK_ERRORS = (OSError, http.client.HTTPException, ValueError)
KST = timezone(timedelta(hours=9))
ITEM_RE = re.compile(r"<!--\s*plan-item:\s*parent=(\d+)\s+order=(\d+)\s*-->")
# 보고서 표의 단계 이름 (라벨 → 화면 이름)
STAGE_NAMES = {"stage/pending": "대기", "stage/kickoff": "착수", "stage/development": "개발", "stage/qa": "QA"}
# 이 말로 시작하는 마지막 코멘트가 보이면 흐름이 멈춘 것으로 본다
STOP_MARKERS = ("멈췄어요", "실행하지 못했어요", "준비하지 못했어요")
# 리허설용 작은 프로젝트: 화면 작업 둘과 설정 작업이 나오도록 기능을 작게 준다
FORM = {
    "overview": "할 일을 적고 완료 표시하는 작은 웹 앱 (리허설용)",
    "stack": ["React", "TypeScript", "Tailwind CSS", "Vitest"],
    "package_manager": "pnpm",
    "features": "할 일 추가와 삭제\n완료 표시와 남은 개수 보기",
    "design_refs": "https://todomvc.com/examples/react/dist/",
    "apis": "",
}


def env(name: str, default: str = None) -> str:
    for line in (SERVER / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip().strip("\"'")
    if default is not None:
        return default
    sys.exit(f"agent-server/.env에 {name}가 없습니다")


def call(url: str, token: str = "", api_key: str = "", method: str = "GET", body=None):
    headers = {"Accept": "application/vnd.github+json", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if api_key:
        headers["X-API-Key"] = api_key
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=60) as res:
        raw = res.read()
        return json.loads(raw) if raw else None


def pages(url: str, token: str) -> list:
    """GitHub 목록을 끝까지 읽는다 (한 쪽에 100개까지만 온다)"""
    items, page = [], 1
    while True:
        got = call(f"{url}{'&' if '?' in url else '?'}per_page=100&page={page}", token) or []
        items += got
        if len(got) < 100:
            return items
        page += 1


def head(body: str) -> str:
    """코멘트 첫 줄 (빈 코멘트면 빈 글)"""
    return next(iter((body or "").splitlines()), "")


def kst(iso: str) -> str:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(KST).strftime("%H:%M:%S")


def minutes(a: str, b: str) -> str:
    sec = (datetime.fromisoformat(b.replace("Z", "+00:00")) - datetime.fromisoformat(a.replace("Z", "+00:00"))).total_seconds()
    return f"{int(sec // 60)}분 {int(sec % 60)}초"


def snapshot(repo: str, token: str, cache: dict = None):
    """이슈(PR 제외)와 각 이슈의 코멘트를 읽는다. cache를 주면 바뀐(updated_at) 이슈의 코멘트만 다시 읽는다
    (이슈마다 매번 읽으면 GitHub 요청 한도를 바닥내 계정이 제한될 수 있다, 2026-12-22)"""
    cache = {} if cache is None else cache
    issues = [i for i in pages(f"{GITHUB}/repos/{repo}/issues?state=all", token) if "pull_request" not in i]
    for i in issues:
        seen = cache.get(i["number"])
        if seen and seen[0] == i["updated_at"]:
            i["comments_list"] = seen[1]
            continue
        i["comments_list"] = pages(f"{GITHUB}/repos/{repo}/issues/{i['number']}/comments", token) if i["comments"] else []
        cache[i["number"]] = (i["updated_at"], i["comments_list"])
    return sorted(issues, key=lambda i: i["number"])


def report(repo: str, started: str, issues: list, outcome: str, items_goal: int) -> str:
    lines = [f"# 리허설 보고서: {repo}", "", f"- 시작: {kst(started)} (한국 시간)", f"- 결과: {outcome}", ""]
    plan = next((i for i in issues if "<!-- project-plan -->" in (i.get("body") or "")), None)
    if plan:
        lines += ["## 준비 단계 (계획 이슈)", ""]
        for c in plan["comments_list"]:
            lines.append(f"- {kst(c['created_at'])} {head(c['body'])[:90]}")
        if plan.get("closed_at"):
            lines.append(f"- 준비에 걸린 시간: {minutes(started, plan['closed_at'])}")
        lines.append("")
    items = sorted((i for i in issues if ITEM_RE.search(i.get("body") or "")),
                   key=lambda i: int(ITEM_RE.search(i["body"]).group(2)))[:items_goal]
    if items:
        lines += ["## ROADMAP 작업", "", "| 순서 | 이슈 | 제목 | 시작 → 종료 | 모델 수정 | 결과 |", "|---|---|---|---|---|---|"]
        for i in items:
            cs = i["comments_list"]
            labels = {lb["name"] for lb in i.get("labels") or []}
            rounds = max([int(m.group(1)) for c in cs for m in [re.search(r"수정 (\d+)회차", c["body"])] if m] or [0])
            # 시작은 서버가 이 작업을 처음 건드린 코멘트 시각 (이슈를 만든 때는 줄을 선 때라 실제 시작과 다르다)
            if not cs and i["state"] == "closed":
                # 시작 전에 대표가 종료로 옮기면 코멘트 없이 닫힌다
                took, state = "-", "완료"
            elif not cs:
                took, state = "-", "시작 전"
            else:
                start = cs[0]["created_at"]
                if i["state"] == "closed" and i.get("closed_at"):
                    mins = int((datetime.fromisoformat(i["closed_at"].replace("Z", "+00:00"))
                                - datetime.fromisoformat(start.replace("Z", "+00:00"))).total_seconds() // 60)
                    took, state = f"{kst(start)[:5]} → {kst(i['closed_at'])[:5]} ({mins}분)", "완료"
                elif "status/stopped" in labels:
                    # 멈춤 사유는 마지막 멈춤 코멘트의 제목 (## ⚠️ … 멈췄어요)
                    stop = next((head(c["body"]) for c in reversed(cs) if any(m in head(c["body"]) for m in STOP_MARKERS)), "")
                    took, state = f"{kst(start)[:5]} → 멈춤", f"멈춤: {stop.lstrip('#⚠️ ').strip()[:40]}" if stop else "멈춤"
                else:
                    stage = next((STAGE_NAMES[n] for n in ("stage/qa", "stage/development", "stage/kickoff", "stage/pending") if n in labels), "")
                    took, state = f"{kst(start)[:5]} → 진행 중", f"진행 중({stage})" if stage else "진행 중"
            lines.append(f"| {ITEM_RE.search(i['body']).group(2)} | #{i['number']} | {i['title'][:40]} | {took} | {rounds} | {state} |")
    return "\n".join(lines) + "\n"


def stalled(issues: list, since: dict, now: float, grace_sec: float):
    """멈춘 채 grace_sec 넘게 그대로인 이슈 (없으면 None). since에 (이슈 번호, 마지막 코멘트 id)별로 처음 본 시각을 쌓는다.
    새 코멘트가 달리거나 멈춤이 풀리면 그 기록이 빠져 처음부터 다시 센다 (대표가 다시 진행하거나 복구 순찰이 이어 갈 수 있다)"""
    current = {}
    for i in issues:
        cs = i["comments_list"]
        labels = {lb["name"] for lb in i.get("labels") or []}
        marked = bool(cs) and any(m in head(cs[-1]["body"]) for m in STOP_MARKERS)
        if i["state"] == "open" and ("status/stopped" in labels or marked):
            current[(i["number"], cs[-1]["id"] if cs else None)] = i
    for key in list(since):
        if key not in current:
            del since[key]
    for key, issue in current.items():
        if now - since.setdefault(key, now) >= grace_sec:
            return issue
    return None


def answer_questions(repo: str, api_key: str):
    """이 저장소의 착수 질문에 개발자 추천 보기로 답한다 (답을 기다리느라 리허설이 서지 않게)"""
    try:
        pending = call(f"{API}/api/kickoff/questions", api_key=api_key).get("questions", [])
    except NETWORK_ERRORS as e:
        print(f"착수 질문 조회 실패(다시 시도): {e}", flush=True)
        return
    for item in pending:
        if item.get("repo") != repo:
            continue
        answers = [q["options"][q.get("recommended", 0)] for q in item["questions"]]
        try:
            call(f"{API}/api/kickoff/answer", api_key=api_key, method="POST",
                 body={"repo": repo, "issue_number": item["issue_number"], "answers": answers})
            print(f"착수 질문 자동 답변(추천): #{item['issue_number']} {answers}", flush=True)
        except NETWORK_ERRORS as e:
            print(f"착수 답변 실패(다시 시도): {e}", flush=True)


def cleanup(repo: str, token: str):
    """테스트 저장소를 지우고 관리 목록·작업 폴더에서도 뺀다"""
    for name in ("known_repos.json", "security_updates_enabled.json"):
        path = SERVER / name
        if path.exists():
            value = json.loads(path.read_text(encoding="utf-8"))
            value = [r for r in value if r != repo] if isinstance(value, list) else {k: v for k, v in value.items() if k != repo}
            path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        call(f"{GITHUB}/repos/{repo}", token, method="DELETE")
    except NETWORK_ERRORS as e:
        print(f"저장소 삭제 실패: {e}")
    # 작업 폴더와 디자인 기준용 폴더 (workspace.py·design_doc.py와 같은 위치)
    work = Path(env("AGENT_WORKSPACE_ROOT", "") or ROOT / "workspaces")
    design = Path(env("DESIGNER_WORKSPACE_ROOT", "") or work.parent / "workspaces-designer")
    for folder in (work, design):
        shutil.rmtree(folder / repo, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", required=True)
    parser.add_argument("--items", type=int, default=3)
    parser.add_argument("--timeout-min", type=int, default=180)
    parser.add_argument("--delete", action="store_true")
    # 착수 질문에 사람이 답하게 두려면 이 옵션을 준다 (기본은 개발자 추천 보기로 자동 답변: 사람 없이 끝까지 돌리기 위함)
    parser.add_argument("--no-auto-answer", action="store_true")
    parser.add_argument("--form", default="")
    parser.add_argument("--until-stage", type=int, default=0)
    # GitHub 조회 간격(초). 짧으면 요청 한도를 빨리 쓴다
    parser.add_argument("--interval", type=int, default=120)
    # 멈춤이 이 시간(분) 넘게 그대로일 때만 끝낸다 (한 번 보고 바로 끝내면 그 뒤 착수 질문 답변·진행 기록이 멈춘다)
    parser.add_argument("--stop-grace-min", type=int, default=30)
    args = parser.parse_args()
    form = json.loads(Path(args.form).read_text(encoding="utf-8")) if args.form else FORM
    # 단계 기준이면 보고서에 그 단계까지의 작업을 모두 적는다
    items_goal = 999 if args.until_stage else args.items
    token, api_key = env("GITHUB_TOKEN"), env("PIXELCORP_API_KEY")
    created = call(f"{API}/api/projects", api_key=api_key, method="POST",
                   body={"name": args.name, "description": form.get("overview", ""), "private": False, "project": form})
    # 저장소는 토큰 계정 아래에 만들어진다 (서버가 알려 준 전체 이름을 쓴다)
    repo = created["repo"]
    started = datetime.now(timezone.utc).isoformat()
    print(f"등록: {created.get('repo')} (계획 이슈 #{created.get('issue', {}).get('number')}) {kst(started)}", flush=True)

    deadline = time.time() + args.timeout_min * 60
    outcome, issues, seen, cache, stop_since = "시간 초과", [], set(), {}, {}
    while time.time() < deadline:
        time.sleep(args.interval)
        if not args.no_auto_answer:
            answer_questions(repo, api_key)
        try:
            issues = snapshot(repo, token, cache)
        except NETWORK_ERRORS as e:
            print(f"조회 실패(다시 시도): {e}", flush=True)
            continue
        # 새 코멘트를 진행 기록으로 찍는다
        for i in issues:
            for c in i["comments_list"]:
                if c["id"] not in seen:
                    seen.add(c["id"])
                    print(f"{kst(c['created_at'])} #{i['number']} {head(c['body'])[:90]}", flush=True)
        stuck = stalled(issues, stop_since, time.time(), args.stop_grace_min * 60)
        if stuck:
            last = head(stuck["comments_list"][-1]["body"])[:60] if stuck["comments_list"] else "status/stopped"
            outcome = f"멈춤({args.stop_grace_min}분 넘게 그대로): #{stuck['number']} {last}"
            break
        if args.until_stage:
            marker = f"## 🚀 {args.until_stage}단계 작업을 등록했어요"
            if any(c["body"].startswith(marker) for i in issues for c in i["comments_list"]):
                outcome = f"성공: {args.until_stage - 1}단계 작업 완료, {args.until_stage}단계 등록"
                break
            continue
        items = sorted((i for i in issues if ITEM_RE.search(i.get("body") or "")), key=lambda i: int(ITEM_RE.search(i["body"]).group(2)))
        if len(items) >= args.items and all(i["state"] == "closed" for i in items[:args.items]):
            outcome = f"성공: 앞 작업 {args.items}개 완료"
            break

    text = report(repo, started, issues, outcome, items_goal)
    out = SERVER / "logs" / f"rehearsal-{args.name}.md"
    out.write_text(text, encoding="utf-8")
    print("\n" + text + f"\n보고서: {out}", flush=True)
    if args.delete:
        cleanup(repo, token)
        print(f"테스트 저장소를 지웠습니다: {repo}", flush=True)


if __name__ == "__main__":
    main()
