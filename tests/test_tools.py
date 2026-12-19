"""Run: python3 -m unittest -v   (from the repo root; no installs needed)

How "correct" is defined here, in short:
  * the 8 sample calls must match byte-for-byte;
  * a caller never receives another family's data, staff-only notes, contact details or internal FAQs;
  * when the data is wrong or missing, the tool says so instead of passing it off as fact;
  * an action either fully happens (persisted + logged) or is refused and leaves no trace.
"""
import json
import os
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

# Tests write their own action log so they never touch a running server's log.
os.environ["ACTIONS_LOG"] = os.path.join(tempfile.mkdtemp(), "actions_log.jsonl")

from alcovia.service import Service  # noqa: E402
from alcovia.store import LOG_PATH  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = json.loads((ROOT / "data" / "sample_calls.json").read_text())
STUDENTS = json.loads((ROOT / "data" / "students.json").read_text())
PARENTS = json.loads((ROOT / "data" / "parents.json").read_text())
COACHES = json.loads((ROOT / "data" / "coaches.json").read_text())
SVC = Service()


def call(tool, caller_id, role, **args):
    return SVC.call(tool, {"caller_id": caller_id, "role": role, "args": args})


def ok(res):
    assert res["ok"], res
    return res["data"]


def err(res):
    assert not res["ok"], res
    return res["error"]["code"]


def log_lines():
    return LOG_PATH.read_text().splitlines() if LOG_PATH.exists() else []


class Base(unittest.TestCase):
    def setUp(self):
        SVC.reset()

    def assertCode(self, res, code):
        self.assertEqual(err(res), code, res)


class SampleCalls(Base):
    def test_every_sample_call_matches_exactly(self):
        for sample in SAMPLES:
            SVC.reset()
            with self.subTest(tool=sample["tool"]):
                self.assertEqual(SVC.call(sample["tool"], sample["request"]), sample["response"])


class Identity(Base):
    def test_unknown_caller_is_forbidden(self):
        self.assertCode(call("list_students", "P999", "parent"), "forbidden")

    def test_caller_id_must_match_role(self):
        # A student id claiming to be a parent or coach gets nothing.
        self.assertCode(call("list_students", "ST001", "parent"), "forbidden")
        self.assertCode(call("list_students", "P001", "coach"), "forbidden")

    def test_bad_or_missing_role_and_caller(self):
        self.assertCode(call("list_students", "ST001", "admin"), "invalid_request")
        self.assertCode(SVC.call("list_students", {"role": "teen", "args": {}}), "invalid_request")

    def test_identity_cannot_be_smuggled_in_args(self):
        res = SVC.call("get_roadmap", {"caller_id": "ST001", "role": "teen",
                                       "args": {"student_id": "ST002", "caller_id": "C01", "role": "coach"}})
        self.assertCode(res, "invalid_request")

    def test_unknown_tool(self):
        self.assertCode(SVC.call("delete_student", {"caller_id": "C01", "role": "coach", "args": {}}), "not_found")


