"""
개발자 모델·preset 설정. 환경변수(DEVELOPMENT_MODEL → AGENT_MODEL → DEFAULT_MODEL, LLM_REQUIRED_PRESET)로 정하고, 없으면 기본값을 쓴다.
"""

import json
import os
from pathlib import Path
from typing import List

ROLES = ("developer",)
DEFAULT_MODEL = "qwen4-35b-a3b-mlx"
DEFAULT_PRESET = "Qwen4 35B A3B"


def env_model(role: str) -> str:
    """환경변수로 정한 모델"""
    return (os.getenv("DEVELOPMENT_MODEL") or os.getenv("AGENT_MODEL")
            or os.getenv("DEFAULT_MODEL") or DEFAULT_MODEL)


def model_for(role: str) -> str:
    return env_model(role)


def preset_for(role: str) -> str:
    """요청 본문에 실을 preset (LLM_REQUIRED_PRESET → 기본 preset)"""
    return os.getenv("LLM_REQUIRED_PRESET", "").strip() or DEFAULT_PRESET


def request_preset(role: str) -> str:
    """요청 본문에 실제로 실을 preset: 고른 preset이 이 맥의 LM Studio에 있을 때만, 없으면 빈 값(모델 기본 설정).
    LM Studio는 없는 preset을 받으면 요청을 거절한다(Cannot find preset) → 다른 맥에서는 모든 작업이 멈췄다"""
    preset = preset_for(role)
    return preset if preset in presets() else ""


def presets() -> List[str]:
    """LM Studio에 있는 preset 이름 (새로 만들면 바로 보이게 매번 폴더를 읽는다)"""
    # LMSTUDIO_PRESETS_DIR이 먼저, 없으면 LM Studio 설정 폴더(LMSTUDIO_HOME, 기본 ~/.lmstudio) 아래
    home = Path(os.getenv("LMSTUDIO_HOME", "~/.lmstudio")).expanduser()
    folder = Path(os.getenv("LMSTUDIO_PRESETS_DIR") or str(home / "config-presets"))
    names = []
    for path in sorted(folder.glob("*.preset.json")):
        try:
            name = json.loads(path.read_text(encoding="utf-8")).get("name")
        except (OSError, ValueError, AttributeError):
            name = None
        names.append(str(name or path.name[: -len(".preset.json")]))
    return sorted(set(names))
