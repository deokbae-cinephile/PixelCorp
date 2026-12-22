"""
SQLite 기반 에이전트 결과 캐시
이슈별 단계별 결과를 영구 저장하고, 재시도 시 컨텍스트로 로드
"""

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional


class AgentResult:
    """에이전트 결과 데이터 클래스"""

    def __init__(
        self,
        issue_number: int,
        stage: str,
        status: str,
        output: Dict[str, Any],
        duration_ms: int = 0,
        repo: str = ""
    ):
        # 이슈 번호는 저장소마다 겹치므로 저장소(owner/repo)와 함께 구분한다
        self.repo = repo
        self.issue_number = issue_number
        self.stage = stage
        self.status = status  # success, error, timeout
        self.output = output
        self.duration_ms = duration_ms
        self.timestamp = datetime.now(timezone.utc).isoformat()

    def to_dict(self) -> Dict[str, Any]:
        return {
            'repo': self.repo,
            'issue_number': self.issue_number,
            'stage': self.stage,
            'status': self.status,
            'output': self.output,
            'duration_ms': self.duration_ms,
            'timestamp': self.timestamp
        }


class SQLiteCache:
    """SQLite 기반 에이전트 결과 캐시"""

    def __init__(self, db_path: Optional[str] = None):
        if db_path is None:
            # 기본 경로: agent-server/cache/agent_results.db (AGENT_RESULTS_DB로 바꿀 수 있음, 테스트는 임시 파일)
            base_dir = Path(__file__).resolve().parent.parent
            db_path = os.getenv("AGENT_RESULTS_DB") or str(base_dir / "cache" / "agent_results.db")

        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        """데이터베이스 초기화"""
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        with sqlite3.connect(self.db_path) as conn:
            # 예전 표(저장소 열 없음)는 이름을 바꿔 두고 새 표로 옮긴다 (SQLite는 UNIQUE 조건을 바꿀 수 없다)
            cols = [row[1] for row in conn.execute("PRAGMA table_info(agent_results)")]
            migrate = bool(cols) and "repo" not in cols
            if migrate:
                conn.execute("ALTER TABLE agent_results RENAME TO agent_results_old")

            conn.execute("""
                CREATE TABLE IF NOT EXISTS agent_results (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    repo TEXT NOT NULL DEFAULT '',
                    issue_number INTEGER NOT NULL,
                    stage TEXT NOT NULL,
                    status TEXT NOT NULL,
                    output TEXT NOT NULL,
                    duration_ms INTEGER DEFAULT 0,
                    timestamp TEXT NOT NULL,

                    UNIQUE(repo, issue_number, stage)
                )
            """)

            if migrate:
                # 예전 기록은 어느 저장소 것인지 알 수 없으므로 저장소를 빈 값으로 둔다 (다른 저장소 이슈에 섞이지 않음)
                conn.execute("""
                    INSERT INTO agent_results (repo, issue_number, stage, status, output, duration_ms, timestamp)
                    SELECT '', issue_number, stage, status, output, duration_ms, timestamp FROM agent_results_old
                """)
                conn.execute("DROP TABLE agent_results_old")

            # 인덱스 추가 (조회 성능 향상)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_repo_issue_stage
                ON agent_results(repo, issue_number, stage)
            """)

    def save(self, result: AgentResult) -> None:
        """결과 저장 (upsert)"""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO agent_results
                (repo, issue_number, stage, status, output, duration_ms, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.repo,
                    result.issue_number,
                    result.stage,
                    result.status,
                    json.dumps(result.output, ensure_ascii=False),
                    result.duration_ms,
                    result.timestamp
                )
            )

    def get(self, issue_number: int, stage: str, repo: str = "") -> Optional[Dict[str, Any]]:
        """특정 이슈·단계의 결과 조회"""
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT output, status, duration_ms, timestamp
                FROM agent_results
                WHERE repo = ? AND issue_number = ? AND stage = ?
                """,
                (repo, issue_number, stage)
            ).fetchone()

        if row is None:
            return None

        return {
            'output': json.loads(row[0]),
            'status': row[1],
            'duration_ms': row[2],
            'timestamp': row[3]
        }

    def get_by_issue(self, issue_number: int, repo: str = "") -> List[Dict[str, Any]]:
        """특정 이슈의 모든 단계 결과 조회"""
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT stage, status, output, duration_ms, timestamp
                FROM agent_results
                WHERE repo = ? AND issue_number = ?
                ORDER BY timestamp ASC
                """,
                (repo, issue_number)
            ).fetchall()

        return [
            {
                'stage': row[0],
                'status': row[1],
                'output': json.loads(row[2]),
                'duration_ms': row[3],
                'timestamp': row[4]
            }
            for row in rows
        ]

    def get_all(self, limit: int = 100) -> List[Dict[str, Any]]:
        """전체 결과 조회 (최 recent first)"""
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT issue_number, stage, status, output, duration_ms, timestamp, repo
                FROM agent_results
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (limit,)
            ).fetchall()

        return [
            {
                'issue_number': row[0],
                'stage': row[1],
                'status': row[2],
                'output': json.loads(row[3]),
                'duration_ms': row[4],
                'timestamp': row[5],
                'repo': row[6]
            }
            for row in rows
        ]

    def delete(self, issue_number: int, stage: Optional[str] = None, repo: str = "") -> int:
        """결과 삭제 (stage가 없으면 이슈의 모든 결과 삭제)"""
        with sqlite3.connect(self.db_path) as conn:
            if stage:
                cursor = conn.execute(
                    "DELETE FROM agent_results WHERE repo = ? AND issue_number = ? AND stage = ?",
                    (repo, issue_number, stage)
                )
            else:
                cursor = conn.execute(
                    "DELETE FROM agent_results WHERE repo = ? AND issue_number = ?",
                    (repo, issue_number)
                )

            return cursor.rowcount

    def get_stats(self) -> Dict[str, Any]:
        """통계 조회"""
        with sqlite3.connect(self.db_path) as conn:
            total = conn.execute("SELECT COUNT(*) FROM agent_results").fetchone()[0]

            by_stage = {}
            rows = conn.execute(
                "SELECT stage, COUNT(*) FROM agent_results GROUP BY stage"
            ).fetchall()
            for stage, count in rows:
                by_stage[stage] = count

            by_status = {}
            rows = conn.execute(
                "SELECT status, COUNT(*) FROM agent_results GROUP BY status"
            ).fetchall()
            for status, count in rows:
                by_status[status] = count

        return {
            'total': total,
            'by_stage': by_stage,
            'by_status': by_status
        }


# 전역 캐시 인스턴스 (싱글턴)
_cache_instance: Optional[SQLiteCache] = None


def get_cache() -> SQLiteCache:
    """전역 캐시 인스턴스 반환"""
    global _cache_instance
    if _cache_instance is None:
        _cache_instance = SQLiteCache()
    return _cache_instance
