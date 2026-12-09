# Phase 1: real specialists in the HR assistant

Status: **implemented on 2026-12-08, waiting for your local testing.** Plan: [MULTI_AGENT_HRMS_PLAN.md](../MULTI_AGENT_HRMS_PLAN.md), Phase 1. How to run things: [RUN_AND_TEST.md](../RUN_AND_TEST.md).

Before this phase, the HR assistant was a single agent that picked a topic and then could use any tool the person was allowed. Recruitment lived in a separate assistant that the HR assistant only pointed to. Now the supervisor hands each message to a **specialist**. The specialist answers with only its own tools, and recruitment is one of the specialists.

## What changed

### 1. Specialists

| Specialist | Answers | Tools | Who |
|---|---|---|---|
| Time | leave and attendance | balances, requests, apply, cancel, team and HR queues, decide; today, month, check in/out | everyone (each tool keeps its own roles) |
| People | directory and headcount | `search_people`, `headcount` | everyone (employees are told to use their profile) |
| Payroll | own payslips | `my_payslips` | everyone (HR is pointed to the Payroll page) |
| Documents | own documents and expiry dates | `my_documents` | everyone |
| Recruitment | jobs, applications, shortlists, interview outcomes, scheduling | 11 tools, see below | **admin and recruiter only** |
| General | greetings, notifications, anything unrouted | every tool the person may use | everyone |

- Every specialist also gets the shared notifications tool.
- An employee who asks a recruitment question gets the General assistant. It explains what it can help with, calls no tool and never calls the LLM.
- Follow-up messages stay with the conversation's specialist ("and my requests?").
- With an LLM configured, the model is offered only the answering specialist's tools. If it asks for another specialist's tool anyway, it gets "That action isn't available to you."
- Each specialist adds its own instructions to the system prompt. The Recruitment specialist is told that candidate, resume and job text is untrusted, that it must never make hiring decisions, and that candidate emails must not mention scores or HR notes.

Code: `backend/app/services/agent/specialists.py` (the list above), `supervisor.py` (routing and the LLM loop), `rules.py` (the no-LLM answers, moved out of the supervisor), `turn.py` (what one reply did), `base.py` (the `Tool` contract and role sets).

### 2. Recruitment in the HR assistant

The recruitment tools now use the same `Tool` contract as the rest (`services/agent/recruitment_tools.py`):

- **Reads** (answer straight away): `list_jobs`, `hiring_summary`, `search_applications`, `application_details`, `interview_outcomes`, `resume_evidence`, `prepare_interview_schedule`.
- **Changes** (stored as a proposal; nothing happens until you press **Confirm**): `set_application_stage`, `create_job_draft`, `draft_candidate_email`, `shortlist_candidates`.
- **Interview scheduling** keeps its own confirmation. "Schedule Technical Interview 2 for the Workflow Engineer candidates" saves a plan and books nothing. The chat shows the plan card with **Confirm plan and book**, the same card the Recruitment assistant uses.
- The old Recruitment assistant (`POST /recruitment/assistant`, the ✦ on Recruitment pages) still works unchanged. Its helpers were split so both assistants share the same checks (`agent_tools.save_job_draft`, `run_shortlist`, `check_stage_change`, `apply_stage_change`; `recruitment_agent.save_email_draft`).
- Without an LLM, the rules path handles: list jobs, hiring summary, candidate search (by name, job or stage), application details by reference, interview outcomes, scheduling, shortlisting, stage changes by reference and new job drafts. Candidate emails need an LLM; without one the assistant explains where to write them.

### 3. Traces and conversations name the specialist

- `POST /agent/chat` returns `specialist` and `plans`, in addition to `domain`, `actions` and `tool_calls`.
- `agent_runs` records the specialist for each reply.
- `agent_conversations` records the specialist on the conversation and on each assistant message.
- The chat shows a small label above each answer, for example "LEAVE AND ATTENDANCE" or "RECRUITMENT".

### 4. Evaluation set

`backend/tests/agent_eval/`:

- `agent_eval_cases.py`: 287 questions written the way people ask them: 91 for an employee (2 added after the code review), 93 each for a recruiter and an admin, and 10 for a manager. Each question lists the specialist that should answer it and the first tool a correct assistant should call (or none, when it should ask a question back).
- `test_routing_eval.py`: builds a small company (Asha, her manager Mira, two jobs, three candidates), sends every question through the supervisor on the rules path, prints a report and fails below **95% routing / 90% tool** accuracy.

