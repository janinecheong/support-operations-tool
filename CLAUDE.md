# CLAUDE.md — Support Operations Tool

Project instructions for AI-assisted development of this repository. Keep this file accurate and update it when significant approved implementation decisions change.

## 1. Project purpose and scope

A lightweight customer support operations application for a fictional "Monday queue" scenario: 12 customer support tickets for a smart kitchen appliance, dated Monday, October 5, 2026.

All customers, tickets, teammates and business rules are fictional assessment materials. They are not real operational data or policies of any company.

The application helps customer operations:

- identify tickets requiring attention and understand why;
- update ticket statuses and record internal notes;
- identify potentially recurring product issues.

### Functional requirements

- **FR-01** Load the 12 supplied support tickets.
- **FR-02** Show which tickets need attention first and why, based on the house rules.
- **FR-03** Allow ticket status changes and note additions, persisting after page refresh.
- **FR-04** Provide one useful additional feature: **Recurring Issue Detection** (ID-23).

### Out of scope

Authentication, multiple users, runtime AI calls, external APIs, external database services, actual customer communication and any unnecessary infrastructure (ID-16).

### Traceability identifiers

Internal project conventions (not part of the supplied scenario materials): HR-01–HR-04 house rules, AC-01 managerial authorization constraint, FR-01–FR-04 functional requirements, AS-01–AS-10 business logic assumptions, ID-01–ID-23 implementation decisions, AT-01–AT-27 acceptance checks.

## 2. Architecture and technology stack

| Concern | Choice |
|---|---|
| Application and business logic | Python |
| User interface | Streamlit |
| Persistent storage | SQLite via Python's standard library (`sqlite3`) |
| Source dataset | `tickets.csv` (read-only) |
| Business logic and prioritization | Deterministic Python functions |
| Automated testing | pytest |
| Version control / delivery | Git, GitHub |
| Deployment | Streamlit Community Cloud (Python 3.12, `main` branch, `app.py`) |

Do not substitute technologies or add dependencies without approval.

`requirements.txt` pins the two direct dependencies to the versions used in development and testing (`streamlit==1.68.0`, `pytest==9.2.0`). Transitive dependencies are not pinned. Change these versions only with approval and a full test run.

Repository and deployment: the local project folder is `monday-queue`. The public GitHub repository is https://github.com/janinecheong/support-operations-tool (default branch `main`), and the application is deployed at https://vc-support-operations.streamlit.app.

Repository contents (runtime databases, virtual environments, caches and private development records are git-ignored and not part of the repository):

```text
support-operations-tool/      # local folder: monday-queue
├── app.py                    # Streamlit UI only
├── rules.py                  # House-rule evaluation and prioritization
├── database.py               # SQLite initialization and persistence
├── patterns.py               # Recurring Issue Detection
├── tickets.csv               # Original source dataset (read-only)
├── requirements.txt          # Pinned direct dependencies
├── CLAUDE.md
├── README.md
├── .gitignore
├── .gitattributes            # LF for all text files; explicit rule for tickets.csv
├── .streamlit/
│   └── config.toml           # Default light theme only
├── docs/
│   └── images/
│       └── application-overview.png   # README screenshot
└── tests/
    ├── conftest.py           # Isolated temporary database fixtures
    ├── test_rules.py
    ├── test_database.py
    ├── test_patterns.py
    └── test_app.py
```

## 3. Authoritative house rules

Preserve this numbering and exact wording. Do not silently reinterpret, modify or extend these rules.

1. Every customer gets a reply within 1 business day.

2. Refunds are available for 30 days after delivery. After that, the warranty covers repair or replacement, not a refund.

3. A carrier damage claim must be filed within 14 days of delivery.

4. A refund is paid only after the warehouse confirms the returned unit has arrived.

(Referenced internally as HR-01 to HR-04.)

### Overarching managerial authorization constraint — AC-01

> You cannot change these rules or make an exception on your own. Your manager can.

AC-01 applies across all four house rules. It is **not** House Rule 5.

## 4. Approved business logic assumptions

These are implementation assumptions, not house rules.

