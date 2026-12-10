"""단계적 탐색: 후보를 만들고 → 평가하고 → 약한 후보를 버리고 → 탐색 범위를 스스로 조정한다.

이미 정해진 것(보유 코어, 산 신발, 게임 시작 후 룬)은 고정하고 나머지만 탐색한다.

1. 룬 후보 좁히기: 키스톤별 대표 페이지로 작은 빔 탐색을 해 대표 빌드(probe)를 키스톤마다 만들고, 허용된 실질 룬
   페이지 전부를 대표 빌드에 적용해 점수를 매긴다. 전체 상위 K개 + 키스톤마다 상위 2개만 남긴다
   (키스톤마다 어울리는 아이템이 달라, 한 빌드 기준으로만 고르면 칼날비 같은 키스톤을 놓친다).
   스킬 가속 하한 조건이 있으면 키스톤마다 "룬이 주는 스킬 가속" 수준별 상위 페이지도 남긴다
   (가속을 룬으로 채우고 아이템은 딜에 쓰는 조합은, 룬과 아이템을 동시에 바꿔야 해서 국소 탐색으로 찾기 어렵다).
2. 빔 탐색: 남은 단계를 하나씩 늘려 가며(1코어 → 2코어 → 3코어) 신발 × 룬 후보 × 코어 조합 중
   지금까지의 가중 점수가 높은 B개 + 키스톤마다 상위 B/4개를 남긴다. 마지막 단계에서는 사용자 조건을 지키는 후보만
   남기고, 내구 아이템 조건이 있으면 내구 아이템이 이미 든 후보도 따로 B개 유지한다.
3. 국소 탐색: 키스톤마다 가장 좋은 후보와 전체 상위 후보에서 시작해 코어 하나 교체 / 코어 순서 변경 / 신발 교체 /
   룬 페이지(허용된 전부) 교체 중 가장 좋아지는 쪽으로 계속 옮겨 간다 (규칙·조건을 지키는 이웃만).
4. 범위 조정: 최소 두 번 탐색한다(두 번째는 B와 K를 두 배로). 그 뒤에도 국소 탐색이나 넓힌 빔이 결과를 개선하면
   계속 넓히고, 개선이 없거나 시간 예산이 다 되면 멈춘다.

단계 점수는 (단계, 신발, 코어 집합, 실질 룬) 단위로 캐시한다 (순서가 달라도 같은 집합이면 재사용).

진행 이벤트 (화면의 탐색 과정 표시용): on_event 콜백에 SearchEvent를 보내고 stats.trace에도 쌓는다.
- start: 탐색 공간 크기 / shortlist: 룬 후보 좁히기 / beam_stage: 빔 단계별 평가·유지·버림 수
- local_search: 국소 탐색 개선 / widen: 범위 조정 / done: 마무리 통계
콜백 안에서 쓴 시간(예: 천천히 보기 멈춤)은 시간 예산과 경과 시간에서 뺀다. 이벤트는 결과에 영향을 주지 않는다.
"""
from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from app.agent.observation import DURABLE_ITEM_IDS, ConstraintChecker, Observation
from app.agent.scoring import Scorer
from app.models.item import ItemBuild
from app.models.rune import RunePage
from app.services.build_evaluator import DORANS_BLADE_ID, LUCIAN_LEVEL_BY_STAGE, EvaluationContext
from app.services.item_rules import check_build
from app.services.rune_effects import rune_stat_bonus
from app.services.rune_pages import EffectiveKey, effective_key

DEFAULT_TIME_BUDGET = 50.0
DEFAULT_BEAM_WIDTH = 24
DEFAULT_PAGE_SHORTLIST = 6
MAX_BEAM_WIDTH = 384
PAGE_TIE_TOLERANCE = 0.005  # K등과 0.5% 이내인 룬 페이지도 후보에 남김
LOCAL_SEARCH_STARTS = 3  # 키스톤별 1등 외에 추가로 쓰는 전체 상위 시작점 수
PROBE_COUNT = 3
PAGES_PER_KEYSTONE = 2
MIN_ROUNDS = 2

