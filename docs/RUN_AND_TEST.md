# Running and testing the HRMS locally

This is the workflow for running the project on your machine, testing each phase, and understanding how the parts (and the agents) fit together. Commands are for Windows with Git Bash, from the repository root unless a folder is named. Per-phase notes live in [`docs/phases/`](phases/).

## 1. One-time setup

1. **MongoDB** running on `mongodb://localhost:27017` (the Windows service, or Docker).
2. **Backend** (Python 3.11+):
   ```bash
   cd backend
   python -m venv .venv
   ./.venv/Scripts/python.exe -m pip install -r requirements.txt
   ```
3. **Frontend** (Node 22.12 or newer):
   ```bash
   cd frontend
   npm install
   ```
4. **Configuration:** copy `.env.example` to `.env` in the repository root and fill in at least:
   - `JWT_SECRET_KEY`: 32+ random characters (the backend refuses to start without it);
   - `BOOTSTRAP_ADMIN_EMAIL` and `BOOTSTRAP_ADMIN_PASSWORD` (12+ characters): the first administrator, created at startup;
   - for local testing without a mail server: `EMAIL_BACKEND=console`. Emails, including one-time signup links, are then written to the backend's console instead of being sent. Never use `console` in production.

   Everything else is optional: SMTP (real email), `LLM_*` (the assistants use an LLM when set, rules otherwise), Pinecone and embeddings (resume matching), Google Calendar and Zoom (interview scheduling).

## 2. Run the app

Open two terminals.

```bash
# Terminal 1: API on http://localhost:8000 (interactive docs at /docs)
cd backend
./.venv/Scripts/python.exe -m uvicorn app.main:app --port 8000

# Terminal 2: web app on http://localhost:5173
cd frontend
npm run dev
```

- After changing backend code, **stop and restart uvicorn**: `--reload` misses edits in this OneDrive folder.
- If a port is taken, an earlier server is still running. Stop it (for Vite, also stop its `vite.js` child process) and start again.
- Demo data (safe to run repeatedly):
  ```bash
  cd backend
  ./.venv/Scripts/python.exe -m scripts.seed_employees     # 15 employees in 5 departments (emails like arjun.nair@example.com)
  ./.venv/Scripts/python.exe -m scripts.seed_attendance    # holidays + attendance since last month
  ./.venv/Scripts/python.exe -m scripts.seed_payroll       # payroll details for sample employees
  ```
- Docker instead: `docker compose up --build`, then open http://localhost:8080.

## 3. Automated tests

```bash
cd backend && ./.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider   # backend (in-memory mongomock, no real DB)
cd frontend && npm test                                                       # Vitest
cd frontend && npm run build                                                  # production build must succeed
```

CI (`.github/workflows/ci.yml`) runs the same three on every push.

The backend tests include the HR assistant's **routing evaluation** (`backend/tests/agent_eval/`, Phase 1): 304 real-style questions, each with the specialist and first tool expected. To print its report (accuracy per role and every miss):

```bash
cd backend && ./.venv/Scripts/python.exe -m pytest tests/agent_eval -s -q -p no:cacheprovider
```

## 4. Testing a phase by hand without touching your real data

Your real data is in the `peopleflow` database. For experiments, point a second backend at a throwaway database:

```bash
cd backend
export MONGODB_DATABASE=peopleflow_smoke EMAIL_BACKEND=console SCHEDULER_ENABLED=false
export FRONTEND_ORIGIN=http://localhost:5174
export BOOTSTRAP_ADMIN_EMAIL=smoke.admin@example.com BOOTSTRAP_ADMIN_PASSWORD='choose-a-long-password'
./.venv/Scripts/python.exe -m scripts.seed_employees
./.venv/Scripts/python.exe -m uvicorn app.main:app --port 8001
```

In a second terminal, start a web app that talks to it:

```bash
cd frontend
VITE_API_URL=http://localhost:8001/api/v1 npm run dev -- --port 5174
```

Open http://localhost:5174 and sign in as `smoke.admin@example.com`. The API docs are at http://localhost:8001/docs. `FRONTEND_ORIGIN` must match the web app's address: the API only accepts requests from it, and invitation and verification links point to it.

When you are done, stop both and drop the throwaway database:

```bash
cd backend
./.venv/Scripts/python.exe -c "from pymongo import MongoClient; MongoClient().drop_database('peopleflow_smoke')"
```

## 5. How the project works

```
Browser (React)  ──HTTP/JSON──►  FastAPI routers (backend/app/api/v1)   roles checked here
                                         │
                                         ▼
                                services (backend/app/services)       all business rules
                                         │
                                         ▼
                                     MongoDB                            audit_logs for every change
```

