"""디자인 고정·디자인 QA(design_ref.py): 레퍼런스 값과 완성 화면 값을 기계로 비교한다"""
import design_ref

# 실제 동영상 서비스 첫 화면에서 뽑은 값과 비슷하게 (배경 #1B1B1B, 파랑 포인트, Pretendard, 헤더 74px)
REF = {
    "background": "rgb(27, 27, 27)", "text": "rgb(165, 165, 165)", "font": "Pretendard, sans-serif",
    "accents": ["rgb(0, 80, 255)"], "header_height": 74,
    "regions": [{"y": 0, "h": 74, "imgs": 1}, {"y": 74, "h": 508, "imgs": 6}, {"y": 632, "h": 96, "imgs": 2},
                {"y": 778, "h": 82, "imgs": 8}, {"y": 900, "h": 320, "imgs": 12}],
}


def test_같은_값이면_통과한다():
    score, diffs = design_ref.compare(REF, REF, home=True)
    assert score == 100 and diffs == []


def test_포인트색이_다르고_헤더가_없으면_미달이고_차이를_값으로_알려준다():
    """완성 화면: 배경은 비슷(#0F1114), 포인트는 보라 #7B2FF7, 헤더 없음"""
    app = {**REF, "background": "rgb(15, 17, 20)", "text": "rgb(255, 255, 255)", "accents": ["rgb(123, 47, 247)"],
           "header_height": 0, "regions": [{"y": 24, "h": 520, "imgs": 1}, {"y": 580, "h": 320, "imgs": 6}]}
    score, diffs = design_ref.compare(REF, app, home=True)
    assert score < design_ref.PASS_SCORE
    text = "\n".join(diffs)
    assert "포인트 색" in text and "rgb(0, 80, 255)" in text
    assert "헤더" in text and "74" in text
    # 배경은 충분히 가까워 차이로 들지 않는다
    assert "배경" not in text


def test_첫_화면이_아닌_작업은_공통_값만_본다():
    """목록·상세 같은 화면은 레퍼런스에 같은 화면이 없어 색·글꼴·헤더만 맞댄다 (2026-12-19 대표 결정)"""
    app = {**REF, "regions": []}
    score, diffs = design_ref.compare(REF, app, home=False)
    assert score == 100 and diffs == []


def test_글꼴은_첫_계열_이름으로_비교한다():
    assert design_ref.first_font('"Pretendard Variable", Pretendard, sans-serif') == "pretendard variable"
    app = {**REF, "font": "Inter, sans-serif"}
    _, diffs = design_ref.compare(REF, app, home=False)
    assert any("글꼴" in d and "Pretendard" in d for d in diffs)


def test_색_문자열을_읽는다():
    assert design_ref.rgb("rgb(27, 27, 27)") == (27, 27, 27)
    assert design_ref.rgb("rgba(0, 80, 255, 0.9)") == (0, 80, 255)
    assert design_ref.rgb("transparent") is None


def test_디자인_기준_파일은_고정한다():
    """개발자가 레퍼런스에서 뽑은 기준을 바꾸지 못하게 한다 (한 작업이 DESIGN.md의 파랑을 보라로 고쳐 썼다)"""
    assert design_ref.locked("docs/DESIGN.md")
    assert design_ref.locked("docs/design/reference.json")
    assert not design_ref.locked("src/app/page.tsx")


def test_레퍼런스_값을_지시에_넣을_요약으로_만든다():
    text = design_ref.summary(REF)
    assert "rgb(27, 27, 27)" in text and "rgb(0, 80, 255)" in text and "74px" in text and "Pretendard" in text


def test_앱_캡처_스크립트는_운영_빌드로_띄우고_안_되면_개발_서버로_찍는다():
    """개발 서버로 찍어 Next.js 개발 표시(N)가 캡처에 들어갔다"""
    script = design_ref.app_script("pnpm")
    assert "pnpm install" in script and "capture.js" in script
    assert script.index("run build") < script.index("run start") < script.index("run dev")
    assert "3000" in script and "5173" in script and "4173" in script


# 같은 서비스 첫 화면의 배치 값 (가운데 1240px 본문, 메뉴 7개·아이콘 2개, 둥근 배너 카드)
LAYOUT = {
    "content_left": 100, "nav_count": 7, "nav_labels": ["예능", "드라마", "영화", "시사교양", "애니", "해외시리즈", "라이브"],
    "nav_icons": 2, "hero": {"x": 100, "w": 1240, "h": 508, "radius": 8},
}


