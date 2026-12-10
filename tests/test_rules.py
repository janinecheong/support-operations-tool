"""Business-logic tests for rules.py.

Covers AT-05 to AT-13 and the business-logic portion of AT-14. The original
tickets.csv is read without modification; synthetic tickets are built in
memory. No database, UI or file output is involved.
"""

import csv
import random
from collections import Counter
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from rules import (
    APPROACHING, CONFIRMED_NO, CONFIRMED_YES, DEPENDENCY, DUE_TODAY,
    ELIGIBILITY_UNCERTAIN, EXPIRED, HOUSE_RULES, IMMINENT,
    MANAGERIAL_AUTHORIZATION_CONSTRAINT, MISSED_COMMITMENT, NO_OUTSTANDING_REPLY,
    NOT_NEAR, NOT_YET_DUE, OVERDUE, P1, P2, P3, P4, REPEATED_CONTACT,
    RESOLVED_STATUS, RESPONSE, SCENARIO_DATE, UNKNOWN, Ticket, active_queue,
    add_business_days, assess_carrier_claim, assess_commitment, assess_refund,
    assess_response, assess_ticket, classify_deadline, prioritize,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = PROJECT_ROOT / "tickets.csv"

# Independently established verification targets (supplied before implementation).
EXPECTED_ORDER = [
    "T-104", "T-110", "T-108", "T-109", "T-102", "T-112",
    "T-101", "T-105", "T-103", "T-107", "T-106", "T-111",
]
EXPECTED_TIERS = {
    "T-104": P1, "T-110": P1,
    "T-108": P2, "T-109": P2, "T-102": P2, "T-112": P2, "T-101": P2, "T-105": P2,
    "T-103": P3, "T-107": P3, "T-106": P3, "T-111": P3,
}
EXPECTED_REPLY_DEADLINES = {
    "T-101": date(2026, 10, 5), "T-102": date(2026, 10, 2), "T-103": date(2026, 10, 5),
    "T-104": date(2026, 9, 25), "T-105": None, "T-106": date(2026, 10, 5),
    "T-107": date(2026, 10, 5), "T-108": date(2026, 9, 30), "T-109": date(2026, 10, 1),
    "T-110": None, "T-111": date(2026, 10, 5), "T-112": date(2026, 10, 2),
}
EXPECTED_WAITING_DAYS = {
    "T-101": 7, "T-102": 4, "T-103": 3, "T-104": 11, "T-105": 17, "T-106": 2,
    "T-107": 3, "T-108": 6, "T-109": 5, "T-110": 10, "T-111": 1, "T-112": 4,
}


@pytest.fixture(scope="module")
def tickets():
    with CSV_PATH.open(newline="", encoding="utf-8") as f:
        return [Ticket.from_row(row) for row in csv.DictReader(f)]


@pytest.fixture(scope="module")
def queue(tickets):
    return prioritize(tickets)


@pytest.fixture(scope="module")
def by_id(queue):
    return {a.ticket.ticket_id: a for a in queue}


def make_ticket(**overrides):
    fields = dict(
        ticket_id="S-1", opened=date(2026, 10, 1), customer="Synthetic Customer",
        country="US", delivered=date(2026, 9, 28), firmware="0.0.0",
        issue="General question.", status="open", last_reply_from="us",
        last_reply_date=date(2026, 10, 1), notes="",
    )
    fields.update(overrides)
    return Ticket(**fields)


def ids(assessments):
    return [a.ticket.ticket_id for a in assessments]


# ---------------------------------------------------------------------------
# Authoritative wording and scenario date (AT-05)
# ---------------------------------------------------------------------------


def test_house_rules_are_verbatim_and_ac01_is_separate():
    assert HOUSE_RULES == {
        1: "Every customer gets a reply within 1 business day.",
        2: "Refunds are available for 30 days after delivery. After that, the warranty "
           "covers repair or replacement, not a refund.",
        3: "A carrier damage claim must be filed within 14 days of delivery.",
        4: "A refund is paid only after the warehouse confirms the returned unit has arrived.",
    }
    assert MANAGERIAL_AUTHORIZATION_CONSTRAINT == (
        "You cannot change these rules or make an exception on your own. Your manager can."
    )
    assert 5 not in HOUSE_RULES


def test_fixed_scenario_date_is_the_default(tickets):
    assert SCENARIO_DATE == date(2026, 10, 5)
    for t in tickets:
        assert assess_ticket(t, all_tickets=tickets) == assess_ticket(t, SCENARIO_DATE, tickets)


def test_rules_module_does_not_read_the_system_clock():
    source = (PROJECT_ROOT / "rules.py").read_text(encoding="utf-8")
    assert "date.today" not in source
    assert "datetime.now" not in source


def test_explicit_scenario_date_input(tickets):
    t111 = next(t for t in tickets if t.ticket_id == "T-111")
    assert assess_response(t111).state == DUE_TODAY
    assert assess_response(t111, date(2026, 10, 6)).state == OVERDUE
    assert assess_response(t111, date(2026, 10, 4)).state == NOT_YET_DUE


# ---------------------------------------------------------------------------
# Response deadlines (AT-06)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("reply, deadline", [
    (date(2026, 10, 1), date(2026, 10, 2)),  # Thursday -> Friday
    (date(2026, 10, 2), date(2026, 10, 5)),  # Friday -> Monday
    (date(2026, 10, 3), date(2026, 10, 5)),  # Saturday -> Monday
    (date(2026, 10, 4), date(2026, 10, 5)),  # Sunday -> Monday
], ids=["thursday", "friday", "saturday", "sunday"])
def test_business_day_response_deadline(reply, deadline):
    assert add_business_days(reply, 1) == deadline
    ticket = make_ticket(last_reply_from="customer", last_reply_date=reply)
    assert assess_response(ticket).deadline == deadline


