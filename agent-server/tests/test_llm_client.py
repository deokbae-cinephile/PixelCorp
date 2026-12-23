"""LLM 클라이언트 설정 테스트"""
import pytest
from unittest.mock import AsyncMock, Mock

from llm.client import LLMClient


def _client_with_response(monkeypatch, timeout_env=None):
    if timeout_env is None:
        monkeypatch.delenv("LLM_TIMEOUT_SECONDS", raising=False)
    else:
        monkeypatch.setenv("LLM_TIMEOUT_SECONDS", timeout_env)
    llm = LLMClient()
    create = AsyncMock(return_value=FakeStream(["o", "k"]))
    llm.client = Mock(chat=Mock(completions=Mock(create=create)))
    return llm, create


class FakeStream:
    """stream=True 응답 흉내: 본문 조각들(None이면 생각만 하는 조각)을 차례로 내보낸다"""

    def __init__(self, parts, finish="stop"):
        self.parts, self.finish, self.closed = parts, finish, False

        self.index = 0

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.index >= len(self.parts):
            raise StopAsyncIteration
        part, self.index = self.parts[self.index], self.index + 1
        last = self.index == len(self.parts)
        return Mock(choices=[Mock(delta=Mock(content=part), finish_reason=self.finish if last else None)])

    async def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_default_timeout_allows_slow_local_models(monkeypatch):
    llm, create = _client_with_response(monkeypatch)
    assert await llm.chat([{"role": "user", "content": "hi"}], model="m") == "ok"
    assert create.call_args.kwargs["timeout"] == 1200.0


@pytest.mark.asyncio
async def test_timeout_is_configurable(monkeypatch):
    llm, create = _client_with_response(monkeypatch, "1200")
    await llm.chat([{"role": "user", "content": "hi"}], model="m")
    assert create.call_args.kwargs["timeout"] == 1200.0


@pytest.mark.asyncio
async def test_chat_sends_configured_max_tokens(monkeypatch):
    """답변이 잘리지 않도록 최대 토큰은 환경변수로 정하고 기본은 32768이다"""
    monkeypatch.delenv("LLM_MAX_TOKENS", raising=False)
    assert LLMClient().max_tokens == 32768
    monkeypatch.setenv("LLM_MAX_TOKENS", "2000")
    assert LLMClient().max_tokens == 2000


def _api_error(message):
    from openai import APIError
    return APIError(message, request=Mock(), body=None)


@pytest.mark.asyncio
async def test_model_load_failure_is_retried(monkeypatch):
    """모델 전환이 겹쳐 적재가 중단되면 잠시 뒤 다시 해서 성공한다 (CineHouse #11 대기 검토 실패)"""
    llm, create = _client_with_response(monkeypatch)
    llm.load_retry_delay = 0
    ok = FakeStream(["ok"])
    create.side_effect = [_api_error('Failed to load model "g". Error: Engine protocol startup was aborted.'), ok]
    assert await llm.chat([{"role": "user", "content": "hi"}], model="g") == "ok"
    assert create.await_count == 2


@pytest.mark.asyncio
async def test_other_api_errors_fail_immediately(monkeypatch):
    llm, create = _client_with_response(monkeypatch)
    create.side_effect = [_api_error("invalid messages")]
    with pytest.raises(Exception, match="LLM API 오류"):
        await llm.chat([{"role": "user", "content": "hi"}], model="g")
    assert create.await_count == 1


@pytest.mark.asyncio
async def test_calls_run_one_at_a_time(monkeypatch):
    """다른 모델을 부르는 두 작업이 동시에 와도 LM Studio에는 하나씩 보낸다"""
    import asyncio
    running, peak = 0, 0

    async def slow(**kwargs):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        return FakeStream([kwargs["model"]])

    a, _ = _client_with_response(monkeypatch)
    b, _ = _client_with_response(monkeypatch)
    for llm in (a, b):
        llm.client = Mock(chat=Mock(completions=Mock(create=slow)))
    results = await asyncio.gather(a.chat([{"role": "user", "content": "1"}], model="qwen"),
                                   b.chat([{"role": "user", "content": "2"}], model="gemma"))
    assert results == ["qwen", "gemma"] and peak == 1