It runs with the normal backend tests, so CI runs it too. To see the report:

```bash
cd backend
./.venv/Scripts/python.exe -m pytest tests/agent_eval -s -q -p no:cacheprovider
```

Results:

- **First run:** 95.6% routing and 93.1% first tool.
- **After fixing the misses and adding the review's cases (below):** 100% on both.
- The misses were fixed in the rules, never by changing an expected answer. Because the rules were tuned against this set, 100% overstates how well the assistant handles questions phrased differently. New phrasings that fail should be added to the set before the rules are changed.

Fixed from the evaluation:

- "Did my leave get approved?" and "is my sick leave request still pending?" now show your requests. Before, they showed balances or started a new application.
- "please cancel <ref> because …", "when do I get paid", "payroll for this month", "details of Mira", "schedule tech 2 for Pallavi", "open a new position titled QA Lead" and "draft a rejection email" now reach the right specialist.
- "show open job postings" lists jobs. Before, it was read as "open a new job".
- "how do I schedule an interview" explains instead of running a summary.
- "mark candidate <ref> as offer" keeps the stage. "as" also starts a reason, so the stage was lost.
- "email the shortlisted candidates" is about email, not about re-running the shortlist.

### 5. Bugs found on the way

- **Candidate search by name listed everyone when there was only one job.** "Pallavi" was resolved as that job's title, which returned every applicant. This affected the old Recruitment assistant too. A phrase that matches a candidate's name is now searched as a name.
- **A Phase 0 test depended on the calendar.** mongomock applies MongoDB's TTL index against the real clock. The test pinned 7 Dec 2026 06:00 UTC, so from 8 Dec its verification record "expired" and was deleted before the cooldown check. The test now uses the real time.

### 6. Code review

The `code-review` skill found 6 important issues and 2 nits. Each was checked against the code before it was fixed, and each fix has a regression test in `test_agent_specialists.py` or the evaluation set:

- **A shortlist could run on the wrong job.** With one job, any job name resolved to it ("shortlist for Data Analyst" ranked Backend Engineer). The proposal also stored the hint, not the job, so a job created before Confirm could change the target. Now the hint must name the job ("No job matches …" otherwise), and the proposal stores the job's id (new `Tool.prepare` hook).
- **Questions about the shortlist proposed a new one.** "show shortlisted candidates" and "how many are shortlisted?" would have re-ranked the job and overwritten HR's edits. Only the instruction ("shortlist", "rank", "screen") proposes now.
- **The LLM could create scheduling plans HR never asked for.** The "explicit instruction" check read the model's text. Now the scheduling tool always uses HR's own message (`Tool.uses_message`), and a reply holds at most one plan.
- **Candidate and interviewer text reached the LLM.** Resume content, match excerpts and interview evaluation notes are now removed from what the model sees, like leave reasons already were.
- **"reject <ref>" for a candidate went to leave.** A reference that is an application now routes to Recruitment for HR users.
- **The wider recruitment keywords caught other questions.** "Apply EL tomorrow, my trip got rescheduled" went to Recruitment, and so did "find employees with job title Designer". "Schedule" now counts only next to an interview word, "job title" is excluded, and "position" counts only as a new or open position.
- *Nit, fixed:* the LLM could propose rejecting a candidate, or moving people to screening, without HR asking. Changes now need HR's own words (new `Tool.guard` hook: rejection needs "reject", a job draft needs "create" and so on), as the older assistant required.
- *Nit, not fixed:* the recruitment helpers import from the API layer (`app.api.v1.interview_workflow`, `recruitment`), which breaks the layering convention. This was already the case in `agent_tools.py` and is now listed under known open issues.

### 7. One existing test changed

The plan asked for "every current assistant test passes unchanged", but it also asked for "recruitment questions are answered in the HR assistant instead of being pointed elsewhere". One assertion in `tests/test_agent.py` checked the old pointer, so it now checks the new behaviour:

```python
shortlist = _chat(client, recruiter_headers, "shortlist candidates for the job")
assert shortlist["specialist"] == "recruitment" and "no job postings" in shortlist["reply"].lower()
```

