"""Keyword FAQ search. Deliberately conservative: no match beats a wrong match."""
import math
import re

STOP = set(
    "a an the is are was were be been am i me my we our you your he she it its they them their "
    "do does did can could should would will shall may might must have has had to of in on at for "
    "from by with about as and or but if so what when where which who whom how why there here "
    "this that these those any some get got please tell know want need much many".split()
)
# Map everyday words onto the words the FAQs use.
SYNONYMS = {
    "program": "programme", "course": "programme", "alcovia": "programme",
    "move": "reschedule", "shift": "reschedule", "postpone": "reschedule", "rebook": "reschedule",
    "duration": "long", "minutes": "long", "length": "long",
    "fee": "payment", "fees": "payment", "pay": "payment", "paying": "payment", "price": "payment",
    "cost": "payment", "upi": "payment", "card": "payment", "instalment": "payment", "emi": "payment",
    "refunds": "refund", "refunded": "refund",
    "holiday": "break", "holidays": "break", "vacation": "break", "christmas": "break", "winter": "break",
    "skip": "miss", "absent": "miss", "missed": "miss", "misses": "miss",
    "reach": "contact", "talk": "contact", "email": "contact",
    "sibling": "sibling", "brother": "sibling", "sister": "sibling",
    "report": "report", "reports": "report", "update": "report",
    "workshop": "workshop", "workshops": "workshop",
    "privacy": "data", "private": "data", "safe": "data", "secure": "data",
    "certificate": "certificate", "certification": "certificate",
    "college": "university", "admission": "university", "admissions": "university",
    "paused": "pause", "pausing": "pause",
    "discount": "discount", "offer": "discount",
    "mentors": "mentor", "sessions": "session", "coaches": "coach", "parents": "parent",
    "download": "app", "install": "app",
}


def tokens(text):
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        w = SYNONYMS.get(w, w)
        if w not in STOP and len(w) > 1:
            out.append(w)
    return out


def search(faqs, query, limit=3):
    q = set(tokens(query))
    if not q:
        return []
    docs = [(f, set(tokens(f["question"])), set(tokens(f["answer"]))) for f in faqs]
    n = len(docs)

    def idf(t):
        df = sum(1 for _, qt, at in docs if t in qt or t in at)
        return math.log(1 + n / (1 + df))

    scored = []
    for f, qt, at in docs:
        in_q = q & qt
        in_a = (q & at) - in_q
        score = 2 * sum(idf(t) for t in in_q) + sum(idf(t) for t in in_a)
        # Need real evidence: a hit in the question, or two distinct hits in the answer.
        if in_q or len(in_a) >= 2:
            scored.append((score, bool(in_q), f))
    scored.sort(key=lambda x: (-x[0], x[2]["faq_id"]))
    if not scored:
        return []
    top = scored[0][0]
    # Extra results must also match the question itself and score close to the best one.
    rest = [f for s, hit_q, f in scored[1:] if hit_q and s >= 0.5 * top]
    return [scored[0][2]] + rest[: limit - 1]
