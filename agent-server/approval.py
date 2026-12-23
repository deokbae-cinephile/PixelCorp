"""
PixelCorp 답변 대기열
개발자가 착수 단계에서 대표에게 한 질문 중 아직 답을 받지 못한 것을 저장한다 (stage="kickoff").
v3.0.0 전에는 QA 단계의 대표 확인 요청을 담았고, 표 이름과 메서드 이름은 그때 것을 그대로 쓴다.

SQLite 연결 풀을 사용하여 동시성을 처리하고,
서버 재시작 시 대기 중인 요청을 복원한다.
"""

import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional
from pathlib import Path


class ApprovalQueue:
    """승인 대기열 관리 (SQLite 기반, 스레드 안전)"""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or os.getenv(
            "APPROVAL_DB_PATH",
            Path(__file__).resolve().parent / "approval_queue.db"
        )
        # 스레드 안전한 연결 잠금
        self._lock = threading.RLock()
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        """SQLite 연결 반환 (WAL 모드로 동시성 개선)"""
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        # WAL 모드: 읽기/쓰기 동시성 개선
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")  # 5초 대기
        return conn

    def _init_db(self):
        """데이터베이스 초기화"""
        with self._lock:
            with self._get_connection() as conn:
                # 예전 표는 UNIQUE(issue_number, stage)라 저장소가 달라도 같은 번호면 덮어썼다.
                # SQLite는 UNIQUE를 바꿀 수 없으므로 이름을 바꿔 두고 새 표로 옮긴다
                row = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'approval_queue'").fetchone()
                migrate = row is not None and "UNIQUE(repo" not in row[0].replace(" ", "")
                if migrate:
                    columns = [r[1] for r in conn.execute("PRAGMA table_info(approval_queue)")]
                    if "repo" not in columns:
                        conn.execute("ALTER TABLE approval_queue ADD COLUMN repo TEXT")
                    conn.execute("ALTER TABLE approval_queue RENAME TO approval_queue_old")
                    conn.execute("DROP INDEX IF EXISTS idx_approval_status")
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS approval_queue (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        issue_number INTEGER NOT NULL,
                        stage TEXT NOT NULL DEFAULT 'deploy',
                        status TEXT NOT NULL DEFAULT 'pending',
                        requested_at TEXT NOT NULL,
                        responded_at TEXT,
                        response_comment TEXT,
                        retry_count INTEGER DEFAULT 0,
                        repo TEXT NOT NULL DEFAULT '',
                        UNIQUE(repo, issue_number, stage)
                    )
                """)
                if migrate:
                    conn.execute("""
                        INSERT INTO approval_queue (issue_number, stage, status, requested_at, responded_at,
                                                    response_comment, retry_count, repo)
                        SELECT issue_number, stage, status, requested_at, responded_at,
                               response_comment, retry_count, COALESCE(repo, '') FROM approval_queue_old
                    """)
                    conn.execute("DROP TABLE approval_queue_old")
                conn.execute("""
                    CREATE INDEX IF NOT EXISTS idx_approval_status 
                    ON approval_queue(status)
                """)
                conn.commit()

    def request_approval(self, issue_number: int, stage: str = "qa", repo: Optional[str] = None) -> Dict[str, Any]:
        """승인 요청 생성"""
        now = datetime.now(timezone.utc).isoformat()

        with self._lock:
            with self._get_connection() as conn:
                # 기존 요청이 있으면 업데이트, 없으면 생성
                conn.execute("""
                    INSERT INTO approval_queue (issue_number, stage, status, requested_at, repo)
                    VALUES (?, ?, 'pending', ?, ?)
                    ON CONFLICT(repo, issue_number, stage)
                    DO UPDATE SET status = 'pending', requested_at = ?, retry_count = 0
                """, (issue_number, stage, now, repo or "", now))
                conn.commit()

        return {
            "issue_number": issue_number,
            "stage": stage,
            "status": "pending",
            "requested_at": now,
            "repo": repo
        }

    def get_pending_approvals(self) -> List[Dict[str, Any]]:
        """대기 중인 승인 요청 목록 (FIFO)"""
        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.execute("""
                    SELECT * FROM approval_queue 
                    WHERE status = 'pending'
                    ORDER BY requested_at ASC
                """)
                rows = cursor.fetchall()

        return [dict(row) for row in rows]

    def respond_to_approval(self, issue_number: int, stage: str, approved: bool, comment: str = "", repo: Optional[str] = None) -> Dict[str, Any]:
        """승인/거부 응답 처리 (repo를 주면 그 저장소의 요청만)"""
        cond, extra = _repo_filter(repo)
        now = datetime.now(timezone.utc).isoformat()
        status = "approved" if approved else "rejected"

        with self._lock:
            with self._get_connection() as conn:
                # 거부인 경우 retry_count 증가 (재시도 로직용)
                if approved:
                    conn.execute("""
                        UPDATE approval_queue 
                        SET status = ?, responded_at = ?, response_comment = ?
                        WHERE issue_number = ? AND stage = ?""" + cond, (status, now, comment, issue_number, stage, *extra))
                else:
                    # 거부 시 retry_count 증가 (무한 재시도 방지용 카운터)
                    conn.execute("""
                        UPDATE approval_queue 
                        SET status = ?, responded_at = ?, response_comment = ?,
                            retry_count = COALESCE(retry_count, 0) + 1
                        WHERE issue_number = ? AND stage = ?""" + cond, (status, now, comment, issue_number, stage, *extra))
                conn.commit()

        return {
            "issue_number": issue_number,
            "stage": stage,
            "status": status,
            "responded_at": now,
            "comment": comment
        }

    def claim_answer(self, issue_number: int, stage: str, repo: str) -> bool:
        """답변 처리를 맡는다: 기다리던 요청을 한 번에 '답변 중'으로 바꾼 쪽만 True (동시에 두 번 답해도 하나만 성공)"""
        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.execute("""
                    UPDATE approval_queue SET status = 'answering'
                    WHERE issue_number = ? AND stage = ? AND repo = ? AND status = 'pending'""", (issue_number, stage, repo))
                conn.commit()
                return cursor.rowcount == 1

    def release_answer(self, issue_number: int, stage: str, repo: str, status: str = "pending") -> None:
        """답변을 남기지 못했으면 되돌린다 (그 사이 다른 상태로 바뀌었으면 그대로 둔다)"""
        with self._lock:
            with self._get_connection() as conn:
                conn.execute("""
                    UPDATE approval_queue SET status = ?
                    WHERE issue_number = ? AND stage = ? AND repo = ? AND status = 'answering'""", (status, issue_number, stage, repo))
                conn.commit()

    def cancel_approval(self, issue_number: int, stage: str = "qa", repo: Optional[str] = None) -> None:
        """대기 중인 요청을 취소 (사용자가 이슈를 직접 다른 단계로 옮겼을 때)"""
        cond, extra = _repo_filter(repo)
        with self._lock:
            with self._get_connection() as conn:
                conn.execute("""
                    UPDATE approval_queue SET status = 'cancelled'
                    WHERE issue_number = ? AND stage = ? AND status IN ('pending', 'answering')""" + cond, (issue_number, stage, *extra))
                conn.commit()

    def get_approval_status(self, issue_number: int, stage: str = "qa", repo: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """특정 이슈/단계의 승인 상태 조회 (repo를 주면 그 저장소만, 아니면 가장 최근 요청)"""
        cond, extra = _repo_filter(repo)
        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.execute("""
                    SELECT * FROM approval_queue 
                    WHERE issue_number = ? AND stage = ?""" + cond + " ORDER BY requested_at DESC", (issue_number, stage, *extra))
                row = cursor.fetchone()

        return dict(row) if row else None

    def is_approved(self, issue_number: int, stage: str = "qa", repo: Optional[str] = None) -> bool:
        """승인 여부 확인"""
        approval = self.get_approval_status(issue_number, stage, repo)
        return approval is not None and approval["status"] == "approved"

    def get_history(self, issue_number: int, limit: int = 10, repo: Optional[str] = None) -> List[Dict[str, Any]]:
        """이슈별 승인/거부 히스토리"""
        cond, extra = _repo_filter(repo)
        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.execute("""
                    SELECT * FROM approval_queue 
                    WHERE issue_number = ?""" + cond + """
                    ORDER BY requested_at DESC
                    LIMIT ?
                """, (issue_number, *extra, limit))
                rows = cursor.fetchall()

        return [dict(row) for row in rows]

    def get_rejected_approvals(self, issue_number: int) -> List[Dict[str, Any]]:
        """거부된 승인 요청 목록 (재시도 로직용)"""
        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.execute("""
                    SELECT * FROM approval_queue 
                    WHERE issue_number = ? AND status = 'rejected'
                    ORDER BY responded_at DESC
                """, (issue_number,))
                rows = cursor.fetchall()

        return [dict(row) for row in rows]


def _repo_filter(repo: Optional[str]) -> tuple:
    """저장소 조건 SQL 조각과 값 (repo가 None이면 조건 없음: 예전 호출 호환)"""
    return (" AND repo = ?", (repo,)) if repo is not None else ("", ())


# 전역 인스턴스 (싱글턴 패턴)
_queue: Optional[ApprovalQueue] = None
_queue_lock = threading.Lock()


def get_approval_queue() -> ApprovalQueue:
    """전역 승인 큐 인스턴스 반환 (스레드 안전)"""
    global _queue
    if _queue is None:
        with _queue_lock:
            # double-checked locking 패턴
            if _queue is None:
                _queue = ApprovalQueue()
    return _queue


def restore_pending_approvals() -> List[Dict[str, Any]]:
    """서버 재시작 시 대기 중인 승인 요청 복원"""
    queue = get_approval_queue()
    return queue.get_pending_approvals()