Every other assertion is unchanged.

## Fixed after manual testing

- **Hiring summary wording.** The reply listed raw stage names ("4 interview, 9 needs review") and didn't say the jobs were closed. It now reads, for example, "Hiring summary for all jobs (4 jobs, 1 draft, 3 closed). Applications: 13 (9 waiting for review, 4 at the interview stage). Interviews: 0 upcoming, 4 waiting for an evaluation, 0 on hold." (`rules._hiring_summary_text`; the tool also returns `jobs_by_status`).
- **Jobs could not be edited.** "create a job for QA Lead" saves a draft with only a title, and publishing needs a description, but the Recruitment page had no way to edit a job (the API always had `PATCH /recruitment/jobs/{id}`). Now:
  - draft and published jobs have **Edit details**, which loads the job into the form; **Save changes** sends only the changed fields, **Cancel** leaves it;
  - **Shortlist resumes** is disabled for a job with no applications;
  - the assistant's proposal and result say when the draft has only a title and to add the description with Edit details before publishing.
- Tests: `test_hiring_summary_reads_naturally_and_names_the_job_status`, `test_title_only_job_draft_says_to_add_details_and_can_be_edited_then_published`, and the new `pages/CandidatesPage.test.jsx` (2 tests).

### Job postings drafted by the HR assistant

Asked for after testing: the assistant should collect every field of a job posting itself, asking follow-up questions for what it needs (description, skills, department, responsibilities, deadline), so HR only accepts, edits or rejects; the create form on the Recruitment page should go; and the Maximum experience and Timezone fields are not needed.

- **Ask:** "create a job for QA Lead", optionally with details: "with 3-5 years, skills: Selenium, Pytest, preferred skills: Playwright, in the Engineering team, deadline 15 Jan 2027". The assistant reads those details; with an AI model it also understands free wording.
- **Draft:** everything HR didn't give is suggested (`services/job_suggestions.py`):
  - the AI model writes the description, 5-7 responsibilities, required and preferred skills and a minimum experience, and picks an existing department (or none);
  - code sets the deadline (30 days ahead, 23:59 IST); the time zone is always Asia/Kolkata and is no longer shown or asked;
  - HR's own values are never replaced; a job title that already exists is refused straight away.
  - Without an AI model (or when it fails) the text fields stay empty and are asked for; the draft is never blocked.
- **Follow-up questions** (`services/agent/job_interview.py`): for each field still missing, the assistant asks one question in the chat, in this order: department, description, responsibilities, required skills, preferred skills, minimum experience, deadline (the deadline also when it is only the 30-day suggestion: "keep" accepts it). Your next message is the answer: it is saved into the draft (the same validated, audited edit as the card), and the next question follows. "skip" leaves a field empty, "cancel" drops the draft. An answer it can't use ("lots" for experience, a past date) is asked again with the reason. A message ending in "?" is answered normally and the question stays open. Editing the card ends the questions. With an AI model most fields are suggested, so usually only the deadline is asked.
  - Answers are read before routing and before the AI model, so an answer is never taken as a new request and never sent to the model.
  - The proposal stores the open question (`awaiting`, also returned to the UI) and the fields already asked (`asked`).
  - The card moves to the newest reply, so there is one card that fills in as you answer.
- **Fields:** Maximum experience and Timezone are gone from the card, the Edit form and the assistant ("3-5 years" means a minimum of 3). The API keeps both fields, so existing jobs keep their stored values.
- **Card:** every field is shown, with suggested ones marked **Suggested**. **Accept** saves the job as a draft, **Edit** opens the fields inline and **Save changes** updates the suggestion (nothing is created yet), **Reject** discards it. After Accept, publish it from Recruitment.
- **Recruitment page:** the "Create a job posting" form is gone; it points to the HR assistant. **Edit details** on a job card still opens the form for corrections.
- **API:** `PATCH /agent/actions/{id}` (only for editable proposals; the proposer only; re-validated; audited as `agent_action_edited`).
- Designed with the ECC `code-architect` agent, reviewed with the `code-review` skill. Verified review findings, all fixed with tests except where noted:
  - a suggested experience range contradicting HR's ("8+ years" with a suggested 4-7) failed the whole draft;
  - employees asking for leave "for a job interview" or "for my visa application" were refused as a recruitment question (2 evaluation cases added; 287/287);
  - "hiring summary for this week" asked which job when there were several jobs;
  - a card kept offering Accept after the server had failed the action;
  - kept by your decision: no create form on the Recruitment page, so with the assistant turned off (`AGENT_CHAT_ENABLED=false`) jobs can only be created through the API.

