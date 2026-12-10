"""빌드 추천 화면의 입력을 에이전트 관찰(Observation)로 바꾼다 (Streamlit 없이 테스트할 수 있는 순수 함수)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from app.agent.observation import Observation, UserConstraints
from app.agent.scoring import OBJECTIVE_HEALTH_25, OBJECTIVE_KILL, STAGE_WEIGHT_PRESETS
from app.models.rune import RunePage, RuneTree
from app.services.build_evaluator import EvaluationContext, OpponentSpec

OBJECTIVE_CHOICES = {"끝까지 처치": OBJECTIVE_KILL, "체력 25%까지": OBJECTIVE_HEALTH_25}
CUSTOM_WEIGHTS = "직접 입력"
STAGE_WEIGHT_CHOICES = [*STAGE_WEIGHT_PRESETS, CUSTOM_WEIGHTS]


def opponent_type_names(ctx: EvaluationContext) -> Dict[str, str]:
    """{유형 id: 화면 이름} (물몸/브루저/탱커/메타 브루저)."""
    return {type_id: t.name for type_id, t in ctx.opponent_types.items()}


def opponent_item_ids(ctx: EvaluationContext) -> List[str]:
    """상대가 게임 중 살 수 있는 방어 아이템 (상대 전용 아이템 + 판금 장화·죽음의 무도 등 방어 효과가 있는 것)."""
    ids = [i.id for i in ctx.items.values() if i.opponent_only]
    ids += [i for i in ("3047", "6333") if i in ctx.items]  # 판금 장화, 죽음의 무도
    return sorted(set(ids), key=lambda i: ctx.items[i].name)


def _blank(value) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value)) or value == ""


def opponents_from_rows(
    rows: Sequence[Dict[str, object]], ctx: EvaluationContext
) -> Tuple[Tuple[OpponentSpec, ...], List[str]]:
    """표 편집기 행 -> 상대 구성. 같은 유형을 여러 줄 넣을 수 있다. 가중치를 비우면 같은 비율.

    행: {"유형": 화면 이름, "가중치": 숫자 또는 빈칸, "산 아이템": [id...] (선택), "산 시점": 단계 (선택)}
    """
    by_name = {name: type_id for type_id, name in opponent_type_names(ctx).items()}
    specs, errors = [], []
    for n, row in enumerate(rows, 1):
        name = row.get("유형")
        if _blank(name):
            continue
        if name not in by_name:
            errors.append(f"{n}번째 상대: 알 수 없는 유형 '{name}'")
            continue
        weight = row.get("가중치")
        weight = None if _blank(weight) else float(weight)
        if weight is not None and weight < 0:
            errors.append(f"{n}번째 상대: 가중치는 0 이상이어야 합니다.")
            continue
        extras = tuple(row.get("산 아이템") or ())
        since = int(row.get("산 시점") or 1)
        specs.append(OpponentSpec(by_name[name], weight, extras, since))
    if not specs and not errors:
        errors.append("상대를 한 명 이상 넣어 주세요.")
    return tuple(specs), errors


# --- 룬 선택 ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RuneSelection:
    primary: str
    keystone: str
    primary_runes: Tuple[str, ...]
    secondary: str
    secondary_runes: Tuple[str, ...]


DEFAULT_RUNES = RuneSelection(
    "Precision", "PressTheAttack", ("Triumph", "LegendAlacrity", "CoupDeGrace"),
    "Domination", ("SuddenImpact", "TreasureHunter"),
)


def rune_page_from_selection(selection: RuneSelection) -> Tuple[Optional[RunePage], Optional[str]]:
    """선택 -> 룬 페이지. 규칙(보조 트리는 메인과 다르게, 보조 룬은 서로 다른 슬롯 등)을 어기면 오류 문장."""
    trees = RuneTree.load_all()
    try:
        primary, secondary = trees[selection.primary], trees[selection.secondary]
        page = RunePage(
            primary_tree=primary,
            keystone=primary.rune(selection.keystone),
            primary_runes=tuple(primary.rune(k) for k in selection.primary_runes),
            secondary_tree=secondary,
            secondary_runes=tuple(secondary.rune(k) for k in selection.secondary_runes),
        )
    except (KeyError, ValueError) as e:
        return None, str(e).strip("'\"")
    return page, None


def selection_from_page(page: RunePage) -> RuneSelection:
    return RuneSelection(
        page.primary_tree.key, page.keystone.key, tuple(r.key for r in page.primary_runes),
        page.secondary_tree.key, tuple(r.key for r in page.secondary_runes),
    )


# --- 전체 입력 -------------------------------------------------------------------------


@dataclass
class FormState:
    opponent_rows: List[Dict[str, object]]
    objective: str = "끝까지 처치"  # OBJECTIVE_CHOICES의 화면 이름
    stage_weights: str = "보통"  # STAGE_WEIGHT_CHOICES
    custom_weights: Tuple[float, float, float] = (1 / 3, 1 / 3, 1 / 3)
    owned_boots: Optional[str] = None
    owned_cores: List[str] = field(default_factory=list)
    runes: Optional[RuneSelection] = None  # 게임 시작 후(보유 코어 1개 이상)에만
    require_durable: bool = False
    min_jack: Optional[int] = None
    min_haste: Optional[float] = None


def build_observation(form: FormState, ctx: EvaluationContext) -> Tuple[Optional[Observation], List[str]]:
    opponents, errors = opponents_from_rows(form.opponent_rows, ctx)
    if form.objective not in OBJECTIVE_CHOICES:
        errors.append(f"알 수 없는 평가 기준: {form.objective}")
    if form.stage_weights == CUSTOM_WEIGHTS:
        weights = tuple(float(w) for w in form.custom_weights)
        if any(w < 0 for w in weights) or sum(weights) <= 0:
            errors.append("구간 가중치는 0 이상이고 합이 0보다 커야 합니다.")
    else:
        weights = form.stage_weights
    page = None
    if form.owned_cores:
        if form.runes is None:
            errors.append("보유 코어가 있으면(게임 시작 후) 룬 페이지를 골라 주세요.")
        else:
            page, error = rune_page_from_selection(form.runes)
            if error:
                errors.append(f"룬 페이지: {error}")
    if errors:
        return None, errors
    obs = Observation(
        opponents=opponents,
        objective=OBJECTIVE_CHOICES[form.objective],
        stage_weights=weights,
        owned_cores=tuple(form.owned_cores),
        owned_boots=form.owned_boots if form.owned_cores else None,
        rune_page=page,
        constraints=UserConstraints(form.require_durable, form.min_jack, form.min_haste),
    )
    errors = obs.validate(ctx)
    if len(set(form.owned_cores)) != len(form.owned_cores):
        errors.append("같은 코어 아이템을 두 번 고를 수 없습니다.")
    return (obs, []) if not errors else (None, errors)


def after_buying_next_item(obs: Observation, next_item: str, boots: str, page: RunePage) -> Observation:
    """'내가 다음 아이템을 샀다': 보유 코어에 추가하고 신발·룬을 추천안 것으로 고정."""
    return obs.with_changes(owned_cores=(*obs.owned_cores, next_item), owned_boots=boots, rune_page=page)


def after_opponent_bought(
    obs: Observation, index: int, items: Sequence[str], since_stage: int
) -> Tuple[Optional[Observation], Optional[str]]:
    """'상대가 방어 아이템을 샀다': index번째 상대에 아이템을 추가 (그 단계부터 이후 모든 단계).

    상대 한 명의 추가 아이템은 한 시점만 가질 수 있어(OpponentSpec.extra_from_stage), 이미 산 아이템과 시점이 다르면 오류.
    """
    if not items:
        return None, "산 아이템을 하나 이상 골라 주세요."
    opponents = list(obs.opponents)
    spec = opponents[index]
    if spec.extra_items and spec.extra_from_stage != since_stage:
        return None, (f"이 상대는 이미 {spec.extra_from_stage}코어 단계에 산 아이템이 있습니다. "
                      "같은 상대의 추가 아이템은 같은 시점으로만 넣을 수 있습니다.")
    extras = tuple(dict.fromkeys((*spec.extra_items, *items)))
    opponents[index] = OpponentSpec(spec.type_id, spec.weight, extras, since_stage)
    return obs.with_changes(opponents=tuple(opponents)), None
