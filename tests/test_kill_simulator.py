"""처치 시간 시뮬레이션 테스트 (app/services/kill_simulator.py)."""
import pytest

from app.models.item import Item, ItemBuild
from app.models.opponent import Opponent
from app.models.rune import RuneTree
from app.models.skill import ChampionKit
from app.services.combo_calculator import dps_combo
from app.services.damage_calculator import CombinedStats
from app.services.kill_simulator import (
    DEATHS_DANCE_ACTION,
    EXECUTE_ACTION,
    OBJECTIVE_HEALTH_25,
    OBJECTIVE_KILL,
    KillTarget,
    simulate_kill,
    ultimate_damage,
)
from app.services.target_state import DefenseProfile
from tests.test_rune import make_page

LEVEL = 18
ARMOR = 60.0
MR = 40.0


@pytest.fixture
def kit():
    return ChampionKit.load()


def _stats():
    # 공격력 100, 공속 1.0 -> 평타 t=0,1,2,... (아이템 스탯은 넣지 않고 고유 효과만 비교)
    return CombinedStats(
        attack_damage=100.0, bonus_attack_damage=0.0, attack_speed=1.0, crit_chance=0.0,
        life_steal_percent=0.0, ability_haste=0.0, max_health=2000.0,
    )


def _build(*item_ids):
    items = Item.load_all()
    build = ItemBuild()
    for item_id in item_ids:
        build.add(items[item_id])
    return build


def _target(max_health=2500.0, defense=DefenseProfile(), bonus_health=0.0):
    return KillTarget(max_health=max_health, armor=ARMOR, magic_resist=MR, bonus_health=bonus_health, defense=defense)


def _opponent_like(max_health):
    """같은 방어력/마저/체력의 Opponent (기존 dps_combo와 비교용)."""
    return Opponent(id="t", name="t", health=max_health, health_per_level=0.0, armor=ARMOR, armor_per_level=0.0,
                    magic_resist=MR, magic_resist_per_level=0.0)


def _events(result, action):
    return [e for e in result.events if e.action == action]


def test_kill_time_matches_cumulative_dps_combo_damage_without_health_effects(kit):
    # 체력에 따라 달라지는 효과가 없으면, 기존 DPS 콤보의 누적 피해가 체력을 넘는 첫 시각과 같아야 함
    max_health = 1500.0
    combo = dps_combo(kit, LEVEL, _stats(), _opponent_like(max_health), 1, duration=30.0)
    total, expected = 0.0, None
    for event in combo.events:
        total += event.damage
        if total >= max_health:
            expected = event.time
            break

    result = simulate_kill(kit, LEVEL, _stats(), _target(max_health), cast_timing=False)
    assert result.reached
    assert result.time == pytest.approx(expected)
    assert result.remaining_health <= 0


def test_cast_timing_delays_damage_and_the_kill(kit):
    timed = simulate_kill(kit, LEVEL, _stats(), _target(1500.0))
    instant = simulate_kill(kit, LEVEL, _stats(), _target(1500.0), cast_timing=False)
    assert timed.time > instant.time
    # 첫 피해: E 돌진(200/1350초) + 평타 선딜(0.15 / 공속 1.0)
    assert timed.events[0].time == pytest.approx(200 / 1350 + 0.15)
    assert all(e.time > 0 for e in timed.events)


def test_health_25_is_reached_before_kill(kit):
    kill = simulate_kill(kit, LEVEL, _stats(), _target(), objective=OBJECTIVE_KILL)
    quarter = simulate_kill(kit, LEVEL, _stats(), _target(), objective=OBJECTIVE_HEALTH_25)
    assert quarter.time < kill.time
    assert quarter.remaining_health_ratio <= 0.25
    assert _events(quarter, "평타")[-1].time <= quarter.time


def test_r_is_not_used_but_reported_separately(kit):
    result = simulate_kill(kit, LEVEL, _stats(), _target())
    assert not _events(result, "R")
    assert result.ultimate_damage > 0
    assert result.ultimate_damage == pytest.approx(ultimate_damage(kit, LEVEL, _stats(), _target()))
    assert result.ultimate_damage_ratio == pytest.approx(result.ultimate_damage / 2500)
    # 5레벨은 R을 배우기 전 (스킬 순서상 6레벨에 R)
    assert simulate_kill(kit, 5, _stats(), _target()).ultimate_damage == 0


def test_unreachable_target_reports_not_reached(kit):
    result = simulate_kill(kit, LEVEL, _stats(), _target(max_health=100000), max_time=5.0)
    assert not result.reached
    assert result.time is None
    assert 0 < result.remaining_health_ratio < 1


