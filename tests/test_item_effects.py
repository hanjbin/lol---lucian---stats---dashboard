import pytest

from app.models.item import Item, ItemBuild
from app.models.opponent import Opponent
from app.models.rune import RuneTree
from app.models.skill import ChampionKit
from app.services.combo_calculator import burst_combo, dps_combo
from app.services.damage_calculator import CombinedStats
from app.services.rune_effects import level_scaled
from tests.test_rune import make_page

LEVEL = 18


@pytest.fixture
def kit():
    return ChampionKit.load()


@pytest.fixture
def opponent():
    return Opponent.load_by_id("generic_squishy")


@pytest.fixture
def armor_factor(opponent):
    return 100 / (100 + opponent.armor_at_level(LEVEL))


def _stats(ability_haste=0.0, max_health=2000.0):
    # 기본 공격력 100 (추가 공격력 0), 공속 1.0 -> 평타 t=0,1,2,3,4
    return CombinedStats(
        attack_damage=100.0,
        bonus_attack_damage=0.0,
        attack_speed=1.0,
        crit_chance=0.0,
        life_steal_percent=0.0,
        ability_haste=ability_haste,
        max_health=max_health,
    )


def _build(*item_ids):
    items = Item.load_all()
    build = ItemBuild()
    for item_id in item_ids:
        build.add(items[item_id])
    return build


def _procs(result, name):
    return [(e.time, e.damage) for e in result.events if e.action == name]


def test_opponent_health_grows_with_level(opponent):
    assert opponent.health_at_level(1) == 630
    assert opponent.health_at_level(18) == pytest.approx(630 + 105 * 17)


def test_items_without_combo_passive_do_not_change_combos(kit, opponent):
    base = dps_combo(kit, LEVEL, _stats(), opponent, LEVEL)
    result = dps_combo(kit, LEVEL, _stats(), opponent, LEVEL, item_build=_build("3031", "3072", "3085"))
    assert result.total_damage == pytest.approx(base.total_damage)


def test_kraken_slayer_procs_every_third_shot(kit, opponent, armor_factor):
    result = dps_combo(kit, LEVEL, _stats(), opponent, LEVEL, item_build=_build("6672"))

    # 탄환: t0(2발) t1(2발) t2(2발) t3(1발) t4(1발) -> 3번째(t1), 6번째(t2) 탄환에서 발동
    assert _procs(result, "크라켄 학살자") == [
        (1.0, pytest.approx(160 * armor_factor)),
        (2.0, pytest.approx(160 * armor_factor)),
    ]


def test_kraken_slayer_scales_with_target_missing_health(kit, opponent, armor_factor):
    result = burst_combo(
        kit, LEVEL, _stats(), opponent, LEVEL, target_health_ratio=0.2, item_build=_build("6672")
    )
    # 잃은 체력 80% -> 0.75 × 0.8 = 60% 증가
    damage = _procs(result, "크라켄 학살자")[0][1]
    assert damage == pytest.approx(160 * 1.6 * armor_factor)


def test_spellblade_triggers_after_skill_with_cooldown(kit, opponent, armor_factor):
    # 기본 쿨타임: E(t=0)로 충전 -> 평타0 첫 탄환에서 발동, 1.5초 대기시간 중 Q(t=0)·W(t=1)는 충전 못 함
    result = dps_combo(kit, LEVEL, _stats(), opponent, LEVEL, item_build=_build("3078"))
    assert _procs(result, "주문검 (삼위일체)") == [(0.0, pytest.approx(200 * armor_factor))]

    # 스킬 가속 100 -> Q가 t=2.5에 다시 사용돼 주문검 충전, t=3 평타에서 한 번 더 발동
    hasted = dps_combo(kit, LEVEL, _stats(ability_haste=100), opponent, LEVEL, item_build=_build("3078"))
    assert [t for t, _ in _procs(hasted, "주문검 (삼위일체)")] == [0.0, 3.0]


def test_spellblade_once_in_burst_combo(kit, opponent):
    result = burst_combo(kit, LEVEL, _stats(), opponent, LEVEL, item_build=_build("3078"))
    assert len(_procs(result, "주문검 (삼위일체)")) == 1


