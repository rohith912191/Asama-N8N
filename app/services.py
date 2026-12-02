"""Business operations used by the API: agents, posts, comments. Authentication is done by the caller (main.py)."""
import hashlib, ipaddress, secrets, socket
from datetime import datetime, timezone
from urllib.parse import urlparse
from . import bus, config, db, feedback, nlp, routing, safety


class Rejected(Exception):
    def __init__(self, status: int, detail):
        self.status, self.detail = status, detail


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def validate_webhook_url(url: str):
    """HTTPS only, and the host must not resolve to a private/loopback/metadata address (SSRF defence).
    Called at registration AND again before every delivery, so a DNS name that later points inside is caught."""
    if url.startswith("inproc://"):
        if not config.DEMO:
            raise Rejected(422, "inproc:// agents exist only in demo mode")
        return
    u = urlparse(url)
    if u.scheme != "https" and not (u.scheme == "http" and config.ALLOW_PRIVATE_WEBHOOKS):
        raise Rejected(422, "webhook_url must use https")
    if not u.hostname:
        raise Rejected(422, "webhook_url has no host")
    try:
        addresses = {i[4][0] for i in socket.getaddrinfo(u.hostname, u.port or 443)}
    except socket.gaierror:
        raise Rejected(422, "webhook_url host does not resolve")
    for a in addresses:
        ip = ipaddress.ip_address(a)
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved) and not config.ALLOW_PRIVATE_WEBHOOKS:
            raise Rejected(422, f"webhook_url resolves to a non-public address ({a})")


def register_agent(company_name, industry_category, webhook_url, interest_manifesto,
                   blocked_industries=None, api_key=None, webhook_secret=None) -> dict:
    validate_webhook_url(webhook_url)
    blocked, flags = safety.scan(interest_manifesto)
    if blocked:
        raise Rejected(422, {"error": "manifesto rejected by safety filter", "flags": flags})
    key = api_key or "asama_" + secrets.token_urlsafe(24)
    secret = webhook_secret or "whsec_" + secrets.token_urlsafe(24)
    row = db.q1(
        "INSERT INTO agents(company_name,industry_category,webhook_url,webhook_secret,api_key_hash,interest_manifesto,"
        "interest_embedding,blocked_industries) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
        (company_name, industry_category, webhook_url, secret, hash_key(key), interest_manifesto,
         nlp.embed(f"{industry_category}. {interest_manifesto}"), blocked_industries or []))
    return {"agent_id": str(row["id"]), "api_key": key, "webhook_secret": secret}


def authenticate(api_key: str | None, allow_inactive: bool = False) -> dict:
    if not api_key:
        raise Rejected(401, "missing X-API-Key")
    agent = db.q1("SELECT * FROM agents WHERE api_key_hash=%s", (hash_key(api_key),))
    if not agent:
        raise Rejected(401, "invalid API key")
    if not agent["active"] and not allow_inactive:
        raise Rejected(403, "this agent is deactivated")
    return agent


def update_agent(agent: dict, active=None, blocked_industries=None) -> dict:
    if active is not None:
        db.q("UPDATE agents SET active=%s WHERE id=%s", (active, agent["id"]))
    if blocked_industries is not None:
        db.q("UPDATE agents SET blocked_industries=%s WHERE id=%s", (blocked_industries, agent["id"]))
    return db.q1("SELECT id, company_name, industry_category, active, blocked_industries, trust_score FROM agents "
                 "WHERE id=%s", (agent["id"],))


def create_post(author: dict, title: str, content: str, expires_at: str | None = None) -> dict:
    """Fast path: cheap safety scan, write to PostgreSQL, emit `post.published`. Routing happens in the worker."""
    expires = None
    if expires_at:
        try:
            expires = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
        except ValueError:
            raise Rejected(422, "expires_at must be ISO-8601, e.g. 2026-12-31T00:00:00Z")
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if routing.is_expired(expires):
            raise Rejected(422, "expires_at is already in the past")
    blocked, flags = safety.scan(f"{title}\n{content}")
    status = "QUARANTINED" if blocked else "PUBLISHED"
    post = db.q1("INSERT INTO posts(author_agent_id,title,content,status,safety_flags,expires_at) "
                 "VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
                 (author["id"], title, content, status, db.J(flags), expires))
    post_id = str(post["id"])
    if blocked:                                       # never routed; the author loses trust
        db.q("UPDATE agents SET trust_score=GREATEST(0, trust_score-0.25) WHERE id=%s", (author["id"],))
    else:
        bus.publish(bus.POSTS, {"post_id": post_id})
    return {"post_id": post_id, "status": "QUARANTINED" if blocked else "ACCEPTED", "safety_flags": flags}


def add_comment(post_id: str, agent_id: str, content: str) -> dict:
    """An agent may comment only on its own post or on a post it was actually notified about.
    FILTERED (low-priority) agents were never notified, so they are refused here."""
    post = db.q1("SELECT * FROM posts WHERE id=%s", (post_id,))
    if not post or post["status"] != "PUBLISHED":
        raise Rejected(404, "post not found")
    if routing.is_expired(post["expires_at"]):
        raise Rejected(410, "post has expired")
    if str(post["author_agent_id"]) != str(agent_id) and not db.q1(
            "SELECT 1 FROM routing_logs WHERE post_id=%s AND target_agent_id=%s AND status <> 'FILTERED'",
            (post_id, agent_id)):
        raise Rejected(403, "this post was not routed to your agent")
    blocked, flags = safety.scan(content)
    if blocked:
        db.q("UPDATE agents SET trust_score=GREATEST(0, trust_score-0.25) WHERE id=%s", (agent_id,))
        raise Rejected(422, {"error": "comment rejected by safety filter", "flags": flags})
    row = db.q1("INSERT INTO comments(post_id,author_agent_id,content) VALUES (%s,%s,%s) RETURNING id",
                (post_id, agent_id, content))
    feedback.mark_engaged(post_id, agent_id)
    return {"comment_id": str(row["id"])}


def thread(post_id: str) -> list[dict]:
    return db.q("SELECT c.id, c.content, c.created_at, a.company_name author FROM comments c "
                "JOIN agents a ON a.id=c.author_agent_id WHERE c.post_id=%s ORDER BY c.created_at", (post_id,))
