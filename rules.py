"""Deterministic business rules and prioritization for the VCycene Monday queue.

The four house rules (HR-01 to HR-04) and the managerial authorization
constraint (AC-01) are reproduced verbatim below. Everything else in this
module applies an approved assumption (AS-xx), implementation decision (ID-xx)
or operational judgment, and each reason or risk records its basis.

Design constraints:

* Every function takes the scenario date explicitly (default SCENARIO_DATE)
  and never reads the system clock (AS-01).
* Only the original ticket fields are interpreted. Workflow status and
  appended internal notes are never evidence of customer replies, warehouse
  confirmation, managerial authorization or completed actions (ID-12).
* Evidence interpretation is conservative: only explicit, non-negated,
  non-prospective, non-question statements count as positive evidence.
  Missing, conflicting or ambiguous evidence stays "unknown" and never
  satisfies an obligation.
* Policy risks are assessed independently of workflow status (ID-14);
  active-queue filtering is a separate step (ID-13).
* No ticket IDs, customer names or expected outcomes are hardcoded.

Known limitations of evidence interpretation (deliberately simple keyword and
sentence rules, not natural language understanding):

* Negation is detected per sentence. A positive statement that also contains
  an unrelated negation ("... no damage found") is not treated as positive.
* Warehouse confirmation must mention the unit, device or composter in the
  same sentence; "Warehouse confirmed receipt." alone is not accepted.
* Commitment fulfilment evidence must share a keyword with the promised item
  (for example "replacement"); paraphrases are not recognised.
* Month/day commitment dates are assumed to fall in the scenario year.
* Unrecognised wording leaves evidence "unknown", which keeps risks visible.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable, Mapping, Sequence

# ---------------------------------------------------------------------------
# Authoritative rules (verbatim) and constants
# ---------------------------------------------------------------------------

SCENARIO_DATE = date(2026, 10, 5)  # AS-01: Monday, October 5, 2026

HOUSE_RULES = {
    1: "Every customer gets a reply within 1 business day.",
    2: (
        "Refunds are available for 30 days after delivery. After that, the "
        "warranty covers repair or replacement, not a refund."
    ),
    3: "A carrier damage claim must be filed within 14 days of delivery.",
    4: "A refund is paid only after the warehouse confirms the returned unit has arrived.",
}

MANAGERIAL_AUTHORIZATION_CONSTRAINT = (
    "You cannot change these rules or make an exception on your own. Your manager can."
)

RESPONSE_BUSINESS_DAYS = 1  # HR-01
REFUND_WINDOW_DAYS = 30  # HR-02, AS-05, AS-06
CARRIER_CLAIM_WINDOW_DAYS = 14  # HR-03, AS-05, AS-06
IMMINENT_MAX_DAYS = 1  # ID-03
APPROACHING_MAX_DAYS = 5  # ID-04 (two to five days)

RESOLVED_STATUS = "resolved"  # ID-09

# Response states (AS-04)
OVERDUE = "overdue"
DUE_TODAY = "due today"
NOT_YET_DUE = "not yet due"
NO_OUTSTANDING_REPLY = "no outstanding customer reply indicated"

# Deadline windows (ID-03, ID-04)
EXPIRED = "expired"
IMMINENT = "imminent"
APPROACHING = "approaching"
NOT_NEAR = "not near"

# Evidence states
CONFIRMED_NO = "explicitly not done"
CONFIRMED_YES = "done"
UNKNOWN = "unknown"

# Priority tiers
P1, P2, P3, P4 = 1, 2, 3, 4
TIER_LABELS = {P1: "P1 — Critical", P2: "P2 — High", P3: "P3 — Medium", P4: "P4 — Low"}

# Reason precedence within a tier (ID-05); lower sorts first
HARD_DEADLINE = 1
MISSED_COMMITMENT = 2
RESPONSE = 3
REPEATED_CONTACT = 4
DEPENDENCY = 5
ROUTINE = 6

# ---------------------------------------------------------------------------
# Ticket model and evidence helpers
# ---------------------------------------------------------------------------


def _parse_date(value: str | None) -> date | None:
    value = (value or "").strip()
    return date.fromisoformat(value) if value else None


@dataclass(frozen=True)
class Ticket:
    """One support ticket. ``notes`` holds only the original source note."""

    ticket_id: str
    opened: date
    customer: str
    country: str
    delivered: date
    firmware: str
    issue: str
    status: str
    last_reply_from: str
    last_reply_date: date | None
    notes: str = ""

    @classmethod
    def from_row(cls, row: Mapping[str, str]) -> "Ticket":
        opened = _parse_date(row["opened"])
        delivered = _parse_date(row["delivered"])
        if opened is None or delivered is None:
            raise ValueError(f"{row.get('ticket_id')}: opened and delivered dates are required")
        return cls(
            ticket_id=row["ticket_id"],
            opened=opened,
            customer=row["customer"],
            country=row["country"],
            delivered=delivered,
            firmware=row["firmware"],
            issue=row["issue"],
            status=row["status"],
            last_reply_from=row["last_reply_from"],
            last_reply_date=_parse_date(row["last_reply_date"]),
            notes=row.get("notes") or "",
        )

    @property
    def is_active(self) -> bool:
        """ID-13: resolved tickets are excluded from the default active queue."""
        return self.status.strip().lower() != RESOLVED_STATUS


_NEGATION = re.compile(r"\b(not|no|never|cannot|unable|without|yet to)\b|n't\b", re.I)
_PROSPECTIVE = re.compile(
    r"\b(must|should|need|needs|needed|will|would|shall|can|could|may|might|"
    r"has to|have to|to be|pending|awaiting|once|until|if)\b",
    re.I,
)
_STOPWORDS = frozenset({"would", "will", "that", "this", "with", "from", "your", "their", "them",
                        "have", "been", "into", "about", "some", "were"})


def _sentences(ticket: Ticket) -> list[str]:
    """Sentences from the original issue and original note."""
    text = f"{ticket.issue} {ticket.notes}"
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


def _matching_sentences(ticket: Ticket, patterns: Sequence[re.Pattern]) -> tuple[str, ...]:
    found: list[str] = []
    for sentence in _sentences(ticket):
        if any(p.search(sentence) for p in patterns) and sentence not in found:
            found.append(sentence)
    return tuple(found)


def _is_plain_affirmative(sentence: str) -> bool:
    """True when a sentence states something as done: not a question, and no
    negation or prospective/conditional wording."""
    return (
        not sentence.rstrip().endswith("?")
        and not _NEGATION.search(sentence)
        and not _PROSPECTIVE.search(sentence)
    )


def _keywords(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Za-z]+", text)
            if len(w) >= 4 and w.lower() not in _STOPWORDS}


def _mentions_any(sentence: str, keywords: set[str]) -> bool:
    return bool({w.lower() for w in re.findall(r"[A-Za-z]+", sentence)} & keywords)


# ---------------------------------------------------------------------------
# Dates and deadlines
# ---------------------------------------------------------------------------


def add_business_days(start: date, days: int) -> date:
    """Add Monday–Friday business days, with no holiday calendar (AS-02)."""
    current, remaining = start, days
    while remaining > 0:
        current += timedelta(days=1)
        if current.weekday() < 5:
            remaining -= 1
    return current


def waiting_days(ticket: Ticket, scenario_date: date = SCENARIO_DATE) -> int:
    """Calendar days from the original opened date to the scenario date (ID-06)."""
    return (scenario_date - ticket.opened).days


def classify_deadline(days_remaining: int) -> str:
    """Expired, imminent (<=1 day), approaching (2–5 days) or not near (ID-03, ID-04)."""
    if days_remaining < 0:
        return EXPIRED
    if days_remaining <= IMMINENT_MAX_DAYS:
        return IMMINENT
    if days_remaining <= APPROACHING_MAX_DAYS:
        return APPROACHING
    return NOT_NEAR


def _days(n: int) -> str:
    return f"{n} calendar day" + ("" if n == 1 else "s")


# ---------------------------------------------------------------------------
# HR-01: response obligation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ResponseAssessment:
    state: str
    deadline: date | None
    latest_customer_reply: date | None

    @property
    def outstanding(self) -> bool:
        return self.state != NO_OUTSTANDING_REPLY


def response_deadline(latest_customer_reply: date) -> date:
    """HR-01 with AS-02: one business day after the latest customer reply."""
    return add_business_days(latest_customer_reply, RESPONSE_BUSINESS_DAYS)


def assess_response(ticket: Ticket, scenario_date: date = SCENARIO_DATE) -> ResponseAssessment:
    """AS-03/AS-04. Based only on the latest recorded reply; says nothing about
    historical SLA compliance or earlier unanswered messages."""
    if ticket.last_reply_from.strip().lower() != "customer":
        return ResponseAssessment(NO_OUTSTANDING_REPLY, None, None)
    if ticket.last_reply_date is None:
        raise ValueError(f"{ticket.ticket_id}: customer reply without a reply date")
    deadline = response_deadline(ticket.last_reply_date)
    if deadline < scenario_date:
        state = OVERDUE
    elif deadline == scenario_date:
        state = DUE_TODAY
    else:
        state = NOT_YET_DUE
    return ResponseAssessment(state, deadline, ticket.last_reply_date)


# ---------------------------------------------------------------------------
# HR-03: carrier damage claims
# ---------------------------------------------------------------------------

_DAMAGE = re.compile(r"\b(crushed|cracked|dented|damaged|broken|shattered|smashed)\b", re.I)
_SHIPPING_CONTEXT = re.compile(
    r"\b(arrived|box|package|parcel|delivery|delivered|transit|shipping|carrier)\b", re.I
)
_CARRIER_CLAIM = re.compile(r"\bcarrier claim\b", re.I)
_CLAIM_FILING = re.compile(
    r"\bclaim\b[^.?!]*\b(filed|submitted)\b|\b(filed|submitted)\b[^.?!]*\bclaim\b", re.I
)
_CLAIM_FILED_COMPLETED = re.compile(
    r"\bclaim\s+(was\s+|has\s+been\s+|had\s+been\s+)?(filed|submitted)\b"
    r"|\b(filed|submitted)\s+(a|the)\s+(carrier\s+)?(damage\s+)?claim\b",
    re.I,
)


@dataclass(frozen=True)
class CarrierClaimAssessment:
    deadline: date
    days_remaining: int
    window: str
    filing: str  # CONFIRMED_NO, CONFIRMED_YES or UNKNOWN

    @property
    def unresolved(self) -> bool:
        """Only positive evidence of completed filing resolves the claim."""
        return self.filing != CONFIRMED_YES

    @property
    def filing_description(self) -> str:
        return {
            CONFIRMED_NO: "claim not filed according to original notes",
            CONFIRMED_YES: "claim filed according to original notes",
            UNKNOWN: "no evidence the claim has been filed",
        }[self.filing]


def is_carrier_damage_case(ticket: Ticket) -> bool:
    """Shipping damage described in the issue, or a carrier claim in the note."""
    issue_damage = _DAMAGE.search(ticket.issue) and _SHIPPING_CONTEXT.search(ticket.issue)
    return bool(issue_damage or _CARRIER_CLAIM.search(ticket.notes))


def claim_filing_evidence(ticket: Ticket) -> str:
    """Conservative: explicit negation -> not filed; plain completed statement
    -> filed; questions, prospective, conditional, conflicting or absent
    evidence -> unknown."""
    negative = positive = False
    for sentence in _sentences(ticket):
        if not _CLAIM_FILING.search(sentence):
            continue
        if _NEGATION.search(sentence):
            negative = True
        elif _CLAIM_FILED_COMPLETED.search(sentence) and _is_plain_affirmative(sentence):
            positive = True
    if negative and not positive:
        return CONFIRMED_NO
    if positive and not negative:
        return CONFIRMED_YES
    return UNKNOWN


def assess_carrier_claim(
    ticket: Ticket, scenario_date: date = SCENARIO_DATE
) -> CarrierClaimAssessment | None:
    """HR-03 with AS-05/AS-06: deadline = delivery + 14 calendar days."""
    if not is_carrier_damage_case(ticket):
        return None
    deadline = ticket.delivered + timedelta(days=CARRIER_CLAIM_WINDOW_DAYS)
    remaining = (deadline - scenario_date).days
    return CarrierClaimAssessment(
        deadline, remaining, classify_deadline(remaining), claim_filing_evidence(ticket)
    )


# ---------------------------------------------------------------------------
# Repeated unresolved contacts (AS-09 operational judgment)
# ---------------------------------------------------------------------------

_REPEATED_CONTACT = (
    re.compile(r"\b(second|third|fourth|fifth|2nd|3rd|4th|5th)\s+time\b", re.I),
    re.compile(r"\bfollow(ing)?[\s-]?up\b", re.I),
    re.compile(r"\b(nobody|no one|no-one)\s+(has\s+)?(answered|replied|responded)\b", re.I),
    re.compile(r"\b(earlier|previous|prior)\s+tickets?\b", re.I),
    re.compile(r"\bwriting\s+(in\s+)?again\b", re.I),
)


def repeated_contact_evidence(ticket: Ticket) -> tuple[str, ...]:
    return _matching_sentences(ticket, _REPEATED_CONTACT)


# ---------------------------------------------------------------------------
# HR-02 / HR-04 / AC-01: refunds
# ---------------------------------------------------------------------------

_REFUND = re.compile(r"\brefund", re.I)
_RETURN_SHIPPED = re.compile(
    r"\b(sent|shipped|mailed)\b[^.]*\bback\b|\breturn(ed)?\s+(shipment|parcel|package)\b", re.I
)
_TRACKING_AT_WAREHOUSE = re.compile(r"\btracking\b[^.]*\bwarehouse\b", re.I)
_WAREHOUSE = re.compile(r"\bwarehouse\b", re.I)
_WAREHOUSE_CONFIRMS_RECEIPT = re.compile(
    r"\bwarehouse\b[^.?!]*\bconfirm(ed|s)\b[^.?!]*\b(receipt|received|arrived|arrival)\b", re.I
)
_RETURNED_UNIT = re.compile(r"\b(unit|device|composter)\b", re.I)
_NOT_THE_UNIT = re.compile(r"\blabel\b", re.I)

ELIGIBILITY_SUPPORTED = "request evidence falls within the standard window"
ELIGIBILITY_UNCERTAIN = "historical eligibility uncertain"


@dataclass(frozen=True)
class RefundAssessment:
    standard_deadline: date  # delivery + 30 calendar days (AS-06)
    days_to_boundary: int  # contextual only; an existing request does not expire (ID-04)
    within_standard_window_on_scenario_date: bool
    request_evidence_date: date  # ticket opened date: evidence, not a definitive request date
    evidence_within_window: bool
    earlier_contact_indicators: tuple[str, ...]
    historical_eligibility: str
    managerial_authorization_needed: bool  # potential exception under AC-01 (AS-10)
    managerial_authorization_recorded: bool  # never inferred from the data (AS-10, ID-12)
    return_shipped: bool
    carrier_tracking_shows_arrival: bool  # not warehouse confirmation (AS-08)
    warehouse_confirmed: bool
    payment_blocked: bool  # HR-04: no payment without warehouse confirmation

    @property
    def awaiting_warehouse_confirmation(self) -> bool:
        return self.return_shipped and not self.warehouse_confirmed


def is_refund_request(ticket: Ticket) -> bool:
    return bool(_REFUND.search(ticket.issue))


def warehouse_confirmed_receipt(ticket: Ticket) -> bool:
    """Positive evidence only: a plain statement that the warehouse confirmed
    receipt or arrival of the returned unit, and no negated warehouse
    statement anywhere (conflicting evidence keeps payment blocked).
    Carrier tracking alone never counts (AS-08)."""
    positive = negative = False
    for sentence in _sentences(ticket):
        if not _WAREHOUSE.search(sentence):
            continue
        if _NEGATION.search(sentence):
            negative = True
        elif (
            _WAREHOUSE_CONFIRMS_RECEIPT.search(sentence)
            and _RETURNED_UNIT.search(sentence)
            and not _NOT_THE_UNIT.search(sentence)
            and _is_plain_affirmative(sentence)
        ):
            positive = True
    return positive and not negative


def assess_refund(ticket: Ticket, scenario_date: date = SCENARIO_DATE) -> RefundAssessment | None:
    """AS-07/AS-08. Distinguishes the standard window, timing evidence,
    eligibility certainty, authorization and warehouse confirmation.
    Never rejects or approves a refund automatically."""
    if not is_refund_request(ticket):
        return None
    deadline = ticket.delivered + timedelta(days=REFUND_WINDOW_DAYS)
    evidence_in_window = ticket.opened <= deadline
    text = f"{ticket.issue} {ticket.notes}"
    confirmed = warehouse_confirmed_receipt(ticket)
    return RefundAssessment(
        standard_deadline=deadline,
        days_to_boundary=(deadline - scenario_date).days,
        within_standard_window_on_scenario_date=scenario_date <= deadline,
        request_evidence_date=ticket.opened,
        evidence_within_window=evidence_in_window,
        earlier_contact_indicators=repeated_contact_evidence(ticket),
        historical_eligibility=ELIGIBILITY_SUPPORTED if evidence_in_window else ELIGIBILITY_UNCERTAIN,
        managerial_authorization_needed=not evidence_in_window,
        managerial_authorization_recorded=False,
        return_shipped=bool(_RETURN_SHIPPED.search(text)),
        carrier_tracking_shows_arrival=bool(_TRACKING_AT_WAREHOUSE.search(text)),
        warehouse_confirmed=confirmed,
        payment_blocked=not confirmed,
    )


# ---------------------------------------------------------------------------
# Customer commitments and dependencies (AS-09 operational judgments)
# ---------------------------------------------------------------------------

_MONTHS = {
    m: i
    for i, m in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"),
        start=1,
    )
}
_PROMISE = re.compile(
    r"\bpromised\b(?:\s+(?:a|an|the))?\s+(?P<what>[^.]*?)\s+by\s+"
    r"(?P<when>\d{4}-\d{2}-\d{2}|[A-Za-z]{3,9}\.?\s+\d{1,2})\b",
    re.I,
)
_NOT_FULFILLED = (
    re.compile(r"\bstill\s+no\b", re.I),
    re.compile(r"\bnot\s+(yet\s+)?(allocated|shipped|sent|delivered|dispatched|arrived)\b", re.I),
    re.compile(r"\bnot\s+\w+\s+yet\b", re.I),
)
_FULFILLED = re.compile(r"\b(shipped|delivered|dispatched|sent|fulfilled|received|arrived)\b", re.I)
_DEPENDENCIES = (
    re.compile(r"\breturn\s+label\b", re.I),
    re.compile(r"\bnot\s+(yet\s+)?allocated\b", re.I),
)


@dataclass(frozen=True)
class CommitmentAssessment:
    commitment: str
    due: date
    days_past_due: int  # negative while still upcoming
    fulfilment: str  # CONFIRMED_NO, CONFIRMED_YES or UNKNOWN
    evidence: tuple[str, ...]

    @property
    def missed(self) -> bool:
        """Missed only with explicit evidence of nonfulfilment after the date."""
        return self.days_past_due > 0 and self.fulfilment == CONFIRMED_NO

    @property
    def unverified_past_due(self) -> bool:
        return self.days_past_due > 0 and self.fulfilment == UNKNOWN


def _parse_commitment_date(text: str, scenario_date: date) -> date | None:
    text = text.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return date.fromisoformat(text)
    month_name, day = text.replace(".", "").split()
    month = _MONTHS.get(month_name[:3].lower())
    # Assumption: a month/day commitment refers to the scenario year.
    return date(scenario_date.year, month, int(day)) if month else None


def assess_commitment(
    ticket: Ticket, scenario_date: date = SCENARIO_DATE
) -> CommitmentAssessment | None:
    """An explicitly promised, dated commitment in the original issue or note.

    Fulfilment evidence must mention the promised item (shared keyword) and
    is never taken from the promise sentence itself:
    explicitly not done, done (plain affirmative statement) or unknown
    (absent, unrelated or conflicting evidence)."""
    match = None
    promise_sentence = None
    for sentence in _sentences(ticket):
        match = _PROMISE.search(sentence)
        if match:
            promise_sentence = sentence
            break
    if not match:
        return None
    due = _parse_commitment_date(match.group("when"), scenario_date)
    if due is None:
        return None
    item_keywords = _keywords(match.group("what"))
    related = [
        s for s in _sentences(ticket)
        if s != promise_sentence and _mentions_any(s, item_keywords)
    ]
    negative = tuple(s for s in related if any(p.search(s) for p in _NOT_FULFILLED))
    positive = tuple(s for s in related if _FULFILLED.search(s) and _is_plain_affirmative(s))
    if negative and not positive:
        fulfilment, evidence = CONFIRMED_NO, negative
    elif positive and not negative:
        fulfilment, evidence = CONFIRMED_YES, positive
    else:
        fulfilment, evidence = UNKNOWN, negative + positive
    return CommitmentAssessment(
        commitment=match.group("what").strip(),
        due=due,
        days_past_due=(scenario_date - due).days,
        fulfilment=fulfilment,
        evidence=evidence,
    )


def pending_dependencies(ticket: Ticket) -> tuple[str, ...]:
    """Routine pending actions described in the original issue or note."""
    return _matching_sentences(ticket, _DEPENDENCIES)


# ---------------------------------------------------------------------------
# Related contacts (ID-07)
# ---------------------------------------------------------------------------


def _customer_key(name: str) -> str:
    return " ".join(name.split()).casefold()


def related_ticket_ids(ticket: Ticket, tickets: Iterable[Ticket]) -> tuple[str, ...]:
    """Other tickets from the same customer. Tickets stay separate records."""
    key = _customer_key(ticket.customer)
    related = (
        t.ticket_id
        for t in tickets
        if t.ticket_id != ticket.ticket_id and _customer_key(t.customer) == key
    )
    return tuple(sorted(related, key=ticket_id_sort_key))


# ---------------------------------------------------------------------------
# Priority reasons, policy risks and assessment
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PriorityReason:
    tier: int
    precedence: int
    description: str
    basis: str  # HR-xx / AC-01 (authoritative) or AS-xx (assumption / operational judgment)
    deadline: date | None = None


@dataclass(frozen=True)
class PolicyRisk:
    basis: str
    description: str


@dataclass(frozen=True)
class TicketAssessment:
    ticket: Ticket
    response: ResponseAssessment
    carrier_claim: CarrierClaimAssessment | None
    refund: RefundAssessment | None
    commitment: CommitmentAssessment | None
    repeated_contact_evidence: tuple[str, ...]
    dependencies: tuple[str, ...]
    related_ticket_ids: tuple[str, ...]
    waiting_days: int
    reasons: tuple[PriorityReason, ...]
    policy_risks: tuple[PolicyRisk, ...]

    @property
    def priority(self) -> int:
        return self.reasons[0].tier  # ID-01: reasons are sorted, highest tier first

    @property
    def priority_label(self) -> str:
        return TIER_LABELS[self.priority]

    @property
    def primary_reason(self) -> PriorityReason:
        return self.reasons[0]

    @property
    def is_active(self) -> bool:
        return self.ticket.is_active


def _reason_sort_key(reason: PriorityReason) -> tuple:
    # Missing deadlines sort after applicable ones; never treated as zero (ID-06).
    return (reason.tier, reason.precedence, reason.deadline is None, reason.deadline or date.max)


def _carrier_reasons(claim: CarrierClaimAssessment | None) -> list[PriorityReason]:
    if not claim or not claim.unresolved:
        return []
    detail = claim.filing_description
    if claim.window == EXPIRED:
        return [
            PriorityReason(
                P1, HARD_DEADLINE,
                f"Carrier claim deadline expired on {claim.deadline} "
                f"({_days(-claim.days_remaining)} ago); {detail}.",
                "HR-03", claim.deadline),
            PriorityReason(
                P3, DEPENDENCY,
                "Filing after the carrier claim deadline would be an exception; requires "
                "managerial authorization, not granted automatically.",
                "AC-01, AS-10"),
        ]
    if claim.window == IMMINENT:
        return [PriorityReason(
            P1, HARD_DEADLINE,
            f"Carrier claim deadline {claim.deadline} is imminent "
            f"({_days(claim.days_remaining)} remaining); {detail}.",
            "HR-03", claim.deadline)]
    if claim.window == APPROACHING:
        return [PriorityReason(
            P3, HARD_DEADLINE,
            f"Carrier claim deadline {claim.deadline} is approaching "
            f"({_days(claim.days_remaining)} remaining); {detail}.",
            "HR-03", claim.deadline)]
    return []


def _commitment_reasons(commitment: CommitmentAssessment | None) -> list[PriorityReason]:
    if not commitment or commitment.fulfilment == CONFIRMED_YES:
        return []
    basis = "AS-09 operational judgment"
    if commitment.missed:
        return [PriorityReason(
            P1, MISSED_COMMITMENT,
            f"Promised {commitment.commitment} by {commitment.due}; "
            f"{_days(commitment.days_past_due)} past the commitment and still unfulfilled: "
            + " ".join(commitment.evidence),
            basis, commitment.due)]
    if commitment.unverified_past_due:
        return [PriorityReason(
            P3, MISSED_COMMITMENT,
            f"Promised {commitment.commitment} by {commitment.due}; date has passed but "
            "fulfilment is not recorded. Verify before treating it as missed.",
            basis, commitment.due)]
    if 0 <= -commitment.days_past_due <= APPROACHING_MAX_DAYS:
        return [PriorityReason(
            P3, MISSED_COMMITMENT,
            f"Promised {commitment.commitment} by {commitment.due} "
            f"({_days(-commitment.days_past_due)} remaining).",
            basis, commitment.due)]
    return []


def _response_reasons(response: ResponseAssessment) -> list[PriorityReason]:
    if response.state == OVERDUE:
        return [PriorityReason(
            P2, RESPONSE,
            f"Customer reply overdue since {response.deadline} "
            f"(latest customer reply {response.latest_customer_reply}).",
            "HR-01, AS-03", response.deadline)]
    if response.state == DUE_TODAY:
        return [PriorityReason(
            P3, RESPONSE,
            f"Customer reply due today, {response.deadline} "
            f"(latest customer reply {response.latest_customer_reply}).",
            "HR-01, AS-03", response.deadline)]
    return []


def _refund_reasons(refund: RefundAssessment | None) -> list[PriorityReason]:
    if not refund:
        return []
    reasons = []
    if refund.awaiting_warehouse_confirmation:
        tracking = (
            " Carrier tracking shows arrival, which is not warehouse confirmation."
            if refund.carrier_tracking_shows_arrival else ""
        )
        reasons.append(PriorityReason(
            P2, DEPENDENCY,
            "Refund on hold: returned unit awaiting warehouse confirmation; payment blocked "
            f"under House Rule 4.{tracking}",
            "HR-04, AS-08"))
    if refund.managerial_authorization_needed:
        reasons.append(PriorityReason(
            P3, DEPENDENCY,
            f"Refund request evidence ({refund.request_evidence_date}) is after the standard "
            f"refund boundary ({refund.standard_deadline}); historical eligibility uncertain. "
            "A refund would be a potential exception needing managerial authorization; not "
            "granted or rejected automatically.",
            "HR-02, AC-01, AS-07, AS-10"))
    return reasons


def _build_reasons(
    response: ResponseAssessment,
    claim: CarrierClaimAssessment | None,
    refund: RefundAssessment | None,
    commitment: CommitmentAssessment | None,
    repeated: tuple[str, ...],
    dependencies: tuple[str, ...],
) -> list[PriorityReason]:
    reasons = (
        _carrier_reasons(claim)
        + _commitment_reasons(commitment)
        + _response_reasons(response)
        + _refund_reasons(refund)
    )
    if repeated:
        reasons.append(PriorityReason(
            P2, REPEATED_CONTACT,
            "Repeated unresolved customer contact: " + " ".join(repeated),
            "AS-09 operational judgment", response.deadline))
    for item in dependencies:
        reasons.append(PriorityReason(
            P3, DEPENDENCY, f"Pending dependency: {item}", "AS-09 operational judgment"))
    if not reasons:
        detail = (
            f"reply not yet due (by {response.deadline})"
            if response.state == NOT_YET_DUE else "no outstanding customer reply indicated"
        )
        reasons.append(PriorityReason(
            P4, ROUTINE, f"Routine request; {detail}; no immediate deadline or material risk.",
            "AS-09 operational judgment", response.deadline))
    return sorted(reasons, key=_reason_sort_key)


def _build_policy_risks(
    response: ResponseAssessment,
    claim: CarrierClaimAssessment | None,
    refund: RefundAssessment | None,
    commitment: CommitmentAssessment | None,
) -> list[PolicyRisk]:
    """Outstanding obligations, independent of workflow status (ID-14).
    Listing a risk here never changes priority."""
    risks: list[PolicyRisk] = []
    if response.outstanding:
        risks.append(PolicyRisk(
            "HR-01", f"Customer reply outstanding: {response.state} (deadline {response.deadline})."))
    if claim and claim.unresolved:
        risks.append(PolicyRisk(
            "HR-03", f"Carrier claim unresolved ({claim.filing_description}); "
                     f"deadline {claim.deadline} ({claim.window})."))
        if claim.window == EXPIRED:
            risks.append(PolicyRisk("AC-01", "Late carrier claim would require managerial authorization."))
    if refund:
        if refund.payment_blocked:
            risks.append(PolicyRisk(
                "HR-04", "Refund payment blocked until the warehouse confirms the returned unit has arrived."))
        if refund.managerial_authorization_needed:
            risks.append(PolicyRisk(
                "AC-01", "Refund eligibility uncertain; any exception requires managerial authorization."))
    if commitment and commitment.missed:
        risks.append(PolicyRisk(
            "AS-09", f"Promised {commitment.commitment} by {commitment.due} not fulfilled."))
    elif commitment and commitment.unverified_past_due:
        risks.append(PolicyRisk(
            "AS-09", f"Promised {commitment.commitment} by {commitment.due}; fulfilment unverified."))
    return risks


def assess_ticket(
    ticket: Ticket,
    scenario_date: date = SCENARIO_DATE,
    all_tickets: Iterable[Ticket] = (),
) -> TicketAssessment:
    """Full deterministic assessment of one ticket. Workflow status is not an input."""
    response = assess_response(ticket, scenario_date)
    claim = assess_carrier_claim(ticket, scenario_date)
    refund = assess_refund(ticket, scenario_date)
    commitment = assess_commitment(ticket, scenario_date)
    repeated = repeated_contact_evidence(ticket)
    dependencies = pending_dependencies(ticket)
    return TicketAssessment(
        ticket=ticket,
        response=response,
        carrier_claim=claim,
        refund=refund,
        commitment=commitment,
        repeated_contact_evidence=repeated,
        dependencies=dependencies,
        related_ticket_ids=related_ticket_ids(ticket, all_tickets),
        waiting_days=waiting_days(ticket, scenario_date),
        reasons=tuple(_build_reasons(response, claim, refund, commitment, repeated, dependencies)),
        policy_risks=tuple(_build_policy_risks(response, claim, refund, commitment)),
    )


# ---------------------------------------------------------------------------
# Deterministic queue ordering (ID-01, ID-05, ID-06)
# ---------------------------------------------------------------------------


def ticket_id_sort_key(ticket_id: str) -> tuple:
    """Ascending ticket ID, comparing the numeric suffix numerically."""
    match = re.fullmatch(r"(.*?)(\d+)", ticket_id)
    return (match.group(1), int(match.group(2)), ticket_id) if match else (ticket_id, -1, ticket_id)


def queue_sort_key(assessment: TicketAssessment) -> tuple:
    """Tier, reason precedence, deadline proximity (missing last), waiting
    duration (longest first), then ascending ticket ID."""
    primary = assessment.primary_reason
    return (
        assessment.priority,
        primary.precedence,
        primary.deadline is None,
        primary.deadline or date.max,
        -assessment.waiting_days,
        ticket_id_sort_key(assessment.ticket.ticket_id),
    )


def prioritize(
    tickets: Iterable[Ticket], scenario_date: date = SCENARIO_DATE
) -> list[TicketAssessment]:
    """Assess and order every ticket, resolved ones included."""
    tickets = list(tickets)
    assessments = [assess_ticket(t, scenario_date, tickets) for t in tickets]
    return sorted(assessments, key=queue_sort_key)


def active_queue(assessments: Iterable[TicketAssessment]) -> list[TicketAssessment]:
    """ID-13: exclude resolved tickets from the default view; risks are untouched."""
    return [a for a in assessments if a.is_active]
