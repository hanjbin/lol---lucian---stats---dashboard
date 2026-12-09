"""단계적 탐색(에이전트) vs 전수 탐색 검증 (제안서 수용 기준).

사용법: .venv/bin/python scripts/validate_agent.py [--report docs/agent_validation.md]

수용 기준
- 추천 결과 규칙 위반 0건 (에이전트가 내보내기 전에 검사, 여기서 한 번 더 확인)
- 단계적 탐색 1등이 전수 탐색 1등과 10개 시나리오 중 9개 이상 일치, 나머지도 2% 이내
  일치 = 코어 아이템과 순서·신발·딜에 영향 있는 룬이 같음, 또는 점수 차이 0.1% 이내 (동점)
- 추천 1회 60초 이내 (이 PC 기준, 시나리오마다 새 평가 컨텍스트로 측정)

전수 탐색 표(.cache/exhaustive/)가 없거나 데이터가 바뀌었으면 먼저 scripts/exhaustive_table.py를 실행한다.
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent.exhaustive import exhaustive_search  # noqa: E402
from app.agent.observation import ConstraintChecker  # noqa: E402
from app.agent.recommend import BuildAgent  # noqa: E402
from app.agent.scenarios import load_scenarios  # noqa: E402
from app.agent.scoring import Normalizers, Scorer, data_fingerprint  # noqa: E402
from app.agent.search import StagedSearch  # noqa: E402
from app.agent.table import ExhaustiveTable, default_table_path  # noqa: E402
from app.services.build_evaluator import BuildPlan, EvaluationContext  # noqa: E402
from app.services.rune_pages import effective_rune_pages  # noqa: E402

TIE_TOLERANCE = 0.001
NEAR_TOLERANCE = 0.02
TIME_LIMIT = 60.0


def names(ctx, boots, cores):
    return f"{ctx.items[boots].name} + " + " → ".join(ctx.items[i].name for i in cores)


def run(report_path=None) -> bool:
    path = default_table_path(data_fingerprint())
    if not path.exists():
        raise SystemExit(f"전수 평가 표가 없습니다: {path}\n먼저 scripts/exhaustive_table.py를 실행하세요.")
    table = ExhaustiveTable.load(path)
    normalizers = Normalizers.load()
    if not normalizers.is_current:
        raise SystemExit("정규화 기준이 현재 데이터와 다릅니다. scripts/exhaustive_table.py를 다시 실행하세요.")
    pages = effective_rune_pages()

    rows, matches, all_near, all_fast, violations = [], 0, True, True, 0
    for name, obs in load_scenarios():
        agent = BuildAgent(EvaluationContext(), normalizers, pages=pages)
        start = time.perf_counter()
        rec = agent.recommend(obs)
        elapsed = time.perf_counter() - start

        ex = exhaustive_search(obs, agent.ctx, normalizers, pages, table)
        ex_score_table, ex_boots, ex_cores, ex_page = ex.best
        # 같은 채점 함수(실시간 시뮬레이션)로 전수 1등을 다시 채점해 비교 (표는 float32라 미세한 차이가 있음)
        scorer = Scorer(normalizers, obs.objective, obs.opponents, obs.remaining_stages, obs.stage_weights)
        rescorer = StagedSearch(agent.ctx, obs, scorer, pages, time_budget=float("inf"))
        ex_score = rescorer.score_plan(ex_boots, ex_cores, ex_page).score

        best = rec.best
        same = (best.boots, best.cores, best.page_key) == (ex_boots, ex_cores, ex_page)
        gap = (ex_score - best.score) / ex_score
        match = same or abs(gap) <= TIE_TOLERANCE
        near = gap <= NEAR_TOLERANCE
        matches += match
        all_near &= near
        all_fast &= elapsed <= TIME_LIMIT

        checker = ConstraintChecker(agent.ctx, obs.constraints)
        for c, page in [(best, rec.rune_page)] + [(a.candidate, a.rune_page) for a in rec.alternatives]:
            problems = agent.ctx.validate(BuildPlan(c.boots, c.cores)) + checker.violations(c.boots, c.cores, page)
            violations += len(problems)

        rows.append({
            "name": name,
            "agent": f"{names(agent.ctx, best.boots, best.cores)} / {rec.rune_page.keystone.name}",
            "exhaustive": f"{names(agent.ctx, ex_boots, ex_cores)} / {pages[ex_page].keystone.name}",
            "agent_score": best.score, "ex_score": ex_score, "gap": gap,
            "match": "일치" if same else ("동점" if match else ("2% 이내" if near else "불일치")),
            "time": elapsed, "sims": rec.stats.simulations, "rounds": rec.stats.rounds,
        })
        print(f"{name}: {rows[-1]['match']} (차이 {gap * 100:+.3f}%, {elapsed:.1f}초)", flush=True)

    passed = matches >= 9 and all_near and all_fast and violations == 0
    lines = [
        "# 빌드 추천 에이전트 검증 결과",
        "",
        "`scripts/validate_agent.py`로 생성. 단계적 탐색(에이전트) 1등과 전수 탐색 1등을 시나리오 10개에서 비교.",
        f"데이터 지문 `{data_fingerprint()[:16]}`, 전수 표: 구성 {sum(len(v) for v in table.sets.values())}개 × "
        f"실질 룬 {len(table.page_keys)}종 × 상대 4종.",
        "",
        "| 시나리오 | 판정 | 에이전트 점수 | 전수 1등 점수 | 차이 | 시간 | 시뮬레이션 |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(f"| {r['name']} | {r['match']} | {r['agent_score'] * 100:.2f}% | {r['ex_score'] * 100:.2f}% | "
                     f"{r['gap'] * 100:+.3f}% | {r['time']:.1f}초 | {r['sims']} |")
    lines += ["", "| 시나리오 | 에이전트 추천 | 전수 탐색 1등 |", "|---|---|---|"]
    lines += [f"| {r['name']} | {r['agent']} | {r['exhaustive']} |" for r in rows]
    lines += [
        "",
        "## 수용 기준",
        f"- 규칙 위반: {violations}건 (추천안 + 대안)",
        f"- 전수 1등과 일치(동점 0.1% 포함): {matches}/10, 나머지 2% 이내: {'예' if all_near else '아니오'}",
        f"- 추천 1회 최대 시간: {max(r['time'] for r in rows):.1f}초 (기준 {TIME_LIMIT:.0f}초)",
        f"- 결과: {'통과' if passed else '미통과'}",
    ]
    text = "\n".join(lines) + "\n"
    print(text)
    if report_path:
        Path(report_path).parent.mkdir(parents=True, exist_ok=True)
        Path(report_path).write_text(text, encoding="utf-8")
    return passed


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="단계적 탐색 vs 전수 탐색 검증")
    parser.add_argument("--report", default=None)
    args = parser.parse_args(argv)
    sys.exit(0 if run(args.report) else 1)


if __name__ == "__main__":
    main()
