"""scripts/rehearsal.py 보고서의 ROADMAP 작업 표 (wavve-copy-4: 시작 → 종료가 모두 '-', 결과에 마지막 코멘트 제목만 나왔다)"""
import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location("rehearsal", Path(__file__).resolve().parents[2] / "scripts" / "rehearsal.py")
rehearsal = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rehearsal)


def _item(number, order, state="open", labels=(), comments=(), closed_at=None):
    return {"number": number, "title": f"작업 {order}", "state": state, "closed_at": closed_at,
            "created_at": "2026-12-22T04:22:00Z", "body": f"<!-- plan-item: parent=1 order={order} -->\n작업",
            "labels": [{"name": n} for n in labels],
            "comments_list": [{"created_at": t, "body": b} for t, b in comments]}


def _rows(issues):
    md = rehearsal.report("o/r", "2026-12-22T04:00:00Z", issues, "끝", 10)
    return [line for line in md.splitlines() if line.startswith("| ") and not line.startswith("| 순서")]


def test_작업_표는_실제_시작_시각과_상태를_보인다():
    rows = _rows([
        _item(9, 1, "closed", ["stage/closed"], [("2026-12-22T04:22:46Z", "▶️ **기획**: 시작")], closed_at="2026-12-22T05:02:46Z"),
        _item(10, 2, labels=["stage/qa", "status/stopped"],
              comments=[("2026-12-22T05:03:00Z", "▶️ **기획**: 시작"), ("2026-12-22T05:14:10Z", "## ⚠️ PR 감시를 멈췄어요\n\n이유")]),
        _item(11, 3, labels=["stage/design"], comments=[("2026-12-22T05:20:00Z", "▶️ **기획**: 시작")]),
        _item(12, 4, labels=["stage/pending"]),
    ])
    assert "13:22 → 14:02 (40분)" in rows[0] and "완료" in rows[0]
    assert "14:03 → 멈춤" in rows[1] and "멈춤: PR 감시를 멈췄어요" in rows[1]
    assert "14:20 → 진행 중" in rows[2] and "진행 중(디자인)" in rows[2]
    assert "시작 전" in rows[3]


def test_코멘트_없이_닫힌_작업은_완료다():
    """시작 전에 대표가 종료로 옮기면 코멘트 없이 닫힌다 (CodeRabbit 지적)"""
    rows = _rows([_item(9, 1, "closed", ["stage/closed"], closed_at="2026-12-22T05:02:46Z")])
    assert "| - |" in rows[0] and "완료" in rows[0]


def _stopped(number, comment_id, body="## ⚠️ PR 감시를 멈췄어요\n\n이유", labels=("status/stopped",)):
    return {"number": number, "state": "open", "labels": [{"name": n} for n in labels],
            "comments_list": [{"id": comment_id, "created_at": "2026-12-22T05:14:10Z", "body": body}]}


def test_멈춤이_한_번_보여도_바로_끝내지_않고_유예_시간이_지나야_끝낸다():
    """멈춤을 처음 본 즉시 끝내 그 뒤 착수 질문 자동 답변·진행 기록이 멈췄다 (2026-12-23)"""
    since = {}
    issue = _stopped(10, 1)
    assert rehearsal.stalled([issue], since, now=0, grace_sec=1800) is None
    assert rehearsal.stalled([issue], since, now=1799, grace_sec=1800) is None
    assert rehearsal.stalled([issue], since, now=1800, grace_sec=1800) is issue


def test_멈춘_뒤_새_코멘트가_달리거나_풀리면_유예를_처음부터_센다():
    since = {}
    rehearsal.stalled([_stopped(10, 1)], since, now=0, grace_sec=1800)
    # 다시 진행되어 새 코멘트가 달리고 또 멈췄다: 그때부터 다시 센다
    assert rehearsal.stalled([_stopped(10, 2)], since, now=1000, grace_sec=1800) is None
    assert rehearsal.stalled([_stopped(10, 2)], since, now=2700, grace_sec=1800) is None
    # 멈춤이 풀렸다가 다시 멈춰도 처음부터 센다
    rehearsal.stalled([_stopped(10, 3, body="▶️ 다시 진행", labels=())], since, now=2800, grace_sec=1800)
    assert rehearsal.stalled([_stopped(10, 3)], since, now=2900, grace_sec=1800) is None


def test_멈춤_표식_코멘트만_있어도_멈춘_것으로_본다():
    since = {}
    issue = _stopped(11, 1, labels=())
    rehearsal.stalled([issue], since, now=0, grace_sec=60)
    assert rehearsal.stalled([issue], since, now=60, grace_sec=60) is issue
