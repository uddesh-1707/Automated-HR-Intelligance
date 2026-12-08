# CLAUDE.md

Guidance for Claude Code (and humans) working in this repository. **Keep this file current:** when a feature, convention or known bug changes, update the matching section in the same change.

## What this project is

PeopleFlow / "HRMS Automated Intelligence" is a digital HRMS. It started as a recruitment MVP and is being extended into the full system described in `Digital_HRMS_Project_Proposal_Real_Time_Problems_and_Solutions.pdf`. The long-term design is **multi-agent**: a supervisor agent routes requests to specialist agents (recruitment, people, attendance and leave, payroll, and so on). Those agents call the **same service functions** the REST API uses. Every write an agent proposes must be approved by a person before it is applied.

## Stack and layout

- **Backend:** FastAPI + Pydantic v2 + PyMongo (synchronous) + MongoDB, in `backend/app`.
  - `api/v1/*.py`: thin routers (auth, roles, HTTP status only).
  - `services/*.py`: all business logic. Agents and scripts call these too.
  - `schemas/*.py`: Pydantic request and response models.
  - `models/__init__.py`: collection-name constants and `create_indexes()`.
  - `security.py`: password hashing, JWT, and role helpers such as `can_view_compensation`.
  - `api/deps.py`: `CurrentUser` (any signed-in user), `AdminUser`, `HRUser` (admin + recruiter), `EmployeeUser` (employee self-service).
- **Frontend:** React 18 + Vite 6 + React Router 7 (imported from `react-router-dom`), Vitest 5 (needs Node ≥ 22.12), plain CSS dark theme (`frontend/src/styles.css` → `frontend/src/styles/*.css`), in `frontend/src`.
  - `pages/`, `components/`
  - `services/api.js`: `apiRequest(path, { method, body })`.
  - `context/AuthContext.jsx`: `useAuth()`.
  - `components/Toast.jsx`: `useToast()`.
- **Database:** `peopleflow` on `mongodb://localhost:27017` (the MongoDB service runs locally). Configuration comes from the repo-root `.env`. **Never print or commit its secret values.**
- **`JWT_SECRET_KEY` is required** (32+ characters). The backend refuses to start without it. Tests set their own value in `tests/conftest.py`.

## Commands (Windows, Git Bash paths)

```bash
# Backend (from backend/)
./.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider            # tests (mongomock, no real DB)
./.venv/Scripts/python.exe -m uvicorn app.main:app --port 8000          # API + docs at http://localhost:8000/docs
# --reload does NOT reliably detect edits in this OneDrive folder: restart the server after backend changes.
./.venv/Scripts/python.exe -m scripts.seed_employees                    # demo departments + 15 employees (idempotent)
./.venv/Scripts/python.exe -m scripts.seed_attendance                   # national holidays + demo attendance since last month (idempotent)
./.venv/Scripts/python.exe -m scripts.seed_payroll                      # demo payroll details (state, PAN, bank…) for sample employees (idempotent)

# Frontend (from frontend/)
npm run dev      # http://localhost:5173 (API default http://localhost:8000/api/v1)
npm test         # vitest
npm run build
```

