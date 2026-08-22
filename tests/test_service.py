import pytest

from councilgraph import service


def test_list_and_resolve_councils():
    names = service.list_councils().councils
    assert names == ["Adur", "Cheshire East", "Southend-on-Sea"]
    assert service.resolve_council("southend") == "Southend-on-Sea"
    assert service.resolve_council("Cheshire East Council") == "Cheshire East"
    with pytest.raises(service.CouncilNotFound) as ei:
        service.resolve_council("Narnia")
    assert ei.value.candidates == []


def test_party_composition_southend():
    pc = service.party_composition("Southend-on-Sea")
    assert pc.council == "Southend-on-Sea"
    # 23 raw rows, one duplicate identifier -> 22 observed memberships
    assert pc.total_observed == 22
    assert pc.seats_by_party == {
        "Labour": 6,
        "Conservative": 6,
        "Liberal Democrat": 3,
        "Independent": 2,
        "Green": 1,
        "Labour and Co-operative": 1,
        "Reform UK": 1,
    }
    assert pc.vacancies == 1
    assert pc.unresolved_count == 1
    assert pc.unresolved_labels == ["Telephone: 01702 215000"]
    assert sum(pc.seats_by_party.values()) + pc.vacancies + pc.unresolved_count == pc.total_observed
    assert "snapshot" in pc.caveat.lower()


def test_party_composition_role_label_is_unresolved():
    pc = service.party_composition("Cheshire East")
    assert pc.unresolved_labels == ["Chairman"]
    assert pc.seats_by_party["Labour"] == 4 and pc.seats_by_party["Conservative"] == 4


def test_activity_summary_fanout_correct():
    a = service.activity_summary("Southend-on-Sea")
    assert a.meeting_count == 2  # the 61-doc meeting counts as ONE
    assert a.decision_count == 1  # the 24-doc decision counts as ONE
    assert a.doc_count == 61 + 9 + 24
    assert 0 < a.text_coverage_rate < 1
    assert a.docs_with_usable_text < a.doc_count
    assert a.date_method == "raw+1d_title_confirmed"

    all_ = service.activity_summary()
    assert all_.council is None
    assert all_.meeting_count == 5 and all_.decision_count == 3
    assert all_.doc_count == 61 + 9 + 14 + 6 + 4 + 24 + 3 + 2


def test_find_signals_closure_southend_has_exact_excerpt_and_source():
    res = service.find_signals("proposed_closure", "Southend-on-Sea")
    assert res.council == "Southend-on-Sea"
    assert res.count >= 2
    terms = {s.matched_term for s in res.signals}
    assert "proposed closure" in terms
    lib = next(s for s in res.signals if "Westcliff Library" in s.excerpt)
    assert lib.signal_type == "proposed_closure"
    assert lib.status == "machine_candidate"
    assert lib.source_url and lib.source_url.startswith("https://democracy.southend.gov.uk/")
    assert lib.meeting and lib.meeting.startswith("Cabinet")
    assert lib.date == "2026-08-18"
    # excerpt is the exact document text around the match
    assert "proposed closure of Westcliff Library" in lib.excerpt


def test_find_signals_negative_context_excluded():
    res = service.find_signals("all", "Southend-on-Sea", limit=50)
    excerpts = " || ".join(s.excerpt for s in res.signals)
    # the negative-context sentences must not be the matched passages
    matched = [s.excerpt[295:330].lower() for s in res.signals]
    assert not any("avoid cuts" in m or "no reduction" in m or "risk of cuts" in m for m in matched)
    assert res.excluded_negative_context >= 3
    assert "cut-off" not in " ".join(s.matched_term for s in res.signals)
    assert excerpts  # sanity


def test_find_signals_all_councils_and_types():
    res = service.find_signals("all", limit=50)
    types = {s.signal_type for s in res.signals}
    assert {"proposed_reduction", "proposed_closure", "service_restructuring"} <= types
    adur = [s for s in res.signals if s.council == "Adur"]
    assert adur and adur[0].matched_term == "withdraw funding"
    # the library report is attached to both the meeting and the decision: no duplicate excerpts
    excerpts = [s.excerpt for s in res.signals]
    assert len(excerpts) == len(set(excerpts))


def test_find_signals_limit_and_bad_group():
    assert service.find_signals("all", limit=1).count == 1
    with pytest.raises(ValueError):
        service.find_signals("bananas")


def test_data_status_contract_ok():
    st = service.data_status()
    assert st.db_exists and st.contract_ok
    assert st.councils == 3
    assert st.tables["core.meetings"]["row_count"] == 5
    assert st.tables["core.doc_texts"]["missing_required"] == []