def test_unknown_objective_is_rejected(kit):
    with pytest.raises(ValueError):
        simulate_kill(kit, LEVEL, _stats(), _target(), objective="health_50")


def test_steelcaps_reduce_attacks_and_item_on_hit_but_not_abilities(kit):
    plain = simulate_kill(kit, LEVEL, _stats(), _target(), item_build=_build("6672"))
    caps = simulate_kill(kit, LEVEL, _stats(), _target(defense=DefenseProfile(attack_damage_reduction=0.10)),
                         item_build=_build("6672"))
    assert _events(caps, "Q")[0].damage == pytest.approx(_events(plain, "Q")[0].damage)
    assert _events(caps, "평타 (패시브 2연발)")[0].damage == pytest.approx(
        _events(plain, "평타 (패시브 2연발)")[0].damage * 0.9)
    # 크라켄 첫 발동은 둘 다 같은 시각 -> 잃은 체력이 달라 정확히 0.9배는 아니지만 감소는 해야 함
    assert _events(caps, "크라켄 학살자")[0].damage < _events(plain, "크라켄 학살자")[0].damage
    assert caps.time > plain.time


def test_deaths_dance_slows_the_kill_and_bleeds_between_actions(kit):
    plain = simulate_kill(kit, LEVEL, _stats(), _target())
    dance = simulate_kill(kit, LEVEL, _stats(), _target(defense=DefenseProfile(deferred_damage_ratio=0.30)))
    # 저장 피해는 3초 안에 다 들어오므로 같은 평타에서 처치될 수도 있음 -> 늦거나 같고, 초과 피해가 더 적다
    assert dance.time >= plain.time
    assert dance.remaining_health > plain.remaining_health
    bleeds = _events(dance, DEATHS_DANCE_ACTION)
    assert bleeds and all(b.damage > 0 for b in bleeds)


def test_deaths_dance_bleed_can_land_the_kill_between_attacks(kit):
    # 저장 피해만으로 25%에 닿는 경우 처치 시각이 행동 시각(정수 초) 사이에 놓일 수 있음
    times = []
    for max_health in range(1500, 2600, 25):
        result = simulate_kill(kit, LEVEL, _stats(), _target(max_health, DefenseProfile(deferred_damage_ratio=0.30)),
                               objective=OBJECTIVE_HEALTH_25)
        if result.events[-1].action == DEATHS_DANCE_ACTION:
            times.append(result.time)
    assert times, "저장 피해로 목표에 닿는 경우가 하나도 없음"
    assert any(abs(t - round(t)) > 1e-6 for t in times)


def test_kraken_grows_as_the_target_loses_health(kit):
    result = simulate_kill(kit, LEVEL, _stats(), _target(max_health=4000), item_build=_build("6672"))
    procs = [e.damage for e in _events(result, "크라켄 학살자")]
    assert len(procs) >= 3
    assert procs == sorted(procs) and procs[-1] > procs[0]


def test_ruined_king_shrinks_as_the_target_loses_health(kit):
    result = simulate_kill(kit, LEVEL, _stats(), _target(max_health=4000), item_build=_build("3153"))
    procs = [e.damage for e in _events(result, "안개의 검 (몰락한 왕의 검)")]
    assert procs == sorted(procs, reverse=True) and procs[-1] < procs[0]
    # 2연발의 두 번째 탄환은 첫 탄환 피해가 들어간 뒤의 체력으로 계산 -> 같은 시각 두 값 중 뒤가 더 작음
    first_time = _events(result, "안개의 검 (몰락한 왕의 검)")[0].time
    first_volley = [e.damage for e in _events(result, "안개의 검 (몰락한 왕의 검)") if e.time == first_time]
    assert len(first_volley) == 2 and first_volley[1] < first_volley[0]


def test_collector_executes_below_5_percent(kit):
    plain = simulate_kill(kit, LEVEL, _stats(), _target())
    collector = simulate_kill(kit, LEVEL, _stats(), _target(), item_build=_build("6676"))
    (execute,) = _events(collector, EXECUTE_ACTION)
    assert 0 < execute.damage < 0.05 * 2500
    assert execute.health_after == 0
    assert collector.time <= plain.time


def test_collector_does_not_matter_for_the_25_percent_objective(kit):
    plain = simulate_kill(kit, LEVEL, _stats(), _target(), objective=OBJECTIVE_HEALTH_25)
    collector = simulate_kill(kit, LEVEL, _stats(), _target(), item_build=_build("6676"), objective=OBJECTIVE_HEALTH_25)
    assert collector.time == pytest.approx(plain.time)
    assert not _events(collector, EXECUTE_ACTION)


