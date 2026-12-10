"""빌드 추천 페이지 (Project 2). Project 1 화면(app/main.py)은 그대로 두고 사이드바 메뉴로 이동한다.

실행: streamlit run app/main.py  ->  왼쪽 메뉴 "빌드 추천"
"""
import sys
import time
import urllib.request
from pathlib import Path

# streamlit은 실행한 스크립트 폴더만 경로에 넣으므로 프로젝트 루트를 직접 추가 (main.py와 같은 방식)
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import altair as alt  # noqa: E402
import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from app.agent.explain import rune_page_text  # noqa: E402
from app.agent.recommend import BuildAgent, Recommendation  # noqa: E402
from app.agent.search import DEFAULT_TIME_BUDGET, SearchEvent  # noqa: E402
from app.services.build_evaluator import EvaluationContext  # noqa: E402
from app.services.rune_pages import effective_rune_pages  # noqa: E402
from app.ui import tables  # noqa: E402
from app.ui.inputs import (  # noqa: E402
    CUSTOM_WEIGHTS,
    OBJECTIVE_CHOICES,
    STAGE_WEIGHT_CHOICES,
    FormState,
    build_observation,
    opponent_type_names,
)
from app.ui.rune_picker import rune_picker  # noqa: E402

SLOW_PAUSE_SECONDS = 1.5
ICON_CHECK_SECONDS = 2
# 차트 색 (dataviz 기본 팔레트 1·2번, 밝은/어두운 테마 각각 검증)
COLORS = {"light": {"유지": "#2a78d6", "버림": "#eb6834", "surface": "#fcfcfb"},
          "dark": {"유지": "#3987e5", "버림": "#d95926", "surface": "#1a1a19"}}

st.set_page_config(page_title="루시안 빌드 추천", page_icon="🧭", layout="wide")


# --- 준비 ------------------------------------------------------------------------------


def get_agent() -> BuildAgent:
    """세션마다 에이전트 하나 (평가 캐시가 남아 다시 계획이 빠름).

    _test_agent_options는 화면 테스트 전용: 작은 탐색 공간으로 빠르게 돌린다.
    """
    if "agent" not in st.session_state:
        options = dict(st.session_state.get("_test_agent_options", {}))
        page_keys = options.pop("page_keys", None)
        pages = effective_rune_pages()
        if page_keys is not None:
            pages = {k: pages[tuple(k)] for k in map(tuple, page_keys)}
        st.session_state.agent = BuildAgent(EvaluationContext(), pages=pages, **options)
    return st.session_state.agent


@st.cache_data(ttl=600, show_spinner=False)
def icons_available(url: str) -> bool:
    """Data Dragon 이미지에 접속되는지 (안 되면 아이템 이름만 보여 줌)."""
    try:
        request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "lucian-build-agent"})
        with urllib.request.urlopen(request, timeout=ICON_CHECK_SECONDS) as response:
            return response.status == 200
    except OSError:
        return False


def show_icons() -> bool:
    if "_test_icons" in st.session_state:
        return st.session_state["_test_icons"]
    return icons_available(tables.item_icon_url("1055"))


def theme_colors() -> dict:
    try:
        return COLORS["dark" if st.context.theme.type == "dark" else "light"]
    except AttributeError:
        return COLORS["light"]


agent = get_agent()
ctx = agent.ctx
names = {i: item.name for i, item in ctx.items.items()}
history = st.session_state.setdefault("history", [])

st.title("루시안 빌드 추천 에이전트")
st.caption(f"데이터 기준: {tables.data_version()} (로컬 데이터 · Data Dragon 최신값은 쓰지 않음)")


# --- 입력 (사이드바) ---------------------------------------------------------------------

