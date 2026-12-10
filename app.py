"""Streamlit interface for the VCycene Monday queue (fictional assessment scenario).

All prioritization comes from rules.py; all persistence from database.py.
This module only presents results and collects status changes and notes.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime

import streamlit as st

import database
import patterns
import rules

VIEW_ACTIVE = "Active tickets"
VIEW_RESOLVED = "Resolved tickets"
VIEW_ALL = "All tickets"

_d = rules.SCENARIO_DATE
SCENARIO_LABEL = f"{_d:%A}, {_d:%B} {_d.day}, {_d.year}"


# ---------------------------------------------------------------------------
# Presentation helpers
# ---------------------------------------------------------------------------


def describe_basis(basis: str) -> str:
    """Separate authoritative rules from assumptions and operational judgments."""
    codes = re.findall(r"HR-0[1-4]|AC-01|AS-\d{2}", basis)
    authoritative = [
        f"House Rule {int(c[3:])}" if c.startswith("HR-") else "Managerial authorization constraint (AC-01)"
        for c in codes if not c.startswith("AS-")
    ]
    assumptions = [c for c in codes if c.startswith("AS-")]
    parts = []
    if authoritative:
        parts.append("Authoritative: " + ", ".join(authoritative))
    if assumptions:
        judgment = "operational judgment" in basis or assumptions == ["AS-09"]
        label = "Operational judgment" if judgment else "Approved assumption"
        parts.append(f"{label}: {', '.join(assumptions)} (not a house rule)")
    return " · ".join(parts)


def reply_text(response: rules.ResponseAssessment) -> str:
    if response.state == rules.OVERDUE:
        return f"Overdue since {response.deadline}"
    if response.state == rules.DUE_TODAY:
        return f"Due today ({response.deadline})"
    if response.state == rules.NOT_YET_DUE:
        return f"Due {response.deadline}"
    return "No outstanding customer reply indicated"


def format_timestamp(value: str | None) -> str:
    if not value:
        return ""
    return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M UTC")


def queue_row(assessment: rules.TicketAssessment, rank: int) -> dict:
    t = assessment.ticket
    return {
        "Rank": rank,
        "Ticket": t.ticket_id,
        "Customer": t.customer,
        "Priority": assessment.priority_label,
        "Status": t.status,
        "Primary reason": assessment.primary_reason.description,
        "Customer reply": reply_text(assessment.response),
        "Waiting (days)": assessment.waiting_days,
    }


def ticket_label(ticket: rules.Ticket) -> str:
    """Selector label from immutable facts only. Streamlit round-trips a
    selectbox value as its label text, so a label that changes (for example
    with status) leaves the browser holding a stale value."""
    return f"{ticket.ticket_id} · {ticket.customer}"


def recover_ticket_id(value: object, known_ids) -> str | None:
    """A known ticket ID from a selection value, including a stale label of
    the form 'T-104 · ...'. None if it cannot be recovered."""
    if value in known_ids:
        return value  # type: ignore[return-value]
    if isinstance(value, str):
        candidate = value.split(" · ", 1)[0].strip()
        if candidate in known_ids:
            return candidate
    return None


def show_flash() -> None:
    flash = st.session_state.pop("flash", None)
    if flash:
        st.success(flash)


# ---------------------------------------------------------------------------
# Detail sections
# ---------------------------------------------------------------------------


def render_reasons(a: rules.TicketAssessment) -> None:
    st.markdown(f"**Priority: {a.priority_label}**")
    for i, reason in enumerate(a.reasons):
        label = "Primary reason" if i == 0 else "Additional reason"
        st.markdown(f"**{label}** ({rules.TIER_LABELS[reason.tier]}): {reason.description}")
        st.caption(describe_basis(reason.basis))


def render_assessments(a: rules.TicketAssessment) -> None:
    r = a.response
    lines = [f"- **Customer reply (House Rule 1):** {reply_text(r)}"]
    if r.latest_customer_reply:
        lines.append(
            f"  - Latest recorded customer reply: {r.latest_customer_reply}. Based on that reply "
            "only; earlier message history is not available."
        )
    lines.append(f"- **Waiting:** {a.waiting_days} calendar days since the ticket was opened")
    st.markdown("\n".join(lines))

    if a.refund:
        f = a.refund
        st.markdown("**Refund assessment**")
        lines = [
            f"- Standard refund window ends {f.standard_deadline} (delivery + 30 calendar days, "
            "House Rule 2). This boundary is context only; an existing request does not "
            "automatically expire on it.",
            f"- Earliest available request evidence: {f.request_evidence_date} (ticket opened "
            "date, which is not necessarily the actual request date).",
        ]
        if f.evidence_within_window:
            lines.append(
                "- The request evidence falls within the standard window. No exception is "
                "currently indicated by the available evidence."
            )
        else:
            lines.append(
                "- **Historical eligibility is uncertain.** The available evidence is dated after "
                "the standard window, but earlier requests may exist. This tool does not approve "
                "or reject the refund. Any exception needs manager authorization (AC-01); none "
                "is recorded."
            )
            if f.earlier_contact_indicators:
                lines.append("- Earlier-contact indicators: " + " ".join(f.earlier_contact_indicators))
        if f.warehouse_confirmed:
            lines.append("- Warehouse confirmation of the returned unit is stated in the original record.")
        else:
            tracking = (
                " Carrier tracking shows arrival, but that is not warehouse confirmation."
                if f.carrier_tracking_shows_arrival else ""
            )
            lines.append(f"- No warehouse confirmation of a returned unit is recorded.{tracking}")
        if f.payment_blocked:
            lines.append(
                "- **Payment is blocked** under House Rule 4 until the warehouse confirms the "
                "returned unit has arrived."
            )
        st.markdown("\n".join(lines))

    if a.carrier_claim:
        c = a.carrier_claim
        timing = (
            f"expired {-c.days_remaining} calendar day(s) ago" if c.days_remaining < 0
            else f"{c.days_remaining} calendar day(s) remaining"
        )
        st.markdown("**Carrier damage claim (House Rule 3)**")
        st.markdown(
            f"- Claim deadline {c.deadline} (delivery + 14 calendar days): {timing} ({c.window}).\n"
            f"- Filing status: {c.filing_description}."
        )

    if a.commitment:
        m = a.commitment
        timing = (
            f"{m.days_past_due} calendar day(s) past" if m.days_past_due > 0
            else f"{-m.days_past_due} calendar day(s) remaining"
        )
        st.markdown("**Customer commitment (operational judgment, AS-09)**")
        lines = [
            f"- Promised {m.commitment} by {m.due}: {timing}.",
            f"- Fulfilment per original record: {m.fulfilment}.",
        ]
        if m.evidence:
            lines.append("- Evidence: " + " ".join(m.evidence))
        st.markdown("\n".join(lines))


def render_risks(a: rules.TicketAssessment) -> None:
    st.markdown("#### Outstanding policy risks")
    if not a.policy_risks:
        st.success("No outstanding policy risks indicated by the original record.")
        return
    if not a.is_active:
        st.warning(
            "This ticket is marked resolved, but the original record still shows the obligations "
            "below. Resolving a ticket does not mean any of them were completed."
        )
    st.markdown("\n".join(f"- {risk.description} _({describe_basis(risk.basis)})_" for risk in a.policy_risks))


def render_status_form(a: rules.TicketAssessment, db_path) -> None:
    t = a.ticket
    st.markdown("#### Workflow status")
    if a.policy_risks and t.status != rules.RESOLVED_STATUS:
        st.warning(
            f"This ticket has {len(a.policy_risks)} outstanding policy risk(s). Resolving it does "
            "not complete them; they stay visible. Confirm below if you resolve it."
        )
    with st.form(f"status_form_{t.ticket_id}"):
        new_status = st.selectbox(
            "Workflow status", database.STATUSES,
            index=database.STATUSES.index(t.status), key=f"new_status_{t.ticket_id}",
        )
        acknowledged = True
        if a.policy_risks and t.status != rules.RESOLVED_STATUS:
            acknowledged = st.checkbox(
                "If resolving: I understand the outstanding obligations above remain open.",
                key=f"ack_{t.ticket_id}",
            )
        submitted = st.form_submit_button(f"Save status for {t.ticket_id}", key=f"save_status_{t.ticket_id}")
    if not submitted:
        return
    if new_status == t.status:
        st.info("Status unchanged; nothing saved.")
    elif new_status == rules.RESOLVED_STATUS and not acknowledged:
        st.error("Not saved. Confirm that the outstanding obligations remain open before resolving.")
    else:
        try:
            database.update_status(db_path, t.ticket_id, new_status)
        except (ValueError, sqlite3.Error) as exc:
            st.error(f"Status not saved: {exc}")
        else:
            st.session_state["flash"] = f"{t.ticket_id}: status saved as '{new_status}'."
            st.rerun()


def render_notes(a: rules.TicketAssessment, db_path) -> None:
    tid = a.ticket.ticket_id
    st.markdown("#### Internal notes")
    st.caption(
        "Team-only notes. They are not customer replies, and they are not evidence that any "
        "action happened (claim filed, warehouse confirmation, refund, replacement or manager "
        "authorization). The original source note above is kept separately."
    )
    notes = database.list_notes(db_path, tid)
    if not notes:
        st.caption("No internal notes yet.")
    for number, note in enumerate(notes, start=1):
        with st.container(border=True):
            st.caption(
                f"Note {number} · recorded {format_timestamp(note.created_at)} "
                "(actual entry time, not the scenario date)"
            )
            st.text(note.body)
    with st.form(f"note_form_{tid}", clear_on_submit=True):
        body = st.text_area("Add an internal note", key=f"note_{tid}")
        added = st.form_submit_button(f"Add note to {tid}", key=f"add_note_{tid}")
    if not added:
        return
    try:
        database.add_note(db_path, tid, body)
    except database.InvalidNoteError:
        st.error("Note not saved: it is blank.")
    except (ValueError, sqlite3.Error) as exc:
        st.error(f"Note not saved: {exc}")
    else:
        st.session_state["flash"] = f"{tid}: internal note saved."
        st.rerun()


def render_recurring_issues(issues: list[patterns.RecurringIssue]) -> None:
    st.subheader("Potential recurring issues")
    st.caption(patterns.INVESTIGATION_CAVEAT)
    if not issues:
        st.info(
            "No potential recurring issues: no symptom category is reported by at least "
            f"{patterns.MIN_DISTINCT_CUSTOMERS} distinct customers on the same firmware version."
        )
    for issue in issues:
        with st.container(border=True):
            st.markdown(f"**{issue.category_label}** · firmware **{issue.firmware}**")
            lines = [
                f"- **Matching tickets:** {issue.ticket_count} ({', '.join(issue.ticket_ids)})",
                f"- **Distinct affected customers:** {issue.customer_count}",
                f"- **Why grouped:** {issue.explanation}",
                "- **Evidence from the original issue text:**",
            ]
            lines += [f"  - {m.ticket_id}: “{m.evidence}”" for m in issue.evidence]
            if issue.other_tickets_on_firmware:
                lines.append(
                    f"- **Other tickets on firmware {issue.firmware}, not included** (this symptom "
                    f"is not described in their original issue text): "
                    f"{', '.join(issue.other_tickets_on_firmware)}"
                )
            st.markdown("\n".join(lines))
    with st.expander("How recurring issue detection works"):
        st.markdown(
            "- Tickets are grouped only when they share a **firmware version** and a **symptom "
            "category**. Firmware alone never groups tickets.\n"
            f"- A group is shown only when at least **{patterns.MIN_DISTINCT_CUSTOMERS} distinct "
            "customers** are affected. Several tickets from one customer count as one customer.\n"
            "- Symptoms are read from the **original customer issue text** only, using simple "
            "keyword rules per sentence. Statements that a symptom is absent (for example "
            "\"does not stop\") are ignored. Workflow status, source notes and internal notes "
            "never create or remove a match.\n"
            "- Customers are identified by name; the data has no customer ID.\n"
            "- Keyword rules can miss reworded symptoms or misread unusual wording. Treat each "
            "group as a lead for engineering investigation, not a finding."
        )


def render_details(
    a: rules.TicketAssessment, db_path, issues: list[patterns.RecurringIssue]
) -> None:
    t = a.ticket
    record = database.get_ticket_record(db_path, t.ticket_id)
    st.markdown(f"### {t.ticket_id} · {t.customer}")
    st.caption(
        f"Country {t.country} · Opened {t.opened} · Delivered {t.delivered} · "
        f"Firmware {t.firmware} · Waiting {a.waiting_days} days"
    )
    if a.related_ticket_ids:
        st.info(
            "Related contact from the same customer, kept as a separate ticket: "
            + ", ".join(a.related_ticket_ids)
        )
    for issue in issues:
        if t.ticket_id in issue.ticket_ids:
            st.info(
                f"Part of a potential recurring issue: {issue.category_label} on firmware "
                f"{issue.firmware} ({issue.ticket_count} tickets, {issue.customer_count} distinct "
                "customers). Not a confirmed defect."
            )
    left, right = st.columns(2)
    with left:
        st.markdown("**Original issue**")
        st.markdown(f"> {t.issue}")
        st.markdown("**Original source note**")
        if t.notes:
            st.markdown(f"> {t.notes}")
        else:
            st.caption("No source note.")
        st.markdown(f"**Current workflow status:** {t.status}")
        changed = (
            f"last changed {format_timestamp(record.status_updated_at)}"
            if record.status_updated_at else "unchanged"
        )
        st.caption(f"Original status: {record.source['status']} ({changed})")
    with right:
        render_reasons(a)
    render_assessments(a)
    render_risks(a)
    render_status_form(a, db_path)
    render_notes(a, db_path)


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------

APP_TITLE = "VCycene Support Operations"
APP_DESCRIPTION = (
    "Prioritize customer tickets, monitor service deadlines, manage case workflows, and "
    "identify recurring product issues in one workspace."
)

st.set_page_config(page_title=APP_TITLE, layout="wide")
st.title(APP_TITLE)
st.markdown(APP_DESCRIPTION)
st.info(
    f"Assessment date: **{SCENARIO_LABEL}**. All deadlines are calculated from this fixed "
    "scenario date. This is an assessment tool; all customers, tickets and rules are fictional "
    "and are not real VCycene data or policies."
)

try:
    db_path = database.resolve_db_path()
    database.initialize_database(db_path)
    tickets = database.load_tickets(db_path)
except (OSError, ValueError, sqlite3.Error) as exc:
    st.error(f"Could not open the ticket database: {exc}")
    st.stop()

assessments = rules.prioritize(tickets)
rank = {a.ticket.ticket_id: i for i, a in enumerate(assessments, start=1)}
by_id = {a.ticket.ticket_id: a for a in assessments}
active = rules.active_queue(assessments)

with st.expander("House rules and how to read this queue"):
    st.markdown(
        "**Authoritative house rules** (verbatim)\n\n"
        + "\n".join(f"{n}. {text}" for n, text in rules.HOUSE_RULES.items())
    )
    st.markdown(
        "**Managerial authorization constraint (AC-01).** Applies to all four rules; it is not "
        f"House Rule 5.\n\n> {rules.MANAGERIAL_AUTHORIZATION_CONSTRAINT}"
    )
    st.markdown(
        "Everything else (business-day handling, deadline windows, priority tiers and how ticket "
        "text is read) is an approved assumption or an operational judgment. Each reason is "
        "labelled with its basis. Priority runs from P1 (Critical) to P4 (Low)."
    )

st.subheader("Queue overview")
st.caption("Active queue (resolved tickets excluded)")
cols = st.columns(5)
cols[0].metric("Active tickets", len(active))
for col, tier in zip(cols[1:], (rules.P1, rules.P2, rules.P3, rules.P4)):
    col.metric(f"Active {rules.TIER_LABELS[tier]}", sum(a.priority == tier for a in active))
st.caption("Outstanding obligations across all records (resolved tickets included; resolving does not clear them)")
cols = st.columns(4)
cols[0].metric("Customer replies overdue", sum(a.response.state == rules.OVERDUE for a in assessments))
cols[1].metric("Customer replies due today", sum(a.response.state == rules.DUE_TODAY for a in assessments))
cols[2].metric("Tickets with outstanding policy risks", sum(bool(a.policy_risks) for a in assessments))
cols[3].metric("Resolved tickets", len(assessments) - len(active))

st.subheader("Prioritized queue")
view = st.radio("Show", (VIEW_ACTIVE, VIEW_RESOLVED, VIEW_ALL), horizontal=True, key="queue_view")
shown = {
    VIEW_ACTIVE: active,
    VIEW_RESOLVED: [a for a in assessments if not a.is_active],
    VIEW_ALL: assessments,
}[view]
st.caption("Rank is the position in the full priority order. Changing the view never changes priorities.")
if shown:
    st.dataframe(
        [queue_row(a, rank[a.ticket.ticket_id]) for a in shown],
        hide_index=True, width="stretch",
    )
else:
    st.info("No tickets in this view.")

recurring_issues = patterns.detect_recurring_issues(tickets)
render_recurring_issues(recurring_issues)

st.subheader("Ticket details")
show_flash()

# Ticket selection. Only the first run of a session picks a default ticket.
# Afterwards the selection is never switched implicitly: a stale value is
# recovered to the same ticket ID, and an unrecoverable value clears the
# selection so no status or note form is shown until a ticket is chosen.
if not st.session_state.get("selection_initialized"):
    st.session_state["selection_initialized"] = True
    if st.session_state.get("selected_ticket") is None:
        st.session_state["selected_ticket"] = (active[0] if active else assessments[0]).ticket.ticket_id
raw_selection = st.session_state.get("selected_ticket")
if raw_selection is not None:
    recovered = recover_ticket_id(raw_selection, by_id)
    if recovered is None:
        st.session_state["selected_ticket"] = None
        st.session_state["selection_lost"] = True
    else:
        if recovered != raw_selection:
            st.session_state["selected_ticket"] = recovered
        st.session_state["selection_lost"] = False

selected = st.selectbox(
    "Select a ticket (all tickets, in priority order)",
    list(by_id),
    index=None,
    placeholder="Choose a ticket",
    key="selected_ticket",
    format_func=lambda tid: ticket_label(by_id[tid].ticket),
)
if selected is None:
    if st.session_state.get("selection_lost"):
        st.warning(
            "The previous ticket selection could not be restored, so no ticket is selected. "
            "Choose a ticket explicitly before changing a status or adding a note. "
            "Any form input submitted with the lost selection was not saved."
        )
    else:
        st.info("Choose a ticket to see its details, change its status or add a note.")
else:
    render_details(by_id[selected], db_path, recurring_issues)