def test_coup_de_grace_turns_on_only_below_40_percent(kit):
    page = make_page(RuneTree.load_all(), "Precision", "PressTheAttack", ["Triumph", "LegendHaste", "CoupDeGrace"],
                     "Inspiration", ["MagicalFootwear", "BiscuitDelivery"])
    plain = simulate_kill(kit, LEVEL, _stats(), _target(max_health=4000))
    coup = simulate_kill(kit, LEVEL, _stats(), _target(max_health=4000), rune_page=page)
    # 집중 공격 발동(3번째 탄환) 전 첫 평타는 같고, 체력 40% 미만에서 들어간 평타는 8% 더 강함 (집중 공격 8% 포함)
    assert _events(coup, "평타 (패시브 2연발)")[0].damage == pytest.approx(
        _events(plain, "평타 (패시브 2연발)")[0].damage)
    late = [e for e in _events(coup, "평타") if e.health_after + e.damage < 0.4 * 4000]
    late_plain = {e.time: e.damage for e in _events(plain, "평타")}
    matched = [e for e in late if e.time in late_plain]
    assert matched
    assert matched[0].damage == pytest.approx(late_plain[matched[0].time] * 1.08 * 1.08)


def test_giant_slayer_amp_is_applied_to_health(kit):
    plain = simulate_kill(kit, LEVEL, _stats(), _target(bonus_health=1000))
    dominik = simulate_kill(kit, LEVEL, _stats(), _target(bonus_health=1000), item_build=_build("3036"))
    assert _events(dominik, "Q")[0].damage == pytest.approx(_events(plain, "Q")[0].damage * 1.10)


# --- 시뮬레이션 1회로 처치·25% 함께 계산 ----------------------------------------------------------

from app.models.opponent import OpponentType  # noqa: E402
from app.services.kill_simulator import DEFAULT_MAX_TIME, simulate_kill_times  # noqa: E402

EQUIVALENCE_BUILDS = [(), ("6672",), ("3153",), ("6676",), ("6672", "3153", "6676"), ("3161", "3036")]


@pytest.mark.parametrize("item_ids", EQUIVALENCE_BUILDS)
def test_one_run_matches_separate_runs_for_every_opponent_type(kit, item_ids):
    items = Item.load_all()
    page = make_page(RuneTree.load_all(), "Precision", "PressTheAttack", ["Triumph", "LegendHaste", "CoupDeGrace"],
                     "Inspiration", ["MagicalFootwear", "BiscuitDelivery"])
    for opponent_type in OpponentType.load_all().values():
        for cores in (1, 3):
            target = KillTarget.from_opponent_type(opponent_type, cores, items)
            build = _build(*item_ids)
            both = simulate_kill_times(kit, LEVEL, _stats(), target, page, build)
            kill = simulate_kill(kit, LEVEL, _stats(), target, page, build, OBJECTIVE_KILL)
            quarter = simulate_kill(kit, LEVEL, _stats(), target, page, build, OBJECTIVE_HEALTH_25)
            assert both.kill_time == pytest.approx(kill.time)
            assert both.health25_time == pytest.approx(quarter.time)
            assert both.ultimate_damage == pytest.approx(kill.ultimate_damage)


def test_one_run_catches_25_percent_crossed_by_deaths_dance_bleed(kit):
    # 저장 피해로 25%를 지나는 경우(행동 시각 사이)도 따로 돌린 결과와 같아야 함
    found = False
    for max_health in range(1500, 2600, 25):
        target = _target(max_health, DefenseProfile(deferred_damage_ratio=0.30))
        quarter = simulate_kill(kit, LEVEL, _stats(), target, objective=OBJECTIVE_HEALTH_25)
        both = simulate_kill_times(kit, LEVEL, _stats(), target)
        assert both.health25_time == pytest.approx(quarter.time)
        found |= quarter.events[-1].action == DEATHS_DANCE_ACTION
    assert found


def test_events_are_skipped_unless_requested(kit):
    quiet = simulate_kill_times(kit, LEVEL, _stats(), _target())
    loud = simulate_kill_times(kit, LEVEL, _stats(), _target(), record_events=True)
    assert quiet.events == () and loud.events
    assert (quiet.kill_time, quiet.health25_time) == (loud.kill_time, loud.health25_time)


def test_max_time_is_60_seconds_and_unreached_is_none(kit):
    assert DEFAULT_MAX_TIME == 60.0
    result = simulate_kill_times(kit, LEVEL, _stats(), _target(max_health=10**6))
    assert result.max_time == 60.0
    assert result.kill_time is None and not result.kill_reached
    assert result.health25_time is None and not result.health25_reached