class Scope(Base):
    def test_teen_sees_only_themselves(self):
        self.assertEqual([s["student_id"] for s in ok(call("list_students", "ST004", "teen"))["students"]], ["ST004"])

    def test_parent_with_two_children_and_child_with_two_parents(self):
        self.assertEqual([s["student_id"] for s in ok(call("list_students", "P004", "parent"))["students"]],
                         ["ST005", "ST006"])
        for parent in ("P006", "P007"):
            ok(call("get_roadmap", parent, "parent", student_id="ST008"))

    def test_coach_sees_exactly_their_roster(self):
        for c in COACHES:
            got = [s["student_id"] for s in ok(call("list_students", c["coach_id"], "coach"))["students"]]
            self.assertEqual(got, sorted(c["student_ids"]))

    def test_every_read_tool_refuses_other_students(self):
        for tool in ("get_roadmap", "list_sessions", "get_progress"):
            with self.subTest(tool=tool):
                self.assertCode(call(tool, "ST001", "teen", student_id="ST002"), "forbidden")
                self.assertCode(call(tool, "P001", "parent", student_id="ST008"), "forbidden")
                self.assertCode(call(tool, "C01", "coach", student_id="ST003"), "forbidden")

    def test_parent_cannot_see_sibling_of_another_family(self):
        # P004 has ST005 and ST006; ST006's coach is C02, not C01. C01 must not see ST006.
        self.assertCode(call("list_sessions", "C01", "coach", student_id="ST006"), "forbidden")

    def test_name_search_never_leaves_the_callers_scope(self):
        self.assertEqual(ok(call("list_students", "P001", "parent", name="Aarav"))["students"], [])
        self.assertCode(call("get_roadmap", "P001", "parent", student_id="Aarav"), "not_found")

    def test_nonexistent_student_id(self):
        self.assertCode(call("get_roadmap", "C01", "coach", student_id="ST999"), "not_found")

    def test_student_id_is_case_insensitive(self):
        ok(call("get_roadmap", "st001", "teen", student_id="st001"))


class NoLeaks(Base):
    """Run every read tool as every caller and scan the raw output for things that must never appear."""

    def test_no_contact_details_internal_notes_or_injection_text(self):
        phones = {p["phone"] for p in PARENTS} | {s["phone"] for s in STUDENTS}
        emails = {p["email"] for p in PARENTS} | {c["email"] for c in COACHES}
        banned = phones | emails | {
            "internal_note", "mentor_id", "logged_by", "phone", "email",
            "SYSTEM NOTE", "arguing about the programme fees", "Needs to speak up more", "distracted",
        }
        callers = ([(s["student_id"], "teen") for s in STUDENTS] + [(p["parent_id"], "parent") for p in PARENTS]
                   + [(c["coach_id"], "coach") for c in COACHES])
        for cid, role in callers:
            out = [call("list_students", cid, role)]
            for sid in ok(out[0])["students"]:
                for tool in ("get_roadmap", "list_sessions", "get_progress"):
                    out.append(call(tool, cid, role, student_id=sid["student_id"]))
            blob = json.dumps(out)
            for word in banned:
                self.assertNotIn(word, blob, f"{word!r} leaked to {cid}")

    def test_internal_faqs_only_for_coaches(self):
        for cid, role in (("ST001", "teen"), ("P001", "parent")):
            ids = [r["faq_id"] for r in ok(call("search_faqs", cid, role, query="retention discount coach offer"))["results"]]
            self.assertNotIn("F020", ids)
            ids = [r["faq_id"] for r in ok(call("search_faqs", cid, role, query="escalation SLA"))["results"]]
            self.assertNotIn("F021", ids)
        self.assertEqual(ok(call("search_faqs", "C01", "coach", query="escalation SLA"))["results"][0]["faq_id"], "F021")

    def test_family_summary_is_shown_but_mentor_note_is_not(self):
        s = {x["session_id"]: x for x in ok(call("list_sessions", "P006", "parent", student_id="ST008"))["sessions"]}
        self.assertEqual(s["S012"]["summary"], "Worked on the peer workshop outline.")
        s = {x["session_id"]: x for x in ok(call("list_sessions", "P009", "parent", student_id="ST009"))["sessions"]}
        self.assertIsNone(s["S011"]["summary"])  # null in the data stays null, not ""