@pytest.mark.parametrize("reply, state", [
    (date(2026, 10, 2), DUE_TODAY),
    (date(2026, 10, 1), OVERDUE),
    (date(2026, 10, 5), NOT_YET_DUE),
])
def test_response_states(reply, state):
    ticket = make_ticket(last_reply_from="customer", last_reply_date=reply)
    assert assess_response(ticket).state == state


def test_support_last_reply_means_no_outstanding_reply():
    response = assess_response(make_ticket(last_reply_from="us", last_reply_date=date(2026, 9, 1)))
    assert response.state == NO_OUTSTANDING_REPLY
    assert response.deadline is None


def test_dataset_reply_deadlines(by_id):
    assert {tid: by_id[tid].response.deadline for tid in by_id} == EXPECTED_REPLY_DEADLINES


def test_dataset_waiting_days(by_id):
    assert {tid: by_id[tid].waiting_days for tid in by_id} == EXPECTED_WAITING_DAYS


def test_dataset_response_distribution(queue):
    counts = Counter(a.response.state for a in queue)
    assert counts[OVERDUE] == 5
    assert counts[DUE_TODAY] == 5
    assert counts[NO_OUTSTANDING_REPLY] == 2
    assert counts[NOT_YET_DUE] == 0


# ---------------------------------------------------------------------------
# Deadline windows (AT-08, ID-03, ID-04)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("days, window", [
    (-1, EXPIRED), (0, IMMINENT), (1, IMMINENT), (2, APPROACHING), (5, APPROACHING), (6, NOT_NEAR),
])
def test_deadline_classification(days, window):
    assert classify_deadline(days) == window


# ---------------------------------------------------------------------------
# Refund boundary and timing (AT-07)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scenario, day, within, days_left", [
    (date(2026, 9, 30), 29, True, 1),
    (date(2026, 10, 1), 30, True, 0),
    (date(2026, 10, 2), 31, False, -1),
])
def test_refund_boundary_day_29_30_31(scenario, day, within, days_left):
    delivered = date(2026, 9, 1)
    assert (scenario - delivered).days == day
    ticket = make_ticket(delivered=delivered, opened=date(2026, 9, 15), issue="Wants a refund.")
    refund = assess_refund(ticket, scenario)
    assert refund.standard_deadline == date(2026, 10, 1)
    assert refund.within_standard_window_on_scenario_date is within
    assert refund.days_to_boundary == days_left
    # Request evidence (opened 09-15) predates the boundary on every scenario date.
    assert refund.evidence_within_window
    assert not refund.managerial_authorization_needed


