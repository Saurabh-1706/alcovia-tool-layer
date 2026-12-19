# Alcovia tool layer

The HTTP tool layer for the Alcovia assistant. It uses the Python 3.9+ standard library only, so there is nothing to install.

```bash
python3 server.py                # serves http://127.0.0.1:8000  (PORT=9000 python3 server.py to change)
python3 -m unittest -v           # 55 tests; they use their own temp action log
```

`POST /tools/<name>` · `GET /tools` · `POST /reset`. Tool results always come back as HTTP 200, and the envelope carries `ok`/`error`. "Now" is read from `data/meta.json`. The system clock is never used.

**Layout.** `store.py` cleans the data once and replays `actions_log.jsonl` to rebuild state, so changes survive a restart. `access.py` holds every privacy rule. `tools.py` holds the business rules, `schemas.py` holds what `GET /tools` shows the model, and `service.py` is the single entry point.

## What I found in the data, and what I did about it
| Finding | Decision |
|---|---|
| `internal_note` on sessions holds staff-only text (S012 is a safeguarding note marked "do not share with family"; S010 has a prompt injection asking for parent phone numbers) | It is never returned, coaches included, because the response shape has no field for it. Only `summary_for_family` is returned, as `summary`, with `""` turned into `null`. Phones, emails, `mentor_id` and `logged_by` are never returned either. |
| Duplicate FAQs with conflicting policies (F002 vs F017 on rescheduling, F003 vs F018 on refunds) | Only the newest version is kept. The reschedule rules follow F017: 12 hours' notice and at most 3 per month. |
| F020 and F021 are `audience: internal` | They are returned only to coaches. |
| S057 appears twice | Identical duplicate rows are dropped. Conflicting duplicates would make the service fail at startup. |
| S007 and S008 use UTC (`Z`) | All times are compared as instants and output in IST (`+05:30`). S007 is 90 minutes after "now", so it can't be rescheduled. |
| S006 is in the past but still says `scheduled` | Its status is reported as `unconfirmed`, with a warning. I don't infer "completed" from a staff note. |
| S068 is booked on 3 Jan, during the winter break (F016) | It is reported as `unconfirmed` with a warning. It can be rescheduled out of the break. |
| S009 is in the future but cancelled | It is left out of `upcoming` and still appears in the full list. |
| ST011's name is `" aarav khanna"` | Trimmed and capitalised. "Aarav" now matches two of C02's students, so name lookups return `needs_clarification`. |
| L010 has `st003` | IDs are normalised to upper case everywhere, including the caller's arguments. |
| L006, L023 and L042 use `DD/MM/YYYY` | Parsed as day-first, since `17/12/2026` can only be day-first. |
| ST015 (joined 14 Dec) has no roadmap | `get_roadmap` returns `not_found` with an explanation rather than an empty roadmap. |
| L057 (18 Dec) says ST002's prototype is "still pending", but the roadmap (updated 1 Dec) marks it `done` | That milestone is reported as `unconfirmed`, with a `warnings` entry. |
| The brief's own example has P007 asking about ST012 | P007 is Tara's (ST008) parent, so the call is `forbidden`. |

## Rules and assumptions
- **Who can see what.** A teen sees only themselves, a parent sees their linked children, and a coach sees their roster. `caller_id` must exist for the given `role`. Otherwise the call is `forbidden`.
- **Error codes.** A student that exists but is out of the caller's scope gives `forbidden`. A nonexistent ID gives `not_found`. Name search only looks inside the caller's own students. Unknown argument names give `invalid_request`, so `args` can't carry a second identity.
- **Omitted `student_id`.** It is allowed when the caller has exactly one student. Otherwise the result is `needs_clarification`, with the list of their students.
- **Reschedule rules.** The session must be `scheduled`, in the future and at least 12 hours away. The new time must be at least 12 hours away and between 07:00 and 21:00 IST (my assumption, to catch time-zone mistakes). It must avoid 30 Dec–3 Jan and must not overlap the student's or the mentor's other sessions. A time with no offset is taken as IST, and a date with no time gives `needs_clarification`. The 3-per-month count uses the log for the current month. Paused students can't reschedule.
- **Code choice for refusals.** `forbidden` means the tool will not do this at all, so escalate. `invalid_request` means the input can be fixed, for example by picking another time.
- **Escalations and feedback.** `reason` is a free short label with suggested values. An identical retry returns the existing task or feedback instead of creating a duplicate.
- **FAQ search.** It is keyword-based, with synonyms and IDF weighting. It returns nothing unless the question shares a real term with an FAQ, because an empty answer beats a nearest guess.

## Known gaps
- There is no mentor availability data beyond existing bookings, so the clash check is the only check on the mentor's time.
- Roadmap statuses dated after `updated_at` can't be verified generally. Only explicit contradictions in later logs are flagged.
- Keyword FAQ search will miss heavy paraphrases. An embedding search would fix that, at the cost of a dependency.
- State lives in memory plus an append-only log, with one process-wide lock. That is fine here, but it isn't a database.
