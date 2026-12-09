"""전수 탐색(검증용) 테스트: 표 경로와 직접 경로가 같은 1등을 내는지, 시나리오 파일이 올바른지."""
import pytest

from app.agent.exhaustive import direct_search, exhaustive_search, table_search
from app.agent.observation import Observation, UserConstraints
from app.agent.scenarios import load_scenarios
from app.agent.table import build_table
from app.services.build_evaluator import EvaluationContext, OpponentSpec
from app.services.rune_pages import effective_key
from tests.agent_helpers import OPTIONS, brute_force_best, fixed_page, flat_normalizers, small_pages

TABLE_CORES = ["6672", "3031", "3036", "3033", "6676"]
TABLE_BOOTS = ["3006", "3047", "3158"]  # 명석함의 아이오니아 장화: 스킬 가속 조건 확인용


@pytest.fixture(scope="module")
def ctx():
    return EvaluationContext()


@pytest.fixture(scope="module")
def small():
    pages = {**small_pages(), effective_key(fixed_page()): fixed_page()}
    table = build_table(TABLE_BOOTS, TABLE_CORES, list(pages), processes=4)
    return table, pages


@pytest.mark.parametrize("obs", [
    Observation((OpponentSpec("tank"),)),
    Observation((OpponentSpec("tank", 0.3), OpponentSpec("squishy", 0.7)), "health_25", "후반"),
    Observation((OpponentSpec("bruiser"),), constraints=UserConstraints(require_durable=True)),
    Observation((OpponentSpec("squishy"),), constraints=UserConstraints(min_jack_of_all_trades=10)),
    Observation((OpponentSpec("bruiser"),), constraints=UserConstraints(min_ability_haste=20)),
    Observation((OpponentSpec("tank"),), owned_cores=("6672",), owned_boots="3006", rune_page=fixed_page()),
])
def test_table_path_matches_direct_path(ctx, small, obs):
    table, pages = small
    norms = flat_normalizers()
    via_table = table_search(obs, table, norms, ctx)
    direct = direct_search(obs, ctx, norms, pages, candidate_cores=TABLE_CORES, candidate_boots=TABLE_BOOTS)
    assert via_table.best[0] == pytest.approx(direct.best[0], rel=1e-5)


def test_direct_path_matches_brute_force(ctx):
    obs = Observation((OpponentSpec("meta_bruiser"),), "health_25")
    pages = small_pages()
    norms = flat_normalizers()
    direct = direct_search(obs, ctx, norms, pages, **OPTIONS)
    assert direct.best[0] == pytest.approx(brute_force_best(ctx, obs, norms, pages).score)


def test_opponents_with_extra_items_use_the_direct_path(ctx, small):
    table, pages = small
    obs = Observation((OpponentSpec("tank", extra_items=("3075",), extra_from_stage=2),),
                      owned_cores=("6672",), owned_boots="3006", rune_page=fixed_page())
    with pytest.raises(ValueError):
        table_search(obs, table, flat_normalizers(), ctx)
    result = exhaustive_search(obs, ctx, flat_normalizers(), pages, table)
    assert result.best[2][0] == "6672"


def test_validation_scenarios_load(ctx):
    scenarios = load_scenarios()
    assert len(scenarios) == 10
    assert all(obs.validate(ctx) == [] for _, obs in scenarios)
