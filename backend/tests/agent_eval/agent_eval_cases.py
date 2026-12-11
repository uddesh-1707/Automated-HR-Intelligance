"""Evaluation set for the HR assistant's routing (Phase 1 of docs/MULTI_AGENT_HRMS_PLAN.md).

Each case: (role, message, expected specialist, expected first tool or None when no tool should run).
Roles: employee (Asha, no reports), manager (Mira, Asha's manager), recruiter, admin.
Placeholders: {app} = an existing application id, {leave} = a leave request id that doesn't exist.

The expected tool is what a correct assistant *should* call, not what the code happens to do: when a case fails,
fix the rules, not the expectation (unless the expectation was wrong).
"""

EMPLOYEE = [
    # Leave balances
    ("employee", "How many leaves do I have?", "time", "my_leave_balances"),
    ("employee", "What's my leave balance?", "time", "my_leave_balances"),
    ("employee", "how many casual leaves are left", "time", "my_leave_balances"),
    ("employee", "Show my sick leave balance", "time", "my_leave_balances"),
    ("employee", "EL balance please", "time", "my_leave_balances"),
    ("employee", "how much earned leave do I have this year", "time", "my_leave_balances"),
    ("employee", "Do I have any CL left?", "time", "my_leave_balances"),
    ("employee", "remaining leaves?", "time", "my_leave_balances"),
    ("employee", "how many days off do I have", "time", "my_leave_balances"),
    ("employee", "vacation days remaining", "time", "my_leave_balances"),
    ("employee", "leave balance", "time", "my_leave_balances"),
    ("employee", "Can you tell me my available leaves", "time", "my_leave_balances"),
    # Own requests
    ("employee", "Show my leave requests", "time", "my_leave_requests"),
    ("employee", "What's the status of my leave?", "time", "my_leave_requests"),
    ("employee", "Did my leave get approved?", "time", "my_leave_requests"),
    ("employee", "my leave history", "time", "my_leave_requests"),
    ("employee", "list my upcoming leave", "time", "my_leave_requests"),
    ("employee", "which leaves have I applied for", "time", "my_leave_requests"),
    ("employee", "show the leave requests I made this year", "time", "my_leave_requests"),
    ("employee", "is my sick leave request still pending?", "time", "my_leave_requests"),
    # Applying
    ("employee", "Apply CL tomorrow because of a family function", "time", "apply_leave"),
    ("employee", "I need a sick leave on 10 Dec", "time", "apply_leave"),
    ("employee", "Book EL from 14 Dec to 16 Dec for a trip", "time", "apply_leave"),
    ("employee", "take casual leave on 2026-12-11", "time", "apply_leave"),
    ("employee", "apply sick leave tomorrow for my health screening", "time", "apply_leave"),
    ("employee", "apply half day CL tomorrow afternoon", "time", "apply_leave"),
    ("employee", "request SL for today because I have a fever", "time", "apply_leave"),
    ("employee", "apply earned leave day after tomorrow", "time", "apply_leave"),
    ("employee", "Need unpaid leave on 18 Dec", "time", "apply_leave"),
    ("employee", "Apply EL tomorrow, my trip got rescheduled", "time", "apply_leave"),
    # Found in review: a job or application named in a leave request is not a recruitment question for an employee.
    ("employee", "Apply CL on 12 Dec for my visa application", "time", "apply_leave"),
    ("employee", "Apply CL tomorrow for a job interview", "time", "apply_leave"),
    ("employee", "book a sick day tomorrow", "time", "apply_leave"),
    ("employee", "I want a casual leave on 21 December due to a wedding", "time", "apply_leave"),
    ("employee", "Apply SL on Dec 9 reason: dentist appointment", "time", "apply_leave"),
    ("employee", "please apply CL for 2026-12-22", "time", "apply_leave"),
    ("employee", "I want to take leave on 15 Dec", "time", None),  # no type: ask
    ("employee", "Apply leave", "time", None),  # no type or date: ask
    ("employee", "apply casual leave", "time", None),  # no date: ask
    # Cancelling
    ("employee", "cancel my leave", "time", "my_leave_requests"),
    ("employee", "I want to cancel my leave request", "time", "my_leave_requests"),
    ("employee", "cancel leave {leave}", "time", "cancel_my_leave"),
    ("employee", "please cancel {leave} because plans changed", "time", "cancel_my_leave"),
    # Attendance
    ("employee", "check in", "time", "check_in"),
    ("employee", "Check me in please", "time", "check_in"),
    ("employee", "clock in", "time", "check_in"),
    ("employee", "clock out", "time", "check_out"),
    ("employee", "check out now", "time", "check_out"),
    ("employee", "check me out, I'm leaving for the day", "time", "check_out"),
    ("employee", "When did I check in today?", "time", "my_attendance_today"),
    ("employee", "what time did I check out", "time", "my_attendance_today"),
    ("employee", "am I late today", "time", "my_attendance_today"),
    ("employee", "show my working hours today", "time", "my_attendance_today"),
    ("employee", "Was I marked present today?", "time", "my_attendance_today"),
    ("employee", "my attendance today", "time", "my_attendance_today"),
    ("employee", "my attendance this month", "time", "my_attendance_month"),
    ("employee", "how many days was I absent this month", "time", "my_attendance_month"),
    ("employee", "what's my LOP this month", "time", "my_attendance_month"),
    ("employee", "attendance summary", "time", "my_attendance_month"),
    ("employee", "how many late marks this month", "time", "my_attendance_month"),
    ("employee", "monthly attendance report", "time", "my_attendance_month"),
    # Payslips
    ("employee", "Latest payslip", "payroll", "my_payslips"),
    ("employee", "show my salary slip", "payroll", "my_payslips"),
    ("employee", "how much TDS was deducted", "payroll", "my_payslips"),
    ("employee", "what was my net pay last month", "payroll", "my_payslips"),
    ("employee", "download payslip for November", "payroll", "my_payslips"),
    ("employee", "PF deduction this month", "payroll", "my_payslips"),
    ("employee", "what is my CTC", "payroll", "my_payslips"),
    ("employee", "when do I get paid", "payroll", "my_payslips"),
    ("employee", "show my deductions", "payroll", "my_payslips"),
    # Documents
    ("employee", "my documents", "documents", "my_documents"),
    ("employee", "which of my documents expire soon", "documents", "my_documents"),
    ("employee", "is my passport expiring", "documents", "my_documents"),
    ("employee", "show my uploaded certificates", "documents", "my_documents"),
    ("employee", "documents pending verification", "documents", "my_documents"),
    ("employee", "list my docs", "documents", "my_documents"),
    # Notifications
    ("employee", "any unread notifications?", "general", "my_notifications"),
    ("employee", "show my alerts", "general", "my_notifications"),
    ("employee", "what's in my inbox", "general", "my_notifications"),
    ("employee", "notifications", "general", "my_notifications"),
    # Other people: employees only see their own records
    ("employee", "find Mira", "people", None),
    ("employee", "who is the head of Engineering", "people", None),
    ("employee", "search the employee directory", "people", None),
    ("employee", "how many people work in my department", "people", None),
    # Recruitment is HR only
    ("employee", "show candidates for the backend role", "general", None),
    ("employee", "how many applicants applied", "general", None),
    ("employee", "schedule an interview", "general", None),
    ("employee", "list open jobs", "general", None),
    # Greetings and help
    ("employee", "hello", "general", None),
    ("employee", "what can you do", "general", None),
    ("employee", "help", "general", None),
    ("employee", "good morning", "general", None),
    # Managers
    ("manager", "Show my team's pending leave", "time", "team_pending_leave"),
    ("manager", "any leave approvals waiting for me?", "time", "team_pending_leave"),
    ("manager", "leave requests from my reports", "time", "team_pending_leave"),
    ("manager", "what leave is pending for me", "time", "team_pending_leave"),
    ("manager", "which leave requests need my approval", "time", "team_pending_leave"),
    ("manager", "approve {leave}", "time", "decide_leave"),
    ("manager", "reject {leave} because the team is short-staffed", "time", "decide_leave"),
    ("manager", "approve leave {leave}", "time", "decide_leave"),
    ("manager", "how many leaves do I have", "time", "my_leave_balances"),
    ("manager", "check in", "time", "check_in"),
    # Onboarding (milestone 3): the new joiner's own checklist and documents; a manager's new joiners.
    ("employee", "what do I still need to submit?", "onboarding", "missing_documents"),
    ("employee", "which documents are still missing for my onboarding", "onboarding", "missing_documents"),
    ("employee", "show my onboarding checklist", "onboarding", "onboarding_status"),
    ("employee", "how is my onboarding going", "onboarding", "onboarding_status"),
    ("employee", "mark the handbook task as done on my onboarding", "onboarding", "complete_onboarding_task"),
    ("manager", "onboarding tasks for my new joiners", "onboarding", "onboarding_status"),
]

