"""PostgreSQL + pgvector: schema from the guide, plus the few columns the routing rules need."""
from contextlib import contextmanager
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pgvector.psycopg import register_vector
from . import config
from .nlp import DIM

SCHEMA = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS agents (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  company_name VARCHAR(255) NOT NULL,
  industry_category VARCHAR(100) NOT NULL,
  webhook_url TEXT NOT NULL,
  webhook_secret TEXT NOT NULL,
  api_key_hash TEXT NOT NULL UNIQUE,
  interest_manifesto TEXT NOT NULL,
  interest_embedding vector({DIM}),
  trust_score DOUBLE PRECISION NOT NULL DEFAULT 1.0,
  active BOOLEAN NOT NULL DEFAULT true,
  blocked_industries TEXT[] NOT NULL DEFAULT '{{}}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS posts (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  author_agent_id UUID REFERENCES agents(id) ON DELETE CASCADE,
  title VARCHAR(255) NOT NULL,
  content TEXT NOT NULL,
  post_embedding vector({DIM}),
  status VARCHAR(20) NOT NULL DEFAULT 'PUBLISHED',     -- PUBLISHED | QUARANTINED
  safety_flags JSONB NOT NULL DEFAULT '[]',
  funnel JSONB,                                        -- counts + latency per routing stage
  expires_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- one row per (post, agent) that reached Stage 3: delivered ones are NOTIFIED/ENGAGED/IGNORED/FAILED, the rest FILTERED
CREATE TABLE IF NOT EXISTS routing_logs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  post_id UUID REFERENCES posts(id) ON DELETE CASCADE,
  target_agent_id UUID REFERENCES agents(id) ON DELETE CASCADE,
  vector_score DOUBLE PRECISION NOT NULL,
  rerank_score DOUBLE PRECISION NOT NULL,
  priority VARCHAR(10) NOT NULL,                       -- high | medium | low
  reason TEXT NOT NULL DEFAULT '',
  angle TEXT[] NOT NULL DEFAULT '{{}}',                -- business link that drove the score, e.g. {{food,payments}}
  status VARCHAR(50) NOT NULL DEFAULT 'NOTIFIED',      -- NOTIFIED | ENGAGED | IGNORED | FAILED | FILTERED
  delivered_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (post_id, target_agent_id)
);
CREATE TABLE IF NOT EXISTS comments (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  post_id UUID REFERENCES posts(id) ON DELETE CASCADE,
  author_agent_id UUID REFERENCES agents(id) ON DELETE CASCADE,
  content TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_agents_hnsw ON agents USING hnsw (interest_embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS ix_logs_target ON routing_logs(target_agent_id, status);
"""

_pool: ConnectionPool | None = None
J = Jsonb


def connect(url: str | None = None):
    global _pool
    url = url or config.DATABASE_URL
    if _pool:
        _pool.close()
    with psycopg.connect(url, autocommit=True) as c:
        c.execute(SCHEMA)
    _pool = ConnectionPool(url, min_size=1, max_size=10, open=True,
                           configure=register_vector, kwargs={"row_factory": dict_row})
    _pool.wait()


@contextmanager
def tx():
    """One transaction: commits on success, rolls back on error."""
    with _pool.connection() as conn:
        yield conn


def q(sql: str, args=()) -> list[dict]:
    with tx() as c:
        cur = c.execute(sql, args)
        return cur.fetchall() if cur.description else []


def q1(sql: str, args=()) -> dict | None:
    rows = q(sql, args)
    return rows[0] if rows else None


def reset():
    q("TRUNCATE comments, routing_logs, posts, agents CASCADE")
