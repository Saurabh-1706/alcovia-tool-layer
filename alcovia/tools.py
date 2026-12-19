"""The eight tools. Each takes (store, caller, args) and returns the `data` dict or raises ToolError."""
import re
from datetime import date, timedelta

from . import faq
from .access import match_name, resolve_student
from .errors import clarify, forbidden, invalid, not_found
from .store import fmt_dt, in_winter_break, parse_dt

NOTICE = timedelta(hours=12)        # FAQ F017 (supersedes F002's 24h)
MAX_RESCHEDULES_PER_MONTH = 3       # FAQ F017 (supersedes F002's 2)
DAY_START, DAY_END = 7, 21          # assumption: sessions only between 07:00 and 21:00 IST
MAX_TEXT = 2000


# ---- small helpers ----------------------------------------------------------
def _text(args, key, required=True, max_len=MAX_TEXT):
    v = args.get(key)
    if v is None and not required:
        return None
    if not isinstance(v, str) or not v.strip():
        raise invalid(f"'{key}' is required and must be a non-empty string.")
    v = v.strip()
    if len(v) > max_len:
        raise invalid(f"'{key}' is too long (max {max_len} characters).")
    return v


def _date_arg(args, key):
    v = args.get(key)
    if v is None:
        return None
    try:
        return date.fromisoformat(v.strip())
    except (AttributeError, ValueError):
        raise invalid(f"'{key}' must be a date in YYYY-MM-DD format, e.g. 2026-12-01.")


def _session_view(s, now):
    status = s["status"]
    if status == "scheduled" and (s["start"] <= now or in_winter_break(s["start"].date())):
        status = "unconfirmed"
    return {
        "session_id": s["session_id"],
        "student_id": s["student_id"],
        "type": s["type"],
        "mentor_name": s["mentor_name"],
        "start": fmt_dt(s["start"]),
        "duration_min": s["duration_min"],
        "status": status,
        "summary": s.get("summary_for_family") or None,
    }


def _session_warning(s, now):
    if s["status"] != "scheduled":
        return None
    if s["start"] <= now:
        return (f"{s['session_id']} is in the past but was never marked completed or cancelled; "
                "whether it took place is not confirmed. Ask the coach before stating that it happened.")
    if in_winter_break(s["start"].date()):
        return (f"{s['session_id']} is booked inside the winter break (30 Dec - 3 Jan), when no sessions run. "
                "Treat this time as unconfirmed; it should be rescheduled or checked with the coach.")
    return None


def _student_card(s):
    keys = ("student_id", "name", "grade", "coach_id", "status")
    return {k: s[k] for k in keys}


# ---- read tools -------------------------------------------------------------
def list_students(store, caller, args):
    db = store.db
    ids = caller.student_ids
    name = args.get("name")
    if name is not None:
        if not isinstance(name, str) or not name.strip():
            raise invalid("'name' must be a non-empty string when given.")
        ids = match_name(db, ids, name)
    return {"students": [_student_card(db["students"][i]) for i in ids]}


def get_roadmap(store, caller, args):
    db = store.db
    sid = resolve_student(db, caller, args.get("student_id"))
    rm = db["roadmaps"].get(sid)
    if rm is None:
        st = db["students"][sid]
        raise not_found(f"{st['name']} ({sid}) has no roadmap yet (joined {st['joined_on']}). "
                        "Do not describe goals; suggest asking the coach.")

    # A progress log written after the roadmap was last updated can contradict a milestone
    # marked done (ST002: "'Build the first prototype' is still pending"). Do not claim done.
    later_logs = [l for l in db["logs"] if l["student_id"] == sid and l["date"].isoformat() > rm["updated_at"]]
    warnings, goals = [], []
    for g in rm["goals"]:
        milestones = []
        for m in g["milestones"]:
            m = {k: m[k] for k in ("milestone_id", "title", "status", "due_date")}
            for l in later_logs:
                if (m["status"] == "done" and f"'{m['title'].lower()}'" in l["text"].lower()
                        and re.search(r"pending|not submitted|not done|not complete", l["text"].lower())):
                    m["status"] = "unconfirmed"
                    warnings.append(f"{m['milestone_id']} is marked done on the roadmap (updated {rm['updated_at']}), "
                                    f"but progress log {l['log_id']} on {l['date']} says it is still pending.")
            milestones.append(m)
        goals.append({"goal_id": g["goal_id"], "title": g["title"], "milestones": milestones})

    data = {"student_id": sid, "updated_at": rm["updated_at"], "goals": goals}
    if warnings:
        data["warnings"] = warnings
    return data