PlanKey = Tuple[str, Tuple[str, ...], EffectiveKey]  # (신발, 코어 순서, 실질 룬)


@dataclass(frozen=True)
class Candidate:
    boots: str
    cores: Tuple[str, ...]
    page_key: EffectiveKey
    score: float
    stage_scores: Tuple[Tuple[int, float], ...]

    @property
    def key(self) -> PlanKey:
        return (self.boots, self.cores, self.page_key)


@dataclass(frozen=True)
class SearchEvent:
    kind: str  # start / shortlist / beam_stage / local_search / widen / done
    elapsed: float  # 탐색 시작부터의 시간 (콜백에서 멈춘 시간 제외)
    best_score: Optional[float]  # 지금까지 찾은 조건을 지키는 1등 점수
    data: Dict[str, object]


@dataclass
class SearchStats:
    rounds: int = 0
    beam_width: int = 0
    page_shortlist: int = 0
    plans_scored: int = 0
    simulations: int = 0
    cache_hits: int = 0
    elapsed: float = 0.0
    timed_out: bool = False
    improved_by_local_search: List[bool] = field(default_factory=list)
    trace: List[SearchEvent] = field(default_factory=list)


@dataclass
class SearchResult:
    best: Candidate
    pool: List[Candidate]  # 점수를 매긴 완성 빌드 전체 (점수 내림차순, 조건 만족만)
    stats: SearchStats
    pages: Dict[EffectiveKey, RunePage]


class _TimeUp(Exception):
    pass


