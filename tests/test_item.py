import pytest

from app.models.item import Item, ItemBuild, MAX_ITEM_SLOTS


def test_load_all_items():
    items = Item.load_all()
    assert "3031" in items
    assert items["3031"].name == "무한의 대검"
    assert items["3031"].attack_damage == 75.0
    assert items["3031"].crit_chance == 0.25


def test_item_build_aggregates_stats():
    items = Item.load_all()
    build = ItemBuild()
    build.add(items["3031"])  # 무한의 대검
    build.add(items["3072"])  # 피바라기

    totals = build.total_stats()
    assert totals["FlatPhysicalDamageMod"] == 75.0 + 80.0
    assert totals["FlatCritChanceMod"] == 0.25  # 피바라기는 16.19.1 기준 치명타 없음


def test_item_build_enforces_max_slots():
    items = list(Item.load_all().values())
    build = ItemBuild()
    for item in (items * 2)[:MAX_ITEM_SLOTS]:
        build.add(item)

    with pytest.raises(ValueError):
        build.add(items[0])


def test_only_doran_items_are_starters():
    starters = {item.name for item in Item.load_all().values() if item.is_starter}
    assert starters == {"도란의 검", "도란의 활"}


def test_level_estimate_counts_only_completed_items():
    counted = {item.name for item in Item.load_all().values() if item.counts_for_level_estimate}
    assert counted == {
        "무한의 대검", "크라켄 학살자", "피바라기", "루난의 허리케인", "삼위일체", "선체파괴자",
        "도미닉 경의 인사", "불멸의 철갑궁", "유령 무희", "래피드파이어 대포", "스톰레이저",
        "나보리 신속검", "악마사냥꾼의 화살", "헥스옵틱 C44", "필멸자의 운명", "징수의 총", "정수 약탈자",
        "세릴다의 원한", "경계", "칠흑의 양날 도끼",
        "몰락한 왕의 검", "쇼진의 창", "죽음의 무도", "수호 천사", "맬모셔스의 아귀", "끝없는 갈망",
        "스테락의 도전", "갈라진 하늘", "망자의 갑옷", "태양불꽃 방패", "가시 갑옷", "란두인의 예언",  # 상대 유형용
        "얼어붙은 심장", "강철심장", "워모그의 갑옷", "해신 작쇼", "끝없는 절망",  # 상대가 사는 방어 아이템
    }  # 요정의 부적(하위 재료)과 신발 강화(건메탈 군화 등)는 제외


CRIT_ITEM_IDS = {
    "3036", "3031", "6673", "3046", "3094", "3085", "3095",
    "6675", "2512", "2523", "3033", "6676", "3508",
}  # metabot.gg 패치 26.20 치명타 확률 아이템 13종


def test_all_crit_chance_items_are_included():
    items = Item.load_all()
    assert CRIT_ITEM_IDS <= set(items)
    for item_id in CRIT_ITEM_IDS:
        assert items[item_id].crit_chance == 0.25, items[item_id].name


def test_only_listed_items_have_crit_chance():
    items = Item.load_all()
    assert {i.id for i in items.values() if i.crit_chance > 0} == CRIT_ITEM_IDS


def test_infinity_edge_crit_damage_bonus_does_not_stack():
    items = Item.load_all()
    assert items["3031"].crit_damage_bonus == 0.30
    assert items["3072"].crit_damage_bonus == 0.0

    build = ItemBuild()
    assert build.crit_damage_bonus() == 0.0
    build.add(items["3031"])
    build.add(items["3031"])
    assert build.crit_damage_bonus() == 0.30


def test_every_item_has_local_gold():
    # Data Dragon 16.23.1 gold.total. API를 못 받아도 골드 보정에 쓸 수 있도록 로컬에 저장
    items = Item.load_all()
    assert all(item.gold > 0 for item in items.values())
    assert items["3031"].gold == 3500  # 무한의 대검
    assert items["3078"].gold == 3333  # 삼위일체
    assert items["1004"].gold == 200  # 요정의 부적
    assert items["3006"].gold == 1100  # 광전사의 군화


