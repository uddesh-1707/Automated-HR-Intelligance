"""MongoDB collection names and startup index definitions."""

from uuid import uuid4

from pymongo.database import Database


USERS = "users"
JOBS = "jobs"
CANDIDATES = "candidates"
APPLICATIONS = "applications"
INTERVIEWS = "interviews"
AUDIT_LOGS = "audit_logs"
EMAIL_LOGS = "email_logs"
INTERVIEW_PLANS = "interview_plans"
PROGRESSION_OVERRIDES = "progression_overrides"
EVALUATION_TOKENS = "evaluation_tokens"
EMPLOYEES = "employees"
DEPARTMENTS = "departments"
EMPLOYEE_HISTORY = "employee_history"
COUNTERS = "counters"
ATTENDANCE = "attendance"
HOLIDAYS = "holidays"
SETTINGS = "settings"
LEAVE_TYPES = "leave_types"
LEAVE_REQUESTS = "leave_requests"
LEAVE_ADJUSTMENTS = "leave_adjustments"
LEAVE_DELEGATIONS = "leave_delegations"
PAYROLL_RUNS = "payroll_runs"
PAYSLIPS = "payslips"
EMPLOYEE_DOCUMENTS = "employee_documents"
POLICIES = "policies"
POLICY_ACKNOWLEDGEMENTS = "policy_acknowledgements"
HR_INVITES = "hr_invites"  # HR (recruiter) and employee account invitations, told apart by "role"
SIGNUP_VERIFICATIONS = "signup_verifications"
PASSWORD_RESETS = "password_resets"  # admin-started reset links for employee accounts (token hashes only)
NOTIFICATIONS = "notifications"
SCHEDULER_JOBS = "scheduler_jobs"
AGENT_CONVERSATIONS = "agent_conversations"
AGENT_RUNS = "agent_runs"
AGENT_ACTIONS = "agent_actions"
EMBEDDING_CACHE = "embedding_cache"  # text vectors by hash of (model, dimensions, version, text): resume chunks, JD criteria
SHORTLIST_RUNS = "shortlist_runs"  # shortlists ranked in the background (queued -> running -> done | failed)
PIPELINE_TASKS = "pipeline_tasks"  # next steps prepared after hiring events (services/pipeline_triggers.py)
OFFERS = "offers"  # job offers: draft -> approval (admin) -> sent -> accepted / declined (services/offers.py)
ONBOARDINGS = "onboardings"  # one onboarding checklist per new joiner (services/onboarding.py)
ONBOARDING_TEMPLATES = "onboarding_templates"  # checklist templates: "default" plus one per department


def new_id() -> str:
    return str(uuid4())


def ensure_ttl(db: Database, collection: str, field: str, seconds: int) -> None:
    """A TTL index whose lifetime comes from a setting: create it, or change it in place when the setting changed.

    create_index with a different expireAfterSeconds on an existing index fails (IndexOptionsConflict) and would stop
    the API from starting; collMod updates the lifetime without rebuilding the index.
    """
    for index in db[collection].list_indexes():
        if dict(index["key"]) == {field: 1}:
            if index.get("expireAfterSeconds") != seconds:
                db.command("collMod", collection, index={"keyPattern": {field: 1}, "expireAfterSeconds": seconds})
            return
    db[collection].create_index(field, expireAfterSeconds=seconds)