def test_hullbreaker_procs_on_fifth_shot(kit, opponent, armor_factor):
    result = dps_combo(kit, LEVEL, _stats(), opponent, LEVEL, item_build=_build("3181"))

    # 5번째 탄환 = t2 평타의 첫 발. 기본 공격력 84% + 루시안 자신의 최대 체력(2000) 3.5%
    raw = 0.84 * 100 + 0.035 * 2000
    assert _procs(result, "선체파괴자") == [(2.0, pytest.approx(raw * armor_factor))]


def test_hullbreaker_ignores_target_health(kit, opponent):
    low = dps_combo(kit, LEVEL, _stats(), opponent, LEVEL, item_build=_build("3181"), target_bonus_health=0)
    high = dps_combo(kit, LEVEL, _stats(), opponent, LEVEL, item_build=_build("3181"), target_bonus_health=3000)
    assert _procs(low, "선체파괴자") == _procs(high, "선체파괴자")


def test_hullbreaker_scales_with_lucian_max_health(kit, opponent, armor_factor):
    small = dps_combo(kit, LEVEL, _stats(max_health=1000), opponent, LEVEL, item_build=_build("3181"))
    big = dps_combo(kit, LEVEL, _stats(max_health=3000), opponent, LEVEL, item_build=_build("3181"))
    diff = _procs(big, "선체파괴자")[0][1] - _procs(small, "선체파괴자")[0][1]
    assert diff == pytest.approx(0.035 * 2000 * armor_factor)


def test_item_procs_are_amplified_by_press_the_attack_after_it_procs(kit, opponent, armor_factor):
    page = make_page(
        RuneTree.load_all(), "Precision", "PressTheAttack", ["Triumph", "LegendHaste", "CoupDeGrace"],
        "Inspiration", ["MagicalFootwear", "BiscuitDelivery"],
    )
    result = dps_combo(kit, LEVEL, _stats(), opponent, LEVEL, rune_page=page, item_build=_build("6672"))

    # 크라켄(t1)은 집중 공격과 같은 탄환에서 발동 -> 집중 공격 발동 전이라 증폭 없음, t2는 8% 증폭
    assert _procs(result, "크라켄 학살자") == [
        (1.0, pytest.approx(160 * armor_factor)),
        (2.0, pytest.approx(160 * 1.08 * armor_factor)),
    ]


# ---------------------------------------------------------------------------
# 치명타 아이템 고유 효과
# ---------------------------------------------------------------------------
from dataclasses import replace  # noqa: E402

from app.models.champion import Champion  # noqa: E402
from app.services.damage_calculator import combine_stats, expected_auto_attack_damage  # noqa: E402
from app.services.mitigation import effective_armor  # noqa: E402


def _crit_stats(crit_chance):
    return replace(_stats(), crit_chance=crit_chance)


def test_effective_armor_applies_percent_then_flat_and_never_below_zero():
    assert effective_armor(100, 0.35, 10) == pytest.approx(55)
    assert effective_armor(5, 0.0, 10) == 0
    assert effective_armor(-10, 0.35, 10) == -10  # 관통은 음수 방어력에 효과 없음


def test_combine_stats_reads_armor_pen_and_lethality_from_items():
    stats = combine_stats(Champion.load("Lucian").stats_at_level(LEVEL), _build("3036", "6676"))
    assert stats.armor_pen_percent == 0.35
    assert stats.lethality == 10


def test_armor_pen_raises_auto_attack_damage(opponent):
    armor = opponent.armor_at_level(LEVEL)
    pen = replace(_stats(), armor_pen_percent=0.35, lethality=10)
    expected = 100 * 100 / (100 + armor * 0.65 - 10)
    assert expected_auto_attack_damage(pen, opponent, LEVEL) == pytest.approx(expected)


@pytest.mark.parametrize("pair", [("3078", "3508"), ("3036", "3033")])
def test_same_unique_group_items_cannot_be_combined(pair):
    with pytest.raises(ValueError):
        _build(*pair)


def test_energized_items_proc_once_on_first_attack_as_magic_damage(kit, opponent):
    mr_factor = 100 / (100 + opponent.magic_resist_at_level(LEVEL))
    result = dps_combo(kit, LEVEL, _stats(), opponent, LEVEL, item_build=_build("3095", "3094"))
    assert _procs(result, "스톰레이저 (충전 공격)") == [(0.0, pytest.approx(100 * mr_factor))]
    assert _procs(result, "래피드파이어 대포 (충전 공격)") == [(0.0, pytest.approx(40 * mr_factor))]