def test_today_is_added_to_system_prompt():
    """모델이 문서 날짜를 지어내지 않게 system 지시문 끝에 오늘 날짜(한국 시간)를 붙인다"""
    from datetime import datetime, timedelta, timezone
    from llm.client import with_today
    today = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d")
    out = with_today([{"role": "system", "content": "역할"}, {"role": "user", "content": "질문"}])
    assert out[0]["content"].startswith("역할") and today in out[0]["content"]
    assert out[1] == {"role": "user", "content": "질문"}
    assert today in with_today([{"role": "user", "content": "질문"}])[0]["content"]


@pytest.mark.asyncio
async def test_chat_strips_foreign_letters_from_response(monkeypatch):
    """모델이 한국어 글에 섞은 일본 가나·키릴·한자는 응답에서 지운다 (한국어·영어·기호는 그대로)"""
    llm, _ = _client_with_response(monkeypatch)
    llm.client.chat.completions.create.return_value = FakeStream(["Hard-coded 금\u3059 · 인пут · ", "\u4e2d\u6587 OK `vars.color` 🎨"])
    assert await llm.chat([{"role": "user", "content": "hi"}], model="m") == "Hard-coded 금 · 인 ·  OK `vars.color` 🎨"



@pytest.mark.asyncio
async def test_endless_thinking_is_cut_after_limit(monkeypatch):
    """본문 없이 생각만 제한 시간을 넘기면 끊고 빈 응답을 돌려준다 (호출한 쪽이 짧게 생각하라며 다시 묻는다)"""
    monkeypatch.setenv("LLM_THINK_LIMIT_SECONDS", "100")
    llm, create = _client_with_response(monkeypatch)
    clock = iter([0, 50, 120, 200, 300])
    monkeypatch.setattr("llm.client.time.monotonic", lambda: next(clock))
    stream = FakeStream([None, None, None, "늦은 본문"])
    create.return_value = stream
    assert await llm.chat([{"role": "user", "content": "hi"}], model="m") == ""
    assert stream.closed and create.call_args.kwargs["stream"] is True


@pytest.mark.asyncio
async def test_content_before_limit_is_returned_whole(monkeypatch):
    monkeypatch.setenv("LLM_THINK_LIMIT_SECONDS", "100")
    llm, create = _client_with_response(monkeypatch)
    create.return_value = FakeStream([None, "===FILE: a===", "\nx\n===END_FILE==="])
    assert await llm.chat([{"role": "user", "content": "hi"}], model="m") == "===FILE: a===\nx\n===END_FILE==="


def test_free_other_models_unloads_only_when_another_model_is_loaded(monkeypatch):
    import json, subprocess
    from llm import client
    monkeypatch.setenv("LLM_FREE_OTHER_MODELS", "1")
    calls = []

    def fake(cmd, **kw):
        calls.append(cmd[1:])
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps([{"identifier": loaded}]))
    monkeypatch.setattr(client.subprocess, "run", fake)
    loaded = "gemma"
    client.free_other_models("qwen")
    assert ["unload", "--all"] in calls
    calls.clear()
    loaded = "qwen"
    client.free_other_models("qwen")
    assert ["unload", "--all"] not in calls


def _fake_lmstudio(tmp_path, monkeypatch, preset_value):
    """가짜 LM Studio 설정 폴더: preset 하나와, 모델 기본 설정에 preset_value를 지정"""
    import json
    import subprocess
    import llm.client as c
    monkeypatch.setenv("LLM_REQUIRED_PRESET", "Qwen4 35B A3B")
    monkeypatch.setattr(c, "LMSTUDIO_HOME", tmp_path)
    (tmp_path / "config-presets").mkdir(exist_ok=True)
    (tmp_path / "config-presets" / "q.preset.json").write_text(json.dumps({"identifier": "@local:q", "name": "Qwen4 35B A3B"}))
    cfg = tmp_path / ".internal" / "user-concrete-model-default-config" / "pub"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "Qwen.json").write_text(json.dumps({"preset": preset_value}))
    listing = json.dumps([{"modelKey": "qwen", "path": "pub/Qwen"}])
    monkeypatch.setattr(c.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=listing))
    c._preset_cache.clear()
    return c


