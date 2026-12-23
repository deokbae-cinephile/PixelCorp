"""
PixelCorp LLM Client
OpenAI 호환 API 클라이언트 (LM Studio / Ollama)
지수 백오프 재시도 로직 포함
"""

import os
import re
import asyncio
import subprocess
import shutil
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from openai import AsyncOpenAI, APIError, APITimeoutError, RateLimitError
from typing import List, Dict, Optional, Tuple
from logger import get_logger

# print 대신 구조화 로거로 남겨 logs/backend.log에서 찾을 수 있게 한다
logger = get_logger("llm")


def _is_load_failure(error: Exception) -> bool:
    """LM Studio가 모델을 올리다 실패한 오류인지 (다른 모델로 바꾸는 도중 겹치면 생긴다: 잠시 뒤 다시 하면 된다)"""
    text = str(error)
    return "Failed to load model" in text or "Engine protocol startup was aborted" in text


# 한국어·영어가 아닌 글자(키릴, 한자, 일본 가나, 아랍, 태국 문자). 모델이 한국어 글에 섞어 쓰는 일이 있어 응답에서 지운다
_FOREIGN = re.compile(r"[\u0400-\u04FF\u3040-\u30FF\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF\uFF66-\uFF9F\u0600-\u06FF\u0E00-\u0E7F]+")


def strip_foreign(text: str) -> str:
    """응답에서 다른 나라 글자를 지운다 (예: "금す" → "금", "인пут" → "인")"""
    return _FOREIGN.sub("", text)


