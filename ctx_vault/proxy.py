import http.client as http
import json
import secrets
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .engine import meter, optimize
from .vault import encode

RESPONSES = "/v1/responses"
CHAT = "/v1/chat/completions"
CLAUDE = "/v1/messages"
LIMIT = 32 * 1024**2
HEADERS = {
    "authorization",
    "x-api-key",
    "anthropic-version",
    "anthropic-beta",
    "openai-organization",
    "openai-project",
    "openai-beta",
    "x-goog-api-key",
    "idempotency-key",
}


class Server(ThreadingHTTPServer):
    def __init__(
        self,
        vault,
        port=8787,
        openai="https://api.openai.com/v1",
        anthropic="https://api.anthropic.com/v1",
        recent=3,
        k=2,
        rate=1.0,
        mode="auto",
    ):
        self.vault = vault
        self.unit, self.count = meter(mode)
        self.recent, self.k, self.rate = recent, k, rate
        self.bases = {
            RESPONSES: urlsplit(openai),
            CHAT: urlsplit(openai),
            CLAUDE: urlsplit(anthropic),
        }
        for base in self.bases.values():
            if (
                not base.hostname
                or base.username
                or base.query
                or base.fragment
                or (
                    base.scheme != "https"
                    and not (
                        base.scheme == "http"
                        and base.hostname in ("localhost", "127.0.0.1", "::1")
                    )
                )
            ):
                raise ValueError("Use HTTPS or a loopback HTTP upstream")
        super().__init__(("127.0.0.1", port), Handler)


class Handler(BaseHTTPRequestHandler):
    timeout = 120

    def log_request(self, code="-", size="-"):
        self.log_message("%s %s", self.command, code)

    def allowed(self):
        host = self.headers.get("Host", "").split(":")[0]
        origin = self.headers.get("Origin")
        if host not in ("127.0.0.1", "localhost") or (
            origin and origin != "http://" + self.headers.get("Host", "")
        ):
            self.send_error(403)
            return False
        return True

    def respond(self, data, mime="application/json", status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self.allowed():
            return
        if self.path == "/v1/models":
            base = self.server.bases[CHAT]
            conn = (
                http.HTTPSConnection if base.scheme == "https" else http.HTTPConnection
            )(base.hostname, base.port, timeout=30)
            try:
                conn.request(
                    "GET",
                    base.path.rstrip("/") + "/models",
                    headers={
                        k: v for k, v in self.headers.items() if k.lower() in HEADERS
                    },
                )
                with conn.getresponse() as resp:
                    return self.respond(resp.read(), status=resp.status)
            except (OSError, http.HTTPException):
                return self.send_error(502)
            finally:
                conn.close()
        if self.path not in ("/stats", "/stats.json", "/stats.html"):
            return self.send_error(404)
        stats = self.server.vault.stats()
        if self.path == "/stats.html" or (
            self.path == "/stats" and "text/html" in self.headers.get("Accept", "")
        ):
            rows = "".join(
                f"<tr><td>{r['unit']}<td>{r['requests']}<td>{r['before']:,}<td>{r['after']:,}<td>{r['saved_percent']}%<td>{r['estimated_usd_saved'] if r['estimated_usd_saved'] is not None else '—'}"
                for r in stats
            )
            return self.respond(
                f"""<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=5><title>ctx-vault</title>
   <style>body{{background:#101923;color:#e2f4ff;font:16px system-ui;margin:7%}}td,th{{padding:1em;text-align:left;border-bottom:1px solid #395064}}h1{{color:#63e8be}}</style>
   <h1>ctx-vault / savings</h1><table><tr><th>Unit<th>Requests<th>Before<th>After<th>Saved<th>Est. USD saved{rows}</table>
   <p>Compact JSON input · local counts, excluding transport and billing adjustments · refreshes every 5 s</p>""".encode(),
                "text/html; charset=utf-8",
            )
        else:
            self.respond(encode(stats))

    def do_POST(self):
        if not self.allowed():
            return
        s = self.server
        path = urlsplit(self.path).path
        if path not in s.bases:
            return self.send_error(404)
        if self.headers.get("Transfer-Encoding") or self.headers.get(
            "Content-Encoding"
        ):
            return self.send_error(415)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= LIMIT:
                return self.send_error(413)
            payload = json.loads(self.rfile.read(size))
            if path == RESPONSES:
                if not isinstance(payload.get("input"), (str, list)):
                    raise ValueError
            elif (
                not isinstance(payload.get("messages"), list) or not payload["messages"]
            ):
                raise ValueError
            original = encode(payload)
            body = optimize(payload, path == CLAUDE, s.recent, s.k)
            data = encode(body)
            before, after = s.count(original), s.count(data)
            if after > before and path != CLAUDE:
                data, after = original, before
        except (TypeError, AttributeError, ValueError, KeyError, RecursionError):
            return self.send_error(400)
        session = self.headers.get("X-Ctx-Session") or secrets.token_hex(16)
        if not session.isprintable() or len(session) > 256:
            return self.send_error(400)
        try:
            row = s.vault.save(session, payload)
        except sqlite3.Error:
            return self.send_error(503)
        base = s.bases[path]
        conn = (
            http.HTTPSConnection if base.scheme == "https" else http.HTTPConnection
        )(base.hostname, base.port, timeout=120)
        headers = {k: v for k, v in self.headers.items() if k.lower() in HEADERS}
        headers["Content-Type"] = "application/json"
        started = False
        try:
            query = urlsplit(self.path).query
            conn.request(
                "POST",
                base.path.rstrip("/") + path[3:] + ("?" + query if query else ""),
                data,
                headers,
            )
            with conn.getresponse() as resp:
                self.send_response(resp.status)
                self.send_header("X-Ctx-Session", session)
                for key, val in resp.getheaders():
                    if key.lower() in (
                        "content-type",
                        "content-encoding",
                        "retry-after",
                        "request-id",
                        "x-request-id",
                        "content-length",
                    ):
                        self.send_header(key, val)
                started = True
                self.end_headers()
                reply = bytearray()
                while chunk := resp.read1(65536):
                    self.wfile.write(chunk)
                    reply.extend(chunk)
                if 200 <= resp.status < 300 and resp.length in (None, 0):
                    s.vault.finish(row, reply, s.unit, before, after, s.rate)
        except (OSError, http.HTTPException):
            if not started:
                self.send_error(502)
        finally:
            conn.close()
