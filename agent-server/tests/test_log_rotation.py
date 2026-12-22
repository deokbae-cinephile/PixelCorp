"""로그 파일이 너무 커지면 .1로 넘기고 새로 쓰는지"""
from logger import StructuredLogger


def test_log_rotates_when_too_large(tmp_path, monkeypatch):
    path = tmp_path / "agent_server.log"
    monkeypatch.setenv("LOG_FILE", str(path))
    monkeypatch.setenv("LOG_MAX_BYTES", "200")
    log = StructuredLogger("t")
    for i in range(10):
        log.info(f"메시지 {i}")
    assert (tmp_path / "agent_server.log.1").exists()
    assert path.stat().st_size < 200 + 200
