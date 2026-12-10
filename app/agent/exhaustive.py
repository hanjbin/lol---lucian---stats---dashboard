"""전수 탐색 (단계적 탐색 검증용).

- 표 경로: 상대가 기본 유형뿐이면(추가 아이템 없음) 전수 평가 표(app/agent/table.py)로 모든 빌드
  (신발 × 코어 3개 순서 × 실질 룬 페이지)를 바로 채점한다. 보유 코어·신발·룬 고정과 사용자 조건도 표에서 걸러 낸다.
- 직접 경로: 상대가 방어 아이템을 더 산 경우처럼 표에 없는 상대는, 고정된 부분을 뺀 나머지 공간을
  같은 채점 함수(StagedSearch.score_plan)로 전부 평가한다 (보유 코어가 있어 공간이 작을 때만).
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np

from app.agent.observation import DURABLE_ITEM_IDS, Observation
from app.agent.scoring import Normalizers, Scorer, resolve_opponent_weights
from app.agent.search import Candidate, StagedSearch
from app.agent.table import OBJECTIVE_INDEX, ExhaustiveTable
from app.models.rune import RunePage
from app.services.build_evaluator import EvaluationContext
from app.services.rune_pages import EffectiveKey, effective_key

DIRECT_LIMIT = 300_000  # 직접 경로에서 평가할 최대 (빌드 × 룬) 수


@dataclass(frozen=True)
class ExhaustiveResult:
    ranking: Tuple[Tuple[float, str, Tuple[str, ...], EffectiveKey], ...]  # (점수, 신발, 코어 순서, 실질 룬) 상위

    @property
    def best(self) -> Tuple[float, str, Tuple[str, ...], EffectiveKey]:
        return self.ranking[0]


class _PlanIndex:
    """표의 구성 번호로 표현한 모든 빌드 (신발, 코어 순서)."""

    def __init__(self, table: ExhaustiveTable):
        idx = {s: table.set_index(s) for s in table.sets}
        boots, cores, i1, i2, i3 = [], [], [], [], []
        for b, combo in table.sets[3]:
            for perm in itertools.permutations(combo):
                k1 = (b, tuple(sorted(perm[:1])))
                k2 = (b, tuple(sorted(perm[:2])))
                if k1 in idx[1] and k2 in idx[2]:
                    boots.append(b)
                    cores.append(perm)
                    i1.append(idx[1][k1])
                    i2.append(idx[2][k2])
                    i3.append(idx[3][(b, combo)])
        self.boots = boots
        self.cores = cores
        self.set_idx = {1: np.array(i1), 2: np.array(i2), 3: np.array(i3)}


_PLAN_INDEX: Dict[int, _PlanIndex] = {}


def _plan_index(table: ExhaustiveTable) -> _PlanIndex:
    if id(table) not in _PLAN_INDEX:
        _PLAN_INDEX[id(table)] = _PlanIndex(table)
    return _PLAN_INDEX[id(table)]


def _ratios(times: np.ndarray, best: float) -> np.ndarray:
    """scoring.time_ratio와 같은 식 (못 잡으면 0)."""
    if np.any(times <= 0):
        raise ValueError("처치 시간이 0초인 구성이 있습니다.")
    with np.errstate(invalid="ignore"):
        return np.where(np.isfinite(times), best / times, 0.0)


def table_search(
    observation: Observation,
    table: ExhaustiveTable,
    normalizers: Normalizers,
    ctx: EvaluationContext,
    top: int = 20,
) -> ExhaustiveResult:
    obs = observation
    if any(spec.extra_items for spec in obs.opponents):
        raise ValueError("표에는 추가 아이템을 산 상대가 없습니다 (직접 경로 사용).")
    plans = _plan_index(table)
    stages = obs.remaining_stages
    stage_w = Scorer(normalizers, obs.objective, obs.opponents, stages, obs.stage_weights).stage_weights
    opp_w = resolve_opponent_weights(obs.opponents)
    o = OBJECTIVE_INDEX[obs.objective]
    t_index = {t: i for i, t in enumerate(table.type_ids)}

    # 단계별 구성 점수 (구성, 페이지)
    set_scores = {}
    for s in stages:
        acc = np.zeros(table.times[s].shape[:2], dtype=np.float64)
        for w, spec in zip(opp_w, obs.opponents):
            best = normalizers.best(obs.objective, s, spec.type_id)
            acc += w * _ratios(table.times[s][:, :, t_index[spec.type_id], o].astype(np.float64), best)
        set_scores[s] = acc

    # 빌드 마스크 (보유 코어, 신발 고정, 내구 아이템)
    mask = np.ones(len(plans.cores), dtype=bool)
    prefix = tuple(obs.owned_cores)
    if prefix:
        mask &= np.array([c[: len(prefix)] == prefix for c in plans.cores])
    base_boots = obs.base_boots(ctx)
    if base_boots is not None:
        mask &= np.array([b == base_boots for b in plans.boots])
    if obs.constraints.require_durable:
        mask &= np.array([
            b in DURABLE_ITEM_IDS or ctx.boots_at(b, 3) in DURABLE_ITEM_IDS or any(i in DURABLE_ITEM_IDS for i in c)
            for b, c in zip(plans.boots, plans.cores)
        ])
    plan_ids = np.nonzero(mask)[0]

    # 페이지 마스크 (룬 고정, 다재다능 조건)
    page_ids = list(range(len(table.page_keys)))
    if obs.rune_page is not None:
        page_ids = [table.page_keys.index(effective_key(obs.rune_page))]
    if obs.constraints.requires_jack_of_all_trades:
        page_ids = [p for p in page_ids if "JackOfAllTrades" in table.page_keys[p]]

    i3 = plans.set_idx[3][plan_ids]
    results: List[Tuple[float, int, int]] = []
    for p in page_ids:
        score = np.zeros(len(plan_ids))
        for s in stages:
            score += stage_w[s] * set_scores[s][plans.set_idx[s][plan_ids], p]
        ok = np.ones(len(plan_ids), dtype=bool)
        c = obs.constraints
        if c.requires_jack_of_all_trades:
            ok &= table.stacks[i3, p] >= c.min_jack_of_all_trades
        if c.min_ability_haste is not None:
            ok &= table.haste[i3, p] >= np.float32(c.min_ability_haste) - 1e-4
        score = np.where(ok, score, -np.inf)
        k = min(top, len(score))
        for j in np.argpartition(-score, k - 1)[:k]:
            if np.isfinite(score[j]):
                results.append((float(score[j]), int(plan_ids[j]), p))
    results.sort(reverse=True)
    ranking = tuple(
        (score, plans.boots[i], tuple(plans.cores[i]), table.page_keys[p]) for score, i, p in results[:top]
    )
    if not ranking:
        raise ValueError("조건을 지키는 빌드가 없습니다.")
    return ExhaustiveResult(ranking)


def direct_search(
    observation: Observation,
    ctx: EvaluationContext,
    normalizers: Normalizers,
    pages: Dict[EffectiveKey, RunePage],
    top: int = 20,
    **candidates,
) -> ExhaustiveResult:
    """candidates: candidate_cores / candidate_boots로 범위를 줄일 수 있음 (테스트용)."""
    obs = observation
    scorer = Scorer(normalizers, obs.objective, obs.opponents, obs.remaining_stages, obs.stage_weights)
    search = StagedSearch(ctx, obs, scorer, pages, time_budget=float("inf"), **candidates)
    free_slots = 3 - len(search.prefix)
    combos = list(itertools.permutations(search.free_cores, free_slots))
    size = len(combos) * len(search.boots) * len(search.pages)
    if size > DIRECT_LIMIT:
        raise ValueError(f"직접 전수 탐색 공간이 너무 큽니다: {size}")
    scored: List[Candidate] = []
    for boots in search.boots:
        for page_key in search.pages:
            for combo in combos:
                cores = search.prefix + combo
                if search.feasible(boots, cores, page_key):
                    scored.append(search.score_plan(boots, cores, page_key))
    scored.sort(key=lambda c: c.score, reverse=True)
    if not scored:
        raise ValueError("조건을 지키는 빌드가 없습니다.")
    return ExhaustiveResult(tuple((c.score, c.boots, c.cores, c.page_key) for c in scored[:top]))


def exhaustive_search(
    observation: Observation,
    ctx: EvaluationContext,
    normalizers: Normalizers,
    pages: Dict[EffectiveKey, RunePage],
    table: Optional[ExhaustiveTable] = None,
    top: int = 20,
) -> ExhaustiveResult:
    if table is not None and not any(spec.extra_items for spec in observation.opponents):
        return table_search(observation, table, normalizers, ctx, top)
    return direct_search(observation, ctx, normalizers, pages, top)