HR_COMMON = [
    # Leave (HR side)
    ("pending leave requests", "time", "hr_pending_leave"),
    ("Show the leave queue", "time", "hr_pending_leave"),
    ("which leave requests are waiting for a decision", "time", "hr_pending_leave"),
    ("any pending leaves?", "time", "hr_pending_leave"),
    ("who is on leave today", "time", "on_leave_today"),
    ("who's away today", "time", "on_leave_today"),
    ("anyone out of office today?", "time", "on_leave_today"),
    ("list people on leave today", "time", "on_leave_today"),
    # Attendance: HR uses the Attendance page
    ("attendance today", "time", None),
    ("who checked in late today", "time", None),
    # People
    ("headcount", "people", "headcount"),
    ("how many employees do we have", "people", "headcount"),
    ("find Asha", "people", "search_people"),
    ("who is Mira Shah", "people", "search_people"),
    ("look up asha@example.com", "people", "search_people"),
    ("search for Rao", "people", "search_people"),
    ("details of Mira", "people", "search_people"),
    ("find employees with job title Designer", "people", "search_people"),
    ("find", "people", None),  # nobody named: ask
    # Payroll and documents: pages, not chat
    ("show salary", "payroll", None),
    ("payroll for this month", "payroll", None),
    ("expiring documents", "documents", None),
    ("documents pending verification", "documents", None),
    # Notifications
    ("unread notifications", "general", "my_notifications"),
    ("any alerts for me", "general", "my_notifications"),
    # Recruitment: jobs
    ("list jobs", "recruitment", "list_jobs"),
    ("show open job postings", "recruitment", "list_jobs"),
    ("what openings do we have", "recruitment", "list_jobs"),
    ("which jobs are published", "recruitment", "list_jobs"),
    ("draft jobs", "recruitment", "list_jobs"),
    ("list all vacancies", "recruitment", "list_jobs"),
    ("show job postings and their interview rounds", "recruitment", "list_jobs"),
    # Recruitment: hiring summary
    ("hiring summary", "recruitment", "hiring_summary"),
    ("recruitment pipeline overview", "recruitment", "hiring_summary"),
    ("hiring summary for Workflow Engineer", "recruitment", "hiring_summary"),
    ("how many applications do we have", "recruitment", "hiring_summary"),
    ("how many applicants for Data Analyst", "recruitment", "hiring_summary"),
    ("upcoming interviews", "recruitment", "hiring_summary"),
    ("how is hiring going", "recruitment", "hiring_summary"),
    ("give me a recruitment report", "recruitment", "hiring_summary"),
    # Recruitment: candidates and applications
    ("show candidates", "recruitment", "search_applications"),
    ("show candidates for Workflow Engineer", "recruitment", "search_applications"),
    ("find candidate Pallavi", "recruitment", "search_applications"),
    ("search applicants named Ravi Kumar", "recruitment", "search_applications"),
    ("top 5 applicants for Data Analyst", "recruitment", "search_applications"),
    ("list applications in screening", "recruitment", "search_applications"),
    ("which candidates were rejected", "recruitment", "search_applications"),
    ("show the best candidates for the Workflow Engineer job", "recruitment", "search_applications"),
    ("applicants for Data Analyst", "recruitment", "search_applications"),
    ("find Neha Singh's application", "recruitment", "search_applications"),
    ("show resumes for Workflow Engineer", "recruitment", "search_applications"),
    ("candidates waiting for review", "recruitment", "search_applications"),
    ("show shortlisted candidates for Workflow Engineer", "recruitment", "search_applications"),  # a question: no re-run
    ("how many candidates are shortlisted?", "recruitment", "hiring_summary"),
    ("hiring summary for this week", "recruitment", "hiring_summary"),
    ("tell me about application {app}", "recruitment", "application_details"),
    ("show the resume details for candidate {app}", "recruitment", "application_details"),
    # Recruitment: interview outcomes
    # One candidate's decision summary (candidate_decision), added with the recruitment pipeline milestone 1.
    ("is Pallavi ready for an offer?", "recruitment", "candidate_decision"),
    ("decision summary for Pallavi Ranamale", "recruitment", "candidate_decision"),
    ("how did Pallavi do in her interviews", "recruitment", "candidate_decision"),
    ("where does Pallavi stand", "recruitment", "candidate_decision"),
    # Offers (milestone 2): prepare, send and follow one candidate's offer; pay never goes through the assistant.
    ("prepare an offer for Pallavi Ranamale", "recruitment", "prepare_offer"),
    ("draft an offer for Pallavi joining 15 Jan", "recruitment", "prepare_offer"),
    ("send the offer to Pallavi Ranamale", "recruitment", "send_offer"),
    ("offer status for Pallavi", "recruitment", "offer_status"),
    ("has Pallavi accepted the offer?", "recruitment", "offer_status"),
    ("did Pallavi decline the offer", "recruitment", "offer_status"),
    # Hire and onboarding (milestone 3)
    ("confirm the hire of Pallavi Ranamale", "recruitment", "confirm_hire"),
    ("hire Pallavi", "recruitment", "confirm_hire"),
    ("onboarding status for Ravi Kumar", "onboarding", "onboarding_status"),
    ("who is onboarding right now", "onboarding", "onboarding_status"),
    ("what documents are still missing for Ravi Kumar", "onboarding", "missing_documents"),
    ("mark induction as done on Ravi Kumar's onboarding checklist", "onboarding", "complete_onboarding_task"),
    # Hiring analytics (milestone 4)
    ("show the hiring funnel", "recruitment", "hiring_funnel"),
    ("what's our time to hire?", "recruitment", "hiring_funnel"),
    ("offer acceptance rate for the last 6 months", "recruitment", "hiring_funnel"),
    ("hiring funnel for Workflow Engineer in the last 30 days", "recruitment", "hiring_funnel"),
    ("where do our candidates come from", "recruitment", "hiring_funnel"),
    ("conversion rate this quarter", "recruitment", "hiring_funnel"),
    ("recruitment metrics for all jobs", "recruitment", "hiring_funnel"),
    ("time to fill for Workflow Engineer", "recruitment", "hiring_funnel"),
    ("interview outcomes for Workflow Engineer", "recruitment", "interview_outcomes"),
    ("who passed the technical interview for Workflow Engineer", "recruitment", "interview_outcomes"),
    ("interview feedback for Workflow Engineer", "recruitment", "interview_outcomes"),
    ("which candidates failed their interviews for Workflow Engineer", "recruitment", "interview_outcomes"),
    ("interview results", "recruitment", "interview_outcomes"),
    # Recruitment: scheduling (prepares a plan; HR confirms)
    ("schedule tech 2 for Pallavi", "recruitment", "prepare_interview_schedule"),
    ("Schedule Technical Interview 2 for the Workflow Engineer candidates", "recruitment", "prepare_interview_schedule"),
    ("book round 2 interviews for passed candidates of Workflow Engineer", "recruitment", "prepare_interview_schedule"),
    ("reschedule Pallavi's interview to next week", "recruitment", "prepare_interview_schedule"),
    ("schedule interviews for Workflow Engineer next week", "recruitment", "prepare_interview_schedule"),  # has rounds
    # Data Analyst has no interview rounds: the assistant offers the rounds card first (and prepares the plan when HR
    # accepts it). Until 2026-12-11 this case expected prepare_interview_schedule, whose answer was "Configure rounds
    # before scheduling"; the review asked to keep that phrasing for a job with rounds (the case above) instead.
    ("schedule interviews for Data Analyst next week", "recruitment", "set_interview_rounds"),
    # Review findings (2026-12-10): scheduling words never replace a job's rounds; asking who passed is a read.
    ("Arrange interviews for the shortlisted Workflow Engineer candidates tomorrow", "recruitment", "prepare_interview_schedule"),
    ("Create a schedule for the technical round of Workflow Engineer next week", "recruitment", "prepare_interview_schedule"),
    ("show candidates who passed the technical round for Workflow Engineer", "recruitment", "interview_outcomes"),
    ("how do I schedule an interview", "recruitment", None),  # a question, not an instruction
    # Recruitment: shortlisting (proposal)
    ("shortlist candidates for Workflow Engineer", "recruitment", "shortlist_candidates"),
    ("shortlist the top 3 for Data Analyst", "recruitment", "shortlist_candidates"),
    ("rank applicants for Workflow Engineer", "recruitment", "shortlist_candidates"),
    ("shortlist and move eligible candidates to screening for Data Analyst", "recruitment", "shortlist_candidates"),
    ("screen the resumes for Workflow Engineer", "recruitment", "shortlist_candidates"),
    # Recruitment: automatic screening (results are a question; accepting them is a proposal)
    ("who should I shortlist for Data Analyst?", "recruitment", "screening_results"),
    ("show the screening results for Workflow Engineer", "recruitment", "screening_results"),
    ("what does the AI recommend for Data Analyst applicants?", "recruitment", "screening_results"),
    ("best matches for Workflow Engineer", "recruitment", "screening_results"),
    ("match percentage of the Data Analyst candidates", "recruitment", "screening_results"),
    ("accept the screening recommendations for Workflow Engineer", "recruitment", "accept_screening"),
    ("move the recommended candidates for Data Analyst to screening", "recruitment", "accept_screening"),
    ("accept the recommendations for Workflow Engineer and reject the rest", "recruitment", "accept_screening"),
    # Recruitment: stage changes (proposal)
    ("move application {app} to screening", "recruitment", "set_application_stage"),
    ("reject application {app}", "recruitment", "set_application_stage"),
    ("reject {app}", "recruitment", "set_application_stage"),  # the ref is an application, not a leave request
    ("reject Ravi Kumar", "recruitment", "search_applications"),  # a name, not leave: look the candidate up, then propose
    ("publish Workflow Engineer with 60% matching criteria", "recruitment", "publish_job"),  # an existing job: never a new draft
    ("publish the job posting for Data Analyst", "recruitment", "publish_job"),
    # Recruitment: interview steps (rounds card, a job without rounds, outcomes)
    ("set up interview rounds for Data Analyst", "recruitment", "set_interview_rounds"),
    ("Ravi Kumar passed Technical Interview 1", "recruitment", "record_interview_outcome"),
    ("mark candidate {app} as offer", "recruitment", "set_application_stage"),
    ("move candidate {app} to hired", "recruitment", "set_application_stage"),
    ("move application {app}", "recruitment", None),  # no stage: ask
    # Recruitment: job drafts (proposal)
    ("create a job for Data Engineer", "recruitment", "create_job_draft"),
    ("draft a new job posting called Product Designer", "recruitment", "create_job_draft"),
    ("open a new position titled QA Lead", "recruitment", "create_job_draft"),
    ("create a new job posting", "recruitment", None),  # no title: ask
    # Recruitment: emails need the LLM
    ("draft a rejection email for Ravi", "recruitment", None),
    ("email the shortlisted candidates", "recruitment", None),
    # Greetings
    ("hello", "general", None),
    ("what can you do", "general", None),
]