@pytest.mark.parametrize("tid", ["T-101", "T-109"])
def test_refund_after_boundary_is_uncertain_not_rejected(by_id, tid):
    assessment = by_id[tid]
    refund = assessment.refund
    assert refund.standard_deadline == date(2026, 9, 24)
    assert not refund.evidence_within_window
    assert refund.historical_eligibility == ELIGIBILITY_UNCERTAIN
    assert refund.earlier_contact_indicators
    assert refund.managerial_authorization_needed
    assert not refund.managerial_authorization_recorded
    assert refund.payment_blocked
    text = " ".join(r.description for r in assessment.reasons)
    assert "not granted or rejected automatically" in text


def test_late_refund_without_earlier_contact_still_needs_authorization_not_rejection():
    ticket = make_ticket(delivered=date(2026, 8, 1), opened=date(2026, 10, 1), issue="Would like a refund.")
    refund = assess_refund(ticket)
    assert refund.earlier_contact_indicators == ()
    assert refund.historical_eligibility == ELIGIBILITY_UNCERTAIN
    assert refund.managerial_authorization_needed
    assert not refund.managerial_authorization_recorded


def test_t108_refund_boundary_is_contextual(by_id):
    assessment = by_id["T-108"]
    refund = assessment.refund
    assert refund.standard_deadline == date(2026, 10, 10)
    assert refund.days_to_boundary == 5
    assert refund.evidence_within_window
    assert all(r.deadline != refund.standard_deadline for r in assessment.reasons)
    assert not any("expir" in r.description.lower() for r in assessment.reasons)
    assert assessment.primary_reason.deadline == date(2026, 9, 30)


def test_refund_boundary_does_not_distort_sorting():
    common = dict(opened=date(2026, 10, 1), last_reply_from="customer", last_reply_date=date(2026, 10, 1))
    plain = make_ticket(ticket_id="S-1", **common)
    # Refund boundary 10-01 is earlier than the shared reply deadline 10-02.
    refund = make_ticket(ticket_id="S-2", issue="Wants a refund.", delivered=date(2026, 9, 1), **common)
    queue = prioritize([refund, plain])
    assert ids(queue) == ["S-1", "S-2"]
    assert queue[1].primary_reason.deadline == date(2026, 10, 2)


def test_only_refund_requests_get_refund_assessment(by_id):
    assert {tid for tid, a in by_id.items() if a.refund} == {"T-101", "T-105", "T-108", "T-109"}


# ---------------------------------------------------------------------------
# Carrier claims (AT-08)
# ---------------------------------------------------------------------------

DAMAGED = dict(
    delivered=date(2026, 9, 22), opened=date(2026, 9, 23), issue="Box arrived crushed.",
    notes="Carrier claim not filed yet.", last_reply_from="us", last_reply_date=date(2026, 9, 23),
)


@pytest.mark.parametrize("scenario, day, remaining, window", [
    (date(2026, 10, 5), 13, 1, IMMINENT),
    (date(2026, 10, 6), 14, 0, IMMINENT),
    (date(2026, 10, 7), 15, -1, EXPIRED),
])
def test_carrier_claim_boundary_day_13_14_15(scenario, day, remaining, window):
    ticket = make_ticket(**DAMAGED)
    assert (scenario - ticket.delivered).days == day
    claim = assess_carrier_claim(ticket, scenario)
    assert claim.deadline == date(2026, 10, 6)
    assert claim.days_remaining == remaining
    assert claim.window == window
    assert claim.filing == CONFIRMED_NO
    assessment = assess_ticket(ticket, scenario)
    assert assessment.priority == P1
    assert assessment.primary_reason.basis == "HR-03"
    if window == EXPIRED:
        assert "expired" in assessment.primary_reason.description
        assert any("managerial authorization" in r.description for r in assessment.reasons)
    else:
        assert "imminent" in assessment.primary_reason.description


@pytest.mark.parametrize("scenario, priority", [
    (date(2026, 10, 1), P3),  # 5 days remaining: approaching
    (date(2026, 9, 30), P4),  # 6 days remaining: not near
])
def test_carrier_claim_approaching_and_not_near(scenario, priority):
    assert assess_ticket(make_ticket(**DAMAGED), scenario).priority == priority


