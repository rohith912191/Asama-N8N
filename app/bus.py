"""Message bus between the HTTP request and the slow work (guide: Redis Streams decouples publishing from routing).

  post.published  ->  worker: embed, route (3 stages), queue one delivery job per notified agent
  deliveries      ->  worker: signed webhook (+ the agent's autonomous reply)

With ASAMA_REDIS_URL set this is Redis Streams with a consumer group: messages are acknowledged only after the handler
finishes, idle ones from a crashed worker are re-claimed, and failures go to a dead-letter stream. Without Redis a
plain in-process queue gives the same behaviour for development and tests."""
import json, logging, queue, threading
from . import config

log = logging.getLogger("asama.bus")
POSTS, DELIVERIES, DEAD = "asama:posts.published", "asama:deliveries", "asama:dead-letter"
GROUP = "asama-workers"
_bus = None


class LocalBus:
    mode = "in-process queue"

    def __init__(self, handlers):
        self.handlers = handlers
        self.queues = {s: queue.Queue() for s in handlers}
        for stream in handlers:
            threading.Thread(target=self._loop, args=(stream,), daemon=True).start()

    def publish(self, stream, msg):
        self.queues[stream].put(msg)

    def _loop(self, stream):
        while True:
            msg = self.queues[stream].get()
            try:
                self.handlers[stream](msg)
            except Exception:
                log.exception("handler for %s failed", stream)
            finally:
                self.queues[stream].task_done()

    def join(self):                                   # tests: wait until everything (including follow-up jobs) is done
        for _ in range(2):
            for q in self.queues.values():
                q.join()


class RedisBus:
    mode = "redis streams"

    def __init__(self, handlers):
        import redis
        self.r = redis.Redis.from_url(config.REDIS_URL, decode_responses=True)
        self.handlers = handlers
        for stream in handlers:
            try:
                self.r.xgroup_create(stream, GROUP, id="0", mkstream=True)
            except redis.ResponseError as e:
                if "BUSYGROUP" not in str(e):
                    raise
        threading.Thread(target=self._loop, daemon=True).start()

    def publish(self, stream, msg):
        self.r.xadd(stream, {"data": json.dumps(msg)})

    def _loop(self):
        streams = {s: ">" for s in self.handlers}
        while True:
            try:
                for stream in self.handlers:           # take over messages a crashed worker left unacknowledged
                    _, claimed, *_ = self.r.xautoclaim(stream, GROUP, "worker-1", 30000, "0-0", count=10)
                    self._handle(stream, claimed)
                for stream, items in self.r.xreadgroup(GROUP, "worker-1", streams, count=10, block=1000) or []:
                    self._handle(stream, items)
            except Exception:
                log.exception("redis loop error")

    def _handle(self, stream, items):
        for msg_id, fields in items:
            try:
                self.handlers[stream](json.loads(fields["data"]))
            except Exception as e:
                log.exception("handler for %s failed", stream)
                self.r.xadd(DEAD, {"stream": stream, "data": fields["data"], "error": str(e)[:200]})
            self.r.xack(stream, GROUP, msg_id)


def start(handlers):
    global _bus
    _bus = RedisBus(handlers) if config.REDIS_URL else LocalBus(handlers)
    return _bus


def publish(stream, msg):
    _bus.publish(stream, msg)


def get():
    return _bus
