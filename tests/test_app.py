"""Application tests using Streamlit's built-in AppTest (no browser, no server).

Each test points the app at a disposable project-local database through the
MONDAY_QUEUE_DB environment variable. A fresh AppTest instance is a new
session against the same database file; this is not proof of real
browser-refresh persistence, which is verified manually.
"""

import pytest
from streamlit.testing.v1 import AppTest

import database

APP_PATH = database.PROJECT_DIR / "app.py"
EXPECTED_ORDER = [
    "T-104", "T-110", "T-108", "T-109", "T-102", "T-112",
    "T-101", "T-105", "T-103", "T-107", "T-106", "T-111",
]


@pytest.fixture
def app_db(workdir, monkeypatch):
    path = workdir / "app.db"
    monkeypatch.setenv(database.DB_PATH_ENV, str(path))
    return path


def start_app():
    at = AppTest.from_file(str(APP_PATH), default_timeout=60)
    at.run()
    assert not at.exception
    return at


def queue_ids(at):
    return list(at.dataframe[0].value["Ticket"])


def metrics(at):
    return {m.label: str(m.value) for m in at.metric}


def page_text(at):
    parts = [e.value for e in at.markdown] + [e.value for e in at.caption] + [e.value for e in at.info]
    parts += [e.value for e in at.warning] + [e.value for e in at.text]
    return "\n".join(str(p) for p in parts)


def select_ticket(at, tid):
    at.selectbox(key="selected_ticket").set_value(tid).run()
    assert not at.exception


def test_app_starts_with_baseline_queue(app_db):
    at = start_app()
    assert app_db.exists()
    assert at.title[0].value == "VCycene Support Operations"
    assert any(
        m.value == "Prioritize customer tickets, monitor service deadlines, manage case "
        "workflows, and identify recurring product issues in one workspace."
        for m in at.markdown
    )
    assert "Monday, October 5, 2026" in page_text(at)
    assert queue_ids(at) == EXPECTED_ORDER
    assert list(at.dataframe[0].value["Rank"]) == list(range(1, 13))
    m = metrics(at)
    assert m["Active tickets"] == "12"
    assert m["Active P1 — Critical"] == "2"
    assert m["Active P2 — High"] == "6"
    assert m["Active P3 — Medium"] == "4"
    assert m["Active P4 — Low"] == "0"
    assert m["Customer replies overdue"] == "5"
    assert m["Customer replies due today"] == "5"
    assert m["Tickets with outstanding policy risks"] == "12"
    assert m["Resolved tickets"] == "0"


def test_every_ticket_can_be_inspected(app_db):
    at = start_app()
    for tid in EXPECTED_ORDER:
        select_ticket(at, tid)
        assert f"### {tid} · " in page_text(at)


def test_refund_wording_for_uncertain_and_blocked_cases(app_db):
    at = start_app()
    select_ticket(at, "T-101")
    text = page_text(at)
    assert "Historical eligibility is uncertain" in text
    assert "does not approve or reject the refund" in text
    select_ticket(at, "T-105")
    text = page_text(at)
    assert "No exception is currently indicated by the available evidence" in text
    assert "Payment is blocked" in text
    assert "not warehouse confirmation" in text


def test_resolving_requires_acknowledgement_and_keeps_risks(app_db):
    at = start_app()
    select_ticket(at, "T-104")
    at.selectbox(key="new_status_T-104").set_value("resolved")
    at.button(key="save_status_T-104").click().run()
    assert at.error
    assert database.get_ticket_record(app_db, "T-104").status == "waiting on us"

    at.selectbox(key="new_status_T-104").set_value("resolved")
    at.checkbox(key="ack_T-104").check()
    at.button(key="save_status_T-104").click().run()
    assert not at.exception
    assert database.get_ticket_record(app_db, "T-104").status == "resolved"
    assert any("status saved" in s.value for s in at.success)

    assert "T-104" not in queue_ids(at)
    m = metrics(at)
    assert m["Active tickets"] == "11"
    assert m["Resolved tickets"] == "1"
    assert m["Customer replies overdue"] == "5"  # not reduced by resolving
    assert m["Tickets with outstanding policy risks"] == "12"
    assert "marked resolved, but the original record still shows" in page_text(at)

    at.radio(key="queue_view").set_value("Resolved tickets").run()
    assert queue_ids(at) == ["T-104"]
    at.radio(key="queue_view").set_value("All tickets").run()
    assert queue_ids(at) == EXPECTED_ORDER  # filtering never changes priority order

    fresh = start_app()  # new session, same database
    fresh.radio(key="queue_view").set_value("All tickets").run()
    df = fresh.dataframe[0].value
    assert df.loc[df["Ticket"] == "T-104", "Status"].item() == "resolved"