def with_today(messages: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """system 지시문 끝에 오늘 날짜(한국 시간)를 붙인다. 모델은 오늘을 몰라 문서 날짜를 지어내기 때문이다"""
    today = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d")
    note = f"\n\n오늘 날짜는 {today}(한국 시간)입니다. 문서의 기준 일자·작성일·일정은 이 날짜를 기준으로 씁니다."
    if messages and messages[0].get("role") == "system":
        return [{**messages[0], "content": messages[0]["content"] + note}, *messages[1:]]
    return [{"role": "system", "content": note.strip()}, *messages]


# 모델을 쓰는 모든 일(LLM 호출, OpenCode 실행)이 함께 쓰는 잠금. LM Studio는 병렬 1로 올라와 있어
# 동시에 보내도 차례로 처리될 뿐이고, 개발과 PR 수정이 겹치면 서로 느려진다 (OpenCode 실행기는 스레드에서 잡는다)
MODEL_LOCK = threading.Lock()


def free_other_models(model: str) -> None:
    """다른 모델이 올라와 있으면 내린다. 쓰는 모델은 하나(DEVELOPMENT_MODEL)지만 대표가 직접 다른 모델을 올려 둔 채면
    메모리가 모자라 적재가 중단될 수 있다(CineHouse #9). lms가 없거나 실패하면 그냥 넘어간다"""
    if os.getenv("LLM_FREE_OTHER_MODELS", "1") == "0":
        return
    try:
        out = subprocess.run([_lms(), "ps", "--json"], capture_output=True, text=True, timeout=30).stdout
        loaded = [m.get("identifier") or m.get("modelKey") or "" for m in json.loads(out or "[]")]
        if any(name != model for name in loaded):
            subprocess.run([_lms(), "unload", "--all"], capture_output=True, timeout=120)
            logger.info(f"다른 모델을 내렸습니다({', '.join(loaded)}) → {model}")
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        logger.warning(f"모델 정리를 하지 못했습니다(그대로 진행): {e}")


# 마지막으로 모델을 다시 올린 때(time.monotonic). None이면 서버가 켜진 뒤 아직 안 올려 언제 올렸는지 모른다
_last_reload: Optional[float] = None
# 마지막으로 정한 문맥 길이로 올린 모델 (설정 창에서 모델을 바꿨는지 안다)
_last_model: Optional[str] = None


def reload_if_stale(model: str) -> bool:
    """LM Studio를 내리지 않고 오래 쓰면 점점 느려져(47토큰/초 → 다시 올리면 61토큰/초, 2026-12-23 실측)
    마지막으로 올린 뒤 MODEL_RELOAD_HOURS(기본 3)시간이 지났거나 모델이 바뀌었으면(그냥 두면 LM Studio가 자기 기본 문맥 길이로 올린다) 내렸다 같은 문맥 길이(MODEL_CONTEXT_LENGTH)로 다시 올린다.
    MODEL_LOCK을 잡은 쪽에서 부른다. 0이면 끈다. 실패해도 경고만 남기고 넘어간다. 다시 올렸으면 True"""
    global _last_reload, _last_model
    try:
        hours = float(os.getenv("MODEL_RELOAD_HOURS", "3"))
    except ValueError:
        hours = 3.0
    if hours <= 0:
        return False
    now = time.monotonic()
    if (_last_reload is not None and model == _last_model and now - _last_reload < hours * 3600):
        return False
    # 실패해도 시각을 남긴다: 실행마다 다시 시도해 시간을 쓰지 않게 (내려간 모델은 다음 요청이 자동으로 올린다)
    _last_reload, _last_model = now, model
    context = os.getenv("MODEL_CONTEXT_LENGTH", "131072")
    try:
        # 올라온 모델이 없어 내리기가 실패해도 올리기는 한다
        subprocess.run([_lms(), "unload", "--all"], capture_output=True, timeout=120)
        subprocess.run([_lms(), "load", model, "--context-length", context, "-y"], capture_output=True, timeout=600, check=True)
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning(f"모델을 다시 올리지 못했습니다(그대로 진행): {e}")
        return False
    logger.info(f"모델을 다시 올렸습니다({model}, 문맥 {context}, {hours:g}시간마다)")
    return True


def prepare_model(model: str) -> None:
    """모델을 쓰기 전 준비: 오래됐거나 바뀐 모델은 다시 올리고, 다른 모델은 내린다 (MODEL_LOCK을 잡은 쪽에서 부른다)"""
    reload_if_stale(model)
    free_other_models(model)


# LLM_REQUIRED_PRESET을 정하면 모델이 그 추론 preset을 LM Studio의 기본 preset으로 쓰는지 확인한다 (생각 길이 상한 등을 고정하려는 경우).
# preset은 추론 설정이라 lms load로 고를 수 없어, 쓰기 전에 지정돼 있는지 확인만 한다.
# 기본은 빈 값(확인하지 않음): 모델 이름만 바꾸면 바로 쓸 수 있게 한다 (v3.1.0. 그 전에는 기본이 "Qwen4 35B A3B"였다)
def _installed_required_preset() -> str:
    """LLM_REQUIRED_PRESET이 LM Studio에 있을 때만 그 이름 (없는 preset을 실으면 LM Studio가 요청을 거절한다)"""
    import settings
    preset = required_preset()
    return preset if preset and preset in settings.presets() else ""


def required_preset() -> str:
    """확인할 preset 이름 (매번 읽어 테스트·운영 중에도 바꿀 수 있게). 빈 값이면 확인하지 않는다"""
    return os.getenv("LLM_REQUIRED_PRESET", "").strip()

LMSTUDIO_HOME = Path(os.getenv("LMSTUDIO_HOME", "~/.lmstudio")).expanduser()
_PRESET_CACHE_SECONDS = 60
_preset_cache: Dict[str, Tuple[float, str]] = {}


def _lms() -> str:
    return shutil.which("lms") or os.path.expanduser("~/.lmstudio/bin/lms")


def _default_preset_of(model: str) -> Optional[str]:
    """LM Studio에서 이 모델에 지정된 기본 preset 값(없으면 빈 문자열). 모델을 찾지 못하면 None"""
    out = subprocess.run([_lms(), "ls", "--json"], capture_output=True, text=True, timeout=30).stdout
    path = next((m.get("path") for m in json.loads(out or "[]") if model in (m.get("modelKey"), m.get("path"))), None)
    if not path:
        return None
    config = LMSTUDIO_HOME / ".internal" / "user-concrete-model-default-config" / f"{path}.json"
    if not config.is_file():
        return ""
    return str(json.loads(config.read_text(encoding="utf-8")).get("preset") or "")


def _preset_names() -> Dict[str, str]:
    """preset 식별자 → 이름 (예: @local:qwen4-35-b-a3-b → Qwen4 35B A3B)"""
    names = {}
    for f in (LMSTUDIO_HOME / "config-presets").glob("*.preset.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            names[d.get("identifier", "")] = d.get("name", "")
        except (OSError, ValueError):
            continue
    return names


def preset_problem(model: str) -> str:
    """모델의 기본 preset이 정해진 것(required_preset)인지 확인한다. 문제가 있으면 사유, 괜찮으면 빈 문자열 (1분 동안 결과를 기억)"""
    required = required_preset()
    if not required:
        return ""
    cached = _preset_cache.get(model)
    if cached and time.time() - cached[0] < _PRESET_CACHE_SECONDS:
        return cached[1]
    try:
        current = _default_preset_of(model)
        if current is None:
            problem = f"LM Studio에서 모델 `{model}`을 찾지 못했어요."
        elif current in (required, *(k for k, v in _preset_names().items() if v == required)):
            problem = ""
        else:
            # 지정이 안 됐거나 다른 preset이면 멈춘다 (온도·생각 길이 상한이 달라 결과·시간이 달라진다)
            problem = (f"LM Studio에서 모델 `{model}`의 기본 preset이 `{required}`이 아니에요"
                       f"(지금: `{_preset_names().get(current, current) or '없음'}`). My Models에서 기본 preset을 지정한 뒤 상세보기의 **다시 진행** 버튼을 눌러 주세요.")
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        problem = f"LM Studio 설정을 읽지 못해 preset을 확인할 수 없어요: {e}"
    _preset_cache[model] = (time.time(), problem)
    return problem


def ensure_preset(model: str) -> None:
    """preset이 맞지 않으면 대표에게 알리고 예외로 멈춘다 (호출한 단계가 실패 코멘트를 남긴다)"""
    problem = preset_problem(model)
    if problem:
        import mac_notify
        mac_notify.notify("모델 preset 확인 필요", problem, key="preset")
        raise RuntimeError(problem)


async def hold_model_lock() -> None:
    """MODEL_LOCK을 이벤트 루프를 막지 않고 잡는다 (기다리는 중 취소돼도 잠금이 새지 않게 직접 시도한다)"""
    while not MODEL_LOCK.acquire(blocking=False):
        await asyncio.sleep(1)


class LLMClient:
    """LLM API 클라이언트 (재시도 로직 포함)"""

    # 모든 LLM 호출을 한 번에 하나씩 보낸다. LM Studio는 병렬 1이라 겹쳐 보내도 빨라지지 않고,
    # 대기열 작업과 PR 수정이 겹치면 응답이 섞여 늦어진다.
    # 잠금은 이벤트 루프마다 따로 만든다 (테스트처럼 루프가 바뀌어도 안전하게)
    _lock: Optional[Tuple[asyncio.AbstractEventLoop, asyncio.Lock]] = None

    @classmethod
    def _call_lock(cls) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if cls._lock is None or cls._lock[0] is not loop:
            cls._lock = (loop, asyncio.Lock())
        return cls._lock[1]
    
    def __init__(self, max_retries: int = 3, base_delay: float = 1.0):
        self.base_url = os.getenv(
            "LLM_BASE_URL",
            "http://localhost:1234/v1"  # LM Studio 기본값
        )
        self.api_key = os.getenv("LLM_API_KEY", "lm-studio")  # 로컬이므로 더미
        self.client = AsyncOpenAI(base_url=self.base_url, api_key=self.api_key)
        self.max_retries = max_retries
        # 32768토큰을 초당 약 58토큰으로 만들면 9분 반쯤 걸리므로 대기 한도를 그보다 넉넉히 둔다
        self.timeout = float(os.getenv("LLM_TIMEOUT_SECONDS", "1200"))
        # 생각하기를 끌 수 없는 개발 모델은 생각에만 16384토큰을 다 써 본문이 비는 일이 있어 기본을 32768로 둔다 (생각 토큰 포함)
        self.max_tokens = int(os.getenv("LLM_MAX_TOKENS", "32768"))
        self.temperature = float(os.getenv("LLM_TEMPERATURE", "0.7"))
        self.base_delay = base_delay
        # 모델 적재 실패 뒤 기다리는 시간(초): 앞 모델이 내려가고 새 모델이 올라갈 여유
        self.load_retry_delay = float(os.getenv("LLM_LOAD_RETRY_SECONDS", "10"))
        # 본문 없이 생각만 이 시간(초)을 넘기면 끊는다. 생각하기를 끌 수 없는 모델이 한도(32768토큰, 약 8분 반)까지
        # 생각만 하다 빈손으로 끝나는 일이 잦아, 일찍 끊고 호출한 쪽이 "짧게 생각하라"며 다시 묻게 한다. 0이면 끄기
        self.think_limit = float(os.getenv("LLM_THINK_LIMIT_SECONDS", "150"))
        # 마지막 응답이 생각만 하다 끊겨 빈 것인지 (호출한 쪽이 그냥 빈 응답과 구분해 다시 묻게)
        self.think_cut = False
    
    async def chat(self, messages: List[Dict[str, str]], model: str = None, preset: Optional[str] = None) -> str:
        """채팅 완료 (지수 백오프 재시도). preset: 역할 설정의 preset (요청 본문에 싣는다).
        None이면 LLM_REQUIRED_PRESET(LM Studio에 있을 때만), 빈 문자열이면 일부러 뺀 것이라 싣지도 확인하지도 않는다"""
        # 역할 preset 없이 환경변수 preset을 쓸 때만 LM Studio 기본 preset 확인을 한다 (요청 본문의 역할 preset이 우선, v4.0.0)
        from_env = preset is None
        if from_env:
            preset = _installed_required_preset()
        if model is None:
            # 에이전트와 같은 순서로 정한다 (DEVELOPMENT_MODEL 한 줄만 적어도 되게)
            from agents.base import BaseAgent
            model = BaseAgent.resolve_model()
        # 정해진 preset으로만 쓴다 (아니면 예외로 멈추고 호출한 단계가 이슈에 사유를 남긴다). 확인을 끈 경우는 건너뛴다
        # 역할 설정의 preset을 요청마다 실으면 LM Studio 기본 preset 확인은 하지 않는다 (요청 본문이 우선, v4.0.0)
        if from_env and preset:
            await asyncio.to_thread(ensure_preset, model)

        last_error = None
        self.think_cut = False

        for attempt in range(self.max_retries):
            try:
                # 비동기 클라이언트로 호출해 응답 대기 중에도 이벤트 루프(WebSocket·API)가 멈추지 않게 한다
                async with self._call_lock():
                    await hold_model_lock()
                    try:
                        # 실행기와 같은 잠금을 잡은 채라 작업 중인 모델을 내리지 않는다
                        await asyncio.to_thread(prepare_model, model)
                        content = await self._stream(model, messages, preset)
                    finally:
                        MODEL_LOCK.release()
                return strip_foreign(content) if content else content
                
            except RateLimitError as e:
                # Rate limit 오류: 지수 백오프로 재시도
                last_error = e
                delay = self.base_delay * (2 ** attempt)
                logger.warning(f"Rate limit 초과. {delay}초 후 재시도 ({attempt + 1}/{self.max_retries})...")
                await asyncio.sleep(delay)
                
            except APITimeoutError as e:
                # 타임아웃 오류: 재시도
                last_error = e
                delay = self.base_delay * (2 ** attempt)
                logger.warning(f"타임아웃 발생. {delay}초 후 재시도 ({attempt + 1}/{self.max_retries})...")
                await asyncio.sleep(delay)
                
            except APIError as e:
                # 모델 적재 실패는 모델 전환이 겹친 일시 오류라 잠시 뒤 다시 한다 (다른 API 오류는 즉시 실패)
                if not _is_load_failure(e):
                    raise Exception(f"LLM API 오류: {e}")
                last_error = e
                delay = self.load_retry_delay * (attempt + 1)
                logger.warning(f"모델 적재 실패. {delay}초 후 재시도 ({attempt + 1}/{self.max_retries}): {e}")
                await asyncio.sleep(delay)
        
        # 모든 재시도 실패
        raise Exception(f"LLM API 호출 실패 ({self.max_retries}회 시도): {last_error}")
    
    async def _stream(self, model: str, messages: List[Dict[str, str]], preset: str = "") -> str:
        """응답을 조각으로 받아 본문을 모은다. 본문 없이 생각만 think_limit초를 넘기면 끊고 빈 문자열을 돌려준다"""
        # LM Studio는 모델 기본 preset을 API 요청에 적용하지 않고 요청 본문의 preset만 따른다(2026-12-17 실측).
        # preset을 실으면 샘플링 값도 preset을 따르도록 temperature는 보내지 않는다
        sampling = {"extra_body": {"preset": preset}} if preset else {"temperature": self.temperature}
        stream = await self.client.chat.completions.create(
            model=model,
            messages=with_today(messages),
            max_tokens=self.max_tokens,
            stream=True,
            # 로컬 모델은 JIT 로드(수십 초)와 긴 답변(수 분)이 있어 넉넉히 둔다. 환경변수로 조절
            timeout=self.timeout,
            **sampling,
        )
        parts: List[str] = []
        finish = None
        started = time.monotonic()
        try:
            async for chunk in stream:
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                if choice.delta and choice.delta.content:
                    parts.append(choice.delta.content)
                if choice.finish_reason:
                    finish = choice.finish_reason
                if self.think_limit and not parts and time.monotonic() - started > self.think_limit:
                    # 연결을 끊으면 LM Studio도 생성을 멈춘다
                    logger.warning(f"본문 없이 생각만 {int(self.think_limit)}초를 넘겨 끊었습니다 (모델: {model})")
                    self.think_cut = True
                    return ""
        finally:
            await stream.close()
        content = "".join(parts)
        # 생각만 하다 한도에 걸려 본문이 비면 원인을 로그에 남긴다 (호출한 쪽은 빈 응답으로 실패를 알린다)
        if not content.strip() and finish == "length":
            logger.warning(f"출력 한도({self.max_tokens}토큰)에 걸려 본문 없이 끝났습니다 (모델: {model})")
        return content
