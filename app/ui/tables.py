"""빌드 추천 화면에 보여 줄 표·문장 데이터 (Streamlit 없이 테스트할 수 있는 순수 함수).

화면 코드는 여기서 만든 행(dict 목록)과 문장을 그대로 보여 주기만 한다.
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence

from app.agent.recommend import Recommendation
from app.agent.search import SearchEvent
from app.models.item import Item
from app.services.build_evaluator import EvaluationContext

DDRAGON_ITEM_ICON = "https://ddragon.leagueoflegends.com/cdn/{version}/img/item/{item_id}.png"


def data_version() -> str:
    """로컬 아이템 데이터 기준 버전 (data/items.json)."""
    return Item.read_raw().get("version", "unknown")


def item_icon_url(item_id: str, version: Optional[str] = None) -> str:
    return DDRAGON_ITEM_ICON.format(version=version or data_version(), item_id=item_id)


def _time(t: float) -> Optional[float]:
    return round(t, 2) if math.isfinite(t) else None


def time_text(t: float) -> str:
    return f"{t:.2f}초" if math.isfinite(t) else "못 잡음 (60초 초과)"


def pct(x: float) -> str:
    return f"{x * 100:.1f}%"


# --- 추천 결과 표 ----------------------------------------------------------------------


def stage_rows(rec: Recommendation) -> List[Dict[str, object]]:
    """단계별·상대별 처치 시간 표 (못 잡으면 시간은 None, '못 잡음' 열에 표시)."""
    return stage_rows_from(rec.stages)


def stage_rows_from(stages) -> List[Dict[str, object]]:
    rows = []
    for stage in stages:
        for m in stage.matchups:
            rows.append({
                "단계": f"{stage.stage}코어",
                "상대": m.opponent_name,
                "가중치": round(m.weight * 100, 1),
                "처치 시간(초)": _time(m.kill_time),
                "25% 시간(초)": _time(m.health25_time),
                "1등 대비(%)": round(m.ratio * 100, 1),
                "R 피해": round(m.ultimate_damage),
                "가격": stage.cost,
                "보정 공격력": round(stage.bonus_attack_damage, 1),
                "요정의 부적": stage.faerie_charm,
                "못 잡음": not math.isfinite(m.time),
            })
    return rows


def build_names(ctx: EvaluationContext, cores: Sequence[str]) -> List[str]:
    return [ctx.items[i].name for i in cores]


def boots_text(ctx: EvaluationContext, boots: str) -> str:
    upgraded = ctx.boots_at(boots, 2)
    name = ctx.items[boots].name
    return f"{name} → 2코어부터 {ctx.items[upgraded].name}" if upgraded != boots else name


def alternative_rows(rec: Recommendation, ctx: EvaluationContext) -> List[Dict[str, object]]:
    return [
        {
            "대안": n,
            "구매 순서": " → ".join(build_names(ctx, alt.candidate.cores)),
            "신발": ctx.items[alt.candidate.boots].name,
            "핵심 룬": alt.rune_page.keystone.name,
            "추천안 대비(%)": round(alt.score_diff_pct, 2),
        }
        for n, alt in enumerate(rec.alternatives, 1)
    ]


def order_rows(rec: Recommendation, ctx: EvaluationContext) -> List[Dict[str, object]]:
    rows = [{"구매 순서": " → ".join(build_names(ctx, rec.best.cores)) + " (추천)", "추천안 대비(%)": 0.0}]
    rows += [
        {"구매 순서": " → ".join(build_names(ctx, v.cores)), "추천안 대비(%)": round(v.score_diff_pct, 2)}
        for v in rec.order_variants
    ]
    return rows


def explanation_sections(rec: Recommendation) -> Dict[str, List[str]]:
    """설명 텍스트를 [제목] 단위로 나눈다."""
    sections: Dict[str, List[str]] = {}
    current = None
    for line in rec.explanation:
        if line.startswith("[") and "]" in line:
            current = line[1:line.index("]")]
            rest = line[line.index("]") + 1:].strip()
            sections[current] = [rest] if rest else []
        elif current is not None and line.strip():
            sections[current].append(line)
    return sections


# --- 탐색 과정 ------------------------------------------------------------------------


def trace_line(event: SearchEvent) -> str:
    d = event.data
    if event.kind == "start":
        fixed = f", 보유 코어 {d['fixed_cores']}개 고정" if d["fixed_cores"] else ""
        stages = "·".join(str(s) for s in d["stages"])
        return (f"탐색 공간: 룬 페이지 {d['pages']}종 × 신발 {d['boots']}종 × 코어 후보 {d['cores']}종 "
                f"(평가 단계 {stages}코어{fixed})")
    if event.kind == "shortlist":
        if not d["probes"]:
            return f"① 룬 후보: 룬 페이지 {d['total']}종을 모두 사용 (고정되었거나 후보가 적음)"
        return (f"① 룬 후보 좁히기: 룬 페이지 {d['total']}종을 대표 빌드 {d['probes']}개로 평가 → "
                f"{d['kept']}종만 남김 ({d['total'] - d['kept']}종 버림)")
    if event.kind == "beam_stage":
        passed = f", 사용자 조건 통과 {d['passed']:,}개" if d["passed"] < d["evaluated"] else ""
        return (f"② {d['round']}회차 {d['stage']}코어: 후보 {d['evaluated']:,}개 평가{passed} → "
                f"상위 {d['kept']:,}개 유지 ({d['dropped']:,}개 버림)")
    if event.kind == "local_search":
        return (f"③ 국소 탐색: 시작점 {d['starts']}개에서 코어·순서·신발·룬을 하나씩 바꿔 개선 {d['moves']}회 "
                f"(점수 {pct(d['before'])} → {pct(d['after'])})")
    if event.kind == "widen":
        reason = "개선이 있어" if d["improved"] else "최소 2회 탐색 규칙에 따라"
        return (f"④ 범위 조정: 빔 폭 {d['width_from']} → {d['width_to']}, 룬 후보 {d['pages_from']} → {d['pages_to']} "
                f"({reason} 한 번 더 탐색)")
    if event.kind == "done":
        timed = " (시간 예산 초과로 중간 결과)" if d["timed_out"] else ""
        return (f"⑤ 완료: 빌드 {d['plans']:,}개 평가, 시뮬레이션 {d['simulations']:,}회, "
                f"캐시 재사용 {d['cache_hits']:,}회, {event.elapsed:.1f}초{timed}")
    return event.kind


def trace_lines(trace: Sequence[SearchEvent]) -> List[str]:
    return [trace_line(e) for e in trace]


def funnel_rows(trace: Sequence[SearchEvent]) -> List[Dict[str, object]]:
    """단계마다 평가한 후보 수와 남긴 수 (깔때기 막대용)."""
    rows = []
    for e in trace:
        if e.kind == "shortlist" and e.data["probes"]:
            rows.append({"단계": "룬 후보", "평가": e.data["total"], "유지": e.data["kept"]})
        elif e.kind == "beam_stage":
            rows.append({"단계": f"{e.data['round']}회차 {e.data['stage']}코어",
                         "평가": e.data["evaluated"], "유지": e.data["kept"]})
    return rows


def score_timeline_rows(trace: Sequence[SearchEvent]) -> List[Dict[str, object]]:
    """시간에 따른 지금까지의 1등 점수 (선 그래프용)."""
    return [
        {"경과(초)": round(e.elapsed, 2), "1등 점수(%)": round(e.best_score * 100, 2)}
        for e in trace if e.best_score is not None
    ]


# --- 다시 계획 전후 비교 ------------------------------------------------------------------


def compare_recommendations(
    old: Recommendation, new: Recommendation, ctx: EvaluationContext
) -> Dict[str, object]:
    """이전 추천과 새 추천의 차이 (바뀐 점 문장 + 같은 단계·상대의 시간 변화 표)."""
    lines = []
    if old.best.cores != new.best.cores:
        lines.append("구매 순서: " + " → ".join(build_names(ctx, old.best.cores)) + "  ⇒  "
                     + " → ".join(build_names(ctx, new.best.cores)))
    else:
        lines.append("구매 순서는 그대로: " + " → ".join(build_names(ctx, new.best.cores)))
    if old.next_item != new.next_item:
        lines.append(f"다음에 살 아이템: {ctx.items[old.next_item].name} ⇒ {ctx.items[new.next_item].name}")
    if old.best.boots != new.best.boots:
        lines.append(f"신발: {ctx.items[old.best.boots].name} ⇒ {ctx.items[new.best.boots].name}")
    if old.rune_page.keystone.key != new.rune_page.keystone.key:
        lines.append(f"핵심 룬: {old.rune_page.keystone.name} ⇒ {new.rune_page.keystone.name}")
    lines.append(f"종합 점수: {pct(old.score)} ⇒ {pct(new.score)} (평가 단계: "
                 f"{'·'.join(str(s.stage) for s in old.stages)}코어 ⇒ {'·'.join(str(s.stage) for s in new.stages)}코어)")

    old_times = {(s.stage, i): (m.opponent_name, m.time) for s in old.stages for i, m in enumerate(s.matchups)}
    rows = []
    for s in new.stages:
        for i, m in enumerate(s.matchups):
            if (s.stage, i) in old_times:
                _, old_time = old_times[(s.stage, i)]
                change = m.time - old_time if math.isfinite(m.time) and math.isfinite(old_time) else None
                rows.append({
                    "단계": f"{s.stage}코어", "상대": m.opponent_name,
                    "이전 시간(초)": _time(old_time), "새 시간(초)": _time(m.time),
                    "변화(초)": round(change, 2) if change is not None else None,
                })
    return {"lines": lines, "rows": rows}
