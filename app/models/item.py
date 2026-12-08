"""아이템별 스탯 증가량 모델."""
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from ._common import DATA_DIR

DEFAULT_ITEMS_PATH = DATA_DIR / "items.json"
MAX_ITEM_SLOTS = 6


@dataclass(frozen=True)
class Item:
    id: str
    name: str
    plaintext: str
    stats: Dict[str, float] = field(default_factory=dict)
    crit_damage_bonus: float = 0.0  # 추가 치명타 피해량 (무한의 대검 패시브 등)
    is_starter: bool = False  # 도란 아이템 같은 시작 아이템 (상대 레벨 추정 시 제외)
    is_boots: bool = False  # 신발 (상대 레벨 추정 시 제외)
    is_component: bool = False  # 요정의 부적 같은 하위 재료 아이템 (상대 레벨 추정 시 제외)
    gold: int = 0  # 구매 가격 (Data Dragon gold.total)
    # % 방어구 관통이 스탯이 아닌 고유 효과에 있는 아이템 (경계, 칠흑의 양날 도끼) -> % 관통 1개 규칙에 포함
    armor_pen_percent_effect: bool = False
    # 콤보 데미지에 영향을 주는 고유 효과 (services/item_effects.py에서 key로 구현을 찾음)
    passive: Optional[dict] = field(default=None, hash=False, compare=False)
    # 같은 계열 중 1개만 살 수 있는 아이템 그룹 (예: 주문검 - 삼위일체/정수 약탈자, 최후의 속삭임 - 도미닉/필멸자/세릴다/경계/칠흑)
    unique_group: Optional[str] = None
    upgrade_of: Optional[str] = None  # 신발 강화(건메탈 군화 등)의 강화 전 신발 id. 강화 비용은 0으로 본다
    opponent_only: bool = False  # 상대 유형에만 쓰는 방어 아이템 (루시안 빌드 후보/화면 목록에서 제외)

    @property
    def counts_for_level_estimate(self) -> bool:
        # 레벨 추정 매핑은 완성 아이템 기준이라 시작 아이템과 신발은 개수에서 제외
        return not (self.is_starter or self.is_boots or self.is_component)

    @staticmethod
    def read_raw(path: Optional[Path] = None) -> dict:
        """items.json 파일을 dict로 읽어온다 (Item 객체로 바꾸기 전 원본)."""
        path = path or DEFAULT_ITEMS_PATH
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    @classmethod
    def load_all(cls, path: Optional[Path] = None) -> Dict[str, "Item"]:
        return cls.from_raw(cls.read_raw(path))

    @classmethod
    def from_raw(cls, raw: dict) -> Dict[str, "Item"]:
        """items.json과 같은 구조의 dict에서 Item 객체들을 만든다 (API 수치를 반영한 dict도 같은 경로로 처리)."""
        items = {}
        for item_id, data in raw["data"].items():
            items[item_id] = cls(
                id=item_id,
                name=data["name"],
                plaintext=data.get("plaintext", ""),
                stats=data.get("stats", {}),
                crit_damage_bonus=data.get("crit_damage_bonus", 0.0),
                is_starter=data.get("starter", False),
                is_boots=data.get("boots", False),
                is_component=data.get("component", False),
                gold=data.get("gold", 0),
                armor_pen_percent_effect=data.get("armor_pen_percent", False),
                passive=data.get("passive"),
                unique_group=data.get("unique_group"),
                upgrade_of=data.get("upgrade_of"),
                opponent_only=data.get("opponent_only", False),
            )
        return items

    @classmethod
    def load_by_id(cls, item_id: str, path: Optional[Path] = None) -> "Item":
        items = cls.load_all(path)
        if item_id not in items:
            raise KeyError(f"'{item_id}' 아이템을 {path or DEFAULT_ITEMS_PATH}에서 찾을 수 없습니다.")
        return items[item_id]

    # Data Dragon 스탯 키에 대한 편의 접근자 (예시 아이템 5종에서 쓰이는 것만 우선 지원)
    @property
    def attack_damage(self) -> float:
        return self.stats.get("FlatPhysicalDamageMod", 0.0)

    @property
    def crit_chance(self) -> float:
        return self.stats.get("FlatCritChanceMod", 0.0)

    @property
    def attack_speed_percent(self) -> float:
        return self.stats.get("PercentAttackSpeedMod", 0.0)

    @property
    def life_steal_percent(self) -> float:
        return self.stats.get("PercentLifeStealMod", 0.0)


@dataclass
class ItemBuild:
    """최대 6개 아이템으로 구성되는 장비 세트."""

    items: List[Item] = field(default_factory=list)

    def add(self, item: Item) -> None:
        """규칙(인벤 6칸, 같은 계열 1개, % 방어구 관통 1개)을 어기면 ValueError (services/item_rules.py)."""
        from app.services.item_rules import can_add  # item_rules가 이 모듈을 import하므로 순환 방지

        violation = can_add(self.items, item)
        if violation:
            raise ValueError(violation.message)
        self.items.append(item)

    def total_stats(self) -> Dict[str, float]:
        totals: Dict[str, float] = {}
        for item in self.items:
            for stat, value in item.stats.items():
                totals[stat] = totals.get(stat, 0.0) + value
        return totals

    def armor_pen_percent(self) -> float:
        # 방어구 관통 %는 같은 계열(최후의 속삭임) 1개만 장착 가능 -> 최댓값
        return max((item.stats.get("PercentArmorPenetrationMod", 0.0) for item in self.items), default=0.0)

    def crit_damage_bonus(self) -> float:
        # 무한의 대검 패시브는 고유(Unique) 효과라 여러 개를 껴도 중첩되지 않음 -> 합이 아닌 최댓값
        return max((item.crit_damage_bonus for item in self.items), default=0.0)