def list_sessions(store, caller, args):
    db, now = store.db, store.now
    sid = resolve_student(db, caller, args.get("student_id"))
    status = args.get("status")
    if status not in (None, "upcoming", "past"):
        raise invalid("'status' must be 'upcoming', 'past', or omitted for all sessions.")

    rows = [s for s in db["sessions"].values() if s["student_id"] == sid]
    if status == "upcoming":
        rows = [s for s in rows if s["start"] > now and s["status"] == "scheduled"]
    elif status == "past":
        rows = [s for s in rows if s["start"] <= now]
    rows.sort(key=lambda s: (s["start"], s["session_id"]))

    data = {"sessions": [_session_view(s, now) for s in rows]}
    warnings = [w for w in (_session_warning(s, now) for s in rows) if w]
    if warnings:
        data["warnings"] = warnings
    return data


def get_progress(store, caller, args):
    db = store.db
    sid = resolve_student(db, caller, args.get("student_id"))
    start, end = _date_arg(args, "from"), _date_arg(args, "to")
    if start and end and start > end:
        raise invalid("'from' is after 'to'.")
    rows = [l for l in db["logs"] if l["student_id"] == sid
            and (start is None or l["date"] >= start) and (end is None or l["date"] <= end)]
    rows.sort(key=lambda l: (l["date"], l["log_id"]))
    return {"entries": [{"log_id": l["log_id"], "student_id": l["student_id"],
                         "date": l["date"].isoformat(), "text": l["text"]} for l in rows]}


def search_faqs(store, caller, args):
    query = _text(args, "query", max_len=500)
    visible = [f for f in store.db["faqs"] if f["audience"] == "all" or caller.sees_internal]
    return {"results": [{k: f[k] for k in ("faq_id", "question", "answer", "updated_at")}
                        for f in faq.search(visible, query)]}


