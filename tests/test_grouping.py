from __future__ import annotations

from ctl_agent.resolution.grouping import (
    DocumentFingerprint,
    group_documents,
    normalize_property_address,
    normalize_tenant_name,
)


def test_normalize_tenant_name_strips_corporate_suffixes() -> None:
    assert normalize_tenant_name("Walgreen Co.") == "walgreen"
    assert normalize_tenant_name("Walgreens Co.") == "walgreens"
    assert normalize_tenant_name("Walgreen Company") == "walgreen"
    assert normalize_tenant_name("The Home Depot, Inc.") == "home depot"


def test_normalize_tenant_name_idempotent() -> None:
    once = normalize_tenant_name("Walgreen Co., Inc.")
    assert normalize_tenant_name(once) == once


def test_normalize_tenant_name_handles_none_and_empty() -> None:
    assert normalize_tenant_name(None) == ""
    assert normalize_tenant_name("") == ""


def test_normalize_property_address_canonicalises_suffixes() -> None:
    a = normalize_property_address("123 Maple Street", "Anywhere", "MA")
    b = normalize_property_address("123 Maple St.", "Anywhere", "MA")
    c = normalize_property_address("123 Maple St., Suite 100", "Anywhere", "MA")
    assert a == b == c


def test_normalize_property_address_handles_none() -> None:
    assert normalize_property_address(None) == ""
    assert normalize_property_address("") == ""


def test_group_documents_collects_same_deal() -> None:
    fps = [
        DocumentFingerprint("a", "Walgreen Co.", "123 Maple Street", "Anywhere", "MA"),
        DocumentFingerprint("b", "Walgreens Co.", "123 Maple St.", "Anywhere", "MA"),
        DocumentFingerprint("c", "Walgreen Company", "123 Maple Street", "Anywhere", "MA"),
        DocumentFingerprint("d", "CVS Pharmacy Inc.", "45 Oak Avenue", "Somewhere", "CA"),
    ]
    groups = group_documents(fps)
    assert len(groups) == 2
    walgreens = next(g for g in groups if "walgreen" in g.tenant_key)
    assert set(walgreens.document_ids) == {"a", "b", "c"}
    cvs = next(g for g in groups if "cvs" in g.tenant_key)
    assert cvs.document_ids == ["d"]


def test_group_documents_flags_unknown_keys_for_review() -> None:
    fps = [DocumentFingerprint("a", None, None)]
    groups = group_documents(fps)
    assert len(groups) == 1
    assert groups[0].review_required is True


def test_group_documents_preserves_order_of_ids() -> None:
    fps = [
        DocumentFingerprint(f"id{i}", "Acme Co.", "10 Pine St", "Anywhere", "NY")
        for i in range(5)
    ]
    groups = group_documents(fps)
    assert len(groups) == 1
    assert groups[0].document_ids == ["id0", "id1", "id2", "id3", "id4"]
