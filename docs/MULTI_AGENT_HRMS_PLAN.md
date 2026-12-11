# Plan: from the current HRMS to the automated multi-agent HRMS

Status on 2026-12-10 (first written 2026-12-07). Sources: the proposal (`Digital_HRMS_Project_Proposal_Real_Time_Problems_and_Solutions.pdf`, 11 features), `TECHNICAL_DOCUMENTATION.md` (target agent design), `CLAUDE.md` (what is built), and the code in `backend/app/services/agent/`.

## 0. Progress at a glance

**Where we are:** of the proposal's 11 features, 4 are done (employees, leave, payroll, resume screening), 6 work for daily use but miss a promised part (recruitment: offers; attendance: overtime; self-service: performance pages; documents: cloud storage; analytics: all but hiring; chatbot: policy answers) and 1 is not started (performance). The multi-agent core is built and working: a supervisor that understands requests with the AI model, six specialists, handoffs, agents asking each other, split requests, and a person confirming every change. Phases 0 and 1 are done; Phase 1 grew well past its plan (see its status). Phases 2–7 are not started.

| Area | State | Notes |
|---|---|---|
| Employees, attendance, leave, payroll, documents, self-service | **In daily use** | Leave has a real approval chain (manager → skip-level → HR, escalation, delegation, overrides). Payroll is Indian rules, admin-only. Gaps: overtime, cloud storage, performance pages. |
| Recruitment (feature 2) | **Mostly done** | Jobs drafted and published from chat, AI screening, background shortlists, interview rounds, scheduling and outcomes from chat. Offers (Milestone 2), hire + onboarding (Milestone 3), candidate status page and hiring analytics (Milestone 4) done 2026-12-10. Missing: the end-to-end check (Milestone 5). |
| AI resume screening (feature 10) | **Done, needs tuning** | Parsing works on PDF/DOCX/TXT; AI insights work; semantic matching tested live with Pinecone (2026-12-10). Experience years are rarely read from real resumes (see "Next"). |
| HR assistant / multi-agent (feature 11) | **Core done** | Onboarding specialist done (Milestone 3). Missing the **Policy specialist (RAG)**, and the Performance and Analytics specialists that come with their modules. |
| Performance (6), analytics (9), overtime (part of 3) | **Not started** | Phases 3 and 5. |
| Cloud storage, compliance agent, payroll agent, MCP | **Not started** | Phases 6 and 7. |

**Priority set by the user on 2026-12-10: finish the recruitment pipeline from start to end** (section 0.1). It replaces the order below until it is done.

**Next, in order (before that decision):**
1. **Finish what is open** (S): ~~fix the resume parser findings~~ (done 2026-12-10), ~~re-match the 4 existing applications~~ (done), ~~run a code review on the matching and interview work~~ (done: 8 findings fixed), and push.
2. **Phase 2 — Policy specialist with RAG** (M): Pinecone and the embedding provider are now set up and tested, so this is the cheapest feature to finish; it completes feature 11's "ask about policies".
3. **Phase 3 — Performance** (L): completes features 6 and 7 at once.
4. **Phase 4 — Offers and onboarding** (L): completes feature 2; decide the LangGraph gate at its start.
5. Then Phase 5 (overtime + analytics), Phase 6 (payroll and compliance agents, cloud storage), Phase 7 (hardening).

**Things to improve in what exists** (from testing and CLAUDE.md "Known open issues"):
- Resume parser: fixed 2026-12-10 (experience from phrasings and job dates, 4 of 4 real resumes; slash and bracket skills). Still no OCR for scanned PDFs.
- The free Groq tier's daily budget (200,000 tokens) runs out in a day of testing; AI screening insights then fall back to rules.
- Semantic thresholds for Pinecone's model were measured on a few dozen examples; check them against real applications.
- The free Groq tier rate-limits teamwork replies (they fall back to rules); a paid tier or smaller prompts would help.
- Layering: some recruitment helpers still live in the API routers (CLAUDE.md lists which).
- Notifications are in-app only for leave; live push is per process.
- Payroll tax rules are FY 2025-26; check them before finalizing FY 2026-27.