def create_indexes(db: Database) -> None:
    db[USERS].create_index("email", unique=True)
    db[JOBS].create_index("title_normalized", unique=True)
    db[JOBS].create_index("public_token", unique=True, sparse=True)
    db[JOBS].create_index([("status", 1), ("deadline", 1)])
    db[CANDIDATES].create_index("email", unique=True)
    db[APPLICATIONS].create_index(
        [("candidate_id", 1), ("job_id", 1)],
        unique=True,
        name="uq_application_candidate_job",
    )
    db[APPLICATIONS].create_index("stage")
    db[APPLICATIONS].create_index("applied_at")
    db[APPLICATIONS].create_index("status_token_hash", sparse=True)  # the candidate's status link
    db[APPLICATIONS].create_index([("job_id", 1), ("stage", 1), ("ats_score", -1)])
    db[APPLICATIONS].create_index([("processing_status", 1), ("updated_at", 1)])
    db[INTERVIEWS].create_index("application_id")
    db[INTERVIEWS].create_index([("status", 1), ("starts_at", 1)])
    # One interview per application and configured round. "$exists" would also match round_id: null (manual
    # interviews), so only string round ids are covered. An older index with the "$exists" filter is replaced.
    round_filter = {"round_id": {"$type": "string"}}
    existing = db[INTERVIEWS].index_information().get("uq_application_interview_round")
    if existing and existing.get("partialFilterExpression") != round_filter:
        db[INTERVIEWS].drop_index("uq_application_interview_round")
    db[INTERVIEWS].create_index(
        [("application_id", 1), ("round_id", 1)],
        unique=True,
        partialFilterExpression=round_filter,
        name="uq_application_interview_round",
    )
    db[INTERVIEW_PLANS].create_index([("status", 1), ("created_at", -1)])
    db[PROGRESSION_OVERRIDES].create_index(
        [("application_id", 1), ("round_id", 1)],
        unique=True,
        partialFilterExpression={"active": True},
        name="uq_active_progression_override",
    )
    db[PROGRESSION_OVERRIDES].create_index([("application_id", 1), ("created_at", -1)])
    db[EVALUATION_TOKENS].create_index("token_hash", unique=True)
    db[EVALUATION_TOKENS].create_index("interview_id")
    db[AUDIT_LOGS].create_index([("application_id", 1), ("created_at", -1)])
    db[AUDIT_LOGS].create_index([("job_id", 1), ("created_at", -1)])
    db[EMAIL_LOGS].create_index("idempotency_key", unique=True)
    db[EMAIL_LOGS].create_index("retry_of", unique=True, sparse=True)
    db[EMAIL_LOGS].create_index([("application_id", 1), ("delivery_status", 1)])
    db[EMAIL_LOGS].create_index([("application_id", 1), ("created_at", -1)])
    db[EMPLOYEES].create_index("email", unique=True)
    db[EMPLOYEES].create_index("employee_code", unique=True)
    db[EMPLOYEES].create_index([("status", 1), ("department_id", 1)])
    db[EMPLOYEES].create_index("manager_id")
    db[EMPLOYEES].create_index("full_name")
    db[EMPLOYEES].create_index("user_id", unique=True, sparse=True)  # one login per employee
    db[ATTENDANCE].create_index([("employee_id", 1), ("date", 1)], unique=True)  # one record per person per day
    db[ATTENDANCE].create_index("date")
    db[HOLIDAYS].create_index("date", unique=True)
    db[LEAVE_TYPES].create_index("code", unique=True)
    db[LEAVE_REQUESTS].create_index([("employee_id", 1), ("start_date", 1)])
    db[LEAVE_REQUESTS].create_index([("status", 1), ("start_date", 1)])
    db[LEAVE_ADJUSTMENTS].create_index([("employee_id", 1), ("year", 1)])
    db[LEAVE_REQUESTS].create_index([("status", 1), ("current_approver_employee_id", 1)])
    db[LEAVE_REQUESTS].create_index([("status", 1), ("current_due_at", 1)])
    db[LEAVE_DELEGATIONS].create_index([("delegator_employee_id", 1), ("start_date", 1), ("end_date", 1)])
    db[LEAVE_DELEGATIONS].create_index([("delegate_employee_id", 1), ("start_date", 1), ("end_date", 1)])
    db[PAYROLL_RUNS].create_index("month", unique=True)  # one payroll run per month
    db[PAYSLIPS].create_index([("run_id", 1), ("employee_id", 1)], unique=True)
    db[PAYSLIPS].create_index([("employee_id", 1), ("month", 1)])
    db[EMPLOYEE_DOCUMENTS].create_index([("group_id", 1), ("version", 1)], unique=True)  # one version number per document
    db[EMPLOYEE_DOCUMENTS].create_index([("employee_id", 1), ("uploaded_at", -1)])
    db[EMPLOYEE_DOCUMENTS].create_index([("status", 1), ("uploaded_at", 1)])
    db[EMPLOYEE_DOCUMENTS].create_index("expires_on", sparse=True)
    db[POLICIES].create_index([("status", 1), ("published_at", -1)])
    db[POLICY_ACKNOWLEDGEMENTS].create_index([("policy_id", 1), ("employee_id", 1)], unique=True)  # acknowledge once
    db[POLICY_ACKNOWLEDGEMENTS].create_index("employee_id")
    db[DEPARTMENTS].create_index("name_normalized", unique=True)
    db[EMPLOYEE_HISTORY].create_index([("employee_id", 1), ("created_at", -1)])
    db[HR_INVITES].create_index("token_hash", unique=True)
    db[HR_INVITES].create_index([("email", 1), ("created_at", -1)])
    db[HR_INVITES].create_index([("employee_id", 1), ("created_at", -1)])
    db[SIGNUP_VERIFICATIONS].create_index("token_hash", unique=True)
    db[PASSWORD_RESETS].create_index("token_hash", unique=True)
    db[PASSWORD_RESETS].create_index([("employee_id", 1), ("created_at", -1)])
    # Only one open link per account, even when two admins press Reset at the same moment.
    db[PASSWORD_RESETS].create_index("user_id", unique=True, name="one_open_reset_per_user",
                                     partialFilterExpression={"open": True})
    db[PASSWORD_RESETS].create_index("created_at", expireAfterSeconds=90 * 24 * 3600)  # the audit log keeps the record
    db[SIGNUP_VERIFICATIONS].create_index("email")
    # Pending self-signups hold a password hash: MongoDB deletes them once the link expires.
    db[SIGNUP_VERIFICATIONS].create_index("expires_at", expireAfterSeconds=0)
    db[NOTIFICATIONS].create_index([("user_id", 1), ("created_at", -1)])
    db[NOTIFICATIONS].create_index([("user_id", 1), ("read_at", 1)])
    db[NOTIFICATIONS].create_index("created_at", expireAfterSeconds=90 * 24 * 3600)  # keep 90 days
    db[AGENT_CONVERSATIONS].create_index([("user_id", 1), ("updated_at", -1)])
    db[AGENT_CONVERSATIONS].create_index("updated_at", expireAfterSeconds=90 * 24 * 3600)  # idle chats kept 90 days
    db[AGENT_RUNS].create_index([("user_id", 1), ("created_at", -1)])
    db[AGENT_RUNS].create_index("created_at", expireAfterSeconds=90 * 24 * 3600)  # traces kept 90 days
    from app.core.config import settings
    ensure_ttl(db, EMBEDDING_CACHE, "created_at", settings.embedding_cache_days * 24 * 3600)
    # One shortlist run at a time per job: "active" is set only while it is queued or running.
    db[SHORTLIST_RUNS].create_index("job_id", unique=True, name="one_active_run_per_job",
                                    partialFilterExpression={"active": {"$eq": True}})
    db[SHORTLIST_RUNS].create_index([("status", 1), ("created_at", 1)])
    db[SHORTLIST_RUNS].create_index("created_at", expireAfterSeconds=90 * 24 * 3600)
    # One open offer per application ("open" is dropped when an offer is withdrawn).
    db[OFFERS].create_index("application_id", unique=True, name="one_open_offer_per_application",
                            partialFilterExpression={"open": {"$eq": True}})
    db[OFFERS].create_index("code", unique=True)
    db[OFFERS].create_index("token_hash", sparse=True)
    db[OFFERS].create_index([("status", 1), ("expires_at", 1)])
    db[OFFERS].create_index("employee_id", sparse=True)
    db[ONBOARDINGS].create_index("employee_id", unique=True)
    db[ONBOARDINGS].create_index([("status", 1), ("joining_date", 1)])
    db[ONBOARDING_TEMPLATES].create_index("department_id", unique=True, name="one_template_per_department",
                                          partialFilterExpression={"department_id": {"$type": "string"}})
    db[PIPELINE_TASKS].create_index("key", unique=True)
    db[PIPELINE_TASKS].create_index([("status", 1), ("created_at", 1)])
    db[PIPELINE_TASKS].create_index("created_at", expireAfterSeconds=90 * 24 * 3600, name="pipeline_tasks_ttl")
    db[AGENT_ACTIONS].create_index([("user_id", 1), ("status", 1), ("created_at", -1)])
    db[AGENT_ACTIONS].create_index([("status", 1), ("expires_at", 1)])
    db[AGENT_ACTIONS].create_index("created_at", expireAfterSeconds=90 * 24 * 3600)  # the audit log keeps the record