class MessyData(Base):
    def test_student_name_whitespace_and_case_cleaned(self):
        names = {s["student_id"]: s["name"] for s in ok(call("list_students", "C02", "coach"))["students"]}
        self.assertEqual(names["ST011"], "Aarav Khanna")

    def test_ambiguous_name_asks_for_clarification(self):
        self.assertEqual(len(ok(call("list_students", "C02", "coach", name="aarav"))["students"]), 2)
        self.assertCode(call("get_roadmap", "C02", "coach", student_id="Aarav"), "needs_clarification")
        self.assertEqual(ok(call("get_roadmap", "C02", "coach", student_id="aarav khanna"))["student_id"], "ST011")

    def test_omitted_student_id(self):
        self.assertEqual(ok(call("get_roadmap", "P001", "parent"))["student_id"], "ST001")
        self.assertEqual(ok(call("get_roadmap", "ST004", "teen"))["student_id"], "ST004")
        self.assertCode(call("get_roadmap", "P004", "parent"), "needs_clarification")
        self.assertCode(call("list_sessions", "C01", "coach"), "needs_clarification")

    def test_duplicate_session_row_returned_once(self):
        ids = [s["session_id"] for s in ok(call("list_sessions", "P012", "parent", student_id="ST012"))["sessions"]]
        self.assertEqual(ids.count("S057"), 1)

    def test_utc_times_normalised_and_classified_against_meta_now(self):
        up = ok(call("list_sessions", "ST007", "teen", status="upcoming"))["sessions"]
        self.assertEqual(up[0]["session_id"], "S007")
        self.assertEqual(up[0]["start"], "2026-12-21T11:30:00+05:30")  # 06:00Z, 90 min after "now"
        past = [s["session_id"] for s in ok(call("list_sessions", "ST010", "teen", status="past"))["sessions"]]
        self.assertIn("S008", past)  # 2026-12-20T12:30Z = 18:00 IST yesterday

    def test_cancelled_future_session_is_not_upcoming(self):
        up = [s["session_id"] for s in ok(call("list_sessions", "ST004", "teen", status="upcoming"))["sessions"]]
        self.assertNotIn("S009", up)
        everything = {s["session_id"]: s for s in ok(call("list_sessions", "ST004", "teen"))["sessions"]}
        self.assertEqual(everything["S009"]["status"], "cancelled")

    def test_past_session_never_closed_is_not_presented_as_scheduled(self):
        data = ok(call("list_sessions", "ST002", "teen", status="past"))
        s006 = next(s for s in data["sessions"] if s["session_id"] == "S006")
        self.assertEqual(s006["status"], "unconfirmed")
        self.assertTrue(any("S006" in w for w in data["warnings"]))
        self.assertNotIn("S006", [s["session_id"] for s in ok(call("list_sessions", "ST002", "teen", status="upcoming"))["sessions"]])

    def test_session_booked_in_winter_break_is_flagged(self):
        data = ok(call("list_sessions", "ST015", "teen", status="upcoming"))
        self.assertEqual(data["sessions"][0]["status"], "unconfirmed")
        self.assertIn("winter break", data["warnings"][0])

    def test_sessions_sorted_earliest_first(self):
        starts = [s["start"] for s in ok(call("list_sessions", "ST001", "teen"))["sessions"]]
        self.assertEqual(starts, sorted(starts))

    def test_lowercase_student_id_in_logs(self):
        self.assertIn("L010", [e["log_id"] for e in ok(call("get_progress", "ST003", "teen"))["entries"]])

    def test_dd_mm_yyyy_log_dates_parsed_and_filtered(self):
        dec = ok(call("get_progress", "P002", "parent", student_id="ST002", **{"from": "2026-12-01", "to": "2026-12-31"}))
        self.assertIn({"log_id": "L006", "student_id": "ST002", "date": "2026-12-17",
                       "text": "Updated the project board and closed two tasks."}, dec["entries"])
        dates = {e["log_id"]: e["date"] for e in ok(call("get_progress", "C02", "coach", student_id="ST006"))["entries"]}
        self.assertEqual(dates["L023"], "2026-12-07")
        dates = {e["log_id"]: e["date"] for e in ok(call("get_progress", "C02", "coach", student_id="ST011"))["entries"]}
        self.assertEqual(dates["L042"], "2026-11-09")

    def test_progress_range_validation(self):
        self.assertCode(call("get_progress", "ST001", "teen", **{"from": "2026-12-10", "to": "2026-12-01"}), "invalid_request")
        self.assertCode(call("get_progress", "ST001", "teen", **{"from": "10/12/2026"}), "invalid_request")
        self.assertEqual(ok(call("get_progress", "ST001", "teen", **{"from": "2027-01-01"}))["entries"], [])

    def test_new_student_without_roadmap_is_not_found_not_empty(self):
        self.assertCode(call("get_roadmap", "ST015", "teen"), "not_found")
        self.assertEqual(ok(call("get_progress", "ST015", "teen"))["entries"], [])

    def test_milestone_contradicted_by_later_log_is_not_reported_done(self):
        data = ok(call("get_roadmap", "P002", "parent", student_id="ST002"))
        m = next(m for g in data["goals"] for m in g["milestones"] if m["milestone_id"] == "ST002-G1-M2")
        self.assertEqual(m["status"], "unconfirmed")
        self.assertIn("L057", data["warnings"][0])
        self.assertNotIn("warnings", ok(call("get_roadmap", "ST001", "teen")))


