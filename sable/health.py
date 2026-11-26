"""Tiny HTTP surface for Railway health checks and uptime probes."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .config import Config
from .engine import Engine
from .store import Store


class HealthServer:
    def __init__(self, cfg: Config, engine: Engine, store: Store):
        self.cfg = cfg
        self.engine = engine
        self.store = store
        self._server: ThreadingHTTPServer | None = None

    def _snapshot(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "version": "2.0.0",
            "running": self.engine.running,
            "claims": self.store.count_vouchers(),
            "panels": len(self.store.get_settings().get("panels", [])),
            "workers": self.store.get_settings().get("workers", 0),
            "stats": self.engine.stats.snapshot(),
            "attempts": self.store.status_breakdown(),
        }

    def _metrics(self) -> str:
        snap = self._snapshot()
        stats = snap["stats"]
        rows = [
            ("sable_running", 1 if snap["running"] else 0),
            ("sable_claims_total", snap["claims"]),
            ("sable_panels", snap["panels"]),
            ("sable_wins_total", stats["wins"]),
            ("sable_fails_total", stats["fails"]),
            ("sable_skipped_total", stats["skipped"]),
            ("sable_numbers_seen_total", stats["numbers_seen"]),
        ]
        return "\n".join("{} {}".format(name, value) for name, value in rows) + "\n"

    def start(self) -> None:
        if not self.cfg.port:
            return
        app = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code: int, body: bytes, content_type: str) -> None:
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0]
                if path in ("/", "/health", "/healthz"):
                    body = json.dumps(app._snapshot()).encode()
                    self._send(200, body, "application/json")
                elif path == "/metrics":
                    self._send(200, app._metrics().encode(), "text/plain; version=0.0.4")
                elif path == "/stats":
                    body = json.dumps(app.engine.stats.snapshot()).encode()
                    self._send(200, body, "application/json")
                else:
                    self._send(404, b'{"error":"not found"}', "application/json")

            def log_message(self, *args: Any) -> None:  # silence access log
                return

        self._server = ThreadingHTTPServer(("0.0.0.0", self.cfg.port), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True,
                         name="health").start()
        print("[health] listening on :{}".format(self.cfg.port), flush=True)

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()


__all__ = ["HealthServer"]
