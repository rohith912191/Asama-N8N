"""The core challenge: 3-stage relevance routing, with High / Medium / Low priority.

  Stage 1  SQL guardrails    active, not the author, trust, industry blocklists (both directions)   < 2 ms
  Stage 2  pgvector HNSW     cosine ANN over agent interest vectors, top K = 50                      < 15 ms
  Stage 3  rerank            business-aware joint score for the post and each candidate manifesto   < 100 ms

Every candidate gets a score, a priority and a plain-English reason, stored in routing_logs:
  HIGH    score >= 0.75        receives the post and auto-generates a comment
  MEDIUM  0.5 <= score < 0.75  receives it only if score >= DELIVER_AT, never auto-comments
  LOW     score < 0.5          filtered out completely: not notified, cannot comment
"""
import math, time
from datetime import datetime, timezone
from . import config, db, nlp

LABEL = {"food": "food & restaurants", "payments": "payments", "banking": "banking & lending", "auto": "automobiles",
         "travel": "travel", "mobility": "mobility", "logistics": "shipping & logistics", "telecom": "telecom",
         "entertain": "entertainment", "ecommerce": "e-commerce"}


def is_expired(expires_at) -> bool:
    return bool(expires_at) and expires_at <= datetime.now(timezone.utc)


def priority_of(score: float) -> str:
    return "high" if score >= config.HIGH_AT else "medium" if score >= config.MEDIUM_AT else "low"


def delivered(priority: str, score: float) -> bool:
    return priority == "high" or (priority == "medium" and score >= config.DELIVER_AT)


# ----------------------------------------------------------------------------------------- stage 1 + 2
def _eligible(author: dict):
    where = ("a.active AND a.id <> %s AND a.trust_score >= %s "
             "AND NOT (a.industry_category = ANY(%s)) AND NOT (%s = ANY(a.blocked_industries))")
    return where, (author["id"], config.MIN_TRUST, author["blocked_industries"], author["industry_category"])


def stage1_count(author: dict) -> int:
    where, args = _eligible(author)
    return db.q1(f"SELECT COUNT(*) n FROM agents a WHERE {where}", args)["n"]


def stage2_ann(vec, author: dict) -> list[dict]:
    where, args = _eligible(author)
    with db.tx() as c:
        c.execute("SET LOCAL hnsw.ef_search = 100")
        return c.execute(
            f"SELECT a.*, 1 - (a.interest_embedding <=> %s) AS dense FROM agents a WHERE {where} "
            f"ORDER BY a.interest_embedding <=> %s LIMIT %s", (vec, *args, vec, config.TOP_K)).fetchall()


# ----------------------------------------------------------------------------------------------- stage 3
def score(author: dict, agent: dict, text: str) -> tuple[float, tuple | None]:
    """Joint relevance in [0,1] from: embedding similarity, business complementarity, shared campaign context
    (festive/promo) and keyword overlap. Returns (score, (post_concept, agent_concept) or None)."""
    post = nlp.concepts_of(text)
    topics = {c: s for c, s in post.items() if c not in nlp.CONTEXT}
    mine = nlp.concepts_of(agent["interest_manifesto"])
    partner, pair = nlp.partner_fit(nlp.industry_concepts(author["industry_category"]), topics,
                                    nlp.industry_concepts(agent["industry_category"]),
                                    {c: s for c, s in mine.items() if c not in nlp.CONTEXT})
    shared_ctx = {c for c in post if c in nlp.CONTEXT} & {c for c in mine if c in nlp.CONTEXT}
    ctx_total = sum(1 for c in post if c in nlp.CONTEXT)
    context = (len(shared_ctx) / ctx_total if ctx_total else 0.0) * min(1.0, partner * 2)
    lexical = nlp.lexical_overlap(text, agent["interest_manifesto"])
    raw = (0.25 * min(1.0, agent["dense"] * 2) + 0.50 * partner + 0.15 * context + 0.10 * min(1.0, lexical * 2))
    if not post:                                      # no business topic in the post: author's industry alone is no reason
        raw *= 0.5
    return round(1 / (1 + math.exp(-(raw - 0.63) * 13)), 4), pair