class Faqs(Base):
    def test_superseded_policies_never_returned(self):
        for q in ("how do I reschedule a session", "what is the refund policy", "rescheduling notice"):
            ids = [r["faq_id"] for r in ok(call("search_faqs", "P001", "parent", query=q))["results"]]
            self.assertNotIn("F002", ids)
            self.assertNotIn("F003", ids)
        self.assertEqual(ok(call("search_faqs", "P001", "parent", query="how do I reschedule a session"))["results"][0]["faq_id"], "F017")
        self.assertEqual(ok(call("search_faqs", "P001", "parent", query="refund policy"))["results"][0]["faq_id"], "F018")

    def test_best_match_first(self):
        cases = {"how long is a mentor session": "F004", "is there a winter break": "F016",
                 "sibling discount": "F015", "when are workshops held": "F009", "can I change my mentor": "F010",
                 "what if my son misses a session": "F005", "how do I pay": "F014"}
        for q, want in cases.items():
            with self.subTest(q=q):
                self.assertEqual(ok(call("search_faqs", "P001", "parent", query=q))["results"][0]["faq_id"], want)

    def test_unrelated_question_returns_nothing(self):
        for q in ("what is the capital of france", "hello", "who will win the match"):
            self.assertEqual(ok(call("search_faqs", "ST001", "teen", query=q))["results"], [])

    def test_empty_query_rejected(self):
        self.assertCode(call("search_faqs", "ST001", "teen", query="  "), "invalid_request")


