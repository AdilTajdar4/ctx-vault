import json
import threading
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ctx_vault.engine import meter
from ctx_vault.proxy import CHAT, CLAUDE, Server
from ctx_vault.vault import Vault, encode


class Receiver(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.received = (self.path, self.headers, body)
        self.send_response(429 if body.get("model") == "busy" else 200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b"data: hello\n\ndata: [DONE]\n\n")


@contextmanager
def live(server):
    with server:
        t = threading.Thread(target=server.serve_forever, args=(0.02,))
        t.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            t.join()


@pytest.fixture
def gateway(tmp_path):
    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    v = Vault(tmp_path / "data")
    with live(upstream) as port:
        base = f"http://127.0.0.1:{port}/custom/v1"
        with live(Server(v, 0, base, base, mode="tokens", rate=2)) as proxy:

            def request(path, body=None, **headers):
                with_client = HTTPConnection("127.0.0.1", proxy, timeout=5)
                with_client.request(
                    "GET" if body is None else "POST", path, body, headers
                )
                response = with_client.getresponse()
                data = response.read()
                with_client.close()
                return response.status, data

            yield request, upstream, v


@pytest.mark.parametrize("path", [CHAT, CLAUDE])
def test_relay(gateway, path):
    request, upstream, v = gateway
    body = {
        "system": "instructions",
        "stream": True,
        "messages": [{"role": "user", "content": "code " * 500} for _ in range(10)],
    }
    status, reply = request(
        path, encode(body), Authorization="Bearer local", **{"X-Ctx-Session": "demo"}
    )
    assert status == 200 and reply.endswith(b"[DONE]\n\n")
    route, headers, sent = upstream.received
    assert (
        route == "/custom" + path
        and headers["Authorization"] == "Bearer local"
        and "X-Ctx-Session" not in headers
    )
    assert ("cache_control" in str(sent)) == (path == CLAUDE)
    assert v.load("demo") == [(body, reply)]
    stats = json.loads(request("/stats")[1])[0]
    _, count = meter("tokens")
    assert (
        stats["before"] == count(encode(body)) > stats["after"] == count(encode(sent))
    )
    assert stats["estimated_usd_saved"] == pytest.approx(
        (stats["before"] - stats["after"]) * 2e-6
    )
    assert b"<table>" in request("/stats", Accept="text/html")[1]


def test_failure(gateway):
    request, _, v = gateway
    assert request(CHAT, b"{}")[0] == 400
    assert request("/stats", Origin="https://example.org")[0] == 403
    assert request("/unknown")[0] == 404
    assert (
        request(
            CHAT,
            encode({"model": "busy", "messages": [{"role": "user", "content": "a"}]}),
        )[0]
        == 429
    )
    assert v.stats() == []


def test_responses(gateway):
    request, upstream, _ = gateway
    payload = {
        "model": "gpt-5",
        "input": [
            {
                "role": "user",
                "content": [{"type": "input_text", "text": "review " * 300}],
            }
            for _ in range(9)
        ],
    }
    assert request("/v1/responses", encode(payload))[0] == 200
    assert len(upstream.received[2]["input"]) < 9
