"""화면용 표·문장 변환 테스트 (app/ui/tables.py)."""
import math

import pytest

from app.agent.observation import Observation
from app.agent.recommend import BuildAgent
from app.services.build_evaluator import EvaluationContext, OpponentSpec
from app.ui import tables
from tests.agent_helpers import OPTIONS, fixed_page, flat_normalizers, small_pages


@pytest.fixture(scope="module")
def agent():
    return BuildAgent(EvaluationContext(), flat_normalizers(), pages=small_pages(), **OPTIONS)


@pytest.fixture(scope="module")
def rec(agent):
    return agent.recommend(Observation((OpponentSpec("tank", 0.5), OpponentSpec("squishy", 0.5)), "health_25"))


def test_data_version_and_icon_url():
    assert tables.data_version() == "16.23.1"
    assert tables.item_icon_url("6672") == "https://ddragon.leagueoflegends.com/cdn/16.23.1/img/item/6672.png"


def test_stage_rows_have_both_times_for_every_stage_and_opponent(rec):
    rows = tables.stage_rows(rec)
    assert len(rows) == 3 * 2
    assert {r["단계"] for r in rows} == {"1코어", "2코어", "3코어"}
    for r in rows:
        assert r["25% 시간(초)"] <= r["처치 시간(초)"]
        assert 0 < r["1등 대비(%)"] and r["가중치"] == 50.0
        assert not r["못 잡음"]


def test_matchup_details_keep_both_objectives(rec):
    m = rec.stages[0].matchups[0]
    assert m.time == m.health25_time and m.kill_time >= m.health25_time and m.opponent_id == "tank"


def test_alternative_and_order_rows(rec, agent):
    alts = tables.alternative_rows(rec, agent.ctx)
    assert [a["대안"] for a in alts] == [1, 2, 3] and all(a["추천안 대비(%)"] <= 0 for a in alts)
    orders = tables.order_rows(rec, agent.ctx)
    assert orders[0]["구매 순서"].endswith("(추천)") and len(orders) == 1 + len(rec.order_variants)


def test_explanation_sections(rec):
    sections = tables.explanation_sections(rec)
    assert {"추천", "평가 조건", "왜 이 빌드인가", "대안", "탐색"} <= set(sections)
    assert any("다음에 살 아이템" in line for line in sections["추천"])


def test_trace_lines_funnel_and_timeline(rec):
    lines = tables.trace_lines(rec.trace)
    assert lines[0].startswith("탐색 공간") and lines[-1].startswith("⑤ 완료")
    assert any(line.startswith("② ") for line in lines) and any(line.startswith("③ 국소 탐색") for line in lines)
    funnel = tables.funnel_rows(rec.trace)
    assert funnel and all(r["유지"] <= r["평가"] for r in funnel)
    timeline = tables.score_timeline_rows(rec.trace)
    scores = [r["1등 점수(%)"] for r in timeline]
    assert scores == sorted(scores) and scores[-1] == pytest.approx(rec.score * 100, abs=0.01)


def test_unreached_time_text():
    assert tables.time_text(math.inf) == "못 잡음 (60초 초과)"
    assert tables.time_text(1.234) == "1.23초"


def test_compare_after_opponent_buys_armor(agent):
    page = fixed_page()
    before_obs = Observation((OpponentSpec("bruiser"),), owned_cores=("6672",), owned_boots="3006", rune_page=page)
    before = agent.recommend(before_obs)
    after = agent.replan(before_obs.with_changes(
        opponents=(OpponentSpec("bruiser", extra_items=("3075",), extra_from_stage=2),)))
    diff = tables.compare_recommendations(before, after, agent.ctx)
    assert any(line.startswith("종합 점수") for line in diff["lines"])
    assert len(diff["rows"]) == 2  # 2·3코어 × 브루저
    assert all("가시 갑옷" in r["상대"] for r in diff["rows"])
