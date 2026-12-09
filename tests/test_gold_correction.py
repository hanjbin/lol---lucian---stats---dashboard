"""골드 보정 테스트 (app/services/gold_correction.py, combine_stats의 extra_attack_damage)."""
import pytest

from app.models.champion import Champion
from app.models.item import Item, ItemBuild
from app.models.rune import RuneTree
from app.services.damage_calculator import combine_stats
from app.services.gold_correction import gold_correction_ad, total_gold
from tests.test_rune import make_page


def test_long_sword_conversion():
    assert gold_correction_ad(3000, 3350) == pytest.approx(10)
    assert gold_correction_ad(3000, 3300) == pytest.approx(300 / 350 * 10)  # 8.57
    assert gold_correction_ad(3300, 3300) == 0


def test_cost_above_reference_is_an_error():
    with pytest.raises(ValueError):
        gold_correction_ad(3400, 3300)


def test_total_gold_includes_boots_charm_and_doran():
    items = Item.load_all()
    owned = [items["1055"], items["3006"], items["6672"], items["1004"]]
    assert total_gold(owned) == 450 + 1100 + 3000 + 200


def _build(*ids):
    items = Item.load_all()
    build = ItemBuild()
    for i in ids:
        build.add(items[i])
    return build


def test_extra_attack_damage_is_bonus_ad():
    lucian = Champion.load().stats_at_level(13)
    plain = combine_stats(lucian, _build("6672"))
    corrected = combine_stats(lucian, _build("6672"), extra_attack_damage=8.0)
    assert corrected.attack_damage == pytest.approx(plain.attack_damage + 8)
    assert corrected.bonus_attack_damage == pytest.approx(plain.bonus_attack_damage + 8)


def test_extra_attack_damage_feeds_endless_hunger_haste():
    lucian = Champion.load().stats_at_level(13)
    plain = combine_stats(lucian, _build("2517"))
    corrected = combine_stats(lucian, _build("2517"), extra_attack_damage=20.0)
    assert corrected.ability_haste == pytest.approx(plain.ability_haste + 0.10 * 20)


def test_extra_attack_damage_is_not_a_jack_of_all_trades_stat():
    page = make_page(RuneTree.load_all(), "Precision", "FleetFootwork", ["Triumph", "LegendHaste", "CutDown"],
                     "Inspiration", ["MagicalFootwear", "JackOfAllTrades"])
    lucian = Champion.load().stats_at_level(13)
    build = _build("3009")  # 신속의 장화: 이동 속도 1종 -> 다재다능 1스택 (스킬 가속 1 + 전설: 가속 15)
    plain = combine_stats(lucian, build, page)
    corrected = combine_stats(lucian, build, page, extra_attack_damage=30.0)
    assert corrected.ability_haste == pytest.approx(plain.ability_haste)
    assert corrected.bonus_attack_damage == pytest.approx(plain.bonus_attack_damage + 30)
