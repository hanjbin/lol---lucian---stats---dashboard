"""가능한 모든 룬 페이지 열거와, 딜 계산에 영향 없는 룬을 묶은 "실질 룬 페이지".

- 메인 트리(키스톤 1 + 슬롯마다 1) × 보조 트리(서로 다른 슬롯 2개)의 모든 조합 (RunePage 규칙과 동일).
- 딜과 무관한 룬(effect = "none": 승전보, 비스킷 배달 등)만 다른 페이지는 처치 시간이 같으므로,
  딜에 영향 있는 룬(effect = "stat"/"combo")의 집합을 effective_key로 묶는다. 16.23.1 데이터 기준 2464종 -> 374종.
- 대표 페이지는 data/runes.json 순서상 처음 나오는 페이지 (트리/룬 목록이 많이 쓰는 룬 순으로 정리돼 있음).
  추천 결과의 딜 무관 룬은 대표 페이지 것을 보여 주지만, 같은 실질 키 안에서는 자유롭게 바꿔도 결과가 같다.
"""
import itertools
from typing import Dict, Iterator, Optional, Tuple

from app.models.rune import RunePage, RuneTree

NO_EFFECT = "none"
EffectiveKey = Tuple[str, ...]


def all_rune_pages(trees: Optional[Dict[str, RuneTree]] = None) -> Iterator[RunePage]:
    trees = trees or RuneTree.load_all()
    for primary in trees.values():
        if not primary.allow_primary:
            continue
        for keystone in primary.keystones:
            for primary_runes in itertools.product(*primary.minor_rows):
                for secondary in trees.values():
                    if not secondary.allow_secondary or secondary.key == primary.key:
                        continue
                    minors = [rune for row in secondary.minor_rows for rune in row]
                    for a, b in itertools.combinations(minors, 2):
                        if a.row == b.row:
                            continue
                        yield RunePage(primary, keystone, tuple(primary_runes), secondary, (a, b))


def effective_key(page: Optional[RunePage]) -> EffectiveKey:
    """딜에 영향 있는 룬 키의 정렬된 튜플 (룬 페이지 없음 = 빈 튜플)."""
    if page is None:
        return ()
    return tuple(sorted(rune.key for rune in page.runes if rune.effect != NO_EFFECT))


def effective_rune_pages(trees: Optional[Dict[str, RuneTree]] = None) -> Dict[EffectiveKey, RunePage]:
    """실질 룬 페이지 {effective_key: 대표 페이지}. 키 정렬 순서로 반환 (항상 같은 순서)."""
    pages: Dict[EffectiveKey, RunePage] = {}
    for page in all_rune_pages(trees):
        pages.setdefault(effective_key(page), page)
    return dict(sorted(pages.items()))


def keystone_of(page: Optional[RunePage]) -> Optional[str]:
    """핵심 룬 = 키스톤 키 (대안 판정에 사용)."""
    return page.keystone.key if page else None
