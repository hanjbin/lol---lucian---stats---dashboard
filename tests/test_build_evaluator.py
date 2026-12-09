"""구간별 빌드 평가 테스트 (app/services/build_evaluator.py)."""
import math

import pytest

from app.models.item import ItemBuild
from app.models.rune import RuneTree
from app.services.build_evaluator import (
    LUCIAN_LEVEL_BY_STAGE,
    BuildPlan,
    EvaluationContext,
    format_time,
    to_rows,
)
from app.services.damage_calculator import combine_stats
from app.services.gold_correction import gold_correction_ad
from app.services.kill_simulator import simulate_kill_times
from tests.test_rune import make_page

KRAKEN_IE_DOMINIK = BuildPlan("3006", ("6672", "3031", "3036"), "크라켄-무대-도미닉")


@pytest.fixture(scope="module")
def ctx():
    return EvaluationContext()


@pytest.fixture(scope="module")
def joat_page():
    return make_page(RuneTree.load_all(), "Precision", "PressTheAttack", ["Triumph", "LegendAlacrity", "CoupDeGrace"],
                     "Inspiration", ["MagicalFootwear", "JackOfAllTrades"])


@pytest.fixture(scope="module")
def plain_page():
    return make_page(RuneTree.load_all(), "Precision", "PressTheAttack", ["Triumph", "LegendAlacrity", "CoupDeGrace"],
                     "Inspiration", ["MagicalFootwear", "BiscuitDelivery"])


def ids(items):
    return [item.id for item in items]


# --- 단계별 구성 -----------------------------------------------------------------------------


def test_stage_items_include_dorans_blade_and_upgrade_boots_from_stage_2(ctx, plain_page):
    assert ids(ctx.stage_items(KRAKEN_IE_DOMINIK, 1, plain_page)) == ["1055", "3006", "6672"]
    assert ids(ctx.stage_items(KRAKEN_IE_DOMINIK, 2, plain_page)) == ["1055", "3172", "6672", "3031"]  # 건메탈 군화
    assert ids(ctx.stage_items(KRAKEN_IE_DOMINIK, 3, plain_page)) == ["1055", "3172", "6672", "3031", "3036"]


@pytest.mark.parametrize("boots, upgraded", [("3009", "3170"), ("3158", "3171"), ("3008", "3008"), ("3047", "3047")])
def test_boots_upgrade_only_within_the_same_line(ctx, boots, upgraded):
    assert ctx.boots_at(boots, 1) == boots
    assert ctx.boots_at(boots, 2) == upgraded == ctx.boots_at(boots, 3)


def test_faerie_charm_is_decided_per_stage_and_only_with_jack_of_all_trades(ctx, joat_page, plain_page):
    # 2코어: 도란의 검(공/체/흡혈) + 건메탈(공속/이속/생흡) + 크라켄(이속%) + 무한(치명/치피) = 9종 -> 부적
    assert ids(ctx.stage_items(KRAKEN_IE_DOMINIK, 2, joat_page))[-1] == "1004"
    # 3코어: 도미닉 방어구 관통 추가로 이미 10종 -> 부적 없음
    assert "1004" not in ids(ctx.stage_items(KRAKEN_IE_DOMINIK, 3, joat_page))
    # 다재다능 룬이 없으면 사지 않음
    assert "1004" not in ids(ctx.stage_items(KRAKEN_IE_DOMINIK, 2, plain_page))


# --- 골드 보정 ------------------------------------------------------------------------------


def test_reference_costs_are_fixed_maximums_over_all_candidates(ctx):
    # 1코어 최대: 도란의 검 450 + 헤르메스의 발걸음 1250 + 무한의 대검 3500
    assert ctx.reference_cost(1) == 450 + 1250 + 3500
    assert ctx.reference_cost(2) == 8800
    assert ctx.reference_cost(3) == 12050
    # 다른 묶음을 평가해도 기준은 그대로
    ctx.evaluate(BuildPlan("3047", ("3031", "3072", "3036")))
    assert ctx.reference_cost(3) == 12050


def test_bonus_ad_uses_stage_cost_with_boots_and_charm(ctx, joat_page):
    evaluation = ctx.evaluate(KRAKEN_IE_DOMINIK, joat_page)
    stage2 = evaluation.stage(2)
    assert stage2.faerie_charm
    assert stage2.cost == 450 + 1100 + 3000 + 3500 + 200
    assert stage2.bonus_attack_damage == pytest.approx(gold_correction_ad(stage2.cost, 8800))


def test_every_valid_plan_is_within_the_reference_cost(ctx, joat_page):
    cores = ctx.candidate_cores
    for boots in ctx.candidate_boots:
        for i in range(0, len(cores) - 2, 3):
            plan = BuildPlan(boots, tuple(cores[i:i + 3]))
            evaluation = ctx.evaluate(plan, joat_page, stages=(1,))
            if evaluation.is_valid:
                assert evaluation.stage(1).cost <= ctx.reference_cost(1)


