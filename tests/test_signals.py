from councilgraph import signals


def test_positive_closure_match_with_window():
    text = "x" * 400 + "Cabinet approves the proposed closure of Westcliff Library from April 2027." + "y" * 600
    hits, excluded = signals.scan_text(text, "proposed_closure")
    assert excluded == 0
    assert len(hits) == 1
    h = hits[0]
    assert h.signal_type == "proposed_closure"
    assert h.matched_term == "proposed closure"
    assert text[h.char_start:h.char_end].lower() == "proposed closure"
    # 300 before / 500 after the match, exact text
    assert h.excerpt == text[h.char_start - 300 : h.char_end + 500]


def test_negative_context_is_excluded_and_counted():
    text = (
        "The Committee recorded its view that the Council should avoid cuts to the youth service. "
        "Officers confirmed there will be no reduction in refuse collection frequency. "
        "The Section 151 Officer highlighted the risk of cuts to discretionary services."
    )
    hits, excluded = signals.scan_text(text, "all", min_gap=0)
    assert hits == []
    assert excluded >= 3


def test_false_friend_cut_off_excluded():
    hits, excluded = signals.scan_text("The cut-off date for responses is 30 June 2026.", "all")
    assert hits == [] and excluded == 1


def test_plural_and_hyphen_tolerant_terms():
    hits, _ = signals.scan_text("Members noted the proposed closures of two branches.", "closure")
    assert hits and hits[0].matched_term == "proposed closure"


def test_max_per_doc_and_min_gap_collapse():
    sentence = "approve the proposed closure of branch A. "
    text = (sentence + " " * 250) * 10
    hits, _ = signals.scan_text(text, "closure", max_per_doc=3)
    assert len(hits) == 3
    near = "proposed closure proposed closure proposed closure"
    hits, _ = signals.scan_text(near, "closure")
    assert len(hits) == 1  # within min_gap -> one passage


def test_unknown_term_group_rejected():
    import pytest

    with pytest.raises(ValueError):
        signals.signal_types_for("bananas")


def test_aliases_and_prefilter():
    assert signals.signal_types_for("cuts") == ["proposed_reduction", "proposed_closure"]
    assert signals.signal_types_for("all") == [
        "proposed_reduction", "proposed_closure", "service_restructuring"
    ]
    pat = signals.prefilter_regex("all")
    assert pat.startswith("(") and "closure" in pat and "cut" in pat
