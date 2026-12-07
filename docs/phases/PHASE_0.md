# Phase 0: close the open risks

Status: **implemented on 2026-12-07, waiting for your local testing.** Plan: [MULTI_AGENT_HRMS_PLAN.md](../MULTI_AGENT_HRMS_PLAN.md), Phase 0. How to run things: [RUN_AND_TEST.md](../RUN_AND_TEST.md).

Agents act with the signed-in person's rights, so these holes had to close before more agents are added.

## What changed

### 1. Employee signup proves the email belongs to the person

Before: anyone who knew a current employee's work email could create that employee's account. Now there are two ways in, and both prove the email:

| Way | Who starts it | What happens |
|---|---|---|
| **HR invitation** | HR, from the employee's page ("Self-service" panel → **Invite to self-service**) | A one-time link (`/signup?invite=…&email=…&type=employee`) is emailed to the work email and shown once to HR to copy. Opening it and choosing a password creates the account. Valid `HR_INVITE_EXPIRY_DAYS` (default 7). A new link replaces the old one. |
| **Email verification** | The employee, on the signup page ("I'm an employee") | They enter their work email and a password. Nothing is created yet. If the email belongs to a current employee without an account, a link (`/verify-email?token=…`) is emailed to it, valid `SIGNUP_VERIFICATION_EXPIRY_HOURS` (default 24). The account is created only when they open it and press **Confirm and create account**. |

Details:
- The verification reply is the same whether or not the email is in the directory, so signup can't be used to find out who works here. At most one email per address per minute; only the newest link works.
- Signing up as an employee without an invitation now returns 403 and points to these two ways.
- When email is not set up at all, self-signup returns 503 ("Ask HR to send you an invitation link"). HR invitations still work: HR copies the link.
- Employee records show `has_account`.
- Audit events: `employee_invite_created`, `employee_signup_verification_sent`, `employee_account_created` (with `method: invitation` or `email_verification`).

### 2. Leave decisions: administrators or the direct manager, never your own

- From the HR side, only **administrators** approve or reject leave. Recruiters see the requests, with "Waiting for the manager or an administrator" in place of the buttons, and get 403 from the API.
- Managers still decide their direct reports' leave from self-service.
- **Nobody decides their own request**, admins included (matched by employee record, account or email).
- Recruiters can cancel only *pending* requests; cancelling approved leave (which changes pay) is admin-only.
- When an employee has no manager with an account, the "leave applied" notification goes to administrators only.
- The HR assistant no longer offers the leave-decision tool to recruiters.
- Each request now carries `can_decide`, so the screen shows the buttons only to people who may use them.

### 3. Invitations are emailed

HR (recruiter) invitations from Team access, and the new employee invitations, are emailed when email is set up. The link is still shown once to copy, and the page says whether the email went out.

`EMAIL_BACKEND=console` (new) writes emails to the backend console instead of sending them, for local testing.

### 4. Paginated recruitment lists

`GET /recruitment/applications` and `GET /interviews` now return `{items, total, page, page_size}` (`page_size` default 25, max 100). The Recruitment and Interviews pages have Previous/Next controls. `active_only=true` lists candidates still in the running for the interview picker.

Expired meeting links are retired by a background job every 5 minutes (`expire_meetings`) instead of during the list request, so listing interviews never waits on Zoom.

### 5. Document expiry reminders retry what didn't arrive

If the employee was told but HR wasn't (or the other way round), the job remembers who is still owed the reminder (`expiry_reminder_retry`) and tries them again on the next run, instead of marking the document done.

### 6. Documentation

`TECHNICAL_DOCUMENTATION.md` now begins its stack section with a "Stack as built" table matching the plan. New: this file and [RUN_AND_TEST.md](../RUN_AND_TEST.md).

## Files

