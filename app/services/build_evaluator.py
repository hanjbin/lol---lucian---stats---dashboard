"""구간별 빌드 평가: 1코어/2코어/3코어 시점마다 상대 유형 4종에 대한 처치 시간·25% 시간을 계산한다.

단계별 루시안 아이템 (사용자 결정)
- 도란의 검 + 신발 + 앞에서부터 코어 n개.
- 신발: 1코어는 강화 전 신발, 2코어부터 그 신발의 강화형(건메탈 군화/신속행진/핏빛 명석함, 비용 0).
  강화형이 없는 신발은 그대로 쓴다. 신발은 한 번 정하면 그 신발 계열만 쓴다 (BuildPlan.boots 하나).
- 요정의 부적: 단계마다 따로 판단. 다재다능 룬을 골랐고 그 단계에서 9스택이며 빈칸이 있으면 산다 (가격 포함).
- 아이템 규칙(인벤 6칸, 같은 계열 1개, % 방어구 관통 1개)을 어기는 조합은 평가하지 않고 이유를 돌려준다.
  같은 코어 아이템을 두 번 넣는 것도 제외한다 (탐색 후보 조합에도 중복이 없음).

골드 보정 (CLAUDE.md, services/gold_correction.py)
- 단계별 기준 가격은 탐색 후보 전체에서 가능한 조합(규칙을 지키는 도란의 검 + 신발 + 코어 n개 + 요정의 부적 조건)의
  최대 가격을 한 번 계산한 고정값. 묶음이 달라도 같은 조합은 같은 점수를 받는다.
- 기준 가격과의 차이를 공격력으로 환산해 추가 공격력으로 더한다.

레벨 (사용자 결정, 미드 루시안 기준): 루시안 9/11/13, 상대 9/10/12 (상대는 코어 수 추정값).

시간 안에 못 잡는 경우 (최대 60초): 시간은 math.inf로 두어 정렬 시 최하위가 되고, reached=False로 표시한다.

속도: 아이템/스킬/챔피언/상대 데이터와 상대별 KillTarget은 EvaluationContext에 한 번만 준비하고,
같은 단계 아이템 구성(순서 무관) + 룬 페이지 + 상대 유형의 결과는 캐시해 재사용한다.
처치·25%는 시뮬레이션 1회로 함께 구한다 (kill_simulator.simulate_kill_times).
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from app.models.champion import Champion
from app.models.item import Item, ItemBuild
from app.models.opponent import OpponentType
from app.models.rune import RunePage
from app.models.skill import ChampionKit
from app.services.damage_calculator import combine_stats
from app.services.gold_correction import gold_correction_ad, total_gold
from app.services.item_rules import FAERIE_CHARM_ID, check_build, should_add_faerie_charm
from app.services.kill_simulator import DEFAULT_MAX_TIME, KillTarget, simulate_kill_times
from app.services.rune_pages import effective_key

STAGES = (1, 2, 3)
LUCIAN_LEVEL_BY_STAGE = {1: 9, 2: 11, 3: 13}
DORANS_BLADE_ID = "1055"
JACK_OF_ALL_TRADES = "JackOfAllTrades"


@dataclass(frozen=True)
class BuildPlan:
    """평가할 빌드: 강화 전 신발 하나 + 코어 구매 순서."""

    boots: str
    cores: Tuple[str, ...]
    name: str = ""


@dataclass(frozen=True)
class OpponentSpec:
    """상대 1명: 유형 + 가중치 + 게임 중 산 방어 아이템.

    extra_items는 extra_from_stage(루시안 코어 단계)부터 이후 모든 단계에 추가된다. 상대 레벨은 그대로.
    weight가 None이면 상대 구성 전체에서 같은 비율로 나눈다 (agent 쪽에서 처리).
    """

    type_id: str
    weight: Optional[float] = None
    extra_items: Tuple[str, ...] = ()
    extra_from_stage: int = 1

    def extras_at(self, stage: int) -> Tuple[str, ...]:
        return tuple(sorted(self.extra_items)) if stage >= self.extra_from_stage else ()

    def target_key(self, stage: int) -> Tuple:
        return (self.type_id, self.extras_at(stage))


@dataclass(frozen=True)
class MatchupResult:
    """한 단계에서 상대 유형 1종에 대한 결과. 시간 안에 못 잡으면 시간은 inf, reached=False."""

    opponent_id: str
    opponent_name: str
    opponent_level: int
    kill_time: float
    health25_time: float
    ultimate_damage: float  # R 1회 피해 (처치 시간에는 미포함)
    ultimate_ratio: float  # 상대 최대 체력 대비

    @property
    def kill_reached(self) -> bool:
        return math.isfinite(self.kill_time)

    @property
    def health25_reached(self) -> bool:
        return math.isfinite(self.health25_time)


@dataclass(frozen=True)
class StageResult:
    stage: int
    item_ids: Tuple[str, ...]
    item_names: Tuple[str, ...]
    faerie_charm: bool
    cost: int
    reference_cost: int
    bonus_attack_damage: float  # 골드 보정 공격력
    lucian_level: int
    matchups: Tuple[MatchupResult, ...]

    def matchup(self, opponent_id: str) -> MatchupResult:
        return next(m for m in self.matchups if m.opponent_id == opponent_id)


@dataclass(frozen=True)
class BuildEvaluation:
    plan: BuildPlan
    stages: Tuple[StageResult, ...] = ()
    invalid_reasons: Tuple[str, ...] = ()

    @property
    def is_valid(self) -> bool:
        return not self.invalid_reasons

    def stage(self, n: int) -> StageResult:
        return next(s for s in self.stages if s.stage == n)


def _has_jack_of_all_trades(page: Optional[RunePage]) -> bool:
    return page is not None and page.get(JACK_OF_ALL_TRADES) is not None


class EvaluationContext:
    """평가에 필요한 데이터를 한 번만 불러 두고 결과를 캐시한다. 에이전트는 하나를 만들어 계속 재사용.

    캐시 키는 (단계, 아이템 구성(순서 무관), 실질 룬 페이지, 상대 구성) 이다. 딜과 무관한 룬만 다른 페이지와,
    관찰이 바뀌어도(다시 계획) 그대로인 상대의 결과는 재사용된다.
    """

    def __init__(
        self,
        items: Optional[Dict[str, Item]] = None,
        kit: Optional[ChampionKit] = None,
        champion: Optional[Champion] = None,
        opponent_types: Optional[Dict[str, OpponentType]] = None,
        max_time: float = DEFAULT_MAX_TIME,
    ):
        self.items = items if items is not None else Item.load_all()
        self.kit = kit or ChampionKit.load()
        self.champion = champion or Champion.load()
        self.opponent_types = opponent_types if opponent_types is not None else OpponentType.load_all()
        self.max_time = max_time
        self._targets: Dict[Tuple, KillTarget] = {}
        self.targets: Dict[Tuple[str, int], KillTarget] = {
            (type_id, stage): self.target(OpponentSpec(type_id), stage)
            for type_id in self.opponent_types
            for stage in STAGES
        }
        self._upgrades = {item.upgrade_of: item.id for item in self.items.values() if item.upgrade_of}
        self._reference_costs: Dict[int, int] = {}
        self._cache: Dict[Tuple, MatchupResult] = {}
        self._stats: Dict[Tuple, Tuple] = {}
        self.cache_hits = 0
        self.cache_misses = 0

    def default_opponents(self) -> Tuple[OpponentSpec, ...]:
        """상대 유형 4종 기본 구성 (추가 아이템 없음)."""
        return tuple(OpponentSpec(type_id) for type_id in self.opponent_types)

    def target(self, spec: OpponentSpec, stage: int) -> KillTarget:
        key = (stage, *spec.target_key(stage))
        if key not in self._targets:
            self._targets[key] = KillTarget.from_opponent_type(
                self.opponent_types[spec.type_id], stage, self.items, spec.extras_at(stage)
            )
        return self._targets[key]

    # --- 후보 ----------------------------------------------------------------------

    @property
    def candidate_cores(self) -> List[str]:
        """탐색 후보 코어: 루시안이 살 수 있는 완성 아이템 (시작 아이템/신발/요정의 부적/상대 전용 제외)."""
        return [
            item.id for item in self.items.values()
            if not (item.is_starter or item.is_boots or item.is_component or item.opponent_only)
        ]

    @property
    def candidate_boots(self) -> List[str]:
        """탐색 후보 신발: 강화 전 신발 (강화형은 2코어부터 자동으로 바뀜)."""
        return [item.id for item in self.items.values() if item.is_boots and not item.upgrade_of]

    def boots_at(self, boots_id: str, stage: int) -> str:
        """단계별 신발: 1코어는 강화 전, 2코어부터 강화형 (없으면 그대로)."""
        return self._upgrades.get(boots_id, boots_id) if stage >= 2 else boots_id

    # --- 단계별 구성과 가격 ----------------------------------------------------------

    def stage_items(self, plan: BuildPlan, stage: int, rune_page: Optional[RunePage]) -> List[Item]:
        """도란의 검 + 신발 + 코어 n개 (+ 조건이 맞으면 요정의 부적)."""
        return self.stage_owned(plan.boots, plan.cores[:stage], stage, rune_page)

    def stage_owned(
        self, boots: str, cores: Sequence[str], stage: int, rune_page: Optional[RunePage]
    ) -> List[Item]:
        """단계 아이템 구성 (cores는 그 단계까지의 코어, 순서 무관)."""
        return self._with_faerie_charm(
            [self.items[DORANS_BLADE_ID], self.items[self.boots_at(boots, stage)], *(self.items[i] for i in cores)],
            _has_jack_of_all_trades(rune_page),
        )

    def _with_faerie_charm(self, owned: List[Item], jack_of_all_trades: bool) -> List[Item]:
        charm = self.items[FAERIE_CHARM_ID]
        if jack_of_all_trades and should_add_faerie_charm(owned, charm):
            return [*owned, charm]
        return owned

    def reference_cost(self, stage: int) -> int:
        """탐색 후보 전체에서 규칙을 지키는 조합의 최대 가격 (단계별 고정 기준, 처음 한 번만 계산)."""
        if stage not in self._reference_costs:
            doran = self.items[DORANS_BLADE_ID]
            best = 0
            for boots_id in self.candidate_boots:
                boots = self.items[self.boots_at(boots_id, stage)]
                for cores in itertools.combinations(self.candidate_cores, stage):
                    owned = [doran, boots, *(self.items[i] for i in cores)]
                    if check_build(owned):
                        continue
                    # 다재다능 룬이면 요정의 부적까지 살 수 있으므로 그 경우도 최대 가격 후보
                    best = max(best, total_gold(self._with_faerie_charm(owned, jack_of_all_trades=True)))
            self._reference_costs[stage] = best
        return self._reference_costs[stage]

    def validate(self, plan: BuildPlan) -> List[str]:
        reasons = []
        if plan.boots not in self.candidate_boots:
            reasons.append(f"강화 전 신발이 아닙니다: {plan.boots}")
        unknown = [i for i in plan.cores if i not in self.candidate_cores]
        if unknown:
            reasons.append(f"탐색 후보 코어가 아닙니다: {', '.join(unknown)}")
        if len(set(plan.cores)) != len(plan.cores):
            reasons.append("같은 코어 아이템이 두 번 들어 있습니다.")
        if len(plan.cores) < max(STAGES):
            reasons.append(f"코어 아이템은 {max(STAGES)}개가 필요합니다.")
        if reasons:
            return reasons
        for stage in STAGES:
            owned = [self.items[DORANS_BLADE_ID], self.items[self.boots_at(plan.boots, stage)],
                     *(self.items[i] for i in plan.cores[:stage])]
            reasons += [f"{stage}코어: {v.message}" for v in check_build(owned)]
        return reasons

    # --- 평가 ----------------------------------------------------------------------

    def evaluate(
        self,
        plan: BuildPlan,
        rune_page: Optional[RunePage] = None,
        stages: Sequence[int] = STAGES,
        opponents: Optional[Sequence[OpponentSpec]] = None,
    ) -> BuildEvaluation:
        reasons = self.validate(plan)
        if reasons:
            return BuildEvaluation(plan, invalid_reasons=tuple(reasons))
        specs = tuple(opponents) if opponents is not None else self.default_opponents()
        return BuildEvaluation(
            plan, stages=tuple(self._evaluate_stage(plan, stage, rune_page, specs) for stage in stages)
        )

    def evaluate_many(
        self,
        plans: Sequence[BuildPlan],
        rune_page: Optional[RunePage] = None,
        stages: Sequence[int] = STAGES,
        opponents: Optional[Sequence[OpponentSpec]] = None,
    ) -> List[BuildEvaluation]:
        return [self.evaluate(plan, rune_page, stages, opponents) for plan in plans]

    # --- 단계 구성 단위 평가 (에이전트 탐색용) ------------------------------------------

    def _stage_stats(self, stage: int, owned: Sequence[Item], rune_page: Optional[RunePage]):
        """(ItemBuild, 보정 포함 스탯, 보정 공격력, 가격) - 같은 구성·실질 룬이면 재사용."""
        key = (stage, tuple(sorted(item.id for item in owned)), effective_key(rune_page))
        if key not in self._stats:
            build = ItemBuild()
            for item in owned:
                build.add(item)
            cost = total_gold(owned)
            bonus_ad = gold_correction_ad(cost, self.reference_cost(stage))
            level = LUCIAN_LEVEL_BY_STAGE[stage]
            stats = combine_stats(self.champion.stats_at_level(level), build, rune_page, bonus_ad)
            self._stats[key] = (build, stats, bonus_ad, cost)
        return self._stats[key]

    def stage_ability_haste(self, stage: int, owned: Sequence[Item], rune_page: Optional[RunePage]) -> float:
        """실제 스킬 가속 (룬·다재다능·끝없는 갈망·쇼진의 창 기본 스킬 가속 포함, 골드 보정 공격력은 제외)."""
        build = ItemBuild()
        for item in owned:
            build.add(item)
        stats = combine_stats(self.champion.stats_at_level(LUCIAN_LEVEL_BY_STAGE[stage]), build, rune_page)
        return stats.ability_haste + stats.basic_ability_haste

    def stage_matchups(
        self,
        stage: int,
        owned: Sequence[Item],
        rune_page: Optional[RunePage],
        opponents: Sequence[OpponentSpec],
    ) -> Tuple[MatchupResult, ...]:
        """단계 아이템 구성 하나를 상대마다 평가 (캐시)."""
        key_items = tuple(sorted(item.id for item in owned))
        page_key = effective_key(rune_page)
        level = LUCIAN_LEVEL_BY_STAGE[stage]
        results = []
        for spec in opponents:
            key = (stage, key_items, page_key, spec.target_key(stage))
            cached = self._cache.get(key)
            if cached is None:
                self.cache_misses += 1
                build, stats, _, _ = self._stage_stats(stage, owned, rune_page)
                target = self.target(spec, stage)
                times = simulate_kill_times(self.kit, level, stats, target, rune_page, build, self.max_time)
                opponent_type = self.opponent_types[spec.type_id]
                extras = spec.extras_at(stage)
                name = opponent_type.name + (
                    " + " + ", ".join(self.items[i].name for i in extras) if extras else ""
                )
                cached = MatchupResult(
                    opponent_id=spec.type_id,
                    opponent_name=name,
                    opponent_level=opponent_type.level_at(stage),
                    kill_time=times.kill_time if times.kill_reached else math.inf,
                    health25_time=times.health25_time if times.health25_reached else math.inf,
                    ultimate_damage=times.ultimate_damage,
                    ultimate_ratio=times.ultimate_damage / target.max_health,
                )
                self._cache[key] = cached
            else:
                self.cache_hits += 1
            results.append(cached)
        return tuple(results)

    def _evaluate_stage(
        self, plan: BuildPlan, stage: int, rune_page: Optional[RunePage], opponents: Sequence[OpponentSpec]
    ) -> StageResult:
        owned = self.stage_items(plan, stage, rune_page)
        _, _, bonus_ad, cost = self._stage_stats(stage, owned, rune_page)
        return StageResult(
            stage=stage,
            item_ids=tuple(item.id for item in owned),
            item_names=tuple(item.name for item in owned),
            faerie_charm=any(item.id == FAERIE_CHARM_ID for item in owned),
            cost=cost,
            reference_cost=self.reference_cost(stage),
            bonus_attack_damage=bonus_ad,
            lucian_level=LUCIAN_LEVEL_BY_STAGE[stage],
            matchups=self.stage_matchups(stage, owned, rune_page, opponents),
        )


# --- 원본 표 -------------------------------------------------------------------------


def format_time(seconds: float, max_time: float = DEFAULT_MAX_TIME) -> str:
    return f"{seconds:.2f}초" if math.isfinite(seconds) else f"못 잡음 ({max_time:.0f}초 초과)"


def to_rows(evaluations: Sequence[BuildEvaluation], max_time: float = DEFAULT_MAX_TIME) -> List[Dict[str, object]]:
    """평가 결과를 표 행(dict) 목록으로. 규칙 위반 빌드는 사유 한 줄. 시간 열은 숫자(inf=최하위)와 표시용 문자열 둘 다."""
    rows: List[Dict[str, object]] = []
    for evaluation in evaluations:
        name = evaluation.plan.name or " → ".join(evaluation.plan.cores)
        if not evaluation.is_valid:
            rows.append({"빌드": name, "평가 불가": " / ".join(evaluation.invalid_reasons)})
            continue
        for stage in evaluation.stages:
            for m in stage.matchups:
                rows.append({
                    "빌드": name,
                    "단계": f"{stage.stage}코어",
                    "아이템": ", ".join(stage.item_names),
                    "요정의 부적": stage.faerie_charm,
                    "가격": stage.cost,
                    "기준 가격": stage.reference_cost,
                    "보정 공격력": round(stage.bonus_attack_damage, 2),
                    "루시안 레벨": stage.lucian_level,
                    "상대": m.opponent_name,
                    "상대 레벨": m.opponent_level,
                    "처치 시간": m.kill_time,
                    "처치 시간 표시": format_time(m.kill_time, max_time),
                    "25% 시간": m.health25_time,
                    "25% 시간 표시": format_time(m.health25_time, max_time),
                    "R 피해": round(m.ultimate_damage, 1),
                    "R 피해 비율": round(m.ultimate_ratio, 3),
                })
    return rows
