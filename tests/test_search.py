"""단계적 탐색 테스트 (작은 탐색 공간 + 가짜 정규화 기준, 같은 공간의 무차별 대입과 비교).

실제 전체 공간 검증(전수 탐색 10개 시나리오, 60초)은 scripts/validate_agent.py에서 한다.
"""
import itertools

import pytest

from app.agent.observation import ConstraintChecker, Observation, UserConstraints
from app.services.build_evaluator import BuildPlan, EvaluationContext, OpponentSpec
from app.services.rune_pages import effective_key, effective_rune_pages
from tests.agent_helpers import brute_force_best, fixed_page, flat_normalizers, make_search, small_pages


@pytest.fixture(scope="module")
def ctx():
    return EvaluationContext()


@pytest.fixture(scope="module")
def pages():
    return small_pages()


@pytest.fixture(scope="module")
def norms():
    return flat_normalizers()


OBSERVATIONS = {
    "탱커": Observation((OpponentSpec("tank"),)),
    "섞임 25%": Observation((OpponentSpec("tank", 0.5), OpponentSpec("squishy", 0.5)), "health_25", "초반"),
    "내구 필수": Observation((OpponentSpec("bruiser"),), constraints=UserConstraints(require_durable=True)),
    "다재다능": Observation((OpponentSpec("squishy"),), constraints=UserConstraints(min_jack_of_all_trades=10)),
    "숫자 가중치": Observation((OpponentSpec("meta_bruiser"),), stage_weights=(0.1, 0.1, 0.8)),
}


@pytest.mark.parametrize("label", list(OBSERVATIONS))
def test_staged_search_finds_the_brute_force_best_in_a_small_space(ctx, pages, norms, label):
    obs = OBSERVATIONS[label]
    staged = make_search(ctx, obs, norms, pages).run()
    brute = brute_force_best(ctx, obs, norms, pages)
    assert staged.best.score == pytest.approx(brute.score, rel=1e-9)


def test_fixed_prefix_boots_and_page_are_respected(ctx, pages, norms):
    page = fixed_page()
    obs = Observation((OpponentSpec("tank"),), owned_cores=("6672",), owned_boots="3172", rune_page=page)
    result = make_search(ctx, obs, norms, pages).run()
    assert result.best.cores[0] == "6672" and result.best.boots == "3006"
    assert result.best.page_key == effective_key(page)
    assert dict(result.best.stage_scores).keys() == {2, 3}


def test_search_respects_item_rules_and_constraints(ctx, pages, norms):
    obs = OBSERVATIONS["내구 필수"]
    result = make_search(ctx, obs, norms, pages).run()
    checker = ConstraintChecker(ctx, obs.constraints)
    assert result.pool
    for c in result.pool[:50]:
        assert ctx.validate(BuildPlan(c.boots, c.cores)) == []
        assert checker.ok(c.boots, c.cores, result.pages[c.page_key])


def test_jack_constraint_only_uses_jack_pages(ctx, pages, norms):
    result = make_search(ctx, OBSERVATIONS["다재다능"], norms, pages).run()
    assert all("JackOfAllTrades" in key for key in result.pages)


def test_search_runs_at_least_two_rounds_and_reports_stats(ctx, pages, norms):
    result = make_search(ctx, OBSERVATIONS["탱커"], norms, pages).run()
    assert result.stats.rounds >= 2 and result.stats.plans_scored > 0 and not result.stats.timed_out


def test_zero_time_budget_gives_up_cleanly(pages, norms):
    with pytest.raises(TimeoutError):
        make_search(EvaluationContext(), OBSERVATIONS["탱커"], norms, pages, time_budget=0.0).run()


