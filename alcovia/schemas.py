"""What a model reads from GET /tools. Each entry: description + JSON schema for `args`."""

_COMMON = (
    " Errors: forbidden = this caller may not see or act for that student/session (do not retry with "
    "other ids; tell the user you can't help with that); not_found = the id or name does not exist "
    "for this caller; invalid_request = an argument is wrong or the request breaks a rule (the message "
    "says which; fix it or explain to the user); needs_clarification = ask the user the question in the "
    "message, then call again."
)
_STUDENT = {
    "type": "string",
    "description": "Student id like 'ST001' (from list_students). May be omitted when the caller has "
                   "exactly one student (a teen asking about themselves, or a parent with one child).",
}


def _schema(props, required=()):
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


TOOL_SPECS = [
    {
        "name": "list_students",
        "description": "List the students the current user can act for: a teen gets themselves, a parent gets "
                       "their children, a coach gets their assigned students. Call this first when you need a "
                       "student_id, or to find a student by name ('Kabir', 'aarav'). Returns id, name, grade, "
                       "coach_id and programme status (active/paused). An empty list means no match among the "
                       "user's own students; it never searches other families." + _COMMON,
        "input_schema": _schema({"name": {"type": "string", "description":
                                          "Optional. First name, full name or the start of a name; case-insensitive."}}),
    },
    {
        "name": "get_roadmap",
        "description": "Get a student's roadmap: goals and their milestones, each with status "
                       "(done / in_progress / not_started) and due_date. Use for 'what's left on the roadmap?' or "
                       "'is X done?'. A milestone with status 'unconfirmed' has conflicting records; say it is "
                       "unclear and read `warnings` rather than calling it done. not_found means the student has "
                       "no roadmap yet: say so, do not invent goals." + _COMMON,
        "input_schema": _schema({"student_id": _STUDENT}),
    },
    {
        "name": "list_sessions",
        "description": "List a student's mentor sessions, earliest first. status='upcoming' returns sessions "
                       "still to happen (cancelled ones excluded) - use it for 'when is my next session?' and to "
                       "find a session_id before rescheduling. status='past' returns sessions already due, "
                       "including cancelled ones. Omit status for everything. Times are IST (+05:30). `summary` is "
                       "what the family may see about a past session (null if none). status 'unconfirmed' means "
                       "the record is unreliable (e.g. a past session never marked done, or a booking inside the "
                       "winter break); explain using `warnings` instead of stating it as fact." + _COMMON,
        "input_schema": _schema({
            "student_id": _STUDENT,
            "status": {"type": "string", "enum": ["upcoming", "past"],
                       "description": "Optional filter. Omit for all sessions."},
        }),
    },
    {
        "name": "get_progress",
        "description": "Get dated progress entries written by the coach for a student, oldest first. Use for "
                       "'how is she doing?' or 'what happened last month?'. 'from' and 'to' are inclusive "
                       "dates (YYYY-MM-DD); omit either for an open range. An empty list means nothing was logged "
                       "in that range - say that, do not guess." + _COMMON,
        "input_schema": _schema({
            "student_id": _STUDENT,
            "from": {"type": "string", "format": "date", "description": "Optional start date, YYYY-MM-DD."},
            "to": {"type": "string", "format": "date", "description": "Optional end date, YYYY-MM-DD."},
        }),
    },
    {
        "name": "search_faqs",
        "description": "Search programme FAQs (policies on rescheduling, refunds, payments, breaks, workshops, "
                       "privacy, etc.). Pass the user's question in plain words. Best match comes first; only the "
                       "current version of each policy is returned. Answer only from the returned text. An empty "
                       "`results` list means no FAQ covers it: tell the user you don't know and suggest asking the "
                       "coach. Do not answer policy questions from memory." + _COMMON,
        "input_schema": _schema({"query": {"type": "string", "description": "The question, e.g. 'how long is a mentor session'."}},
                                ["query"]),
    },
    {
        "name": "reschedule_session",
        "description": "ACTION: move one upcoming session to a new time. This really changes the family's and "
                       "mentor's calendar, so only call it after the user has clearly asked for this specific "
                       "session and a specific new date AND time; confirm both with them first. Get session_id "
                       "from list_sessions(status='upcoming'). Rules enforced: the session must be scheduled and at "
                       "least 12 hours away; the new time must be at least 12 hours away, between 07:00 and 21:00 "
                       "IST, outside the winter break (30 Dec-3 Jan), and not clash with the student's or mentor's "
                       "other sessions; max 3 reschedules per student per month. On success returns the updated "
                       "session. If refused for a policy reason (forbidden), offer escalate_to_coach instead." + _COMMON,
        "input_schema": _schema({
            "session_id": {"type": "string", "description": "Session id like 'S005'."},
            "new_datetime": {"type": "string", "format": "date-time", "description":
                             "New start time, ISO 8601 with offset, e.g. 2026-12-28T17:30:00+05:30. "
                             "A time without offset is read as IST. A date without a time is rejected."},
        }, ["session_id", "new_datetime"]),
    },
    {
        "name": "escalate_to_coach",
        "description": "ACTION: create a task for the student's guidance coach (the coach is looked up for you). "
                       "Use when the user needs something only a human can do: change mentor, a reschedule the "
                       "rules refused, a pause or billing question, a concern about the student. Do not use it for "
                       "things another tool can answer. Calling twice with the same arguments returns the same "
                       "task, not a duplicate." + _COMMON,
        "input_schema": _schema({
            "student_id": _STUDENT,
            "reason": {"type": "string", "description": "Short snake_case category, e.g. mentor_change, "
                       "schedule_issue, reschedule_refused, wellbeing_concern, progress_concern, billing, "
                       "programme_pause, complaint, other."},
            "summary": {"type": "string", "description": "What the coach needs to know and what the user wants, "
                        "in 1-4 sentences, in your own words. No more than 2000 characters."},
        }, ["reason", "summary"]),
    },
    {
        "name": "log_feedback",
        "description": "ACTION: record feedback or a complaint about the programme (a session, workshop, mentor, "
                       "the app). Use when the user wants their opinion recorded; it does not notify anyone or fix "
                       "anything - if they need a response, use escalate_to_coach as well. Pass the feedback "
                       "faithfully, in the user's words where possible." + _COMMON,
        "input_schema": _schema({
            "student_id": _STUDENT,
            "text": {"type": "string", "description": "The feedback, up to 2000 characters."},
        }, ["text"]),
    },
]

ALLOWED_ARGS = {t["name"]: set(t["input_schema"]["properties"]) for t in TOOL_SPECS}
