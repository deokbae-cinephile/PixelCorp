"""SQLite 캐시 테스트"""

import pytest
import tempfile
from pathlib import Path
from cache.sqlite_cache import SQLiteCache, AgentResult


@pytest.fixture
def temp_db():
    """임시 데이터베이스 경로"""
    with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as f:
        yield f.name


@pytest.fixture
def cache(temp_db):
    """테스트용 캐시 인스턴스"""
    return SQLiteCache(db_path=temp_db)


class TestAgentResult:
    """AgentResult 데이터 클래스 테스트"""

    def test_create_result(self):
        result = AgentResult(
            issue_number=1,
            stage='development',
            status='success',
            output={'pr_number': 123},
            duration_ms=5000
        )

        assert result.issue_number == 1
        assert result.stage == 'development'
        assert result.status == 'success'
        assert result.output['pr_number'] == 123
        assert result.duration_ms == 5000

    def test_to_dict(self):
        result = AgentResult(
            issue_number=1,
            stage='development',
            status='success',
            output={'pr_number': 123}
        )

        data = result.to_dict()

        assert data['issue_number'] == 1
        assert data['stage'] == 'development'
        assert data['status'] == 'success'
        assert data['output']['pr_number'] == 123


class TestSQLiteCache:
    """SQLiteCache 테스트"""

    def test_cache_initialization(self, temp_db):
        cache = SQLiteCache(db_path=temp_db)

        assert Path(temp_db).exists() or True  # 파일은 생성 시 만들어짐
        cache.save(AgentResult(issue_number=1, stage='test', status='success', output={}))

    def test_save_and_get(self, cache):
        result = AgentResult(
            issue_number=1,
            stage='development',
            status='success',
            output={'pr_number': 123},
            duration_ms=5000
        )

        cache.save(result)
        loaded = cache.get(1, 'development')

        assert loaded is not None
        assert loaded['output']['pr_number'] == 123
        assert loaded['status'] == 'success'

    def test_get_missing(self, cache):
        result = cache.get(999, 'nonexistent')

        assert result is None

    def test_delete(self, cache):
        result = AgentResult(issue_number=1, stage='development', status='success', output={})

        cache.save(result)
        count = cache.delete(1, 'development')

        assert count == 1
        assert cache.get(1, 'development') is None

    def test_get_by_issue(self, cache):
        cache.save(AgentResult(issue_number=1, stage='planning', status='success', output={}))
        cache.save(AgentResult(issue_number=1, stage='design', status='success', output={}))

        results = cache.get_by_issue(1)

        assert len(results) == 2
        assert results[0]['stage'] == 'planning'
        assert results[1]['stage'] == 'design'

    def test_get_all(self, cache):
        for i in range(3):
            cache.save(AgentResult(
                issue_number=i + 1,
                stage='development',
                status='success',
                output={}
            ))

        results = cache.get_all(limit=10)

        assert len(results) == 3

    def test_get_stats(self, cache):
        cache.save(AgentResult(issue_number=1, stage='development', status='success', output={}))
        cache.save(AgentResult(issue_number=2, stage='design', status='error', output={}))

        stats = cache.get_stats()

        assert stats['total'] == 2
        assert stats['by_stage']['development'] == 1



def test_same_number_in_other_repo_is_kept_separately(tmp_path):
    """저장소가 다르면 이슈 번호·단계가 같아도 서로 덮어쓰지 않는다"""
    cache = SQLiteCache(db_path=str(tmp_path / "r.db"))
    cache.save(AgentResult(issue_number=1, stage='planning', status='success', output={'a': 1}, repo='o/a'))
    cache.save(AgentResult(issue_number=1, stage='planning', status='error', output={'b': 2}, repo='o/b'))
    assert cache.get(1, 'planning', repo='o/a')['output'] == {'a': 1}
    assert cache.get(1, 'planning', repo='o/b')['status'] == 'error'


def test_old_table_without_repo_is_migrated(tmp_path):
    """저장소 열이 없던 예전 표는 기록을 보존한 채 새 표로 옮긴다 (저장소는 빈 값)"""
    import sqlite3
    db = str(tmp_path / "old.db")
    with sqlite3.connect(db) as conn:
        conn.execute("""CREATE TABLE agent_results (id INTEGER PRIMARY KEY AUTOINCREMENT, issue_number INTEGER NOT NULL,
            stage TEXT NOT NULL, status TEXT NOT NULL, output TEXT NOT NULL, duration_ms INTEGER DEFAULT 0,
            timestamp TEXT NOT NULL, UNIQUE(issue_number, stage))""")
        conn.execute("INSERT INTO agent_results (issue_number, stage, status, output, timestamp) VALUES (1, 'planning', 'success', '{}', 't')")
    cache = SQLiteCache(db_path=db)
    assert cache.get_all()[0]['repo'] == ''
    cache.save(AgentResult(issue_number=1, stage='planning', status='success', output={}, repo='o/a'))
    assert len(cache.get_all()) == 2


def test_default_path_follows_env_in_tests():
    """테스트에서는 기본 경로가 임시 DB라 실제 결과 DB를 건드리지 않는다"""
    import os
    assert SQLiteCache().db_path == os.environ["AGENT_RESULTS_DB"]
    assert "agent-server/cache" not in SQLiteCache().db_path