@pytest.mark.parametrize("notes, filing", [
    ("Carrier claim not filed yet.", CONFIRMED_NO),
    ("Carrier claim was filed on Sep 25.", CONFIRMED_YES),
    ("Claim filed on Sep 25.", CONFIRMED_YES),
    ("Carrier claim must be filed.", UNKNOWN),
    ("Claim needs to be filed by Friday.", UNKNOWN),
    ("Claim was filed?", UNKNOWN),  # regression: a question is not evidence
    ("Carrier claim filed. Carrier claim not filed.", UNKNOWN),  # conflicting
    ("", UNKNOWN),
])
def test_carrier_claim_filing_evidence(notes, filing):
    claim = assess_carrier_claim(make_ticket(**{**DAMAGED, "notes": notes}))
    assert claim.filing == filing
    assert claim.unresolved is (filing != CONFIRMED_YES)


def test_filed_claim_is_not_a_priority_reason():
    ticket = make_ticket(**{**DAMAGED, "notes": "Carrier claim was filed on Sep 25."})
    assessment = assess_ticket(ticket)
    assert assessment.priority == P4
    assert not any(r.basis == "HR-03" for r in assessment.policy_risks)


def test_only_damage_cases_get_carrier_assessment(by_id):
    assert {tid for tid, a in by_id.items() if a.carrier_claim} == {"T-104"}


def test_t104_carrier_claim(by_id):
    claim = by_id["T-104"].carrier_claim
    assert claim.deadline == date(2026, 10, 6)
    assert claim.days_remaining == 1
    assert claim.window == IMMINENT
    assert claim.filing == CONFIRMED_NO


# ---------------------------------------------------------------------------
# Warehouse confirmation and managerial authorization (AT-09, AT-10)
# ---------------------------------------------------------------------------


def test_t105_tracking_is_not_warehouse_confirmation(by_id):
    assessment = by_id["T-105"]
    refund = assessment.refund
    assert refund.standard_deadline == date(2026, 10, 1)
    assert refund.request_evidence_date == date(2026, 9, 18)
    assert refund.evidence_within_window
    assert refund.return_shipped
    assert refund.carrier_tracking_shows_arrival
    assert not refund.warehouse_confirmed
    assert refund.payment_blocked
    assert not refund.managerial_authorization_needed
    assert assessment.priority == P2
    assert assessment.primary_reason.basis == "HR-04, AS-08"


@pytest.mark.parametrize("notes, confirmed", [
    ("Warehouse confirmed receipt of the returned unit.", True),
    ("Warehouse confirms the unit has arrived.", True),
    ("Warehouse confirmed the unit has not arrived.", False),
    ("Warehouse has not confirmed receipt.", False),
    ("Warehouse will confirm receipt of the unit.", False),
    ("Tracking shows the unit reached the warehouse.", False),
    # Regressions from independent review:
    ("Warehouse confirmed receipt. Warehouse later confirmed the unit has not arrived.", False),
    ("Warehouse confirmed receipt of the return label.", False),
    ("Warehouse confirmed receipt of the unit?", False),
])
def test_warehouse_confirmation_requires_positive_unit_evidence(notes, confirmed):
    ticket = make_ticket(issue="Sent the unit back for a refund.", notes=notes)
    refund = assess_refund(ticket)
    assert refund.warehouse_confirmed is confirmed
    assert refund.payment_blocked is (not confirmed)


def test_managerial_authorization_is_never_recorded_or_granted(tickets, queue):
    for assessment in queue:
        if assessment.refund:
            assert not assessment.refund.managerial_authorization_recorded
    t101 = next(t for t in tickets if t.ticket_id == "T-101")
    resolved = assess_ticket(replace(t101, status=RESOLVED_STATUS), all_tickets=tickets)
    assert resolved.refund.managerial_authorization_needed
    assert not resolved.refund.managerial_authorization_recorded


# ---------------------------------------------------------------------------
# Commitments (AS-09)
# ---------------------------------------------------------------------------


def test_t110_missed_commitment(by_id):
    assessment = by_id["T-110"]
    commitment = assessment.commitment
    assert commitment.commitment == "replacement"
    assert commitment.due == date(2026, 9, 26)
    assert commitment.days_past_due == 9
    assert commitment.fulfilment == CONFIRMED_NO
    assert commitment.missed
    assert assessment.priority == P1
    assert assessment.primary_reason.precedence == MISSED_COMMITMENT


PROMISE = "Was promised a replacement by Sep 26."


