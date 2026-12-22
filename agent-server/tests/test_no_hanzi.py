"""문서·코드·에이전트 지침에 한자(중국어 문자)가 섞이지 않았는지 (모델이 쓴 글에 섞여 들어온 적이 있다)"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HANZI = re.compile(r"[一-鿿]")
# workspaces·workspaces-designer는 서버가 받아 둔 관리 대상 저장소 사본이라 이 저장소의 글이 아니다
SKIP = {"node_modules", ".git", "dist", "venv", "workspaces", "workspaces-designer", "logs", "test-results", "playwright-report"}
SUFFIXES = {".md", ".py", ".ts", ".tsx", ".yml", ".yaml", ".sh", ".json"}


def test_no_hanzi_in_repository_text():
    found = []
    for path in ROOT.rglob("*"):
        if path.suffix not in SUFFIXES or any(part in SKIP for part in path.parts) or not path.is_file():
            continue
        for no, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            # 이 검사 파일 자신의 정규식 범위 표기는 제외
            if HANZI.search(line) and path.name != "test_no_hanzi.py":
                found.append(f"{path.relative_to(ROOT)}:{no}")
    assert not found, "한자가 섞인 줄: " + ", ".join(found[:20])