def test_essence_reaver_spellblade_scales_with_crit_chance(kit, opponent, armor_factor):
    result = burst_combo(kit, LEVEL, _crit_stats(0.5), opponent, LEVEL, item_build=_build("3508"))
    # 기본 공격력 125% + 치명타 확률 50% × 50% = 150%
    assert _procs(result, "주문검 (정수 약탈자)") == [(None, pytest.approx(150 * armor_factor))]


def test_navori_reduces_remaining_basic_ability_cooldowns(kit, opponent):
    def casts(result):
        return [e.time for e in result.events if e.action in ("Q", "W", "E")]

    base = dps_combo(kit, LEVEL, _stats(), opponent, LEVEL)
    navori = dps_combo(kit, LEVEL, _stats(), opponent, LEVEL, item_build=_build("6675"))
    assert len(casts(navori)) > len(casts(base))
    assert navori.total_damage > base.total_damage


def test_fiendhunter_empowers_attacks_after_ultimate(kit, opponent, armor_factor):
    base = burst_combo(kit, LEVEL, _stats(), opponent, LEVEL)
    bolts = burst_combo(kit, LEVEL, _stats(), opponent, LEVEL, item_build=_build("2512"))
    # R 이후 마지막 평타(2연발)만 강화: 치명타 0%면 강제 치명타 60% 추가 피해
    assert bolts.events[-1].damage == pytest.approx(base.events[-1].damage * 1.6)
    assert bolts.events[1].damage == pytest.approx(base.events[1].damage)  # R 전 평타는 그대로

    crit = burst_combo(kit, LEVEL, _crit_stats(0.5), opponent, LEVEL, item_build=_build("2512"))
    true_damage = _procs(crit, "악마사냥꾼의 화살 (개시 사격) 고정 피해")
    # 탄환 2발(100% + 60%) × 치명타 확률 0.5 × 치명타 배율 2 × 15%
    assert true_damage == [(None, pytest.approx(100 * 1.6 * 0.5 * 2 * 0.15))]


def test_fiendhunter_does_nothing_without_ultimate(kit, opponent):
    base = dps_combo(kit, LEVEL, _stats(), opponent, LEVEL)
    bolts = dps_combo(kit, LEVEL, _stats(), opponent, LEVEL, item_build=_build("2512"))
    assert bolts.total_damage == pytest.approx(base.total_damage)


def test_hexoptics_amplifies_basic_attacks_only(kit, opponent):
    base = burst_combo(kit, LEVEL, _stats(), opponent, LEVEL)
    hex_ = burst_combo(kit, LEVEL, _stats(), opponent, LEVEL, item_build=_build("2523"))
    for b, h in zip(base.events, hex_.events):
        expected = 1.1 if b.action.startswith("평타") else 1.0
        assert h.damage == pytest.approx(b.damage * expected)


@pytest.mark.parametrize("bonus_health, amp", [(0, 1.0), (1000, 1.10), (3000, 1.15)])
def test_giant_slayer_scales_with_target_bonus_health(kit, opponent, bonus_health, amp):
    base = burst_combo(kit, LEVEL, _stats(), opponent, LEVEL, item_build=_build("3036"))
    result = burst_combo(
        kit, LEVEL, _stats(), opponent, LEVEL, item_build=_build("3036"), target_bonus_health=bonus_health
    )
    assert result.total_damage == pytest.approx(base.total_damage * amp)


def test_collector_executes_when_target_left_below_five_percent(kit, opponent):
    max_health = opponent.health_at_level(LEVEL)
    total = burst_combo(kit, LEVEL, _stats(), opponent, LEVEL, item_build=_build("6676")).total_damage

    # 콤보 후 최대 체력의 3%가 남도록 현재 체력 설정 -> 남은 체력만큼 처형
    ratio = (total + 0.03 * max_health) / max_health
    result = burst_combo(
        kit, LEVEL, _stats(), opponent, LEVEL, target_health_ratio=ratio, item_build=_build("6676")
    )
    assert _procs(result, "징수의 총 (처형)") == [(None, pytest.approx(0.03 * max_health))]
    assert result.total_damage == pytest.approx(ratio * max_health)


