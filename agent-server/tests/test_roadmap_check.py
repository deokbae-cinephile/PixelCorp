"""ROADMAP 검사: 모델이 틀(templates/ROADMAP.md)을 베끼거나 주요 기능을 1단계에 빠뜨리면 다시 쓰게 한다.
wavve-copy-7: 틀의 예시 행(기반 설정·메인 상단·하단)과 'YYYY-MM-DD'를 그대로 두어 1단계가 5개뿐이었고 상세·재생·검색 화면이 없었다"""
from pathlib import Path

import onboarding

AGENTS = """## 5. 프로젝트 도메인 및 기능 명세
- **서비스 개요**: 영화 OTT
- **기능**:
  - 슬라이드 배너
  - 영화 목록
  - 영화 상세
  - 영상 플레이
  - 영화 검색
- **디자인 레퍼런스**:
  - https://www.wavve.com/
"""

GOOD = """# ROADMAP.md
- **기준 일자:** 2026-12-22

### 1단계. 프로토타입
| WBS ID | 대분류 (Epic) | 작업 항목 (Task) | 담당 | 공수(MD) | 상태 | 비고 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **1.1** | 프로젝트 기반 설정 1 | 린트·포맷·단위 테스트·CI | @frontend | 0.5 | `TODO` | |
| **1.2** | 메인 화면 (상단) | 헤더와 슬라이드 배너 | @frontend | 1.0 | `TODO` | |
| **1.3** | 메인 화면 (하단) | 영화 목록 행 | @frontend | 1.0 | `TODO` | |
| **1.4** | 영화 상세 | 상세 정보 영역 | @frontend | 1.0 | `TODO` | |
| **1.5** | 영상 플레이 | 재생 화면과 컨트롤 | @frontend | 1.0 | `TODO` | |
| **1.6** | 검색 | 검색 입력과 결과 목록 | @frontend | 1.0 | `TODO` | |

### 2단계. MVP
"""


def test_주요_기능을_읽는다():
    assert onboarding.features_of(AGENTS) == ["슬라이드 배너", "영화 목록", "영화 상세", "영상 플레이", "영화 검색"]


def test_틀을_베낀_ROADMAP은_문제를_알려준다():
    copied = (Path(__file__).parent / "fixtures" / "roadmap_template_copy.md").read_text(encoding="utf-8")
    problems = onboarding.roadmap_problems(copied, AGENTS)
    text = "\n".join(problems)
    assert "YYYY" in text
    # 1단계에 없는 주요 기능을 알려 준다
    assert "영화 상세" in text and "영상 플레이" in text and "영화 검색" in text


def test_기능이_모두_있고_틀_문구가_없으면_통과한다():
    assert onboarding.roadmap_problems(GOOD, AGENTS) == []


def test_기능_목록이_없으면_틀_문구만_본다():
    assert onboarding.roadmap_problems(GOOD, "") == []


import asyncio
from unittest.mock import AsyncMock

from agents.development import DevelopmentAgent


def test_틀을_베낀_ROADMAP이면_문제를_알려_주고_다시_쓰게_한다():
    copied = (Path(__file__).parent / "fixtures" / "roadmap_template_copy.md").read_text(encoding="utf-8")
    agent = DevelopmentAgent.__new__(DevelopmentAgent)
    agent._ask = AsyncMock(side_effect=[
        f"===FILE: docs/ROADMAP.md===\n{copied}\n===END_FILE===",
        f"===FILE: docs/ROADMAP.md===\n{GOOD}\n===END_FILE===",
    ])
    changes = asyncio.run(agent._write_roadmap("system", "prompt", AGENTS))
    assert changes[0]["path"] == "docs/ROADMAP.md" and "영상 플레이" in changes[0]["content"]
    retry = agent._ask.await_args_list[1].args[0][-1]["content"]
    assert "영화 상세" in retry and "YYYY" in retry
