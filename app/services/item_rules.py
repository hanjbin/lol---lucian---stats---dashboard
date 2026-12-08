"""아이템 규칙 엔진: 빌드(아이템 목록)가 게임 규칙을 지키는지 검사하고, 다재다능 스택을 센다.

빌드 추천 에이전트가 후보 빌드를 걸러낼 때 쓰도록 화면(Streamlit)과 무관한 순수 함수로 만든다.
check_build는 예외를 던지지 않고 위반을 모두 돌려주며, ItemBuild.add는 can_add를 써서 위반 시 ValueError를 던진다.

검사하는 규칙 (CLAUDE.md "아이템 규칙")
1. 인벤토리 6칸: 시작 아이템, 신발, 요정의 부적도 모두 1칸.
2. 같은 계열(unique_group)은 1개만: 최후의 속삭임(도미닉/필멸자/세릴다/경계/칠흑), 주문검(삼위일체/정수 약탈자),
   생명선(불멸의 철갑궁/맬모셔스의 아귀/스테락의 도전, LoL 위키 itemlimit "Lifeline").
3. % 방어구 관통 아이템은 1개만: 스탯에 PercentArmorPenetrationMod가 있거나 armor_pen_percent=true인 아이템
   (경계, 칠흑의 양날 도끼). 지금은 모두 최후의 속삭임 계열이라 2번과 겹치지만, 안전장치로 따로 검사한다.

다재다능 (CLAUDE.md "다재다능 계산")
- 아이템이 주는 스탯 종류 수 = 스택 (최대 10). 같은 스탯은 여러 아이템에 있어도 한 번만 센다.
- stats 키 단위로 세므로 이동속도 고정값(FlatMovementSpeedMod)과 %(PercentMovementSpeedMod)는 다른 스탯.
- 무한의 대검의 추가 치명타 피해량(crit_damage_bonus)도 1종으로 센다.
- 9스택이고 인벤 칸이 남으면 요정의 부적(기본 마나 재생, 200g)으로 10스택을 채운다 (should_add_faerie_charm).
  이 모듈은 추천 여부만 판단하고 빌드를 바꾸지 않는다 (스택을 채우려고 빌드를 바꾸지 않는다는 규칙).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set, Tuple

from app.models.item import MAX_ITEM_SLOTS, Item

RULE_SLOT_LIMIT = "slot_limit"
RULE_UNIQUE_GROUP = "unique_group"
RULE_ARMOR_PEN_PERCENT = "armor_pen_percent"

UNIQUE_GROUP_LABELS = {"LastWhisper": "최후의 속삭임", "Spellblade": "주문검", "Lifeline": "생명선"}

FAERIE_CHARM_ID = "1004"
JACK_OF_ALL_TRADES_MAX_STACKS = 10
CRIT_DAMAGE_STAT = "CritDamage"  # 다재다능 스탯 종류 집합에서 추가 치명타 피해량을 나타내는 이름


@dataclass(frozen=True)
class RuleViolation:
    rule: str  # RULE_SLOT_LIMIT / RULE_UNIQUE_GROUP / RULE_ARMOR_PEN_PERCENT
    message: str  # 한국어 설명
    item_ids: Tuple[str, ...]  # 위반에 관련된 아이템 id


def is_armor_pen_percent_item(item: Item) -> bool:
    return item.stats.get("PercentArmorPenetrationMod", 0.0) > 0 or item.armor_pen_percent_effect


def _names(items: Sequence[Item]) -> str:
    return ", ".join(item.name for item in items)


def _slot_violation(items: Sequence[Item]) -> Optional[RuleViolation]:
    if len(items) <= MAX_ITEM_SLOTS:
        return None
    return RuleViolation(
        RULE_SLOT_LIMIT,
        f"아이템은 최대 {MAX_ITEM_SLOTS}개까지 장착할 수 있습니다 (현재 {len(items)}개).",
        tuple(item.id for item in items[MAX_ITEM_SLOTS:]),
    )


def _unique_group_violations(items: Sequence[Item]) -> List[RuleViolation]:
    groups: Dict[str, List[Item]] = defaultdict(list)
    for item in items:
        if item.unique_group:
            groups[item.unique_group].append(item)
    return [
        RuleViolation(
            RULE_UNIQUE_GROUP,
            f"{_names(members)}은(는) 같은 계열({UNIQUE_GROUP_LABELS.get(group, group)}) 아이템이라 "
            "하나만 장착할 수 있습니다.",
            tuple(item.id for item in members),
        )
        for group, members in groups.items()
        if len(members) > 1
    ]


def _armor_pen_violation(items: Sequence[Item]) -> Optional[RuleViolation]:
    pen_items = [item for item in items if is_armor_pen_percent_item(item)]
    if len(pen_items) <= 1:
        return None
    return RuleViolation(
        RULE_ARMOR_PEN_PERCENT,
        f"{_names(pen_items)}은(는) % 방어구 관통 아이템이라 빌드에 하나만 넣을 수 있습니다.",
        tuple(item.id for item in pen_items),
    )


def check_build(items: Sequence[Item]) -> List[RuleViolation]:
    """빌드의 규칙 위반을 모두 돌려준다 (없으면 빈 리스트). 예외는 던지지 않는다."""
    violations: List[RuleViolation] = []
    slot = _slot_violation(items)
    if slot:
        violations.append(slot)
    violations.extend(_unique_group_violations(items))
    pen = _armor_pen_violation(items)
    if pen:
        violations.append(pen)
    return violations


def is_valid_build(items: Sequence[Item]) -> bool:
    return not check_build(items)


def can_add(items: Sequence[Item], new_item: Item) -> Optional[RuleViolation]:
    """items에 new_item을 추가하면 생기는 위반 하나 (없으면 None). 기존 위반은 무시한다.

    규칙 순서: 인벤 칸 -> 같은 계열 -> % 방어구 관통.
    """
    candidate = [*items, new_item]
    if len(items) >= MAX_ITEM_SLOTS:
        return _slot_violation(candidate)
    for violation in check_build(candidate):
        if violation.rule != RULE_SLOT_LIMIT and new_item.id in violation.item_ids:
            return violation
    return None


# ---------------------------------------------------------------------------------------
# 다재다능 (Jack of All Trades)
# ---------------------------------------------------------------------------------------


def jack_of_all_trades_stat_types(items: Sequence[Item]) -> Set[str]:
    """아이템이 주는 서로 다른 스탯 종류 (stats 키 + 추가 치명타 피해량)."""
    stat_types = {stat for item in items for stat, value in item.stats.items() if value}
    if any(item.crit_damage_bonus for item in items):
        stat_types.add(CRIT_DAMAGE_STAT)
    return stat_types


def jack_of_all_trades_stacks(items: Sequence[Item]) -> int:
    return min(len(jack_of_all_trades_stat_types(items)), JACK_OF_ALL_TRADES_MAX_STACKS)


def should_add_faerie_charm(items: Sequence[Item], faerie_charm: Item) -> bool:
    """9스택이고 인벤 칸이 남아 있으며, 요정의 부적이 새 스탯 1종을 더해 10스택이 되면 True.

    다재다능 룬을 골랐는지는 호출하는 쪽(에이전트)이 판단한다.
    """
    if jack_of_all_trades_stacks(items) != JACK_OF_ALL_TRADES_MAX_STACKS - 1:
        return False
    if any(item.id == faerie_charm.id for item in items):
        return False
    candidate = [*items, faerie_charm]
    return is_valid_build(candidate) and jack_of_all_trades_stacks(candidate) == JACK_OF_ALL_TRADES_MAX_STACKS
