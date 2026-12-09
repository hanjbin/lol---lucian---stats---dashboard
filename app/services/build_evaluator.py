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


def _page_key(page: Optional[RunePage]) -> Tuple:
    if page is None:
        return ()
    return (page.primary_tree.key, page.secondary_tree.key, *(r.key for r in page.runes))


def _has_jack_of_all_trades(page: Optional[RunePage]) -> bool:
    return page is not None and page.get(JACK_OF_ALL_TRADES) is not None


class EvaluationContext:
    """평가에 필요한 데이터를 한 번만 불러 두고 결과를 캐시한다. 에이전트는 하나를 만들어 계속 재사용."""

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
        self.targets: Dict[Tuple[str, int], KillTarget] = {
            (type_id, stage): KillTarget.from_opponent_type(opponent_type, stage, self.items)
            for type_id, opponent_type in self.opponent_types.items()
            for stage in STAGES
        }
        self._upgrades = {item.upgrade_of: item.id for item in self.items.values() if item.upgrade_of}
        self._reference_costs: Dict[int, int] = {}
        self._cache: Dict[Tuple, MatchupResult] = {}
        self.cache_hits = 0
        self.cache_misses = 0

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
        return self._with_faerie_charm(
            [self.items[DORANS_BLADE_ID], self.items[self.boots_at(plan.boots, stage)],
             *(self.items[i] for i in plan.cores[:stage])],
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
        self, plan: BuildPlan, rune_page: Optional[RunePage] = None, stages: Sequence[int] = STAGES
    ) -> BuildEvaluation:
        reasons = self.validate(plan)
        if reasons:
            return BuildEvaluation(plan, invalid_reasons=tuple(reasons))
        return BuildEvaluation(plan, stages=tuple(self._evaluate_stage(plan, stage, rune_page) for stage in stages))

    def evaluate_many(
        self, plans: Sequence[BuildPlan], rune_page: Optional[RunePage] = None, stages: Sequence[int] = STAGES
    ) -> List[BuildEvaluation]:
        return [self.evaluate(plan, rune_page, stages) for plan in plans]

    def _evaluate_stage(self, plan: BuildPlan, stage: int, rune_page: Optional[RunePage]) -> StageResult:
        owned = self.stage_items(plan, stage, rune_page)
        cost = total_gold(owned)
        reference = self.reference_cost(stage)
        bonus_ad = gold_correction_ad(cost, reference)
        level = LUCIAN_LEVEL_BY_STAGE[stage]
        key_items = tuple(sorted(item.id for item in owned))
        page_key = _page_key(rune_page)

        stats = None
        build = None
        matchups = []
        for type_id, opponent_type in self.opponent_types.items():
            key = (stage, key_items, page_key, type_id)
            cached = self._cache.get(key)
            if cached is None:
                self.cache_misses += 1
                if stats is None:
                    build = ItemBuild()
                    for item in owned:
                        build.add(item)
                    stats = combine_stats(self.champion.stats_at_level(level), build, rune_page, bonus_ad)
                target = self.targets[(type_id, stage)]
                times = simulate_kill_times(self.kit, level, stats, target, rune_page, build, self.max_time)
                cached = MatchupResult(
                    opponent_id=type_id,
                    opponent_name=opponent_type.name,
                    opponent_level=opponent_type.level_at(stage),
                    kill_time=times.kill_time if times.kill_reached else math.inf,
                    health25_time=times.health25_time if times.health25_reached else math.inf,
                    ultimate_damage=times.ultimate_damage,
                    ultimate_ratio=times.ultimate_damage / target.max_health,
                )
                self._cache[key] = cached
            else:
                self.cache_hits += 1
            matchups.append(cached)

        return StageResult(
            stage=stage,
            item_ids=tuple(item.id for item in owned),
            item_names=tuple(item.name for item in owned),
            faerie_charm=any(item.id == FAERIE_CHARM_ID for item in owned),
            cost=cost,
            reference_cost=reference,
            bonus_attack_damage=bonus_ad,
            lucian_level=level,
            matchups=tuple(matchups),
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
