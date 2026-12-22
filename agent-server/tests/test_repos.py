"""처음 이슈를 등록한 저장소 기억 기능 테스트"""
from unittest.mock import patch

from fastapi.testclient import TestClient

import repos
from main import app

KEY = {"X-API-Key": "test-api-key-for-unit-tests"}


def test_remember_and_load(tmp_path, monkeypatch):
    monkeypatch.setenv("KNOWN_REPOS_FILE", str(tmp_path / "r.json"))
    assert repos.load_known_repos() == []
    assert repos.remember_repo("o/new") is True
    assert repos.remember_repo("o/new") is False  # 중복은 추가하지 않음
    assert repos.remember_repo("o/other") is True
    assert repos.load_known_repos() == ["o/new", "o/other"]


def test_invalid_names_are_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("KNOWN_REPOS_FILE", str(tmp_path / "r.json"))
    for bad in ["", "noslash", "a/b/c", "../etc/passwd", "o/r; rm -rf", None, 5]:
        assert repos.remember_repo(bad) is False
    assert repos.load_known_repos() == []


def test_broken_file_is_treated_as_empty(tmp_path, monkeypatch):
    f = tmp_path / "r.json"
    f.write_text("{깨진 json")
    monkeypatch.setenv("KNOWN_REPOS_FILE", str(f))
    assert repos.load_known_repos() == []
    assert repos.remember_repo("o/r") is True  # 깨진 파일 위에도 다시 쓸 수 있다


def test_creating_an_issue_registers_repo_and_board_shows_it(tmp_path, monkeypatch):
    monkeypatch.setenv("KNOWN_REPOS_FILE", str(tmp_path / "r.json"))
    client = TestClient(app)
    seen = []

    def fake_get_issues(repo, state="open", labels=None, limit=None):
        seen.append(repo)
        return []

    with patch("main.orchestrator.github.create_issue", return_value={"number": 3, "title": "t", "body": ""}), \
         patch("common.start_agent"), patch("common.GITHUB_REPOS", ["o/env"]):
        assert client.post("/api/issues", json={"repo": "o/brand-new", "title": "t"}, headers=KEY).status_code == 200

    with patch("main.orchestrator.github.get_issues", side_effect=fake_get_issues), patch("common.GITHUB_REPOS", ["o/env"]):
        data = client.get("/api/issues", headers=KEY).json()

    assert data["repos"] == ["o/env", "o/brand-new"]  # .env의 저장소 + 기억된 저장소
    assert set(seen) == {"o/env", "o/brand-new"}


def test_failed_issue_creation_does_not_register_repo(tmp_path, monkeypatch):
    monkeypatch.setenv("KNOWN_REPOS_FILE", str(tmp_path / "r.json"))
    client = TestClient(app)
    with patch("main.orchestrator.github.create_issue", side_effect=Exception("권한 없음")):
        assert client.post("/api/issues", json={"repo": "o/denied", "title": "t"}, headers=KEY).status_code == 500
    assert repos.load_known_repos() == []
