"""관찰과 사용자 조건 테스트 (app/agent/observation.py)."""
import pytest

from app.agent.observation import DURABLE_ITEM_IDS, ConstraintChecker, Observation, UserConstraints, page_has_jack
from app.models.rune import RuneTree
from app.services.build_evaluator import EvaluationContext, OpponentSpec
from tests.test_rune import make_page


@pytest.fixture(scope="module")
def ctx():
    return EvaluationContext()


@pytest.fixture(scope="module")
def pages():
    trees = RuneTree.load_all()
    plain = make_page(trees, "Precision", "PressTheAttack", ["Triumph", "LegendHaste", "CoupDeGrace"],
                      "Inspiration", ["MagicalFootwear", "BiscuitDelivery"])
    jack = make_page(trees, "Precision", "PressTheAttack", ["Triumph", "LegendHaste", "CoupDeGrace"],
                     "Inspiration", ["MagicalFootwear", "JackOfAllTrades"])
    return plain, jack


TANK = (OpponentSpec("tank"),)


def test_durable_list_is_the_user_list(ctx):
    names = {ctx.items[i].name for i in DURABLE_ITEM_IDS}
    assert names == {"헤르메스의 발걸음", "판금 장화", "경계", "칠흑의 양날 도끼", "삼위일체", "선체파괴자",
                     "쇼진의 창", "맬모셔스의 아귀", "죽음의 무도", "수호 천사"}
    assert "6673" not in DURABLE_ITEM_IDS  # 불멸의 철갑궁 제외


def test_pre_game_observation_is_valid_without_runes(ctx):
    obs = Observation(TANK)
    assert obs.validate(ctx) == []
    assert obs.current_stage == 0 and obs.remaining_stages == (1, 2, 3) and not obs.game_started


def test_after_game_start_runes_and_boots_are_required(ctx, pages):
    obs = Observation(TANK, owned_cores=("6672",))
    errors = obs.validate(ctx)
    assert any("룬 페이지" in e for e in errors) and any("신발" in e for e in errors)
    fixed = obs.with_changes(rune_page=pages[0], owned_boots="3006")
    assert fixed.validate(ctx) == [] and fixed.remaining_stages == (2, 3)


def test_upgraded_boots_are_mapped_to_base(ctx, pages):
    obs = Observation(TANK, owned_cores=("6672", "3031"), owned_boots="3172", rune_page=pages[0])
    assert obs.base_boots(ctx) == "3006" and obs.validate(ctx) == []


@pytest.mark.parametrize("changes, message", [
    ({"objective": "health_50"}, "평가 기준"),
    ({"opponents": (OpponentSpec("mage"),)}, "상대 유형"),
    ({"opponents": (OpponentSpec("tank", extra_items=("9999",)),)}, "상대 아이템"),
    ({"owned_cores": ("3053",), "owned_boots": "3006"}, "탐색 후보"),
])
def test_invalid_observations(ctx, pages, changes, message):
    obs = Observation(TANK, rune_page=pages[0]).with_changes(**changes)
    assert any(message in e for e in obs.validate(ctx))


def test_jack_constraint_needs_a_jack_page(ctx, pages):
    plain, jack = pages
    constraints = UserConstraints(min_jack_of_all_trades=10)
    assert page_has_jack(jack) and not page_has_jack(plain)
    checker = ConstraintChecker(ctx, constraints)
    assert checker.page_allowed(jack) and not checker.page_allowed(plain)
    obs = Observation(TANK, owned_cores=("6672",), owned_boots="3006", rune_page=plain, constraints=constraints)
    assert any("다재다능" in e for e in obs.validate(ctx))


def test_jack_stacks_include_faerie_charm(ctx, pages):
    _, jack = pages
    # 3코어: 도란 + 건메탈 + 크라켄 + 무한 + 도미닉 = 10종 (부적 없이)
    checker = ConstraintChecker(ctx, UserConstraints(min_jack_of_all_trades=10))
    assert checker.ok("3006", ("6672", "3031", "3036"), jack)
    # 도란 + 신속행진 + 무한 + 피바라기 + 철갑궁 -> 공격력/체력/흡혈/이속/치명/치피/생흡 7종 -> 부적 없이 부족
    assert not checker.ok("3009", ("3031", "3072", "6673"), jack)


def test_durable_constraint_counts_boots(ctx, pages):
    plain, _ = pages
    checker = ConstraintChecker(ctx, UserConstraints(require_durable=True))
    assert not checker.ok("3006", ("6672", "3031", "3036"), plain)
    assert checker.ok("3047", ("6672", "3031", "3036"), plain)  # 판금 장화
    assert checker.ok("3006", ("6672", "3031", "3181"), plain)  # 선체파괴자
    assert not checker.ok("3006", ("6672", "3031", "6673"), plain)  # 불멸의 철갑궁은 내구 아님


def test_haste_constraint(ctx, pages):
    plain, _ = pages
    owned = ctx.stage_owned("3158", ("3161", "6672", "3031"), 3, plain)
    haste = ctx.stage_ability_haste(3, owned, plain)
    assert ConstraintChecker(ctx, UserConstraints(min_ability_haste=haste)).ok("3158", ("3161", "6672", "3031"), plain)
    low = ConstraintChecker(ctx, UserConstraints(min_ability_haste=haste + 1))
    assert any("스킬 가속" in v for v in low.violations("3158", ("3161", "6672", "3031"), plain))