- **AS-01** Fixed scenario date: Monday, October 5, 2026. Never use the system clock for business logic.
- **AS-02** Business days are Monday–Friday, with no holiday calendar.
- **AS-03** The response deadline is calculated from the latest recorded customer reply when `last_reply_from` is `customer`. The dataset does not establish complete historical SLA compliance or capture all earlier unanswered messages.
- **AS-04** Distinguish: response overdue, due today, not yet due, and no outstanding customer reply indicated.
- **AS-05** Refund and carrier claim windows use calendar days.
- **AS-06** Refund deadline = delivery + 30 days; carrier claim deadline = delivery + 14 days. Show the resulting deadline date.
- **AS-07** Distinguish the standard refund window, available evidence of request timing, uncertain historical eligibility, managerial authorization and warehouse confirmation. Do not automatically reject an existing refund request solely because the scenario date is outside the standard window.
- **AS-08** Carrier tracking showing delivery is not warehouse confirmation (HR-04). Refund payment stays blocked under the standard rule without warehouse confirmation.
- **AS-09** Missed customer commitments, repeated unresolved contacts and operational dependencies may influence priority. These are operational judgments, not additional house rules.
- **AS-10** Under AC-01, flag potential exceptions for managerial authorization. Never grant exceptions automatically or represent authorization as received.

## 5. Prioritization

| Tier | Criteria |
|---|---|
| P1 — Critical | Imminent actionable hard deadline; expired unresolved carrier claim deadline; explicitly promised customer commitment still unfulfilled after its deadline. |
| P2 — High | Overdue customer response; repeated unresolved customer contact; material operational blockage. |
| P3 — Medium | Response due today; approaching actionable deadline; routine pending dependency. |
| P4 — Low | Routine request with no immediate deadline, overdue response or material operational risk. |

- **ID-01** Assign the highest applicable tier.
- **ID-02** Display all relevant priority reasons.
- **ID-03** Imminent = one calendar day or less remaining. Distinguish expired from upcoming deadlines.
- **ID-04** Approaching = two to five calendar days remaining. Refund-window boundaries are contextual and do not imply automatic expiry of an existing refund request.
- **ID-05** Within a tier, reason precedence: hard deadline risk → missed commitments → overdue responses → repeated unresolved contacts → other operational dependencies.
- **ID-06** Remaining ties: relevant deadline proximity, then waiting duration (calendar days from `opened` to the scenario date; longer first), then ascending ticket ID. Missing or inapplicable deadlines sort after applicable ones; never treat a missing deadline as zero days remaining.
- **ID-07** Keep separate tickets from the same customer separate, while highlighting related contacts.

The expected queue order for the supplied dataset was established independently before prioritization was implemented. It is verified by automated tests (`tests/test_rules.py`, `tests/test_database.py` and `tests/test_app.py`) and was confirmed in manual browser testing. It is a verification target only: do not hardcode ticket-specific outcomes in logic. If prioritization logic changes, the expected order must be re-established independently, not derived from the new implementation's output, and verified again before the change is accepted.

## 6. Source data and persistence

- `tickets.csv` is the original read-only source. Never modify, normalize, enrich or correct it.
- `.gitattributes` sets `* text=auto eol=lf`, so text files are stored and checked out with LF line endings on any platform, and keeps an explicit `tickets.csv text eol=lf` rule so the source file is always treated as LF text.
- **ID-08** Initialize SQLite from the CSV. Insert missing tickets only; never overwrite existing records or persisted changes.
- **ID-09** Keep the original statuses (`open`, `waiting on us`, `waiting on warehouse`) and add `resolved`.
- **ID-10** Status changes are allowed. Notes are append-only; preserve the original CSV note and all previous entries.
- **ID-11** Record note creation timestamps separately from the fixed scenario date.
- **ID-12** Status changes and internal notes are never interpreted as customer replies, warehouse confirmation, managerial authorization or completed operational actions.
- **ID-13** Exclude resolved tickets from the default active queue, but retain them in storage and keep them accessible.
- **ID-14** Warn before resolving a ticket with outstanding policy risks. Retain the underlying risk indicators; resolution must not remove or falsely satisfy outstanding obligations.
- **ID-15** UI provides a compact queue overview, priority reasons, ticket details and status/note controls.
- **ID-16** Single-user, no authentication, no external APIs, no actual customer communication.
- The application is designed as a single-user demonstration without authentication, user attribution or per-user database isolation. Visitors to the same hosted application instance may share editable ticket statuses and internal notes.
- The SQLite database is generated at runtime and excluded from version control. Local SQLite does not guarantee persistence across cloud restarts or redeployments.
- Implementation (`database.py`): default database `monday_queue.db` in the project directory, resolved relative to the project rather than the working directory; the optional `MONDAY_QUEUE_DB` environment variable selects another file (relative paths resolve against the project), for example a disposable verification database.
- Tables: `source_tickets` (verbatim CSV facts, read-only by trigger), `ticket_workflow` (editable status, restricted to the four approved values) and `internal_notes` (append-only by trigger, ordered by insertion, UTC entry timestamps). There is no reset or delete feature.
- `load_tickets()` passes only original source facts plus current status to `rules.py`; internal notes never reach the business rules.
- Ticket selection (`app.py`): selector labels use only the immutable ticket ID and customer name, because Streamlit round-trips a selectbox value as its label text. An earlier status-dependent label became stale after a status change, which switched the selection to another ticket and attached notes to the wrong ticket. A stale label is recovered to its ticket ID. An unrecoverable selection shows a warning and no status or note form until a ticket is explicitly chosen; the selection is never switched to another ticket implicitly. Status and note buttons name their target ticket.

