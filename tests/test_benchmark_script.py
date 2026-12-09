"""속도 측정 스크립트가 동작하는지만 확인 (시간 상한은 검사하지 않음)."""
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "benchmark_evaluator.py"


def _load():
    spec = importlib.util.spec_from_file_location("benchmark_evaluator", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_benchmark_runs_on_a_few_valid_builds():
    result = _load().run(builds=5, seed=1)
    assert result["builds"] == result["valid"] == 5
    assert result["simulations"] + result["cache_hits_cold"] == result["matchups"] == 5 * 3 * 4
    assert result["warm_seconds"] >= 0
