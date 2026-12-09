"""전수 평가 표: 모든 단계 아이템 구성 × 실질 룬 페이지 × 상대 유형 4종의 처치·25% 시간.

단계 결과는 그 단계의 아이템 구성(도란의 검 + 단계별 신발 + 코어 집합, 순서 무관)으로만 정해지므로
빌드(순서) 대신 구성 단위로 계산한다. 빌드 점수는 1·2·3코어 구성 점수의 가중합이라 이 표로 모든 빌드를 바로 채점할 수 있다.

용도
- 정규화 기준(단계·상대·평가 기준별 전체 1등 시간) 생성 -> data/score_normalizers.json
- 단계적 탐색 결과를 전수 탐색 1등과 비교 (scripts/validate_agent.py)

전체 크기(16.23.1 데이터): 구성 18,697개 × 룬 374종 × 상대 4종 ≈ 2,800만 회 시뮬레이션 -> 프로세스 여러 개로 나눠 계산.
결과 파일(.cache/exhaustive/)은 크기가 커서 커밋하지 않는다.
"""
from __future__ import annotations

import itertools
import json
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from app.agent.scoring import OBJECTIVE_HEALTH_25, OBJECTIVE_KILL, Normalizers, data_fingerprint
from app.services.build_evaluator import DORANS_BLADE_ID, STAGES, EvaluationContext
from app.services.item_rules import check_build, jack_of_all_trades_stacks
from app.services.rune_pages import EffectiveKey, effective_rune_pages

CACHE_DIR = Path(__file__).resolve().parents[2] / ".cache" / "exhaustive"
OBJECTIVE_INDEX = {OBJECTIVE_KILL: 0, OBJECTIVE_HEALTH_25: 1}
SetKey = Tuple[str, Tuple[str, ...]]  # (강화 전 신발, 정렬된 코어)


def enumerate_sets(
    ctx: EvaluationContext, boots: Optional[Sequence[str]] = None, cores: Optional[Sequence[str]] = None
) -> Dict[int, List[SetKey]]:
    """단계별 규칙을 지키는 구성 목록 (요정의 부적은 룬 페이지에 따라 붙으므로 여기서는 제외)."""
    boots = list(boots) if boots is not None else ctx.candidate_boots
    cores = sorted(cores) if cores is not None else sorted(ctx.candidate_cores)
    doran = ctx.items[DORANS_BLADE_ID]
    sets: Dict[int, List[SetKey]] = {}
    for stage in STAGES:
        sets[stage] = [
            (b, combo)
            for b in boots
            for combo in itertools.combinations(cores, stage)
            if not check_build([doran, ctx.items[ctx.boots_at(b, stage)], *(ctx.items[i] for i in combo)])
        ]
    return sets


# --- 작업 프로세스 ---------------------------------------------------------------------

_WORKER: dict = {}


def _init_worker(set_lists: Dict[int, List[SetKey]], page_keys: List[EffectiveKey], max_time: float) -> None:
    ctx = EvaluationContext(max_time=max_time)
    pages = effective_rune_pages()
    _WORKER.update(ctx=ctx, sets=set_lists, pages=[pages[k] for k in page_keys])


def _evaluate_page(page_index: int):
    ctx: EvaluationContext = _WORKER["ctx"]
    page = _WORKER["pages"][page_index]
    specs = ctx.default_opponents()
    times = {}
    for stage, set_list in _WORKER["sets"].items():
        arr = np.empty((len(set_list), len(specs), 2), dtype=np.float32)
        for i, (boots, cores) in enumerate(set_list):
            owned = ctx.stage_owned(boots, cores, stage, page)
            for j, m in enumerate(ctx.stage_matchups(stage, owned, page, specs)):
                arr[i, j, 0] = m.kill_time
                arr[i, j, 1] = m.health25_time
        times[stage] = arr
    last = max(_WORKER["sets"])
    haste = np.empty(len(_WORKER["sets"][last]), dtype=np.float32)
    stacks = np.empty(len(_WORKER["sets"][last]), dtype=np.int8)
    for i, (boots, cores) in enumerate(_WORKER["sets"][last]):
        owned = ctx.stage_owned(boots, cores, last, page)
        haste[i] = ctx.stage_ability_haste(last, owned, page)
        stacks[i] = jack_of_all_trades_stacks(owned)
    # 페이지 하나가 끝나면 캐시를 비워 메모리를 아낀다 (페이지마다 구성이 겹치지 않음)
    ctx._cache.clear()
    ctx._stats.clear()
    return page_index, times, haste, stacks