@pytest.mark.parametrize("preset_value, ok", [("", False), ("@local:other", False), ("@local:q", True), ("Qwen4 35B A3B", True)])
def test_model_must_use_required_preset(tmp_path, monkeypatch, preset_value, ok):
    """모델 기본 preset이 Qwen4 35B A3B(식별자나 이름)일 때만 쓴다 (v2.0.0 대표 결정)"""
    c = _fake_lmstudio(tmp_path, monkeypatch, preset_value)
    assert (c.preset_problem("qwen") == "") is ok
    if not ok:
        with pytest.raises(RuntimeError, match="preset"):
            c.ensure_preset("qwen")


def test_preset_check_reports_unknown_model_and_can_be_turned_off(tmp_path, monkeypatch):
    c = _fake_lmstudio(tmp_path, monkeypatch, "@local:q")
    assert "찾지 못했어요" in c.preset_problem("other-model")
    monkeypatch.setenv("LLM_REQUIRED_PRESET", "")
    c._preset_cache.clear()
    assert c.preset_problem("other-model") == ""


@pytest.mark.asyncio
async def test_chat_sends_required_preset_in_request(monkeypatch, tmp_path):
    """LM Studio는 모델 기본 preset을 API 요청에 적용하지 않아(2026-12-17 실측) 요청마다 preset을 싣는다.
    샘플링 값은 preset을 따르도록 temperature를 따로 보내지 않는다"""
    import json
    from llm import client as client_module
    (tmp_path / "q.preset.json").write_text(json.dumps({"name": "Qwen4 35B A3B"}), encoding="utf-8")
    monkeypatch.setenv("LMSTUDIO_PRESETS_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_REQUIRED_PRESET", "Qwen4 35B A3B")
    monkeypatch.setattr(client_module, "ensure_preset", lambda model: None)
    llm, create = _client_with_response(monkeypatch)
    await llm.chat([{"role": "user", "content": "hi"}], model="m")
    kwargs = create.call_args.kwargs
    assert kwargs["extra_body"] == {"preset": "Qwen4 35B A3B"}
    assert "temperature" not in kwargs


@pytest.mark.asyncio
async def test_chat_without_preset_keeps_temperature(monkeypatch):
    llm, create = _client_with_response(monkeypatch)
    await llm.chat([{"role": "user", "content": "hi"}], model="m")
    assert "extra_body" not in create.call_args.kwargs
    assert "temperature" in create.call_args.kwargs


def test_preset_확인은_기본으로_꺼져_있다(monkeypatch):
    """모델 이름만 바꾸면 바로 쓸 수 있게, 정하지 않으면 preset을 확인하지도 요청에 싣지도 않는다 (v3.1.0)"""
    import llm.client as c
    monkeypatch.delenv("LLM_REQUIRED_PRESET", raising=False)
    c._preset_cache.clear()
    assert c.required_preset() == ""
    assert c.preset_problem("아무-모델") == ""


def test_모델을_넘기지_않으면_DEVELOPMENT_MODEL을_쓴다(monkeypatch):
    from agents.base import BaseAgent
    monkeypatch.setenv("DEFAULT_MODEL", "old-default")
    monkeypatch.setenv("DEVELOPMENT_MODEL", "my-model")
    monkeypatch.delenv("AGENT_MODEL", raising=False)
    assert BaseAgent.resolve_model() == "my-model"