### After testing the AI path (Groq, `openai/gpt-oss-120b`)

- **Preferred skills no longer repeat required ones.** The model sometimes listed a required skill again as preferred. Suggested preferred skills that are already required are dropped (if none are left, the field is not suggested), and the draft itself removes any preferred skill that matches a required one, ignoring case, also after an edit. Test: `test_preferred_skills_never_repeat_required_ones`.
- **Job drafts are faster.** With the AI model, a draft took about 30 seconds: one model call to pick the tool, one to write the suggestions, and a third whose answer was thrown away, because the assistant writes the follow-up question itself. That third call is gone. The chat also says "Drafting the job posting… this can take up to half a minute." while it waits, and any answer slower than 8 seconds shows "Still working… the AI model is taking a moment." Tests: the LLM job-draft test checks that the model is called once; a new `AgentChat` test covers the wait messages.
- **Maximum experience stays removed**, as decided above: "4-6 years" is saved as a minimum of 4.

## Automatic resume screening (added after manual testing)

Asked for by the user after reviewing a candidate whose page showed "ATS pending" and an assessment waiting for HR: matching a resume with the job description should happen on its own, with a match percentage, a recommendation and help for the next step.

- **Every application is screened when it arrives** (`services/screening.py`, called from `application_processing`). It reuses the evidence-based assessment (`shortlisting.assess_candidate`): the match % is its overall score and the recommendation comes from its eligibility (eligible → **shortlist**, needs review → **review**, not eligible → **not a fit**; "not a fit" needs a semantic or AI check, never wording alone). The AI model never decides these.
- **Insights:** a summary, strengths, gaps, an experience note and 3–5 interview questions. With an AI model they are written from the redacted resume (capped at 8,000 characters, sent as data, validated JSON, no protected attributes); without one, or if the answer is unusable, they are written from the assessment. The candidate page says which.
- **Per-job rule** (`auto_screen`, `auto_screen_min_match` 50–100, default 70, off by default): a new application recommended for the shortlist at or above the minimum moves to **Screening** once (`auto_screened_at`, audited as `application_auto_screened`). Turning the rule on applies it to applications already waiting. **Nobody is rejected automatically**; HR can move anyone back.
- **Accepting recommendations:** on the candidate page (one) or in the job's **Screening** panel (ticked rows, best match first): shortlist → Screening, not a fit → rejected (asks first), review is left to HR. The request sends what HR saw (`expected`); an application whose recommendation changed since is skipped. Audited as `screening_recommendation_accepted`.
- **Kept current:** changing a job's criteria marks its open applications stale; the `rescreen_applications` job (every 5 minutes, 5 per run, claimed so only one process screens each) screens them again and also writes insights for applications from before this change. **Re-screen** on the candidate page does it at once; if the resume file can't be read the earlier result is kept (409).
- **HR assistant:** "who should I shortlist for Data Analyst?", "screening results for …", "best matches for …" read `screening_results`; "accept the recommendations for Data Analyst" proposes `accept_screening` (confirm to apply; it rejects only when the message says "reject the rest"). New evaluation cases (304 in total).
- **API:** `GET /recruitment/jobs/{id}/screening`, `POST /recruitment/jobs/{id}/screening/accept` (`application_ids`, `expected`), `POST /recruitment/applications/{id}/screen`; jobs gain `auto_screen` and `auto_screen_min_match`; applications gain `screening` and `processing_error`.
- **Reviewed with the `code-review` skill** (9 findings, all verified and fixed with regression tests): accepting from an old page could apply a changed recommendation; a missing resume file replaced a good assessment; applications whose processing failed were never screened (and the page never showed why: `processing_error` was not returned); rerunning the shortlist left old insights; "screening" in a leave request was routed to recruitment; "Can you re-run the shortlist…?" was refused as a question; the rule form showed on closed jobs; two processes could screen the same application; the background job had no time limit.
- Tests: new `tests/test_screening.py` (17), `components/Screening.test.jsx` (6).

