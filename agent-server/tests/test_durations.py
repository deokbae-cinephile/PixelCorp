"""이슈 소요 시간 기록(durations.py)"""
import durations
import kickoff
from task_types import DEV_STARTED, KICKOFF_STARTED, PLAN_HEADER

Q = [{"question": "어떻게?", "options": ["가", "나"], "recommended": 0}]


def _c(time, body):
    return {"created_at": f"2026-12-18T{time}+00:00", "body": body}


def test_timeline_splits_time_by_stage_and_separates_answer_wait():
    """대기 → 착수 → 답 대기 → 착수 → 개발 → QA 순으로 구간을 나누고, 답을 기다린 시간은 착수와 따로 센다"""
    comments = [
        _c("10:02:00", f"{KICKOFF_STARTED}: 기획자가 이슈를 확인하고 있어요."),
        _c("10:03:00", kickoff.render_question_comment(Q)),
        _c("10:33:00", kickoff.render_answer_comment(Q, ["가"])),
        _c("10:35:00", f"{PLAN_HEADER}\n\n### 목표"),
        _c("10:55:00", "🔎 **QA**: PR #7을 올렸어요. CodeRabbit 리뷰를 요청하고 CI와 리뷰를 기다리고 있어요."),
        _c("10:58:00", "🔎 **QA**: 수정 1회차: CI 실패 1건"),
    ]
    line = durations.timeline("2026-12-18T10:00:00+00:00", "2026-12-18T11:05:00+00:00", comments)
    assert line["closed"] and line["total_seconds"] == 65 * 60
    # v4.0.0: PR 감시(옛 QA)는 개발에 합쳐 센다
    assert line["stages"] == {"pending": 120, "kickoff": 60 + 120, "waiting": 1800, "design": 0, "development": 1200 + 600}
    assert durations.summary(line) == "총 1시간 5분 (대기 2분 · 기획 3분 · 답 대기 30분 · 개발 30분)"


def test_rework_adds_to_the_same_stages():
    """재작업으로 다시 돌면 같은 단계에 더한다"""
    comments = [
        _c("10:01:00", f"{KICKOFF_STARTED}: 시작"), _c("10:02:00", f"{PLAN_HEADER}\n\n1"),
        _c("10:12:00", "🔎 **QA**: PR #3을 올렸어요."),
        _c("10:20:00", "## ↩️ 대기로 돌려보냈어요\n\n**사유:** CI 실패"),
        _c("10:21:00", f"{KICKOFF_STARTED}: 시작"), _c("10:23:00", f"{PLAN_HEADER}\n\n2"),
        _c("10:28:00", "🔎 **QA**: PR #4를 올렸어요."),
    ]
    stages = durations.timeline("2026-12-18T10:00:00+00:00", "2026-12-18T10:30:00+00:00", comments)["stages"]
    # "PR #4를"처럼 조사가 달라 못 알아본 코멘트는 건너뛰어 개발이 이어진 것으로 센다
    assert stages["pending"] == 120 and stages["kickoff"] == 180 and stages["development"] == 600 + 420 + 480


def test_open_issue_counts_up_to_now_and_bad_times_do_not_break():
    line = durations.timeline("2026-12-01T10:00:00+00:00", None, [])
    assert not line["closed"] and line["stages"]["pending"] == line["total_seconds"] > 0
    assert durations.timeline(None, None, [])["total_seconds"] == 0
    assert durations.summary({"total_seconds": 0, "stages": {}}) == ""
    assert durations.human(45) == "45초" and durations.human(125) == "2분 5초" and durations.human(600) == "10분"


def test_기획서_뒤_개발_시작_전까지는_앞_작업을_기다린_대기로_센다():
    """wavve-copy #11: 기획서 뒤 앞 작업(#10)이 끝나길 기다린 시간이 개발 47분에 섞여 실제 개발(14분)보다 크게 보였다"""
    from task_types import DEV_STARTED, PLAN_HEADER
    line = durations.timeline("2026-12-18T00:00:00+00:00", "2026-12-18T01:00:00+00:00", [
        _c("00:00:10", "▶️ **착수**: 기획자가 이슈를 확인하고 있어요."),
        _c("00:02:00", f"{PLAN_HEADER}\n\n목표"),
        _c("00:30:00", f"{DEV_STARTED}: 개발자가 구현을 시작했어요."),
        _c("00:45:00", "🔎 **QA**: PR #3을 올렸어요."),
    ])
    # 개발 15분 + PR 감시 15분(개발에 합침)
    assert line["stages"]["development"] == 30 * 60
    assert line["stages"]["pending"] == 10 + 28 * 60


def test_개발_시작_표식이_없는_옛_이슈는_기획서부터_개발로_센다():
    from task_types import PLAN_HEADER
    line = durations.timeline("2026-12-18T00:00:00+00:00", "2026-12-18T01:00:00+00:00", [
        _c("00:02:00", f"{PLAN_HEADER}\n\n목표"),
        _c("00:45:00", "🔎 **QA**: PR #3을 올렸어요."),
    ])
    assert line["stages"]["development"] == 58 * 60


def test_디자인_단계는_디자인_시작부터_명세까지로_센다():
    from task_types import DESIGN_SPEC_HEADER, DESIGN_STARTED, PLAN_HEADER
    line = durations.timeline("2026-12-18T00:00:00+00:00", "2026-12-18T01:00:00+00:00", [
        _c("00:00:00", "▶️ **기획**: 기획자가 이슈를 확인하고 있어요."),
        _c("00:05:00", f"{PLAN_HEADER}\n\n목표"),
        _c("00:05:00", f"{DESIGN_STARTED}: 디자이너가 화면 명세를 쓰고 있어요."),
        _c("00:15:00", f"{DESIGN_SPEC_HEADER}\n\n명세"),
        _c("00:15:00", f"{DEV_STARTED}: 개발자가 구현을 시작했어요."),
    ])
    assert line["stages"]["kickoff"] == 5 * 60 and line["stages"]["design"] == 10 * 60 and line["stages"]["development"] == 45 * 60
