"""루시안 스킬 콤보(DPS 콤보 / 폭딜 콤보) 데미지 계산.

단순화를 위한 가정:
- 스킬 시전 시간과 투사체 이동 시간은 0으로 처리.
- 평타는 t=0부터 공격속도 간격으로 꾸준히 발생 (E 돌진 등에 의한 평타 초기화, 선후딜 무시).
  공격속도가 콤보 도중 바뀌는 룬(치명적 속도, 칼날비)이 있으므로 다음 평타 시각은
  매 평타 직후의 공격속도로 계산.
- 스킬 랭크는 data/skills.json의 skill_order(표준 스킬 트리)로 루시안 레벨에서 자동 결정하며,
  아직 배우지 않은 스킬(랭크 0)은 콤보에서 건너뜀.
- 패시브(빛의 사도): 스킬 사용 후 다음 평타 1회가 2연발. 스킬을 연달아 여러 개 써도
  다음 평타 1회에만 적용(중첩 없음). 패시브 적중 시 E 쿨타임 감소 효과는 미반영.
- 치명타는 랜덤으로 굴리지 않고 기댓값으로 계산 (CombinedStats.expected_crit_factor):
  평타 1회 평균 = 일반 × (1 - 치명타확률) + 일반 × 치명타배율 × 치명타확률.
  치명타 배율은 기본 200%, 무한의 대검 보유 시 230%. 패시브 2번째 탄환도 치명타를
  별도로 판정하므로(위키) 같은 기댓값을 적용.
- R(빛의 심판)은 치명타 확률만큼 발사 수만 늘어나고(위키 V26.01 기준, Skill.hit_count 참고),
  탄환 피해에는 치명타 확률·치명타 피해량(무한의 대검 포함)을 적용하지 않음. Q/W도 치명타 없음.
- 스킬은 모든 타가 명중한다고 가정 (R의 모든 탄환 명중).
- AP는 0으로 가정해 AP 계수는 무시.
- 룬 효과는 services/rune_effects.py, 아이템 고유 효과(크라켄 학살자, 주문검, 선체파괴자, 치명타 아이템 효과)는
  services/item_effects.py 참고. 룬/아이템 발동 피해는 타임라인에 별도 행으로 표시.
- 방어구 관통/물리 관통력(도미닉 경의 인사, 필멸자의 운명, 징수의 총)은 상대 방어력에 먼저 적용해 모든 물리 피해에 반영.

시전 시간 반영 옵션 (run_dps_rotation의 timing, 기본 꺼짐 -> Project 1의 dps_combo/burst_combo 결과는 그대로):
처치 시간 시뮬레이션(kill_simulator)에서만 켠다. 수치는 services/cast_timing.py (data/lucian_timing.json, 위키 출처).
- 평타: 평타 타이머가 끝나고 다른 행동이 없을 때 선딜을 시작해 선딜(선딜 비율 ÷ 현재 공격속도) 뒤에 피해가 들어간다.
  다음 평타 타이머는 선딜 시작부터 1/공격속도. 선딜 중에는 스킬을 쓰지 않는다 (쓰면 평타가 취소되므로).
- Q/W: 시전 시간 동안 다른 행동을 못 하고, 시전이 끝날 때 피해가 들어간다. 쿨타임은 시전이 끝난 시각부터 센다
  (기존 계산과 같은 기준). 평타 타이머는 시전 중에도 흐른다.
- E: 시전 시간 없이 바로 돌진(최소 거리 200 / 속도 1350). 평타 타이머 초기화, 돌진 중 다른 스킬 사용 가능,
  평타는 돌진이 끝난 뒤 시작 (선딜은 제자리에서만 완료).
- 행동 순서와 우선순위(스킬 → 평타, 쿨이 돌아온 스킬 우선)는 기존 DPS 콤보와 같다.
"""
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Callable, Dict, List, Optional, Tuple

from app.models.item import ItemBuild
from app.models.opponent import Opponent
from app.models.rune import RunePage
from app.models.skill import MAGIC, NO_DAMAGE, PHYSICAL, ChampionKit
from app.services.damage_calculator import CombinedStats
from app.services.mitigation import damage_after_resist
from app.services.item_effects import BASIC_ABILITIES, MAGIC_DAMAGE, TRUE_DAMAGE, ItemCombat
from app.services.rune_effects import DamageProc, HealthRatio, RuneCombat

if TYPE_CHECKING:
    from app.services.cast_timing import CastTiming