## 0.1 Recruitment pipeline, start to end (current priority)

**Principle: automatic, with a person in the loop.** The system reads, scores, prepares, schedules, reminds and records by itself; a person approves every decision about a candidate, everything sent to a candidate and everything with pay in it (one click on a card or a screen, audited). **Triggers** connect the stages: each event prepares the next step and waits for approval, so the pipeline moves on its own and stops only where a person decides.

| Stage | System does automatically | Person approves | State |
|---|---|---|---|
| 1. Job opening | Drafts the job, asks for what is missing, closes the job when every opening is filled | Accepts the draft, publishes | Built, with openings and "every opening filled" (closing is HR's click) |
| 2. Applications | Parses, redacts, scores, sends "application received" (every intake path), flags repeat applicants | — | Built; **repeat applicants, consent and retention (DPDP), OCR: to do** |
| 3. Screening | Match %, recommendation, insights, moves strong matches to Screening (never rejects), ranks shortlists | Accepts recommendations | Built; stale shortlist rows and HR's edits being overwritten fixed (2026-12-10) |
| 4. Communication | Drafts emails; **a rejection prepares its email (trigger, done)** | Approves each email | Built, with cancellation emails; **candidate status page built** (Milestone 4, 2026-12-10): personal link in the received email, rejection shown only after HR's email |
| 5. Interviews | Finds interviewers, avoids their leave, plans slots, Zoom links; **a pass prepares the next round's plan (trigger, done)**; feedback reminders; decision summary | Confirms plans; records pass / fail | Built, with feedback reminders, the decision summary and the A→B→A fix |
| 6. Offer | Fills the offer from job and candidate, salary breakdown, PDF, expiry; last round passed → "ready for an offer" and an offer draft (trigger) | Admin sets the pay and approves; HR sends; candidate accepts or declines by link | **Built** (Milestone 2, 2026-12-10) |
| 7. Hire | Creates the employee from the candidate, links records, marks the opening filled, sends the account invitation | Confirms the hire (department, manager, invite) | **Built** (Milestone 3, 2026-12-10): pay copied from the approved offer, signed letter filed as an admin-only document, application `hired`, openings check |
| 8. Onboarding | Checklist per department, owners and due dates, reminders, progress | Task owners mark done; HR verifies documents | **Built** (Milestone 3, 2026-12-10): default and per-department templates, documents and account tasks tick themselves, reminders job, HR page, new joiner's page with uploads, manager tasks, Onboarding specialist |
| 9. Close the loop | Funnel analytics (time to hire, conversion, acceptance, source) | — | **Built** (Milestone 4, 2026-12-10): Hiring analytics page, API and assistant tool `hiring_funnel`; funnel by furthest stage reached, drop-off, time to hire and to first interview, offers, sources, per job with time to fill |

**Triggers** (`services/pipeline_triggers.py`): round passed → next round's plan (HR confirms); last round passed → "ready for an offer" (→ offer draft in Milestone 2); round failed → HR is asked (rejecting stays HR's decision); rejected → rejection email draft (HR approves); offer accepted → "confirm the hire" in Waiting for you (HR confirms; the hire creates the employee and starts the checklist, Milestone 3); every opening filled → HR is told and closes the job (drafting rejections for the remaining applicants is not built yet). HR sees everything prepared in **Waiting for you** on the Interviews page and in notifications.

