"""
개발자 모델·preset 설정 (v2.0.0부터 에이전트는 개발자 하나). 대시보드 설정 창(GET/PUT /api/settings)에서 고른 값을 settings.json에 저장하고,
에이전트를 만들 때마다 읽는다(서버를 다시 켜지 않아도 다음 작업부터 바뀐다).
고른 값이 없으면 환경변수(DEVELOPMENT_MODEL → AGENT_MODEL → DEFAULT_MODEL, LLM_REQUIRED_PRESET)를 쓴다.
"""

import json
import os
import subprocess
from pathlib import Path
from typing import Dict, List

ROLES = ("developer",)
DEFAULT_MODEL = "qwen4-35b-a3b-mlx"
DEFAULT_PRESET = "Qwen4 35B A3B"
# 이름 하나의 최대 길이 (외부 입력)
MAX_NAME = 200


def _path() -> Path:
    return Path(os.getenv("SETTINGS_FILE", str(Path(__file__).resolve().parent / "settings.json")))


def _load() -> Dict[str, Dict[str, str]]:
    """저장한 값. 손으로 고쳐 형식이 어긋난 값과 지금 없는 역할은 버린다"""
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    roles = {r: data[r] for r in ROLES if isinstance(data, dict) and isinstance(data.get(r), dict)}
    return {r: {k: v for k, v in values.items() if isinstance(v, str)} for r, values in roles.items()}


def env_model(role: str) -> str:
    """환경변수로 정한 모델"""
    return (os.getenv("DEVELOPMENT_MODEL") or os.getenv("AGENT_MODEL")
            or os.getenv("DEFAULT_MODEL") or DEFAULT_MODEL)


def model_for(role: str) -> str:
    return (_load().get(role) or {}).get("model") or env_model(role)


def preset_for(role: str) -> str:
    """요청 본문에 실을 preset (설정 창 값 → LLM_REQUIRED_PRESET → 기본 preset)"""
    return (_load().get(role) or {}).get("preset") or os.getenv("LLM_REQUIRED_PRESET", "").strip() or DEFAULT_PRESET


def request_preset(role: str) -> str:
    """요청 본문에 실제로 실을 preset: 고른 preset이 이 맥의 LM Studio에 있을 때만, 없으면 빈 값(모델 기본 설정).
    LM Studio는 없는 preset을 받으면 요청을 거절한다(Cannot find preset) → 다른 맥에서는 모든 작업이 멈췄다"""
    preset = preset_for(role)
    return preset if preset in presets() else ""


def roles() -> Dict[str, Dict[str, str]]:
    return {r: {"model": model_for(r), "preset": preset_for(r)} for r in ROLES}


def save(changes: object) -> None:
    """설정 창에서 보낸 값을 저장한다 (모르는 역할·빈 값·너무 긴 이름은 버린다)"""
    data = _load()
    if isinstance(changes, dict):
        for role, values in changes.items():
            if role not in ROLES or not isinstance(values, dict):
                continue
            current = data.get(role) or {}
            for key in ("model", "preset"):
                value = values.get(key)
                if isinstance(value, str) and value.strip() and len(value) <= MAX_NAME:
                    current[key] = value.strip()
            data[role] = current
    # 쓰는 도중에 다른 작업이 읽어 기본 모델로 시작하지 않게, 다 쓴 파일로 한 번에 바꾼다
    temp = _path().with_name(f"{_path().name}.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, _path())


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


def models(base_url: str) -> List[str]:
    """LM Studio에 설치된 모델 (OpenAI 호환 /models, 안 되면 lms ls). LM Studio가 꺼져 있으면 빈 목록"""
    import urllib.request
    try:
        with urllib.request.urlopen(f"{base_url.rstrip('/')}/models", timeout=3) as res:
            data = json.loads(res.read().decode("utf-8"))
        # /models는 종류를 알려 주지 않아, 이름에 embed가 든 임베딩 모델(대화 불가)은 이름으로 거른다
        names = [str(m.get("id")) for m in data.get("data", []) if m.get("id") and "embed" not in str(m.get("id")).lower()]
        if names:
            return sorted(set(names))
    except Exception:
        pass
    try:
        out = subprocess.run(["lms", "ls", "--json"], capture_output=True, text=True, timeout=10).stdout
        items = json.loads(out) if out.strip() else []
        # lms ls는 종류(type)를 알려 주므로 임베딩 모델을 빼고 대화 모델만 남긴다
        return sorted({str(m.get("modelKey") or m.get("path")) for m in items
                       if isinstance(m, dict) and (m.get("modelKey") or m.get("path")) and m.get("type") != "embedding"})
    except Exception:
        return []
