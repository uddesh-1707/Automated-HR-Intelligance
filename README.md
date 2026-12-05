
# HRMS Automated Intelligence — Recruitment MVP

This repository contains the first implementation of the recruitment MVP described in [`TECHNICAL_DOCUMENTATION.md`](./TECHNICAL_DOCUMENTATION.md) and [`PROJECT_STRUCTURE_AND_FEATURES.md`](./PROJECT_STRUCTURE_AND_FEATURES.md).

The implementation follows a **FastAPI + React/Vite + MongoDB** architecture. It currently covers recruitment workflows only and does not implement every HR module described in the broader architecture.

## Table of Contents

- [MVP Features](#mvp-features)
- [Technology Stack](#technology-stack)
- [Prerequisites](#prerequisites)
- [Local Setup](#local-setup)
- [Environment Configuration](#environment-configuration)
- [Recruitment Workflows](#recruitment-workflows)
- [Optional Integrations](#optional-integrations)
- [API Overview](#api-overview)
- [Security and Data Privacy](#security-and-data-privacy)
- [Testing](#testing)
- [Troubleshooting](#troubleshooting)
- [Current Limitations](#current-limitations)

## MVP Features

### 1. HR Authentication and Authorization

- HR (recruiter) signup is invite-only: an administrator creates a one-time invitation link on the Team access page.
- Employees sign up with the work email that is already in the employee directory.
- Administrator accounts are configured through backend bootstrap settings.
- Passwords are securely hashed using Argon2.
- API authentication uses expiring JWT tokens.
- Protected HR routes require valid bearer-token authentication.

### 2. Job Management and Applications

- Create, edit, publish, close, and archive job openings.
- Configure job descriptions, responsibilities, skills, mandatory qualifications, deadlines, and custom questions.
- Configure a weighted ATS scoring model totaling 100 points.
- Generate public application URLs for published jobs.
- Validate application dates, job status, and required questions on the backend.
- Prevent duplicate applications using normalized candidate email and job.

### 3. Resume Upload and Parsing

- Supports PDF, DOCX, and UTF-8 TXT resumes.
- Default maximum resume size: 5 MB.
- Stores resumes in a private directory rather than a publicly accessible folder.
- Extracts text-backed email addresses, phone numbers, known skills, experience phrases, and education lines.
- Candidate names and job titles come from submitted application forms.
- Applications initially enter the `needs_review` status.
- HR can review and edit extracted candidate information.

### 4. Semantic ATS Matching

- Uses an OpenAI-compatible embeddings provider and Pinecone.
- Stores resume embeddings in a shared Pinecone index.
- Retrieves criterion-specific evidence for job requirements.
- Generates weighted assessments stored in MongoDB.
- Supports retrying failed or pending matching processes.
- Does not generate fabricated semantic scores when required services are unavailable.
- Distinguishes `not_evidenced` from `contradicted` requirements.

### 5. Recruitment Pipeline

- Search and filter candidate applications.
- View candidate profiles and resume details.
- Download resumes through authenticated HR routes.
- Track candidate application and interview statuses.
- Generate explainable resume-shortlisting assessments.
- Configure weighted scoring criteria and thresholds.

### 6. Interview Management

- Configure multiple interview rounds.
- Set interviewer email addresses, duration, prerequisites, working hours, and slot intervals.
- Generate interview scheduling plans.
- Require explicit HR confirmation before saving schedules and sending emails.
- Generate unique interviewer evaluation links.
- Support `Passed`, `Failed`, and `On Hold` evaluation outcomes.
- Automatically determine eligibility for subsequent rounds using recorded outcomes.

**Current interview workflow:** Interviews are scheduled and confirmed through email. Google Calendar is optional and read-only for interviewer/HR availability checks. The application does not create Google Calendar events or invitations.

### 7. AI Recruitment Assistant

- Uses a configured LLM provider.
- Supports bounded MongoDB search and semantic-evidence lookup.
- Prepares interview scheduling plans.
- Drafts candidate emails.
- Uses backend authorization and validation for tool execution.
- Requires explicit HR confirmation before booking interviews.
- Restricts assistant functionality to HR-related tasks.

## Technology Stack

| Component | Technology |
|---|---|
| Frontend | React.js, Vite |
| Backend | Python, FastAPI |
| Database | MongoDB |
| Authentication | JWT, Argon2 |
| Resume Processing | PDF, DOCX, TXT parsing |
| Semantic Search | OpenAI-compatible Embeddings, Pinecone |
| AI Assistant | OpenAI-compatible LLM providers |
| Email | SMTP |
| Calendar Availability | Google Calendar API (optional, read-only) |
| Meeting Integration | Zoom OAuth / Webhook |
| Testing | Pytest, Frontend Test Framework |

## Prerequisites

Install the following before starting:

- Python compatible with backend requirements.
- Node.js and npm.
- MongoDB local installation or MongoDB Atlas account.
- Git.
- PowerShell for the Windows commands below.

External services such as Pinecone, an LLM provider, SMTP, Google Calendar, and Zoom are optional.

## Local Setup

### 1. Clone the Repository

```bash
git clone YOUR_REPOSITORY_URL
cd YOUR_REPOSITORY_NAME
```

### 2. Backend Setup

Open PowerShell from the repository root:

```powershell
cd backend

python -m venv .venv

.\.venv\Scripts\Activate.ps1

python -m pip install -r requirements-dev.txt

if (-not (Test-Path ..\.env)) {
    Copy-Item ..\.env.example ..\.env
}
```

Configure the repository-root `.env` file.

Start the backend:

```powershell
uvicorn app.main:app --reload
```

Backend URL:

`http://localhost:8000`

API documentation:

`http://localhost:8000/docs`

The backend connects to MongoDB, verifies connectivity, and creates required indexes during startup.

### 3. Frontend Setup

Open another PowerShell terminal:

```powershell
cd frontend

Copy-Item .env.example .env.local

npm install

npm run dev
```

Frontend URL:

`http://localhost:5173`

Configure `VITE_API_URL` to point to the backend `/api/v1` base URL.

Configure backend `FRONTEND_ORIGIN` to match the frontend origin.

## Run with Docker

The whole stack (MongoDB, API, and the web app behind nginx) runs with Docker Compose:

1. Copy `.env.example` to `.env` and set at least `JWT_SECRET_KEY`, `BOOTSTRAP_ADMIN_EMAIL` and `BOOTSTRAP_ADMIN_PASSWORD`.
2. Run `docker compose up --build`.
3. Open http://localhost:8080.

nginx serves the React app and proxies `/api` (including the live notifications WebSocket) to the backend, so the browser only talks to one origin. Resumes and employee documents are stored on a Docker volume, never in an image.

GitHub Actions (`.github/workflows/ci.yml`) runs the backend and frontend tests, the production build, and both image builds on every pull request.

## Environment Configuration

Configure the following variables in the repository-root `.env` file.

### Required Configuration

| Variable | Description |
|---|---|
| `JWT_SECRET_KEY` | **Required** (32+ characters). Secret used to sign JWT tokens; the backend won't start without it |
| `MONGODB_URI` | MongoDB connection URI |
| `MONGODB_DATABASE` | MongoDB database name; default is `peopleflow` |
| `BOOTSTRAP_ADMIN_EMAIL` | Initial administrator email |
| `BOOTSTRAP_ADMIN_PASSWORD` | Initial administrator password |
| `FRONTEND_ORIGIN` | Frontend origin |
| `PUBLIC_APPLICATION_URL` | Public application form URL |
| `RESUME_STORAGE_DIR` | Private resume storage directory |

Generate a secure JWT secret:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Use a unique bootstrap administrator password with at least 12 characters.

### Optional Configuration

| Feature | Environment Variables |
|---|---|
| Google Forms | `GOOGLE_FORMS_INTEGRATION_SECRET` |
| Semantic Matching | `EMBEDDING_API_KEY`, `PINECONE_API_KEY` |
| Pinecone | `PINECONE_INDEX_NAME`, `PINECONE_CLOUD`, `PINECONE_REGION` |
| AI Assistant | `AGENT_API_KEY`, `AGENT_MODEL`, `AGENT_API_BASE_URL` |
| LLM Provider | `LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY`, `LLM_BASE_URL` |
| SMTP | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_STARTTLS` |
| Google Calendar | `GOOGLE_CALENDAR_SERVICE_ACCOUNT_FILE` and configured calendar IDs |
| Zoom | `ZOOM_ACCOUNT_ID`, `ZOOM_CLIENT_ID`, `ZOOM_CLIENT_SECRET` |
| Meeting Provider | `MEETING_PROVIDER` |

Never commit `.env` files, API keys, database credentials, or service-account JSON files.

## Recruitment Workflows

### 1. Administrator and HR Login

1. Start the backend and frontend.
2. Sign in using the bootstrap administrator credentials.
3. Open **Team access** and invite HR teammates by email. Send each person the one-time link.
4. They sign up from the link and get the recruiter role. Signup without an invitation is refused.

### 2. Create and Publish Jobs

1. Navigate to **Recruitment**.
2. Select **Open a role**.
3. Enter job details and responsibilities.
4. Add required and preferred skills.
5. Configure mandatory qualifications.
6. Configure scoring weights and custom questions.
7. Save the job as a draft.
8. Publish the job to generate a public application URL.

### 3. Candidate Applications

Candidates can apply through:

- Public job application forms.
- Configured Google Forms integration.

The backend validates job status, application deadlines, required questions, and duplicate submissions.

Applications are initially stored with `needs_review` status.

### 4. Resume Shortlisting

The shortlist assessment can evaluate:

- Required and preferred skills.
- Exact skill matches.
- Synonyms and abbreviations.
- Spelling variations.
- Semantic evidence.
- Relevant projects and internships.
- Job responsibility alignment.
- Experience and education evidence.
- Configurable scoring weights and thresholds.

The system distinguishes missing evidence from contradictory evidence. Shortlisting is decision support, not automatic rejection.

### 5. Interview Scheduling

The current workflow is email-based.

1. Configure interview rounds and prerequisites.
2. Select eligible candidates.
3. Generate an interview scheduling plan.
4. Review the proposed candidate and interviewer slots.
5. Explicitly confirm the plan.
6. HRMS saves interview details and sends notification emails.
7. Interviewers receive unique evaluation links.
8. Interviewers submit feedback and an outcome.
9. Candidates with a recorded `Passed` outcome can become eligible for the next configured round.

Candidate calendar availability is not checked.

Google Calendar can optionally provide read-only interviewer/HR availability information. Interview events and invitations are not created through Google Calendar.

### 6. Interview Evaluation

Interviewers access:

`/evaluate/<token>`

The evaluation page:

- Does not require an HR login.
- Displays relevant candidate and resume information.
- Uses unique, expiring evaluation tokens.
- Supports `Passed`, `Failed`, and `On Hold`.
- Records interviewer feedback.
- Requires recorded prerequisite passes for subsequent rounds.

Sending an interview email does not automatically mark a candidate as passed.

### 7. Meeting Link Generation

Supported configurations:

- `zoom`: Uses server-to-server OAuth.
- `webhook`: Uses an external meeting service.
- `none`: Does not generate a meeting link.

The webhook provider must return a response containing:

```json
{
  "join_url": "https://meeting.example/join/...",
  "meeting_id": "meeting-123"
}
```

HRMS does not fabricate meeting URLs when the provider is unavailable.

### 8. Candidate Email Automation

HR can prepare, edit, preview, and delete unsent candidate email drafts.

Emails require explicit HR approval before sending.

Interview confirmation sends candidate and interviewer notifications after HR approves the scheduling plan.

SMTP must be configured for actual email delivery.

Email sending is protected by idempotency keys and delivery-status tracking. SMTP acceptance does not guarantee final inbox delivery.

## Optional Integrations

### Google Forms and Google Drive

The integration uses Google Apps Script to retrieve uploaded resumes from Google Drive and send them to the protected HRMS backend endpoint.

Required Google Form fields:

| Field | Type | Required |
|---|---|---|
| Candidate name | Short answer | Yes |
| Email address | Email validation | Yes |
| Phone number | Short answer | No |
| Job title | Dropdown | Yes |
| Resume | File upload | Yes |

Supported resume formats: PDF, DOCX, and TXT.

Configuration steps:

1. Set `GOOGLE_FORMS_INTEGRATION_SECRET` in the backend `.env`.
2. Open **Application intake** in HRMS.
3. Copy the provided Apps Script example.
4. Configure the backend HTTPS endpoint.
5. Set `HRMS_INTEGRATION_SECRET` in Apps Script project properties.
6. Create an installable `onFormSubmit` trigger.
7. Authorize Google Drive and external request permissions.
8. Submit a test application.
9. Verify the application appears in **Needs review**.

The integration endpoint remains disabled when the secret is not configured.

### Google Calendar Availability

Google Calendar is optional and read-only.

To enable availability checks:

1. Create or select a Google Cloud project.
2. Enable the Google Calendar API.
3. Create a service account.
4. Store its JSON key securely outside the repository.
5. Configure `GOOGLE_CALENDAR_SERVICE_ACCOUNT_FILE`.
6. Share required interviewer and HR calendars with the service-account email using read permissions.
7. Configure the corresponding calendar IDs.
8. Restart the backend and verify calendar access.

If Calendar is unavailable, scheduling uses HRMS bookings only.

## API Overview

All API routes use the `/api/v1` prefix.

| Module | Endpoint |
|---|---|
| Login | `POST /auth/login` |
| Signup | `POST /auth/signup` |
| HR invitations (admin) | `/auth/invites` |
| Current User | `GET /auth/me` |
| Jobs | `/recruitment/jobs` |
| Applications | `/recruitment/applications` |
| Dashboard | `/recruitment/dashboard/summary` |
| Public Jobs | `GET /recruitment/public/jobs/{public_token}` |
| Public Applications | `POST /recruitment/public/jobs/{public_token}/applications` |
| Resume Download | `/recruitment/applications/{application_id}/resume` |
| Semantic Matching | `/recruitment/applications/{id}/rerun-matching` |
| Matching Details | `/recruitment/applications/{id}/match-details` |
| Google Forms Intake | `POST /recruitment/google-forms/applications` |
| Interviews | `/interviews` |

For complete API schemas and request examples, use:

`http://localhost:8000/docs`

## Security and Data Privacy

- Passwords are hashed using Argon2.
- API authentication uses expiring JWT tokens.
- Administrator accounts are created through backend bootstrap configuration.
- Candidate information is stored separately from applications.
- MongoDB unique indexes enforce candidate and application uniqueness.
- Original resume text is not copied into MongoDB.
- Resume files are stored in private storage.
- Resume metadata and SHA-256 digests are stored in MongoDB.
- Emails, phone numbers, and candidate names are redacted before resume chunks are sent to Pinecone.
- Interview evaluation tokens are stored as hashes and have an expiry.
- Backend tools enforce server-side authorization.
- External AI providers receive candidate information and tool results used in conversations; use an organization-approved provider.
- ATS scores and AI assessments are decision-support tools and should be reviewed by HR.

## Testing

### Backend Tests

Run from the `backend` directory:

```powershell
pytest
```

Backend tests cover:

- Authentication.
- Invite-only HR signup.
- Google Forms secret and payload validation.
- Private resume storage and downloads.
- Duplicate applications.
- Resume parsing.
- Interview validation and status transitions.

### Frontend Tests

Run from the `frontend` directory:

```powershell
npm test
```

### Frontend Production Build

```powershell
npm run build
```

Frontend tests cover signup fields, API authorization headers, and visible API errors.

## Troubleshooting

### MongoDB Connection Error

- Verify that MongoDB is running.
- Check `MONGODB_URI`.
- Verify Atlas network access settings.
- Verify database credentials and permissions.

### Google Forms Integration Error

- Verify that the backend integration secret is configured.
- Verify that Apps Script and backend secrets match.
- Check the HTTPS endpoint.
- Verify trigger permissions.
- Check Apps Script execution logs and backend logs.

### Semantic Matching Pending

- Verify `EMBEDDING_API_KEY`.
- Verify `PINECONE_API_KEY`.
- Check Pinecone index name, region, cloud, and dimensions.
- Inspect backend logs.
- Retry matching from the candidate details page.

### Google Calendar Access Error

- Verify the Google Calendar API is enabled.
- Verify the service-account key file.
- Verify calendar IDs.
- Share the required calendars with the service-account email using read permissions.
- Restart the backend.

### SMTP Email Error

- Verify SMTP host and port.
- Verify username and password.
- Check sender email permissions.
- Verify TLS settings and outbound connectivity.
- Check the email delivery status in HRMS.

Do not blindly retry ambiguous SMTP failures marked `unknown`.

### Meeting Link Error

- Verify `MEETING_PROVIDER`.
- Check Zoom OAuth credentials or webhook configuration.
- Verify the webhook returns both `join_url` and `meeting_id`.
- Inspect backend logs.

## Current Limitations

- Only the recruitment MVP is implemented.
- Employee management, payroll, onboarding, performance, compliance, and analytics modules remain outside the current scope.
- Resume parsing is deterministic and text-based; OCR and LLM-based resume parsing are not implemented.
- Semantic matching requires both embeddings and Pinecone configuration.
- Background resume processing uses FastAPI background tasks; a durable task queue is not included.
- Google Calendar is optional and read-only for interviewer/HR availability.
- Interview scheduling and notifications use email rather than Google Calendar events.
- Actual email delivery requires valid SMTP configuration.
- Automatic meeting-link generation requires a configured Zoom or webhook provider.
- The AI recruitment assistant requires a configured LLM provider.

## Documentation

For additional implementation details, refer to:

- [Technical Documentation](./TECHNICAL_DOCUMENTATION.md)
- [Project Structure and Features](./PROJECT_STRUCTURE_AND_FEATURES.md)

---

**HRMS Automated Intelligence — Recruitment MVP**

