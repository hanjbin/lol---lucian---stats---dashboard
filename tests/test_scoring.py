"""종합 점수와 전수 평가 표 테스트 (app/agent/scoring.py, app/agent/table.py)."""
import math

import numpy as np
import pytest

from app.agent.scoring import (
    OBJECTIVE_HEALTH_25,
    OBJECTIVE_KILL,
    STAGE_WEIGHT_PRESETS,
    Normalizers,
    Scorer,
    data_fingerprint,
    resolve_opponent_weights,
    resolve_stage_weights,
)
from app.agent.table import ExhaustiveTable, build_table, enumerate_sets
from app.services.build_evaluator import EvaluationContext, MatchupResult, OpponentSpec
from app.services.item_rules import jack_of_all_trades_stacks
from app.services.rune_pages import effective_rune_pages


def test_stage_weight_presets():
    assert STAGE_WEIGHT_PRESETS["초반"] == (0.5, 0.3, 0.2)
    assert STAGE_WEIGHT_PRESETS["강한 초반"] == (0.6, 0.3, 0.1)
    assert STAGE_WEIGHT_PRESETS["후반"] == (0.2, 0.3, 0.5)
    assert resolve_stage_weights("보통", (1, 2, 3)) == pytest.approx({1: 1 / 3, 2: 1 / 3, 3: 1 / 3})


def test_stage_weights_keep_only_remaining_stages_and_sum_to_one():
    assert resolve_stage_weights("초반", (2, 3)) == pytest.approx({2: 0.6, 3: 0.4})
    assert resolve_stage_weights((2, 1, 1), (1, 2, 3)) == pytest.approx({1: 0.5, 2: 0.25, 3: 0.25})


@pytest.mark.parametrize("bad", ["아주 초반", (1, 2), (-1, 1, 1), (0, 0, 0)])
def test_invalid_stage_weights(bad):
    with pytest.raises(ValueError):
        resolve_stage_weights(bad, (1, 2, 3))


def test_opponent_weights_default_equal_and_fill_the_rest():
    assert resolve_opponent_weights([OpponentSpec("tank"), OpponentSpec("squishy")]) == pytest.approx((0.5, 0.5))
    assert resolve_opponent_weights([OpponentSpec("tank", 0.6), OpponentSpec("squishy"), OpponentSpec("bruiser")]) \
        == pytest.approx((0.6, 0.2, 0.2))
    assert resolve_opponent_weights([OpponentSpec("tank", 3), OpponentSpec("squishy", 1)]) == pytest.approx((0.75, 0.25))
    with pytest.raises(ValueError):
        resolve_opponent_weights([OpponentSpec("tank", 1.5), OpponentSpec("squishy")])
    with pytest.raises(ValueError):
        resolve_opponent_weights([])


def _matchup(type_id, kill, h25=1.0):
    return MatchupResult(type_id, type_id, 10, kill, h25, 0.0, 0.0)


def test_scorer_ratios_weights_and_unreached():
    norms = Normalizers({OBJECTIVE_KILL: {1: {"tank": 4.0, "squishy": 1.0}, 2: {"tank": 3.0, "squishy": 1.0}},
                         OBJECTIVE_HEALTH_25: {}})
    scorer = Scorer(norms, OBJECTIVE_KILL, [OpponentSpec("tank", 0.75), OpponentSpec("squishy", 0.25)], (1, 2), "보통")
    assert scorer.ratio(1, _matchup("tank", 8.0)) == pytest.approx(4.25 / 8.25)
    assert scorer.ratio(1, _matchup("tank", 4.0)) == pytest.approx(1.0)
    assert scorer.ratio(1, _matchup("tank", math.inf)) == 0  # 못 잡음 -> 최하위
    stage1 = scorer.stage_score(1, [_matchup("tank", 8.0), _matchup("squishy", 1.0)])
    assert stage1 == pytest.approx(0.75 * 4.25 / 8.25 + 0.25 * 1.0)
    stage2 = scorer.stage_score(2, [_matchup("tank", 3.0), _matchup("squishy", 2.0)])
    assert scorer.total({1: stage1, 2: stage2}) == pytest.approx((stage1 + stage2) / 2)


