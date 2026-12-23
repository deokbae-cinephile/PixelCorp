"""저장소의 글(문서·코드·지침)에 한국어·영어가 아닌 글자가 섞이지 않았는지.
모델이 쓴 한국어 글에 한자·가나·키릴 문자 등이 섞여 들어온 적이 있다"""
import subprocess
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# 섞어 쓴 글자를 지우는 기능의 예시: 이 파일에서 이 글자만 허용한다 (글자는 코드값으로 적는다)
_CYRILLIC_EXAMPLE = "\u043f\u0443\u0442"
ALLOWED = {
    "agent-server/llm/client.py": _CYRILLIC_EXAMPLE + "\u3059",
    "agent-server/skills/development/SKILL.md": _CYRILLIC_EXAMPLE,
    "agent-server/tests/test_llm_client.py": _CYRILLIC_EXAMPLE,
    "agent-server/tests/test_project_flow.py": _CYRILLIC_EXAMPLE,
}


def _foreign(text: str, allowed: str = "") -> str:
    """한글·로마자가 아닌 글자만 모은다. 숫자·문장부호·기호·그림 글자는 보지 않는다"""
    return "".join(
        c for c in text
        if ord(c) > 127 and c not in allowed and unicodedata.category(c) in ("Lo", "Lu", "Ll", "Lt", "Lm")
        # NFKC: 안내 표시(i 모양 기호)처럼 로마자를 꾸민 기호는 로마자로 본다
        and not unicodedata.name(unicodedata.normalize("NFKC", c)[0], "").startswith(("HANGUL", "LATIN"))
    )


def test_다른_나라_글자를_알아본다():
    # 한자, 히라가나, 가타카나, 반각 가타카나, 키릴, 아랍, 태국, 그리스 문자
    for letter in "\u4e2d\u3059\u30b9\uff7d\u043f\u0639\u0e01\u03b1":
        assert _foreign(f"한국어{letter}English") == letter
    assert _foreign("한국어 ㄱㅏ English café 123 → ✅ ℹ️ ○○ · ①") == ""


def test_저장소의_글에_한국어와_영어만_있다():
    names = subprocess.run(["git", "-c", "core.quotePath=false", "ls-files"], cwd=ROOT,
                           capture_output=True, text=True, check=True).stdout.splitlines()
    found = [f"{name} (파일 이름)" for name in names if _foreign(name)]
    for name in names:
        path = ROOT / name
        data = path.read_bytes() if path.is_file() else b""
        # 그림·글꼴 같은 글이 아닌 파일은 뺀다
        if b"\0" in data[:4000]:
            continue
        for no, line in enumerate(data.decode("utf-8", errors="ignore").splitlines(), 1):
            if letters := _foreign(line, ALLOWED.get(name, "")):
                found.append(f"{name}:{no} {letters[:10]}")
    assert not found, "한국어·영어가 아닌 글자: " + ", ".join(found[:20])
