"""루시안 행동 시간: 스킬 시전 시간, 평타 선딜, E 돌진 시간 (data/lucian_timing.json, 출처는 파일 주석).

처치 시간 시뮬레이션에서만 쓴다 (combo_calculator.run_dps_rotation의 timing 옵션). Project 1의 dps_combo/burst_combo는
기존처럼 시간 0으로 계산한다.
"""
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

from app.models._common import DATA_DIR
from app.services.rune_effects import level_scaled

DEFAULT_TIMING_PATH = DATA_DIR / "lucian_timing.json"


@dataclass(frozen=True)
class CastTiming:
    attack_windup_percent: float
    q_cast_time: Sequence[float]  # [1레벨, 18레벨] 선형
    w_cast_time: float
    e_dash_distance: float
    e_dash_speed: float

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "CastTiming":
        raw = json.loads((path or DEFAULT_TIMING_PATH).read_text(encoding="utf-8"))
        return cls(
            attack_windup_percent=raw["attack_windup_percent"],
            q_cast_time=tuple(raw["cast_time"]["Q"]),
            w_cast_time=raw["cast_time"]["W"],
            e_dash_distance=raw["e_dash"]["distance"],
            e_dash_speed=raw["e_dash"]["speed"],
        )

    def windup(self, attack_speed: float) -> float:
        """평타 선딜 (공격이 들어가기까지의 시간) = 선딜 비율 ÷ 현재 공격속도."""
        return self.attack_windup_percent / attack_speed

    @property
    def e_dash_time(self) -> float:
        return self.e_dash_distance / self.e_dash_speed

    def cast_time(self, key: str, level: int) -> float:
        """스킬 시전 시간 (피해는 시전이 끝날 때 들어간다). E는 시전 시간 없음 (돌진은 e_dash_time)."""
        if key == "Q":
            return level_scaled(self.q_cast_time, level)
        if key == "W":
            return self.w_cast_time
        return 0.0