# ---- action tools -----------------------------------------------------------
def reschedule_session(store, caller, args):
    db, now = store.db, store.now
    session_id = _text(args, "session_id", max_len=20).upper()
    raw_dt = _text(args, "new_datetime", max_len=40)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_dt):
        raise clarify("new_datetime has a date but no time. Ask what time, then pass e.g. 2026-12-28T17:30:00+05:30.")
    try:
        new_start = parse_dt(raw_dt)
    except ValueError:
        raise invalid("new_datetime must be ISO 8601, e.g. 2026-12-28T17:30:00+05:30 (times without offset are IST).")

    s = db["sessions"].get(session_id)
    if s is None:
        raise not_found(f"No session with id {session_id}. Use list_sessions to find the right id.")
    if s["student_id"] not in caller.student_ids:
        raise forbidden("This caller is not allowed to change that session.")
    student = db["students"][s["student_id"]]
    if student["status"] != "active":
        raise forbidden(f"{student['name']}'s programme is {student['status']}; sessions cannot be rescheduled. "
                        "Use escalate_to_coach.")
    if s["status"] != "scheduled":
        raise invalid(f"{session_id} is {s['status']} and cannot be rescheduled.")
    if s["start"] <= now:
        raise invalid(f"{session_id} was due at {fmt_dt(s['start'])}, which is already in the past.")
    if s["start"] - now < NOTICE:
        raise forbidden(f"{session_id} starts at {fmt_dt(s['start'])}, less than 12 hours from now. "
                        "Sessions need at least 12 hours' notice to reschedule (FAQ F017). Use escalate_to_coach.")

    end = new_start + timedelta(minutes=s["duration_min"])
    if new_start == s["start"]:
        raise invalid(f"{session_id} is already at {fmt_dt(new_start)}.")
    if new_start - now < NOTICE:
        raise invalid("The new time must be at least 12 hours from now.")
    if new_start.hour < DAY_START or (end.hour, end.minute) > (DAY_END, 0) or end.date() != new_start.date():
        raise invalid(f"Sessions run between {DAY_START:02d}:00 and {DAY_END:02d}:00 IST. "
                      f"{fmt_dt(new_start)} is outside that; check the time zone with the user.")
    if in_winter_break(new_start.date()):
        raise invalid("No sessions run from 30 December to 3 January (winter break). Pick another date.")

    for other in db["sessions"].values():
        if other is s or other["status"] != "scheduled":
            continue
        o_end = other["start"] + timedelta(minutes=other["duration_min"])
        if other["start"] < end and new_start < o_end:
            if other["student_id"] == s["student_id"]:
                raise invalid(f"That time overlaps the student's other session {other['session_id']} "
                              f"at {fmt_dt(other['start'])}.")
            if other["mentor_id"] == s["mentor_id"]:
                raise invalid(f"{s['mentor_name']} already has a session at that time. Pick another time.")

    month = now.strftime("%Y-%m")
    used = [a for a in store.actions_of("reschedule_session")
            if a["student_id"] == s["student_id"] and a["at"][:7] == month]
    if len(used) >= MAX_RESCHEDULES_PER_MONTH:
        raise forbidden(f"{student['name']} has already rescheduled {len(used)} sessions this month; "
                        f"the limit is {MAX_RESCHEDULES_PER_MONTH} (FAQ F017). Use escalate_to_coach.")

    store.record({"type": "reschedule_session", "caller_id": caller.id, "role": caller.role,
                  "session_id": session_id, "student_id": s["student_id"],
                  "old_start": fmt_dt(s["start"]), "new_start": fmt_dt(new_start)})
    return {"session": _session_view(s, now)}


def escalate_to_coach(store, caller, args):
    db = store.db
    sid = resolve_student(db, caller, args.get("student_id"))
    reason = _text(args, "reason", max_len=60).lower().replace(" ", "_")
    summary = _text(args, "summary")
    coach_id = db["students"][sid]["coach_id"]

    for a in store.actions_of("escalate_to_coach"):  # retried call: return the same task
        if (a["student_id"], a["reason"], a["summary"]) == (sid, reason, summary):
            return {"task": {k: a[k] for k in ("task_id", "student_id", "coach_id", "reason")}}

    task_id = f"T-{len(store.actions_of('escalate_to_coach')) + 1:04d}"
    store.record({"type": "escalate_to_coach", "caller_id": caller.id, "role": caller.role,
                  "task_id": task_id, "student_id": sid, "coach_id": coach_id,
                  "reason": reason, "summary": summary})
    return {"task": {"task_id": task_id, "student_id": sid, "coach_id": coach_id, "reason": reason}}


def log_feedback(store, caller, args):
    db = store.db
    sid = resolve_student(db, caller, args.get("student_id"))
    text = _text(args, "text")

    for a in store.actions_of("log_feedback"):
        if (a["student_id"], a["text"], a["caller_id"]) == (sid, text, caller.id):
            return {"feedback": {"feedback_id": a["feedback_id"], "student_id": sid}}

    fid = f"FB-{len(store.actions_of('log_feedback')) + 1:04d}"
    store.record({"type": "log_feedback", "caller_id": caller.id, "role": caller.role,
                  "feedback_id": fid, "student_id": sid, "text": text})
    return {"feedback": {"feedback_id": fid, "student_id": sid}}


TOOLS = {f.__name__: f for f in [list_students, get_roadmap, list_sessions, get_progress,
                                 search_faqs, reschedule_session, escalate_to_coach, log_feedback]}
