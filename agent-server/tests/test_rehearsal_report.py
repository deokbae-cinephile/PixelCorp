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
