"""빌드 추천 페이지 화면 테스트 (Streamlit AppTest, 작은 탐색 공간으로 빠르게)."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from tests.agent_helpers import BOOTS, CORES, small_pages

PAGE = str(Path(__file__).resolve().parents[1] / "app" / "pages" / "1_빌드_추천.py")


@pytest.fixture
def app():
    at = AppTest.from_file(PAGE, default_timeout=120)
    at.session_state["_test_agent_options"] = {
        "candidate_cores": CORES, "candidate_boots": BOOTS, "page_keys": [list(k) for k in small_pages()],
    }
    at.session_state["_test_icons"] = False  # 인터넷 없이 아이템 이름만
    at.run()
    assert not at.exception
    return at


def test_page_loads_with_data_version_and_guide(app):
    assert any("데이터 기준: 16.23.1" in c.value for c in app.caption)
    assert any("추천 받기" in i.value for i in app.info)


def test_recommend_shows_plan_tables_trace_and_alternatives(app):
    next(b for b in app.button if b.label == "추천 받기").click()
    app.run()
    assert not app.exception and not app.error
    assert [m.label for m in app.metric] == ["다음에 살 아이템", "종합 점수 (전체 1등 대비)"]
    subheaders = [h.value for h in app.subheader]
    assert subheaders == ["왜 골랐나", "단계별·상대별 처치 시간", "탐색 과정", "대안 3개", "순서를 바꾸면"]
    assert len(app.session_state["history"]) == 1
    markdown = " ".join(m.value for m in app.markdown)
    assert "⑤ 완료" in markdown and "1 → 3코어 구매 순서" in markdown
    assert len(app.tabs) == 3


def test_invalid_input_shows_an_error(app):
    app.radio[0].set_value(1)  # 1코어 보유 -> 룬 선택기가 나타남
    app.run()
    app.multiselect[0].set_value([])  # 보조 룬을 비움 -> 룬 규칙 오류
    next(b for b in app.button if b.label == "추천 받기").click()
    app.run()
    assert any("룬 페이지" in e.value for e in app.error)
    assert app.session_state["history"] == []
