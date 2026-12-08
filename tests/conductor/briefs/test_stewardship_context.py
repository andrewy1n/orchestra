from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import make_project

from orchestra.canon.project import Project
from orchestra.composer.architecture import UnknownScopeError
from orchestra.views.project_context import project_context

EFFORT = "refunds-effort"
PHASE = "refunds"


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path)
    project.create(
        record_type="score:effort",
        subject=EFFORT,
        payload={"goal": "Support refunds", "kind": "deliver"},
    )
    project.create(
        record_type="score:phase",
        subject=PHASE,
        payload={"title": "Refunds", "effort": EFFORT, "ordinal": 1, "weight": "light"},
        body="## Problem\nSupport refunds.\n## Approach\nUse billing.\n## Exit criteria\nRefund a payment.",
    )
    return project


def test_product_context_is_scoped_to_the_area(project: Project) -> None:
    project.create(
        record_type="composer:product",
        subject="product",
        payload={"purpose": "Manage merchant payments.", "audience": "Marketplace operators."},
    )
    for area, title in (("billing", "Capture card payments"), ("shipping", "Buy shipping labels")):
        project.create(
            record_type="composer:area",
            subject=area,
            payload={"title": area.title()},
            body=f"## Scope\nOwn {area}.",
        )
        project.create(
            record_type="composer:product-item",
            subject=f"{area}-capability",
            payload={
                "title": title,
                "description": f"Available in {area}.",
                "status": "current",
                "area": area,
            },
        )

    text = project_context(project.records(), "product", ["billing"])

    assert "Manage merchant payments." in text
    assert "Marketplace operators." in text
    assert "Capture card payments" in text
    assert "Buy shipping labels" not in text
    with pytest.raises(UnknownScopeError, match="names no area"):
        project_context(project.records(), "product", ["missing"])


@pytest.mark.parametrize(
    ("kind", "scope"),
    [("area", "billing"), ("component", "billing-adapter"), ("interface", "refund-api")],
)
def test_architecture_context_is_scoped(project: Project, kind: str, scope: str) -> None:
    for area, responsibility in (
        ("billing", "Owns card refunds."),
        ("shipping", "Quotes freight."),
    ):
        project.create(
            record_type="composer:component",
            subject=f"{area}-adapter",
            payload={"area": area},
            body=f"## Responsibility\n{responsibility}",
        )
    project.create(
        record_type="composer:interface",
        subject="refund-api",
        payload={"connects": ["billing-adapter", "shipping-adapter"]},
        body="## Provides\nSubmit a refund.",
    )
    project.create(
        record_type="composer:architecture-decision",
        subject="isolate-stripe",
        payload={"status": "accepted", "affects": ["billing-adapter", "refund-api"]},
        body="## Rationale\nKeep the payment provider replaceable.",
    )
    rule = project.create(
        record_type="score:standing-constraint",
        subject="stripe-isolation",
        payload={
            "area": "billing",
            "rule": "Only billing adapters import Stripe.",
            "check": "true",
            "targets": ["billing-adapter", "refund-api"],
        },
        body="## Basis\nKeep Stripe behind the adapter.",
    )

    project.create(
        record_type="score:standing-constraint",
        subject="billing-wide",
        payload={
            "area": "billing",
            "rule": "Billing operations need audit records.",
            "check": "true",
        },
        body="## Basis\nPreserve the audit trail.",
    )

    text = project_context(project.records(), kind, [scope])

    assert f"## Architecture context for {kind} {scope}" in text
    if kind != "interface":
        assert "Owns card refunds." in text
    assert "Submit a refund." in text
    assert "refund-api" in text
    assert "Keep the payment provider replaceable." in text
    assert "Only billing adapters import Stripe." in text
    assert rule["id"] in text
    assert "Quotes freight." not in text

    assert text.count(rule["id"]) == 1
    if kind == "area":
        assert "Billing operations need audit records." in text
        combined = project_context(project.records(), "area", ["billing", "shipping"])
        assert "Quotes freight." in combined
        assert combined.count(rule["id"]) == 1
    else:
        assert "Billing operations need audit records." not in text

    with pytest.raises(UnknownScopeError, match=f"names no {kind}"):
        project_context(project.records(), kind, ["missing"])
