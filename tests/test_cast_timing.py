"""시전 시간·평타 선딜·E 돌진 반영 옵션 테스트 (app/services/cast_timing.py, run_dps_rotation(timing=...))."""
import pytest

from app.models.opponent import Opponent
from app.models.skill import ChampionKit
from app.services.cast_timing import CastTiming
from app.services.combo_calculator import AUTO_ATTACK, EMPOWERED_AUTO_ATTACK, _ComboSimulator, dps_combo, run_dps_rotation
from app.services.damage_calculator import CombinedStats

LEVEL = 18


@pytest.fixture(scope="module")
def timing():
    return CastTiming.load()


@pytest.fixture(scope="module")
def kit():
    return ChampionKit.load()


def _stats(attack_speed=1.0, ability_haste=0.0):
    return CombinedStats(attack_damage=100.0, bonus_attack_damage=0.0, attack_speed=attack_speed, crit_chance=0.0,
                         life_steal_percent=0.0, ability_haste=ability_haste)


def _sim(kit, stats):
    return _ComboSimulator(kit, LEVEL, stats, 50.0, 40.0, 2000.0, None, 1.0, None, timed=True)


def _events(sim, *actions):
    return [e for e in sim.events if e.action in actions]


def test_values_from_the_wiki(timing):
    assert timing.windup(1.0) == pytest.approx(0.15)  # 선딜 비율 0.3 + (-0.15)
    assert timing.windup(2.0) == pytest.approx(0.075)
    assert timing.cast_time("Q", 1) == pytest.approx(0.4)
    assert timing.cast_time("Q", 18) == pytest.approx(0.25)
    assert [round(timing.cast_time("Q", lv), 2) for lv in (9, 11, 13)] == [0.33, 0.31, 0.29]
    assert timing.cast_time("W", 9) == 0.25
    assert timing.cast_time("E", 9) == 0.0
    assert timing.e_dash_time == pytest.approx(200 / 1350)


def test_opener_timeline_with_cast_times(kit, timing):
    sim = _sim(kit, _stats())
    run_dps_rotation(sim, 2.5, timing=timing)
    dash, windup, q, w = 200 / 1350, 0.15, 0.25, 0.25
    times = [(round(e.time, 4), e.action) for e in sim.events]
    first = dash + windup  # E 돌진이 끝난 뒤 선딜
    assert times[:6] == [
        (0.0, "E"),
        (round(first, 4), EMPOWERED_AUTO_ATTACK),
        (round(first + q, 4), "Q"),  # 평타가 들어간 뒤 Q 시전
        (round(dash + 1.0 + windup, 4), EMPOWERED_AUTO_ATTACK),  # 평타 타이머(1초)가 시전보다 김
        (round(dash + 1.0 + windup + w, 4), "W"),
        (round(dash + 2.0 + windup, 4), EMPOWERED_AUTO_ATTACK),
    ]


def test_no_attack_lands_during_a_dash_and_q_can_be_cast_while_dashing(kit, timing):
    sim = _sim(kit, _stats(attack_speed=1.5, ability_haste=10000))  # 쿨타임이 거의 0: E와 Q가 동시에 준비됨
    run_dps_rotation(sim, 10.0, timing=timing)
    dash = timing.e_dash_time
    e_times = [e.time for e in _events(sim, "E")]
    attacks = [e.time for e in _events(sim, AUTO_ATTACK, EMPOWERED_AUTO_ATTACK)]
    assert len(e_times) >= 3
    for t in e_times:
        assert not any(t < a < t + dash for a in attacks)
    q_after_e = [q.time for q in _events(sim, "Q") if any(abs(q.time - (t + timing.cast_time("Q", LEVEL))) < 1e-9
                                                          for t in e_times)]
    assert q_after_e  # E 직후(돌진 중) 시전한 Q


def test_actions_never_overlap(kit, timing):
    sim = _sim(kit, _stats(attack_speed=2.0, ability_haste=100))
    run_dps_rotation(sim, 8.0, timing=timing)
    main = [e for e in sim.events if e.action in ("Q", "W", AUTO_ATTACK, EMPOWERED_AUTO_ATTACK)]
    for a, b in zip(main, main[1:]):
        assert b.time > a.time  # 같은 순간에 두 행동이 겹치지 않음
    assert all(e.time > 0 for e in main)


def test_option_is_off_by_default_so_project1_results_are_unchanged(kit):
    opponent = Opponent.load_by_id("generic_squishy")
    sim = _ComboSimulator(kit, LEVEL, _stats(), opponent.armor_at_level(LEVEL), opponent.magic_resist_at_level(LEVEL),
                          opponent.health_at_level(LEVEL), None, 1.0, None, timed=True)
    run_dps_rotation(sim, 5.0)
    legacy = dps_combo(kit, LEVEL, _stats(), opponent, LEVEL)
    assert tuple(sim.events) == legacy.events
    assert legacy.events[0].time == 0.0 and legacy.events[1].time == 0.0  # 기존 가정: 시간 0
