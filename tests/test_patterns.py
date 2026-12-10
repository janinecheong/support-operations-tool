"""Recurring Issue Detection tests (AT-19 to AT-21).

The original tickets.csv is read without modification; synthetic tickets are
built in memory. Database-backed tests use isolated project-local databases.
"""

import csv
import inspect
import random
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

import database
import patterns
import rules
from patterns import (
    INVESTIGATION_CAVEAT, MIN_DISTINCT_CUSTOMERS, classify_symptoms, detect_recurring_issues,
)

CSV_PATH = Path(__file__).resolve().parent.parent / "tickets.csv"


@pytest.fixture(scope="module")
def tickets():
    with CSV_PATH.open(newline="", encoding="utf-8") as f:
        return [rules.Ticket.from_row(row) for row in csv.DictReader(f)]


def make_ticket(ticket_id, customer, firmware, issue, **overrides):
    fields = dict(
        ticket_id=ticket_id, opened=date(2026, 10, 1), customer=customer, country="US",
        delivered=date(2026, 9, 20), firmware=firmware, issue=issue, status="open",
        last_reply_from="customer", last_reply_date=date(2026, 10, 1), notes="",
    )
    fields.update(overrides)
    return rules.Ticket(**fields)


def categories(ticket):
    return {m.category for m in classify_symptoms(ticket)}


def categories_of(issue):
    return categories(make_ticket("S-1", "Someone", "1.0.0", issue))


# ---------------------------------------------------------------------------
# Supplied dataset: expected group and exclusions (AT-19, AT-20)
# ---------------------------------------------------------------------------


def test_dataset_produces_exactly_the_expected_group(tickets):
    issues = detect_recurring_issues(tickets)
    assert len(issues) == 1
    issue = issues[0]
    assert issue.firmware == "2.4.1"
    assert issue.category == "cycle_interruption"
    assert issue.category_label == "Cycle interruption"
    assert issue.ticket_ids == ("T-101", "T-102", "T-103")
    assert issue.ticket_count == 3
    assert issue.customer_count == 3


def test_dataset_group_evidence_comes_from_original_issue_text(tickets):
    issue = detect_recurring_issues(tickets)[0]
    assert [(m.ticket_id, m.evidence) for m in issue.evidence] == [
        ("T-101", "Cycle stops halfway since the last update."),
        ("T-102", "Unit pauses mid-cycle and the light blinks amber."),
        ("T-103", "Stops after about an hour."),
    ]
    assert issue.other_tickets_on_firmware == ("T-106", "T-109")


def test_dataset_exclusions(tickets):
    by_id = {t.ticket_id: t for t in tickets}
    assert categories(by_id["T-106"]) == {"connectivity"}  # Wi-Fi setup, not cycle
    assert categories(by_id["T-109"]) == set()  # refund follow-up, no symptom
    assert categories(by_id["T-112"]) == {"indicator_light"}  # amber light, runs normally
    assert by_id["T-112"].firmware != "2.4.1"
    grouped = {tid for i in detect_recurring_issues(tickets) for tid in i.ticket_ids}
    assert not grouped & {"T-104", "T-105", "T-106", "T-107", "T-108", "T-109", "T-110", "T-111", "T-112"}


def test_dataset_classification_of_every_ticket(tickets):
    assert {t.ticket_id: categories(t) for t in tickets} == {
        "T-101": {"cycle_interruption"},
        "T-102": {"cycle_interruption", "indicator_light"},
        "T-103": {"cycle_interruption"},
        "T-104": set(), "T-105": set(),
        "T-106": {"connectivity"},
        "T-107": set(), "T-108": set(), "T-109": set(), "T-110": set(), "T-111": set(),
        "T-112": {"indicator_light"},
    }


def test_results_are_qualified_as_potential_not_confirmed(tickets):
    issue = detect_recurring_issues(tickets)[0]
    assert "Potential recurring issue" in INVESTIGATION_CAVEAT
    assert "not a confirmed defect" in INVESTIGATION_CAVEAT
    assert "root cause" in INVESTIGATION_CAVEAT
    assert "firmware alone is never enough" in issue.explanation
    assert "3 tickets from 3 distinct customers on firmware 2.4.1" in issue.explanation


