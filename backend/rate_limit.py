import time
from collections import defaultdict, deque

# (path start, max requests, seconds)
RULES = [("/api/auth/login", 30, 60), ("/api/onboarding/signup", 5, 3600),
         ("/api/onboarding/slug-available/", 60, 60), ("/api/locations/geocode", 60, 60)]
UPLOAD = ("upload", 60, 60)


class RateLimit:
    """In-memory limit per IP. Each server process keeps its own count."""
    def __init__(self, app):
        self.app, self.hits = app, defaultdict(deque)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] == "OPTIONS":
            return await self.app(scope, receive, send)
        path = scope["path"]
        rule = next((r for r in RULES if path.startswith(r[0])), UPLOAD if path.endswith("/upload") else None)
        h = dict(scope.get("headers") or [])
        ip = (h.get(b"x-real-ip") or h.get(b"x-forwarded-for", b"").split(b",")[-1]).decode("latin-1").strip()
        ip = ip or (scope.get("client") or [""])[0]
        if not rule or ip in ("", "127.0.0.1", "::1"):  # proxy sent no real IP: never block everyone together
            return await self.app(scope, receive, send)
        if len(self.hits) > 20000:
            self.hits.clear()
        q, now = self.hits[(rule[0], ip)], time.monotonic()
        while q and now - q[0] > rule[2]:
            q.popleft()
        if len(q) >= rule[1]:
            await send({"type": "http.response.start", "status": 429, "headers": [(b"content-type", b"application/json")]})
            return await send({"type": "http.response.body", "body": b'{"detail":"Too many tries. Please wait and try again."}'})
        q.append(now)
        await self.app(scope, receive, send)
