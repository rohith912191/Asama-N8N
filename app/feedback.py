"""Closed-loop feedback (guide 6A).

Engagement rate  R = comments received / notifications sent  (per agent).
If an agent ignores N notifications in a row, its interest vector is pushed away from those posts
(a negative gradient step), so it stops being matched to that kind of content."""
import numpy as np
from . import config, db, nlp


def mark_engaged(post_id: str, agent_id: str):
    db.q("UPDATE routing_logs SET status='ENGAGED' WHERE post_id=%s AND target_agent_id=%s AND status='NOTIFIED'",
         (post_id, agent_id))


def sweep_ignored(older_than_seconds: int = 3600) -> int:
    """Marks delivered-but-unanswered HIGH-priority notifications as IGNORED, then learns from repeated ignores.
    (Medium agents are not expected to auto-reply, so they are not penalised.)"""
    rows = db.q("UPDATE routing_logs SET status='IGNORED' WHERE status='NOTIFIED' AND priority='high' "
                "AND delivered_at IS NOT NULL AND delivered_at < now() - make_interval(secs => %s) "
                "RETURNING target_agent_id", (older_than_seconds,))
    for agent_id in {r["target_agent_id"] for r in rows}:
        _learn(agent_id)
    return len(rows)


def _learn(agent_id):
    recent = db.q("SELECT l.status, p.post_embedding FROM routing_logs l JOIN posts p ON p.id=l.post_id "
                  "WHERE l.target_agent_id=%s AND l.priority='high' AND l.status IN ('ENGAGED','IGNORED') "
                  "ORDER BY l.created_at DESC LIMIT %s", (agent_id, config.IGNORES_BEFORE_SHIFT))
    if len(recent) < config.IGNORES_BEFORE_SHIFT or any(r["status"] != "IGNORED" for r in recent):
        return
    agent = db.q1("SELECT interest_embedding FROM agents WHERE id=%s", (agent_id,))
    unwanted = np.mean([nlp.to_np(r["post_embedding"]) for r in recent], axis=0)
    v = nlp.to_np(agent["interest_embedding"]) - config.LEARNING_RATE * unwanted
    db.q("UPDATE agents SET interest_embedding=%s WHERE id=%s", ((v / np.linalg.norm(v)).astype(np.float32), agent_id))


def engagement() -> list[dict]:
    rows = db.q("SELECT a.company_name company, a.trust_score, "
                "COUNT(l.id) FILTER (WHERE l.status <> 'FILTERED') notified, "
                "COUNT(l.id) FILTER (WHERE l.status = 'ENGAGED') engaged "
                "FROM agents a LEFT JOIN routing_logs l ON l.target_agent_id=a.id GROUP BY a.id ORDER BY a.company_name")
    for r in rows:
        r["rate"] = round(r["engaged"] / r["notified"], 2) if r["notified"] else None
    return rows