DPS_COMBO_DURATION = 5.0
# DPS 콤보 시작 순서: 각 스킬 사용 후 평타 1회 (E → 평타 → Q → 평타 → W → 평타). R은 사용하지 않음.
DPS_OPENER: Tuple[str, ...] = ("E", "Q", "W")
# 폭딜 콤보: E → 평타 → Q → 평타 → W → 평타 → R → 평타, 시간 제한 없이 1회 실행.
BURST_SEQUENCE: Tuple[str, ...] = ("E", "Q", "W", "R")

AUTO_ATTACK = "평타"
EMPOWERED_AUTO_ATTACK = "평타 (패시브 2연발)"


@dataclass(frozen=True)
class ComboEvent:
    time: Optional[float]  # 폭딜 콤보는 시간 개념이 없으므로 None
    action: str
    damage: float


@dataclass(frozen=True)
class ComboResult:
    events: Tuple[ComboEvent, ...]
    total_damage: float
    duration: Optional[float] = None

    @property
    def dps(self) -> Optional[float]:
        if not self.duration:
            return None
        return self.total_damage / self.duration

    def count(self, action: str) -> int:
        return sum(1 for e in self.events if e.action == action)


class _ComboSimulator:
    """평타/스킬을 하나씩 실행하며 피해(방어력/마저, 룬/아이템 효과 적용 후)와 쿨타임을 기록."""

    def __init__(
        self,
        kit: ChampionKit,
        level: int,
        stats: CombinedStats,
        target_armor: float,
        target_magic_resist: float,
        target_max_health: float,
        rune_page: Optional[RunePage],
        target_health_ratio: HealthRatio,
        item_build: Optional[ItemBuild],
        timed: bool,
        target_bonus_health: float = 0.0,
    ):
        self.kit = kit
        self.level = level
        self.stats = stats
        self.timed = timed
        self.ranks: Dict[str, int] = {key: kit.rank_at_level(key, level) for key in kit.skills}
        self.passive_ratio = kit.passive_second_shot_ratio(level)
        self.armor = stats.effective_armor(target_armor)
        self.magic_resist = target_magic_resist
        self.runes = RuneCombat(
            rune_page, level, stats, self.armor, self.magic_resist, target_health_ratio
        )
        self.items = ItemCombat(
            item_build, level, stats, target_health_ratio, target_max_health, target_bonus_health
        )
        self.events: List[ComboEvent] = []
        self.ready_at: Dict[str, float] = {}
        self.empowered = False

    def is_learned(self, key: str) -> bool:
        return self.ranks[key] > 0

    def attack_speed(self) -> float:
        bonus = self.stats.bonus_attack_speed + self.runes.bonus_attack_speed()
        return self.stats.base_attack_speed * (1 + bonus)

    def cast(self, key: str, t: float) -> None:
        self.runes.on_skill_cast(key, t)
        self.items.on_skill_cast(t, key)
        skill = self.kit.skills[key]
        damage = 0.0
        procs: List[DamageProc] = []
        if skill.damage_type != NO_DAMAGE:
            if skill.damage_type not in (PHYSICAL, MAGIC):
                raise ValueError(f"알 수 없는 피해 유형: {skill.damage_type}")
            self.runes.before_ability(t)
            conqueror_ad = self.runes.bonus_attack_damage()
            raw = skill.raw_damage(
                self.ranks[key],
                self.stats.attack_damage + conqueror_ad,
                self.stats.bonus_attack_damage + conqueror_ad,
                self.stats.crit_chance,
            )
            resist = self.armor if skill.damage_type == PHYSICAL else self.magic_resist
            damage = damage_after_resist(raw, resist) * self.runes.damage_multiplier(
                t, is_ultimate=key == "R"
            ) * self.items.ability_damage_multiplier(t)
            self.items.on_ability_damage(t)
            procs = self.runes.after_ability(t)
            self._apply_hits(t, [DamageProc(key, damage, skill.damage_type)] + procs)
        self._record(t, key, damage, procs)
        self.ready_at[key] = t + skill.cooldown_at(self.ranks[key], self.stats.cooldown_haste(key))
        self.empowered = True

    def attack(self, t: float) -> float:
        """평타 1회(패시브 적용 시 2연발)를 실행하고 다음 평타 시각을 반환."""
        shot_ratios = [1.0] + ([self.passive_ratio] if self.empowered else [])
        damage = 0.0
        procs: List[DamageProc] = []
        action = EMPOWERED_AUTO_ATTACK if self.empowered else AUTO_ATTACK
        for shot, ratio in enumerate(shot_ratios):
            # 탄환 1발의 피해와 발동 효과는 모두 적중 직전 상태(상대 체력 등)로 계산한 뒤 한꺼번에 반영
            shot_procs: List[DamageProc] = self.runes.before_attack(t)
            ad = self.stats.attack_damage + self.runes.bonus_attack_damage()
            crit_factor, true_ratio, crit_item = self.items.shot_crit(t)
            raw = ad * ratio * crit_factor * self.items.basic_attack_multiplier()
            if shot == 1:  # 패시브 2연발의 두 번째 탄환 (쇼진의 창 증폭)
                raw *= self.items.passive_shot_multiplier(t)
            multiplier = self.runes.damage_multiplier(t)
            shot_damage = damage_after_resist(raw, self.armor) * multiplier
            damage += shot_damage
            if true_ratio:
                shot_procs.append(DamageProc(
                    f"{crit_item} 고정 피해", ad * ratio * true_ratio * multiplier, TRUE_DAMAGE, is_attack=True
                ))
            shot_procs += [
                DamageProc(p.name, self._mitigate(p.raw_damage, p.damage_type) * multiplier, p.damage_type, True)
                for p in self.items.on_attack_hit(t)
            ]
            shot_procs += self.runes.after_attack(t)
            self._apply_hits(t, [DamageProc(action, shot_damage, PHYSICAL, is_attack=True)] + shot_procs)
            procs += shot_procs
        self._record(t, action, damage, procs)
        self.empowered = False
        reduction = self.items.remaining_cooldown_reduction
        if reduction:
            for key in BASIC_ABILITIES:
                if self.ready_at.get(key, t) > t:
                    self.ready_at[key] = t + (self.ready_at[key] - t) * (1 - reduction)
        return t + 1 / self.attack_speed()

    def _apply_hits(self, t: float, hits: List[DamageProc]) -> None:
        """적중 1회(탄환 1발 또는 스킬 1회)의 피해들. 거인 학살자 증폭 전 값. 처치 시간 시뮬레이션에서 상대 체력에 반영."""

    def _mitigate(self, raw: float, damage_type: str) -> float:
        if damage_type == TRUE_DAMAGE:
            return raw
        return damage_after_resist(raw, self.magic_resist if damage_type == MAGIC_DAMAGE else self.armor)

    def _record(self, t: float, action: str, damage: float, procs: List[DamageProc]) -> None:
        shown_time = t if self.timed else None
        amp = self.items.damage_multiplier()  # 도미닉 경의 인사 거인 학살자 (모든 피해)
        damage *= amp
        procs = [replace(p, damage=p.damage * amp) for p in procs]
        self.events.append(ComboEvent(shown_time, action, damage))
        # 한 행동에서 같은 룬/아이템 효과가 여러 번 발동하면(예: 2연발 각각의 칼날비) 한 행으로 합산
        merged: Dict[str, float] = {}
        for proc in procs:
            merged[proc.name] = merged.get(proc.name, 0.0) + proc.damage
        for name, proc_damage in merged.items():
            self.events.append(ComboEvent(shown_time, name, proc_damage))

    def result(self, duration: Optional[float] = None) -> ComboResult:
        execute = self.items.execute_damage(sum(e.damage for e in self.events))
        if execute:
            last_time = self.events[-1].time if self.events else None
            self.events.append(ComboEvent(last_time, "징수의 총 (처형)", execute))
        return ComboResult(
            events=tuple(self.events),
            total_damage=sum(e.damage for e in self.events),
            duration=duration,
        )