def test_haste_constraint_keeps_haste_rune_pages_in_the_shortlist(ctx, norms):
    # 가속을 룬(전설: 가속)으로 채우고 아이템은 딜에 쓰는 조합은 룬과 아이템을 같이 바꿔야 해서,
    # 룬 후보에 가속 수준별 페이지가 남아 있어야 찾을 수 있다.

    wanted = {("CutDown", "LegendAlacrity", "LethalTempo"), ("CutDown", "LegendHaste", "LethalTempo"),
              ("CutDown", "LegendAlacrity", "PressTheAttack"), ("CutDown", "LegendHaste", "PressTheAttack")}
    pages = {k: p for k, p in effective_rune_pages().items() if k in wanted}
    obs = Observation((OpponentSpec("squishy"), OpponentSpec("bruiser")),
                      constraints=UserConstraints(min_ability_haste=35))
    cores = ["6672", "3095", "3078", "6694", "3031", "3036"]
    search = make_search(ctx, obs, norms, pages, page_shortlist=1, candidate_cores=cores)
    shortlist = search.shortlist_pages(1)
    assert any("LegendHaste" in k for k in shortlist) and any("LegendAlacrity" in k for k in shortlist)
    staged = search.run()
    best = None  # 같은 작은 공간(코어 6종 × 룬 4종)의 무차별 대입 1등
    for boots in search.boots:
        for page_key in search.pages:
            for combo in itertools.permutations(cores, 3):
                if search.feasible(boots, combo, page_key):
                    c = search.score_plan(boots, combo, page_key)
                    best = c if best is None or c.score > best.score else best
    assert staged.best.score == pytest.approx(best.score, rel=1e-9)


# --- 진행 이벤트 (화면의 탐색 과정 표시용) ----------------------------------------------------

import time  # noqa: E402

from app.agent.search import SearchEvent  # noqa: E402


def test_events_do_not_change_the_result(ctx, pages, norms):
    obs = OBSERVATIONS["섞임 25%"]
    events = []
    with_events = make_search(EvaluationContext(), obs, norms, pages, on_event=events.append).run()
    without = make_search(EvaluationContext(), obs, norms, pages).run()
    assert with_events.best == without.best
    assert [c.key for c in with_events.pool] == [c.key for c in without.pool]
    assert events == with_events.stats.trace and all(isinstance(e, SearchEvent) for e in events)


def test_event_sequence_and_counts(ctx, pages, norms):
    result = make_search(EvaluationContext(), OBSERVATIONS["내구 필수"], norms, pages).run()
    trace = result.stats.trace
    kinds = [e.kind for e in trace]
    assert kinds[0] == "start" and kinds[-1] == "done"
    assert {"shortlist", "beam_stage", "local_search"} <= set(kinds)
    assert kinds.count("local_search") == result.stats.rounds
    assert kinds.count("widen") == result.stats.rounds - 1
    for e in trace:
        if e.kind == "beam_stage":
            assert e.data["kept"] <= e.data["evaluated"]
            assert e.data["dropped"] == e.data["evaluated"] - e.data["kept"]
            assert e.data["passed"] <= e.data["evaluated"]
    stages = [e.data["stage"] for e in trace if e.kind == "beam_stage" and e.data["round"] == 1]
    assert stages == [1, 2, 3]
    scores = [e.best_score for e in trace if e.best_score is not None]
    assert scores == sorted(scores) and scores[-1] == pytest.approx(result.best.score)
    done = trace[-1].data
    assert done["plans"] == result.stats.plans_scored and done["simulations"] == result.stats.simulations


def test_pauses_in_the_callback_do_not_use_the_time_budget(pages, norms):
    obs = OBSERVATIONS["탱커"]
    normal = make_search(EvaluationContext(), obs, norms, pages).run()
    pause = 0.15
    started = time.perf_counter()
    slow = make_search(EvaluationContext(), obs, norms, pages, time_budget=normal.stats.elapsed + 1.0,
                       on_event=lambda e: time.sleep(pause)).run()
    wall = time.perf_counter() - started
    total_pause = pause * len(slow.stats.trace)
    assert total_pause > normal.stats.elapsed + 1.0  # 멈춘 시간이 예산보다 길어도
    assert not slow.stats.timed_out and slow.best == normal.best  # 끊기지 않고 같은 결과
    assert slow.stats.elapsed < wall - total_pause * 0.9  # 경과 시간에서도 멈춘 시간은 뺌
