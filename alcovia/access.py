"""Who is calling and which students they may act for. Every privacy rule lives here."""
from .errors import clarify, forbidden, invalid, not_found
from .store import norm_id

ROLES = ("teen", "parent", "coach")


class Caller:
    def __init__(self, caller_id, role, student_ids):
        self.id = caller_id
        self.role = role
        self.student_ids = student_ids  # the only students this caller may see or act for

    @property
    def sees_internal(self):
        return self.role == "coach"


def authenticate(db, caller_id, role):
    if not isinstance(caller_id, str) or not caller_id.strip():
        raise invalid("caller_id is required.")
    if role not in ROLES:
        raise invalid(f"role must be one of {', '.join(ROLES)}.")
    cid = norm_id(caller_id)
    if role == "teen":
        if cid not in db["students"]:
            raise forbidden("Unknown caller for role 'teen'.")
        ids = [cid]
    elif role == "parent":
        if cid not in db["parents"]:
            raise forbidden("Unknown caller for role 'parent'.")
        ids = [norm_id(s) for s in db["parents"][cid]["student_ids"]]
    else:
        if cid not in db["coaches"]:
            raise forbidden("Unknown caller for role 'coach'.")
        ids = [norm_id(s) for s in db["coaches"][cid]["student_ids"]]
    return Caller(cid, role, sorted(ids))


def resolve_student(db, caller, value):
    """Turn the student_id argument into a student the caller may act for.

    - omitted: fine only if the caller has exactly one student (a teen, or a one-child parent)
    - an ID: must exist (not_found) and be in the caller's scope (forbidden)
    - a name: matched against the caller's own students only, never the whole school
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        if len(caller.student_ids) == 1:
            return caller.student_ids[0]
        names = ", ".join(f"{db['students'][s]['name']} ({s})" for s in caller.student_ids)
        raise clarify(f"Which student? This caller can act for: {names}. Pass student_id.")
    if not isinstance(value, str):
        raise invalid("student_id must be a string like 'ST001'.")

    sid = norm_id(value)
    if sid in db["students"]:
        if sid not in caller.student_ids:
            raise forbidden(f"This caller is not allowed to see or act for student {sid}.")
        return sid

    if sid.startswith("ST") and sid[2:].isdigit():
        raise not_found(f"No student with id {sid}.")
    matches = match_name(db, caller.student_ids, value)
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        names = ", ".join(f"{db['students'][s]['name']} ({s})" for s in matches)
        raise clarify(f"'{value}' matches more than one student: {names}. Pass the student_id.")
    raise not_found(f"No student called '{value}' among the students this caller can act for.")


def match_name(db, student_ids, query):
    """Case-insensitive: full name, or every query word is the start of a word in the name."""
    words = query.lower().split()
    out = []
    for sid in student_ids:
        name_words = db["students"][sid]["name"].lower().split()
        if words and all(any(nw.startswith(w) for nw in name_words) for w in words):
            out.append(sid)
    return out