**Milestones:**
1. ~~**Fill the gaps in stages 1–5 and add triggers**~~ (M). **Done 2026-12-10:** the trigger service and its triggers, "Waiting for you", rejection drafts, openings and "every opening filled", cancellation emails, feedback reminders, the decision summary (page, API and assistant), the A→B→A reschedule email, stale shortlist rows, HR's corrections surviving re-matching; "application received" already existed. Left for later in stage 2: repeat applicants, consent and retention (DPDP), OCR.
2. ~~**Offers**~~ (M). **Done 2026-12-10:** offer from the application (also drafted automatically after the last round), admin-only pay with the salary breakdown from `payroll_rules.py`, admin approval and send back, letter PDF, one-time candidate link to accept or decline, expiry job, revisions, withdrawal, resend; assistant tools `offer_status`, `prepare_offer`, `send_offer`. Filing the accepted letter in documents waits for Milestone 3 (it needs the employee record).
3. ~~**Hire → employee + onboarding**~~ (L). **Done 2026-12-10:** `POST /offers/{id}/hire` (HR) creates the employee from the candidate and the accepted offer (approved pay copied, never retyped or shown to non-admins), files the signed letter as an admin-only `OFFER_LETTER`, moves the application to hired, starts the onboarding checklist and emails a sign-up link; checklists from a default template or one per department (documents, account set-up, HR, IT and manager tasks with due dates), document and account tasks complete themselves, reminders job, HR Onboarding page with the template editor, the new joiner's page (with document uploads) and their manager's tasks; Onboarding specialist (`onboarding_status`, `missing_documents`, `complete_onboarding_task`) and Recruitment's `confirm_hire`. IT has no role of its own yet: HR ticks IT tasks.
4. ~~**Candidate status page + funnel analytics**~~ (S–M). **Done 2026-12-10:** the candidate's status page (one-time link in the "application received" email or sent by HR, 180 days, hash only; steps, booked interviews, a sent offer; never scores, notes, interviewers or pay; a rejection only after HR's rejection email was sent); hiring analytics (`GET /recruitment/analytics`, Hiring analytics page, assistant `hiring_funnel`) worked out from existing records; applications record their source.
5. **End-to-end check** (S): one smoke test from job to completed onboarding, by screens and by assistant, and a browser check.

**Decisions taken on 2026-12-10** (the user: "yes go ahead with milestone 2 with your recommendations"): administrators approve offers; candidate pages by one-time token link, no candidate login; onboarding state in MongoDB records with the scheduler, not LangGraph; manager approval for new jobs and a careers page later.

## 1. The goal, in one paragraph

An HRMS that covers the proposal's 11 features, where people can do their HR work either on screens or by asking an assistant. A **supervisor agent** understands the request and hands it to a **specialist agent** for that area (people, time, payroll, recruitment, onboarding, performance, policies, analytics). Specialists call the **same service functions as the REST API**, so the agent can never do something the screens would refuse. **Every change an agent proposes is confirmed by a person** before it runs. Background agents check for problems (expiring documents, payroll warnings, missing data) and tell the right people.

### The two source documents disagree. This plan resolves them as follows

| Topic | Proposal PDF | TECHNICAL_DOCUMENTATION.md | This plan |
|---|---|---|---|
| Scope | 11 features, including attendance, leave, documents | 8 agents, including Learning, Engagement, Compliance | The **proposal's 11 features are the scope**. Agents from the technical document are kept where they serve those features. |
| Database | MongoDB | PostgreSQL + pgvector, Redis | **MongoDB stays** (built, tested, matches the proposal). |
| Agent framework | not specified | LangGraph + LangChain | **Keep the in-house agent core.** Adopt LangGraph only if the gate in section 5 is met. |
| Vector store | not specified | Qdrant / Chroma | **Pinecone** (already configured for resumes), separate namespace for policies. |
| Backend | Node/Express | FastAPI | **FastAPI stays.** |
| Storage | Cloudinary | not specified | Storage interface with local disk (today) and an S3-compatible driver. |
| Agent writes | not specified | agents execute actions directly | **Proposals confirmed by a person** (already built; keep it). |
| Predictions (attrition, success, LSTM forecasts) | "attrition reports" | ML models | **Computed reports now** (attrition rate, trends). Models only once there are 2+ years of real history. |
| Sentiment analysis of Slack/email | not in scope | Engagement agent | **Not built.** Reading employees' messages to score mood is a privacy and trust problem. |