- **Roles:** `admin` (everything, including salaries and leave decisions), `recruiter` (HR screens except salaries, payroll and leave decisions), `employee` (self-service: own profile, attendance, leave, payslips, documents; managers also decide their direct reports' leave).
- **Accounts:**
  - The first admin comes from `.env`.
  - Recruiters join through an admin's invitation (Team access page).
  - Employees join either through HR's invitation from their employee page, or by verifying their work email at signup (Phase 0).
- **Notifications:** saved in MongoDB and pushed live over a WebSocket; the bell polls every 60 seconds as a fallback.
- **Background jobs** run inside the API process (`app/services/scheduler.py`): stuck-email cleanup, document expiry reminders, expiring old agent proposals, and retiring expired interview meetings.

## 6. How the agents work

There are two assistants. Since Phase 1 the HR assistant is a supervisor with specialists, and recruitment is one of them; the older Recruitment assistant still works on the Recruitment pages. Later phases of [the plan](MULTI_AGENT_HRMS_PLAN.md) add more specialists (policy, performance, onboarding, analytics).

**HR assistant** (floating ✦ button for employees, "HR assistant" page for HR):

1. You write a message, for example "apply for casual leave tomorrow because of a family function".
2. The **supervisor** (`services/agent/supervisor.py`) picks the area from the words before any reason ("because", "due to", ...) and hands the message to a **specialist** (`services/agent/specialists.py`):

   | Specialist | Handles | Who |
   |---|---|---|
   | Time | leave and attendance | everyone |
   | People | directory, headcount | everyone (HR search) |
   | Payroll | own payslips | everyone |
   | Documents | own documents | everyone |
   | Recruitment | jobs, candidates, shortlists, interview outcomes, scheduling | admin, recruiter |
   | General | greetings, notifications, anything else | everyone |

   The specialist works with **only its own tools** (plus notifications). A specialist you may not use (an employee asking about candidates) is answered by General, which explains what it can do. Follow-ups stay with the same specialist. The chat labels each answer with the specialist.
   - Without an LLM the specialist answers with rules (`services/agent/rules.py`: dates such as `2026-12-10`, `12 Dec`, `tomorrow`; leave types by code or name; candidate references).
   - With an LLM configured (`LLM_*`, or the older `AGENT_*` names) the LLM calls the specialist's tools, falling back to rules if the provider fails.
3. **Tools** (`services/agent/tools.py`, recruitment ones in `recruitment_tools.py`) wrap the same service functions the screens use. Each declares which roles may use it, checked when offered and again when run. Identity always comes from your session: no tool takes an employee id.
4. **Reads** answer straight away (your leave balance, today's attendance, your payslips, ...). No salary, bank or identity data goes to the LLM.
5. **Writes** never run directly. The assistant stores a **proposal** and shows an action card. Only you can press **Confirm**. The server then re-checks your account and the arguments, runs the service function once, and writes an audit entry. Unconfirmed proposals expire after 30 minutes.
6. **Interview scheduling** saves a plan and books nothing; the chat shows the plan with **Confirm plan and book** (the plan's own confirmation, as on the Interviews pages).
   The whole interview flow works from the chat, one confirmed step at a time:
   - `set up interview rounds for DevOps Engineer` (or `…: a 45 minute coding round with Ravi, then an HR round`): Recruitment asks **People** who works in the job's department (or who "Ravi" is) and **Time** who is on approved leave in the next two weeks, then shows an **Interview rounds** card (Accept / Edit / Reject). The label reads "Recruitment · asked People, Leave and attendance". Recruiters can't see leave, so for them only People is asked and the card says leave wasn't checked.
   - `schedule interviews for DevOps Engineer next week` on a job with no rounds shows the same card; **Accept** saves the rounds and prepares the first round's plan, shown under the card with **Confirm plan and book**.
   - `Ravi passed the technical round` (or failed / on hold, with "because …" as notes) after the interview time: a card that marks it completed and records the outcome. Then `schedule the next round for Workflow Engineer`.
7. Each reply is traced in `agent_runs` (tool names, status, timings and the specialist; never the results).

**Recruitment assistant** (✦ on the Recruitment pages, `POST /recruitment/assistant`): the older assistant, kept working. It answers questions about jobs and applications, and prepares interview plans and candidate emails that HR confirms before anything is booked or sent.

**Resume matching with embeddings and Pinecone (optional).** Without keys, matching uses words, synonyms and the LLM check, and everything below still works.
1. Choose who makes the vectors. **Pinecone only** (no OpenAI key): set `PINECONE_API_KEY` and `EMBEDDING_DIMENSIONS=1024`; Pinecone's hosted `llama-text-embed-v2` is used (`EMBEDDING_PROVIDER=auto`). **OpenAI:** set `EMBEDDING_API_KEY` (and `EMBEDDING_MODEL` / `EMBEDDING_DIMENSIONS` if not the defaults). Either is enough for match scores and semantic requirement checks.
2. For the semantic search box and the assistant's resume search, set `PINECONE_API_KEY` and `PINECONE_INDEX_NAME` (a name for a **new plain index**: an index made in the Pinecone console with integrated embedding refuses the app's writes), then once: `cd backend && ./.venv/Scripts/python.exe -m scripts.setup_pinecone`. It creates the index if it's missing and prints `PINECONE_INDEX_HOST=…`; put that line in `.env` and restart the backend. The app never creates the index itself.
3. Check that each text is embedded once: apply with a resume, then re-screen it from the candidate page. In MongoDB, `db.embedding_cache.countDocuments()` grows on the first application and stays the same on the re-screen.
4. Shortlists run in the background: ask the HR assistant `shortlist candidates for <job>` and Confirm. The card says it's being prepared; the bell shows **Shortlist ready for <job>** (or why it failed). `GET /api/v1/recruitment/shortlist-runs/<id>` shows the run, and asking again while it runs returns the same run.

## 7. Phase log

| Phase | What it delivers | Notes |
|---|---|---|
| 0 | Close open risks: verified employee signup, admin-only leave decisions, emailed invitations, paginated recruitment lists, reliable reminder retries | [phases/PHASE_0.md](phases/PHASE_0.md) |
| 1 | Agent platform v2: specialists (Time, People, Payroll, Documents, Recruitment, General), recruitment inside the HR assistant, routing evaluation | [phases/PHASE_1.md](phases/PHASE_1.md) |
