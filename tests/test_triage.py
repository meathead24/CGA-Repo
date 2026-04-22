from ctl_agent.ingestion.triage import _guess_doc_type


def test_guess_doc_type_matches_lease_keywords() -> None:
    text = "THIS LEASE AGREEMENT is made as of January 1, 2024."
    assert _guess_doc_type(text) == "base_lease"


def test_guess_doc_type_unknown_without_keywords() -> None:
    text = "Random transmittal and notes from call."
    assert _guess_doc_type(text) == "unknown"