def test_results_match_a_direct_simulation(ctx, plain_page):
    stage = ctx.evaluate(KRAKEN_IE_DOMINIK, plain_page).stage(3)
    build = ItemBuild()
    for item_id in stage.item_ids:
        build.add(ctx.items[item_id])
    stats = combine_stats(ctx.champion.stats_at_level(13), build, plain_page, stage.bonus_attack_damage)
    times = simulate_kill_times(ctx.kit, 13, stats, ctx.targets[("tank", 3)], plain_page, build)
    tank = stage.matchup("tank")
    assert tank.kill_time == pytest.approx(times.kill_time)
    assert tank.health25_time == pytest.approx(times.health25_time)
    assert tank.ultimate_damage == pytest.approx(times.ultimate_damage)


# --- 레벨 / 상대 ----------------------------------------------------------------------------


def test_levels_per_stage(ctx, plain_page):
    evaluation = ctx.evaluate(KRAKEN_IE_DOMINIK, plain_page)
    assert [s.lucian_level for s in evaluation.stages] == [9, 11, 13] == list(LUCIAN_LEVEL_BY_STAGE.values())
    assert [s.matchups[0].opponent_level for s in evaluation.stages] == [9, 10, 12]
    assert {m.opponent_id for m in evaluation.stage(1).matchups} == {"squishy", "bruiser", "tank", "meta_bruiser"}


def test_25_percent_never_later_than_kill(ctx, plain_page):
    for stage in ctx.evaluate(KRAKEN_IE_DOMINIK, plain_page).stages:
        for m in stage.matchups:
            assert m.health25_time <= m.kill_time


# --- 규칙 위반 ------------------------------------------------------------------------------


@pytest.mark.parametrize("plan, reason", [
    (BuildPlan("3006", ("3036", "3033", "3031")), "최후의 속삭임"),
    (BuildPlan("3172", ("6672", "3031", "3036")), "강화 전 신발"),
    (BuildPlan("3006", ("6672", "6672", "3036")), "두 번"),
    (BuildPlan("3006", ("6672", "3053", "3036")), "탐색 후보"),  # 상대 전용 아이템
    (BuildPlan("3006", ("6672", "3031")), "3개"),
])
def test_invalid_plans_are_not_evaluated(ctx, plan, reason):
    evaluation = ctx.evaluate(plan)
    assert not evaluation.is_valid and evaluation.stages == ()
    assert any(reason in r for r in evaluation.invalid_reasons)


# --- 캐시 -----------------------------------------------------------------------------------


def test_cache_reuses_shared_stages_and_matches_fresh_results(plain_page):
    ctx = EvaluationContext()
    ctx.evaluate(KRAKEN_IE_DOMINIK, plain_page)
    misses = ctx.cache_misses
    assert misses == 3 * 4
    # 앞의 두 코어가 같은 빌드: 1·2코어는 캐시, 3코어만 새로 계산
    other = BuildPlan("3006", ("6672", "3031", "3033"))
    cached = ctx.evaluate(other, plain_page)
    assert ctx.cache_misses == misses + 4
    assert ctx.cache_hits == 8
    assert cached == EvaluationContext().evaluate(other, plain_page)


def test_cache_is_keyed_by_rune_page(plain_page, joat_page):
    ctx = EvaluationContext()
    ctx.evaluate(KRAKEN_IE_DOMINIK, plain_page, stages=(1,))
    ctx.evaluate(KRAKEN_IE_DOMINIK, joat_page, stages=(1,))
    assert ctx.cache_hits == 0


# --- 시간 안에 못 잡는 경우 / 원본 표 ----------------------------------------------------------


def test_unreached_is_infinite_and_marked(plain_page):
    ctx = EvaluationContext(max_time=0.5)
    tank = ctx.evaluate(KRAKEN_IE_DOMINIK, plain_page, stages=(1,)).stage(1).matchup("tank")
    assert math.isinf(tank.kill_time) and not tank.kill_reached
    row = next(r for r in to_rows([ctx.evaluate(KRAKEN_IE_DOMINIK, plain_page, stages=(1,))], 0.5) if r["상대"] == "탱커")
    assert row["처치 시간 표시"].startswith("못 잡음")
    assert format_time(math.inf) == "못 잡음 (60초 초과)"
    assert format_time(3.456) == "3.46초"


def test_rows_sort_unreached_last(plain_page):
    ctx = EvaluationContext(max_time=3.0)
    rows = to_rows([ctx.evaluate(KRAKEN_IE_DOMINIK, plain_page, stages=(1,))], 3.0)
    ordered = sorted(rows, key=lambda r: r["처치 시간"])
    assert math.isinf(ordered[-1]["처치 시간"])
    assert ordered[-1]["처치 시간 표시"].startswith("못 잡음")


def test_rows_cover_every_stage_and_opponent(ctx, plain_page):
    rows = to_rows([ctx.evaluate(KRAKEN_IE_DOMINIK, plain_page), ctx.evaluate(BuildPlan("3006", ("3036", "3033", "3031")))])
    assert len([r for r in rows if "단계" in r]) == 3 * 4
    assert any("평가 불가" in r for r in rows)


