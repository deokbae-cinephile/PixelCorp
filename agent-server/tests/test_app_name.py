"""회사명·서비스명: .env의 APP_NAME이 있으면 그 값, 없으면 프로젝트 폴더 이름 (소스를 넘겨받은 사람이 폴더 이름만 바꿔도 바뀌게)"""
from pathlib import Path

import app_name


def test_APP_NAME이_없으면_프로젝트_폴더_이름을_쓴다(monkeypatch):
    monkeypatch.delenv("APP_NAME", raising=False)
    assert app_name.get() == Path(app_name.__file__).resolve().parents[1].name


def test_APP_NAME을_적으면_그_값이_먼저다(monkeypatch):
    monkeypatch.setenv("APP_NAME", "  AcmeAI ")
    assert app_name.get() == "AcmeAI"


def test_서버_이름과_맥_알림_제목에_앱_이름을_쓴다(monkeypatch):
    import sys
    from fastapi.testclient import TestClient
    import mac_notify
    from main import app
    monkeypatch.setenv("APP_NAME", "AcmeAI")
    assert TestClient(app).get("/").json()["service"] == "AcmeAI Agent Server"
    sent = []
    monkeypatch.setattr(mac_notify.subprocess, "Popen", lambda args, **k: sent.append(args[-1]))
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("MAC_NOTIFY", "1")
    mac_notify.notify("제목", "내용", key="app-name-test")
    assert sent and 'with title "AcmeAI"' in sent[0]


def test_대상_저장소에_남기는_문구에도_앱_이름을_쓴다(monkeypatch):
    import scaffold
    monkeypatch.setenv("APP_NAME", "AcmeAI")
    assert "AcmeAI가 만듦" in scaffold.coderabbit_yml()
    assert "AcmeAI가 만듦" in scaffold.dependabot_yml()
