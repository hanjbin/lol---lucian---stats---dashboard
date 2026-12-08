"""상대 체력 상태 테스트 (app/services/target_state.py)."""
import pytest

from app.models.item import Item
from app.services.target_state import (
    MAGIC_DAMAGE,
    PHYSICAL_DAMAGE,
    TRUE_DAMAGE,
    DefenseProfile,
    TargetState,
)

STEELCAPS = DefenseProfile(attack_damage_reduction=0.10)
DEATHS_DANCE = DefenseProfile(deferred_damage_ratio=0.30)
BOTH = DefenseProfile(attack_damage_reduction=0.10, deferred_damage_ratio=0.30)


def test_damage_without_defense_is_applied_immediately():
    target = TargetState(max_health=1000)
    target.take_damage(250, PHYSICAL_DAMAGE, is_attack=True)
    assert target.current_health == 750
    assert target.health_ratio == 0.75


def test_steelcaps_reduce_only_attack_damage():
    target = TargetState(max_health=1000, defense=STEELCAPS)
    result = target.take_damage(100, PHYSICAL_DAMAGE, is_attack=True)  # 평타 또는 평타의 아이템 추가 피해
    assert result.reduced == pytest.approx(10)
    target.take_damage(100, PHYSICAL_DAMAGE, is_attack=False)  # 스킬
    assert target.current_health == pytest.approx(1000 - 90 - 100)


def test_deaths_dance_defers_30_percent_over_3_seconds_evenly():
    target = TargetState(max_health=1000, defense=DEATHS_DANCE)
    result = target.take_damage(100, PHYSICAL_DAMAGE)
    assert (result.immediate, result.deferred) == (pytest.approx(70), pytest.approx(30))
    assert target.current_health == pytest.approx(930)
    assert target.pending_damage == pytest.approx(30)

    target.advance_to(1.5)
    assert target.current_health == pytest.approx(915)
    assert target.pending_damage == pytest.approx(15)
    target.advance_to(10)
    assert target.current_health == pytest.approx(900)
    assert target.pending_damage == pytest.approx(0)


def test_deaths_dance_does_not_defer_true_damage_but_defers_magic():
    target = TargetState(max_health=1000, defense=DEATHS_DANCE)
    assert target.take_damage(100, TRUE_DAMAGE).deferred == 0
    assert target.take_damage(100, MAGIC_DAMAGE).deferred == pytest.approx(30)


def test_steelcaps_apply_before_deaths_dance():
    target = TargetState(max_health=1000, defense=BOTH)
    result = target.take_damage(100, PHYSICAL_DAMAGE, is_attack=True)
    assert (result.reduced, result.immediate, result.deferred) == (
        pytest.approx(10), pytest.approx(63), pytest.approx(27))


def test_health_ratio_ignores_pending_deaths_dance_damage():
    target = TargetState(max_health=1000, defense=DEATHS_DANCE)
    target.take_damage(1000, PHYSICAL_DAMAGE)
    assert target.health_ratio == pytest.approx(0.3)  # 저장된 300은 아직 반영 안 함
    assert not target.is_dead


def test_advance_to_finds_exact_time_when_bleed_reaches_threshold():
    target = TargetState(max_health=1000, defense=DEATHS_DANCE)
    target.take_damage(1000, PHYSICAL_DAMAGE)  # 현재 300, 저장 300 -> 초당 100
    assert target.advance_to(5.0, stop_health=250) == pytest.approx(0.5)
    assert target.current_health == pytest.approx(250)
    # 이어서 진행해도 남은 저장 피해(250)가 그대로 들어감 -> 3초에 체력 0
    assert target.advance_to(5.0, stop_health=0) == pytest.approx(3.0)


def test_overlapping_bleeds_add_their_rates():
    target = TargetState(max_health=1000, defense=DEATHS_DANCE)
    target.take_damage(100, PHYSICAL_DAMAGE)  # 저장 30, t=0~3 (초당 10)
    target.advance_to(1.0)
    target.take_damage(100, PHYSICAL_DAMAGE)  # 저장 30, t=1~4 (초당 10)
    target.advance_to(2.0)
    assert target.current_health == pytest.approx(1000 - 140 - 10 - 20)


def test_execute_uses_current_health_and_inclusive_threshold():
    target = TargetState(max_health=1000)
    target.take_damage(940)
    assert target.execute_if_at_or_below(0.05) == 0  # 6%
    target.take_damage(10)
    assert target.execute_if_at_or_below(0.05) == pytest.approx(50)  # 정확히 5% -> 처형 (CLAUDE.md "5% 이하")
    assert target.is_dead


def test_execute_ignores_pending_damage():
    target = TargetState(max_health=1000, defense=DEATHS_DANCE)
    target.take_damage(1300)  # 즉시 910, 저장 390
    assert target.current_health == pytest.approx(90)  # 9%: 저장 피해를 빼면 처형 대상이 아님
    assert target.execute_if_at_or_below(0.05) == 0


def test_time_cannot_go_backwards():
    target = TargetState(max_health=1000)
    target.advance_to(2.0)
    with pytest.raises(ValueError):
        target.advance_to(1.0)


def test_defense_profile_from_opponent_items():
    items = Item.load_all()
    profile = DefenseProfile.from_items([items["3047"], items["6333"]])
    assert profile == DefenseProfile(attack_damage_reduction=0.10, deferred_damage_ratio=0.30, deferred_duration=3)
    ranged = DefenseProfile.from_items([items["6333"]], is_ranged=True)
    assert ranged.deferred_damage_ratio == 0.10
    assert DefenseProfile.from_items([items["3031"]]) == DefenseProfile()
