"""추천 에이전트 테스트 (작은 탐색 공간 + 가짜 정규화 기준)."""
import pytest

from app.agent.observation import Observation
from app.agent.recommend import BuildAgent
from app.services.build_evaluator import EvaluationContext, OpponentSpec
from tests.agent_helpers import OPTIONS, fixed_page, flat_normalizers, small_pages


@pytest.fixture(scope="module")
def agent():
    return BuildAgent(EvaluationContext(), flat_normalizers(), pages=small_pages(), **OPTIONS)


MIX = Observation((OpponentSpec("tank", 0.5), OpponentSpec("squishy", 0.5)), "health_25", "초반")


def test_recommendation_has_plan_next_item_and_three_distinct_alternatives(agent):
    rec = agent.recommend(MIX)
    assert rec.next_item == rec.best.cores[0]
    assert len(rec.alternatives) == 3
    groups = {(frozenset(rec.best.cores), rec.rune_page.keystone.key)}
    for alt in rec.alternatives:
        group = (frozenset(alt.candidate.cores), alt.rune_page.keystone.key)
        assert group not in groups  # 코어가 하나 이상 다르거나 핵심 룬이 다름
        groups.add(group)
        assert alt.score_diff_pct <= 0 and alt.differences
    for v in rec.order_variants:  # 순서만 다른 빌드는 대안이 아니라 순서 비교로
        assert set(v.cores) == set(rec.best.cores) and v.cores != rec.best.cores


def test_explanation_sections(agent):
    text = agent.recommend(Observation((OpponentSpec("tank"),))).text()
    for section in ("[추천]", "다음에 살 아이템", "[평가 조건]", "[왜 이 빌드인가]", "[순서를 바꾸면]", "[대안]", "[탐색]"):
        assert section in text
    assert "1등 대비" in text and "바꾸면 점수" in text


def test_replan_after_opponent_buys_armor(agent):
    page = fixed_page()
    before = Observation((OpponentSpec("bruiser"),), owned_cores=("6672",), owned_boots="3006", rune_page=page)
    first = agent.recommend(before)
    misses = agent.ctx.cache_misses
    after = before.with_changes(opponents=(OpponentSpec("bruiser", extra_items=("3075",), extra_from_stage=2),))
    second = agent.replan(after)
    assert agent.ctx.cache_misses > misses
    assert "가시 갑옷" in second.text()
    assert second.next_item == second.best.cores[1] and second.best.cores[0] == "6672"
    assert second.best.score <= first.best.score + 1e-9  # 상대가 단단해졌으니 점수는 같거나 낮음


def test_invalid_or_finished_observations_are_rejected(agent):
    page = fixed_page()
    with pytest.raises(ValueError, match="3코어"):
        agent.recommend(Observation((OpponentSpec("tank"),), owned_cores=("6672", "3031", "3036"),
                                    owned_boots="3006", rune_page=page))
    with pytest.raises(ValueError, match="룬 페이지"):
        agent.recommend(Observation((OpponentSpec("tank"),), owned_cores=("6672",), owned_boots="3006"))


def test_stale_normalizers_are_flagged(agent):
    rec = agent.recommend(Observation((OpponentSpec("squishy"),)))
    assert not rec.normalizers_current  # 가짜 기준은 지문이 없음
    assert "정규화 기준" in rec.text()
