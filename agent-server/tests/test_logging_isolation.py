"""테스트 로그가 실제 서버 로그 파일에 섞이지 않는지"""
import os

from logger import get_logger


def test_test_logs_do_not_go_to_the_server_log():
    real = os.path.abspath("logs/agent_server.log")
    assert os.path.abspath(get_logger("t").log_file) != real
