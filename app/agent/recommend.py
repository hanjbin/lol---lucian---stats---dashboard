"""빌드 추천 에이전트: 관찰 -> 단계적 탐색 -> 추천안 1개 + 설명 + 대안 3개.

- 대안: 추천안과 코어 아이템이 하나 이상 다르거나 핵심 룬(키스톤)이 다른 빌드만. 대안끼리도 (코어 집합, 키스톤)이 겹치지 않게
  각 묶음에서 가장 점수가 높은 것을 고른다. 순서만 다른 빌드는 대안 대신 order_variants("순서를 바꾸면")로 보여 준다.
- 내보내기 직전에 추천안과 대안 모두 아이템 규칙과 사용자 조건을 다시 검사한다 (위반이 있으면 예외).
- 다시 계획(replan): 같은 BuildAgent에 바뀐 관찰을 넣으면, 평가 캐시를 재사용해 바뀐 부분만 다시 계산한다.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from app.agent import explain
from app.agent.observation import ConstraintChecker, Observation
from app.agent.scoring import Normalizers, Scorer, matchup_time, resolve_opponent_weights
from app.agent.search import (
    DEFAULT_TIME_BUDGET,
    Candidate,
    SearchEvent,
    SearchResult,
    SearchStats,
    StagedSearch,
)
from app.models.rune import RunePage
from app.services.build_evaluator import BuildPlan, EvaluationContext
from app.services.rune_pages import EffectiveKey, effective_rune_pages


@dataclass(frozen=True)
class MatchupDetail:
    opponent_name: str
    weight: float
    time: float  # 평가 기준(끝까지 / 25%)의 시간
    ratio: float
    ultimate_damage: float
    opponent_id: str = ""
    kill_time: float = float("inf")
    health25_time: float = float("inf")


@dataclass(frozen=True)
class StageDetail:
    stage: int
    item_names: Tuple[str, ...]
    cost: int
    bonus_attack_damage: float
    faerie_charm: bool
    score: float
    matchups: Tuple[MatchupDetail, ...]


@dataclass(frozen=True)
class Alternative:
    candidate: Candidate
    rune_page: RunePage
    score_diff_pct: float  # 추천안 대비 점수 차이 (%)
    differences: Tuple[str, ...]
    highlights: Tuple[str, ...]


@dataclass(frozen=True)
class OrderVariant:
    cores: Tuple[str, ...]
    score: float
    score_diff_pct: float


@dataclass(frozen=True)
class Recommendation:
    observation: Observation
    best: Candidate
    rune_page: RunePage
    next_item: str  # 다음에 살 코어 아이템 id
    stages: Tuple[StageDetail, ...]
    alternatives: Tuple[Alternative, ...]
    order_variants: Tuple[OrderVariant, ...]
    explanation: Tuple[str, ...]
    stats: SearchStats
    normalizers_current: bool

    @property
    def score(self) -> float:
        return self.best.score

    @property
    def plan(self) -> BuildPlan:
        return BuildPlan(self.best.boots, self.best.cores)

    def text(self) -> str:
        return "\n".join(self.explanation)

    @property
    def trace(self) -> List[SearchEvent]:
        """탐색 과정 기록 (화면 표시용)."""
        return self.stats.trace


def _pct(a: float, b: float) -> float:
    return (a - b) / b * 100 if b else 0.0


class BuildAgent:
    def __init__(
        self,
        ctx: Optional[EvaluationContext] = None,
        normalizers: Optional[Normalizers] = None,
        time_budget: float = DEFAULT_TIME_BUDGET,
        pages: Optional[Dict[EffectiveKey, RunePage]] = None,
        **search_options,
    ):
        self.ctx = ctx or EvaluationContext()
        self.normalizers = normalizers or Normalizers.load()
        self.time_budget = time_budget
        self.pages = pages if pages is not None else effective_rune_pages()
        self.search_options = search_options
        self.last: Optional[Recommendation] = None

    def recommend(
        self, observation: Observation, on_event: Optional[Callable[[SearchEvent], None]] = None
    ) -> Recommendation:
        """on_event: 탐색 진행 이벤트를 받을 함수 (화면의 탐색 과정 표시, 천천히 보기)."""
        errors = observation.validate(self.ctx)
        if observation.current_stage >= 3:
            errors.append("이미 3코어를 모두 샀습니다. 추천할 단계가 없습니다.")
        if errors:
            raise ValueError(" / ".join(errors))
        scorer = Scorer(
            self.normalizers, observation.objective, observation.opponents,
            observation.remaining_stages, observation.stage_weights,
        )
        search = StagedSearch(
            self.ctx, observation, scorer, self.pages, self.time_budget, on_event=on_event, **self.search_options
        )
        result = search.run()
        rec = self._build(observation, scorer, search, result)
        self.last = rec
        return rec

    def replan(
        self, observation: Observation, on_event: Optional[Callable[[SearchEvent], None]] = None
    ) -> Recommendation:
        """관찰이 바뀌었을 때 다시 계획 (평가 캐시 재사용)."""
        return self.recommend(observation, on_event)

    def stage_details_for(self, observation: Observation, candidate: Candidate, page: RunePage) -> List[StageDetail]:
        """임의의 빌드(예: 대안)의 단계별·상대별 결과 (화면의 대안 표용, 평가 캐시 사용)."""
        scorer = Scorer(
            self.normalizers, observation.objective, observation.opponents,
            observation.remaining_stages, observation.stage_weights,
        )
        return self._stage_details(observation, scorer, candidate, page)

    # --- 결과 조립 ----------------------------------------------------------------------

    def _stage_details(self, obs: Observation, scorer: Scorer, c: Candidate, page: RunePage) -> List[StageDetail]:
        weights = resolve_opponent_weights(obs.opponents)
        details = []
        for stage in obs.remaining_stages:
            evaluation = self.ctx.evaluate(BuildPlan(c.boots, c.cores), page, (stage,), obs.opponents).stage(stage)
            details.append(StageDetail(
                stage=stage,
                item_names=evaluation.item_names,
                cost=evaluation.cost,
                bonus_attack_damage=evaluation.bonus_attack_damage,
                faerie_charm=evaluation.faerie_charm,
                score=scorer.stage_score(stage, evaluation.matchups),
                matchups=tuple(
                    MatchupDetail(m.opponent_name, w, matchup_time(m, obs.objective), scorer.ratio(stage, m),
                                  m.ultimate_damage, m.opponent_id, m.kill_time, m.health25_time)
                    for w, m in zip(weights, evaluation.matchups)
                ),
            ))
        return details

    def _verify(self, obs: Observation, checker: ConstraintChecker, c: Candidate, page: RunePage) -> None:
        problems = self.ctx.validate(BuildPlan(c.boots, c.cores)) + checker.violations(c.boots, c.cores, page)
        if tuple(c.cores[: obs.current_stage]) != tuple(obs.owned_cores):
            problems.append("보유 코어가 바뀌었습니다.")
        base_boots = obs.base_boots(self.ctx)
        if base_boots is not None and c.boots != base_boots:
            problems.append("산 신발이 바뀌었습니다.")
        if problems:
            raise RuntimeError("추천 결과가 규칙을 어깁니다: " + " / ".join(problems))

    def _alternatives(
        self, obs: Observation, scorer: Scorer, result: SearchResult, best: Candidate
    ) -> List[Alternative]:
        pages = result.pages
        best_group = (frozenset(best.cores), pages[best.page_key].keystone.key)
        seen = {best_group}
        best_details = self._stage_details(obs, scorer, best, pages[best.page_key])
        alternatives = []
        for c in result.pool:
            group = (frozenset(c.cores), pages[c.page_key].keystone.key)
            if group in seen:
                continue
            seen.add(group)
            page = pages[c.page_key]
            details = self._stage_details(obs, scorer, c, page)
            alternatives.append(Alternative(
                candidate=c,
                rune_page=page,
                score_diff_pct=_pct(c.score, best.score),
                differences=tuple(explain.differences(self.ctx, best, pages[best.page_key], c, page)),
                highlights=tuple(explain.highlights(best_details, details)),
            ))
            if len(alternatives) == 3:
                break
        return alternatives

    def _order_variants(self, obs: Observation, search: StagedSearch, best: Candidate) -> List[OrderVariant]:
        fixed = obs.current_stage
        variants = []
        for perm in itertools.permutations(best.cores[fixed:]):
            cores = best.cores[:fixed] + perm
            if cores == best.cores or not search.feasible(best.boots, cores, best.page_key):
                continue
            c = search.score_plan(best.boots, cores, best.page_key)
            variants.append(OrderVariant(cores, c.score, _pct(c.score, best.score)))
        return sorted(variants, key=lambda v: v.score, reverse=True)

    def _build(self, obs: Observation, scorer: Scorer, search: StagedSearch, result: SearchResult) -> Recommendation:
        best = result.best
        page = result.pages[best.page_key]
        self._verify(obs, search.checker, best, page)
        alternatives = self._alternatives(obs, scorer, result, best)
        for alt in alternatives:
            self._verify(obs, search.checker, alt.candidate, alt.rune_page)
        stages = self._stage_details(obs, scorer, best, page)
        variants = self._order_variants(obs, search, best)
        swaps = explain.swap_analysis(self.ctx, search, best)
        rec_without_text = dict(
            observation=obs, best=best, rune_page=page, next_item=best.cores[obs.current_stage],
            stages=tuple(stages), alternatives=tuple(alternatives), order_variants=tuple(variants),
            stats=result.stats, normalizers_current=self.normalizers.is_current,
        )
        lines = explain.explanation(self.ctx, scorer, swaps, **rec_without_text)
        return Recommendation(explanation=tuple(lines), **rec_without_text)