@pytest.mark.asyncio
async def test_preset을_일부러_빼면_환경변수_preset도_싣지_않는다(monkeypatch):
    """에이전트가 LM Studio에 없는 preset을 빼고 보내면(preset="") 확인도 다시 넣기도 하지 않는다 (CodeRabbit 지적)"""
    from llm import client as client_module
    monkeypatch.setenv("LLM_REQUIRED_PRESET", "없는 preset")
    checked = []
    monkeypatch.setattr(client_module, "ensure_preset", lambda model: checked.append(model))
    llm, create = _client_with_response(monkeypatch)
    await llm.chat([{"role": "user", "content": "hi"}], model="m", preset="")
    assert "extra_body" not in create.call_args.kwargs and checked == []


@pytest.mark.asyncio
async def test_환경변수_preset이_LM_Studio에_없으면_싣지_않는다(monkeypatch):
    from llm import client as client_module
    monkeypatch.setenv("LLM_REQUIRED_PRESET", "없는 preset")
    monkeypatch.setattr(client_module, "ensure_preset", lambda model: None)
    llm, create = _client_with_response(monkeypatch)
    await llm.chat([{"role": "user", "content": "hi"}], model="m")
    assert "extra_body" not in create.call_args.kwargs


@pytest.mark.asyncio
async def test_생각만_하다_끊으면_표시를_남긴다(monkeypatch):
    """생각만 하다 끊긴 빈 응답과 그냥 빈 응답을 구분해 한 번 더 묻게 한다"""
    monkeypatch.setenv("LLM_THINK_LIMIT_SECONDS", "100")
    llm, create = _client_with_response(monkeypatch)
    clock = iter([0, 50, 120, 200, 300])
    monkeypatch.setattr("llm.client.time.monotonic", lambda: next(clock))
    create.return_value = FakeStream([None, None, None, "늦은 본문"])
    assert await llm.chat([{"role": "user", "content": "hi"}], model="m") == "" and llm.think_cut is True
    monkeypatch.setattr("llm.client.time.monotonic", lambda: 0)
    create.return_value = FakeStream(["ok"])
    assert await llm.chat([{"role": "user", "content": "hi"}], model="m") == "ok" and llm.think_cut is False


def _fake_lms(monkeypatch, fail=False):
    import subprocess
    from llm import client
    calls = []

    def fake(cmd, **kw):
        calls.append(cmd[1:])
        if fail:
            raise subprocess.CalledProcessError(1, cmd)
        return subprocess.CompletedProcess(cmd, 0)
    monkeypatch.setattr(client.subprocess, "run", fake)
    return client, calls


def test_정한_시간이_지나면_모델을_같은_문맥_길이로_다시_올린다(monkeypatch):
    """하루 종일 켜 두면 느려져(47토큰/초) 다시 올리면 빨라진다(61토큰/초, 2026-12-23 실측)"""
    client, calls = _fake_lms(monkeypatch)
    monkeypatch.setenv("MODEL_RELOAD_HOURS", "3")
    monkeypatch.setenv("MODEL_CONTEXT_LENGTH", "131072")
    now = [100000.0]
    monkeypatch.setattr(client.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(client, "_last_reload", None)
    # 서버가 켜진 뒤 처음이면 언제 올렸는지 몰라 다시 올린다
    assert client.reload_if_stale("qwen") is True
    assert calls == [["unload", "--all"], ["load", "qwen", "--context-length", "131072", "-y"]]
    calls.clear()
    now[0] += 2 * 3600
    assert client.reload_if_stale("qwen") is False and calls == []
    now[0] += 3600
    assert client.reload_if_stale("qwen") is True and len(calls) == 2


def test_다시_올리기는_0이면_끄고_실패해도_진행한다(monkeypatch):
    client, calls = _fake_lms(monkeypatch, fail=True)
    monkeypatch.setattr(client, "_last_reload", None)
    monkeypatch.setenv("MODEL_RELOAD_HOURS", "0")
    assert client.reload_if_stale("qwen") is False and calls == []
    monkeypatch.setenv("MODEL_RELOAD_HOURS", "3")
    # 실패해도 예외를 내지 않는다 (경고만 남기고 실행은 이어 간다)
    assert client.reload_if_stale("qwen") is False and calls == [["unload", "--all"]]