## 7. Recurring Issue Detection (FR-04)

- **ID-17** Deterministic symptom classification combined with matching firmware version.
- **ID-18** Flag a potential recurring issue only with at least two distinct customers.
- **ID-19** Display shared characteristics, firmware version, ticket IDs, ticket count and distinct customer count.
- **ID-20** Never group tickets solely by shared firmware version.
- **ID-21** Repeated contacts from the same customer are not independent evidence.
- **ID-22** Describe results as *potential* recurring issues, distinct from confirmed engineering findings or established root causes.
- **ID-23** Recurring Issue Detection is the primary additional feature. Search and Filters is the fallback, only with human approval.

Expected result for the supplied dataset (verification target only; do not hardcode ticket IDs in feature logic): firmware 2.4.1, shared symptom "cycle interruption", tickets T-101, T-102, T-103, 3 distinct customers. T-106 (Wi-Fi setup), T-109 (refund follow-up) and T-112 (different firmware, reportedly normal operation) are excluded.

Implementation (`patterns.py`):

- Symptom categories: cycle interruption, Wi-Fi or connectivity problem, and unusual indicator light reported. A sentence of the original issue text matches a category when all of the category's required patterns match and none of its denial patterns do.
- Denials exclude statements that a symptom is absent ("does not stop", "never drops", "light is normal"); statements that a function fails ("cannot connect") are evidence of a problem. Connectivity requires a stated problem, not just connectivity vocabulary. The indicator-light category requires a concerning colour or error/warning signal and records a customer observation, not a confirmed warning.
- Groups are keyed by exact firmware version and symptom category. The two-customer minimum (`MIN_DISTINCT_CUSTOMERS = 2`) is fixed and not a parameter.
- Only the original issue text is used; source notes, internal notes and workflow status never create or remove a match. Resolved tickets remain eligible. Queue view filtering does not affect detection.
- Limitations: sentence-level keyword matching can miss reworded symptoms or misread unusual wording; customer identity is the customer name (case- and whitespace-insensitive), so same-name customers merge and differently spelled names split; firmware must match exactly.
- The app shows a "Potential recurring issues" section with the investigation caveat, and notes group membership in ticket details.

### Presentation (approved)

- Application heading and browser tab title: **VCycene Support Operations**.
- Description: "Prioritize customer tickets, monitor service deadlines, manage case workflows, and identify recurring product issues in one workspace."
- The fixed assessment date (Monday, October 5, 2026) and the fictional-data disclaimer remain displayed.
- Default theme: light, set only by `[theme] base = "light"` in `.streamlit/config.toml`. No custom CSS, colours or other theme settings. Viewers can still change the theme in Streamlit's settings menu.
- The local project folder (`monday-queue`), database file (`monday_queue.db`), environment variable (`MONDAY_QUEUE_DB`) and source files keep their existing names. The GitHub repository name (`support-operations-tool`), the deployment URL and the neutral README title ("Support Operations Tool") do not rename the application.

## 8. Coding conventions and constraints

- Simple, readable, modular, deterministic code.
- Separate business logic (`rules.py`, `patterns.py`) from UI (`app.py`) and persistence (`database.py`).
- Business logic functions take the scenario date as an input; no hidden dependence on the current date.
- No ticket-specific outcomes hardcoded in logic.
- Clearly distinguish authoritative rules (HR, AC-01) from assumptions (AS) and operational judgments in code, UI text and documentation.
- Do not introduce unapproved features, change business policies or substitute technologies.
- Update this file when significant approved decisions change.

## 9. Testing and verification

