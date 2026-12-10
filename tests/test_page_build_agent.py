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
    assert len([t for t in app.tabs if t.label.startswith("대안")]) == 3


def test_invalid_input_shows_an_error(app):
    app.radio[0].set_value(1)  # 1코어 보유 -> 룬 선택기가 나타남
    app.run()
    app.multiselect[0].set_value([])  # 보조 룬을 비움 -> 룬 규칙 오류
    next(b for b in app.button if b.label == "추천 받기").click()
    app.run()
    assert any("룬 페이지" in e.value for e in app.error)
    assert app.session_state["history"] == []


def _recommend(app):
    next(b for b in app.button if b.label == "추천 받기").click()
    app.run()
    assert not app.exception and len(app.session_state["history"]) == 1


def test_replan_after_opponent_buys_armor_shows_comparison(app):
    _recommend(app)
    app.multiselect(key="replan_items").set_value(["3075"])  # 가시 갑옷
    app.selectbox(key="replan_since").set_value(2)
    app.button(key="replan_opponent_button").click()
    app.run()
    assert not app.exception and not app.error
    history = app.session_state["history"]
    assert len(history) == 2 and "가시 갑옷" in history[1]["label"]
    assert history[1]["observation"].opponents[0].extra_items == ("3075",)
    assert any(h.value.startswith("다시 계획: 1차 추천 → 2차 추천") for h in app.subheader)
    assert history[1]["rec"].stats.cache_hits > 0  # 이전 평가 재사용


def test_replan_after_buying_the_next_item_fixes_runes_and_boots(app):
    _recommend(app)
    first = app.session_state["history"][0]["rec"]
    app.button(key="replan_bought_button").click()
    app.run()
    assert not app.exception and not app.error
    second = app.session_state["history"][1]
    assert second["observation"].owned_cores == (first.next_item,)
    assert second["observation"].rune_page == first.rune_page
    assert second["rec"].best.cores[0] == first.next_item
    assert second["rec"].next_item == second["rec"].best.cores[1]


def test_opponent_purchase_without_items_shows_an_error(app):
    _recommend(app)
    app.button(key="replan_opponent_button").click()
    app.run()
    assert any("하나 이상" in e.value for e in app.error)
    assert len(app.session_state["history"]) == 1


def test_history_table_and_reset(app):
    _recommend(app)
    assert any(h.value == "추천 기록" for h in app.header)
    app.button(key="reset_history").click()
    app.run()
    assert app.session_state["history"] == []


def test_item_names_are_shown_without_internet(app):
    _recommend(app)  # _test_icons=False: 아이콘 없이 이름만
    rec = app.session_state["history"][0]["rec"]
    agent = app.session_state["agent"]
    text = " ".join(m.value for m in app.markdown)
    for item_id in rec.best.cores:
        assert agent.ctx.items[item_id].name in text


def test_icons_on_render_without_errors():
    at = AppTest.from_file(PAGE, default_timeout=120)
    at.session_state["_test_agent_options"] = {
        "candidate_cores": CORES, "candidate_boots": BOOTS, "page_keys": [list(k) for k in small_pages()],
    }
    at.session_state["_test_icons"] = True
    at.run()
    next(b for b in at.button if b.label == "추천 받기").click()
    at.run()
    assert not at.exception and len(at.session_state["history"]) == 1


def test_slow_mode_is_off_by_default_and_budget_is_in_advanced_settings(app):
    slow = next(t for t in app.toggle if t.label.startswith("천천히 보기"))
    assert slow.value is False
    budget = next(s for s in app.slider if s.label == "시간 예산(초)")
    assert budget.value == 50
    assert any(e.label == "고급 설정" for e in app.expander)
