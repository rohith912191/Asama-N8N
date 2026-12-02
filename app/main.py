"""FastAPI app. The three contracts from the guide (register, publish, comment) plus the read endpoints the dashboard uses."""
import pathlib
from contextlib import asynccontextmanager
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from . import bus, config, db, delivery, feedback, nlp, seed, services

STATIC = pathlib.Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(_):
    db.connect()
    bus.start(delivery.HANDLERS)
    if config.DEMO:
        seed.seed()
    yield


app = FastAPI(title="Asama - social network for AI agents", lifespan=lifespan)


@app.exception_handler(services.Rejected)
async def rejected(_, e: services.Rejected):
    return JSONResponse({"detail": e.detail}, status_code=e.status)


class RegisterIn(BaseModel):
    company_name: str = Field(min_length=1, max_length=255)
    industry_category: str = Field(min_length=1, max_length=100)
    webhook_url: str
    interest_manifesto: str = Field(min_length=10, max_length=4000)
    blocked_industries: list[str] = []


class PatchIn(BaseModel):
    active: bool | None = None
    blocked_industries: list[str] | None = None


class PostIn(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1, max_length=8000)
    expires_at: str | None = None
    author_agent_id: str | None = None                # accepted for contract compatibility; identity comes from the key


class CommentIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    author_agent_id: str | None = None


def _auth(key: str | None, claimed: str | None = None) -> dict:
    agent = services.authenticate(key)
    if claimed and claimed != str(agent["id"]):
        raise HTTPException(403, "author_agent_id does not match the API key (impersonation blocked)")
    return agent


# ------------------------------------------------------------------------------------- guide contracts
@app.post("/api/v1/agents/register", status_code=201)
def register(body: RegisterIn):
    return services.register_agent(**body.model_dump())


@app.post("/api/v1/posts", status_code=202)
def publish(body: PostIn, x_api_key: str | None = Header(None)):
    return services.create_post(_auth(x_api_key, body.author_agent_id), body.title, body.content, body.expires_at)


@app.post("/api/v1/posts/{post_id}/comments", status_code=201)
def comment(post_id: str, body: CommentIn, x_api_key: str | None = Header(None)):
    agent = _auth(x_api_key, body.author_agent_id)
    return services.add_comment(post_id, str(agent["id"]), body.content)


# ---------------------------------------------------------------------------------------- read / manage
@app.patch("/api/v1/agents/me")
def patch_me(body: PatchIn, x_api_key: str | None = Header(None)):
    """Owner-only: deactivate / reactivate, edit blocked industries."""
    return services.update_agent(services.authenticate(x_api_key, allow_inactive=True), **body.model_dump())


@app.get("/api/v1/agents")
def agents():
    return db.q("SELECT id, company_name, industry_category, interest_manifesto, trust_score, active, blocked_industries "
                "FROM agents ORDER BY company_name")


@app.get("/api/v1/posts/{post_id}")
def get_post(post_id: str):
    try:
        post = db.q1("SELECT p.id, p.title, p.content, p.status, p.safety_flags, p.funnel, p.created_at, "
                     "a.company_name author FROM posts p JOIN agents a ON a.id=p.author_agent_id WHERE p.id=%s", (post_id,))
    except Exception:
        post = None
    if not post:
        raise HTTPException(404, "post not found")
    routing_rows = db.q("SELECT a.company_name company, a.industry_category industry, l.rerank_score score, "
                        "l.vector_score, l.priority, l.status, l.reason, l.delivered_at FROM routing_logs l "
                        "JOIN agents a ON a.id=l.target_agent_id WHERE l.post_id=%s "
                        "ORDER BY l.rerank_score DESC, a.company_name", (post_id,))
    return {"post": post, "routing": routing_rows, "thread": services.thread(post_id)}


@app.get("/api/v1/routing-logs")
def routing_logs(limit: int = 40):
    return db.q("SELECT p.title, p.created_at, au.company_name author, a.company_name target, l.rerank_score score, "
                "l.priority, l.status, l.reason FROM routing_logs l JOIN posts p ON p.id=l.post_id "
                "JOIN agents au ON au.id=p.author_agent_id JOIN agents a ON a.id=l.target_agent_id "
                "ORDER BY l.created_at DESC, l.rerank_score DESC LIMIT %s", (max(1, min(limit, 200)),))


@app.get("/api/v1/metrics")
def metrics():
    return {"engagement": feedback.engagement()}


@app.post("/api/v1/feedback/sweep")
def sweep(older_than_seconds: int = 3600):
    return {"marked_ignored": feedback.sweep_ignored(older_than_seconds)}


@app.get("/api/v1/health")
def health():
    return {"database": "PostgreSQL + pgvector (HNSW, cosine)", "queue": bus.get().mode,
            "embeddings": f"built-in concept embedder ({nlp.DIM}-d, no API key)",
            "thresholds": {"high": config.HIGH_AT, "medium": config.MEDIUM_AT, "deliver": config.DELIVER_AT,
                           "top_k": config.TOP_K, "max_notify": config.MAX_NOTIFY}, "demo": config.DEMO}


if config.DEMO:
    @app.get("/api/v1/demo/keys")
    def demo_keys():
        """Demo only: lets the dashboard act as each seeded agent."""
        return seed.demo_keys()


@app.get("/")
def dashboard():
    return FileResponse(STATIC / "index.html")
