"""승인 큐 테스트: 재요청, 취소, 저장소 저장, 구 DB 마이그레이션"""
from approval import ApprovalQueue


def test_rerequest_resets_to_pending(tmp_path):
    """승인된 이슈가 다시 확인 단계에 오면 새 요청이 대기 상태로 시작한다"""
    queue = ApprovalQueue(db_path=str(tmp_path / "a.db"))
    queue.request_approval(1, "qa")
    queue.respond_to_approval(1, "qa", approved=True)
    assert queue.is_approved(1, "qa")

    queue.request_approval(1, "qa")
    assert queue.get_approval_status(1, "qa")["status"] == "pending"


def test_cancel_only_affects_pending(tmp_path):
    queue = ApprovalQueue(db_path=str(tmp_path / "a.db"))
    queue.request_approval(2, "qa")
    queue.cancel_approval(2, "qa")
    assert queue.get_approval_status(2, "qa")["status"] == "cancelled"
    assert queue.get_pending_approvals() == []

    queue.request_approval(3, "qa")
    queue.respond_to_approval(3, "qa", approved=True)
    queue.cancel_approval(3, "qa")
    assert queue.get_approval_status(3, "qa")["status"] == "approved"


def test_approval_stores_repo(tmp_path):
    queue = ApprovalQueue(db_path=str(tmp_path / "a.db"))
    queue.request_approval(3, "qa", "o/other")
    assert queue.get_approval_status(3)["repo"] == "o/other"
    assert queue.get_pending_approvals()[0]["repo"] == "o/other"


def test_old_db_without_repo_column_is_migrated(tmp_path):
    import sqlite3
    db = str(tmp_path / "old.db")
    conn = sqlite3.connect(db)
    conn.execute("""CREATE TABLE approval_queue (
        id INTEGER PRIMARY KEY AUTOINCREMENT, issue_number INTEGER NOT NULL,
        stage TEXT NOT NULL DEFAULT 'deploy', status TEXT NOT NULL DEFAULT 'pending',
        requested_at TEXT NOT NULL, responded_at TEXT, response_comment TEXT,
        retry_count INTEGER DEFAULT 0, UNIQUE(issue_number, stage))""")
    conn.commit(); conn.close()

    queue = ApprovalQueue(db_path=db)
    queue.request_approval(4, "qa", "o/r")
    assert queue.get_approval_status(4)["repo"] == "o/r"


def test_same_number_in_two_repos_is_kept_separately(tmp_path):
    """저장소가 다르면 같은 번호·단계라도 승인 요청을 따로 두고 따로 응답한다"""
    queue = ApprovalQueue(db_path=str(tmp_path / "q.db"))
    queue.request_approval(1, "qa", "o/a")
    queue.request_approval(1, "qa", "o/b")
    queue.respond_to_approval(1, "qa", approved=True, repo="o/b")
    assert queue.get_approval_status(1, "qa", "o/a")["status"] == "pending"
    assert queue.get_approval_status(1, "qa", "o/b")["status"] == "approved"
    assert len(queue.get_pending_approvals()) == 1


def test_old_table_is_migrated_keeping_rows(tmp_path):
    """저장소 구분이 없던 예전 표는 기록을 보존한 채 새 표로 옮긴다"""
    import sqlite3
    db = str(tmp_path / "old.db")
    with sqlite3.connect(db) as conn:
        conn.execute("""CREATE TABLE approval_queue (id INTEGER PRIMARY KEY AUTOINCREMENT, issue_number INTEGER NOT NULL,
            stage TEXT NOT NULL DEFAULT 'deploy', status TEXT NOT NULL DEFAULT 'pending', requested_at TEXT NOT NULL,
            responded_at TEXT, response_comment TEXT, retry_count INTEGER DEFAULT 0, repo TEXT, UNIQUE(issue_number, stage))""")
        conn.execute("INSERT INTO approval_queue (issue_number, stage, requested_at, repo) VALUES (5, 'qa', 't', 'o/a')")
    queue = ApprovalQueue(db_path=db)
    assert queue.get_approval_status(5, "qa", "o/a")["status"] == "pending"
    queue.request_approval(5, "qa", "o/b")
    assert len(queue.get_pending_approvals()) == 2
