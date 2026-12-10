"""Recurring Issue Detection (FR-04, ID-17 to ID-22).

Groups tickets that share a firmware version AND a symptom category, and
flags a group as a *potential* recurring issue only when at least two
distinct customers are affected.

Design constraints:

* Symptoms are classified deterministically from the original customer
  issue description only. Original support notes, internal notes and
  workflow status are never used, so none of them can create or remove a
  match.
* Firmware alone never groups tickets (ID-20); a symptom category is required.
* Repeated tickets from the same customer are listed but count as one
  affected customer (ID-21). The two-customer minimum (ID-18) is fixed.
* Results are potential issues for investigation, not confirmed defects,
  root causes or proof that the firmware caused the symptom (ID-22).
* No ticket IDs, customer names, firmware versions or expected outcomes are
  hardcoded.

Classification rules (per sentence of the original issue text):

* A category matches when every one of its ``required`` patterns matches the
  sentence and none of its ``denials`` does.
* Denials exclude statements that a symptom is absent ("does not stop",
  "never drops", "light is normal"). They do not exclude statements that a
  function fails ("cannot connect"), which are evidence of a problem.

Known limitations:

* Small, conservative keyword rules applied per sentence; paraphrased
  symptoms may be missed (false negatives) and unusual phrasings may be
  misread (false positives). A symptom split across two sentences is not
  recognised.
* Customer identity is the customer name, compared case- and
  whitespace-insensitively. Two different customers with the same name would
  count as one; one customer recorded under different spellings would count
  as two. The dataset has no customer ID field.
* Firmware versions must match exactly as recorded.
* An indicator light observation is reported as the customer described it;
  its meaning is not interpreted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

import rules

MIN_DISTINCT_CUSTOMERS = 2  # ID-18; fixed, not configurable

INVESTIGATION_CAVEAT = (
    "Potential recurring issue for engineering investigation. The grouped reports share a "
    "firmware version and a symptom category; this is not a confirmed defect, an established "
    "root cause or proof that the firmware caused the symptom."
)


@dataclass(frozen=True)
class SymptomCategory:
    key: str
    label: str
    description: str
    required: tuple[re.Pattern, ...]  # all must match the sentence
    denials: tuple[re.Pattern, ...]  # any match excludes the sentence


_NEGATOR = r"(?:\b(?:not|never|without|no longer)\b|n't\b)"

# --- Cycle interruption -----------------------------------------------------
_INTERRUPTION = (
    r"\b(?:stops?|stopped|stopping|pauses?|paused|pausing|halts?|halted|"
    r"cuts? out|shuts? (?:off|down))\b"
)
_CYCLE_CONTEXT = (
    r"\b(?:cycles?|mid-cycle|halfway|partway|part-way)\b"
    r"|\bafter (?:about |around |roughly )?(?:an?|one|\d+|a few) (?:minutes?|hours?)\b"
)

# --- Connectivity -------------------------------------------------------------
_CONNECTIVITY_TERM = r"\b(?:wi-?fi|wireless|network|internet|router|bluetooth|connect\w*|pair\w*)\b"
_CONNECTIVITY_PROBLEM = (
    r"\b(?:cannot|can't|unable to|won't|will not|fails? to|failed to|failing to|"
    r"does not|doesn't|did not|didn't|not)\s+(?:connect|pair|join)\w*\b"
    r"|\b(?:keeps?|kept)\s+(?:dropping|disconnecting|losing)\b"
    r"|\b(?:drops?|dropped|disconnects?|disconnected)\b"
    r"|\blost (?:the )?(?:connection|signal)\b"
    r"|\bno (?:connection|signal|network)\b"
    r"|\b(?:connection|pairing|setup) (?:fails?|failed|failure|error)\b"
)
_CONNECTIVITY_DENIAL = _NEGATOR + r"[^.!?]*\b(?:drop\w*|disconnect\w*|problems?|issues?|trouble)\b"

# --- Indicator light ------------------------------------------------------------
_LIGHT = r"\b(?:light|led|indicator)s?\b"
_CONCERNING_SIGNAL = r"\b(?:amber|red|orange|error|warning|fault)\b"
_NORMAL_LIGHT = r"\b(?:normal|normally|as expected|expected|as usual|fine)\b"

SYMPTOM_CATEGORIES: tuple[SymptomCategory, ...] = (
    SymptomCategory(
        key="cycle_interruption",
        label="Cycle interruption",
        description="the composting cycle stopping or pausing before it completes",
        required=(re.compile(_INTERRUPTION, re.I), re.compile(_CYCLE_CONTEXT, re.I)),
        denials=(re.compile(_NEGATOR + r"[^.!?]*" + _INTERRUPTION, re.I),),
    ),
    SymptomCategory(
        key="connectivity",
        label="Wi-Fi or connectivity problem",
        description="the unit failing to connect or staying connected to Wi-Fi or a network",
        required=(re.compile(_CONNECTIVITY_TERM, re.I), re.compile(_CONNECTIVITY_PROBLEM, re.I)),
        denials=(re.compile(_CONNECTIVITY_DENIAL, re.I),),
    ),
    SymptomCategory(
        key="indicator_light",
        label="Unusual indicator light reported",
        description=(
            "an indicator light reported in an amber, red, orange, error or warning state "
            "(customer observation; its meaning is not confirmed)"
        ),
        required=(re.compile(_LIGHT, re.I), re.compile(_CONCERNING_SIGNAL, re.I)),
        denials=(re.compile(_NORMAL_LIGHT, re.I),),
    ),
)

_CATEGORIES_BY_KEY = {c.key: c for c in SYMPTOM_CATEGORIES}


@dataclass(frozen=True)
class SymptomMatch:
    ticket_id: str
    category: str  # SymptomCategory.key
    evidence: str  # the original issue sentence that matched


@dataclass(frozen=True)
class RecurringIssue:
    firmware: str
    category: str
    ticket_ids: tuple[str, ...]
    customer_count: int
    evidence: tuple[SymptomMatch, ...]
    other_tickets_on_firmware: tuple[str, ...]  # same firmware, symptom not described

    @property
    def ticket_count(self) -> int:
        return len(self.ticket_ids)

    @property
    def category_label(self) -> str:
        return _CATEGORIES_BY_KEY[self.category].label

    @property
    def explanation(self) -> str:
        category = _CATEGORIES_BY_KEY[self.category]
        return (
            f"{self.ticket_count} tickets from {self.customer_count} distinct customers on "
            f"firmware {self.firmware} describe {category.description}. They are grouped "
            "because both the firmware version and the symptom category match; firmware "
            "alone is never enough."
        )


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text or "") if s.strip()]


def _customer_key(name: str) -> str:
    return " ".join(name.split()).casefold()


def _sentence_matches(category: SymptomCategory, sentence: str) -> bool:
    return all(p.search(sentence) for p in category.required) and not any(
        p.search(sentence) for p in category.denials
    )


def classify_symptoms(ticket: rules.Ticket) -> tuple[SymptomMatch, ...]:
    """Symptom categories described in the original issue text: one match per
    category, with the first matching sentence as evidence."""
    sentences = _sentences(ticket.issue)
    matches = []
    for category in SYMPTOM_CATEGORIES:
        for sentence in sentences:
            if _sentence_matches(category, sentence):
                matches.append(SymptomMatch(ticket.ticket_id, category.key, sentence))
                break
    return tuple(matches)


def detect_recurring_issues(tickets: Iterable[rules.Ticket]) -> list[RecurringIssue]:
    """Potential recurring issues: same firmware and symptom category, reported
    by at least MIN_DISTINCT_CUSTOMERS distinct customers. Workflow status and
    notes are ignored; input order does not affect the result."""
    ordered = sorted(tickets, key=lambda t: rules.ticket_id_sort_key(t.ticket_id))
    by_firmware: dict[str, list[rules.Ticket]] = {}
    groups: dict[tuple[str, str], list[tuple[rules.Ticket, SymptomMatch]]] = {}
    for ticket in ordered:
        firmware = ticket.firmware.strip()
        if not firmware:
            continue
        by_firmware.setdefault(firmware, []).append(ticket)
        for match in classify_symptoms(ticket):
            groups.setdefault((firmware, match.category), []).append((ticket, match))

    issues = []
    for (firmware, category), members in groups.items():
        customers = {_customer_key(t.customer) for t, _ in members}
        if len(customers) < MIN_DISTINCT_CUSTOMERS:
            continue
        member_ids = tuple(t.ticket_id for t, _ in members)
        issues.append(RecurringIssue(
            firmware=firmware,
            category=category,
            ticket_ids=member_ids,
            customer_count=len(customers),
            evidence=tuple(m for _, m in members),
            other_tickets_on_firmware=tuple(
                t.ticket_id for t in by_firmware[firmware] if t.ticket_id not in member_ids
            ),
        ))
    category_order = [c.key for c in SYMPTOM_CATEGORIES]
    return sorted(
        issues,
        key=lambda i: (-i.customer_count, -i.ticket_count, i.firmware, category_order.index(i.category)),
    )
