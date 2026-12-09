"""에이전트 테스트 공용: 작은 탐색 공간, 가짜 정규화 기준, 고정 룬 페이지."""
import itertools

from app.agent.scoring import OBJECTIVES, Normalizers, Scorer
from app.agent.search import StagedSearch
from app.models.rune import RunePage, RuneTree
from app.services.rune_pages import effective_rune_pages

CORES = ["6672", "3031", "3036", "3033", "3153", "3181", "6676", "3161"]
BOOTS = ["3006", "3047", "3009"]
OPTIONS = {"candidate_cores": CORES, "candidate_boots": BOOTS}


def small_pages():
    """키스톤 3종 × 2개 + 다재다능 페이지 1개."""
    picked, per_keystone = {}, {}
    for key, page in effective_rune_pages().items():
        ks = page.keystone.key
        if ks in ("PressTheAttack", "LethalTempo", "Conqueror") and per_keystone.get(ks, 0) < 2:
            picked[key] = page
            per_keystone[ks] = per_keystone.get(ks, 0) + 1
        if "JackOfAllTrades" in key and ks == "PressTheAttack" and not any("JackOfAllTrades" in k for k in picked):
            picked[key] = page
    return picked


def flat_normalizers():
    flat = {s: {t: 1.0 for t in ("squishy", "bruiser", "tank", "meta_bruiser")} for s in (1, 2, 3)}
    return Normalizers({o: flat for o in OBJECTIVES})


def fixed_page() -> RunePage:
    trees = RuneTree.load_all()
    precision, domination = trees["Precision"], trees["Domination"]
    return RunePage(
        primary_tree=precision,
        keystone=precision.rune("PressTheAttack"),
        primary_runes=tuple(precision.rune(k) for k in ("Triumph", "LegendAlacrity", "CoupDeGrace")),
        secondary_tree=domination,
        secondary_runes=tuple(domination.rune(k) for k in ("SuddenImpact", "TreasureHunter")),
    )


def make_search(ctx, obs, norms, pages, **kw):
    scorer = Scorer(norms, obs.objective, obs.opponents, obs.remaining_stages, obs.stage_weights)
    return StagedSearch(ctx, obs, scorer, pages, **{**OPTIONS, **kw})


def brute_force_best(ctx, obs, norms, pages):
    """같은 작은 공간의 모든 빌드 × 룬을 같은 채점 함수로 평가한 1등."""
    search = make_search(ctx, obs, norms, pages, time_budget=float("inf"))
    best = None
    for boots in search.boots:
        for page_key in search.pages:
            for combo in itertools.permutations(search.free_cores, 3 - len(search.prefix)):
                cores = search.prefix + combo
                if search.feasible(boots, cores, page_key):
                    c = search.score_plan(boots, cores, page_key)
                    if best is None or c.score > best.score:
                        best = c
    return best