def test_배치가_다르면_색이_같아도_미달이고_배치_차이를_알려준다():
    """#12: 색·글꼴·헤더 높이·영역 수는 같았지만 본문이 화면 끝까지, 메뉴 3개·아이콘 없음, 꽉 찬 띠 배너라 눈으로는 크게 달랐는데 100점이었다"""
    ref = {**REF, **LAYOUT}
    app = {**REF, "content_left": 20, "nav_count": 3, "nav_labels": ["홈", "영화 목록", "검색"], "nav_icons": 0,
           "hero": {"x": 0, "w": 1440, "h": 420, "radius": 0}}
    score, diffs = design_ref.compare(ref, app, home=True)
    assert score < design_ref.PASS_SCORE
    text = "\n".join(diffs)
    assert "본문" in text and "100px" in text and "20px" in text
    assert "메뉴" in text and "드라마" in text and "아이콘" in text
    assert "배너" in text and "1240px" in text and "508px" in text


def test_배치가_같으면_통과하고_첫_화면이_아니면_배너는_보지_않는다():
    ref = {**REF, **LAYOUT}
    assert design_ref.compare(ref, dict(ref), home=True) == (100, [])
    # 목록 화면에는 배너가 없어도 된다 (본문 여백·헤더 구성은 모든 화면에서 본다)
    score, diffs = design_ref.compare(ref, {**ref, "hero": None}, home=False)
    assert score == 100 and diffs == []


def test_배치_값이_없는_옛_레퍼런스는_배치를_비교하지_않는다():
    app = {**REF, "content_left": 20, "nav_count": 3, "nav_icons": 0, "hero": {"x": 0, "w": 1440, "h": 420, "radius": 0}}
    assert design_ref.compare(REF, app, home=True) == (100, [])


def test_요약에_본문_폭과_메뉴와_배너를_넣는다():
    text = design_ref.summary({**REF, **LAYOUT})
    assert "100px" in text and "1240px" in text and "드라마" in text and "아이콘 2개" in text and "508px" in text


def test_캡처_스크립트가_배치_값을_뽑는다():
    for key in ("content_left", "nav_count", "nav_labels", "nav_icons", "hero"):
        assert key in design_ref.CAPTURE_JS


def test_첫_화면_작업을_알아본다():
    assert design_ref.is_home_task("메인: 헤더·배너")
    assert design_ref.is_home_task("홈 화면 카테고리 목록")
    assert not design_ref.is_home_task("목록/탐색: 장르별 영화 목록")


def test_사전_비교를_통과한_커밋이면_QA가_그_결과를_쓴다(tmp_path, monkeypatch):
    """품질 최소 기준은 개발자가 맞춰 온다: 같은 커밋을 QA에서 다시 찍지 않는다 (2026-12-19 대표 지시)"""
    monkeypatch.setenv("DESIGN_QA_DIR", str(tmp_path))
    design_ref.save_result("o/r", 5, tmp_path, 92, ["배너 높이"], sha="abc")
    assert design_ref.passed_before("o/r", 5, "abc") == (92, ["배너 높이"])
    # 커밋이 바뀌었거나 미달이었으면 다시 찍는다
    assert design_ref.passed_before("o/r", 5, "def") is None
    design_ref.save_result("o/r", 5, tmp_path, 58, ["본문"], sha="abc")
    assert design_ref.passed_before("o/r", 5, "abc") is None


# 첫 화면 아래까지 (레퍼런스를 첫 화면(1440×900)만 찍고 비교해 아래 목록 디자인이 반영되지 않았다, 2026-12-22 대표 결정)
FULL = {
    **REF, "view_h": 900, "page_h": 3400,
    "sections": REF["regions"] + [{"y": 1260, "h": 496, "imgs": 40}, {"y": 1800, "h": 496, "imgs": 40},
                                  {"y": 2340, "h": 524, "imgs": 12}, {"y": 2900, "h": 300, "imgs": 0}],
    "footer": {"h": 300, "bg": "rgb(27, 27, 27)"},
}


def test_첫_화면_아래_목록이_없으면_점수가_깎이고_차이를_알려준다():
    app = {**FULL, "page_h": 1300, "sections": REF["regions"], "footer": None}
    score, diffs = design_ref.compare(FULL, app, home=True)
    assert score < 100
    text = "\n".join(diffs)
    assert "첫 화면 아래" in text and "496" in text and "40장" in text