## 2. Where the project stands

### 2.1 Features against what the proposal promises

| # | Feature | Proposal's promised solution | Built | Still missing |
|---|---|---|---|---|
| 1 | Employee management | Central database, profile, department, salary, documents, search | Done | — |
| 2 | Recruitment | Job postings, candidate portal, pipeline, status tracking, **offer generation** | Jobs, public apply page, pipeline, interviews, evaluations, emails; from the assistant: job drafts and publishing, interview rounds, scheduling, outcomes; background shortlists | Offers, onboarding and the candidate status page done 2026-12-10 (Milestones 2–4); still missing: a careers page listing every open job |
| 3 | Attendance | Check-in/out, work hours, **overtime and attendance reports** | Check-in/out, hours, late/half-day/absent, holidays, corrections, LOP | **Overtime**, exportable attendance reports |
| 4 | Leave | Requests, approval workflow, balance, holiday calendar | Done, with approval chains, escalation, delegation and HR overrides (2026-12-09) | Carry-forward is manual; sandwich rule; email notices |
| 5 | Payroll | Automatic payroll, tax/PF, payslip PDF | Done (Indian rules, runs, PDF, CSV) | Full and final settlement, Form 16, PF/ESI challans, bank file; check FY 2026-27 tax rules |
| 6 | Performance | KPI tracking, quarterly reviews, ratings, goals, analytics | **Nothing** | Everything |
| 7 | Self-service | Payslips, apply leave, update profile, view attendance | All of that (profile edit is phone only) | Performance pages; more editable profile fields (address, emergency contact) |
| 8 | Documents | **Secure cloud storage**, versioning, download | Versions, verification, expiry, policies with acknowledgement; local disk | **Cloud storage**; offer letters filed automatically |
| 9 | Dashboard & analytics | Hiring, attendance, leave, payroll analytics; attrition reports | Recruitment dashboard, headcount by department | **Attendance, leave, payroll and attrition analytics** |
| 10 | AI resume screening | Extract skills, compare with JD, rank | Done: parsing, automatic screening with AI insights, semantic matching (Pinecone, tested live 2026-12-10), embedding cache, background shortlists | Parser misses most experience years; tune thresholds on real data; known scoring issues (CLAUDE.md) |
| 11 | AI HR chatbot | Natural-language chatbot integrated with the HRMS | HR assistant with a supervisor and 6 specialists (Time, People, Payroll, Documents, Recruitment, General), AI routing, handoffs, agents asking each other, split requests, chat history, confirmations | **Policy answers (RAG)**; retire the older Recruitment assistant |

### 2.2 Agents against TECHNICAL_DOCUMENTATION.md

| Agent in the document | Today | Plan |
|---|---|---|
| Coordinator | `agent/supervisor.py` + `agent/router.py`: the AI model picks the specialist from the conversation (keyword rules as the fallback); handoffs; splits a request across up to 3 specialists | Add specialists in later phases |
| Recruitment | Recruitment specialist: jobs (draft, publish, auto-screen), screening, shortlists (background), interview rounds (asks People and Time in code), scheduling, outcomes | Offers (Phase 4); retire the older `recruitment_agent.py` |
| Onboarding | Onboarding specialist (`agent/onboarding_tools.py`) | **Built** 2026-12-10 (Milestone 3) |
| Performance | — | Built with the performance module (Phase 3) |
| Learning & development | — | **Deferred**: not one of the 11 features |
| Payroll | Assistant only lists your own payslips | Admin payroll specialist: explain a run, flag unusual changes, prepare drafts as proposals (Phase 6) |
| Analytics | — | Read-only specialist over the analytics module (Phase 5) |
| Engagement (chatbot + sentiment) | Chatbot part exists | Chatbot becomes the Policy specialist with RAG (Phase 2); **sentiment not built** |
| Compliance | Audit logs; one reminder job | Background compliance agent: scheduled checks that notify people (Phase 6) |