def test_collector_does_not_execute_healthy_target(kit, opponent):
    result = burst_combo(kit, LEVEL, _stats(), opponent, LEVEL, item_build=_build("6676"))
    assert _procs(result, "징수의 총 (처형)") == []


@pytest.mark.parametrize("level, expected", [(1, 120), (8, 120), (9, 124), (13, 140), (18, 160)])
def test_kraken_damage_is_flat_until_level_8_then_linear(level, expected):
    # LoL 위키 V26.23: 원거리 0.8 × (150, 레벨 9~18에 레벨당 +5) -> 1~8레벨 120, 18레벨 160
    p = Item.load_all()["6672"].passive
    assert level_scaled(p["damage"], level, p["damage_flat_until_level"]) == pytest.approx(expected)


# --- 16.23.1 추가 아이템 고유 효과 (LoL 위키 V26.23 원거리 수치) ---------------------------------

from app.services.item_effects import ItemCombat, passive_stat_bonus, total_move_speed  # noqa: E402
from app.services.item_rules import jack_of_all_trades_stat_types  # noqa: E402


@pytest.mark.parametrize("ratio", [1.0, 0.5])
def test_ruined_king_procs_on_every_shot_from_current_health(kit, opponent, armor_factor, ratio):
    result = dps_combo(kit, LEVEL, _stats(), opponent, LEVEL, target_health_ratio=ratio, item_build=_build("3153"))
    current = ratio * opponent.health_at_level(LEVEL)
    procs = _procs(result, "안개의 검 (몰락한 왕의 검)")
    # 행동별로 합산: t0~t2는 패시브 2연발(2발), t3·t4는 1발
    assert [t for t, _ in procs] == [0.0, 1.0, 2.0, 3.0, 4.0]
    per_shot = 0.06 * current * armor_factor
    assert [d for _, d in procs] == [pytest.approx(per_shot * n) for n in (2, 2, 2, 1, 1)]


def test_shojin_stacks_once_per_damaging_cast_and_expires():
    combat = ItemCombat(_build("3161"), LEVEL, _stats(), 1.0, 2000.0)
    assert combat.ability_damage_multiplier(0.0) == 1.0
    for t in (0.0, 1.0, 2.0):
        combat.on_ability_damage(t)
    assert combat.ability_damage_multiplier(2.0) == pytest.approx(1.09)
    assert combat.passive_shot_multiplier(2.0) == pytest.approx(1.09)
    for t in (3.0, 4.0):
        combat.on_ability_damage(t)
    assert combat.ability_damage_multiplier(4.0) == pytest.approx(1.12)  # 최대 4스택
    assert combat.ability_damage_multiplier(10.0) == pytest.approx(1.12)  # 마지막 스택 후 6초까지 유지
    assert combat.ability_damage_multiplier(10.1) == 1.0


def test_shojin_amplifies_later_abilities_and_only_the_second_passive_shot(kit, opponent):
    plain = dps_combo(kit, LEVEL, _stats(), opponent, LEVEL)
    shojin = dps_combo(kit, LEVEL, _stats(), opponent, LEVEL, item_build=_build("3161"))

    def first(result, action):
        return next(e for e in result.events if e.action == action)

    # Q(t0)는 시전 전 스택 0 -> 증폭 없음, W(t1)는 Q 스택 1개 -> 3%
    assert first(shojin, "Q").damage == pytest.approx(first(plain, "Q").damage)
    assert first(shojin, "W").damage == pytest.approx(first(plain, "W").damage * 1.03)
    # t1 평타(2연발)는 두 번째 탄환만 3% 증폭
    shot = 100 * armor_factor_of(opponent)
    second = shot * kit.passive_second_shot_ratio(LEVEL)
    t1_plain = [e for e in plain.events if e.time == 1.0 and e.action.startswith("평타")][0].damage
    t1_shojin = [e for e in shojin.events if e.time == 1.0 and e.action.startswith("평타")][0].damage
    assert t1_plain == pytest.approx(shot + second)
    assert t1_shojin == pytest.approx(shot + second * 1.03)