**Docker (full stack at http://localhost:8080):** copy `.env.example` to `.env`, set `JWT_SECRET_KEY` (and `BOOTSTRAP_ADMIN_*`), then `docker compose up --build`. nginx serves the app and proxies `/api` (including the notifications WebSocket) to the backend. Compose sets `MONGODB_URI`, `FRONTEND_ORIGIN` and `API_PUBLIC_URL` for the containers. **CI:** `.github/workflows/ci.yml` runs backend tests, frontend tests and build, and builds both images.

If a port is already taken, a dev server from an earlier session is probably still running. Its file watcher may be stale, so stop it and start it again. Stopping `npm run dev` can leave its `vite.js` child process holding port 5173; stop that process too.

**End-to-end smoke tests without touching real data:**
1. Start a second backend on another port with `MONGODB_DATABASE=peopleflow_smoke` and `BOOTSTRAP_ADMIN_EMAIL` / `BOOTSTRAP_ADMIN_PASSWORD` set as environment variables (they take priority over `.env`).
2. Seed it with the scripts above (same `MONGODB_DATABASE`).
3. Drive the API over HTTP.
4. Stop that backend and drop `peopleflow_smoke`.

Never create test accounts in the real `peopleflow` database.

## Roles and accounts

| Role | How it is created | Can access |
|------|-------------------|------------|
| `admin` | At startup, when `BOOTSTRAP_ADMIN_EMAIL` and `BOOTSTRAP_ADMIN_PASSWORD` (12+ characters) are both set in `.env` | Everything, including salaries |
| `recruiter` | **Invite-only.** An admin creates an invitation on the Team access page (`POST /auth/invites`), which gives a one-time link (`/signup?invite=…&email=…`, valid `HR_INVITE_EXPIRY_DAYS`, default 7). Signup with "I'm on the HR team" (`account_type: "hr"`, the API default) needs that `invite_token` and the invited email; anything else is 403. The link is emailed when email is set up and always shown once to copy. Only a hash of the token is stored (`hr_invites`). | All HR screens except salaries, payroll and leave decisions (they see leave requests and can cancel pending ones) |
| `employee` | For a current employee record with no account yet, and **only with proof that the work email is theirs**: (1) an **HR invitation** from the employee's page (`POST /employees/{id}/invite`, link `/signup?invite=…&email=…&type=employee`, emailed and shown once; signup with `account_type: "employee"` + `invite_token`), or (2) **email verification**: `POST /auth/signup/verify-email` stores the request in `signup_verifications` and emails `/verify-email?token=…` (valid `SIGNUP_VERIFICATION_EXPIRY_HOURS`, default 24); `POST /auth/signup/verify-email/confirm` creates the account. The reply never says whether the email is in the directory. Employee signup without an invite is 403. The account is linked both ways (`users.employee_id` and `employees.user_id`) in `services/employee_accounts.py`. | Only `/api/v1/me/*`: their own profile and own salary (they can edit their phone number), their own attendance (check in, check out, monthly calendar) their own leave (balances, apply, cancel) and their own **finalized** payslips (view, PDF download). **Managers** (employees with direct reports) can also approve or reject their direct reports' leave through `/me/leave/team-requests`. |

- When an employee is exited, their account gets `disabled: True`. Login then returns 403 and existing tokens return 401.
- The frontend picks the layout by role in `App.jsx`: `EmployeeLayout` + `MyProfilePage` for employees, `AppLayout` for HR. HR paths redirect employees back to `/`.
- **Every HR endpoint must use `HRUser` (or `AdminUser`), never bare `CurrentUser`.** Employees hold valid tokens too.

## Conventions (follow these for every new module)

1. **Layering:** routers call services. Services never import from `app.api`. Put shared role rules in `app/security.py`.
2. **Declare static routes before `/{id}` routes** in a router.
3. **PATCH is partial:** use `model_dump(exclude_unset=True)`. The frontend sends only the fields that changed.
4. **Dates** are stored as ISO `YYYY-MM-DD` strings. Timestamps are UTC `datetime`.
5. **Human-readable codes** (for example `EMP-0001`) come from the atomic `counters` collection (`find_one_and_update` with upsert).
6. **No hard deletes for people data.** Use a status change instead, such as employee `exited`. Block deletes that would leave references dangling (return 409).
7. **Auditing:**
   - Write `audit_logs` entries for create, update, exit and delete.
   - Write per-field change history (for example `employee_history`) for tracked records.
8. **Access control:**
   - HR endpoints use `HRUser`.
   - Salary and compensation are **admin-only**. Hide them from responses and history for anyone else, and return 403 when anyone else tries to write them.
9. **Lists:**
   - Server-side pagination (`page`, `page_size` ≤ 100).
   - Batched lookups, never one query per row.
   - Wrap search input in `re.escape`.
10. **Errors:**
    - 404 when a record is missing.
    - 409 for conflicts or a wrong state.
    - 422 for rule violations.
    - Messages must be readable by HR users.
11. **Tests are required.** Each module gets a backend test file (`backend/tests/test_<module>.py`, using the `client`/`admin_headers` fixtures) plus at least one Vitest test for its main page.
12. **Time zone:** the business runs on **IST (UTC+05:30, fixed, no daylight saving)**.
    - Store instants in UTC.
    - Decide "which day" in IST (`app.services.attendance.IST` / `today_ist()`).
    - Return IST `HH:MM` strings for display.
    - In the frontend, use `todayIst()` from `services/attendanceOptions.js`, never the browser's own date.
    - Tests pin time by monkeypatching the service's `_now`.
13. **Notifications:** tell people about events with `app.services.notifications.notify(db, user_ids, type, title, body, link)` **after** the change is saved. It never raises. Recipient helpers: `hr_user_ids(db, roles=...)`, `user_id_for_employee(db, employee_id)`. Never put sensitive data (salary, identity or bank document details) in a notification that a recruiter could receive.
14. **Background jobs:** add a `Job(name, every, run)` to `JOBS` in `app/services/scheduler.py`. Jobs run in a worker thread, are claimed in MongoDB (`scheduler_jobs`) so only one process runs each, and must be idempotent. Tests call job functions directly; the loop never runs in tests.
15. **UI:** reuse the existing classes (`page-heading`, `panel`, `metric-grid`, `list-panel`, `table-wrap`, `badge`, `form-grid`, `detail-grid`, `side-card`, `metadata`, `bar-list` via `components/BarList.jsx`). CSS lives in `frontend/src/styles/` (`styles.css` only imports it): colours, fonts and motion are tokens in `base.css`, so use `var(--…)` and never hard-code colours. Add new module CSS at the end of `features.css` under a `/* <Module> */` comment; breakpoints go in `responsive.css`. Status badges get their colour from a tone group in `components.css` (`--tone`: positive, warning, negative, info, muted): add a new status class to the right group.

## Feature status (proposal's 11 features)

The plan for finishing the features and the specialist agents, phase by phase, is in `docs/MULTI_AGENT_HRMS_PLAN.md`. Each finished phase gets `docs/phases/PHASE_<n>.md` (what changed, how to test it by hand); the run/test workflow and how the agents work are in `docs/RUN_AND_TEST.md`. Keep both current. It also records which parts of `TECHNICAL_DOCUMENTATION.md` are adopted, changed or dropped.

| # | Feature | Status | Where |
|---|---------|--------|-------|
| 1 | Employee management | **Done.** Directory, departments, profiles, managers, exit, change history, admin-only salary. | `api/v1/employees.py`, `services/employees.py`, `pages/Employees*.jsx` |
| 2 | Recruitment and onboarding | Recruitment done (jobs, applications, interviews, evaluations, email drafts). Offers and onboarding **not started.** | `recruitment.py`, `interviews.py`, … |
| 3 | Attendance | **Done.** Web check-in/check-out (no biometric devices). Late, half-day and absent rules (admin-editable, default 9:30 start, Monday–Friday). Holiday calendar. HR daily register and monthly summary. HR corrections with a reason (audited). LOP and paid days for payroll. | `api/v1/attendance.py`, `services/attendance.py`, `api/v1/self_service.py`, `pages/AttendancePage.jsx`, `pages/EmployeeAttendancePage.jsx`, `pages/MyAttendancePage.jsx`, `components/AttendanceCalendar.jsx` |
| 4 | Leave management | **Done.** Indian default types (CL 12, SL 12, EL 15, ML 182 calendar days, LWP unlimited and unpaid), admin-editable. Pro-rated yearly balances and HR adjustments. Employee applies with a live day count; the direct manager or an administrator approves or rejects (rejecting needs a note; nobody decides their own request; recruiters can't decide); cancellation rules. Approved leave shows in attendance (`on_leave` / `half_day_leave`): paid leave is not LOP, unpaid leave is. | `api/v1/leave.py`, `services/leave.py`, `api/v1/self_service.py`, `pages/LeavePage.jsx`, `pages/MyLeavePage.jsx`, `components/LeaveTables.jsx` |
| 5 | Payroll (PF, tax, payslip PDF) | **Done (admin-only).** Indian rules: salary structure from CTC, PF, ESI, professional tax by state, TDS (new and old regime). Monthly runs (draft → finalized) from attendance paid days, warnings to acknowledge, CSV export, payslip PDF. Employees see finalized payslips. See "Payroll rules" below. | `api/v1/payroll.py`, `services/payroll.py`, `services/payroll_rules.py`, `services/payslip_pdf.py`, `pages/PayrollPage.jsx`, `pages/MyPayslipsPage.jsx`, `components/PayrollProfilePanel.jsx` |
| 6 | Performance | Not started | — |
| 7 | Employee self-service | **Mostly done.** Employee signup and sign-in, own profile and salary, edit own phone, own attendance, own leave, team leave approvals for managers, own payslips, own documents and policy acknowledgements. Next: performance and notifications. | `api/v1/self_service.py`, `pages/MyProfilePage.jsx`, `components/EmployeeLayout.jsx` |
| 8 | Document management | **Done.** Employee documents with types, verification (pending/verified/rejected), versions, archive and expiry dates; sensitive types (ID, PAN, bank) admin-only on the HR side. Company policies with employee acknowledgements. Files are on local disk (`DOCUMENT_STORAGE_DIR`), not cloud storage yet; no expiry reminders yet. | `api/v1/documents.py`, `services/documents.py`, `api/v1/self_service.py`, `pages/DocumentsPage.jsx`, `components/EmployeeDocumentsPanel.jsx`, `components/DocumentWidgets.jsx` |
| 9 | HR dashboard and analytics | Partial (recruitment dashboard; `/employees/summary`) | `DashboardPage.jsx` |
| 10 | AI resume screening | Done (parsing, semantic matching, shortlisting) | `services/resume_parser.py`, `semantic_matching.py` |
| 11 | AI HR chatbot / multi-agent | **Specialists done (Phase 1).** HR assistant for every role: a supervisor hands each message to a specialist (Time, People, Payroll, Documents, Recruitment for HR, General) that uses only its own role-filtered tools over existing services; writes only as proposals the person confirms; rules path without an LLM and tool calling with one; conversations and run traces record the specialist; routing evaluation set (`tests/agent_eval/`). The older Recruitment assistant still works. Next: policy RAG (Phase 2). | `services/agent/`, `api/v1/agent.py`, `components/AgentChat.jsx`, `pages/AssistantPage.jsx`, `services/recruitment_agent.py` |

## Known open issues (fix when touching nearby code)

- Resume scoring (`ats_score` and the shortlist assessment) uses parsed resume values, not what the applicant typed on the form. The candidate record keeps the applicant's values.
- Leave notifications are in-app only (bell + live push), not email yet. SMTP is available in `services/email_notifications.py`.
- Live push reaches connections on the same API process only; other processes pick notifications up on the bell's 60-second poll.
- Leave carry-forward is done by hand: HR adds an adjustment at the start of the year. The "sandwich rule" (counting a weekend between two leave days) is not applied.
- **Payroll tax rules are FY 2025-26 (Budget 2025).** Check them against the current Budget before finalizing FY 2026-27 months; they are editable only through `PATCH /payroll/settings` (the UI shows them read-only).
- Payroll does not yet do: full and final settlement (leave encashment, gratuity, notice recovery), arrears, bonuses or reimbursements, Form 16, PF/ESI challan files, surcharge marginal relief, women's PT exemptions, or a bank transfer file.
- Deleting an application or job leaves its Zoom meetings and Pinecone vectors behind. A meeting invalidation that fails is not retried.
- Cancelling an interview sends no email. An attachment left out of an email is not recorded. The email idempotency key skips a reschedule back to an earlier time (A → B → A).
- Shortlist rows go stale after a candidate is hired or rejected; rerunning matching overwrites HR's edits to the candidate. The LLM's "quote from the resume" check can be gamed by text in the resume.
- A public application updates the existing candidate record before the application itself is saved.
- The recruitment helpers used by both assistants (`services/agent_tools.py`, `services/agent/recruitment_tools.py`) import from `app.api.v1.interview_workflow` and `app.api.v1.recruitment`, against convention 1. Move the job resolver, `create_job` and `run_shortlisting` into services.
- The `/security-review` skill needs a git remote (`origin/HEAD`). It fails in this repository until one is added.

## Attendance rules (reference)

- **One record per employee per day** (`attendance` collection, unique on `employee_id` + `date`). The day's status is **worked out when it is read**, from the record and the current settings (`settings` collection, `_id: "attendance"`).
- **Status from worked hours:**
  - at least the full-day hours (default 8 h): **present**;
  - at least the half-day hours (default 4 h): **half day**;
  - less than that: **absent**.
- **Late:** checking in after the start time plus the grace period, on a working day.
- **Days without a complete record:**
  - checked in but no check-out on a past day: **incomplete**, flagged for HR and not counted as LOP;
  - no record at all on a past working day: **absent**.
- **Loss of pay (LOP)** = absent days + 0.5 × half days. **Paid days** = days employed in the month − LOP. Future days count as paid until they happen.
- **HR corrections:**
  - `PUT /attendance/employees/{id}/days/{date}` with times and/or a status, and a reason.
  - Future dates and dates outside employment are refused.
  - Only the times that are sent are changed: a status-only correction keeps the recorded punches.
  - Each correction is written to the `audit_logs` collection with before and after values.
- **Finalized months are locked.** Once a payroll run for a month is finalized, attendance corrections, holiday changes, applying for leave, approving leave and cancelling approved leave that touch that month return 409 (`attendance.ensure_month_open`).
- **Relieved:** when an exit is recorded with a future exit date, days after the exit was recorded with no attendance record show `relieved` (paid notice period, not LOP) instead of `absent`.
- **Holidays:** `holidays` collection, one per date. The seed adds Republic Day, Independence Day and Gandhi Jayanti. HR adds state and festival holidays.
- **Approved leave** overrides the day:
  - Full-day leave shows `on_leave`. LOP is 0 if the leave is paid and 1 if unpaid. Check-in is refused, and so are HR corrections: cancel the leave first.
  - Half-day leave shows `half_day_leave`. The other half must still be worked (at least the half-day hours); if it isn't, that half costs 0.5 LOP.
- **Leave snapshot:** each leave request stores `paid` and `covered` (each date and how much of it the leave covers) **when it is applied for**. Attendance uses that snapshot, so later edits to the leave type or the holiday calendar never change leave that already exists.
- **Not supported yet:** night shifts that run past midnight, alternate Saturdays, and employees requesting corrections themselves.

## Payroll rules (reference)

- **Who:** every payroll endpoint is `AdminUser` (salary is admin-only). Employees use `/me/payslips` (finalized only, their own). Recruiters get 403.
- **Settings** (`settings` collection, `_id: "payroll"`): company name and address (printed on payslips), Basic 50% of monthly CTC (Labour Codes: wages ≥ 50%), HRA 40% of Basic, PF 12% on Basic up to the ₹15,000 ceiling, ESI 0.75% / 3.25% when monthly gross ≤ ₹21,000, professional-tax slabs per state (MH, KA, TS, WB, GJ; DL, HR, UP, RJ have none), and the two income-tax regimes. A PT state that employees still use can't be removed (422).
- **Structure:** monthly CTC = annual ÷ 12; employer PF and employer ESI come out of CTC; gross = Basic + HRA + special allowance (the balance).
- **Per-employee payroll profile** (`employees.payroll`): tax regime, PT state, PF applies, PAN, UAN, bank account, IFSC, old-regime deductions, and an **opening balance** (gross and TDS paid outside this system in a financial year). Changes go to `employee_history` as field `payroll` (admin-only, PAN/UAN/bank masked to the last 4); the audit log stores field names only.
- **A month:** every component is pro-rated by `paid_days ÷ calendar days` from attendance. ESI rounds up. PT has a February amount for MH and KA.
- **TDS:** project the financial year (April–March) = finalized payslips so far + opening balance (or, if there is none, earlier months *assumed* paid in full with no TDS, with a warning) + this month + full months left. Tax the projection, subtract TDS already deducted, divide by the months left. If the person has an exit date this year, nothing is projected past it and the exit month collects the rest.
- **Runs** (`payroll_runs`, unique month; `payslips` unique on run + employee):
  - Created as a **draft** for the current or a past month. Can be recalculated or deleted. Payslip ids stay stable across recalculations.
  - **Finalize** only after the month has ended, in month order within a financial year, with warnings acknowledged. Finalize **recalculates first**: if anything changed, it saves the new figures and returns 409 so the admin reviews them. Finalizing also recalculates later drafts of the year.
  - A month can't be created once a later month of the same financial year is finalized (use the opening balance).
  - Recalculate, delete and finalize **claim** the run atomically (`busy_since`, expires after 5 minutes), so they can't interleave.
  - Skipped (listed on the run): no salary, or salary not in INR.
- **Outputs:** payslip PDF (PyMuPDF HTML, values escaped; bank account masked), CSV export (formula-injection safe; audited because it contains bank details).

## Notifications and background jobs (reference)

- **Notifications** (`notifications` collection, kept 90 days by a TTL index): `GET /notifications`, `GET /notifications/unread-count`, `POST /notifications/read-all`, `POST /notifications/{id}/read` (own only, 404 otherwise). Every role uses them.
- **Live push:** WebSocket `/api/v1/notifications/stream`. The client sends `{"type": "auth", "token": ...}` as the first message (never in the URL), within 10 seconds. Connections from another site's `Origin` and from disabled accounts are refused (close code 1008). The server closes the connection when the token expires; the bell reconnects with backoff and also polls every 60 seconds.
- **Who is told what:**
  - Leave applied: the employee's manager (if they have an account), otherwise administrators.
  - Leave approved, rejected or cancelled by someone else: the employee.
  - A document expires within 30 days (once per document and expiry date): the employee and HR. Identity and bank documents go to administrators only.
  - An interview plan confirmation was interrupted: the HR user who confirmed it.
- **Background jobs** (`app/services/scheduler.py`, started in `main.py` lifespan, off with `SCHEDULER_ENABLED=false`):
  - `reset_stuck_records` (every 5 min): emails left in `sending` for 15+ minutes become `unknown` (never `sent`, never retried automatically, as for an ambiguous SMTP failure). Plan confirmations left in `confirming` for 2+ hours become `failed` (a long confirmation is never cut short); HR prepares the plan again (people already booked are skipped). Both are audited.
  - `document_expiry_reminders` (every 6 h): see above. A document's `expiry_reminder_for` records the date it was reminded for; if only some audiences were reached, `expiry_reminder_retry` lists the rest and the next run retries them.
  - `expire_meetings` (every 5 min): retires interview meeting links past `MEETING_LINK_EXPIRY_HOURS` (moved off `GET /interviews`).

## HR assistant (supervisor and specialists, reference)

- **Endpoints** (`/agent`, `CurrentUser`: every role, each tool declares its roles): `POST /chat {message, conversation_id?}`, `GET /conversations`, `GET /conversations/{id}` (own only, 404 otherwise), `GET /actions?status=`, `PATCH /actions/{id}` (edit an open proposal of an editable tool: only the fields sent change), `POST /actions/{id}/confirm`, `POST /actions/{id}/cancel`. `AGENT_CHAT_ENABLED=false` turns chat off (503).
- **Specialists** (`services/agent/specialists.py`): Time (leave + attendance), People, Payroll, Documents, Recruitment (admin and recruiter only; tools in `recruitment_tools.py`), General (greetings, notifications, unrouted; every tool the person may use). Each turn runs with **only the specialist's tools** plus notifications (`Turn.tool` refuses others). A specialist the person may not use is answered by General without the LLM. Interview scheduling (`prepare_interview_schedule`) saves a plan, books nothing and comes back in `plans`; HR confirms it with the plan endpoints. `POST /recruitment/assistant` (the older Recruitment assistant) still works and shares helpers with the specialist.
- **Evaluation:** `tests/agent_eval/` (287 cases: role, message, expected specialist and first tool) runs on the rules path in the normal test run and fails below 95% routing / 90% tool. Add a failing real phrasing to the set before changing the rules; never change an expectation to make it pass. Report: `pytest tests/agent_eval -s`.
- **Tools** (`services/agent/tools.py`): each wraps an existing service function, has a Pydantic args model with `extra="forbid"`, and never takes an employee or user id: identity is the signed-in user. Roles are checked when tools are offered and again when they run. No salary, bank or identity data in any tool result (replies can reach an external LLM).
- **Writes** (`actions.py`): a write tool may have a `guard` (the person's own message must ask for it; the model's words don't count) and a `prepare` (resolve hints to ids before storing). It only stores a proposal in `agent_actions` (expires after 30 minutes) with a readable summary. Only the proposer can confirm; confirm claims it atomically (`proposed` → `executing`), re-reads the account (disabled or role changed → refused), re-validates the stored args and runs the same service function once. Audited as `agent_action_executed` / `agent_action_failed` (field names only). The `agent_actions_sweep` job expires old proposals and fails ones stuck in `executing` (never retried).
- **Editable proposals (job drafts only):** a tool with an `edit` hook (`Tool.editable`) shows its `args` on the card and accepts `PATCH /agent/actions/{id}`: proposer only, still `proposed`, unknown fields 422, the merged args re-validated, the summary rebuilt, the expiry restarted; guard and prepare do not run again; the update is conditional on the stored hash (no race with confirm or another edit); audited as `agent_action_edited` (field names only).
- **Job drafts** (`create_job_draft`): HR names the job and any details ("with 3-5 years, skills: …, in the Finance team, deadline 15 Jan"; parsed in `rules._job_details`, or passed by the LLM). `prepare_job_draft` refuses a title that exists (409) and fills every empty field from `services/job_suggestions.py`: the AI model (when set up) writes description, responsibilities, required/preferred skills, experience and picks an existing department (JSON only, validated and length-capped; only the title, HR's details and department names are sent, as data); code sets the deadline (30 days ahead, 23:59 IST) and time zone (Asia/Kolkata). HR's own values are never replaced; a suggested experience bound that contradicts HR's is dropped. A missing or failing model never blocks the draft. Suggested fields are listed in `args.assumed` and marked on the card. **Follow-up questions** (`agent/job_interview.py`): for each field still missing the assistant asks one question (department, description, responsibilities, required skills, preferred skills, minimum experience, deadline; the deadline also when only suggested); the next message in that conversation is the answer, read in `supervisor.chat` before routing and before any LLM, saved with `actions.edit` (validated, audited); "skip", "keep" (deadline), "cancel"; unusable answers are asked again; a message ending in "?" is answered normally. The open question is stored on the proposal (`awaiting`, returned in the API; `asked`); a card edit clears it. No maximum experience or time zone in the draft, the card or the Edit form (the API keeps both; the time zone defaults to Asia/Kolkata). The card has Accept (confirm), Edit (inline form, PATCH) and Reject (cancel). New jobs are created only here: the Recruitment page has no create form, only Edit details on draft and published jobs.
- **Supervisor** (`supervisor.py`, rules in `rules.py`): routes by keywords found before any reason (for someone outside HR a recruitment word decides only when no other area matches) (`because`, `due to`, `as`, `reason:`); the leave type and dates also come only from that part; follow-ups keep the conversation's domain. With no LLM it answers with rules (dates like `2026-12-10`, `12 Dec`, `tomorrow`; types by code or name). With an LLM it uses tool calling (4 rounds max, one change per turn, tool results marked as data); on provider errors it falls back to rules. The word "as" also starts a reason, so rules that need text after it ("mark <ref> as offer") read it back from the full message.
- **Limits:** 20 chats a minute per user (per process, 429), at most 8 tool calls per reply. Free text written by other people (leave reasons, notes, notification bodies, resume content and excerpts, interview evaluation notes: `LLM_HIDDEN_KEYS`) is removed from what the LLM sees.
- **Storage:** `agent_conversations` (text only, last 100 messages, `specialist` on the conversation and each reply; deleted after 90 idle days), `agent_actions` (deleted after 90 days; the audit log keeps the record), `agent_runs` (tool names, status, timings and `specialist`, no results; 90-day TTL).
- **UI:** floating ✦ launcher in `EmployeeLayout`; HR page `/assistant` (nav "HR assistant"). Each answer is labelled with its specialist. Action cards with Confirm / Cancel (job drafts: Accept / Edit / Reject with every field shown); interview plans use the Recruitment assistant's card (`ToolResult`) with Confirm plan and book.

## Changelog

- **2026-12-08:** Phase 1 of the plan (specialists). Details and manual test steps: `docs/phases/PHASE_1.md`.
  - HR assistant: supervisor → specialists (Time, People, Payroll, Documents, Recruitment, General), each with only its own tools; rules moved to `agent/rules.py`; `Tool` contract in `agent/base.py`; `Turn` in `agent/turn.py`.
  - Recruitment answered in the HR assistant (HR only): 11 tools on the `Tool` contract; stage changes, job drafts, shortlists and email drafts are proposals; scheduling returns a plan (`plans` in the chat reply) shown with the existing plan card. The older Recruitment assistant keeps working and shares the helpers.
  - Conversations and run traces record the specialist; the chat labels each answer.
  - Routing evaluation `tests/agent_eval/` (285 cases): 95.6% routing before the rule fixes, 100% after (tuned against the set).
  - Reviewed with the `code-review` skill (6 important, 2 nits; all verified, 7 fixed with regression tests): job hints must name the job and shortlist proposals store the job id (`Tool.prepare`); questions about shortlists never propose one; scheduling uses HR's own message, one plan per reply (`Tool.uses_message`); resume text, match excerpts and interview notes are kept from the LLM; "reject <application ref>" routes to Recruitment; narrower recruitment keywords; changes need HR's own words (`Tool.guard`).
  - Fixed: candidate search by name listed every applicant when there was a single job (both assistants); leave status questions, "cancel <ref> because …", "open job postings", "mark <ref> as offer" and other phrasings from the evaluation; a Phase 0 test that broke once its pinned date was a day old (mongomock applies TTL against the real clock).
  - One assertion in `test_agent.py` changed: it checked the "use the Recruitment assistant" pointer this phase removes.
  - Checked with an HTTP smoke test against `peopleflow_smoke` (18/18, rules path).
  - Hiring summary reply reworded after manual testing: stages in plain words in pipeline order, the jobs counted by status ("4 jobs, 1 draft, 3 closed"), interviews and undelivered emails on their own line (`rules._hiring_summary_text`; the tool returns `jobs_by_status`).
  - Jobs could not be edited after saving (found in manual testing: a title-only draft from the assistant could never be published). The Recruitment page now has **Edit details** on draft and published jobs (PATCH with only the changed fields); Shortlist resumes is disabled for a job with no applications.
  - Job postings are drafted by the HR assistant (asked by the user after manual testing): every field is suggested (AI model for the text, code for deadline and time zone), the reply asks about what is missing, and HR accepts, edits or rejects one card (`PATCH /agent/actions/{id}`, `Tool.edit`). The create form was removed from the Recruitment page. Designed with the ECC `code-architect` agent.
  - Reviewed with the `code-review` skill (4 important, 3 nits; verified): fixed a suggested experience bound contradicting HR's ("8+ years" failed the draft), employees' leave requests that mention a job or application being refused as recruitment (2 new evaluation cases, 287 total), "hiring summary for this week" asking which job when there are several, and cards offering Accept again after the server failed the action. Kept by decision: no create form on the Recruitment page (with chat off, jobs can only be created through the API). The layering nit is the known issue above.
  - The HR assistant asks follow-up questions for a job draft's missing fields, one at a time, and fills the draft from the answers (`agent/job_interview.py`); the card moves to the newest reply. Maximum experience and Timezone removed from the job fields (asked by the user). HTTP smoke test 9/9 on `peopleflow_smoke`.
  - After testing the AI path (Groq): suggested and edited preferred skills drop any that are already required; a job draft makes one model call fewer (the follow-up question is the assistant's own, so the closing model round was dropped); the chat says it is drafting a job posting, and "Still working…" after 8 seconds.
  - Tests: backend 255, frontend 62.

- **2026-12-07:** Phase 0 of the plan (close open risks). Details and manual test steps: `docs/phases/PHASE_0.md`; run/test workflow: `docs/RUN_AND_TEST.md`.
  - Employee signup needs proof of the work email: an HR invitation from the employee's page, or email verification (`signup_verifications`, TTL). Same reply for any email; 60-second resend cooldown. `has_account` on employee records.
  - Leave decisions: administrators or the direct manager only; nobody decides their own request; recruiters can't decide or cancel approved leave; `can_decide` on requests; the assistant's `decide_leave` tool is no longer offered to recruiters. Without a manager, admins are notified.
  - HR and employee invitations are emailed (`emailed`, `email_error` in the reply). `EMAIL_BACKEND=console` logs emails for local testing.
  - `/recruitment/applications` (`active_only`) and `/interviews` are paginated (`items`, `total`, `page`, `page_size`); meeting expiry moved to the `expire_meetings` job.
  - Document expiry reminders retry the audiences that were not reached.
  - `TECHNICAL_DOCUMENTATION.md` opens its stack section with a "Stack as built" table.
  - Checked with an HTTP smoke test against `peopleflow_smoke` (21/21, console email).
  - Tests: backend 221, frontend 53.
- **2026-12-07:** Design-system redesign (look modelled on asklionel.tech; no feature or API changes):
  - `styles.css` now imports `styles/base.css` (tokens), `components.css`, `shell.css`, `features.css`, `responsive.css`. The old rules and the earlier "Redesign" override block were replaced. A script checked that every class used in the JSX still has a rule; the progression-override form and HR assistant prompts got styles they never had.
  - Look: black surfaces, white type, hairline rules, square corners, one blue accent (`#2b8bff`) for the active item, links and focus. Archivo (headings, body) and Geist Mono (labels, codes, dates) are bundled from npm (`@fontsource-variable/*`, imported in `main.jsx`), with no runtime font request. The selected item (menu, tabs, chips) is inverted: white with black text. Motion uses short steps (0.16 s / 0.36 s) and is off under `prefers-reduced-motion`.
  - Badges are outlined mono labels coloured by tone groups; attendance cells and legend swatches share the same tones.
  - Charts from real counts only (`components/BarList.jsx`): the dashboard shows the share of all applications waiting for review and at the interview stage; the People page shows headcount by department from `/employees/summary`.
  - Tests: frontend 43.
  - Follow-up fixes:
    - Reloading a role-gated page (`/payroll`, `/team`, `/payslips`) no longer sends the user to `/`. `App.jsx` now waits for the saved session before building the role routes. Covered by `App.test.jsx`.
    - Dependencies upgraded to clear every `npm audit` finding (now 0): Vite 6.4.6, React Router 7 (no code change; v6 future-flag warnings gone), Vitest 5 (dev only; `clearMocks` is on by default) and `ws` through `npm audit fix`.
    - Checked end to end on a throwaway database: an admin reloading `/payroll` and `/team`, and an employee reloading `/payslips`.
    - Tests: frontend 46.

- **2026-12-07:** UI redesign (no feature or API changes):
  - `styles.css` ends with a `/* Redesign */` block that overrides the older rules: system font stack (no Google Fonts request), flat surfaces, one accent colour, readable text sizes (nothing below ~11 px), dark versions of badges and panels that still had light-theme colours, no gradient headings, card hover-lift or pulsing dots. New CSS still goes at the end under a module comment.
  - Copy reviewed with the `unslop` skill: slogans, the made-up "+18.4%" login chart, the hard-coded "MONDAY / Good morning" and the unchecked "All systems normal" status are gone; headers name what each page contains. The interview list says it reloads after each change (it never refreshed on its own).
  - Layouts: nav grouped by section, the top bar names the current page (`services/navigation.js` `pageTitle`), and Sign out is a labelled button that stays visible on small screens.
  - Tests: frontend 38.

- **2026-12-05:** Bug sweep across the codebase:
  - Reviewed with the ECC `code-reviewer` (recruitment), `python-reviewer` (HR core), `react-reviewer` and `silent-failure-hunter` agents. Every finding was verified before fixing. Context7 was used for PyMuPDF (`import pymupdf`, `FileDataError`) and MongoDB partial indexes (`$type`, not `$exists`, which matches null).
  - Backend: application processing failures are recorded as `failed` with a retry hint instead of being left `processing`; SMTP connect and login failures raise `EmailNotSent` (safe to retry, `delivery_failure_type: not_sent`) while failures during sending stay ambiguous; newlines in email subjects and recipients are blocked; damaged resumes give a readable error; reschedules save the interview before invalidating the old meeting; working hours ending at 24:00 work; the interview round index migrates to a `$type` filter; `open_jobs` counts published jobs; job PATCH is partial; the recruitment agent's search filters in the database before the limit; mandatory skills match whole words; failed scheduler jobs record `last_error` and retry in 5 minutes; signup removes the new user if linking the employee fails; exiting disables the login first; failed refreshes of later payroll drafts are logged.
  - HR core: finalized payroll months are locked (see Attendance rules); the `relieved` status; status-only corrections keep the punches; a numeric UAN is accepted; months must be 1900–2099; offer letters and contracts are admin-only documents.
  - Frontend: a 401 on a signed-in request signs the person out everywhere (`hrms:session-expired`); validation errors (422 lists) show as readable text; the notification bell stops reconnecting after the server refuses the session (1008); the attendance correction form keeps the saved values; switching month no longer shows the previous month's calendar; default dates use IST (`todayIst()`); the employee page resets its forms when another employee opens; changing an interview's application clears its round; the "On leave" card matches its filter; round ids work outside secure contexts; the resume download no longer revokes its URL too early; the leave quota input refreshes after a save.
  - Tests: backend 206, frontend 35.

- **2026-12-05:** Phase 2 agent core (feature 11):
  - HR assistant: tool registry, proposals with confirmation, supervisor (rules + LLM tool calling), conversations and traces, sweep job, chat UI for employees and HR.
  - Designed with the ECC `code-architect` agent; Context7 not needed (no new library APIs). End-to-end HTTP smoke test 21/21 against a throwaway database.
  - Reviewed with the ECC `security-reviewer` agent (rate limit, tool-call budget, other people's free text kept from the LLM, retention TTLs, safer error handling) and the `fastapi-reviewer` agent (reason splitting, dates and type words inside a reason, routing, check-out questions, over-balance previews, 29 Feb, LLM fallback after a proposal, confirm vs sweep race), all fixed with regression tests.
  - Smoke test 21/21 and a headless-browser run of the employee chat (suggest → Confirm → applied, no page errors).
  - Tests: backend 191, frontend 31.

- **2026-12-05:** Phase 1 platform foundations:
  - In-app notifications with a bell in both layouts (HR and employee), live push over an authenticated WebSocket, and polling as a fallback.
  - Leave notifications (applied, approved, rejected, cancelled).
  - Background job scheduler with no new dependency: resets stuck emails and plan confirmations; sends document expiry reminders.
  - Docker: backend and frontend images, nginx (serves the app and proxies the API and WebSocket), `docker-compose.yml`. CI workflow for GitHub Actions.
  - Checked with the ECC `code-architect` agent (design), the `fastapi-reviewer` and `security-reviewer` agents (review), and an end-to-end smoke test of the Docker stack through nginx (9/9) against a throwaway database.
  - Tests: backend 173, frontend 29.
- **2026-12-05:** Phase 0 hardening (fixes and security):
  - HR (recruiter) signup is now **invite-only**: admin Team access page, `/auth/invites` endpoints, invitation code on the signup page (filled in from the link).
  - `JWT_SECRET_KEY` is required; the random fallback is gone.
  - Leave balance adjustments are admin-only (API and UI).
  - Fixed: applications from Google Forms were processed twice; `interviews.py` was missing the `DuplicateKeyError` import (a duplicate gave 500 instead of 409); the email status endpoint never returned `delivery_failure_type`, so Retry never showed; background processing overwrote the education and experience applicants entered; the public apply endpoint was `async` but blocked the event loop.
  - Stopped committing compiled Python (`.pyc`); removed duplicate keys from `.env.example`; fixed a frontend test whose mock had no reply for the documents panel.
  - Tests: backend 154, frontend 26.

- **2026-12-04:** Added Payroll (feature 5):
  - backend module (rules as pure functions, runs, payslips, PDF, CSV), 29 API and rule tests including 7 regression tests from the code review;
  - pages: HR Payroll (runs, run detail with finalize and downloads, settings), a payroll-details panel on the employee page, and employee "My payslips"; 2 UI tests;
  - `seed_payroll` script.
  - Checked with the `code-review` skill: 6 important findings and 4 nits, all fixed (finalize could lock stale figures; recalculate, finalize and delete could interleave; a missing PT rule silently deducted 0; clearing a settings field saved 0; exit-month TDS; months could be finalized out of order; plus PDF labels, batched lookups, pagination and profile history).
  - Checked with the VS Code diagnostics MCP (clean) and an end-to-end HTTP smoke test (20/20) against a throwaway database.
  - Tests: backend 137, frontend 24.

- **2026-12-04:** Added Leave management (feature 4):
  - backend module, 17 API tests (including regression tests for the code review), 2 UI tests;
  - pages: an employee leave page with team approvals, and an HR page with requests, balances and types;
  - approved leave now flows into attendance and LOP.
  - Checked with the `code-review` skill: 8 findings, all fixed. One was a race that could over-book a balance; another was a leave-type edit changing past leave.
  - Checked with the VS Code diagnostics MCP (clean) and an end-to-end HTTP smoke test against a throwaway database.
  - Tests: backend 108, frontend 22.
- **2026-12-04:** Added Attendance (feature 3):
  - backend module, 11 API tests, 2 UI tests;
  - pages for the employee view, the HR register and summary, and the HR calendar with corrections;
  - `seed_attendance` script.
  - Tests: backend 91, frontend 20.
- **2026-12-04:** Added employee accounts:
  - signup chooses Employee or HR; employee signup is checked against the directory;
  - self-service profile at `/me/profile`;
  - exiting an employee deactivates their login.
  - **Security fix:** recruitment and interview APIs now require an HR role (they used to accept any signed-in user).
  - Tests: backend 80, frontend 18.
- **2026-12-04:** Added Employee management: backend module, 9 API tests, React pages, 2 UI tests, and the seed script. Created this file.