type_names = list(opponent_type_names(ctx).values())
with st.sidebar:
    st.header("상대 구성")
    st.caption("같은 유형을 여러 줄 넣을 수 있어요. 가중치를 비우면 같은 비율로 나눕니다.")
    opponent_table = st.data_editor(
        pd.DataFrame([{"유형": "탱커", "가중치": None}, {"유형": "물몸", "가중치": None}]),
        num_rows="dynamic",
        column_config={
            "유형": st.column_config.SelectboxColumn("유형", options=type_names, required=False),
            "가중치": st.column_config.NumberColumn("가중치", min_value=0.0, step=0.1, help="비우면 같은 비율"),
        },
        key="opponent_table",
        hide_index=True,
    )

    st.header("현재 단계")
    owned_count = st.radio("보유 코어 수", [0, 1, 2], horizontal=True,
                           format_func=lambda n: "게임 시작 전" if n == 0 else f"{n}코어 보유")
    owned_boots, owned_cores, runes = None, [], None
    if owned_count:
        owned_boots = st.selectbox("산 신발", ctx.candidate_boots, format_func=names.get)
        for n in range(owned_count):
            owned_cores.append(st.selectbox(f"{n + 1}번째 코어", ctx.candidate_cores, format_func=names.get,
                                            key=f"owned_core_{n}"))
        with st.expander("룬 페이지 (게임 시작 후 고정)", expanded=True):
            runes = rune_picker("owned_runes")

    st.header("평가")
    objective = st.radio("평가 기준", list(OBJECTIVE_CHOICES), horizontal=True)
    stage_weights = st.selectbox("구간 가중치", STAGE_WEIGHT_CHOICES,
                                 help="보통 1/3씩 · 초반 0.5/0.3/0.2 · 강한 초반 0.6/0.3/0.1 · 후반 0.2/0.3/0.5")
    custom = (1 / 3, 1 / 3, 1 / 3)
    if stage_weights == CUSTOM_WEIGHTS:
        cols = st.columns(3)
        custom = tuple(cols[i].number_input(f"{i + 1}코어", min_value=0.0, value=1 / 3, step=0.05, key=f"w{i}")
                       for i in range(3))

    st.header("사용자 조건 (3코어 기준)")
    require_durable = st.checkbox("내구 아이템 필수")
    min_jack = st.number_input("다재다능 최소 스택", 1, 10, 10) if st.toggle("다재다능 최소 스택 조건") else None
    min_haste = st.number_input("스킬 가속 하한", 0.0, 200.0, 40.0, 5.0) if st.toggle("스킬 가속 하한 조건") else None

    slow = st.toggle("천천히 보기 (영상용, 단계마다 1.5초 멈춤)", value=False)
    with st.expander("고급 설정"):
        budget = st.slider("시간 예산(초)", 10, 60, int(DEFAULT_TIME_BUDGET),
                           help="이 시간이 지나면 그때까지의 1등을 추천합니다. 천천히 보기로 멈춘 시간은 빼고 셉니다.")
    clicked = st.button("추천 받기", type="primary", width="stretch")


# --- 에이전트 실행 ------------------------------------------------------------------------


def run_agent(observation, label: str, compare_to=None) -> None:
    agent.time_budget = budget
    box = st.status("에이전트가 빌드를 탐색하는 중...", expanded=True)

    def on_event(event: SearchEvent) -> None:
        box.write(tables.trace_line(event))
        if slow and event.kind != "start":
            time.sleep(SLOW_PAUSE_SECONDS)

    try:
        rec = agent.recommend(observation, on_event)
    except (ValueError, TimeoutError, RuntimeError) as e:
        box.update(label="탐색 실패", state="error")
        st.error(str(e))
        return
    box.update(label=f"탐색 완료 · {rec.stats.elapsed:.1f}초 · 빌드 {rec.stats.plans_scored:,}개 평가",
               state="complete", expanded=False)
    history.append({"label": label, "observation": observation, "rec": rec, "compare_to": compare_to})


if clicked:
    form = FormState(
        opponent_rows=opponent_table.to_dict("records"), objective=objective, stage_weights=stage_weights,
        custom_weights=custom, owned_boots=owned_boots, owned_cores=owned_cores, runes=runes,
        require_durable=require_durable, min_jack=min_jack, min_haste=min_haste,
    )
    observation, errors = build_observation(form, ctx)
    if errors:
        for error in errors:
            st.error(error)
    else:
        history.clear()
        run_agent(observation, "1차 추천")


# --- 결과 ------------------------------------------------------------------------------


def item_row(item_ids, highlight=None) -> None:
    """아이템 아이콘 + 이름 (인터넷이 안 되면 이름만)."""
    icons = show_icons()
    cols = st.columns(max(len(item_ids), 1))
    for col, item_id in zip(cols, item_ids):
        with col:
            if icons:
                st.image(tables.item_icon_url(item_id), width=48)
            label = names[item_id]
            st.markdown(f"**{label}**" if item_id == highlight else label)


def stage_table(rows) -> None:
    st.dataframe(
        pd.DataFrame(rows),
        hide_index=True,
        width="stretch",
        column_config={
            "1등 대비(%)": st.column_config.ProgressColumn("1등 대비(%)", min_value=0, max_value=100, format="%.1f%%"),
            "처치 시간(초)": st.column_config.NumberColumn(format="%.2f"),
            "25% 시간(초)": st.column_config.NumberColumn(format="%.2f"),
            "가중치": st.column_config.NumberColumn(format="%.0f%%"),
        },
    )


