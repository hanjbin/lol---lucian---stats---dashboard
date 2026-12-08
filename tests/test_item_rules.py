"""아이템 규칙 엔진 테스트 (app/services/item_rules.py)."""
import pytest

from app.models.item import Item
from app.services.item_rules import (
    CRIT_DAMAGE_STAT,
    FAERIE_CHARM_ID,
    RULE_ARMOR_PEN_PERCENT,
    RULE_SLOT_LIMIT,
    RULE_UNIQUE_GROUP,
    can_add,
    check_build,
    is_armor_pen_percent_item,
    is_valid_build,
    jack_of_all_trades_stacks,
    jack_of_all_trades_stat_types,
    should_add_faerie_charm,
)

LAST_WHISPER_IDS = ("3036", "3033", "6694", "3302", "3071")  # 도미닉, 필멸자, 세릴다, 경계, 칠흑


@pytest.fixture(scope="module")
def items():
    return Item.load_all()


def build(items, *ids):
    return [items[i] for i in ids]


def rules(violations):
    return sorted(v.rule for v in violations)


# --- 최후의 속삭임 계열 / % 방어구 관통 ---------------------------------------------------


@pytest.mark.parametrize("pair", [("3036", "3033"), ("3036", "6694"), ("3302", "3071"), ("3033", "3071")])
def test_two_last_whisper_items_violate_both_rules(items, pair):
    violations = check_build(build(items, *pair))
    # 5종 모두 % 관통 아이템이기도 해서 두 규칙이 함께 걸림 (안전장치로 둘 다 유지)
    assert rules(violations) == [RULE_ARMOR_PEN_PERCENT, RULE_UNIQUE_GROUP]
    for violation in violations:
        assert set(violation.item_ids) == set(pair)


def test_last_whisper_with_non_pen_items_is_valid(items):
    assert check_build(build(items, "3036", "3031", "6672", "3006")) == []  # 도미닉, 무한, 크라켄, 광전사


def test_all_five_last_whisper_items_are_armor_pen_percent_items(items):
    assert all(is_armor_pen_percent_item(items[i]) for i in LAST_WHISPER_IDS)
    others = [item for item_id, item in items.items() if item_id not in LAST_WHISPER_IDS]
    assert not any(is_armor_pen_percent_item(item) for item in others)


def test_armor_pen_rule_works_without_unique_group(items):
    # 그룹이 빠진 % 관통 아이템이 생겨도 % 관통 규칙이 따로 잡아낸다
    terminus = items["3302"]
    ungrouped_pen = Item(id="9999", name="가상 관통 아이템", plaintext="", stats={"PercentArmorPenetrationMod": 0.2})
    violations = check_build([terminus, ungrouped_pen])
    assert rules(violations) == [RULE_ARMOR_PEN_PERCENT]


def test_spellblade_group_is_also_checked(items):
    assert rules(check_build(build(items, "3078", "3508"))) == [RULE_UNIQUE_GROUP]  # 삼위일체 + 정수 약탈자


def test_violation_message_uses_korean_group_name(items):
    (group,) = [v for v in check_build(build(items, "3036", "6694")) if v.rule == RULE_UNIQUE_GROUP]
    assert "최후의 속삭임" in group.message
    assert "도미닉 경의 인사" in group.message and "세릴다의 원한" in group.message


# --- 인벤 6칸 -------------------------------------------------------------------------------


def test_doran_boots_and_four_items_fill_six_slots(items):
    full = build(items, "1055", "3006", "3031", "6672", "3072", "3036")
    assert is_valid_build(full)


def test_seventh_item_violates_slot_limit(items):
    seven = build(items, "1055", "3006", "3031", "6672", "3072", "3036", "1004")
    violations = check_build(seven)
    assert rules(violations) == [RULE_SLOT_LIMIT]
    assert violations[0].item_ids == ("1004",)


def test_check_build_returns_every_violation_at_once(items):
    bad = build(items, "3036", "3033", "3078", "3508", "3031", "6672", "3072")
    assert rules(check_build(bad)) == [RULE_ARMOR_PEN_PERCENT, RULE_SLOT_LIMIT, RULE_UNIQUE_GROUP, RULE_UNIQUE_GROUP]


