"""처치 시간 시뮬레이션: 상대 체력이 실제로 줄어드는 것을 반영해 목표 체력까지 걸리는 시간을 구한다.

평가 기준 (CLAUDE.md "빌드 비교 규칙")
- OBJECTIVE_KILL: 끝까지 처치하는 시간 (현재 체력 0 이하)
- OBJECTIVE_HEALTH_25: 체력 25%까지 깎는 시간 (현재 체력이 최대 체력의 25% 이하)

진행 방식
- 행동 순서는 기존 DPS 콤보와 같다 (E → 평타 → Q → 평타 → W → 평타, 이후 평타 + 쿨이 돌아온 스킬 즉시 사용).
- 스킬 시전 시간·평타 선딜·E 돌진 시간을 반영한다 (cast_timing=True 기본, services/cast_timing.py, 위키 출처).
  그래서 첫 피해는 E 돌진(약 0.15초)과 첫 평타 선딜이 끝난 뒤에 들어가고, Q/W 피해는 시전이 끝날 때 들어간다.
  R은 쓰지 않고, R 1회 피해는 따로 계산해 결과(ultimate_damage)에 같이 보여 준다.
- 탄환 1발(패시브 2연발은 탄환마다)·스킬 1회마다 피해를 상대 체력에 바로 반영한다. 같은 탄환의 아이템/룬 효과는
  적중 직전 체력으로 계산하므로, 2연발의 두 번째 탄환은 첫 탄환으로 줄어든 체력을 본다.
- 상대 체력에 따라 달라지는 효과(크라켄, 몰락한 왕의 검, 최후의 일격, 체력차 극복)는 판정 순간의 실제 현재 체력을 본다.
- 판금 장화/죽음의 무도는 services/target_state.py. 죽음의 무도 저장 피해가 행동 사이에 흘러 들어오다 목표에
  닿으면 그 정확한 시각을 처치 시간으로 본다.
- 징수의 총: 루시안의 피해가 들어간 직후 현재 체력이 최대 체력의 5% 미만이면 처형 (LoL 위키 V26.23 표기).
- max_time(기본 60초) 안에 목표에 닿지 못하면 reached=False (빌드 평가에서는 최하위로 처리).
- simulate_kill_times는 처치까지 1회만 돌리며 25%를 지나는 시각도 함께 기록한다. 시뮬레이션이 결정적이라
  25%까지의 과정은 25% 기준으로 따로 돌린 결과와 같다 (빌드 평가 속도용, record_events=False로 이벤트 생략 가능).
- 치명타는 기댓값으로 계산하므로 처치 시간도 평균적인 경우의 근사치다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

from app.models.item import Item, ItemBuild
from app.models.opponent import OpponentType
from app.models.rune import RunePage
from app.models.skill import NO_DAMAGE, ChampionKit
from app.services.cast_timing import CastTiming
from app.services.combo_calculator import _ComboSimulator, run_dps_rotation
from app.services.damage_calculator import CombinedStats
from app.services.rune_effects import DamageProc
from app.services.target_state import DefenseProfile, TargetState

OBJECTIVE_KILL = "kill"
OBJECTIVE_HEALTH_25 = "health_25"
OBJECTIVE_HEALTH_RATIO = {OBJECTIVE_KILL: 0.0, OBJECTIVE_HEALTH_25: 0.25}
DEFAULT_MAX_TIME = 60.0
EXECUTE_ACTION = "징수의 총 (처형)"
DEATHS_DANCE_ACTION = "죽음의 무도 (저장 피해)"


@dataclass(frozen=True)
class KillTarget:
    """처치 대상. 방어력/마법 저항력은 관통 적용 전 값, max_health는 아이템 체력 포함."""

    max_health: float
    armor: float
    magic_resist: float
    bonus_health: float = 0.0  # 레벨 기준 체력을 넘는 추가 체력 (거인 학살자)
    defense: DefenseProfile = field(default_factory=DefenseProfile)
    name: str = ""

    @classmethod
    def from_opponent_type(
        cls,
        opponent_type: OpponentType,
        core_count: int,
        items: Dict[str, Item],
        extra_item_ids: Tuple[str, ...] = (),
    ) -> "KillTarget":
        """루시안 core_count코어 시점의 상대: 코어 수로 추정한 레벨의 기본 스탯 + 신발/코어 아이템 스탯과 피해 감소 효과.

        extra_item_ids: 상대가 게임 중 추가로 산 방어 아이템 (레벨은 그대로).
        """
        owned = [items[item_id] for item_id in (*opponent_type.item_ids_at(core_count), *extra_item_ids)]
        level = opponent_type.level_at(core_count)
        bonus_health = sum(item.stats.get("FlatHPPoolMod", 0.0) for item in owned)
        base = opponent_type.base
        return cls(
            max_health=base.health_at_level(level) + bonus_health,
            armor=base.armor_at_level(level) + sum(item.stats.get("FlatArmorMod", 0.0) for item in owned),
            magic_resist=base.magic_resist_at_level(level)
            + sum(item.stats.get("FlatSpellBlockMod", 0.0) for item in owned),
            bonus_health=bonus_health,
            defense=DefenseProfile.from_items(owned, opponent_type.is_ranged),
            name=f"{opponent_type.name} ({core_count}코어, 레벨 {level})"
            + (f" + {', '.join(items[i].name for i in extra_item_ids)}" if extra_item_ids else ""),
        )


@dataclass(frozen=True)
class KillEvent:
    time: float
    action: str
    damage: float  # 상대 체력에 들어간 피해 (판금 장화 감소 후, 죽음의 무도 저장분 포함)
    health_after: float  # 반영 직후 실제 현재 체력 (저장 피해 제외)


@dataclass(frozen=True)
class KillResult:
    objective: str
    reached: bool
    time: Optional[float]  # 목표에 닿은 시각 (못 닿으면 None)
    events: Tuple[KillEvent, ...]
    remaining_health: float  # 끝난 시점의 실제 현재 체력
    max_health: float
    ultimate_damage: float  # R 1회 피해 (상대 체력 100% 기준, 체력에는 반영하지 않음)

    @property
    def remaining_health_ratio(self) -> float:
        return max(self.remaining_health, 0.0) / self.max_health

    @property
    def ultimate_damage_ratio(self) -> float:
        return self.ultimate_damage / self.max_health


class _KillSimulator(_ComboSimulator):
    def __init__(
        self,
        kit: ChampionKit,
        level: int,
        stats: CombinedStats,
        target: KillTarget,
        rune_page: Optional[RunePage],
        item_build: Optional[ItemBuild],
        objectives: Tuple[str, ...],
        record_events: bool = True,
    ):
        self.target = TargetState(target.max_health, target.bonus_health, target.defense)
        # 목표별 기준 체력. 모두 닿으면(가장 낮은 기준까지 닿으면) 멈춘다.
        self.milestones: Dict[str, float] = {
            objective: OBJECTIVE_HEALTH_RATIO[objective] * target.max_health for objective in objectives
        }
        self.reached: Dict[str, float] = {}
        self.record_events = record_events
        self.kill_events: List[KillEvent] = []
        super().__init__(
            kit, level, stats, target.armor, target.magic_resist, target.max_health,
            rune_page, lambda: self.target.health_ratio, item_build,
            timed=True, target_bonus_health=target.bonus_health,
        )

    # --- 시간 진행 ------------------------------------------------------------------

    @property
    def done(self) -> bool:
        return len(self.reached) == len(self.milestones)

    def _pending(self) -> List[Tuple[float, str]]:
        return sorted(
            ((health, objective) for objective, health in self.milestones.items() if objective not in self.reached),
            reverse=True,
        )

    def _mark_reached(self, t: float) -> None:
        for health, objective in self._pending():
            if self.target.current_health <= health:
                self.reached[objective] = t

    def _event(self, t: float, action: str, damage: float) -> None:
        if self.record_events:
            self.kill_events.append(KillEvent(t, action, damage, self.target.current_health))

    def _advance(self, t: float) -> bool:
        """t까지 죽음의 무도 저장 피해를 흘려 넣는다. 그 사이 닿은 기준은 정확한 시각으로 기록. 모두 닿으면 True."""
        before = self.target.current_health
        while not self.done:
            top_health = self._pending()[0][0]
            crossing = self.target.advance_to(max(t, self.target.time), top_health)
            if crossing is None:
                break
            self._mark_reached(crossing)
        if self.target.current_health < before:
            self._event(self.target.time, DEATHS_DANCE_ACTION, before - self.target.current_health)
        return self.done

    def cast(self, key: str, t: float) -> None:
        if not self._advance(t):
            super().cast(key, t)

    def attack(self, t: float) -> float:
        if self._advance(t):
            return t
        return super().attack(t)

    # --- 피해 반영 ------------------------------------------------------------------

    def _apply_hits(self, t: float, hits: List[DamageProc]) -> None:
        if self.done:
            return
        amp = self.items.damage_multiplier()  # 거인 학살자
        for hit in hits:
            if hit.damage <= 0:
                continue
            result = self.target.take_damage(hit.damage * amp, hit.damage_type, hit.is_attack)
            self._event(t, hit.name, result.immediate + result.deferred)
        threshold = self.items.execute_threshold
        if threshold is not None:
            executed = self.target.execute_if_below(threshold)
            if executed:
                self._event(t, EXECUTE_ACTION, executed)
        self._mark_reached(t)


@lru_cache(maxsize=1)
def _timing() -> CastTiming:
    return CastTiming.load()


def _run(
    kit: ChampionKit,
    level: int,
    stats: CombinedStats,
    target: KillTarget,
    rune_page: Optional[RunePage],
    item_build: Optional[ItemBuild],
    objectives: Tuple[str, ...],
    max_time: float,
    record_events: bool,
    cast_timing: bool = True,
) -> _KillSimulator:
    for objective in objectives:
        if objective not in OBJECTIVE_HEALTH_RATIO:
            raise ValueError(f"알 수 없는 평가 기준: {objective} (가능: {', '.join(OBJECTIVE_HEALTH_RATIO)})")
    sim = _KillSimulator(kit, level, stats, target, rune_page, item_build, objectives, record_events)
    run_dps_rotation(sim, max_time, should_stop=lambda: sim.done, timing=_timing() if cast_timing else None)
    if not sim.done:
        sim._advance(max_time)  # 마지막 행동 뒤에 남은 저장 피해로 목표에 닿는지 확인
    return sim


def ultimate_damage(
    kit: ChampionKit,
    level: int,
    stats: CombinedStats,
    target: KillTarget,
    rune_page: Optional[RunePage] = None,
    item_build: Optional[ItemBuild] = None,
) -> float:
    """R 1회의 피해 (상대 체력 100%, 콤보 시작 시점 기준. 룬 증폭·거인 학살자 포함, 판금 장화는 스킬이라 무관).

    처치 시간에는 넣지 않고 참고용으로만 보여 준다. R을 아직 배우지 않았으면 0.
    """
    sim = _ComboSimulator(
        kit, level, stats, target.armor, target.magic_resist, target.max_health,
        rune_page, 1.0, item_build, timed=True, target_bonus_health=target.bonus_health,
    )
    if not sim.is_learned("R") or kit.skills["R"].damage_type == NO_DAMAGE:
        return 0.0
    sim.cast("R", 0.0)
    return sum(e.damage for e in sim.events)


def simulate_kill(
    kit: ChampionKit,
    level: int,
    stats: CombinedStats,
    target: KillTarget,
    rune_page: Optional[RunePage] = None,
    item_build: Optional[ItemBuild] = None,
    objective: str = OBJECTIVE_KILL,
    max_time: float = DEFAULT_MAX_TIME,
    cast_timing: bool = True,
) -> KillResult:
    """체력 100%인 target을 objective(처치 / 체력 25%)까지 깎는 데 걸리는 시간 (타임라인 포함).

    cast_timing=False면 기존 DPS 콤보처럼 시전 시간·선딜을 0으로 본다 (비교·테스트용).
    """
    sim = _run(kit, level, stats, target, rune_page, item_build, (objective,), max_time, True, cast_timing)
    return KillResult(
        objective=objective,
        reached=sim.done,
        time=sim.reached.get(objective),
        events=tuple(sim.kill_events),
        remaining_health=sim.target.current_health,
        max_health=target.max_health,
        ultimate_damage=ultimate_damage(kit, level, stats, target, rune_page, item_build),
    )


@dataclass(frozen=True)
class KillTimes:
    """처치 시간과 25% 시간 (시뮬레이션 1회). 시간 안에 못 닿으면 None."""

    kill_time: Optional[float]
    health25_time: Optional[float]
    max_time: float
    ultimate_damage: float
    max_health: float
    events: Tuple[KillEvent, ...] = ()

    @property
    def kill_reached(self) -> bool:
        return self.kill_time is not None

    @property
    def health25_reached(self) -> bool:
        return self.health25_time is not None


def simulate_kill_times(
    kit: ChampionKit,
    level: int,
    stats: CombinedStats,
    target: KillTarget,
    rune_page: Optional[RunePage] = None,
    item_build: Optional[ItemBuild] = None,
    max_time: float = DEFAULT_MAX_TIME,
    record_events: bool = False,
    cast_timing: bool = True,
) -> KillTimes:
    """처치까지 1회만 시뮬레이션하며 25% 시각도 함께 기록 (빌드 평가용, 기본으로 타임라인 생략)."""
    sim = _run(
        kit, level, stats, target, rune_page, item_build,
        (OBJECTIVE_HEALTH_25, OBJECTIVE_KILL), max_time, record_events, cast_timing,
    )
    return KillTimes(
        kill_time=sim.reached.get(OBJECTIVE_KILL),
        health25_time=sim.reached.get(OBJECTIVE_HEALTH_25),
        max_time=max_time,
        ultimate_damage=ultimate_damage(kit, level, stats, target, rune_page, item_build),
        max_health=target.max_health,
        events=tuple(sim.kill_events),
    )