def test_last_whisper_group_has_five_items():
    items = Item.load_all()
    group = {item.name for item in items.values() if item.unique_group == "LastWhisper"}
    assert group == {"도미닉 경의 인사", "필멸자의 운명", "세릴다의 원한", "경계", "칠흑의 양날 도끼"}


def test_new_last_whisper_items_stats():
    items = Item.load_all()
    serylda, terminus, cleaver = items["6694"], items["3302"], items["3071"]
    assert serylda.stats == {"FlatPhysicalDamageMod": 45, "PercentArmorPenetrationMod": 0.35, "AbilityHaste": 15}
    assert terminus.stats == {"FlatPhysicalDamageMod": 30, "PercentAttackSpeedMod": 0.35}
    assert cleaver.stats == {"FlatPhysicalDamageMod": 45, "FlatHPPoolMod": 400, "AbilityHaste": 20}
    # 고유 효과는 아직 딜 계산에 넣지 않음
    assert serylda.passive is None and terminus.passive is None and cleaver.passive is None


def test_armor_pen_percent_flag_only_on_effect_items():
    items = Item.load_all()
    flagged = {item.name for item in items.values() if item.armor_pen_percent_effect}
    assert flagged == {"경계", "칠흑의 양날 도끼"}


def test_faerie_charm_is_a_component_with_one_stat():
    charm = Item.load_all()["1004"]
    assert charm.name == "요정의 부적"
    assert charm.stats == {"PercentBaseMPRegenMod": 0.5}
    assert charm.is_component
    assert not charm.counts_for_level_estimate


@pytest.mark.parametrize("pair", [("3036", "6694"), ("3302", "3071"), ("3033", "3302")])
def test_item_build_rejects_second_last_whisper_or_armor_pen_item(pair):
    items = Item.load_all()
    build = ItemBuild()
    build.add(items[pair[0]])
    with pytest.raises(ValueError, match="최후의 속삭임"):
        build.add(items[pair[1]])
    assert [item.id for item in build.items] == [pair[0]]


def test_item_build_slot_limit_message():
    items = Item.load_all()
    build = ItemBuild()
    for item_id in ("1055", "3006", "3031", "6672", "3072", "3036"):
        build.add(items[item_id])
    with pytest.raises(ValueError, match="최대 6개"):
        build.add(items["1004"])


def test_boot_upgrades_cost_the_same_as_their_base_boots():
    # CLAUDE.md: 신발 강화는 추가 비용 0. Data Dragon 16.23.1 gold.total도 강화 전 신발과 같음
    items = Item.load_all()
    for upgrade_id, base_id in (("3172", "3006"), ("3170", "3009"), ("3171", "3158")):
        upgrade = items[upgrade_id]
        assert upgrade.is_boots and upgrade.upgrade_of == base_id
        assert upgrade.gold == items[base_id].gold


def test_lifeline_items_cannot_be_combined():
    items = Item.load_all()
    build = ItemBuild()
    build.add(items["6673"])  # 불멸의 철갑궁
    with pytest.raises(ValueError, match="생명선"):
        build.add(items["3156"])  # 맬모셔스의 아귀


def test_new_candidate_items_have_official_korean_names_and_gold():
    items = Item.load_all()
    expected = {
        "3153": ("몰락한 왕의 검", 3200), "3161": ("쇼진의 창", 3100), "6333": ("죽음의 무도", 3300),
        "3026": ("수호 천사", 3200), "3156": ("맬모셔스의 아귀", 3100), "2517": ("끝없는 갈망", 3100),
        "3172": ("건메탈 군화", 1100), "3170": ("신속행진", 1000), "3171": ("핏빛 명석함", 900),
    }
    assert {i: (items[i].name, items[i].gold) for i in expected} == expected
