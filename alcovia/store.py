"""Loads the raw JSON, cleans it once, and holds the live state.

All data quirks are fixed here, so the tools only ever see clean records.
Live state = clean original data + every action replayed from actions_log.jsonl,
so a restart does not lose changes and /reset is "delete the log, reload".
"""
import copy
import json
import os
import re
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
LOG_PATH = Path(os.environ.get("ACTIONS_LOG", ROOT / "actions_log.jsonl"))

IST = timezone(timedelta(hours=5, minutes=30))
# FAQ F016: "There are no sessions from 30 December to 3 January."
WINTER_BREAK = [(date(y, 12, 30), date(y + 1, 1, 3)) for y in range(2025, 2030)]


def _load(name):
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def norm_id(value):
    return value.strip().upper() if isinstance(value, str) else value


def parse_dt(value):
    """ISO datetime -> aware datetime in IST. Naive times are taken as IST (meta.json timezone)."""
    dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def fmt_dt(dt):
    return dt.astimezone(IST).isoformat()


def parse_log_date(value):
    """Progress dates are mostly YYYY-MM-DD; a few are DD/MM/YYYY (17/12/2026 proves the order)."""
    value = value.strip()
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", value)
    if m:
        return date(int(m[3]), int(m[2]), int(m[1]))
    return date.fromisoformat(value)


def in_winter_break(d):
    return any(start <= d <= end for start, end in WINTER_BREAK)


def _clean_name(name):
    return " ".join(w.capitalize() if w.islower() else w for w in name.split())


class Store:
    def __init__(self):
        self.lock = threading.RLock()
        self.meta = _load("meta.json")
        self.now = parse_dt(self.meta["now"])
        self._original = self._clean(self._raw())
        self.reload()

    # ---- loading & cleaning -------------------------------------------------
    @staticmethod
    def _raw():
        names = ["students", "parents", "coaches", "roadmaps", "sessions", "progress_logs", "faqs"]
        return {n: _load(f"{n}.json") for n in names}

    @staticmethod
    def _clean(raw):
        students = {}
        for s in raw["students"]:
            s = dict(s, student_id=norm_id(s["student_id"]), name=_clean_name(s["name"]))
            students[s["student_id"]] = s

        sessions, seen = {}, set()
        for s in raw["sessions"]:
            key = json.dumps(s, sort_keys=True)
            if key in seen:  # S057 appears twice, identically
                continue
            seen.add(key)
            sid = s["session_id"]
            if sid in sessions:
                raise ValueError(f"conflicting duplicate session {sid}")
            sessions[sid] = dict(s, student_id=norm_id(s["student_id"]), start=parse_dt(s["start"]))

        logs = [
            dict(l, student_id=norm_id(l["student_id"]), date=parse_log_date(l["date"]))
            for l in raw["progress_logs"]
        ]

        # Older FAQ entries are superseded by a newer one with the same question
        # (F002 -> F017 reschedule rules, F003 -> F018 refund policy).
        latest = {}
        for f in raw["faqs"]:
            key = re.sub(r"\W+", " ", f["question"].lower()).strip()
            if key not in latest or f["updated_at"] > latest[key]["updated_at"]:
                latest[key] = f
        faqs = sorted(latest.values(), key=lambda f: f["faq_id"])

        return {
            "students": students,
            "parents": {p["parent_id"]: p for p in raw["parents"]},
            "coaches": {c["coach_id"]: c for c in raw["coaches"]},
            "roadmaps": {norm_id(r["student_id"]): r for r in raw["roadmaps"]},
            "sessions": sessions,
            "logs": logs,
            "faqs": faqs,
        }

    # ---- live state ---------------------------------------------------------
    def reload(self):
        with self.lock:
            self.db = copy.deepcopy(self._original)
            self.actions = []
            if LOG_PATH.exists():
                for line in LOG_PATH.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        self._apply(json.loads(line))

    def reset(self):
        with self.lock:
            LOG_PATH.unlink(missing_ok=True)
            self.reload()

    def _apply(self, action):
        if action["type"] == "reschedule_session":
            self.db["sessions"][action["session_id"]]["start"] = parse_dt(action["new_start"])
        self.actions.append(action)

    def record(self, action):
        """Persist an action, then apply it. Caller must hold self.lock."""
        action = dict(action, at=fmt_dt(self.now))
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(action) + "\n")
        self._apply(action)
        return action

    def actions_of(self, type_):
        return [a for a in self.actions if a["type"] == type_]
