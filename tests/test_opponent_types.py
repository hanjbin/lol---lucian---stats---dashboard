"""상대 유형 4종 테스트 (data/opponent_types.json, OpponentType, KillTarget.from_opponent_type)."""
import pytest

from app.models.item import Item
from app.models.opponent import OpponentType
from app.models.skill import ChampionKit
from app.services.damage_calculator import CombinedStats
from app.services.kill_simulator import OBJECTIVE_HEALTH_25, KillTarget, simulate_kill
from app.services.target_state import DefenseProfile


@pytest.fixture(scope="module")
def types():
    return OpponentType.load_all()


@pytest.fixture(scope="module")
def items():
    return Item.load_all()


def test_four_types_with_agreed_items(types, items):
    def names(t):
        return items[t.boots].name, [items[i].name for i in t.cores]

    assert names(types["squishy"]) == ("광전사의 군화", ["크라켄 학살자", "무한의 대검", "도미닉 경의 인사"])
    assert names(types["bruiser"]) == ("헤르메스의 발걸음", ["갈라진 하늘", "스테락의 도전", "망자의 갑옷"])
    assert names(types["tank"]) == ("판금 장화", ["태양불꽃 방패", "가시 갑옷", "란두인의 예언"])
    assert names(types["meta_bruiser"]) == ("판금 장화", ["스테락의 도전", "갈라진 하늘", "죽음의 무도"])
    assert types["squishy"].is_ranged and not types["meta_bruiser"].is_ranged


def test_boots_from_first_core_and_cores_from_the_front(types):
    meta = types["meta_bruiser"]
    assert meta.item_ids_at(1) == ["3047", "3053"]
    assert meta.item_ids_at(3) == ["3047", "3053", "6610", "6333"]
    with pytest.raises(ValueError):
        meta.item_ids_at(4)


def test_level_is_estimated_from_core_count(types):
    assert [types["tank"].level_at(n) for n in (1, 2, 3)] == [9, 10, 12]


@pytest.mark.parametrize("type_id, expected", [
    # (코어 수, 최대 체력, 방어력) - 상대 레벨 9/10/12 기준 (반올림)
    ("squishy", [(1, 1318, 54), (2, 1423, 59), (3, 1644, 67)]),
    ("bruiser", [(1, 1820, 72), (2, 2334, 77), (3, 2924, 143)]),
    ("tank", [(1, 1745, 143), (2, 2004, 223), (3, 2583, 309)]),
    ("meta_bruiser", [(1, 1820, 97), (2, 2334, 102), (3, 2574, 163)]),
])
def test_targets_per_stage(types, items, type_id, expected):
    for cores, health, armor in expected:
        target = KillTarget.from_opponent_type(types[type_id], cores, items)
        assert (round(target.max_health), round(target.armor)) == (health, armor)


def test_bonus_health_comes_from_items(types, items):
    assert KillTarget.from_opponent_type(types["bruiser"], 3, items).bonus_health == 400 + 400 + 350
    assert KillTarget.from_opponent_type(types["squishy"], 3, items).bonus_health == 0


def test_defense_profiles(types, items):
    def defense(type_id, cores):
        return KillTarget.from_opponent_type(types[type_id], cores, items).defense

    assert defense("squishy", 3) == DefenseProfile()
    assert defense("tank", 1) == DefenseProfile(attack_damage_reduction=0.10)
    assert defense("meta_bruiser", 2) == DefenseProfile(attack_damage_reduction=0.10)
    # 죽음의 무도는 3번째 코어, 다리우스는 근접이라 30%
    assert defense("meta_bruiser", 3) == DefenseProfile(attack_damage_reduction=0.10, deferred_damage_ratio=0.30)


def test_opponent_only_items_are_hidden_from_lucian(items):
    hidden = {item.name for item in items.values() if item.opponent_only}
    assert hidden == {"스테락의 도전", "갈라진 하늘", "망자의 갑옷", "태양불꽃 방패", "가시 갑옷", "란두인의 예언",
                      "얼어붙은 심장", "강철심장", "워모그의 갑옷", "해신 작쇼", "끝없는 절망"}
    assert items["3053"].unique_group == "Lifeline"


def test_simulation_runs_against_every_type(types, items):
    kit = ChampionKit.load()
    stats = CombinedStats(attack_damage=200, bonus_attack_damage=100, attack_speed=1.5, crit_chance=0.5,
                          life_steal_percent=0, ability_haste=20, max_health=2500)
    times = {}
    for type_id, opponent_type in types.items():
        target = KillTarget.from_opponent_type(opponent_type, 3, items)
        result = simulate_kill(kit, 16, stats, target, objective=OBJECTIVE_HEALTH_25)
        assert result.reached, type_id
        times[type_id] = result.time
    assert times["squishy"] < times["bruiser"] < times["tank"]