# ---------------------------------------------------------------------------
# Grouping rules (ID-18, ID-20, ID-21)
# ---------------------------------------------------------------------------


def test_same_firmware_different_symptoms_not_grouped():
    tickets = [
        make_ticket("S-1", "Ana", "3.0.0", "The cycle stops halfway."),
        make_ticket("S-2", "Ben", "3.0.0", "Cannot connect to Wi-Fi."),
    ]
    assert detect_recurring_issues(tickets) == []


def test_similar_symptoms_on_different_firmware_not_grouped():
    tickets = [
        make_ticket("S-1", "Ana", "3.0.0", "The cycle stops halfway."),
        make_ticket("S-2", "Ben", "3.1.0", "Unit pauses mid-cycle."),
    ]
    assert detect_recurring_issues(tickets) == []


def test_repeat_tickets_from_one_customer_do_not_inflate_customer_count():
    tickets = [
        make_ticket("S-1", "Ana", "3.0.0", "The cycle stops halfway."),
        make_ticket("S-2", "ana ", "3.0.0", "Cycle paused again mid-cycle."),
        make_ticket("S-3", "Ben", "3.0.0", "Unit halts mid-cycle."),
    ]
    issue = detect_recurring_issues(tickets)[0]
    assert issue.ticket_ids == ("S-1", "S-2", "S-3")
    assert issue.ticket_count == 3
    assert issue.customer_count == 2


def test_single_customer_never_qualifies_even_with_many_tickets():
    tickets = [
        make_ticket(f"S-{n}", "Ana", "3.0.0", "The cycle stops halfway.") for n in range(1, 4)
    ]
    assert detect_recurring_issues(tickets) == []


def test_minimum_customer_threshold_is_fixed():
    assert MIN_DISTINCT_CUSTOMERS == 2
    assert list(inspect.signature(detect_recurring_issues).parameters) == ["tickets"]
    with pytest.raises(TypeError):
        detect_recurring_issues([], min_customers=1)  # type: ignore[call-arg]


def test_refund_follow_up_without_symptom_is_not_evidence():
    tickets = [
        make_ticket("S-1", "Ana", "3.0.0", "The cycle stops halfway."),
        make_ticket("S-2", "Ben", "3.0.0", "Following up on my refund request. Nobody has answered."),
    ]
    assert detect_recurring_issues(tickets) == []


def test_firmware_alone_never_groups():
    tickets = [
        make_ticket(f"S-{n}", f"Customer {n}", "3.0.0", "Would like a call this week.")
        for n in range(1, 5)
    ]
    assert detect_recurring_issues(tickets) == []


@pytest.mark.parametrize("data", [[], None])
def test_empty_dataset(data):
    assert detect_recurring_issues(data or []) == []


def test_nonqualifying_dataset():
    tickets = [make_ticket("S-1", "Ana", "3.0.0", "Loves it.")]
    assert detect_recurring_issues(tickets) == []


def test_blank_firmware_is_not_grouped():
    tickets = [
        make_ticket("S-1", "Ana", "", "The cycle stops halfway."),
        make_ticket("S-2", "Ben", " ", "Unit pauses mid-cycle."),
    ]
    assert detect_recurring_issues(tickets) == []


def test_synthetic_dataset_shows_detection_is_not_hardcoded():
    tickets = [
        make_ticket("Z-7", "Quinn Abara", "9.0.0-beta", "The unit halted mid-cycle overnight."),
        make_ticket("Z-3", "Rui Santos", "9.0.0-beta", "Cycle cuts out after 20 minutes."),
        make_ticket("Z-5", "Mira Holm", "9.0.0-beta", "Unable to connect to the network."),
        make_ticket("Z-9", "Lee Park", "9.0.0-beta", "Wi-Fi keeps dropping every evening."),
        make_ticket("Z-1", "Ola Berg", "8.2.0", "Red warning light on the lid."),
    ]
    issues = detect_recurring_issues(tickets)
    assert [(i.firmware, i.category, i.ticket_ids, i.customer_count) for i in issues] == [
        ("9.0.0-beta", "cycle_interruption", ("Z-3", "Z-7"), 2),
        ("9.0.0-beta", "connectivity", ("Z-5", "Z-9"), 2),
    ]