**Try it:** open a job's **Screening** panel on the Candidates page: candidates are ranked by match with a recommendation and summary. Tick the rule, set 60%, **Save rule**: strong matches waiting move to Screening. Open a candidate: the match, strengths, gaps and interview questions are on the page with **Accept** and **Re-screen**. In the HR assistant ask "who should I shortlist for <job>?".

## HR assistant chat history (added after manual testing)

Asked for by the user: chats disappeared on reload or when leaving the page, although the server already kept them.

- **History:** the HR assistant page lists your chats beside the conversation, newest first; employees open it with **History** in the floating panel. Search (titles and messages), rename (✎), delete (×, asks first; changes confirmed in the chat stay). Chats are kept 90 days after their last message.
- **Carry on:** opening a chat restores its messages with their cards in their current state (a confirmed leave shows Done; a job draft shows once, on its latest reply) and reloads interview plans. The next message continues that chat, so follow-ups like "and the trainee role?" keep their context. The chat you had open reopens after a reload.
- **API:** `GET /agent/conversations?q=`, `PATCH /agent/conversations/{id}` (`title`), `DELETE /agent/conversations/{id}`; conversation messages return `actions` and `plan_ids`. Rename and delete are audited.
- Tests: `tests/test_agent.py` (2 new), `components/AgentChatHistory.test.jsx` (6).

**Try it:** open the HR assistant, ask two questions, reload the page: the chat is still there and selected in **Chat history**. Press **New chat**, ask something else, then click the first chat and ask a follow-up. Rename one with ✎ and search for a word from its answer.

## Password reset for employee accounts (added after manual testing)

Asked for after an employee's forgotten password could only be changed in the database by hand.

- **Admins only:** the employee page's Self-service card has **Reset password** (asks first). It shows a one-time link (also emailed to the employee when email is set up) and the last link's status: not used yet, password changed, replaced, expired, or closed because the account was deactivated.
- **The employee chooses the password** on `/reset-password` (12+ characters, typed twice). Opening the link changes nothing; the old password works until the form is sent. Afterwards every session is signed out, including the notification bell's live connection, and the employee gets a notice (and an email when set up).
- **API:** `POST` / `GET /employees/{id}/password-reset` (admin), `POST /auth/password-reset/check`, `POST /auth/password-reset`. New collection `password_resets` (token hashes only, kept 90 days); `PASSWORD_RESET_EXPIRY_HOURS` (default 24).
- Tests: `tests/test_password_resets.py` (7), a WebSocket test in `test_notifications.py`, `pages/ResetPasswordPage.test.jsx` (3), 2 in `EmployeeDetailPage.test.jsx`.

**Try it:** sign in as an admin, open an employee who has an account (People), press **Reset password**, copy the link and open it in a private window. Set a new password: the employee's open sessions sign out, the old password stops working and the new one works. Press Reset password again: the earlier link stops working.

## Files

- Backend:
  - new: `services/agent/base.py`, `specialists.py`, `recruitment_tools.py`, `rules.py`, `turn.py`;
  - changed: `services/agent/supervisor.py` (rewritten around specialists), `actions.py` (guard and prepare hooks), `tools.py` (re-exports `base`, registers the recruitment tools), `store.py` (specialist on conversations and runs), `services/agent_tools.py` and `services/recruitment_agent.py` (shared helpers; name search fix), `schemas/agent.py` (`specialist`, `plans`).
- Tests: new `tests/test_agent_specialists.py` (16 tests) and `tests/agent_eval/` (1 test, 287 cases); changed `tests/test_agent.py` (one assertion, above) and `tests/test_employee_accounts.py` (real clock).
- Frontend: `components/AgentChat.jsx` (specialist label, plan cards, recruitment prompts), `components/RecruitmentAssistant.jsx` (exports `ToolResult`), `pages/AssistantPage.jsx` (text), `styles/features.css` (`.agent-specialist`, `.agent-plan`), `components/AgentChat.test.jsx` (+1 test).

## Verified