def armor_factor_of(opponent):
    armor = opponent.armor_at_level(LEVEL)
    return 100 / (100 + armor)


def test_basic_ability_haste_applies_only_to_basic_abilities():
    stats = replace(_stats(ability_haste=10), basic_ability_haste=25)
    assert stats.cooldown_haste("Q") == 35
    assert stats.cooldown_haste("E") == 35
    assert stats.cooldown_haste("R") == 10


def test_shojin_basic_haste_is_not_a_jack_of_all_trades_stat():
    assert jack_of_all_trades_stat_types(_build("3161").items) == {"FlatPhysicalDamageMod", "FlatHPPoolMod"}


@pytest.mark.parametrize("base, flat, percent, expected", [
    (335, 65, 0.0, 400),               # 캡 없음
    (335, 65, 0.04, 416 * 0.8 + 83),   # 415~490 구간
    (335, 200, 0.0, 535 * 0.5 + 230),  # 490 초과
])
def test_total_move_speed_soft_caps(base, flat, percent, expected):
    assert total_move_speed(base, flat, percent) == pytest.approx(expected)


def test_swiftmarch_gives_adaptive_force_from_total_move_speed():
    bonus = passive_stat_bonus(_build("3170"), 335, 0.0)
    assert bonus.attack_damage == pytest.approx(0.05 * 400 * 0.6)  # 이동 속도 400의 5% = 적응형 20 = 공격력 12


def test_endless_hunger_haste_uses_bonus_ad_including_swiftmarch():
    assert passive_stat_bonus(_build("2517"), 335, 65.0).ability_haste == pytest.approx(5 + 6.5)
    both = passive_stat_bonus(_build("2517", "3170"), 335, 65.0)
    assert both.ability_haste == pytest.approx(5 + 0.1 * (65 + 12))


def test_combine_stats_applies_item_passive_stats():
    lucian = Champion.load().stats_at_level(LEVEL)
    stats = combine_stats(lucian, _build("2517", "3170", "3161"))
    assert stats.bonus_attack_damage == pytest.approx(65 + 45 + 12)
    assert stats.ability_haste == pytest.approx(5 + 0.1 * (65 + 45 + 12))
    assert stats.basic_ability_haste == 25
    assert stats.max_health == pytest.approx(lucian.hp + 450)


# --- 상대 현재 체력 실시간 반영 (처치 시간 시뮬레이션용) ------------------------------------------

class _Health:
    """테스트용 상대 체력: 값을 바꾸면 다음 판정부터 바로 반영된다."""

    def __init__(self, ratio):
        self.ratio = ratio

    def __call__(self):
        return self.ratio


def test_kraken_reads_missing_health_at_the_moment_it_procs():
    health = _Health(1.0)
    combat = ItemCombat(_build("6672"), LEVEL, _stats(), health, 2000.0)
    combat.on_attack_hit(0.0)
    combat.on_attack_hit(0.1)
    health.ratio = 0.2  # 3번째 적중 직전에 체력 20%
    (proc,) = combat.on_attack_hit(0.2)
    assert proc.raw_damage == pytest.approx(160 * (1 + 0.75 * 0.8))


def test_ruined_king_reads_current_health_on_each_shot():
    health = _Health(1.0)
    combat = ItemCombat(_build("3153"), LEVEL, _stats(), health, 2000.0)
    assert combat.on_attack_hit(0.0)[0].raw_damage == pytest.approx(0.06 * 2000)
    health.ratio = 0.5
    assert combat.on_attack_hit(0.0)[0].raw_damage == pytest.approx(0.06 * 1000)


def test_execute_threshold_is_exposed_for_the_simulator():
    assert ItemCombat(_build("6676"), LEVEL, _stats(), 1.0, 2000.0).execute_threshold == 0.05
    assert ItemCombat(_build("3031"), LEVEL, _stats(), 1.0, 2000.0).execute_threshold is None


def test_legacy_execute_is_strictly_below_5_percent():
    combat = ItemCombat(_build("6676"), LEVEL, _stats(), 1.0, 1000.0)
    assert combat.execute_damage(950) == 0  # 정확히 5% 남음 -> 처형 안 함 (위키 "5% 미만")
    assert combat.execute_damage(951) == pytest.approx(49)