**Count today:** 2 built (Coordinator, Recruitment), plus specialists the document doesn't name (Time, People, Documents, General); chatbot partly built (no policy RAG); Payroll partly (own payslips only); Onboarding built (2026-12-10); not started: Performance, Analytics, Compliance agent (Learning is deferred).

### 2.3 Platform pieces from the technical document

| Piece | Today | Plan |
|---|---|---|
| Tool registry with roles | Done, grouped by specialist | — |
| Agent-to-agent | Done: `ask_specialist` (LLM path) and `collaboration.ask` in code (both paths), read-only, same permissions | Use it in new specialists |
| Human approval of writes | Done (`agent/actions.py`) | Keep for every agent |
| Conversation memory | Done (last 100 messages, 90-day retention) | Add conversation summaries for long chats (Phase 7); no long-term "a-mem" store |
| Run traces | Done (`agent_runs`, with route and consult steps); evaluation set of 508 cases at 100% on the rules path, plus an opt-in live evaluation of the AI routing | Keep adding real phrasings |
| RAG | Resumes only: Pinecone index `hrms-resumes`, Pinecone's hosted embedding model, MongoDB embedding cache, tested live 2026-12-10 | Policies and handbook in their own namespace (Phase 2) |
| MCP | None | Expose the tool registry as an MCP server, read tools first (Phase 7) |
| Background jobs | Done (`scheduler.py`) | Compliance checks and reminders run here (Phase 6) |
| Live push | One API process only | Shared across processes (Phase 7) |

## 3. Target architecture

```
              person (employee, manager, recruiter, admin)
                               │  chat
                               ▼
                    Supervisor (router)
        LLM classification if configured (built 2026-12-10, agent/router.py); database facts first; keyword rules as the fallback
                               │  hands the turn to one specialist
   ┌──────────┬──────────┬─────────┬────────────┬────────────┬─────────────┬──────────┬───────────┐
   People     Time       Payroll   Recruitment  Onboarding   Performance   Policy     Analytics
   (profile,  (attend.,  (self;    (existing    (new)        (new)         (RAG over  (read-only
   directory) leave)     admin)    assistant)                              policies)   reports)
   └──────────┴──────────┴─────────┴────────────┴────────────┴─────────────┴──────────┴───────────┘
                               │  tool calls (role-checked twice)
                               ▼
                 services/*.py  (the same code the REST API uses)
                               │
             write tools → proposal → person confirms → service runs once → audit log

   Background agents (scheduler jobs): Compliance checks · reminders · payroll variance · document expiry
```

Rules that every agent keeps (already true for the current assistant):

1. A tool wraps an existing service function. No agent-only business logic.
2. Identity comes from the session. A tool never takes a user or employee id for "who am I".
3. Roles are checked when tools are offered and again when they run.
4. Writes are proposals; only the proposer confirms; confirmation re-checks the account and re-validates the arguments.
5. No salary, bank, identity-document data or other people's free text goes to an external LLM.
6. Every specialist works without an LLM (rules path) for its most common questions, so the system works when the provider is down.

## 4. Phases

Sizes are relative: **S** ≈ a few days, **M** ≈ 1–2 weeks, **L** ≈ 3+ weeks for one developer. Each phase ends with tests (backend and Vitest), a smoke test against a throwaway database, a code review, and a CLAUDE.md update, as the project already does.

### Phase 0 — Close the open risks first (S–M)

These are listed in CLAUDE.md under "Known open issues". Agents will act on top of these rules, so fix them before adding more agents.

