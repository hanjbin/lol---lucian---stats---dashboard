"""룬 페이지 열거 테스트 (app/services/rune_pages.py)."""
from app.models.rune import RuneTree
from app.services.rune_pages import all_rune_pages, effective_key, effective_rune_pages, keystone_of
from tests.test_rune import make_page


def test_counts_for_patch_16_23_1_data():
    assert sum(1 for _ in all_rune_pages()) == 2464
    assert len(effective_rune_pages()) == 374


def test_pages_differing_only_in_no_effect_runes_share_a_key():
    trees = RuneTree.load_all()
    a = make_page(trees, "Precision", "PressTheAttack", ["Triumph", "LegendAlacrity", "CutDown"],
                  "Inspiration", ["MagicalFootwear", "BiscuitDelivery"])
    b = make_page(trees, "Precision", "PressTheAttack", ["PresenceOfMind", "LegendAlacrity", "CutDown"],
                  "Inspiration", ["CashBack", "TimeWarpTonic"])
    assert effective_key(a) == effective_key(b) == ("CutDown", "LegendAlacrity", "PressTheAttack")
    c = make_page(trees, "Precision", "PressTheAttack", ["Triumph", "LegendAlacrity", "CutDown"],
                  "Inspiration", ["MagicalFootwear", "JackOfAllTrades"])
    assert "JackOfAllTrades" in effective_key(c)


def test_representatives_are_stable_and_valid():
    first = effective_rune_pages()
    second = effective_rune_pages()
    assert list(first) == list(second)
    for key, page in first.items():
        assert effective_key(page) == key
    assert effective_key(None) == ()


def test_keystone_is_the_core_rune():
    page = next(iter(effective_rune_pages().values()))
    assert keystone_of(page) == page.keystone.key
    assert keystone_of(None) is None
