import pytest

from app import rules, settings


def d(name, status, p=0.95, role=None, **kw):
    return {"department": name, "role": role, "status": status, "probability": p, "remarks": "x", **kw}


@pytest.mark.parametrize("statuses,expected", [
    (["Completed"], "Fully Resolved"), (["Completed", "Completed"], "Fully Resolved"),
    (["Completed", "In Progress"], "Partially Resolved"), (["Completed", "Referred"], "Partially Resolved"),
    (["In Progress", "Referred"], "Action Initiated"), (["Unclear", "Referred"], "Inconclusive"),
    (["Referred"], "Pending"), (["Pending", "Referred"], "Pending")])
def test_category(statuses, expected):
    assert rules.derive_category(statuses) == expected


def test_score_weights_lead_more():
    r = rules.assess([d("A", "Completed", role="Lead"), d("B", "Referred", role="Supporting")])
    assert r["resolution_score"] == round((100 * 1.5 + 10) / 2.5)


def test_score_uses_expected_status_credit_and_complaint_relevance():
    dept = d("A", "Completed", probs={"Completed": 0.5, "In Progress": 0.5},
             relevance_probability=0.5)
    result = rules.assess([dept])

    assert result["resolution_score"] == 31


def test_low_complaint_relevance_reduces_score_and_requires_review():
    result = rules.assess([d("A", "Completed", relevance_probability=0.2)], relevance_threshold=0.29)

    assert result["resolution_score"] == 20
    assert result["needs_review"]
    assert any("may not address the complaint" in warning for warning in result["warnings"])


def test_confident_full_resolution_not_flagged():
    r = rules.assess([d("A", "Completed", 0.97), d("B", "Completed", 0.92)])
    assert r["resolution_category"] == "Fully Resolved" and not r["needs_review"]


def test_low_confidence_goes_to_review():
    r = rules.assess([d("A", "Completed", 0.62)])
    assert r["needs_review"] and any("Low-certainty" in w for w in r["warnings"])


def test_inconclusive_has_no_score_and_review():
    r = rules.assess([d("A", "Unclear", 0.99)])
    assert r["resolution_score"] is None and r["needs_review"]


def test_no_evidence_is_pending_review_and_does_not_drag_confidence():
    r = rules.assess([d("A", "Completed", 0.97), d("B", "Pending", 0.5, status_source="none", remarks="")])
    assert r["needs_review"] and r["confidence"] == 0.97 and any("No remarks" in w for w in r["warnings"])


def test_bare_claim_flagged():
    r = rules.assess([d("A", "Completed", 0.99, bare_claim=True)])
    assert r["needs_review"] and any("without any detail" in w for w in r["warnings"])


def test_pointer_remark_without_usable_attachment_goes_to_review():
    assert rules.assess([d("A", "Unclear", 0.99, attachment_is_substance=True)])["needs_review"]


def test_status_from_attachment_review_depends_on_setting(monkeypatch):
    dept = [d("A", "Completed", 0.97, status_source="attachment")]
    assert rules.assess(dept)["needs_review"]
    monkeypatch.setattr(settings, "ATTACHMENT_REVIEW", False)
    assert not rules.assess([d("A", "Completed", 0.97, status_source="attachment")])["needs_review"]


def test_conflict_issue_and_mixed_all_need_review():
    assert rules.assess([d("A", "Completed", 0.97, conflict=True)])["needs_review"]
    r = rules.assess([d("A", "Completed", 0.97, attachment_issue="the text is mostly devanagari")])
    assert r["needs_review"] and any("could not be used" in w for w in r["warnings"])
    assert rules.assess([d("A", "Completed", 0.97, status_source="attachment", attachment_mixed=True)])["needs_review"]


def test_missing_attachment_is_warned():
    r = rules.assess([d("A", "Completed", 0.97, attachment_referenced=True, attachment_is_substance=False, attachment=None)])
    assert any("not supplied" in w for w in r["warnings"]) and not r["needs_review"]


def test_unknown_status_rejected():
    with pytest.raises(ValueError):
        rules.assess([d("A", "Not Done")])


def test_flags():
    assert rules.is_bare_claim("Complaint resolved.") and not rules.is_bare_claim("The drain was cleaned and tested.")
    assert rules.references_attachment("Report is attached.") and not rules.references_attachment("No document attached.")
    f = rules.remark_flags("Report is attached.")
    assert f["attachment_referenced"] and f["attachment_is_substance"]


# ---- resolve_status
R = lambda s, p: {"status": s, "probability": p, "probs": {s: p}}                              # noqa: E731
A = lambda s, p, c=True: {"status": s, "probability": p, "probs": {s: p}, "confident": c}      # noqa: E731


def test_resolve_no_remark_no_attachment_is_pending():
    assert rules.resolve_status(None, None)["source"] == "none"
    assert rules.resolve_status(None, None)["status"] == "Pending"


def test_resolve_attachment_only():
    r = rules.resolve_status(None, A("Completed", 0.95))
    assert (r["status"], r["source"]) == ("Completed", "attachment")
    r = rules.resolve_status(None, {"status": "Unclear", "probability": 0.4, "probs": None, "confident": False})
    assert (r["status"], r["source"]) == ("Unclear", "attachment")


def test_resolve_weak_remark_uses_attachment():
    assert rules.resolve_status(R("Unclear", 0.95), A("Completed", 0.95))["source"] == "attachment"
    assert rules.resolve_status(R("Completed", 0.55), A("In Progress", 0.95))["status"] == "In Progress"
    assert rules.resolve_status(R("Unclear", 0.9), A("Completed", 0.95), remark_is_substance=True)["source"] == "attachment"
    unrelated = {**R("Completed", 0.99), "relevance_probability": 0.1}
    assert rules.resolve_status(unrelated, A("In Progress", 0.95), threshold=0.8,
                                relevance_threshold=0.29)["source"] == "attachment"


def test_resolve_strong_remark_wins_and_conflict_is_flagged():
    r = rules.resolve_status(R("Completed", 0.97), A("Referred", 0.95))
    assert (r["status"], r["source"], r["conflict"]) == ("Completed", "remark", True)
    r = rules.resolve_status(R("Completed", 0.97), A("Completed", 0.95))
    assert not r["conflict"]
    r = rules.resolve_status(R("Completed", 0.97), A("Referred", 0.5, c=False))
    assert r["source"] == "remark" and not r["conflict"]
