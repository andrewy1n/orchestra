from __future__ import annotations

import re

from helpers import skill_text

PRODUCT_CREATE = "canon create --type composer:product "
ITEM_CREATE = "canon create --type composer:product-item"


def _flat() -> str:
    return re.sub(r"\s+", " ", skill_text("init"))


def test_init_proposes_the_product_statement_and_writes_it_after_confirmation():
    text = _flat()
    proposal = text.find("product statement")
    assert proposal >= 0
    assert "purpose" in text[proposal : proposal + 300]
    assert "audience" in text[proposal : proposal + 300]
    confirmation = text.find("only after the user confirms", proposal)
    assert confirmation >= 0
    assert text.find(PRODUCT_CREATE, confirmation) > confirmation
    assert '--subject "product"' in text[text.find(PRODUCT_CREATE) :][:200]


def test_init_proposes_capability_items_and_writes_them_after_confirmation():
    text = _flat()
    proposal = text.find("capability items")
    assert proposal >= 0
    window = text[proposal : proposal + 400]
    for word in ("status", "area", "current", "planned"):
        assert word in window, word
    confirmation = text.find("only after the user confirms", proposal)
    assert confirmation >= 0
    assert text.find(ITEM_CREATE, confirmation) > confirmation
