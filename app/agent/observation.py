"""에이전트 관찰(입력)과 사용자 조건.

관찰
- 상대 구성: OpponentSpec 목록 (유형, 가중치(없으면 같은 비율), 게임 중 산 방어 아이템과 그 단계)
- 루시안 현재 단계(보유 코어 수 0~3)와 보유 코어(구매 순서), 산 신발, 게임 시작 후의 룬 페이지
- 평가 기준(끝까지 처치 / 체력 25%), 구간 가중치(프리셋 이름 또는 숫자 3개), 사용자 조건

게임 진행 규칙 (사용자 결정)
- 게임이 시작되면(보유 코어가 1개 이상이면) 룬 페이지는 고정 -> rune_page 필수.
- 신발은 산 뒤에는 고정 (2코어부터 같은 계열 강화형으로 바뀌는 것은 허용). 강화형 id를 줘도 강화 전 신발로 바꿔 쓴다.
  루시안은 1코어부터 신발이 있으므로 보유 코어가 1개 이상이면 신발도 필수.

사용자 조건 (모두 3코어 빌드 기준)
- 내구 아이템 필수: DURABLE_ITEM_IDS 중 하나 이상이 3코어 빌드(신발 포함)에 있어야 한다. 불멸의 철갑궁은 제외.
- 다재다능 최소 스택: 조건을 넣었을 때만 적용. 요정의 부적 포함 스택. 다재다능 룬이 든 페이지만 고른다.
  (CLAUDE.md "스택을 억지로 채우지 않는다"의 예외: 사용자가 명시한 조건이므로 따름)
- 스킬 가속 하한: 룬·다재다능·끝없는 갈망·쇼진의 창 기본 스킬 가속 포함 (골드 보정 공격력은 실제 게임 값이 아니라 제외).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

from app.agent.scoring import DEFAULT_STAGE_WEIGHTS, OBJECTIVE_KILL, OBJECTIVES, StageWeights
from app.models.rune import RunePage
from app.services.build_evaluator import STAGES, EvaluationContext, OpponentSpec
from app.services.item_rules import jack_of_all_trades_stacks

# 사용자가 정한 내구 아이템 목록
DURABLE_ITEM_IDS = frozenset({
    "3111",  # 헤르메스의 발걸음
    "3047",  # 판금 장화
    "3302",  # 경계
    "3071",  # 칠흑의 양날 도끼
    "3078",  # 삼위일체
    "3181",  # 선체파괴자
    "3161",  # 쇼진의 창
    "3156",  # 맬모셔스의 아귀
    "6333",  # 죽음의 무도
    "3026",  # 수호 천사
})
JACK_OF_ALL_TRADES = "JackOfAllTrades"


@dataclass(frozen=True)
class UserConstraints:
    require_durable: bool = False
    min_jack_of_all_trades: Optional[int] = None
    min_ability_haste: Optional[float] = None

    @property
    def requires_jack_of_all_trades(self) -> bool:
        return self.min_jack_of_all_trades is not None


@dataclass(frozen=True)
class Observation:
    opponents: Tuple[OpponentSpec, ...]
    objective: str = OBJECTIVE_KILL
    stage_weights: StageWeights = DEFAULT_STAGE_WEIGHTS
    owned_cores: Tuple[str, ...] = ()
    owned_boots: Optional[str] = None
    rune_page: Optional[RunePage] = None
    constraints: UserConstraints = field(default_factory=UserConstraints)

    @property
    def current_stage(self) -> int:
        return len(self.owned_cores)

    @property
    def remaining_stages(self) -> Tuple[int, ...]:
        return tuple(s for s in STAGES if s > self.current_stage)

    @property
    def game_started(self) -> bool:
        return self.current_stage >= 1

    def with_changes(self, **changes) -> "Observation":
        """관찰 일부만 바꾼 새 관찰 (다시 계획할 때)."""
        values = {f: getattr(self, f) for f in self.__dataclass_fields__}
        values.update(changes)
        return Observation(**values)

    def base_boots(self, ctx: EvaluationContext) -> Optional[str]:
        """산 신발의 강화 전 id (강화형으로 줬어도 강화 전으로)."""
        if self.owned_boots is None:
            return None
        item = ctx.items.get(self.owned_boots)
        return item.upgrade_of if item is not None and item.upgrade_of else self.owned_boots

    def validate(self, ctx: EvaluationContext) -> List[str]:
        errors = []
        if self.objective not in OBJECTIVES:
            errors.append(f"알 수 없는 평가 기준: {self.objective}")
        if not self.opponents:
            errors.append("상대가 한 명 이상 있어야 합니다.")
        for spec in self.opponents:
            if spec.type_id not in ctx.opponent_types:
                errors.append(f"알 수 없는 상대 유형: {spec.type_id}")
            for item_id in spec.extra_items:
                if item_id not in ctx.items:
                    errors.append(f"알 수 없는 상대 아이템: {item_id}")
        if self.current_stage > max(STAGES):
            errors.append(f"보유 코어는 최대 {max(STAGES)}개입니다.")
        unknown = [i for i in self.owned_cores if i not in ctx.candidate_cores]
        if unknown:
            errors.append(f"탐색 후보가 아닌 보유 코어: {', '.join(unknown)}")
        if self.owned_boots is not None and self.base_boots(ctx) not in ctx.candidate_boots:
            errors.append(f"알 수 없는 신발: {self.owned_boots}")
        if self.game_started and self.rune_page is None:
            errors.append("게임이 시작된 뒤(보유 코어 1개 이상)에는 룬 페이지가 고정이라 관찰에 룬 페이지가 필요합니다.")
        if self.game_started and self.owned_boots is None:
            errors.append("보유 코어가 있으면 신발도 이미 산 상태라 관찰에 신발이 필요합니다.")
        c = self.constraints
        if c.requires_jack_of_all_trades and self.rune_page is not None and not page_has_jack(self.rune_page):
            errors.append("다재다능 최소 스택 조건이 있지만 고정된 룬 페이지에 다재다능이 없습니다.")
        return errors


def page_has_jack(page: Optional[RunePage]) -> bool:
    return page is not None and page.get(JACK_OF_ALL_TRADES) is not None


class ConstraintChecker:
    """사용자 조건 검사 (3코어 빌드 기준)."""

    def __init__(self, ctx: EvaluationContext, constraints: UserConstraints):
        self.ctx = ctx
        self.constraints = constraints

    def page_allowed(self, page: Optional[RunePage]) -> bool:
        return not self.constraints.requires_jack_of_all_trades or page_has_jack(page)

    def violations(self, boots: str, cores: Sequence[str], page: Optional[RunePage]) -> List[str]:
        c = self.constraints
        owned = self.ctx.stage_owned(boots, cores, max(STAGES), page)
        problems = []
        if c.require_durable and not any(item.id in DURABLE_ITEM_IDS for item in owned):
            problems.append("3코어 빌드(신발 포함)에 내구 아이템이 없습니다.")
        if c.requires_jack_of_all_trades:
            if not page_has_jack(page):
                problems.append("다재다능 룬이 없는 페이지입니다.")
            elif jack_of_all_trades_stacks(owned) < c.min_jack_of_all_trades:
                problems.append(
                    f"3코어 다재다능 {jack_of_all_trades_stacks(owned)}스택 < 최소 {c.min_jack_of_all_trades}스택"
                )
        if c.min_ability_haste is not None:
            haste = self.ctx.stage_ability_haste(max(STAGES), owned, page)
            if haste < c.min_ability_haste:
                problems.append(f"3코어 스킬 가속 {haste:.1f} < 하한 {c.min_ability_haste:g}")
        return problems

    def ok(self, boots: str, cores: Sequence[str], page: Optional[RunePage]) -> bool:
        return not self.violations(boots, cores, page)