def dps_combo(
    kit: ChampionKit,
    level: int,
    stats: CombinedStats,
    opponent: Opponent,
    opponent_level: int,
    rune_page: Optional[RunePage] = None,
    target_health_ratio: float = 1.0,
    item_build: Optional[ItemBuild] = None,
    duration: float = DPS_COMBO_DURATION,
    target_bonus_health: float = 0.0,
) -> ComboResult:
    """E → 평타 → Q → 평타 → W → 평타 이후, duration초까지 평타를 치며 쿨이 돌아온 스킬을 즉시 사용.

    duration초 "미만" 시점에 발생한 평타/스킬만 포함 (공속 1.0, 5초 → 평타 t=0,1,2,3,4 총 5회).
    같은 시각에 스킬 쿨타임과 평타가 겹치면 스킬을 먼저 사용해 그 평타에 패시브가 적용되도록 함.
    """
    sim = _ComboSimulator(
        kit, level, stats, *_opponent_target(opponent, opponent_level, target_bonus_health),
        rune_page, target_health_ratio, item_build, timed=True, target_bonus_health=target_bonus_health,
    )
    run_dps_rotation(sim, duration)
    return sim.result(duration)


def _opponent_target(opponent: Opponent, opponent_level: int, bonus_health: float) -> Tuple[float, float, float]:
    """(방어력, 마법 저항력, 최대 체력) - 기존 콤보 계산은 상대 아이템 없이 추가 체력만 UI에서 받는다."""
    return (
        opponent.armor_at_level(opponent_level),
        opponent.magic_resist_at_level(opponent_level),
        opponent.health_at_level(opponent_level) + bonus_health,
    )