def test_normalizers_round_trip(tmp_path):
    norms = Normalizers({OBJECTIVE_KILL: {1: {"tank": 4.0}}, OBJECTIVE_HEALTH_25: {1: {"tank": 2.0}}}, "abc")
    path = tmp_path / "n.json"
    norms.save(path)
    loaded = Normalizers.load(path)
    assert loaded == norms and loaded.best(OBJECTIVE_HEALTH_25, 1, "tank") == 2.0
    assert not loaded.is_current


def test_fingerprint_is_stable():
    assert data_fingerprint() == data_fingerprint()
    assert len(data_fingerprint()) == 64


# --- 전수 평가 표 (작은 범위) -------------------------------------------------------------

SMALL_BOOTS = ["3006", "3009"]
SMALL_CORES = ["6672", "3031", "3036", "3033"]


@pytest.fixture(scope="module")
def small():
    keys = list(effective_rune_pages())
    jack = next(k for k in keys if "JackOfAllTrades" in k and "PressTheAttack" in k)
    page_keys = [keys[0], jack]
    return build_table(SMALL_BOOTS, SMALL_CORES, page_keys, processes=1), page_keys


def test_sets_follow_item_rules():
    sets = enumerate_sets(EvaluationContext(), SMALL_BOOTS, SMALL_CORES)
    assert len(sets[1]) == 2 * 4
    # 도미닉 + 필멸자(같은 계열)는 제외 -> C(4,2) - 1 = 5 조합
    assert len(sets[2]) == 2 * 5
    assert all(not {"3036", "3033"} <= set(c) for _, c in sets[3])


def test_small_table_matches_direct_evaluation(small):
    table, page_keys = small
    ctx = EvaluationContext()
    pages = effective_rune_pages()
    for stage in (1, 3):
        for i, (boots, cores) in enumerate(table.sets[stage]):
            for p, key in enumerate(page_keys):
                owned = ctx.stage_owned(boots, cores, stage, pages[key])
                for t, m in enumerate(ctx.stage_matchups(stage, owned, pages[key], ctx.default_opponents())):
                    assert table.times[stage][i, p, t, 0] == pytest.approx(m.kill_time, rel=1e-5)
                    assert table.times[stage][i, p, t, 1] == pytest.approx(m.health25_time, rel=1e-5)
                if stage == 3:
                    assert table.stacks[i, p] == jack_of_all_trades_stacks(owned)
                    assert table.haste[i, p] == pytest.approx(ctx.stage_ability_haste(3, owned, pages[key]), rel=1e-5)


def test_normalizers_are_the_minimum_times(small):
    table, _ = small
    norms = table.normalizers()
    for stage in (1, 2, 3):
        for t, type_id in enumerate(table.type_ids):
            assert norms.best(OBJECTIVE_KILL, stage, type_id) == pytest.approx(float(table.times[stage][:, :, t, 0].min()))


def test_table_round_trip(small, tmp_path):
    table, _ = small
    path = tmp_path / "t.npz"
    table.save(path)
    loaded = ExhaustiveTable.load(path)
    assert loaded.sets == table.sets and loaded.page_keys == table.page_keys
    assert np.array_equal(loaded.times[3], table.times[3]) and np.array_equal(loaded.stacks, table.stacks)
    assert loaded.fingerprint == table.fingerprint


def test_parallel_build_matches_single_process(small):
    table, page_keys = small
    parallel = build_table(SMALL_BOOTS, SMALL_CORES, page_keys, processes=2)
    for stage in (1, 2, 3):
        assert np.array_equal(parallel.times[stage], table.times[stage])


def test_zero_best_time_does_not_zero_everyone_else():
    # 3코어 물몸 25%처럼 기준 시간이 0초여도 다른 빌드가 0점이 되지 않음 (점수 계산용 보정 0.25초)
    from app.agent.scoring import SCORE_TIME_OFFSET, time_ratio

    assert SCORE_TIME_OFFSET == 0.25
    assert time_ratio(0.0, 0.0) == 1.0
    assert time_ratio(0.0, 0.4) == pytest.approx(0.25 / 0.65)
    assert time_ratio(1.0, math.inf) == 0