# --- 표 -------------------------------------------------------------------------------


@dataclass
class ExhaustiveTable:
    sets: Dict[int, List[SetKey]]
    page_keys: List[EffectiveKey]
    type_ids: List[str]
    times: Dict[int, np.ndarray]  # stage -> (구성, 페이지, 상대 유형, [처치, 25%])
    haste: np.ndarray  # (3코어 구성, 페이지) 실제 스킬 가속
    stacks: np.ndarray  # (3코어 구성, 페이지) 다재다능 스택 (요정의 부적 포함)
    fingerprint: str
    max_time: float

    def set_index(self, stage: int) -> Dict[SetKey, int]:
        return {key: i for i, key in enumerate(self.sets[stage])}

    def normalizers(self) -> Normalizers:
        best = {}
        for objective, o in OBJECTIVE_INDEX.items():
            best[objective] = {
                stage: {
                    type_id: float(np.min(self.times[stage][:, :, t, o]))
                    for t, type_id in enumerate(self.type_ids)
                }
                for stage in self.times
            }
        return Normalizers(best_times=best, fingerprint=self.fingerprint)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        meta = {
            "sets": {str(s): [[b, list(c)] for b, c in keys] for s, keys in self.sets.items()},
            "page_keys": [list(k) for k in self.page_keys],
            "type_ids": self.type_ids,
            "fingerprint": self.fingerprint,
            "max_time": self.max_time,
        }
        np.savez_compressed(
            path,
            meta=np.frombuffer(json.dumps(meta).encode("utf-8"), dtype=np.uint8),
            haste=self.haste,
            stacks=self.stacks,
            **{f"times_{s}": arr for s, arr in self.times.items()},
        )

    @classmethod
    def load(cls, path: Path) -> "ExhaustiveTable":
        data = np.load(path)
        meta = json.loads(bytes(data["meta"]).decode("utf-8"))
        sets = {int(s): [(b, tuple(c)) for b, c in keys] for s, keys in meta["sets"].items()}
        return cls(
            sets=sets,
            page_keys=[tuple(k) for k in meta["page_keys"]],
            type_ids=meta["type_ids"],
            times={s: data[f"times_{s}"] for s in sets},
            haste=data["haste"],
            stacks=data["stacks"],
            fingerprint=meta["fingerprint"],
            max_time=meta["max_time"],
        )


def default_table_path(fingerprint: Optional[str] = None) -> Path:
    return CACHE_DIR / f"table_{(fingerprint or data_fingerprint())[:16]}.npz"


def build_table(
    boots: Optional[Sequence[str]] = None,
    cores: Optional[Sequence[str]] = None,
    page_keys: Optional[Sequence[EffectiveKey]] = None,
    processes: Optional[int] = None,
    progress: Optional[Callable[[int, int], None]] = None,
) -> ExhaustiveTable:
    """전수 평가 표 계산. boots/cores/page_keys를 주면 그 범위만 (테스트·작은 검증용)."""
    ctx = EvaluationContext()
    sets = enumerate_sets(ctx, boots, cores)
    keys = list(page_keys) if page_keys is not None else list(effective_rune_pages())
    type_ids = list(ctx.opponent_types)
    times = {s: np.empty((len(v), len(keys), len(type_ids), 2), dtype=np.float32) for s, v in sets.items()}
    last = max(sets)
    haste = np.empty((len(sets[last]), len(keys)), dtype=np.float32)
    stacks = np.empty((len(sets[last]), len(keys)), dtype=np.int8)

    def store(result) -> None:
        page_index, page_times, page_haste, page_stacks = result
        for s, arr in page_times.items():
            times[s][:, page_index] = arr
        haste[:, page_index] = page_haste
        stacks[:, page_index] = page_stacks

    processes = processes if processes is not None else (os.cpu_count() or 1)
    if processes <= 1:
        _init_worker(sets, keys, ctx.max_time)
        for done, i in enumerate(range(len(keys)), 1):
            store(_evaluate_page(i))
            if progress:
                progress(done, len(keys))
    else:
        with ProcessPoolExecutor(processes, initializer=_init_worker, initargs=(sets, keys, ctx.max_time)) as pool:
            for done, result in enumerate(pool.map(_evaluate_page, range(len(keys))), 1):
                store(result)
                if progress:
                    progress(done, len(keys))
    return ExhaustiveTable(sets, keys, type_ids, times, haste, stacks, data_fingerprint(), ctx.max_time)
