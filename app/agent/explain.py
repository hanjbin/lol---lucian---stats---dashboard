"""추천 결과의 템플릿 기반 한국어 설명 (외부 API 없음)."""
from __future__ import annotations

import math
from typing import List, Sequence, Tuple

from app.agent.observation import Observation
from app.agent.scoring import OBJECTIVE_LABELS, Scorer, resolve_opponent_weights
from app.agent.search import Candidate, SearchStats, StagedSearch
from app.models.rune import RunePage
from app.services.build_evaluator import EvaluationContext
from app.services.rune_pages import NO_EFFECT


def _name(ctx: EvaluationContext, item_id: str) -> str:
    return ctx.items[item_id].name


def _time(t: float) -> str:
    return f"{t:.2f}초" if math.isfinite(t) else "못 잡음(60초 초과)"


def rune_page_text(page: RunePage) -> str:
    def runes(rs):
        return ", ".join(r.name + ("" if r.effect != NO_EFFECT else "*") for r in rs)

    return (f"{page.keystone.name} | {page.primary_tree.name}: {runes(page.primary_runes)} | "
            f"{page.secondary_tree.name}: {runes(page.secondary_runes)}  (*는 딜과 무관해 자유롭게 바꿔도 됨)")


def build_text(ctx: EvaluationContext, c: Candidate) -> str:
    boots = _name(ctx, c.boots)
    upgraded = ctx.boots_at(c.boots, 2)
    if upgraded != c.boots:
        boots += f"(2코어부터 {_name(ctx, upgraded)})"
    return f"{boots} + " + " → ".join(_name(ctx, i) for i in c.cores)


def differences(ctx: EvaluationContext, best: Candidate, best_page: RunePage, c: Candidate, page: RunePage) -> List[str]:
    diffs = []
    removed = [i for i in best.cores if i not in c.cores]
    added = [i for i in c.cores if i not in best.cores]
    if removed:
        diffs.append("코어: " + ", ".join(f"{_name(ctx, r)} 대신 {_name(ctx, a)}" for r, a in zip(removed, added)))
    if best.cores != c.cores:
        diffs.append("구매 순서: " + " → ".join(_name(ctx, i) for i in c.cores))
    if c.boots != best.boots:
        diffs.append(f"신발: {_name(ctx, best.boots)} 대신 {_name(ctx, c.boots)}")
    if page.keystone.key != best_page.keystone.key:
        diffs.append(f"핵심 룬: {best_page.keystone.name} 대신 {page.keystone.name}")
    old = {r.key: r.name for r in best_page.runes if r.effect != NO_EFFECT and r.key != best_page.keystone.key}
    new = {r.key: r.name for r in page.runes if r.effect != NO_EFFECT and r.key != page.keystone.key}
    if old.keys() != new.keys():
        gone = [old[k] for k in old if k not in new]
        came = [new[k] for k in new if k not in old]
        diffs.append("룬: " + (", ".join(gone) or "-") + " → " + (", ".join(came) or "-"))
    return diffs


def highlights(best_details, alt_details) -> List[str]:
    """단계·상대별 1등 대비 비율 차이 중 가장 좋아진 곳과 가장 나빠진 곳."""
    deltas: List[Tuple[float, str]] = []
    for b, a in zip(best_details, alt_details):
        for mb, ma in zip(b.matchups, a.matchups):
            text = (f"{b.stage}코어 {mb.opponent_name}: {_time(mb.time)} → {_time(ma.time)} "
                    f"(1등 대비 {mb.ratio * 100:.0f}% → {ma.ratio * 100:.0f}%)")
            deltas.append((ma.ratio - mb.ratio, text))
    deltas.sort()
    lines = []
    if deltas and deltas[-1][0] > 1e-9:
        lines.append("더 좋은 곳: " + deltas[-1][1])
    if deltas and deltas[0][0] < -1e-9:
        lines.append("더 나쁜 곳: " + deltas[0][1])
    return lines


def swap_analysis(ctx: EvaluationContext, search: StagedSearch, best: Candidate) -> List[Tuple[int, str, str, float]]:
    """코어 자리마다 (자리, 현재 아이템, 가장 좋은 대체 아이템, 바꿨을 때 점수 차이 %)."""
    result = []
    for pos in range(len(search.prefix), len(best.cores)):
        options = []
        for core in search.free_cores:
            if core in best.cores:
                continue
            cores = best.cores[:pos] + (core,) + best.cores[pos + 1:]
            if search.feasible(best.boots, cores, best.page_key):
                options.append(search.score_plan(best.boots, cores, best.page_key))
        if options:
            top = max(options, key=lambda c: c.score)
            result.append((pos, best.cores[pos], top.cores[pos], (top.score - best.score) / best.score * 100))
    return result