@pytest.mark.parametrize("notes, fulfilment", [
    ("Replacement unit not allocated yet.", CONFIRMED_NO),
    ("Replacement shipped on Sep 25.", CONFIRMED_YES),
    ("", UNKNOWN),
    ("Original unit delivered on Sep 1.", UNKNOWN),  # regression: unrelated delivery
    ("Replacement shipped on Sep 25. Replacement not delivered yet.", UNKNOWN),  # conflicting
    ("Replacement shipped?", UNKNOWN),
])
def test_commitment_fulfilment_evidence(notes, fulfilment):
    commitment = assess_commitment(make_ticket(issue=PROMISE, notes=notes))
    assert commitment.fulfilment == fulfilment


def test_past_commitment_with_unknown_fulfilment_is_not_treated_as_missed():
    assessment = assess_ticket(make_ticket(issue=PROMISE))
    assert not assessment.commitment.missed
    assert assessment.commitment.unverified_past_due
    assert assessment.priority == P3
    assert "Verify" in assessment.primary_reason.description
    assert any("unverified" in r.description for r in assessment.policy_risks)


def test_fulfilled_commitment_adds_no_reason():
    assessment = assess_ticket(make_ticket(issue=PROMISE, notes="Replacement shipped on Sep 25."))
    assert assessment.priority == P4
    assert not any(r.precedence == MISSED_COMMITMENT for r in assessment.reasons)


def test_upcoming_commitment_is_approaching():
    assessment = assess_ticket(make_ticket(issue="Was promised a replacement by Oct 8."))
    assert assessment.commitment.days_past_due == -3
    assert assessment.priority == P3


def test_no_promise_means_no_commitment():
    assert assess_commitment(make_ticket(issue="Would like an onboarding call this week.")) is None


# ---------------------------------------------------------------------------
# Priority reasons (AT-11, AT-12)
# ---------------------------------------------------------------------------


def test_all_reasons_displayed_for_t104(by_id):
    reasons = by_id["T-104"].reasons
    assert [r.tier for r in reasons] == [P1, P2]
    assert reasons[0].basis == "HR-03"
    assert reasons[1].basis == "HR-01, AS-03"


def test_multiple_reasons_for_t109(by_id):
    assessment = by_id["T-109"]
    assert {RESPONSE, REPEATED_CONTACT, DEPENDENCY} <= {r.precedence for r in assessment.reasons}
    assert assessment.primary_reason.precedence == RESPONSE


def test_highest_applicable_tier_selected_for_t101(by_id):
    assessment = by_id["T-101"]
    assert {r.tier for r in assessment.reasons} == {P2, P3}
    assert assessment.priority == P2
    assert assessment.primary_reason.precedence == REPEATED_CONTACT


def test_t111_is_routine_but_due_today(by_id):
    assessment = by_id["T-111"]
    assert assessment.refund is None
    assert assessment.response.state == DUE_TODAY
    assert assessment.priority == P3
    assert assessment.primary_reason.precedence == RESPONSE


# ---------------------------------------------------------------------------
# Deterministic sorting (AT-13)
# ---------------------------------------------------------------------------


def test_applicable_deadline_sorts_before_missing_deadline():
    repeat = "Third time writing in."
    no_deadline = make_ticket(ticket_id="S-1", opened=date(2026, 9, 1), issue=repeat,
                              last_reply_from="us", last_reply_date=date(2026, 10, 2))
    with_deadline = make_ticket(ticket_id="S-2", opened=date(2026, 10, 2), issue=repeat,
                                last_reply_from="customer", last_reply_date=date(2026, 10, 2))
    queue = prioritize([no_deadline, with_deadline])
    assert [(a.priority, a.primary_reason.precedence) for a in queue] == [
        (P2, REPEATED_CONTACT), (P2, REPEATED_CONTACT)]
    assert queue[1].primary_reason.deadline is None
    # The missing deadline is not treated as zero, despite the longer wait.
    assert ids(queue) == ["S-2", "S-1"]


def test_earlier_deadline_then_longer_wait():
    early = make_ticket(ticket_id="S-3", opened=date(2026, 10, 1),
                        last_reply_from="customer", last_reply_date=date(2026, 9, 30))
    long_wait = make_ticket(ticket_id="S-2", opened=date(2026, 9, 20),
                            last_reply_from="customer", last_reply_date=date(2026, 10, 1))
    short_wait = make_ticket(ticket_id="S-1", opened=date(2026, 9, 25),
                             last_reply_from="customer", last_reply_date=date(2026, 10, 1))
    assert ids(prioritize([short_wait, long_wait, early])) == ["S-3", "S-2", "S-1"]


