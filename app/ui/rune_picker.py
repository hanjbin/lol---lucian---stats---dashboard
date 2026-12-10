"""룬 페이지 선택 위젯 (빌드 추천 화면, 게임 시작 후 고정된 룬을 입력할 때)."""
from typing import Optional

import streamlit as st

from app.models.rune import RuneTree
from app.ui.inputs import DEFAULT_RUNES, RuneSelection


def rune_picker(key: str, default: Optional[RuneSelection] = None) -> RuneSelection:
    """메인 트리·키스톤·슬롯 3개, 보조 트리·룬 2개를 고른다. 규칙 검사는 inputs.rune_page_from_selection."""
    default = default or DEFAULT_RUNES
    trees = RuneTree.load_all()
    primary_keys = [k for k, t in trees.items() if t.allow_primary]
    primary = st.selectbox(
        "메인 트리", primary_keys, index=primary_keys.index(default.primary),
        format_func=lambda k: trees[k].name, key=f"{key}_primary",
    )
    tree = trees[primary]
    keystones = [r.key for r in tree.keystones]
    keystone = st.selectbox(
        "키스톤", keystones,
        index=keystones.index(default.keystone) if default.keystone in keystones else 0,
        format_func=lambda k: tree.rune(k).name, key=f"{key}_keystone",
    )
    primary_runes = []
    for i, row in enumerate(tree.minor_rows):
        options = [r.key for r in row]
        wanted = default.primary_runes[i] if primary == default.primary else options[0]
        primary_runes.append(st.selectbox(
            f"메인 슬롯 {i + 1}", options, index=options.index(wanted) if wanted in options else 0,
            format_func=lambda k, t=tree: t.rune(k).name, key=f"{key}_p{i}_{primary}",
        ))
    secondary_keys = [k for k, t in trees.items() if t.allow_secondary and k != primary]
    secondary = st.selectbox(
        "보조 트리", secondary_keys,
        index=secondary_keys.index(default.secondary) if default.secondary in secondary_keys else 0,
        format_func=lambda k: trees[k].name, key=f"{key}_secondary",
    )
    sub_tree = trees[secondary]
    minors = [r.key for row in sub_tree.minor_rows for r in row]
    wanted = [k for k in default.secondary_runes if k in minors] if secondary == default.secondary else minors[:1]
    secondary_runes = st.multiselect(
        "보조 룬 2개 (서로 다른 슬롯)", minors, default=wanted, max_selections=2,
        format_func=lambda k: sub_tree.rune(k).name, key=f"{key}_s_{secondary}",
    )
    return RuneSelection(primary, keystone, tuple(primary_runes), secondary, tuple(secondary_runes))