class StagedSearch:
    def __init__(
        self,
        ctx: EvaluationContext,
        observation: Observation,
        scorer: Scorer,
        pages: Dict[EffectiveKey, RunePage],
        time_budget: float = DEFAULT_TIME_BUDGET,
        beam_width: int = DEFAULT_BEAM_WIDTH,
        page_shortlist: int = DEFAULT_PAGE_SHORTLIST,
        candidate_cores: Optional[Sequence[str]] = None,
        candidate_boots: Optional[Sequence[str]] = None,
        on_event: Optional[Callable[[SearchEvent], None]] = None,
    ):
        self.ctx = ctx
        self.on_event = on_event
        self.obs = observation
        self.scorer = scorer
        self.checker = ConstraintChecker(ctx, observation.constraints)
        self.time_budget = time_budget
        self.beam_width = beam_width
        self.page_shortlist = page_shortlist
        self.prefix = tuple(observation.owned_cores)
        self.stages = observation.remaining_stages
        self.n_cores = max(self.stages)

        if observation.rune_page is not None:
            fixed = observation.rune_page
            self.pages = {effective_key(fixed): fixed}
        else:
            self.pages = {k: p for k, p in pages.items() if self.checker.page_allowed(p)}
        if not self.pages:
            raise ValueError("조건에 맞는 룬 페이지가 없습니다.")
        boots = observation.base_boots(ctx)
        self.boots = [boots] if boots is not None else list(candidate_boots or ctx.candidate_boots)
        cores = list(candidate_cores) if candidate_cores is not None else ctx.candidate_cores
        self.free_cores = [c for c in cores if c not in self.prefix]

        self._stage_cache: Dict[Tuple, float] = {}
        self._valid_cache: Dict[Tuple, bool] = {}
        self._constraint_cache: Dict[Tuple, bool] = {}
        self.pool: Dict[PlanKey, Candidate] = {}
        self.stats = SearchStats()
        self._deadline = float("inf")  # run() 밖에서 score_plan을 부를 때는 시간 제한 없음
        self._started = time.perf_counter()
        self._paused = 0.0
        self._best_score: Optional[float] = None

    # --- 진행 이벤트 -------------------------------------------------------------------

    def _emit(self, kind: str, **data) -> None:
        event = SearchEvent(kind, time.perf_counter() - self._started - self._paused, self._best_score, data)
        self.stats.trace.append(event)
        if self.on_event is not None:
            t0 = time.perf_counter()
            self.on_event(event)
            spent = time.perf_counter() - t0
            self._paused += spent
            self._deadline += spent  # 콜백(천천히 보기 등)에서 쓴 시간은 시간 예산에서 뺌

    def _note_best(self, candidate: Optional[Candidate]) -> None:
        if candidate is not None and (self._best_score is None or candidate.score > self._best_score):
            self._best_score = candidate.score

    # --- 점수 -----------------------------------------------------------------------

    def _check_time(self) -> None:
        if time.perf_counter() > self._deadline:
            raise _TimeUp

    def valid_set(self, stage: int, boots: str, cores: Iterable[str]) -> bool:
        key = (stage, boots, tuple(sorted(cores)))
        if key not in self._valid_cache:
            ctx = self.ctx
            owned = [ctx.items[DORANS_BLADE_ID], ctx.items[ctx.boots_at(boots, stage)], *(ctx.items[i] for i in key[2])]
            self._valid_cache[key] = not check_build(owned)
        return self._valid_cache[key]

    def stage_score(self, stage: int, boots: str, cores: Sequence[str], page_key: EffectiveKey) -> float:
        key = (stage, boots, tuple(sorted(cores)), page_key)
        cached = self._stage_cache.get(key)
        if cached is None:
            self._check_time()
            page = self.pages[page_key]
            owned = self.ctx.stage_owned(boots, key[2], stage, page)
            matchups = self.ctx.stage_matchups(stage, owned, page, self.obs.opponents)
            cached = self.scorer.stage_score(stage, matchups)
            self._stage_cache[key] = cached
        return cached

    def satisfies(self, boots: str, cores: Tuple[str, ...], page_key: EffectiveKey) -> bool:
        key = (boots, tuple(sorted(cores)), page_key)
        if key not in self._constraint_cache:
            self._constraint_cache[key] = self.checker.ok(boots, cores, self.pages[page_key])
        return self._constraint_cache[key]

    def feasible(self, boots: str, cores: Tuple[str, ...], page_key: EffectiveKey) -> bool:
        return (
            len(set(cores)) == len(cores)
            and all(self.valid_set(s, boots, cores[:s]) for s in self.stages)
            and self.satisfies(boots, cores, page_key)
        )

    def score_plan(self, boots: str, cores: Tuple[str, ...], page_key: EffectiveKey) -> Candidate:
        key = (boots, cores, page_key)
        if key in self.pool:
            return self.pool[key]
        stage_scores = tuple((s, self.stage_score(s, boots, cores[:s], page_key)) for s in self.stages)
        candidate = Candidate(boots, cores, page_key, self.scorer.total(dict(stage_scores)), stage_scores)
        self.pool[key] = candidate
        self.stats.plans_scored += 1
        return candidate

    # --- 1. 룬 후보 --------------------------------------------------------------------

    def _keystone_representatives(self) -> List[EffectiveKey]:
        seen, reps = set(), []
        for key, page in self.pages.items():
            if page.keystone.key not in seen:
                seen.add(page.keystone.key)
                reps.append(key)
        return reps

    def shortlist_pages(self, k: int) -> List[EffectiveKey]:
        if len(self.pages) <= k:
            self._emit("shortlist", total=len(self.pages), probes=0, kept=len(self.pages))
            return list(self.pages)
        probe_states = self._beam(self._keystone_representatives(), width=max(8, k), constrained=False)
        probes: List[Tuple[str, Tuple[str, ...]]] = []
        probe_keystones = set()
        for c in sorted(probe_states, key=lambda c: c.score, reverse=True):  # 전체 상위 + 키스톤마다 1등
            keystone = self.pages[c.page_key].keystone.key
            build = (c.boots, c.cores)
            if build not in probes and (len(probes) < PROBE_COUNT or keystone not in probe_keystones):
                probes.append(build)
                probe_keystones.add(keystone)
        ranking = []
        for page_key in self.pages:
            best = max(self.score_plan(b, cores, page_key).score for b, cores in probes)
            ranking.append((best, page_key))
        ranking.sort(reverse=True)
        cutoff = ranking[k - 1][0] * (1 - PAGE_TIE_TOLERANCE)
        chosen = [key for score, key in ranking if score >= cutoff][: max(k, 1) * 2]
        per_group: Dict[Tuple, int] = {}
        haste_matters = self.obs.constraints.min_ability_haste is not None
        level = LUCIAN_LEVEL_BY_STAGE[self.n_cores]
        for score, key in ranking:
            page = self.pages[key]
            group: Tuple = (page.keystone.key,)
            if haste_matters:  # 룬 스킬 가속 수준별로도 상위 페이지 유지
                group += (round(rune_stat_bonus(page, level, ItemBuild()).ability_haste, 3),)
            if per_group.get(group, 0) < PAGES_PER_KEYSTONE:
                per_group[group] = per_group.get(group, 0) + 1
                if key not in chosen:
                    chosen.append(key)
        self._emit("shortlist", total=len(self.pages), probes=len(probes), kept=len(chosen))
        return chosen

    # --- 2. 빔 탐색 --------------------------------------------------------------------

    def _beam(self, page_keys: Sequence[EffectiveKey], width: int, constrained: bool = True) -> List[Candidate]:
        """constrained=False는 룬 후보를 고르기 위한 대표 빌드용 (진행 이벤트를 보내지 않음)."""
        # 상태: (부분 점수, 신발, 코어 순서, 실질 룬)
        states = [(0.0, b, self.prefix, p) for b in self.boots for p in page_keys]
        need_durable = constrained and self.obs.constraints.require_durable
        for stage in self.stages:
            expanded = []
            for partial, boots, cores, page_key in states:
                for core in self.free_cores:
                    if core in cores:
                        continue
                    new_cores = cores + (core,)
                    if not self.valid_set(stage, boots, new_cores):
                        continue
                    w = self.scorer.stage_weights[stage]
                    expanded.append(
                        (partial + w * self.stage_score(stage, boots, new_cores, page_key), boots, new_cores, page_key)
                    )
            evaluated = len(expanded)
            if stage == self.n_cores and constrained:
                expanded = [s for s in expanded if self.satisfies(s[1], s[2], s[3])]
            passed = len(expanded)
            expanded.sort(key=lambda s: s[0], reverse=True)
            kept = expanded[:width]
            quota = max(1, width // 4)
            per_keystone: Dict[str, int] = {}
            kept_set = set(kept)
            for state in expanded:  # 키스톤마다 상위 B/4개도 유지 (다양성)
                keystone = self.pages[state[3]].keystone.key
                if per_keystone.get(keystone, 0) < quota:
                    per_keystone[keystone] = per_keystone.get(keystone, 0) + 1
                    if state not in kept_set:
                        kept.append(state)
                        kept_set.add(state)
            if need_durable and stage < self.n_cores:
                durable = [s for s in expanded if any(c in DURABLE_ITEM_IDS for c in s[2]) or s[1] in DURABLE_ITEM_IDS]
                kept += [s for s in durable[:width] if s not in kept_set]
            if constrained:
                self._emit("beam_stage", round=self.stats.rounds, stage=stage, evaluated=evaluated, passed=passed,
                           kept=len(kept), dropped=evaluated - len(kept), width=width, pages=len(page_keys))
            states = kept
        return [self.score_plan(b, cores, p) for _, b, cores, p in states]

    # --- 3. 국소 탐색 ------------------------------------------------------------------

    def _neighbors(self, c: Candidate) -> Iterable[Tuple[str, Tuple[str, ...], EffectiveKey]]:
        fixed = len(self.prefix)
        free = list(c.cores[fixed:])
        for i in range(len(free)):
            for core in self.free_cores:
                if core not in c.cores:
                    new_free = free[:i] + [core] + free[i + 1:]
                    yield c.boots, self.prefix + tuple(new_free), c.page_key
        for perm in itertools.permutations(free):
            if list(perm) != free:
                yield c.boots, self.prefix + perm, c.page_key
        for boots in self.boots:
            if boots != c.boots:
                yield boots, c.cores, c.page_key
        for page_key in self.pages:
            if page_key != c.page_key:
                yield c.boots, c.cores, page_key

    def local_search(self, start: Candidate) -> Candidate:
        current = start
        self.last_moves = 0
        while True:
            best = current
            for boots, cores, page_key in self._neighbors(current):
                if not self.feasible(boots, cores, page_key):
                    continue
                candidate = self.score_plan(boots, cores, page_key)
                if candidate.score > best.score + 1e-12:
                    best = candidate
            if best is current:
                return current
            current = best
            self.last_moves += 1

    # --- 전체 ------------------------------------------------------------------------

    def run(self) -> SearchResult:
        start = time.perf_counter()
        self._deadline = start + self.time_budget
        self._started = start
        self._paused = 0.0
        width, k = self.beam_width, self.page_shortlist
        best: Optional[Candidate] = None
        sim_before = self.ctx.cache_misses
        hits_before = self.ctx.cache_hits
        self._emit("start", pages=len(self.pages), boots=len(self.boots), cores=len(self.free_cores),
                   stages=list(self.stages), fixed_cores=len(self.prefix))
        try:
            while True:
                self.stats.rounds += 1
                shortlist = self.shortlist_pages(k)
                self.stats.page_shortlist = len(shortlist)
                self.stats.beam_width = width
                beam = self._beam(shortlist, width)
                if not beam:
                    if width >= MAX_BEAM_WIDTH:
                        raise ValueError("조건을 지키는 빌드를 찾지 못했습니다.")
                    width *= 2
                    continue
                beam = sorted(beam, key=lambda c: c.score, reverse=True)
                beam_best = beam[0]
                self._note_best(beam_best)
                starts: List[Candidate] = []
                keystones_started = set()
                for c in beam:  # 키스톤마다 가장 좋은 후보
                    keystone = self.pages[c.page_key].keystone.key
                    if keystone not in keystones_started:
                        keystones_started.add(keystone)
                        starts.append(c)
                extra = 0
                for c in beam:  # 전체 상위 (코어 집합이 다른 것)
                    if extra == LOCAL_SEARCH_STARTS:
                        break
                    if all(set(c.cores) != set(s.cores) or c.boots != s.boots for s in starts):
                        starts.append(c)
                        extra += 1
                moves = 0
                results = []
                for s in starts:
                    results.append(self.local_search(s))
                    moves += self.last_moves
                polished = max(results, key=lambda c: c.score)
                improved = polished.score > beam_best.score + 1e-12
                self._note_best(polished)
                self._emit("local_search", round=self.stats.rounds, starts=len(starts), moves=moves,
                           before=beam_best.score, after=polished.score)
                self.stats.improved_by_local_search.append(improved)
                better_than_before = best is None or polished.score > best.score + 1e-12
                if better_than_before:
                    best = polished
                if self.stats.rounds >= MIN_ROUNDS and (not better_than_before or width >= MAX_BEAM_WIDTH):
                    break
                self._emit("widen", round=self.stats.rounds, width_from=width, width_to=width * 2,
                           pages_from=k, pages_to=k * 2, improved=better_than_before)
                width, k = width * 2, k * 2
        except _TimeUp:
            self.stats.timed_out = True
            if best is None:
                feasible = [c for c in self.pool.values() if self.feasible(*c.key)]
                if not feasible:
                    raise TimeoutError("시간 예산 안에 조건을 지키는 빌드를 하나도 찾지 못했습니다.")
                best = max(feasible, key=lambda c: c.score)
        self.stats.elapsed = time.perf_counter() - start - self._paused
        self.stats.simulations = self.ctx.cache_misses - sim_before
        self.stats.cache_hits = self.ctx.cache_hits - hits_before
        self._note_best(best)
        self._emit("done", plans=self.stats.plans_scored, simulations=self.stats.simulations,
                   cache_hits=self.stats.cache_hits, rounds=self.stats.rounds, timed_out=self.stats.timed_out)
        pool = sorted(
            (c for c in self.pool.values() if len(c.cores) == self.n_cores and self.feasible(*c.key)),
            key=lambda c: c.score, reverse=True,
        )
        return SearchResult(best=best, pool=pool, stats=self.stats, pages=self.pages)