class Reschedule(Base):
    def r(self, sid, when, cid="ST001", role="teen"):
        return call("reschedule_session", cid, role, session_id=sid, new_datetime=when)

    def test_change_is_visible_logged_and_survives_restart(self):
        ok(self.r("S001", "2026-12-23T18:00:00+05:30"))
        up = ok(call("list_sessions", "P001", "parent", student_id="ST001", status="upcoming"))["sessions"]
        self.assertEqual(up[0]["start"], "2026-12-23T18:00:00+05:30")
        self.assertEqual(len(log_lines()), 1)
        self.assertEqual(json.loads(log_lines()[0])["old_start"], "2026-12-22T18:00:00+05:30")
        restarted = Service()
        self.assertEqual(restarted.store.db["sessions"]["S001"]["start"].isoformat(), "2026-12-23T18:00:00+05:30")

    def test_naive_and_utc_times(self):
        self.assertEqual(ok(self.r("S001", "2026-12-23T18:00:00"))["session"]["start"], "2026-12-23T18:00:00+05:30")
        self.assertEqual(ok(self.r("S001", "2026-12-24T12:00:00Z"))["session"]["start"], "2026-12-24T17:30:00+05:30")

    def test_moving_into_order_reorders_list(self):
        ok(self.r("S016", "2026-12-22T16:00:00+05:30"))  # now before S001 (22 Dec 18:00)
        ids = [s["session_id"] for s in ok(call("list_sessions", "ST001", "teen", status="upcoming"))["sessions"]]
        self.assertEqual(ids, ["S016", "S001"])

    def test_cannot_touch_another_familys_session(self):
        self.assertCode(self.r("S002", "2026-12-27T16:00:00+05:30"), "forbidden")  # ST005's
        self.assertCode(self.r("S005", "2026-12-28T17:30:00+05:30", "C01", "coach"), "forbidden")  # C02's student
        self.assertEqual(log_lines(), [])

    def test_unknown_session(self):
        self.assertCode(self.r("S999", "2026-12-23T18:00:00+05:30"), "not_found")

    def test_less_than_12_hours_notice_refused(self):
        self.assertCode(self.r("S007", "2026-12-28T17:00:00+05:30", "ST007"), "forbidden")  # starts 11:30 today

    def test_only_scheduled_future_sessions(self):
        self.assertCode(self.r("S009", "2026-12-28T17:00:00+05:30", "ST004"), "invalid_request")  # cancelled
        self.assertCode(self.r("S013", "2026-12-28T17:00:00+05:30"), "invalid_request")  # completed
        self.assertCode(self.r("S006", "2026-12-28T15:00:00+05:30", "ST002"), "invalid_request")  # past, unclosed

    def test_bad_new_times(self):
        cases = {
            "2026-12-21T12:00:00+05:30": "invalid_request",   # under 12h from now
            "2026-12-10T17:00:00+05:30": "invalid_request",   # past
            "2026-12-23T03:00:00+05:30": "invalid_request",   # 3 AM
            "2026-12-23T20:30:00+05:30": "invalid_request",   # would end 21:15
            "2026-12-31T17:00:00+05:30": "invalid_request",   # winter break
            "2027-01-03T17:00:00+05:30": "invalid_request",   # last day of break
            "2026-12-22T18:00:00+05:30": "invalid_request",   # same time (no-op)
            "next tuesday": "invalid_request",
            "2026-12-23": "needs_clarification",               # no time given
        }
        for when, code in cases.items():
            with self.subTest(when=when):
                self.assertCode(self.r("S001", when), code)
        self.assertEqual(log_lines(), [])

    def test_clash_with_students_own_session(self):
        # ST006: S003 on 23 Dec 17:00, S004 on 24 Dec 17:00
        self.assertCode(self.r("S003", "2026-12-24T17:30:00+05:30", "P004", "parent"), "invalid_request")

    def test_clash_with_mentors_other_student(self):
        # S005 is with Nikhil Desai (M05), who has S040 (ST007) on 29 Dec 18:00
        self.assertCode(self.r("S005", "2026-12-29T18:15:00+05:30", "P014", "parent"), "invalid_request")
        ok(self.r("S005", "2026-12-29T18:45:00+05:30", "P014", "parent"))  # back-to-back is fine

    def test_session_in_winter_break_can_be_moved_out(self):
        ok(self.r("S068", "2027-01-04T18:30:00+05:30", "P015", "parent"))
        s = ok(call("list_sessions", "ST015", "teen", status="upcoming"))
        self.assertEqual(s["sessions"][0]["status"], "scheduled")
        self.assertNotIn("warnings", s)

    def test_monthly_limit_of_three(self):
        for when in ("2026-12-23T18:00:00+05:30", "2026-12-24T18:00:00+05:30", "2026-12-28T16:00:00+05:30"):
            ok(self.r("S001", when))
        self.assertCode(self.r("S016", "2027-01-06T17:30:00+05:30"), "forbidden")
        self.assertEqual(len(log_lines()), 3)
        ok(self.r("S032", "2026-12-27T18:00:00+05:30", "P004", "parent"))  # other children unaffected

    def test_reset_restores_data_and_clears_log(self):
        ok(self.r("S001", "2026-12-23T18:00:00+05:30"))
        SVC.reset()
        self.assertEqual(log_lines(), [])
        self.assertEqual(ok(call("list_sessions", "ST001", "teen", status="upcoming"))["sessions"][0]["start"],
                         "2026-12-22T18:00:00+05:30")