def test_deterministic_regardless_of_input_order(tickets):
    expected = detect_recurring_issues(tickets)
    for seed in range(10):
        shuffled = list(tickets)
        random.Random(seed).shuffle(shuffled)
        assert detect_recurring_issues(shuffled) == expected


def test_detection_does_not_modify_input_or_priorities(tickets):
    before_tickets = list(tickets)
    before_queue = rules.prioritize(tickets)
    detect_recurring_issues(tickets)
    assert tickets == before_tickets
    assert rules.prioritize(tickets) == before_queue


# ---------------------------------------------------------------------------
# Independence from workflow status and notes
# ---------------------------------------------------------------------------


def test_independent_of_workflow_status(tickets):
    expected = detect_recurring_issues(tickets)
    for status in ("resolved", "waiting on us", "waiting on warehouse"):
        assert detect_recurring_issues([replace(t, status=status) for t in tickets]) == expected


def test_source_notes_are_not_symptom_evidence():
    tickets = [
        make_ticket("S-1", "Ana", "3.0.0", "General question.", notes="The cycle stops halfway."),
        make_ticket("S-2", "Ben", "3.0.0", "General question.", notes="Unit pauses mid-cycle."),
    ]
    assert detect_recurring_issues(tickets) == []


def test_database_status_changes_and_internal_notes_do_not_change_groups(db):
    expected = detect_recurring_issues(database.load_tickets(db))
    for tid in ("T-101", "T-102", "T-103", "T-106", "T-112"):
        database.update_status(db, tid, "resolved")
    database.add_note(db, "T-106", "The cycle stops halfway as well.")
    database.add_note(db, "T-109", "Unit pauses mid-cycle too.")
    database.add_note(db, "T-112", "Amber light; cycle stops after an hour.")
    database.add_note(db, "T-101", "Not a real cycle problem.")
    assert detect_recurring_issues(database.load_tickets(db)) == expected


# ---------------------------------------------------------------------------
# Classifier regression cases (manual review findings)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("issue", [
    "Cannot connect to Wi-Fi during setup.",
    "Unable to connect to the network.",
    "Wi-Fi keeps dropping.",
    "It won't pair with the router.",
    "Connection failed during setup on wireless.",
])
def test_connectivity_problem_detected(issue):
    assert "connectivity" in categories_of(issue)


@pytest.mark.parametrize("issue", [
    "Connected to Wi-Fi without problems.",
    "Wi-Fi setup was easy.",
    "Has not disconnected from Wi-Fi since the update.",
    "Asks whether the unit needs a network connection.",
])
def test_connectivity_terms_without_problem_not_detected(issue):
    assert "connectivity" not in categories_of(issue)


@pytest.mark.parametrize("issue", [
    "Cycle stops halfway since the last update.",
    "Unit pauses mid-cycle.",
    "Stops after about an hour.",
    "The cycle cuts out after 20 minutes.",
])
def test_cycle_interruption_detected(issue):
    assert "cycle_interruption" in categories_of(issue)


@pytest.mark.parametrize("issue", [
    "The cycle does not stop anymore.",
    "Cycle completes without stopping.",
    "The cycle no longer pauses.",
    "Please stop sending me emails.",
    "Worked fine before the update.",
])
def test_cycle_denials_and_unrelated_stops_not_detected(issue):
    assert "cycle_interruption" not in categories_of(issue)


@pytest.mark.parametrize("issue", [
    "The light blinks amber.",
    "Red warning light on the lid.",
    "Amber light is blinking.",
    "Indicator shows an error.",
])
def test_unusual_indicator_light_detected(issue):
    assert "indicator_light" in categories_of(issue)


@pytest.mark.parametrize("issue", [
    "Amber light is normal during drying.",
    "The light blinks green during the cycle.",
    "Light flashes as expected.",
    "The light is blinking.",
])
def test_normal_or_unremarkable_indicator_light_not_detected(issue):
    assert "indicator_light" not in categories_of(issue)


def test_indicator_label_does_not_claim_a_confirmed_warning():
    category = next(c for c in patterns.SYMPTOM_CATEGORIES if c.key == "indicator_light")
    assert category.label == "Unusual indicator light reported"
    assert "meaning is not confirmed" in category.description
