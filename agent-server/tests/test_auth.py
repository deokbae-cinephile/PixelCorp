"""API 키 검증(auth.verify_api_key) 단위 테스트: 작은 앱에 붙여 상태 코드로 동작을 확인한다."""

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from auth import verify_api_key

SECRET = "correct-horse-battery-staple"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("PIXELCORP_API_KEY", SECRET)
    app = FastAPI()

    @app.get("/protected", dependencies=[Depends(verify_api_key)])
    def protected():
        return {"ok": True}

    return TestClient(app)


def test_올바른_키는_통과한다(client):
    assert client.get("/protected", headers={"X-API-Key": SECRET}).status_code == 200


def test_다른_키는_403이다(client):
    assert client.get("/protected", headers={"X-API-Key": "wrong"}).status_code == 403


def test_길이만_같은_틀린_키도_403이다(client):
    wrong = "x" * len(SECRET)
    assert client.get("/protected", headers={"X-API-Key": wrong}).status_code == 403


def test_한글_키가_와도_오류_없이_403이다(client):
    # 시간 일정 비교는 바이트로 하므로, 한글이 들어와도 500이 나면 안 된다
    # httpx는 문자열 헤더를 ASCII로만 받으므로 바이트로 보낸다
    headers = {"X-API-Key": "비밀키".encode("utf-8")}
    assert client.get("/protected", headers=headers).status_code == 403


def test_키가_없으면_403이다(client):
    assert client.get("/protected").status_code == 403


def test_서버에_키가_없으면_503이다(client, monkeypatch):
    monkeypatch.delenv("PIXELCORP_API_KEY")
    assert client.get("/protected", headers={"X-API-Key": SECRET}).status_code == 503