# --- can_add --------------------------------------------------------------------------------


def test_can_add_allows_legal_item(items):
    assert can_add(build(items, "3031", "6672"), items["3036"]) is None


def test_can_add_rejects_second_last_whisper(items):
    violation = can_add(build(items, "3031", "3036"), items["6694"])
    assert violation.rule == RULE_UNIQUE_GROUP


def test_can_add_rejects_seventh_item_first(items):
    full = build(items, "1055", "3006", "3031", "6672", "3072", "3036")
    assert can_add(full, items["3033"]).rule == RULE_SLOT_LIMIT


def test_can_add_ignores_existing_violations_unrelated_to_new_item(items):
    already_bad = build(items, "3078", "3508")  # 주문검 2개
    assert can_add(already_bad, items["3031"]) is None


# --- 다재다능 -------------------------------------------------------------------------------


def test_flat_and_percent_move_speed_are_different_stats(items):
    # 광전사(이동속도, 공속) + 크라켄(공격력, 공속, 이동속도 %) = 4종
    stat_types = jack_of_all_trades_stat_types(build(items, "3006", "6672"))
    assert stat_types == {
        "FlatMovementSpeedMod", "PercentMovementSpeedMod", "PercentAttackSpeedMod", "FlatPhysicalDamageMod",
    }


def test_crit_damage_counts_as_a_stat(items):
    stat_types = jack_of_all_trades_stat_types(build(items, "3031"))  # 무한의 대검
    assert stat_types == {"FlatPhysicalDamageMod", "FlatCritChanceMod", CRIT_DAMAGE_STAT}


def test_same_stat_on_many_items_counts_once(items):
    # 무한의 대검, 불멸의 철갑궁, 도미닉: 공격력/치명타 확률은 3개 모두 있음 -> 공격력, 치명타, 치명타 피해량, 관통 = 4
    assert jack_of_all_trades_stacks(build(items, "3031", "6673", "3036")) == 4


def test_stacks_are_capped_at_ten(items):
    many = build(items, "1055", "3111", "3031", "3072", "6672", "3036")
    assert len(jack_of_all_trades_stat_types(many)) > 10
    assert jack_of_all_trades_stacks(many) == 10


def test_faerie_charm_adds_one_new_stat(items):
    charm = items[FAERIE_CHARM_ID]
    assert jack_of_all_trades_stat_types([charm]) == {"PercentBaseMPRegenMod"}


# 헤르메스(이속/마저/강인함) + 무한(공격력/치명타/치명타 피해량) + 피바라기(생흡) + 크라켄(공속/이속 %) = 9종
NINE_STACKS = ("3111", "3031", "3072", "6672")


def test_faerie_charm_recommended_at_nine_stacks_with_free_slot(items):
    nine = build(items, *NINE_STACKS)
    assert jack_of_all_trades_stacks(nine) == 9
    assert should_add_faerie_charm(nine, items[FAERIE_CHARM_ID])
    assert jack_of_all_trades_stacks([*nine, items[FAERIE_CHARM_ID]]) == 10


def test_faerie_charm_not_recommended_when_inventory_is_full(items):
    full_nine = build(items, *NINE_STACKS, "6673", "3046")  # 철갑궁, 유령 무희는 새 스탯 없음
    assert len(full_nine) == 6
    assert jack_of_all_trades_stacks(full_nine) == 9
    assert not should_add_faerie_charm(full_nine, items[FAERIE_CHARM_ID])


def test_faerie_charm_not_recommended_at_eight_stacks(items):
    eight = build(items, "3111", "3031", "6672")
    assert jack_of_all_trades_stacks(eight) == 8
    assert not should_add_faerie_charm(eight, items[FAERIE_CHARM_ID])


def test_faerie_charm_not_recommended_at_ten_stacks(items):
    ten = build(items, *NINE_STACKS, "1055")
    assert jack_of_all_trades_stacks(ten) == 10
    assert not should_add_faerie_charm(ten, items[FAERIE_CHARM_ID])


def test_should_add_faerie_charm_does_not_modify_build(items):
    nine = build(items, *NINE_STACKS)
    before = list(nine)
    should_add_faerie_charm(nine, items[FAERIE_CHARM_ID])
    assert nine == before