def test_ticket_id_breaks_remaining_ties_numerically():
    common = dict(last_reply_from="customer", last_reply_date=date(2026, 10, 1))
    queue = prioritize([make_ticket(ticket_id="T-100", **common), make_ticket(ticket_id="T-99", **common)])
    assert ids(queue) == ["T-99", "T-100"]


@pytest.mark.parametrize("seed", range(10))
def test_order_is_stable_when_input_is_shuffled(tickets, seed):
    shuffled = list(tickets)
    random.Random(seed).shuffle(shuffled)
    assert ids(prioritize(shuffled)) == EXPECTED_ORDER


def test_exact_expected_queue_order(queue):
    assert ids(queue) == EXPECTED_ORDER


def test_priority_assignment_and_distribution(queue):
    assert {a.ticket.ticket_id: a.priority for a in queue} == EXPECTED_TIERS
    counts = Counter(a.priority for a in queue)
    assert (counts[P1], counts[P2], counts[P3], counts[P4]) == (2, 6, 4, 0)


# ---------------------------------------------------------------------------
# Ticket identity (AT-04, ID-07)
# ---------------------------------------------------------------------------


def test_same_customer_tickets_stay_separate(queue, by_id):
    assert len(queue) == 12
    assert len(set(ids(queue))) == 12
    assert by_id["T-101"].related_ticket_ids == ("T-109",)
    assert by_id["T-109"].related_ticket_ids == ("T-101",)
    assert by_id["T-101"].ticket.issue != by_id["T-109"].ticket.issue
    others = [a for tid, a in by_id.items() if tid not in ("T-101", "T-109")]
    assert all(a.related_ticket_ids == () for a in others)


# ---------------------------------------------------------------------------
# Workflow status independence (business-logic portion of AT-14, ID-12 to ID-14)
# ---------------------------------------------------------------------------


def test_resolving_retains_every_risk_and_reason(tickets):
    for ticket in tickets:
        before = assess_ticket(ticket, all_tickets=tickets)
        after = assess_ticket(replace(ticket, status=RESOLVED_STATUS), all_tickets=tickets)
        assert after.reasons == before.reasons
        assert after.policy_risks == before.policy_risks
        assert after.priority == before.priority
        assert (after.response, after.refund, after.carrier_claim, after.commitment) == (
            before.response, before.refund, before.carrier_claim, before.commitment)
        assert before.is_active and not after.is_active


def test_active_queue_excludes_resolved_but_keeps_its_risks(tickets):
    modified = [replace(t, status=RESOLVED_STATUS) if t.ticket_id == "T-104" else t for t in tickets]
    full = prioritize(modified)
    active = active_queue(full)
    assert "T-104" in ids(full)
    assert "T-104" not in ids(active)
    assert len(active) == 11
    resolved = next(a for a in full if a.ticket.ticket_id == "T-104")
    assert {r.basis for r in resolved.policy_risks} >= {"HR-01", "HR-03"}


@pytest.mark.parametrize("status", ["open", "waiting on us", "waiting on warehouse", RESOLVED_STATUS])
def test_status_change_is_not_a_customer_reply(tickets, status):
    t102 = next(t for t in tickets if t.ticket_id == "T-102")
    assert assess_response(replace(t102, status=status)).state == OVERDUE


def test_status_change_is_not_warehouse_confirmation(tickets):
    t105 = next(t for t in tickets if t.ticket_id == "T-105")
    refund = assess_refund(replace(t105, status=RESOLVED_STATUS))
    assert refund.payment_blocked
    assert not refund.warehouse_confirmed


@pytest.mark.parametrize("status", ["open", RESOLVED_STATUS])
def test_not_yet_due_reply_is_retained_risk_without_raising_priority(status):
    ticket = make_ticket(last_reply_from="customer", last_reply_date=date(2026, 10, 5), status=status)
    assessment = assess_ticket(ticket)
    assert assessment.response.state == NOT_YET_DUE
    assert assessment.priority == P4
    assert any(r.basis == "HR-01" for r in assessment.policy_risks)
