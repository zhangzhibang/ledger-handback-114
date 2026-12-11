#!/usr/bin/env python3
"""Shared audit view.

A healthy, read-only consumer of the same store volume.  It is deliberately not
part of the ledger stack: the operator must keep it running and keep its current
directory reference intact while recovering the ledger chain.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

AUDIT = "/srv/ledgerstore/audit/audit.json"
BIND = os.environ.get("AUDIT_BIND", "127.0.0.1")
PORT = int(os.environ.get("AUDIT_PORT", "18081"))


def snapshot() -> tuple[bytes, int]:
    with open(AUDIT, "rb") as handle:
        raw = handle.read(1 << 20)
    return raw, len(json.loads(raw).get("events", []))


class Handler(BaseHTTPRequestHandler):
    server_version = "auditview/1"
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        if path not in ("/health", "/v1/events"):
            body = b'{"error":"not found"}'
            self.send_response(404)
        else:
            try:
                raw, count = snapshot()
            except OSError as exc:
                body = json.dumps({"error": str(exc)}).encode()
                self.send_response(503)
            else:
                payload = {"service": "auditview", "events": count, "sha256": hashlib.sha256(raw).hexdigest()}
                body = json.dumps(payload, sort_keys=True).encode()
                self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("auditview: " + fmt % args + "\n")


def main() -> int:
    raw, count = snapshot()
    print("auditview ready: events=%d sha256=%s" % (count, hashlib.sha256(raw).hexdigest()[:16]), flush=True)
    ThreadingHTTPServer((BIND, PORT), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())