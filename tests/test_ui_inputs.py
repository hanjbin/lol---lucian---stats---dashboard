"""화면 입력 -> 관찰 변환 테스트 (app/ui/inputs.py)."""
import math

import pytest

from app.services.build_evaluator import EvaluationContext, OpponentSpec
from app.ui.inputs import (
    CUSTOM_WEIGHTS,
    DEFAULT_RUNES,
    FormState,
    RuneSelection,
    after_buying_next_item,
    after_opponent_bought,
    build_observation,
    opponent_item_ids,
    opponents_from_rows,
    rune_page_from_selection,
    selection_from_page,
)


@pytest.fixture(scope="module")
def ctx():
    return EvaluationContext()


def test_duplicate_types_and_blank_weights(ctx):
    rows = [{"유형": "브루저", "가중치": 0.3}, {"유형": "브루저", "가중치": math.nan},
            {"유형": None, "가중치": 1.0}, {"유형": "탱커", "가중치": None}]
    specs, errors = opponents_from_rows(rows, ctx)
    assert errors == []
    assert [s.type_id for s in specs] == ["bruiser", "bruiser", "tank"]
    assert [s.weight for s in specs] == [0.3, None, None]


@pytest.mark.parametrize("rows, message", [
    ([{"유형": "마법사", "가중치": 1}], "알 수 없는 유형"),
    ([{"유형": "탱커", "가중치": -1}], "0 이상"),
    ([{"유형": None}], "한 명 이상"),
])
def test_invalid_opponent_rows(ctx, rows, message):
    _, errors = opponents_from_rows(rows, ctx)
    assert any(message in e for e in errors)


def test_pre_game_observation(ctx):
    form = FormState([{"유형": "탱커", "가중치": None}], objective="체력 25%까지", stage_weights="초반",
                     require_durable=True, min_haste=30.0)
    obs, errors = build_observation(form, ctx)
    assert errors == []
    assert obs.objective == "health_25" and obs.stage_weights == "초반"
    assert obs.rune_page is None and obs.owned_boots is None
    assert obs.constraints.require_durable and obs.constraints.min_ability_haste == 30.0


def test_custom_weights_and_validation(ctx):
    form = FormState([{"유형": "탱커"}], stage_weights=CUSTOM_WEIGHTS, custom_weights=(0.2, 0.2, 0.6))
    obs, _ = build_observation(form, ctx)
    assert obs.stage_weights == (0.2, 0.2, 0.6)
    bad = FormState([{"유형": "탱커"}], stage_weights=CUSTOM_WEIGHTS, custom_weights=(0, 0, 0))
    assert build_observation(bad, ctx)[0] is None


def test_owned_cores_need_runes_and_boots(ctx):
    form = FormState([{"유형": "탱커"}], owned_boots="3006", owned_cores=["6672"])
    obs, errors = build_observation(form, ctx)
    assert obs is None and any("룬" in e for e in errors)
    form.runes = DEFAULT_RUNES
    obs, errors = build_observation(form, ctx)
    assert errors == [] and obs.owned_cores == ("6672",) and obs.rune_page.keystone.key == "PressTheAttack"
    form.owned_cores = ["6672", "6672"]
    assert any("두 번" in e for e in build_observation(form, ctx)[1])


def test_rune_selection_round_trip_and_rule_errors():
    page, error = rune_page_from_selection(DEFAULT_RUNES)
    assert error is None and selection_from_page(page) == DEFAULT_RUNES
    same_row = RuneSelection("Precision", "PressTheAttack", ("Triumph", "LegendAlacrity", "CoupDeGrace"),
                             "Domination", ("SuddenImpact", "TasteOfBlood"))
    assert rune_page_from_selection(same_row)[0] is None
    same_tree = RuneSelection("Precision", "PressTheAttack", ("Triumph", "LegendAlacrity", "CoupDeGrace"),
                              "Precision", ("Triumph", "CutDown"))
    assert rune_page_from_selection(same_tree)[0] is None


def test_replan_helpers(ctx):
    form = FormState([{"유형": "브루저", "가중치": 0.5}, {"유형": "탱커", "가중치": 0.5}])
    obs, _ = build_observation(form, ctx)
    page, _ = rune_page_from_selection(DEFAULT_RUNES)
    bought = after_buying_next_item(obs, "6672", "3006", page)
    assert bought.owned_cores == ("6672",) and bought.owned_boots == "3006" and bought.rune_page == page
    armored, error = after_opponent_bought(bought, 0, ["3075"], 2)
    assert error is None and armored.opponents[0] == OpponentSpec("bruiser", 0.5, ("3075",), 2)
    more, error = after_opponent_bought(armored, 0, ["3143"], 2)
    assert error is None and more.opponents[0].extra_items == ("3075", "3143")
    _, error = after_opponent_bought(armored, 0, ["3143"], 3)
    assert error and "같은 시점" in error
    assert after_opponent_bought(armored, 1, [], 2)[1]


def test_opponent_item_choices(ctx):
    names = {ctx.items[i].name for i in opponent_item_ids(ctx)}
    assert {"가시 갑옷", "란두인의 예언", "강철심장", "판금 장화", "죽음의 무도"} <= names
    assert "크라켄 학살자" not in names
