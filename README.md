# Support Operations Tool

Prioritize customer tickets, monitor service deadlines, manage case workflows, and identify recurring product issues in one workspace.

A customer operations team starting the week faces a mixed queue: overdue replies, refund requests, carrier damage claims, missed customer commitments and potentially recurring product issues.

This application applies deterministic business rules to prioritize tickets, explain priority decisions, maintain persistent workflow records and identify recurring product issues for further investigation.

**Fictional scenario:** All customer records, support tickets and business rules used in this project are fictional. The application is a demonstration tool, not a production support system.

## Application Preview

**Live application:** [https://vc-support-operations.streamlit.app](https://vc-support-operations.streamlit.app)

![Application overview showing the fixed assessment date, the queue overview metrics and the start of the prioritized ticket queue](docs/images/application-overview.png)

The hosted demonstration uses shared application state. Workflow changes may be visible to other visitors, and SQLite data may not persist across application restarts or redeployments.

## Project Origin

This project was developed as part of a technical assessment focused on product and customer operations.

It models a Monday-morning customer support queue for a smart kitchen appliance on **October 5, 2026**, consisting of:

- 12 customer support tickets.
- Four house rules governing customer replies, refunds, carrier damage claims and warehouse confirmation.
- A separate managerial authorization constraint governing policy exceptions.

The objective is to translate operational requirements into a practical, rule-driven support application through structured AI-assisted development, human oversight and systematic testing.

## AI-Assisted Development

This project was developed using AI-assisted coding under active human direction, with an emphasis on structured requirements, controlled implementation and systematic verification.

- **Claude Code (Anthropic):** Assisted with implementing the application, business logic, database persistence, recurring issue detection and automated tests.
- **ChatGPT (OpenAI):** Supported requirements analysis, architectural planning, prompt development and independent review of proposed implementations and tests.

I directed the development process by analyzing the supplied requirements, interpreting the house rules, defining the implementation and prioritization logic, establishing development constraints, selecting the architecture, developing structured prompts, reviewing proposed changes and validating the resulting functionality.

My approach combined automated testing with hands-on browser verification. During manual testing, I identified a ticket-selection defect that the initial automated tests had missed. I directed its investigation and correction, followed by regression testing and browser verification to confirm the fix.

The [CLAUDE.md](CLAUDE.md) file serves as the project's development and governance document, capturing requirements, assumptions, implementation decisions, acceptance criteria and testing standards.

This approach emphasizes human accountability, critical evaluation of AI-generated output and evidence-based verification throughout development.

## Core Features

- **Ticket prioritization with transparent explanations.** Every ticket receives a priority tier (P1 to P4) and a list of reasons. Each reason is labelled as an authoritative house rule, an approved assumption or an operational judgment.
- **Service deadlines and operational risk monitoring.** Reply deadlines, refund windows, carrier claim deadlines and customer commitments are calculated from the fixed scenario date. Outstanding policy risks (for example, a refund payment blocked pending warehouse confirmation) are listed per ticket.
- **Ticket status management.** Statuses `open`, `waiting on us`, `waiting on warehouse` and `resolved`. Resolving a ticket with outstanding policy risks requires explicit confirmation, and the risks remain visible after resolution.
- **Persistent, append-only internal notes.** Notes are stored with their actual entry time (UTC), kept separate from the original ticket note, and cannot be edited or deleted. Notes are never treated as evidence that an action occurred.
- **Queue filtering and operational overview.** Active, Resolved and All views; filtering never changes priorities. Overview counts separate the active queue from obligations across all records, so resolving a ticket does not hide an overdue reply.
- **Recurring Issue Detection (additional feature).** Groups tickets that report the same symptom on the same firmware version from at least two distinct customers, as leads for engineering investigation.

## Business Rules and Prioritization

### House rules (exact wording)

1. Every customer gets a reply within 1 business day.

2. Refunds are available for 30 days after delivery. After that, the warranty covers repair or replacement, not a refund.

3. A carrier damage claim must be filed within 14 days of delivery.

4. A refund is paid only after the warehouse confirms the returned unit has arrived.

### Managerial authorization constraint

> You cannot change these rules or make an exception on your own. Your manager can.

This constraint applies across all four rules; it is not a fifth house rule. The application flags potential exceptions for managerial authorization but never grants an exception, approves or rejects a refund, or records authorization as received.

### Fixed scenario date

All calculations use **Monday, October 5, 2026**, not the system clock, so results are reproducible. Business-logic functions take the scenario date as an input.

### Implementation assumptions

The house rules are the only authoritative policy. The following are implementation assumptions and operational judgments, documented in `CLAUDE.md`:

- Business days are Monday to Friday, with no holiday calendar.
- The reply deadline is one business day after the latest recorded customer reply. The data does not show earlier message history, so historical compliance is not assessed.
- Refund and carrier claim windows use calendar days (delivery + 30 and delivery + 14). Refund-window boundaries are context only; an existing refund request is not treated as expiring automatically.
- Carrier tracking that shows delivery to the warehouse is not warehouse confirmation.
- Missed customer commitments, repeated unresolved contacts and operational dependencies can raise priority as operational judgments.
- Ticket text is interpreted conservatively: only explicit statements count as evidence, and missing or ambiguous evidence never satisfies an obligation.

### Priority tiers

| Tier | Criteria |
|---|---|
| P1 — Critical | Hard deadline with one calendar day or less remaining, an expired unresolved carrier claim deadline, or an explicitly promised commitment that is past its date and still unfulfilled |
| P2 — High | Overdue customer reply, repeated unresolved contact, or a material operational blockage |
| P3 — Medium | Reply due today, a hard deadline two to five days away, or a routine pending dependency |
| P4 — Low | No immediate deadline, overdue reply or material risk |

A ticket takes the highest tier among its reasons, and all reasons are shown.

### Deterministic ordering

Within a tier, tickets are ordered by:

1. Reason precedence: hard deadline risk, then missed commitments, then customer replies, then repeated unresolved contacts, then other operational dependencies.
2. The deadline attached to the leading reason, earliest first. Tickets without an applicable deadline sort after those with one; a missing deadline is never treated as zero days.
3. Waiting time since the ticket was opened, longest first.
4. Ticket ID, ascending.

The same input always produces the same queue, regardless of record order.

## Recurring Issue Detection

The detector looks for symptoms that several customers report on the same firmware version, so they can be investigated together rather than handled as isolated incidents.

- **Matching.** Each sentence of a ticket's original issue description is checked against three symptom categories: cycle interruption, Wi-Fi or connectivity problem, and unusual indicator light reported. A category matches only if the sentence contains all of its required terms (for example, a stop or pause verb plus cycle context) and no statement that the symptom is absent ("does not stop", "light is normal"). Connectivity requires a stated problem such as "cannot connect", not just Wi-Fi vocabulary.
- **Grouping.** Tickets are grouped by exact firmware version and symptom category. Firmware alone never groups tickets.
- **Threshold.** A group is shown only when at least two distinct customers are affected. Several tickets from the same customer are listed but count as one customer.
- **Exclusions.** A ticket is excluded when its original issue text does not describe the symptom: for example, a refund follow-up with no symptom description, or the same symptom on a different firmware version. Workflow status, original support notes and internal notes never create or remove a match.
- **Result on the supplied data.** One potential recurring issue: cycle interruption on firmware 2.4.1, tickets T-101, T-102 and T-103 from three distinct customers. T-106 (Wi-Fi setup problem), T-109 (refund follow-up from the same customer as T-101) and T-112 (different firmware, amber light with normal operation) are excluded.
- **Interpretation.** A detected group is a potential recurring issue for engineering investigation. It is not a confirmed firmware defect, an established root cause or proof that the firmware caused the symptom.

**Limitations:** sentence-level keyword matching can miss reworded symptoms or misread unusual wording; a symptom described across two sentences is not recognized; customers are identified by name; firmware versions must match exactly.

## Technology Stack and Architecture

- **Python** for all application and business logic.
- **Streamlit** for the user interface, using native components only.
- **SQLite** (Python standard library `sqlite3`) for persistent workflow records.
- **pytest** for automated testing, including Streamlit's built-in `AppTest` for headless application tests.

No external APIs, runtime AI calls, authentication or external database services are used.

| Module | Responsibility |
|---|---|
| `app.py` | Streamlit interface: overview, prioritized queue, recurring issue section, ticket details, status and note forms. Presentation only. |
| `rules.py` | Deterministic house-rule evaluation: reply deadlines, refund, carrier claim and commitment assessments, priority reasons, policy risks and queue ordering. |
| `database.py` | SQLite initialization from `tickets.csv`, workflow status updates and append-only internal notes. |
| `patterns.py` | Symptom classification and recurring issue grouping. |

```mermaid
flowchart TD
    operator(["Support operator"])
    ui["Streamlit interface<br/>app.py"]
    rules["Business rules<br/>rules.py"]
    patterns["Recurring issue detection<br/>patterns.py"]
    db["Database module<br/>database.py"]
    csv[("tickets.csv<br/>original source data<br/>read-only, never modified")]

    subgraph sqlite ["SQLite database"]
        source[("source_tickets<br/>read-only copy of source facts")]
        workflow[("ticket_workflow and internal_notes<br/>editable status, append-only notes")]
    end

    operator -->|"views queue, changes status, adds notes"| ui
    ui -->|"status changes and notes"| db
    csv -->|"missing tickets copied at startup"| db
    db -->|"insert missing tickets only"| source
    db <-->|"read and write"| workflow
    db -->|"source facts plus current status"| ui
    ui -->|"tickets"| rules
    rules -->|"priorities, reasons, policy risks"| ui
    ui -->|"tickets"| patterns
    patterns -->|"potential recurring issues"| ui
```

Arrows show data flow. `rules.py` and `patterns.py` are deterministic and have no storage access: they receive tickets from the interface and never read or write the database, the CSV file or internal notes.

### Source data and workflow records

`tickets.csv` is the original source dataset and is never modified. On startup, the application copies any missing tickets into a read-only `source_tickets` table. Editable state is stored separately: `ticket_workflow` holds the current status, and `internal_notes` holds append-only notes. Database triggers prevent updates to source facts and edits or deletions of notes. The business rules receive only the original source facts plus the current status; internal notes never influence priorities or detection.

### Project structure

```text
support-operations-tool/
├── app.py              # Streamlit interface
├── rules.py            # Business rules and prioritization
├── database.py         # SQLite persistence
├── patterns.py         # Recurring Issue Detection
├── tickets.csv         # Original source dataset (read-only)
├── requirements.txt    # Pinned direct dependencies
├── CLAUDE.md           # Development and governance document
├── README.md
├── .gitignore
├── .gitattributes      # LF line endings for all text files, with an explicit rule for tickets.csv
├── .streamlit/
│   └── config.toml     # Default light theme
├── docs/
│   └── images/
│       └── application-overview.png
└── tests/
    ├── conftest.py         # Isolated test database fixtures
    ├── test_rules.py       # Business rules
    ├── test_database.py    # Persistence
    ├── test_patterns.py    # Recurring issue detection
    └── test_app.py         # Application tests (Streamlit AppTest)
```

## Getting Started

### Prerequisites

- Python 3.12 (development and testing used Python 3.12.10; other versions have not been verified)
- Git

`requirements.txt` pins the two direct dependencies to the versions used in development and testing: Streamlit 1.68.0 and pytest 9.2.0. Their transitive dependencies are not pinned, so a fresh installation may resolve different versions of them.

Installation has been verified in a fresh, isolated virtual environment on Windows 11 with Python 3.12.10 (see [Clean-environment verification](#clean-environment-verification)). macOS, Linux and other Python versions have not been tested.

### Installation

Windows (PowerShell):

```powershell
git clone https://github.com/janinecheong/support-operations-tool.git
cd support-operations-tool
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

macOS or Linux:

```bash
git clone https://github.com/janinecheong/support-operations-tool.git
cd support-operations-tool
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

### Run the application

```powershell
.venv\Scripts\python.exe -m streamlit run app.py
```

On macOS or Linux, use `.venv/bin/python -m streamlit run app.py`. Streamlit prints a local URL (normally `http://localhost:8501`). The application opens in light mode by default (set in `.streamlit/config.toml`); viewers can still change the theme in Streamlit's settings menu.

### Database initialization and persistence

On first launch the application creates `monday_queue.db` in the project directory and loads the 12 tickets from `tickets.csv`. Later launches insert only missing tickets and never overwrite existing statuses or notes, so changes persist across browser refreshes and application restarts on the same machine. The database file is excluded from Git. There is no reset feature; to start from a clean state, point the application at a new database file with the optional `MONDAY_QUEUE_DB` environment variable (relative paths resolve against the project directory):

```powershell
$env:MONDAY_QUEUE_DB = "scratch.db"
.venv\Scripts\python.exe -m streamlit run app.py
```

```bash
MONDAY_QUEUE_DB=scratch.db .venv/bin/python -m streamlit run app.py
```

### Run the tests

```powershell
.venv\Scripts\python.exe -m pytest tests
```

On macOS or Linux, use `.venv/bin/python -m pytest tests`. Tests use isolated temporary databases and never touch the application database.

## Testing and Quality Assurance

### Automated tests

Final verified run: **192 passed, 0 failed.**

| Test file | Scope | Tests |
|---|---|---:|
| `tests/test_rules.py` | Business rules: deadlines, refund and carrier claim boundaries, evidence interpretation, priorities, ordering | 97 |
| `tests/test_database.py` | Database and persistence: initialization, source preservation, status updates, append-only notes, isolation | 33 |
| `tests/test_patterns.py` | Recurring issue detection: expected group, exclusions, thresholds, synthetic datasets, wording cases | 49 |
| `tests/test_app.py` | Application and integration: startup, queue, ticket details, status and note workflows, recurring issue display, ticket-selection regressions | 13 |
| **Total** | | **192** |

The tests check the expected queue order and priority distribution, boundary dates, stability under shuffled input, independence from workflow status and notes, and synthetic records that are not part of the supplied dataset.

### Manual browser verification

I verified the application in a real browser using disposable databases, including:

- status changes and resolution, with outstanding policy risks still visible afterwards;
- multiple internal notes appended to the correct ticket;
- status and notes persisting after a browser refresh;
- the selected ticket remaining selected after a status change;
- the recurring issue group and its exclusions, unchanged after resolving a member ticket, adding notes and switching queue views;
- the application title, description and initial queue overview.

Automated AppTest tests exercise the application without a real browser. Certain browser-specific widget interactions were not reproduced by the initial headless tests, so targeted regression tests and manual browser verification were used to validate the affected workflows.

### Clean-environment verification

Reproducibility was verified on Windows 11 with Python 3.12.10:

- A fresh, isolated virtual environment was created without system site-packages or packages from the development environment.
- Installation from `requirements.txt` succeeded with Streamlit 1.68.0 and pytest 9.2.0, and `pip check` found no broken requirements.
- All 192 automated tests passed in that environment.
- The application launched from that environment with a new database, and manual browser verification confirmed the prioritized queue, recurring issue detection, status updates, note persistence after a browser refresh and ticket isolation.

Transitive dependencies are not locked, so later installations may resolve different versions of them. macOS, Linux and other Python versions have not been tested locally, and installation from a fresh local clone of the repository has not yet been verified.

### Hosted deployment

The application is deployed to Streamlit Community Cloud from the `main` branch of this repository, using Python 3.12 and `app.py`.

I verified the public deployment manually and read-only, in an incognito browser window:

- the repository and the deployed application are publicly accessible;
- the baseline dashboard metrics are correct;
- the queue is prioritized as expected;
- recurring issue detection shows the expected group;
- the ticket detail interface works.

These hosted checks were manual and deliberately read-only, to keep the shared demonstration data clean. Hosted status changes, notes and their persistence have not been tested on the deployment, and the automated test suite does not run there. Persistence and ticket isolation were verified locally, as described above.

Testing covers the supplied scenario and targeted synthetic cases. It is not exhaustive, and the application is not production-ready.

## Known Limitations

- **Keyword-based interpretation.** Ticket text is read with conservative keyword and sentence rules, not natural language understanding. Reworded or ambiguous statements may be missed or need human review.
- **Customer identity.** Customers are matched by name (ignoring case and extra spaces). Two customers with the same name would be treated as one; one customer with differently spelled names would be treated as two.
- **SQLite durability.** Changes persist across browser refreshes and local restarts using the same database file. On a hosted platform such as Streamlit Community Cloud, the local file may be lost when the app restarts or is redeployed, so persistence there is not guaranteed.
- **Fixed scenario date.** Deadlines are calculated for October 5, 2026, not the current date.
- **Business calendar.** Business days exclude weekends only; holidays are not considered.
- **Reply history.** Reply deadlines use only the latest recorded reply; earlier unanswered messages are not visible in the data.
- **Commitment dates.** Month and day commitments (for example, "by Sep 26") are assumed to fall in the scenario year.
- **Append-only notes.** A note added to the wrong ticket cannot be edited or moved; it can only be followed by a clarifying note.
- **Shared application state.** The application has no authentication, user attribution or per-user database isolation. Visitors to the same hosted application instance may share the same editable ticket statuses and internal notes. The application is intended as a demonstration using fictional data, not as a production multi-user support system.

## Future Improvements

These are suggestions, not implemented functionality, in rough order of operational value:

1. **Durable hosted storage.** Move workflow records to a managed database so status changes and notes survive cloud restarts and redeployments.
2. **Stable customer identifiers.** Use a customer ID instead of names, improving related-contact detection and recurring issue counts.
3. **Users and audit history.** Add sign-in, a status-change history and note attribution, so teams can see who changed what and when.
4. **Live date and business calendar.** Calculate deadlines from the current date with a configurable holiday calendar, for day-to-day use beyond the assessment scenario.
5. **Maintained symptom taxonomy.** Let product and engineering teams maintain symptom categories and keywords, reducing missed or misread reports.
