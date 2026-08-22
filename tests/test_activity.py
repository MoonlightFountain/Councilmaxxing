"""Unit tests for the pure helpers behind recent_activity / next_meeting_estimate (real Hackney names)."""

from __future__ import annotations

from datetime import date

from gateway import activity
from gateway.activity import (
    ParsedMeeting,
    estimate_cadence,
    money_in,
    parse_meeting_name,
    summarise_committees,
    topics_for,
)


def test_parse_name_prefers_name_date_over_api_date():
    p = parse_meeting_name("Council - Tuesday 28 July 2026 7.00 pm", api_date="2026-07-27T00:00:00")
    assert p.committee == "Council"
    assert p.date == date(2026, 7, 28) and p.date_source == "name"
    assert p.time == "19:00" and p.weekday == "Tuesday" and p.flags == []


def test_parse_name_flags_and_sub_committee_letters():
    p = parse_meeting_name("Licensing Sub Committee A - Thursday 30 July 2026 7.00 pm, MOVED", "2026-07-29")
    assert p.committee == "Licensing Sub Committee A" and p.flags == ["MOVED"]
    p = parse_meeting_name("Hackney Procurement Board - Wednesday 22 July 2026 2.00 pm, NEW", "2026-07-22")
    assert p.committee == "Hackney Procurement Board" and p.flags == ["NEW"] and p.time == "14:00"
    # "New" inside a committee name is not a flag
    p = parse_meeting_name("New Homes Committee - Monday 6 July 2026 6.30 pm", "2026-07-06")
    assert p.flags == [] and p.committee == "New Homes Committee"


def test_parse_name_short_month_and_fallbacks():
    p = parse_meeting_name("Cabinet - 1 Feb 2026", "2026-02-01")
    assert p.committee == "Cabinet" and p.date == date(2026, 2, 1) and p.date_source == "name"
    p = parse_meeting_name("Cabinet Procurement and Insourcing Committee", "2026-07-15")
    assert p.committee == "Cabinet Procurement and Insourcing Committee" and p.date_source == "api"
    p = parse_meeting_name("Overview - Something", None)
    assert p.date is None and p.date_source == "none" and p.committee == "Overview - Something"
    p = parse_meeting_name("Planning - Friday 31 February 2026 6.00 pm", "2026-03-03")  # invalid name date
    assert p.date == date(2026, 3, 3) and p.date_source == "api"


def test_money_in():
    assert money_in("approve the procurement ... with a total value of up to £1,932,000 over 7 years") == [1_932_000]
    assert money_in("a £1.9m contract and £150k grant; £2.5 million capital") == [1_900_000, 150_000, 2_500_000]
    assert money_in("no money here") == [] and money_in(None) == []


def test_topics_for():
    assert topics_for("F S730 202627 Overall Financial Position Report - May 2026")[0] == "finance_budget"
    assert topics_for("Petition e-open London Fields Paddling Pool.pdf")[0] == "leisure_culture"
    assert "transport_highways" in topics_for("Low Traffic Neighbourhood scheme")
    assert topics_for("") == [] and len(topics_for("housing planning traffic waste climate")) == 3
    assert topics_for("Review report - Sevente 283 Hackney Road.pdf") == []  # "road" is not a transport signal
    assert "children_send_education" not in topics_for("Savings and spending review")  # "send" must be a whole word
    assert set(topics_for("SEND transport policy")) == {"children_send_education", "transport_highways"}
    assert topics_for("Passenger Transport Framework") == ["transport_highways"]  # not "sport"
    assert set(topics_for("Libraries strategy and tenancies")) == {"leisure_culture", "housing_homelessness"}  # stems extend
    assert topics_for("Business rates") == ["economy_high_streets"]  # "bus" must not match "business"


def test_estimate_cadence_monthly_and_insufficient():
    today = date(2026, 2, 10)
    monthly = [date(2025, m, 3) for m in range(3, 13)] + [date(2026, 1, 5), date(2026, 2, 2)]
    est = estimate_cadence(monthly, today)
    assert est and est["confidence"] == "high" and 28 <= est["median_gap_days"] <= 33
    assert date.fromisoformat(est["estimated_next_date"]) >= today and est["steps_projected"] == 1
    assert estimate_cadence([date(2026, 1, 1), date(2026, 2, 1)], today) is None
    # long-lapsed committee: projected forward several steps -> not high confidence
    stale = [date(2025, 1, 6), date(2025, 2, 3), date(2025, 3, 3), date(2025, 4, 7), date(2025, 5, 5), date(2025, 6, 2)]
    est = estimate_cadence(stale, today)
    assert est and est["confidence"] == "low" and est["steps_projected"] > 2
    annual = [date(2023, 5, 1), date(2024, 5, 1), date(2025, 5, 1)]
    assert estimate_cadence(annual, today)["confidence"] == "low"


def test_summarise_committees_sorts_by_next_estimate():
    today = date(2026, 2, 10)
    ms = [ParsedMeeting(f"Cabinet - {d.isoformat()}", "Cabinet", d, "name", "18:00", meeting_id=i)
          for i, d in enumerate([date(2025, m, 3) for m in range(6, 13)] + [date(2026, 1, 5), date(2026, 2, 2)])]
    ms += [ParsedMeeting("Audit - x", "Audit Committee", date(2026, 1, 20), "name", "19:00")]
    rows = summarise_committees(ms, today)
    assert [r["committee"] for r in rows] == ["Cabinet", "Audit Committee"]
    assert rows[0]["usual_weekday"] and rows[0]["usual_time"] == "18:00" and rows[0]["last_meeting"]["date"] == "2026-02-02"
    assert rows[1]["confidence"] == "insufficient_data" and rows[1]["estimated_next_date"] is None
    assert set(activity.TOPICS) >= {"housing_homelessness", "finance_budget"}