def test_status_change_without_risks_needs_no_acknowledgement(app_db):
    at = start_app()
    select_ticket(at, "T-111")
    at.selectbox(key="new_status_T-111").set_value("waiting on us")
    at.button(key="save_status_T-111").click().run()
    assert database.get_ticket_record(app_db, "T-111").status == "waiting on us"
    assert database.get_ticket_record(app_db, "T-107").status == "open"


def test_notes_added_in_order_without_duplicates(app_db):
    at = start_app()
    select_ticket(at, "T-101")
    for body in ("First internal note.", "Second internal note."):
        at.text_area(key="note_T-101").input(body)
        at.button(key="add_note_T-101").click().run()
        assert not at.exception
    assert [n.body for n in database.list_notes(app_db, "T-101")] == [
        "First internal note.", "Second internal note."]

    at.run()  # ordinary rerun must not resubmit
    assert len(database.list_notes(app_db, "T-101")) == 2

    at.text_area(key="note_T-101").input("   ")
    at.button(key="add_note_T-101").click().run()
    assert at.error
    assert len(database.list_notes(app_db, "T-101")) == 2

    select_ticket(at, "T-109")
    assert database.list_notes(app_db, "T-109") == []
    assert "First internal note." not in page_text(at)

    fresh = start_app()  # new session, same database
    select_ticket(fresh, "T-101")
    text = page_text(fresh)
    assert "First internal note." in text and "Second internal note." in text
    assert "Two earlier tickets were closed with 'restart the unit'." in text  # source note intact


# ---------------------------------------------------------------------------
# Recurring Issue Detection
# ---------------------------------------------------------------------------


def recurring_group_text(at):
    """Only the recurring issue group content: each group's heading and detail
    list. Excludes the queue, ticket details, captions and explanations."""
    return [
        str(m.value) for m in at.markdown
        if " · firmware **" in str(m.value) or "**Matching tickets:**" in str(m.value)
    ]


def test_recurring_issue_section_renders_group_and_caveat(app_db):
    at = start_app()
    assert any(h.value == "Potential recurring issues" for h in at.subheader)
    assert any("not a confirmed defect" in c.value for c in at.caption)
    group = recurring_group_text(at)
    assert len(group) == 2  # one group: one heading and one detail list
    heading, details = group
    assert heading == "**Cycle interruption** · firmware **2.4.1**"
    assert "- **Matching tickets:** 3 (T-101, T-102, T-103)" in details
    assert "- **Distinct affected customers:** 3" in details
    assert "firmware alone is never enough" in details
    assert "  - T-101: “Cycle stops halfway since the last update.”" in details
    assert "  - T-102: “Unit pauses mid-cycle and the light blinks amber.”" in details
    assert "  - T-103: “Stops after about an hour.”" in details
    assert "not included" in details and ": T-106, T-109" in details
    assert "T-112" not in heading and "T-112" not in details
    assert queue_ids(at) == EXPECTED_ORDER  # queue untouched by the feature


def test_ticket_details_show_recurring_issue_membership(app_db):
    at = start_app()
    select_ticket(at, "T-102")
    assert any(
        "Part of a potential recurring issue: Cycle interruption on firmware 2.4.1" in i.value
        for i in at.info
    )
    select_ticket(at, "T-112")
    assert not any("Part of a potential recurring issue" in i.value for i in at.info)


def test_recurring_issue_unchanged_by_workflow_changes_and_queue_views(app_db):
    at = start_app()
    before = recurring_group_text(at)
    assert before  # the expected group is present before any change

    select_ticket(at, "T-101")  # a member of the group
    at.selectbox(key="new_status_T-101").set_value("resolved")
    at.checkbox(key="ack_T-101").check()
    at.button(key="save_status_T-101").click().run()
    select_ticket(at, "T-106")  # same firmware, different symptom
    at.text_area(key="note_T-106").input("The cycle stops halfway as well.")
    at.button(key="add_note_T-106").click().run()
    assert not at.exception
    assert database.get_ticket_record(app_db, "T-101").status == "resolved"
    assert [n.body for n in database.list_notes(app_db, "T-106")] == ["The cycle stops halfway as well."]

    assert recurring_group_text(at) == before

    expected_views = {
        "Resolved tickets": ["T-101"],
        "All tickets": EXPECTED_ORDER,
        "Active tickets": [tid for tid in EXPECTED_ORDER if tid != "T-101"],
    }
    for view, expected_queue in expected_views.items():
        at.radio(key="queue_view").set_value(view).run()
        assert not at.exception
        assert queue_ids(at) == expected_queue
        assert recurring_group_text(at) == before