def explanation(
    ctx: EvaluationContext,
    scorer: Scorer,
    swaps: Sequence[Tuple[int, str, str, float]],
    observation: Observation,
    best: Candidate,
    rune_page: RunePage,
    next_item: str,
    stages,
    alternatives,
    order_variants,
    stats: SearchStats,
    normalizers_current: bool,
) -> List[str]:
    obs = observation
    weights = resolve_opponent_weights(obs.opponents)
    lines = ["[추천]"]
    lines.append(f"다음에 살 아이템: {_name(ctx, next_item)} ({obs.current_stage + 1}번째 코어)")
    lines.append(f"빌드: {build_text(ctx, best)}")
    lines.append(f"룬: {rune_page_text(rune_page)}")
    lines.append(f"종합 점수: 전체 1등 대비 {best.score * 100:.1f}%")

    lines.append("")
    lines.append("[평가 조건]")
    lines.append(f"평가 기준: {OBJECTIVE_LABELS[obs.objective]} / 구간 가중치: "
                 + ", ".join(f"{s}코어 {w * 100:.0f}%" for s, w in scorer.stage_weights.items()))
    opponent_names = [stages[0].matchups[i].opponent_name for i in range(len(weights))] if stages else []
    lines.append("상대: " + ", ".join(f"{n} {w * 100:.0f}%" for n, w in zip(opponent_names, weights)))
    if obs.current_stage:
        lines.append(f"보유: {', '.join(_name(ctx, i) for i in obs.owned_cores)} (룬·신발 고정)")
    c = obs.constraints
    conditions = []
    if c.require_durable:
        conditions.append("내구 아이템 필수")
    if c.min_jack_of_all_trades is not None:
        conditions.append(f"다재다능 {c.min_jack_of_all_trades}스택 이상")
    if c.min_ability_haste is not None:
        conditions.append(f"스킬 가속 {c.min_ability_haste:g} 이상")
    lines.append("사용자 조건: " + (", ".join(conditions) + " (모두 만족)" if conditions else "없음"))

    lines.append("")
    lines.append("[왜 이 빌드인가]")
    for stage in stages:
        parts = [f"{m.opponent_name} {_time(m.time)}(1등 대비 {m.ratio * 100:.0f}%)" for m in stage.matchups]
        extra = ", 요정의 부적" if stage.faerie_charm else ""
        lines.append(f"{stage.stage}코어 ({stage.cost}골드, 보정 공격력 {stage.bonus_attack_damage:.1f}{extra}): "
                     + ", ".join(parts))
    all_matchups = [(m.ratio, s.stage, m.opponent_name) for s in stages for m in s.matchups]
    if all_matchups:
        strong, weak = max(all_matchups), min(all_matchups)
        lines.append(f"가장 강한 구간: {strong[1]}코어 {strong[2]} (1등 대비 {strong[0] * 100:.0f}%), "
                     f"가장 약한 구간: {weak[1]}코어 {weak[2]} ({weak[0] * 100:.0f}%)")
    for pos, current, replacement, diff in swaps:
        lines.append(f"{pos + 1}번째 코어 {_name(ctx, current)}: 다른 아이템 중 가장 나은 {_name(ctx, replacement)}"
                     f"(으)로 바꾸면 점수 {diff:+.1f}%")

    if order_variants:
        lines.append("")
        lines.append("[순서를 바꾸면]")
        for v in order_variants:
            lines.append(" → ".join(_name(ctx, i) for i in v.cores) + f": 점수 {v.score_diff_pct:+.1f}%")

    lines.append("")
    lines.append("[대안]")
    if not alternatives:
        lines.append("조건을 지키면서 코어나 핵심 룬이 다른 빌드를 찾지 못했습니다.")
    for n, alt in enumerate(alternatives, 1):
        lines.append(f"{n}. {build_text(ctx, alt.candidate)} / {alt.rune_page.keystone.name} "
                     f"(추천안 대비 {alt.score_diff_pct:+.1f}%)")
        for d in alt.differences + alt.highlights:
            lines.append(f"   - {d}")

    lines.append("")
    lines.append(f"[탐색] 룬 후보 {stats.page_shortlist}종, 빔 폭 {stats.beam_width}, 반복 {stats.rounds}회, "
                 f"빌드 {stats.plans_scored}개 평가, 시뮬레이션 {stats.simulations}회, {stats.elapsed:.1f}초"
                 + (" (시간 예산 초과로 중간 결과)" if stats.timed_out else ""))
    if not normalizers_current:
        lines.append("주의: 정규화 기준(data/score_normalizers.json)이 현재 데이터·코드와 달라 다시 생성해야 합니다 "
                     "(scripts/exhaustive_table.py). 순위에는 영향이 적지만 % 값이 정확하지 않을 수 있습니다.")
    return lines