| Change | Why |
|---|---|
| Employee signup proves the email (emailed claim link or admin-issued invite) | Today anyone who knows a work email can claim that account. The assistant would then act as that employee. |
| HR users can't approve their own leave; decide whether recruiters may approve leave at all | Approvals affect pay. |
| Email HR invitations (SMTP already exists) | The admin copies links by hand today. |
| Server-side pagination for `/recruitment/applications` and `/interviews` | Needed before the Recruitment specialist lists them. |
| Document expiry reminder records partial sends correctly | The Compliance agent will build on this job. |
| Update TECHNICAL_DOCUMENTATION.md's stack section to match section 1 of this plan | So the two documents stop contradicting each other. |

**Done when:** each item has a regression test and is removed from "Known open issues".

**Status:** implemented 2026-12-07; see [phases/PHASE_0.md](phases/PHASE_0.md) for what changed and how to test it. Decisions taken: employees prove their email by HR invitation *or* email verification; only administrators (and the direct manager) decide leave, never their own.

### Phase 1 — Agent platform v2: real specialists (M)

**Changes in `backend/app/services/agent/`:**

- New `specialists.py`: an `AgentSpec` per specialist with a name, the tool domains it owns, the roles that may use it, a short system prompt, and a rules handler for the no-LLM path.
- `supervisor.py`: routing returns a specialist, not just a domain. The specialist runs the turn with **only its own tools** (smaller prompt, fewer wrong tool choices). Follow-ups stay with the same specialist, as today.
- Move today's tools into specialists: **People** (`search_people`, `headcount`), **Time** (leave + attendance tools), **Payroll** (`my_payslips`), **Documents** (`my_documents`), plus notifications as a shared tool.
- **Recruitment specialist:** register `recruitment_agent.py` under the supervisor, for HR roles only. Keep its current endpoint working; the HR assistant page reaches it too. Move its tools onto the same `Tool` contract so it gets the confirmation flow.
- **Evaluation set:** `backend/tests/agent_eval/` with ~100 real-style questions per role and the expected specialist and tool. It runs on the rules path in CI. Report routing accuracy.
- Run traces record which specialist answered.

**Done when:** every current assistant test passes unchanged; routing accuracy on the evaluation set ≥ 95%; recruitment questions are answered in the HR assistant instead of being pointed elsewhere.

**Status:** implemented 2026-12-08; see [phases/PHASE_1.md](phases/PHASE_1.md). The specialist is a `Specialist` (not `AgentSpec`) in `specialists.py`, with a General specialist for greetings, notifications and refusals. The evaluation set has 285 cases (95.6% routing before the rule fixes, 100% after; the rules were tuned against it). One assertion in `test_agent.py` changed, because it checked the old "use the Recruitment assistant" pointer that this phase removes. The HR assistant's scheduling does not yet carry the previous plan as context ("these candidates").