# Recruiters get no leave tools (least privilege, 2026-12-09: leave is handled by reporting managers, HR managers and
# administrators). The leave questions still route to Time, which tells them who handles leave.
LEAVE_HR_TOOLS = {"hr_pending_leave", "on_leave_today"}
RECRUITER = [("recruiter", m, s, None if t in LEAVE_HR_TOOLS else t) for m, s, t in HR_COMMON] + [
    ("recruiter", "approve {leave}", "time", None),  # recruiters can't decide leave
    ("recruiter", "reject {leave} because of a deadline", "time", None),
    ("recruiter", "approve leave request {leave}", "time", None),
    ("recruiter", "my salary", "payroll", None),
    ("recruiter", "find employee Asha Rao", "people", "search_people"),
    ("recruiter", "how many people are in the directory", "people", "headcount"),
]

ADMIN = [("admin", m, s, t) for m, s, t in HR_COMMON] + [
    ("admin", "approve {leave}", "time", "decide_leave"),
    ("admin", "reject {leave} because of the release freeze", "time", "decide_leave"),
    ("admin", "approve leave request {leave}", "time", "decide_leave"),
    ("admin", "show salary of Asha", "payroll", None),
    ("admin", "find employee Asha Rao", "people", "search_people"),
    ("admin", "how many people are in the directory", "people", "headcount"),
]

HR_MANAGER = [("hr_manager", m, s, t) for m, s, t in HR_COMMON] + [
    ("hr_manager", "approve {leave}", "time", "decide_leave"),
    ("hr_manager", "reject {leave} because the manager is on leave", "time", "decide_leave"),
    ("hr_manager", "which leave requests are waiting for HR", "time", "hr_pending_leave"),
    ("hr_manager", "show salary of Asha", "payroll", None),
]

CASES = EMPLOYEE + RECRUITER + ADMIN + HR_MANAGER