def funnel_chart(trace) -> None:
    rows = tables.funnel_rows(trace)
    if not rows:
        return
    colors = theme_colors()
    order = [r["단계"] for r in rows]
    data = pd.DataFrame(
        [{"단계": r["단계"], "구분": "유지", "후보 수": r["유지"]} for r in rows]
        + [{"단계": r["단계"], "구분": "버림", "후보 수": r["평가"] - r["유지"]} for r in rows]
    )
    chart = alt.Chart(data, title="단계마다 평가한 후보 중 남긴 수").mark_bar(
        cornerRadiusEnd=4, stroke=colors["surface"], strokeWidth=2,
    ).encode(
        y=alt.Y("단계:N", sort=order, title=None),
        x=alt.X("sum(후보 수):Q", title="후보 수"),
        color=alt.Color("구분:N", scale=alt.Scale(domain=["유지", "버림"], range=[colors["유지"], colors["버림"]]),
                        legend=alt.Legend(title=None, orient="top")),
        order=alt.Order("구분:N", sort="descending"),
        tooltip=["단계", "구분", alt.Tooltip("후보 수:Q", format=",")],
    )
    st.altair_chart(chart, width="stretch")
    with st.expander("표로 보기"):
        st.dataframe(pd.DataFrame(rows), hide_index=True)


def score_chart(trace) -> None:
    rows = tables.score_timeline_rows(trace)
    if len(rows) < 2:
        return
    data = pd.DataFrame(rows)
    chart = alt.Chart(data, title="탐색이 진행되며 오른 1등 점수 (전체 1등 대비 %)").mark_line(
        strokeWidth=2, color=theme_colors()["유지"], point=alt.OverlayMarkDef(size=64, filled=True),
    ).encode(
        x=alt.X("경과(초):Q"),
        y=alt.Y("1등 점수(%):Q", scale=alt.Scale(zero=False)),
        tooltip=[alt.Tooltip("경과(초):Q", format=".2f"), alt.Tooltip("1등 점수(%):Q", format=".2f")],
    )
    st.altair_chart(chart, width="stretch")
    with st.expander("표로 보기"):
        st.dataframe(data, hide_index=True)


def render(entry) -> None:
    rec: Recommendation = entry["rec"]
    obs = entry["observation"]
    st.header(f"{entry['label']}: 추천안")
    left, right = st.columns([1, 2])
    with left:
        st.metric("다음에 살 아이템", names[rec.next_item])
        if show_icons():
            st.image(tables.item_icon_url(rec.next_item), width=72)
        st.metric("종합 점수 (전체 1등 대비)", tables.pct(rec.score))
    with right:
        st.markdown("**1 → 3코어 구매 순서**")
        item_row(rec.best.cores, highlight=rec.next_item)
        st.markdown(f"**신발**: {tables.boots_text(ctx, rec.best.boots)}")
        st.markdown(f"**룬**: {rune_page_text(rec.rune_page)}")

    sections = tables.explanation_sections(rec)
    st.subheader("왜 골랐나")
    for line in sections.get("평가 조건", []):
        st.caption(line)
    for line in sections.get("왜 이 빌드인가", []):
        st.markdown(f"- {line}")

    st.subheader("단계별·상대별 처치 시간")
    stage_table(tables.stage_rows(rec))

    st.subheader("탐색 과정")
    for line in tables.trace_lines(rec.trace):
        st.markdown(f"- {line}")
    chart_left, chart_right = st.columns(2)
    with chart_left:
        funnel_chart(rec.trace)
    with chart_right:
        score_chart(rec.trace)

    st.subheader("대안 3개")
    if not rec.alternatives:
        st.info("조건을 지키면서 코어나 핵심 룬이 다른 빌드를 찾지 못했습니다.")
    else:
        tabs = st.tabs([f"대안 {n} ({alt_.score_diff_pct:+.1f}%)" for n, alt_ in enumerate(rec.alternatives, 1)])
        for tab, alt_ in zip(tabs, rec.alternatives):
            with tab:
                item_row(alt_.candidate.cores)
                st.markdown(f"**신발**: {tables.boots_text(ctx, alt_.candidate.boots)} · "
                            f"**핵심 룬**: {alt_.rune_page.keystone.name}")
                for line in alt_.differences + alt_.highlights:
                    st.markdown(f"- {line}")
                stage_table(tables.stage_rows_from(agent.stage_details_for(obs, alt_.candidate, alt_.rune_page)))

    st.subheader("순서를 바꾸면")
    st.dataframe(pd.DataFrame(tables.order_rows(rec, ctx)), hide_index=True, width="stretch")


if history:
    render(history[-1])
else:
    st.info("왼쪽에서 상대 구성과 조건을 고르고 '추천 받기'를 누르세요.")
