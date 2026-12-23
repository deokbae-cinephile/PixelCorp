"""
회사명·서비스명 (화면·알림·대상 저장소에 남기는 문구에 보이는 이름)
.env의 APP_NAME이 있으면 그 값, 없으면 프로젝트 폴더 이름이다. 소스를 넘겨받은 사람이 폴더 이름만 바꿔도 바뀐다.
실행 명령·Docker 이미지·환경변수 같은 기술 이름은 바꾸지 않는다 (바꾸면 기존 설정이 깨진다)
"""

import os
import subprocess
from functools import lru_cache
from pathlib import Path


def folder() -> str:
    """프로젝트 폴더 이름 (이 서비스 저장소를 가리키는 식별자로도 쓴다)"""
    return Path(__file__).resolve().parents[1].name


@lru_cache(maxsize=1)
def repo() -> str:
    """이 서비스의 GitHub 저장소 이름 (git 원격 origin 기준, 원격이 없으면 폴더 이름)"""
    try:
        url = subprocess.run(["git", "-C", str(Path(__file__).resolve().parents[1]), "remote", "get-url", "origin"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        url = ""
    # https://…/이름.git 과 git@…:계정/이름 모두 마지막 조각이 저장소 이름이다
    return url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git") or folder()


def get() -> str:
    # 매번 읽는다: 테스트와 .env를 다시 읽은 서버가 바뀐 값을 바로 쓰게.
    # 줄바꿈·연속 공백은 한 칸으로 합친다 (YAML 주석 한 줄에도 들어간다)
    return " ".join(os.getenv("APP_NAME", "").split()) or folder()
