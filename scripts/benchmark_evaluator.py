"""빌드 평가 속도 측정.

사용법: .venv/bin/python scripts/benchmark_evaluator.py [--builds 500] [--seed 0]

탐색 후보(강화 전 신발 × 코어 3개 순서)에서 규칙을 지키는 빌드를 무작위로 뽑아,
새 컨텍스트에서 1회(캐시 없음 + 기준 가격 계산 포함) / 같은 컨텍스트에서 다시 1회(캐시 적중) 평가 시간을 잰다.
테스트에는 시간 상한을 넣지 않고 (환경마다 달라 불안정) 이 스크립트로 확인한다.
"""
import argparse
import itertools
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.models.rune import RuneTree, RunePage  # noqa: E402
from app.services.build_evaluator import BuildPlan, EvaluationContext  # noqa: E402


def default_rune_page() -> RunePage:
    trees = RuneTree.load_all()
    precision, inspiration = trees["Precision"], trees["Inspiration"]
    return RunePage(
        primary_tree=precision,
        keystone=precision.rune("PressTheAttack"),
        primary_runes=tuple(precision.rune(k) for k in ("Triumph", "LegendAlacrity", "CoupDeGrace")),
        secondary_tree=inspiration,
        secondary_runes=tuple(inspiration.rune(k) for k in ("MagicalFootwear", "JackOfAllTrades")),
    )


def sample_plans(ctx: EvaluationContext, count: int, seed: int):
    rng = random.Random(seed)
    candidates = [
        BuildPlan(boots, cores)
        for boots in ctx.candidate_boots
        for cores in itertools.permutations(ctx.candidate_cores, 3)
    ]
    rng.shuffle(candidates)
    plans = []
    for plan in candidates:
        if not ctx.validate(plan):
            plans.append(plan)
            if len(plans) == count:
                break
    return plans


def run(builds: int = 500, seed: int = 0) -> dict:
    page = default_rune_page()
    plans = sample_plans(EvaluationContext(), builds, seed)

    start = time.perf_counter()
    ctx = EvaluationContext()
    evaluations = ctx.evaluate_many(plans, page)
    cold = time.perf_counter() - start
    misses, hits = ctx.cache_misses, ctx.cache_hits

    start = time.perf_counter()
    ctx.evaluate_many(plans, page)
    warm = time.perf_counter() - start

    return {
        "builds": len(plans),
        "valid": sum(e.is_valid for e in evaluations),
        "cold_seconds": cold,
        "warm_seconds": warm,
        "simulations": misses,
        "cache_hits_cold": hits,
        "matchups": len(plans) * 3 * 4,
    }


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--builds", type=int, default=500)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    r = run(args.builds, args.seed)
    print(f"빌드 {r['builds']}개 (유효 {r['valid']}개) × 3단계 × 상대 4종 = {r['matchups']}개 매치업")
    print(f"처음 평가: {r['cold_seconds']:.2f}초 (빌드당 {r['cold_seconds'] / max(r['builds'], 1) * 1000:.2f}ms, "
          f"시뮬레이션 {r['simulations']}회, 캐시 적중 {r['cache_hits_cold']}회, 기준 가격 계산 포함)")
    print(f"다시 평가(캐시): {r['warm_seconds']:.3f}초")


if __name__ == "__main__":
    main()