**Extended after Phase 1 (2026-12-09 to 2026-12-10, all asked for by the user; details in CLAUDE.md's changelog):** a real leave approval workflow and the HR manager role; automatic resume screening; chat history; password reset; AI routing with handoffs; agents asking each other and split requests; job drafts that publish from one card; the full interview flow from chat (rounds, scheduling, outcomes) using agent-to-agent calls in code; faster matching (one embedding per text, a MongoDB cache, background shortlists); Pinecone's hosted model as the embedding provider, tested live.

### Phase 2 — Policy specialist with RAG (M) → completes feature 11

- **Ingest:** when a company policy is published or replaced in the documents module, extract its text (PyMuPDF is already used), split it into chunks (about 800 characters, with overlap), embed them with the configured embedding model, and store them in Pinecone under a `policies` namespace, tagged with the policy id and version. Remove old chunks when a version is replaced or archived. A scheduler job retries failed ingestion.
- **Answer:** retrieve the top chunks for the question, answer **only from them**, and cite the policy name and version. If nothing relevant is found, say so and point to HR. Never invent a rule.
- **Combine with data:** "How many casual leaves do I have and can I carry them over?" → balance from the Time specialist, the carry-over rule from the policy.
- **Rules path (no LLM):** return the best-matching policy sections with links.
- **Tests:** ingestion, version replacement, "no answer" behaviour, citation present, an employee can't retrieve a policy that isn't published to them.

**Done when:** the 20 most common HR questions in the evaluation set are answered with a correct citation.

### Phase 3 — Performance module and Performance specialist (L) → features 6 and 7

**Module** (`services/performance.py`, `api/v1/performance.py`, pages for HR, managers and employees):

- **Review cycles** (`review_cycles`): quarterly by default; states draft → goal setting → self review → manager review → calibration → released.
- **Goals and KPIs** (`goals`): owner, title, measure, target, weight, due date, progress updates with history. The manager approves goals.
- **Reviews** (`reviews`): self rating and comments, manager rating (1–5) and comments, final rating after HR calibration. An employee sees the manager's rating **only after release**.
- **Growth over time:** each employee's rating and goal achievement per cycle, side by side (this is the proposal's "compare employee growth").
- **Analytics:** rating distribution by department, completion rates per cycle.
- **Notifications and jobs:** cycle opened, deadlines (scheduler job), review released.
- **Access:** an employee sees their own; a manager sees direct reports; HR sees all. Ratings never go into a notification a recruiter could receive.

**Performance specialist tools:** my goals and progress, propose a progress update, team review status (managers), propose a goal for approval, and **draft a review summary** from the employee's own goals and updates. The manager edits the draft; the agent never submits a rating.

**Done when:** a full quarterly cycle can be run on screens and through the assistant; self-service shows goals and released reviews.

### Phase 4 — Offers and onboarding, with the Onboarding specialist (L) → completes feature 2

