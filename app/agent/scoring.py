"""종합 점수.

점수 = Σ 단계 W_s × Σ 상대 w_o × ((기준 시간(s, 유형) + c) ÷ (내 시간(s, o) + c)),  c = SCORE_TIME_OFFSET(0.25초)

- c는 점수 계산용 보정값(설계값, 게임 수치 아님): 3코어 물몸 25%처럼 첫 순간(t=0)에 목표에 닿는 빌드가 있으면
  기준 시간이 0이 되어 나머지 빌드가 모두 0점이 되는 문제를 막는다. 0초는 1점, 0.4초는 약 0.38점.

- 평가 기준(끝까지 처치 / 체력 25%) 중 하나의 시간을 쓴다. 60초 안에 못 잡으면(inf) 0점 -> 최하위.
- 기준 시간 = 전체 탐색 공간(탐색 후보 코어·신발 × 실질 룬 페이지 374종)에서 단계·상대 유형·평가 기준별 1등 시간.
  scripts/exhaustive_table.py가 미리 계산해 data/score_normalizers.json에 저장한다 (데이터·시뮬레이션 코드 지문 포함).
  상대가 방어 아이템을 더 산 경우에도 그 유형의 기준 시간을 쓴다 (비율이 낮아질 뿐 순위 비교에는 영향 없음).
- 구간 가중치 W_s: 단계 프리셋(보통/초반/강한 초반/후반) 또는 숫자 3개. 평가하는 단계(현재 단계 이후)만 남기고
  합이 1이 되게 맞춘다. 상대 가중치 w_o도 합 1 (안 주면 같은 비율).
- 최고 점수는 1(모든 단계·상대에서 전체 1등 시간)이므로 점수 × 100 = "전체 1등 대비 %".
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Mapping, Optional, Sequence, Tuple, Union

from app.models._common import DATA_DIR
from app.services.build_evaluator import MatchupResult, OpponentSpec

OBJECTIVE_KILL = "kill"
OBJECTIVE_HEALTH_25 = "health_25"
OBJECTIVES = (OBJECTIVE_KILL, OBJECTIVE_HEALTH_25)
OBJECTIVE_LABELS = {OBJECTIVE_KILL: "끝까지 처치", OBJECTIVE_HEALTH_25: "체력 25%까지"}

STAGE_WEIGHT_PRESETS: Dict[str, Tuple[float, float, float]] = {
    "보통": (1 / 3, 1 / 3, 1 / 3),
    "초반": (0.5, 0.3, 0.2),
    "강한 초반": (0.6, 0.3, 0.1),
    "후반": (0.2, 0.3, 0.5),
}
DEFAULT_STAGE_WEIGHTS = "보통"
SCORE_TIME_OFFSET = 0.25
StageWeights = Union[str, Sequence[float]]

NORMALIZERS_PATH = DATA_DIR / "score_normalizers.json"
_ROOT = DATA_DIR.parent
# 기준 시간에 영향을 주는 파일 (바뀌면 기준 시간을 다시 계산해야 함)
FINGERPRINT_FILES = (
    "data/items.json", "data/runes.json", "data/champions.json", "data/skills.json", "data/opponent_types.json",
    "data/lucian_timing.json", "app/services/cast_timing.py",
    "app/models/champion.py", "app/models/item.py", "app/models/opponent.py", "app/models/rune.py",
    "app/models/skill.py", "app/models/_common.py",
    "app/services/build_evaluator.py", "app/services/combo_calculator.py", "app/services/damage_calculator.py",
    "app/services/gold_correction.py", "app/services/item_effects.py", "app/services/item_rules.py",
    "app/services/kill_simulator.py", "app/services/mitigation.py", "app/services/rune_effects.py",
    "app/services/rune_pages.py", "app/services/target_state.py",
)


def data_fingerprint() -> str:
    digest = hashlib.sha256()
    for rel in FINGERPRINT_FILES:
        digest.update(rel.encode())
        digest.update((_ROOT / rel).read_bytes())
    return digest.hexdigest()


def resolve_stage_weights(weights: StageWeights, stages: Sequence[int]) -> Dict[int, float]:
    """프리셋 이름 또는 숫자 3개 -> {단계: 가중치} (평가하는 단계만, 합 1)."""
    if isinstance(weights, str):
        if weights not in STAGE_WEIGHT_PRESETS:
            raise ValueError(f"알 수 없는 구간 가중치: {weights} (가능: {', '.join(STAGE_WEIGHT_PRESETS)})")
        values = STAGE_WEIGHT_PRESETS[weights]
    else:
        values = tuple(float(w) for w in weights)
        if len(values) != 3 or any(w < 0 for w in values):
            raise ValueError(f"구간 가중치는 0 이상 숫자 3개여야 합니다: {weights}")
    picked = {stage: values[stage - 1] for stage in stages}
    total = sum(picked.values())
    if total <= 0:
        raise ValueError(f"평가할 단계 {list(stages)}의 가중치 합이 0입니다.")
    return {stage: w / total for stage, w in picked.items()}


def resolve_opponent_weights(opponents: Sequence[OpponentSpec]) -> Tuple[float, ...]:
    """상대 가중치 (합 1). 모두 비어 있으면 같은 비율, 일부만 비어 있으면 남은 비중을 나눠 가진다."""
    if not opponents:
        raise ValueError("상대가 한 명 이상 있어야 합니다.")
    given = [o.weight for o in opponents if o.weight is not None]
    if any(w < 0 for w in given):
        raise ValueError("상대 가중치는 0 이상이어야 합니다.")
    missing = len(opponents) - len(given)
    if missing == len(opponents):
        return tuple(1 / len(opponents) for _ in opponents)
    rest = 1 - sum(given)
    if missing and rest < 0:
        raise ValueError("가중치를 준 상대의 합이 1을 넘어 나머지 상대에게 나눌 비중이 없습니다.")
    filled = [o.weight if o.weight is not None else rest / missing for o in opponents]
    total = sum(filled)
    if total <= 0:
        raise ValueError("상대 가중치 합이 0입니다.")
    return tuple(w / total for w in filled)


@dataclass(frozen=True)
class Normalizers:
    """단계·평가 기준·상대 유형별 전체 1등 시간."""

    best_times: Mapping[str, Mapping[int, Mapping[str, float]]]
    fingerprint: str = ""

    def best(self, objective: str, stage: int, type_id: str) -> float:
        return self.best_times[objective][stage][type_id]

    @property
    def is_current(self) -> bool:
        return self.fingerprint == data_fingerprint()

    def to_json(self) -> dict:
        return {
            "_comment": ("단계·평가 기준·상대 유형별 전체 1등 시간(초). scripts/exhaustive_table.py가 탐색 후보 전체 × 실질 룬"
                         " 페이지 374종을 전수 평가해 생성. fingerprint가 현재 데이터·코드와 다르면 다시 생성해야 함."),
            "fingerprint": self.fingerprint,
            "best_times": {
                objective: {str(stage): dict(types) for stage, types in stages.items()}
                for objective, stages in self.best_times.items()
            },
        }

    def save(self, path: Path = NORMALIZERS_PATH) -> None:
        path.write_text(json.dumps(self.to_json(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: Path = NORMALIZERS_PATH) -> "Normalizers":
        raw = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            best_times={
                objective: {int(stage): dict(types) for stage, types in stages.items()}
                for objective, stages in raw["best_times"].items()
            },
            fingerprint=raw.get("fingerprint", ""),
        )


def time_ratio(best: float, t: float) -> float:
    """(기준 시간 + c) / (내 시간 + c). 못 잡으면(inf) 0."""
    if not math.isfinite(t):
        return 0.0
    return (best + SCORE_TIME_OFFSET) / (t + SCORE_TIME_OFFSET)


def matchup_time(matchup: MatchupResult, objective: str) -> float:
    if objective == OBJECTIVE_KILL:
        return matchup.kill_time
    if objective == OBJECTIVE_HEALTH_25:
        return matchup.health25_time
    raise ValueError(f"알 수 없는 평가 기준: {objective}")


class Scorer:
    """관찰(상대 구성, 평가 기준, 구간 가중치, 평가 단계)에 맞춘 점수 계산기."""

    def __init__(
        self,
        normalizers: Normalizers,
        objective: str,
        opponents: Sequence[OpponentSpec],
        stages: Sequence[int],
        stage_weights: StageWeights = DEFAULT_STAGE_WEIGHTS,
    ):
        if objective not in OBJECTIVES:
            raise ValueError(f"알 수 없는 평가 기준: {objective}")
        self.normalizers = normalizers
        self.objective = objective
        self.opponents = tuple(opponents)
        self.opponent_weights = resolve_opponent_weights(self.opponents)
        self.stage_weights = resolve_stage_weights(stage_weights, stages)

    def ratio(self, stage: int, matchup: MatchupResult) -> float:
        """전체 1등 대비 비율 (못 잡으면 0)."""
        return time_ratio(
            self.normalizers.best(self.objective, stage, matchup.opponent_id), matchup_time(matchup, self.objective)
        )

    def stage_score(self, stage: int, matchups: Sequence[MatchupResult]) -> float:
        """한 단계 점수 (상대 가중 평균, 가중치 곱하기 전)."""
        return sum(w * self.ratio(stage, m) for w, m in zip(self.opponent_weights, matchups))

    def total(self, stage_scores: Mapping[int, float]) -> float:
        return sum(self.stage_weights[stage] * stage_scores[stage] for stage in self.stage_weights)