- Backend:
  - new `services/employee_accounts.py`;
  - changed `services/invites.py`, `services/leave.py`, `services/scheduler.py`, `services/email_notifications.py`, `services/agent/tools.py` and `supervisor.py`;
  - routers `auth.py` (`POST /auth/signup/verify-email`, `POST /auth/signup/verify-email/confirm`), `employees.py` (`GET`/`POST /employees/{id}/invite`), `recruitment.py`, `interviews.py`;
  - config `EMAIL_BACKEND`, `SIGNUP_VERIFICATION_EXPIRY_HOURS`;
  - collection `signup_verifications` (deleted automatically when expired).
- Frontend:
  - new `pages/VerifyEmailPage.jsx` and `components/InviteLinkCard.jsx`;
  - changed `SignupPage`, `EmployeeDetailPage` (Self-service panel), `LeavePage`, `CandidatesPage`, `InterviewsPage`, `DashboardPage`, `TeamAccessPage`, `App.jsx` (`/verify-email` route).

## Verified

- Backend tests: 221 passed. Frontend: 53 passed (19 files), production build clean.
- HTTP smoke test against a throwaway database (`peopleflow_smoke`, console email), 21/21. It covered:
  - signup without an invite is refused;
  - invite, then signup, then the link refused the second time;
  - `has_account` is set;
  - verification gives the same reply for known and unknown emails, the link is read from the console log, confirming it creates the account, and the second use gives 422;
  - recruiter invite;
  - the employee applies for leave and the manager is notified;
  - the recruiter sees `can_decide=false` and gets 403;
  - the manager sees the request in team approvals;
  - the admin approves;
  - both recruitment lists are paginated;
  - employees get 403 on HR lists.

  The database was dropped afterwards.

## Test it yourself

Use a throwaway database as in [RUN_AND_TEST.md §4](../RUN_AND_TEST.md#4-testing-a-phase-by-hand-without-touching-your-real-data): `EMAIL_BACKEND=console`, seeded employees, the web app on http://localhost:5174. Keep the backend terminal visible: "emails" appear there.

1. **HR invitation for an employee**
   1. Sign in as the smoke admin. Open **People** → *Arjun Nair*. The **Self-service** panel says "No account yet".
   2. Press **Invite to self-service**. A link appears (and the backend console shows the email). The panel shows "Last invitation: Invitation sent".
   3. Sign out, open the link. "I'm an employee" is selected and the email is filled in. Choose a password (12+ characters) → you land on Arjun's self-service profile.
   4. Open the same link again → refused ("This invitation is used").
   5. Sign in as admin again: Arjun's panel now says he has an account.
2. **Email verification**
   1. Signed out, open `/signup`, keep "I'm an employee", enter `sneha.patil@example.com` and a password → **Email me a confirmation link** → "Confirm your email".
   2. Copy the `/verify-email?token=…` link from the backend console, open it, press **Confirm and create account** → Sneha's profile.
   3. Try `/signup` with `nobody@example.com`: you get the same "check your email" screen, and no email appears in the console.
   4. Open the used link again → "This link is invalid or has expired".
3. **Leave decisions**
   1. As admin, open **Team access**, invite `recruiter@example.com`, sign up with that link in a private window.
   2. As Sneha (self-service → Leave), apply for a casual leave day next week. Arjun, her manager, gets a bell notification.
   3. As the recruiter, open **Leave**: the request shows "Waiting for the manager or an administrator" and no Approve button.
   4. As Arjun (self-service → Leave → My team), or as admin (**Leave**), approve it.
4. **Paginated lists:** with more than 25 applications or interviews, **Recruitment** and **Interviews** show Previous/Next. The counters show the total, not just the page.
5. **Clean up:** stop the backend and drop `peopleflow_smoke`.

## Not in this phase

- Email delivery itself is only as reliable as your SMTP settings. With `EMAIL_BACKEND=smtp` and no SMTP host, self-signup is off (503) and HR copies invitation links.
- Expiry reminders still go in-app only (no email).
