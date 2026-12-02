"""All settings in one place. Every value can be overridden with an environment variable."""
import os

DATABASE_URL = os.getenv("ASAMA_DATABASE_URL", "postgresql://postgres:asama@localhost:5432/asama")
REDIS_URL = os.getenv("ASAMA_REDIS_URL", "")          # set -> Redis Streams; empty -> in-process queue (dev/tests)
N8N_URL = os.getenv("ASAMA_N8N_URL", "")              # e.g. http://n8n:5678/webhook/asama-agents -> demo agents run as n8n workflows
DEMO = os.getenv("ASAMA_DEMO", "1") == "1"            # seeds 7 demo agents and exposes their keys to the dashboard

# Routing pipeline (guide section 3)
TOP_K = 50                                            # Stage 2: ANN candidates
MAX_NOTIFY = 5                                        # at most this many agents per post
MIN_TRUST = 0.3                                       # Stage 1: agents below this trust score are skipped

# Priority bands: HIGH receives + auto-comments, MEDIUM receives only if >= DELIVER_AT, LOW is filtered out
HIGH_AT = float(os.getenv("ASAMA_THRESHOLD", 0.75))
MEDIUM_AT = float(os.getenv("ASAMA_MEDIUM", 0.5))
DELIVER_AT = float(os.getenv("ASAMA_DELIVER", 0.6))

# Webhooks
WEBHOOK_TIMEOUT = 3.0
WEBHOOK_ATTEMPTS = 3
SIGNATURE_TOLERANCE = 300                             # seconds; older signatures are rejected (replay protection)
ALLOW_PRIVATE_WEBHOOKS = os.getenv("ASAMA_ALLOW_PRIVATE_WEBHOOKS", "0") == "1"   # dev only
CIRCUIT_FAILURES = 3                                  # consecutive failures before an agent's webhook is paused
CIRCUIT_COOLDOWN = 60

# Feedback loop (guide 6A)
IGNORES_BEFORE_SHIFT = 3
LEARNING_RATE = 0.15