# ---------------------------------------------------------------------------
# Ticket-selection regression tests
#
# AppTest re-serializes a selectbox value from the *current* options on every
# run, so it never sends the stale label a real browser can send. Tests 2 and 4
# therefore SIMULATE a stale or invalid browser selection by setting session
# state directly. They do not replace real-browser verification.
# ---------------------------------------------------------------------------

LEGACY_T104_LABEL = "T-104 · Tom Lindqvist · P1 — Critical · waiting on us"


def resolve_t104_in_ui(at):
    select_ticket(at, "T-104")
    at.selectbox(key="new_status_T-104").set_value("resolved")
    at.checkbox(key="ack_T-104").check()
    at.button(key="save_status_T-104").click().run()
    assert not at.exception


def test_selector_labels_unchanged_after_status_update(app_db):
    at = start_app()
    before = list(at.selectbox(key="selected_ticket").options)
    assert "T-104 · Tom Lindqvist" in before
    assert all(label.count(" · ") == 1 for label in before)  # ID and customer only
    resolve_t104_in_ui(at)
    assert database.get_ticket_record(app_db, "T-104").status == "resolved"
    assert list(at.selectbox(key="selected_ticket").options) == before
    assert at.selectbox(key="selected_ticket").value == "T-104"  # selection preserved


def test_simulated_stale_legacy_label_recovers_intended_ticket(app_db):
    database.initialize_database(app_db)
    database.update_status(app_db, "T-104", "resolved")  # T-110 is now the first active ticket
    at = AppTest.from_file(str(APP_PATH), default_timeout=60)
    at.session_state["selected_ticket"] = LEGACY_T104_LABEL  # simulated stale browser value
    at.run()
    assert not at.exception
    assert at.selectbox(key="selected_ticket").value == "T-104"
    assert "### T-104 · Tom Lindqvist" in page_text(at)
    at.text_area(key="note_T-104").input("Note intended for T-104.")
    at.button(key="add_note_T-104").click().run()
    assert [n.body for n in database.list_notes(app_db, "T-104")] == ["Note intended for T-104."]
    assert database.list_notes(app_db, "T-110") == []


def test_resolve_then_note_in_same_session_stays_on_t104(app_db):
    at = start_app()
    resolve_t104_in_ui(at)
    assert at.selectbox(key="selected_ticket").value == "T-104"
    at.text_area(key="note_T-104").input("Carrier claim follow-up for T-104.")
    at.button(key="add_note_T-104").click().run()
    assert not at.exception
    assert at.selectbox(key="selected_ticket").value == "T-104"
    assert [n.body for n in database.list_notes(app_db, "T-104")] == ["Carrier claim follow-up for T-104."]
    assert database.list_notes(app_db, "T-110") == []


def test_simulated_unrecoverable_selection_blocks_all_actions(app_db):
    database.initialize_database(app_db)
    before = {t.ticket_id: t.status for t in database.load_tickets(app_db)}
    at = AppTest.from_file(str(APP_PATH), default_timeout=60)
    at.session_state["selected_ticket"] = "not a ticket"  # simulated invalid browser value
    at.run()
    assert not at.exception
    assert at.selectbox(key="selected_ticket").value is None
    assert any("could not be restored" in w.value for w in at.warning)
    action_keys = [b.key for b in at.button] + [t.key for t in at.text_area]
    assert not any(k and k.startswith(("save_status_", "add_note_", "note_")) for k in action_keys)

    at.run()  # a further rerun must not auto-select another ticket
    assert at.selectbox(key="selected_ticket").value is None
    assert not [b for b in at.button if b.key and b.key.startswith(("save_status_", "add_note_"))]

    assert {t.ticket_id: t.status for t in database.load_tickets(app_db)} == before
    assert all(database.list_notes(app_db, tid) == [] for tid in before)

    select_ticket(at, "T-108")  # explicit choice re-enables actions for that ticket only
    assert at.button(key="add_note_T-108").label == "Add note to T-108"
    assert at.button(key="save_status_T-108").label == "Save status for T-108"
    assert not at.warning or not any("could not be restored" in w.value for w in at.warning)
