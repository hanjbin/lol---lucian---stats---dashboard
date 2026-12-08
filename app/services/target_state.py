"""처치 시간 시뮬레이션용 상대 체력 상태.

루시안의 피해(방어력/마법 저항력, 룬·아이템 증폭까지 적용한 값)는 모두 take_damage를 거쳐 상대 체력에서 빠진다.
상대 아이템의 피해 감소 효과도 여기서 처리한다.

적용 순서 (피해 1회)
1. 판금 장화 (도금): 기본 공격 피해 10% 감소. 평타 본 피해와 평타의 아이템 추가 피해(크라켄, 몰락한 왕의 검 등)
   모두 대상 (is_attack=True). 스킬/룬 피해는 감소하지 않음.
2. 죽음의 무도 (고통 무시): 남은 피해 중 물리/마법 피해의 30%(근접, 원거리 10%)를 저장해 3초 동안 균등하게
   연속으로 고정 피해로 받는다. 고정 피해는 저장하지 않는다 (LoL 위키 Module:ItemData/data, V26.23 편집본).
   위키는 "매초 1/3씩"이지만 프로젝트 규칙에 따라 3초 동안 균등 연속으로 계산한다.
3. 나머지를 현재 체력에서 즉시 뺀다.

판정 기준 (프로젝트 규칙)
- 체력 비율(health_ratio), 25% 판정, 처형 판정은 아직 안 들어간 죽음의 무도 저장 피해를 빼고 실제 현재 체력만 본다.
- 처형(징수의 총)은 루시안이 피해를 준 직후에만 판정한다 (execute_if_at_or_below). 저장 피해가 흘러 들어오며
  5% 아래로 내려가는 경우는 처형하지 않는다 (위키: "피해를 입혀 5% 미만으로 남기면 처형").
- 죽음의 무도의 반항(처치 시 저장 피해 제거·회복), 스테락 보호막, 수호 천사 부활 같은 생존 효과는 무시한다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, List, Optional

from app.models.item import Item

PHYSICAL_DAMAGE = "physical"
MAGIC_DAMAGE = "magic"
TRUE_DAMAGE = "true"
DEFERRABLE_DAMAGE_TYPES = (PHYSICAL_DAMAGE, MAGIC_DAMAGE)


@dataclass(frozen=True)
class DefenseProfile:
    """상대의 피해 감소 효과."""

    attack_damage_reduction: float = 0.0  # 판금 장화 0.10
    deferred_damage_ratio: float = 0.0  # 죽음의 무도 0.30 (근접)
    deferred_duration: float = 3.0

    @classmethod
    def from_items(cls, items: Iterable[Item], is_ranged: bool = False) -> "DefenseProfile":
        reduction = deferred = 0.0
        duration = 3.0
        for item in items:
            p = item.passive or {}
            if p.get("key") == "Plating":
                reduction = max(reduction, p["attack_damage_reduction"])
            elif p.get("key") == "IgnorePain":
                deferred = max(deferred, p["ranged_deferred_ratio"] if is_ranged else p["deferred_ratio"])
                duration = p["duration_seconds"]
        return cls(attack_damage_reduction=reduction, deferred_damage_ratio=deferred, deferred_duration=duration)


@dataclass
class _Bleed:
    """죽음의 무도로 저장된 피해 1건: start~end 동안 균등하게 들어간다."""

    amount: float
    start: float
    end: float

    @property
    def rate(self) -> float:
        return self.amount / (self.end - self.start)


@dataclass(frozen=True)
class DamageResult:
    immediate: float  # 즉시 체력에서 빠진 피해
    deferred: float  # 죽음의 무도로 저장된 피해
    reduced: float  # 판금 장화로 줄어든 피해


@dataclass
class TargetState:
    max_health: float
    bonus_health: float = 0.0
    defense: DefenseProfile = field(default_factory=DefenseProfile)
    current_health: float = -1.0  # 기본값: 최대 체력
    time: float = 0.0
    _bleeds: List[_Bleed] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.current_health < 0:
            self.current_health = self.max_health

    # --- 상태 ------------------------------------------------------------------

    @property
    def health_ratio(self) -> float:
        """실제 현재 체력 비율 (저장된 죽음의 무도 피해 제외)."""
        return max(self.current_health, 0.0) / self.max_health

    @property
    def missing_health_ratio(self) -> float:
        return 1 - self.health_ratio

    @property
    def is_dead(self) -> bool:
        return self.current_health <= 0

    @property
    def pending_damage(self) -> float:
        """아직 안 들어간 죽음의 무도 저장 피해."""
        return sum(b.amount * (b.end - max(self.time, b.start)) / (b.end - b.start) for b in self._bleeds)

    # --- 피해 ------------------------------------------------------------------

    def take_damage(self, amount: float, damage_type: str = PHYSICAL_DAMAGE, is_attack: bool = False) -> DamageResult:
        """현재 시각(self.time)에 피해를 받는다. amount는 방어력/증폭까지 적용된 값."""
        reduced = amount * self.defense.attack_damage_reduction if is_attack else 0.0
        remaining = amount - reduced
        deferred = 0.0
        if self.defense.deferred_damage_ratio and damage_type in DEFERRABLE_DAMAGE_TYPES:
            deferred = remaining * self.defense.deferred_damage_ratio
            self._bleeds.append(_Bleed(deferred, self.time, self.time + self.defense.deferred_duration))
        immediate = remaining - deferred
        self.current_health -= immediate
        return DamageResult(immediate=immediate, deferred=deferred, reduced=reduced)

    def execute_if_at_or_below(self, threshold_ratio: float) -> float:
        """현재 체력이 최대 체력의 threshold_ratio 이하(살아 있을 때)면 처형하고 처형 피해를 돌려준다."""
        if 0 < self.current_health <= threshold_ratio * self.max_health:
            executed = self.current_health
            self.current_health = 0.0
            self._bleeds.clear()
            return executed
        return 0.0

    def advance_to(self, t: float, stop_health: float = 0.0) -> Optional[float]:
        """t까지 저장 피해를 흘려 넣는다. 도중에 현재 체력이 stop_health 이하가 되면 그 시각에서 멈추고 시각을 반환."""
        if t < self.time:
            raise ValueError(f"시간은 거꾸로 갈 수 없습니다: {self.time} -> {t}")
        while self.time < t:
            active = [b for b in self._bleeds if b.start <= self.time < b.end]
            if not active:
                upcoming = [b.start for b in self._bleeds if b.start > self.time]
                self.time = min([t] + upcoming)
                continue
            # 다음 구간 경계(어떤 저장 피해가 끝나는 시각)까지는 체력 감소 속도가 일정
            segment_end = min([t] + [b.end for b in active])
            rate = sum(b.rate for b in active)
            drop = rate * (segment_end - self.time)
            if self.current_health > stop_health and self.current_health - drop <= stop_health:
                crossing = self.time + (self.current_health - stop_health) / rate
                self.current_health = stop_health
                self.time = crossing
                return crossing
            self.current_health -= drop
            self.time = segment_end
            self._bleeds = [b for b in self._bleeds if b.end > self.time]
        return None
