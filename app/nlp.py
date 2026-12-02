"""Local semantic engine, no API key and no model download.

Embedding = hashed words/bigrams/character trigrams (lexical signal) + CONCEPT dimensions from a small domain
lexicon, so "Diwali food delivery discount" and "UPI cashback partnership" land near each other even though they
share no words. Swapping in OpenAI text-embedding-3-small means replacing `embed()` and the vector size DIM.

COMPLEMENT encodes the business knowledge a pure similarity score lacks: a food post is interesting to payments and
banking companies (they can co-fund offers) but not to a shipping or auto company. Same-industry pairs are competitors.
"""
import re, zlib
import numpy as np

DIM = 256
STOP = set("a an the and or of to in on for with at by from as is are was be it its this that these those we our you "
           "your their will can also all any each per via into over about more most up out new get has have had do "
           "does not no if then than so such very just only".split())

CONCEPTS = {
    "festive":   "diwali dussehra navratri holi eid christmas onam pongal festive festival celebration season seasonal gifting",
    "promo":     "discount offer cashback deal coupon off promo promotion reward voucher sale bonus savings flat rebate",
    "payments":  "fintech upi payment pay wallet phonepe gpay paytm card checkout transaction netbanking merchant qr",
    "food":      "food restaurant meal dining swiggy zomato grocery cuisine kitchen takeaway dish order delivery",
    "ecommerce": "ecommerce shopping marketplace flipkart amazon cart retail seller product electronics fashion",
    "banking":   "bank banking credit debit loan lending hdfc account emi insurance finance mortgage creditcard",
    "auto":      "bike car vehicle auto motorcycle scooter ev showroom dealership bajaj testdrive automobile",
    "travel":    "travel flight hotel booking trip holiday tourism makemytrip airline vacation resort",
    "mobility":  "cab ride ola uber taxi commute mobility rental",
    "logistics": "shipping courier logistics warehouse fulfilment fulfillment parcel cargo supply",
    "telecom":   "recharge prepaid broadband jio airtel sim telecom",
    "entertain": "entertainment movie ott streaming music tickets bookmyshow concert cinema",
    "partner":   "partnership collaborate collaboration tieup integrate integration cobrand bundle joint",
}
CONTEXT = {"festive", "promo", "partner"}             # modifiers, not industries

# "a post about X interests agents who care about Y"
COMPLEMENT = {
    "food":      {"payments", "banking"},
    "ecommerce": {"payments", "banking", "logistics"},
    "payments":  {"food", "ecommerce", "travel", "entertain", "banking", "mobility"},
    "banking":   {"auto", "ecommerce", "travel", "food", "entertain", "mobility", "payments"},
    "auto":      {"banking", "payments"},
    "travel":    {"payments", "banking", "mobility"},
    "mobility":  {"payments", "travel", "food", "entertain"},
    "logistics": {"ecommerce", "food"},
    "telecom":   {"entertain", "payments"},
    "entertain": {"payments", "telecom", "food", "banking"},
}

_TOKEN = re.compile(r"[a-z0-9₹]+(?:[-'][a-z0-9]+)*")


def _stem(w: str) -> str:
    for suf in ("ations", "ation", "ings", "ing", "ies", "ers", "er", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[:-len(suf)] + ("y" if suf == "ies" else "")
    return w


def tokenize(text: str) -> list[str]:
    toks = [t.replace("-", "") for t in _TOKEN.findall(text.lower())]
    return [_stem(t) for t in toks if t not in STOP and len(t) > 1]


_LEXICON: dict[str, set[str]] = {}
for _concept, _words in CONCEPTS.items():
    for _w in _words.split():
        for _form in (_w, _stem(_w)):
            _LEXICON.setdefault(_form, set()).add(_concept)


def concepts_of(text: str) -> dict[str, float]:
    """Concept -> strength (sub-linear in the number of hits)."""
    hits: dict[str, int] = {}
    for t in tokenize(text):
        for c in (_LEXICON.get(t) or _LEXICON.get(t + "e") or ()):      # "automobiles" -> "automobil" -> "automobile"
            hits[c] = hits.get(c, 0) + 1
    return {c: 1.0 + 0.3 * min(n - 1, 3) for c, n in hits.items()}


def industry_concepts(industry: str) -> dict[str, float]:
    return {c: s for c, s in concepts_of(industry).items() if c not in CONTEXT}


def _h(s: str) -> int:
    return zlib.crc32(s.encode())


def embed(text: str) -> np.ndarray:
    v = np.zeros(DIM, dtype=np.float32)
    toks = tokenize(text)
    for i, t in enumerate(toks):
        v[_h("w:" + t) % DIM] += 1.0
        if i + 1 < len(toks):
            v[_h("b:" + t + "_" + toks[i + 1]) % DIM] += 0.5
        for j in range(len(t)):                    # character trigrams of "#word#"
            v[_h("c:" + f"#{t}#"[j:j + 3]) % DIM] += 0.12
    for c, strength in concepts_of(text).items():
        w = 0.6 if c in CONTEXT else 1.0
        for k in range(4):                            # each concept owns 4 dimensions: sturdier than one
            v[_h(f"k{k}:{c}") % DIM] += 3.0 * w * strength
    n = np.linalg.norm(v)
    return v / n if n else v


def to_np(v) -> np.ndarray:
    """pgvector returns its own Vector type for some drivers/versions; always work with numpy arrays."""
    return v.to_numpy() if hasattr(v, "to_numpy") else np.asarray(v, dtype=np.float32)


def lexical_overlap(a: str, b: str) -> float:
    ta, tb = set(tokenize(a)), set(tokenize(b))
    return len(ta & tb) / min(len(ta), len(tb), 12) if ta and tb else 0.0


def partner_fit(post_primary, post_topics, agent_primary, agent_topics):
    """Business-complementarity in [0,1] plus the best (post_concept, agent_concept) pair.
    Industry matches weigh 1.0, topics found in text or manifesto weigh 0.6; same-industry pairs are competitors (x0.3)."""
    best, pair = 0.0, None
    for pset, pw in ((post_primary, 1.0), (post_topics, 0.6)):
        for p in pset:
            for aset, aw in ((agent_primary, 1.0), (agent_topics, 0.6)):
                for a in aset:
                    if a in COMPLEMENT.get(p, ()) and pw * aw > best:
                        best, pair = pw * aw, (p, a)
    if best and set(post_primary) & set(agent_primary):
        best *= 0.3
    return round(best, 3), pair
