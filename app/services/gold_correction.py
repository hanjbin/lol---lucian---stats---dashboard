"""골드 보정 (CLAUDE.md "빌드 비교 규칙").

가격이 다른 조합을 공평하게 비교하기 위해, 기준 가격보다 싼 조합에 남는 골드만큼 공격력을 더한다.
롱소드 350골드 = 공격력 10 이므로 보정 공격력 = (기준 가격 - 내 가격) / 350 × 10.
보정 공격력은 추가 공격력으로 취급한다 (스킬의 추가 공격력 계수, 끝없는 갈망 스킬 가속 등에 반영,
다재다능 스탯 종류에는 포함하지 않음 -> damage_calculator.combine_stats의 extra_attack_damage).
"""
from typing import Iterable

from app.models.item import Item

LONG_SWORD_GOLD = 350
LONG_SWORD_ATTACK_DAMAGE = 10


def total_gold(items: Iterable[Item]) -> int:
    """아이템 가격 합 (신발, 요정의 부적, 도란의 검 포함. 신발 강화는 데이터상 강화 전 신발과 같은 가격)."""
    return sum(item.gold for item in items)


def gold_correction_ad(cost: float, reference_cost: float) -> float:
    """기준 가격 대비 남는 골드를 공격력으로 환산. 기준보다 비싸면 기준 가격 설정이 잘못된 것이라 오류."""
    if cost > reference_cost:
        raise ValueError(f"조합 가격({cost})이 기준 가격({reference_cost})보다 비쌉니다. 기준 가격은 최대 가격이어야 합니다.")
    return (reference_cost - cost) / LONG_SWORD_GOLD * LONG_SWORD_ATTACK_DAMAGE