def run_dps_rotation(
    sim: _ComboSimulator,
    duration: float,
    should_stop: Callable[[], bool] = lambda: False,
    timing: Optional["CastTiming"] = None,
) -> None:
    """DPS 콤보 순서로 duration초 미만까지 행동한다. should_stop()이 True가 되면 즉시 멈춘다 (처치 시간 시뮬레이션).

    timing을 주면 스킬 시전 시간·평타 선딜·E 돌진 시간을 반영한다 (기본 꺼짐, 모듈 설명 참고).
    """
    if timing is not None:
        _run_timed_rotation(sim, duration, should_stop, timing)
        return
    # 시작 순서: 스킬은 직전 평타와 같은 시각에 시전(시전 시간 0), 이어서 다음 평타
    next_auto = 0.0
    last_auto = 0.0
    for key in DPS_OPENER:
        if next_auto >= duration or should_stop():
            return
        if sim.is_learned(key):
            sim.cast(key, last_auto)
            if should_stop():
                return
        last_auto = next_auto
        next_auto = sim.attack(next_auto)

    # 이후: 평타를 계속 치되, 쿨타임이 돌아온 스킬은 그 시각에 즉시 사용
    while not should_stop():
        pending = [(t, key) for key, t in sim.ready_at.items() if key in DPS_OPENER]
        next_skill_time, next_skill = min(pending) if pending else (float("inf"), None)

        if next_skill is not None and next_skill_time <= next_auto and next_skill_time < duration:
            sim.cast(next_skill, next_skill_time)
        elif next_auto < duration:
            next_auto = sim.attack(next_auto)
        else:
            break


def _run_timed_rotation(
    sim: _ComboSimulator, duration: float, should_stop: Callable[[], bool], timing: "CastTiming"
) -> None:
    free_at = 0.0  # 다음 행동(스킬 시전, 평타 선딜 시작)이 가능한 시각
    attack_ready = 0.0  # 평타 타이머가 끝나는 시각
    dash_until = 0.0  # E 돌진이 끝나는 시각 (돌진 중 평타 불가, 스킬은 가능)

    def skill_start(key: str) -> float:
        return max(free_at, sim.ready_at.get(key, 0.0))

    def attack_start() -> float:
        return max(free_at, attack_ready, dash_until)

    def cast(key: str) -> None:
        nonlocal free_at, attack_ready, dash_until
        start = skill_start(key)
        if key == "E":
            sim.cast(key, start)
            dash_until = start + timing.e_dash_time
            attack_ready = start  # 평타 타이머 초기화 (실제 평타는 돌진이 끝난 뒤)
        else:
            land = start + timing.cast_time(key, sim.level)
            sim.cast(key, land)
            free_at = land

    def attack() -> None:
        nonlocal free_at, attack_ready
        start = attack_start()
        speed = sim.attack_speed()
        land = start + timing.windup(speed)
        sim.attack(land)
        attack_ready = start + 1 / speed
        free_at = land

    for key in DPS_OPENER:
        if should_stop():
            return
        if sim.is_learned(key):
            if skill_start(key) >= duration:
                return
            cast(key)
            if should_stop():
                return
        if attack_start() >= duration:
            return
        attack()

    while not should_stop():
        pending = [(skill_start(key), key) for key in DPS_OPENER if key in sim.ready_at]
        next_skill_time, next_skill = min(pending) if pending else (float("inf"), None)
        next_attack = attack_start()
        if next_skill is not None and next_skill_time <= next_attack and next_skill_time < duration:
            cast(next_skill)
        elif next_attack < duration:
            attack()
        else:
            break


def burst_combo(
    kit: ChampionKit,
    level: int,
    stats: CombinedStats,
    opponent: Opponent,
    opponent_level: int,
    rune_page: Optional[RunePage] = None,
    target_health_ratio: float = 1.0,
    item_build: Optional[ItemBuild] = None,
    target_bonus_health: float = 0.0,
) -> ComboResult:
    """E → 평타 → Q → 평타 → W → 평타 → R → 평타 8타 시퀀스 1회의 총 데미지 (시간 제한 없음).

    시간 개념이 없으므로 룬 판정용으로는 모든 행동이 t=0에 일어난다고 봄 (rune_effects 가정 참고).
    """
    sim = _ComboSimulator(
        kit, level, stats, *_opponent_target(opponent, opponent_level, target_bonus_health),
        rune_page, target_health_ratio, item_build, timed=False, target_bonus_health=target_bonus_health,
    )
    for key in BURST_SEQUENCE:
        if sim.is_learned(key):
            sim.cast(key, 0.0)
        sim.attack(0.0)
    return sim.result()
