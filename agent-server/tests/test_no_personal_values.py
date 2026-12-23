"""받아 쓰는 사람에게 특정 계정·기기·개인 경로가 섞이지 않게 한다 (받는 주소인 SETUP의 clone 주소와 LICENSE는 뺀다)"""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PERSONAL = re.compile(r"/Users/[a-z]\w+|\d+\+(?!someone)[\w-]+@users\.noreply\.github\.com|[\w.]+@(?:gmail|naver|kakao)\.com|Obsidian|MacBook")
SKIP = {"LICENSE", "docs/SETUP.md", "agent-server/tests/test_no_personal_values.py"}


def test_문서와_코드에_개인_값이_없다():
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()
    found = []
    for name in files:
        path = ROOT / name
        if name in SKIP or not path.is_file() or path.suffix in {".png", ".woff2", ".ico"}:
            continue
        found += [f"{name}: {m.group()}" for m in PERSONAL.finditer(path.read_text(encoding="utf-8", errors="ignore"))]
    assert found == []