**Offers:**
- An offer is created from an application at the `offer` stage: role, department, joining date, annual CTC. A preview of the salary structure reuses `payroll_rules.py`.
- An admin approves it (offers contain pay). The offer letter PDF comes from a template, as payslips do.
- The candidate gets a one-time link to accept or decline. The accepted letter is filed in documents as an admin-only offer letter (this answers the proposal's "offer letter cannot be found during an audit").

**Onboarding:**
- Accepting the offer creates the employee record from the candidate's details: no retyping, which is the proposal's feature-1 problem.
- An onboarding checklist from a template per department: documents to upload (PAN, ID, bank), tasks for HR, IT and the manager, an owner and due date for each task.
- A progress view for HR; reminders through notifications.

**Onboarding specialist tools:** checklist status (new joiner, HR), propose marking a task done, list missing documents. A new joiner can ask "what do I still need to submit?".

**Done when:** candidate → offer → accepted → employee record → checklist complete works end to end without retyping data.

### Phase 5 — Overtime, analytics module and Analytics specialist (M–L) → features 3 and 9

- **Overtime (attendance):** hours beyond the full-day hours on working days, and all hours on holidays and weekly offs, counted per month. An admin setting says whether overtime is recorded only or also paid (paid overtime feeds payroll as an earning).
- **Reports:** attendance register and monthly summary as CSV (formula-injection safe, as the payroll CSV is).
- **Analytics endpoints** (`services/analytics.py`, batched aggregations, each with a test):
  - Hiring: funnel by stage, time to hire, source of applicants.
  - Attendance: late and absent trends by department and month.
  - Leave: utilisation by type and department.
  - Payroll (admin only): cost by department and month.
  - **Attrition:** exits ÷ average headcount per month and per year, by department, computed from employee records (no prediction).
- **Dashboard:** these charts reuse `BarList` and the existing design; charts come only from real data.
- **Analytics specialist:** read-only answers such as "attrition last quarter by department", with the numbers and the date range used. Payroll figures only for admins.

**Done when:** the proposal's example ("CEO asks for attrition or attendance reports before a meeting") can be answered on the dashboard and through the assistant.

### Phase 6 — Payroll specialist, Compliance agent, cloud storage (M–L)

- **Payroll specialist (admin only):** explain a run's warnings; compare each payslip with the previous month and flag large changes (rule-based thresholds, e.g. net pay changed by more than 20%); propose creating or recalculating a draft run. **Finalizing stays on the screen**, never in chat. Salary values stay out of LLM prompts: the LLM sees counts and flags, and the figures are filled in by code after the reply is written.
- **Compliance agent** (scheduler jobs, idempotent, notify the right people):
  - documents expiring (exists) and required documents missing (PAN, bank details before payroll);
  - attendance left incomplete and not corrected before month end;
  - leave pending longer than N days;
  - payroll tax rules older than the current financial year (the FY 2026-27 risk in CLAUDE.md);
  - policy acknowledgements overdue.
- **Cloud storage:** a storage interface in `services/documents.py` with the current local driver and an S3-compatible driver; signed download URLs; a migration script that copies existing files and checks their hashes.

### Phase 7 — Integration and production hardening (M)

- **MCP server:** expose the tool registry over MCP for internal clients, read tools first. Each call carries the person's token; the same role checks and proposals apply.
- **Live push across processes** (MongoDB change streams on `notifications`, so no new dependency).
- **Email** for leave decisions and onboarding tasks, using `email_notifications.py`.
- **Long chats:** summarise older turns instead of dropping them.
- **Security review** of all agent tools and new modules; load test of chat and analytics endpoints.
- **Documentation:** README, TECHNICAL_DOCUMENTATION.md and CLAUDE.md describe the system as built.

### Later, only with a reason

- **LangGraph**, if the gate in section 5 is met.
- **Predictive models** (attrition risk, hiring success), once there are 2+ years of real exits and hires, with a documented evaluation and human review of every prediction.
- **Learning & development** module and agent, if it is added to the scope.

## 5. Decisions

1. **One change per reply.** Specialists may ask each other for facts and one message may be split across up to 3 specialists (built 2026-12-10), but each reply proposes at most one change, and every change is confirmed by a person.
2. **Tools stay thin.** If an agent needs a rule, the rule goes into the service, so the screens get it too.
3. **The rules path stays.** Each specialist answers its top questions without an LLM; the evaluation set runs on it in CI.
4. **No sensitive data to the LLM.** Where a reply needs salary figures, code fills them in after the LLM has written the text.
5. **Analytics are computed, not predicted**, until there is real history to learn from.
6. **LangGraph gate:** adopt it only if (a) workflows need to pause for days and resume across several agents (for example onboarding), and (b) doing that in the existing MongoDB records proves harder than the migration. Decide this at the start of Phase 4.

## 6. Order and dependencies

```
Phase 0 (risks) ─► Phase 1 (specialists) ─┬─► Phase 2 (policy RAG)
                                          ├─► Phase 3 (performance)
                                          ├─► Phase 4 (offers + onboarding) ─► Phase 6 (payroll agent, compliance, storage)
                                          └─► Phase 5 (overtime + analytics)
                                                         all of the above ─► Phase 7 (hardening)
```

Phases 2, 3 and 5 don't depend on each other and can run in parallel with two developers. With one developer, do Phase 3 before Phase 4, because Performance completes two features (6 and 7) at once.

## 7. Definition of done for the whole project

- All 11 proposal features are marked **Done** in CLAUDE.md, each meeting the "Our Solution" text in the proposal.
- The supervisor routes to 8 specialists (People, Time, Payroll, Recruitment, Onboarding, Performance, Policy, Analytics), plus the background Compliance agent.
- Every role can do its common tasks through the assistant, with confirmation for every change.
- Routing accuracy ≥ 95% on the evaluation set; policy answers carry citations.
- "Known open issues" in CLAUDE.md has no security items.
- Docker deployment, CI with backend, frontend and agent evaluation tests, and documentation that matches the code.