def test_첫_화면_아래까지_같으면_그대로_통과한다():
    assert design_ref.compare(FULL, dict(FULL), home=True) == (100, [])


def test_요약에_첫_화면_아래_영역과_푸터를_넣는다():
    text = design_ref.summary(FULL)
    assert "첫 화면 아래" in text and "496px·40장" in text and "푸터" in text and "300px" in text


def test_캡처는_끝까지_스크롤해_그림을_불러온_뒤_전체_페이지로_찍는다():
    js = design_ref.CAPTURE_JS
    assert "fullPage: true" in js
    assert "scrollHeight" in js and "scrollTo(0, 0)" in js
    for key in ("sections", "page_h", "view_h", "footer"):
        assert key in js


def test_최소_통과_점수는_90점이다(monkeypatch):
    """2026-12-22 대표 결정: 목표와 최소 통과 모두 90점"""
    import importlib
    monkeypatch.delenv("DESIGN_QA_PASS_SCORE", raising=False)
    assert importlib.reload(design_ref).PASS_SCORE == 90


def test_상단_작업은_첫_화면_위쪽만_비교하고_아래_목록으로_감점하지_않는다():
    """'홈 (상단)' 작업이 다음 작업(홈 하단) 몫인 아래 목록이 없다고 감점돼 69점이었다"""
    app = {**FULL, "regions": REF["regions"][:2], "sections": REF["regions"][:2], "page_h": 600, "footer": None}
    score, diffs = design_ref.compare(FULL, app, home=True, top=True)
    assert score == 100 and diffs == []
    # 하단 작업은 아래까지 본다
    score, _ = design_ref.compare(FULL, app, home=True, top=False)
    assert score < 100


def test_상단_작업을_알아본다():
    assert design_ref.is_top_task("홈 (상단): 글로벌 헤더·내비게이션 + 슬라이드 배너")
    assert not design_ref.is_top_task("홈 (하단): 카드 로우 + 푸터")


def test_같은_계열_글꼴은_같다고_본다():
    """'Pretendard Variable'과 'Pretendard'는 같은 계열이다 (다르다고 감점했었다)"""
    app = {**REF, "font": '"Pretendard Variable", Pretendard, -apple-system, sans-serif'}
    assert design_ref.compare(REF, app, home=False) == (100, [])
    assert design_ref.compare(REF, {**REF, "font": "Inter, sans-serif"}, home=False)[0] < 100


def test_헤더_메뉴_간격이_좁으면_감점하고_간격을_알려준다():
    """메뉴 7개가 띄어쓰기 없이 붙어 한 덩어리로 보였는데 93점으로 통과했다"""
    ref = {**REF, **LAYOUT, "nav_gap": 32}
    score, diffs = design_ref.compare(ref, {**ref, "nav_gap": 0}, home=False)
    assert score < 100
    assert "헤더 메뉴 간격: 레퍼런스 약 32px, 지금 0px" in diffs
    # 레퍼런스의 절반 미만이면 4px 이상이어도 좁다
    assert design_ref.compare(ref, {**ref, "nav_gap": 12}, home=False)[0] < 100
    assert design_ref.compare(ref, {**ref, "nav_gap": 20}, home=False) == (100, [])


def test_메뉴_간격이_없는_옛_레퍼런스는_간격을_비교하지_않는다():
    ref = {**REF, **LAYOUT}
    assert design_ref.compare(ref, {**ref, "nav_gap": 0}, home=False) == (100, [])


def test_요약에_메뉴_간격을_넣는다():
    assert "메뉴 간격 약 32px" in design_ref.summary({**REF, **LAYOUT, "nav_gap": 32})


def test_캡처_스크립트는_링크가_아닌_비활성_메뉴도_세고_간격을_뽑는다():
    js = design_ref.CAPTURE_JS
    assert "[role=link]" in js and "[aria-disabled]" in js and "nav li" in js and "ul li" in js
    assert "nav_gap" in js


def test_헤더만_만드는_작업은_첫_화면_전체로_채점하지_않는다():
    """'공통 레이아웃: 헤더·…' 작업에 아직 없는 배너·목록까지 채점해 90점에 닿을 수 없었다 (2026-12-23)"""
    assert not design_ref.is_home_task("공통 레이아웃: 헤더·푸터·내비게이션")
    assert design_ref.is_home_task("메인: 헤더·배너")