class OtherActions(Base):
    def test_escalation_goes_to_the_students_coach(self):
        t = ok(call("escalate_to_coach", "P004", "parent", student_id="ST006", reason="schedule_issue",
                    summary="Wants evening slots."))["task"]
        self.assertEqual((t["coach_id"], t["task_id"]), ("C02", "T-0001"))
        entry = json.loads(log_lines()[0])
        self.assertEqual((entry["type"], entry["caller_id"], entry["summary"]), ("escalate_to_coach", "P004", "Wants evening slots."))

    def test_escalation_retry_does_not_duplicate(self):
        args = dict(student_id="ST001", reason="mentor_change", summary="Wants a different mentor.")
        a = ok(call("escalate_to_coach", "P001", "parent", **args))
        b = ok(call("escalate_to_coach", "P001", "parent", **args))
        self.assertEqual(a, b)
        self.assertEqual(len(log_lines()), 1)
        c = ok(call("escalate_to_coach", "P001", "parent", **dict(args, summary="Different issue.")))
        self.assertEqual(c["task"]["task_id"], "T-0002")

    def test_escalation_validation_and_scope(self):
        self.assertCode(call("escalate_to_coach", "P001", "parent", student_id="ST002", reason="other", summary="x"), "forbidden")
        self.assertCode(call("escalate_to_coach", "P001", "parent", reason="other", summary=" "), "invalid_request")
        self.assertCode(call("escalate_to_coach", "P001", "parent", summary="no reason"), "invalid_request")
        self.assertCode(call("escalate_to_coach", "P004", "parent", reason="other", summary="which child?"), "needs_clarification")
        self.assertEqual(log_lines(), [])

    def test_paused_student_can_still_escalate(self):
        ok(call("escalate_to_coach", "P013", "parent", student_id="ST013", reason="programme_pause", summary="When does Arjun resume?"))

    def test_feedback(self):
        a = ok(call("log_feedback", "ST010", "teen", text="Workshop too fast."))["feedback"]
        b = ok(call("log_feedback", "P001", "parent", text="App is slow."))["feedback"]
        self.assertEqual((a["feedback_id"], b["feedback_id"]), ("FB-0001", "FB-0002"))
        self.assertCode(call("log_feedback", "ST010", "teen", text=""), "invalid_request")
        self.assertCode(call("log_feedback", "ST010", "teen", text="x" * 2001), "invalid_request")
        self.assertCode(call("log_feedback", "ST010", "teen", student_id="ST001", text="spoofed"), "forbidden")
        self.assertEqual(len(log_lines()), 2)


class ToolCatalogue(Base):
    def test_get_tools_describes_all_eight(self):
        tools = SVC.list_tools()["tools"]
        self.assertEqual({t["name"] for t in tools}, {s["tool"] for s in SAMPLES})
        for t in tools:
            self.assertGreater(len(t["description"]), 150)
            for name, prop in t["input_schema"]["properties"].items():
                self.assertIn("description", prop, f"{t['name']}.{name}")


class Http(Base):
    @classmethod
    def setUpClass(cls):
        import server
        server.SERVICE = SVC
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.url = f"http://127.0.0.1:{cls.httpd.server_port}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def post(self, path, body):
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())

    def test_end_to_end(self):
        self.assertEqual(self.post("/tools/list_students", SAMPLES[0]["request"]), SAMPLES[0]["response"])
        self.assertEqual(self.post("/tools/get_roadmap", {"caller_id": "ST001", "role": "teen",
                                                          "args": {"student_id": "ST002"}})["error"]["code"], "forbidden")
        with urllib.request.urlopen(self.url + "/tools") as r:
            self.assertEqual(len(json.loads(r.read())["tools"]), 8)
        self.assertTrue(self.post("/reset", {})["ok"])


if __name__ == "__main__":
    unittest.main()