# --- 상대 구성 / 단계 구성 단위 평가 (에이전트용) ---------------------------------------------

from app.models.champion import Champion  # noqa: E402
from app.services.build_evaluator import OpponentSpec  # noqa: E402
from app.services.kill_simulator import KillTarget  # noqa: E402


def test_opponent_extra_items_apply_from_their_stage(ctx):
    spec = OpponentSpec("tank", extra_items=("3084",), extra_from_stage=2)  # 강철심장
    assert spec.extras_at(1) == () and spec.extras_at(2) == ("3084",) == spec.extras_at(3)
    assert ctx.target(spec, 1) == ctx.targets[("tank", 1)]
    plain, bought = ctx.targets[("tank", 2)], ctx.target(spec, 2)
    assert bought.max_health == pytest.approx(plain.max_health + 900)
    assert bought.bonus_health == pytest.approx(plain.bonus_health + 900)
    assert "강철심장" in bought.name


def test_extra_items_keep_the_opponent_level(ctx):
    target = KillTarget.from_opponent_type(ctx.opponent_types["squishy"], 1, ctx.items, ("6665",))  # 해신 작쇼
    base = ctx.targets[("squishy", 1)]
    assert target.armor == pytest.approx(base.armor + 45)
    assert target.magic_resist == pytest.approx(base.magic_resist + 45)


def test_bought_armor_slows_the_kill(plain_page):
    ctx = EvaluationContext()
    plain = ctx.evaluate(KRAKEN_IE_DOMINIK, plain_page, opponents=[OpponentSpec("bruiser")])
    armored = ctx.evaluate(KRAKEN_IE_DOMINIK, plain_page,
                           opponents=[OpponentSpec("bruiser", extra_items=("3075",), extra_from_stage=2)])  # 가시 갑옷
    assert armored.stage(1).matchups[0].kill_time == plain.stage(1).matchups[0].kill_time
    for stage in (2, 3):
        assert armored.stage(stage).matchups[0].kill_time > plain.stage(stage).matchups[0].kill_time
    assert "가시 갑옷" in armored.stage(3).matchups[0].opponent_name


def test_replan_only_recomputes_the_changed_opponent(plain_page):
    ctx = EvaluationContext()
    before = [OpponentSpec("tank"), OpponentSpec("squishy")]
    ctx.evaluate(KRAKEN_IE_DOMINIK, plain_page, opponents=before)
    misses = ctx.cache_misses
    after = [OpponentSpec("tank", extra_items=("3143",), extra_from_stage=3), OpponentSpec("squishy")]
    ctx.evaluate(KRAKEN_IE_DOMINIK, plain_page, opponents=after)
    assert ctx.cache_misses == misses + 1  # 3코어 탱커만 새로 계산


def test_pages_differing_only_in_no_effect_runes_share_the_cache():
    ctx = EvaluationContext()
    trees = RuneTree.load_all()
    a = make_page(trees, "Precision", "PressTheAttack", ["Triumph", "LegendAlacrity", "CutDown"],
                  "Inspiration", ["MagicalFootwear", "BiscuitDelivery"])
    b = make_page(trees, "Precision", "PressTheAttack", ["PresenceOfMind", "LegendAlacrity", "CutDown"],
                  "Inspiration", ["CashBack", "TimeWarpTonic"])
    first = ctx.evaluate(KRAKEN_IE_DOMINIK, a)
    misses = ctx.cache_misses
    second = ctx.evaluate(KRAKEN_IE_DOMINIK, b)
    assert ctx.cache_misses == misses and first.stages == second.stages


def test_stage_matchups_match_plan_evaluation(ctx, plain_page):
    owned = ctx.stage_owned("3006", ("6672", "3031"), 2, plain_page)
    direct = ctx.stage_matchups(2, owned, plain_page, ctx.default_opponents())
    assert direct == ctx.evaluate(KRAKEN_IE_DOMINIK, plain_page).stage(2).matchups


def test_stage_ability_haste_includes_runes_hunger_and_shojin_but_not_gold_correction(ctx):
    trees = RuneTree.load_all()
    haste_page = make_page(trees, "Precision", "PressTheAttack", ["Triumph", "LegendHaste", "CutDown"],
                           "Inspiration", ["MagicalFootwear", "BiscuitDelivery"])
    owned = ctx.stage_owned("3158", ("2517", "3161", "6672"), 3, haste_page)  # 핏빛 명석함 20
    build = ItemBuild()
    for item in owned:
        build.add(item)
    stats = combine_stats(Champion.load().stats_at_level(13), build, haste_page)  # 보정 공격력 없음
    expected = 20 + 15 + 25 + 5 + 0.10 * stats.bonus_attack_damage  # 장화, 전설: 가속, 쇼진 기본 스킬, 끝없는 갈망
    assert ctx.stage_ability_haste(3, owned, haste_page) == pytest.approx(expected)