- Use pytest. Tests use isolated temporary databases, never the runtime database or a modified `tickets.csv`.
- Never claim tests pass unless they were actually executed successfully; report actual results.
- Acceptance checks:
  - **AT-01–AT-04** Source data integrity and separate ticket identity.
  - **AT-05–AT-13** Scenario date, response deadlines, refund interpretation, carrier deadlines, warehouse confirmation, managerial authorization, priority reasons and deterministic sorting.
  - **AT-14–AT-18** Status changes, resolved-ticket risk retention, append-only notes, browser-refresh persistence, safe initialization and ticket isolation.
  - **AT-19–AT-21** Recurring issue matches, exclusions, distinct customer counts and qualified pattern descriptions.
  - **AT-22** Reproducible installation, launch, accessible delivery and accurate documentation.
  - **AT-23–AT-27** CLAUDE.md content, rule accuracy, implementation consistency, public-facing suitability and Git inclusion.
- Browser-refresh persistence must be verified independently of automated tests.
- Test files: `tests/test_rules.py` (business logic), `tests/test_database.py` (persistence), `tests/test_patterns.py` (recurring issue detection), `tests/test_app.py` (Streamlit `AppTest`, no browser).
- Every assertion must be able to fail when its requirement is violated; never bypass or weaken assertions to make tests pass. Test databases are created under the git-ignored `.pytest_cache/db-tests/` directory and removed after each test; tests never touch `monday_queue.db`.
- `AppTest` limitation: automated AppTest tests exercise the application without a real browser. Certain browser-specific widget interactions were not reproduced by the initial headless tests, so targeted regression tests and manual browser verification were used to validate the affected workflows. Technically, AppTest re-serializes selectbox values from the current options on every run, so it does not send the stale value a real browser can send. Stale or invalid selections are therefore simulated through session state, and real-browser verification is still required for ticket-selection changes. Regression tests for stable ticket selection, stale-label recovery, fail-closed handling of an unrecoverable selection and ticket-specific status and note actions must be kept.
- Commands (run from the project folder, using the project-local `.venv`):

| Step | Windows (PowerShell) | macOS / Linux |
|---|---|---|
| Create environment | `python -m venv .venv` | `python3 -m venv .venv` |
| Install | `.venv\Scripts\python.exe -m pip install -r requirements.txt` | `.venv/bin/python -m pip install -r requirements.txt` |
| Run tests | `.venv\Scripts\python.exe -m pytest tests` | `.venv/bin/python -m pytest tests` |
| Launch | `.venv\Scripts\python.exe -m streamlit run app.py` | `.venv/bin/python -m streamlit run app.py` |

- Tested environment: Windows 11 with PowerShell and Python 3.12.10. Clean-environment verification: a fresh, isolated virtual environment (no system site-packages or development-environment packages) was created; installation from `requirements.txt` succeeded with Streamlit 1.68.0 and pytest 9.2.0; `pip check` found no broken requirements; all 192 automated tests passed; and the application launched with a new database and passed manual browser verification of the prioritized queue, recurring issue detection, status updates, note persistence after refresh and ticket isolation.
- Hosted deployment: deployed to Streamlit Community Cloud from `main` using Python 3.12 and `app.py`. The project owner verified it manually and read-only in an incognito browser: public accessibility of the repository and application, baseline dashboard metrics, queue prioritization, recurring issue detection and the ticket detail interface. Hosted statuses and notes were deliberately not changed, so hosted write persistence has not been tested, and the automated suite does not run on the deployment. Persistence and ticket isolation are verified locally (automated tests and local browser verification).
- Reproducibility limitations: transitive dependencies are not locked; the macOS/Linux commands are documented equivalents and, like other Python versions, have not been tested locally; installation from a fresh local clone of the repository has not yet been verified; hosted write persistence has not been verified.

### Known limitations of evidence interpretation

- Ticket text is read with conservative keyword and sentence matching, not general natural language understanding. Ambiguous or conflicting evidence stays "unknown" and may need human verification.
- Month/day commitment dates are assumed to fall in the scenario year.
- "Warehouse confirmed receipt." without identifying the returned unit is intentionally insufficient to unblock a refund payment.

## 10. Documentation standards

README.md should accurately cover: overview and fictional assessment origin; implemented features; application preview (if available); stack and architecture; original house rules and approved assumptions; installation and launch; testing and verification; known limitations; future improvements; AI-assisted development and actual human oversight.

Do not include in public files: assessment build notes, customer communications, internal team messages, recordings, private prompts, detailed AI error logs, time trackers, personal filesystem paths or private information.