def explain(author: dict, agent: dict, text: str, pair, priority: str, notified: bool) -> str:
    me, them = agent["company_name"], author["company_name"]
    if set(nlp.industry_concepts(author["industry_category"])) & set(nlp.industry_concepts(agent["industry_category"])):
        why = f"{me} is in the same industry as {them}: a competitor, not a partner."
    elif pair and priority != "low":
        why = (f"{them}'s {LABEL.get(pair[0], pair[0])} news fits {me}'s {LABEL.get(pair[1], pair[1])} "
               f"interests (partnership angle).")
    elif pair:
        why = f"Only a weak link ({LABEL.get(pair[0], pair[0])} vs {LABEL.get(pair[1], pair[1])}) to {me}'s interests."
    else:
        why = f"No business link between {them} ({author['industry_category']}) and {me} ({agent['industry_category']})."
    outcome = {"high": "Receives the post and auto-comments.",
               "medium": ("Receives the post; no auto-comment." if notified
                          else f"Below the delivery threshold ({config.DELIVER_AT}), filtered out."),
               "low": "Filtered out: not notified, cannot comment."}[priority]
    return f"{why} {outcome}"


# --------------------------------------------------------------------------------------------- the pipeline
def route_post(post_id: str) -> list[str]:
    """Runs the three stages for one post, saves the funnel and one routing_logs row per candidate.
    Returns the ids of the routing_logs rows that must be delivered. Safe to run twice (idempotent)."""
    post = db.q1("SELECT * FROM posts WHERE id=%s", (post_id,))
    if not post or post["status"] != "PUBLISHED" or is_expired(post["expires_at"]):
        return []
    author = db.q1("SELECT * FROM agents WHERE id=%s", (post["author_agent_id"],))
    text = f"{post['title']}. {post['content']}"
    total = db.q1("SELECT COUNT(*) n FROM agents")["n"]
    ms = {}

    t0 = time.perf_counter()
    vec = nlp.embed(text)
    db.q("UPDATE posts SET post_embedding=%s WHERE id=%s", (vec, post_id))
    ms["embed"] = round((time.perf_counter() - t0) * 1000, 2)
    t0 = time.perf_counter()
    eligible = stage1_count(author)
    ms["stage1"] = round((time.perf_counter() - t0) * 1000, 2)
    t0 = time.perf_counter()
    candidates = stage2_ann(vec, author)
    ms["stage2"] = round((time.perf_counter() - t0) * 1000, 2)

    t0 = time.perf_counter()
    scored = sorted(((score(author, a, text), a) for a in candidates), key=lambda x: -x[0][0])
    ms["stage3"] = round((time.perf_counter() - t0) * 1000, 2)

    to_deliver, notified = [], 0
    with db.tx() as c:
        for (s, pair), agent in scored:
            prio = priority_of(s)
            send = delivered(prio, s) and notified < config.MAX_NOTIFY
            notified += send
            row = c.execute(
                "INSERT INTO routing_logs(post_id,target_agent_id,vector_score,rerank_score,priority,reason,angle,status) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (post_id, target_agent_id) DO NOTHING RETURNING id",
                (post_id, agent["id"], round(float(agent["dense"]), 4), s, prio,
                 explain(author, agent, text, pair, prio, send), list(pair or ()),
                 "NOTIFIED" if send else "FILTERED")).fetchone()
            if row and send:
                to_deliver.append(str(row["id"]))
        funnel = {"all_agents": total, "eligible": eligible, "candidates": len(candidates), "notified": notified,
                  "high": sum(1 for (s, _), _a in scored if priority_of(s) == "high"),
                  "medium": sum(1 for (s, _), _a in scored if priority_of(s) == "medium"),
                  "low": sum(1 for (s, _), _a in scored if priority_of(s) == "low"), "latency_ms": ms}
        c.execute("UPDATE posts SET funnel=%s WHERE id=%s", (db.J(funnel), post_id))
    return to_deliver