- Backend tests: 254 passed (including the evaluation). Frontend: 61 passed (20 files), production build clean.
- Follow-up questions, HTTP smoke test against `peopleflow_smoke` (rules path), 9/9: a draft asks its first question; seven answers fill it (department, description, responsibilities, skills, experience, deadline "keep"); the review prompt; no job before Accept; Accept saves it with the answers; it publishes; "cancel" drops another draft. The database was dropped afterwards.
- HTTP smoke test against a throwaway database (`peopleflow_smoke`, console email, no LLM), 18/18, run before the code review fixes (those are covered by the tests above):
  - admin: list jobs, hiring summary, a name search that finds only that candidate;
  - stage change proposed, unchanged until Confirm, then moved;
  - job draft proposed, then saved as a draft;
  - scheduling goes to the Recruitment specialist;
  - the leave queue goes to Time and headcount to People;
  - employee (signed up by invitation): balances go to Time and payslips to Payroll; a recruitment question gets General with no tools and no candidate names;
  - the conversation list shows the specialist;
  - the old `POST /recruitment/assistant` still answers.

  The database was dropped afterwards.

## Test it yourself

**Job drafts (added after testing):**
1. HR assistant → "create a job for QA Lead". The assistant asks one question at a time: team, description, responsibilities, required skills, preferred skills, minimum experience, deadline. Answer each in the chat (try "skip" on preferred skills, "lots" on experience to see it ask again, "keep" on the deadline). The single card below fills in as you answer; then it says "That's everything" and the card waits for **Accept**.
   - With details up front ("create a job for QA Lead with 3+ years, skills: Selenium, Pytest") those questions are skipped. Say "cancel" at any point to drop the draft.
2. Press **Edit**, change the department, **Save changes**: the card updates, nothing is created yet. Press **Accept**: the job appears on the Recruitment page as a draft with all fields. Press **Publish role**.
3. Ask again for "QA Lead": it says the job already exists. Ask for another job and press **Reject**: nothing is created.
4. Recruitment page: no create form, only the pointer to the HR assistant; **Edit details** still works on draft and published jobs.


Use a throwaway database as in [RUN_AND_TEST.md §4](../RUN_AND_TEST.md#4-testing-a-phase-by-hand-without-touching-your-real-data). To try the rules path (no LLM), also set `LLM_PROVIDER= LLM_API_KEY= AGENT_API_KEY= AGENT_API_BASE_URL=` in that terminal. Your `.env` has the older `AGENT_*` LLM settings, and the assistant uses them when they're present. To see candidates in the assistant, add a job on the **Recruitment** page and an application or two (the public apply page works).

1. **Recruitment in the HR assistant** (sign in as the smoke admin, open **HR assistant**):
   1. Press **Hiring summary**, then **List open jobs**. Each answer is labelled **RECRUITMENT**.
   2. Ask "find candidate <first name>": only that person is listed, with a `ref`.
   3. Ask "move application <ref> to screening": a card appears. The candidate's page still shows the old stage. Press **Confirm**: the stage changes.
   4. Ask "create a job for QA Lead" → **Confirm** → the Recruitment page lists *QA Lead* as a draft.
   5. With interview rounds configured for a job, ask "schedule Technical Interview 1 for <job> candidates": a plan card with **Confirm plan and book** appears. Nothing is booked until you press it.
2. **Other specialists:** "Pending leave requests" is labelled **LEAVE AND ATTENDANCE**, "Headcount" **PEOPLE**, "Unread notifications" **GENERAL**.
3. **Employees can't reach recruitment:** sign in as an employee (invite one from their People page), open the ✦ assistant and ask "show candidates for <job>". The answer is labelled **GENERAL**, lists what the assistant can do and names no candidate.
4. **Evaluation report:** run the command in section 4 above and read the per-role numbers and any misses.
5. **Clean up:** stop the backend and drop `peopleflow_smoke`.

## Not in this phase

- **Follow-ups that refer to an earlier plan.** In the HR assistant, "these candidates" doesn't yet refer back to the previous scheduling plan. The old Recruitment assistant does this through its `context`.
- **The LLM path's routing isn't measured.** The evaluation covers the rules path only, because the LLM path needs a provider and costs money per run. The LLM sees only the specialist's tools, so it can't wander into another area, but it can still pick the wrong tool within one specialist.
- **Policy questions** ("how many days of maternity leave do we give?") come with the Policy specialist in Phase 2.
