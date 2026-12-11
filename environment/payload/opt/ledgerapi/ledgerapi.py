#!/usr/bin/env python3
"""Ledger API.

The process opens its data root once at startup and keeps the directory FD for
every later read.  A path that is later re-pointed by a mount does not move an
already open FD, so the startup check and the request path must both read
through this FD rather than re-resolving the path.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DATA_ROOT = os.environ.get("LEDGER_DATA_ROOT", "/var/lib/ledgerapi")
BIND = os.environ.get("LEDGER_BIND", "127.0.0.1")
PORT = int(os.environ.get("LEDGER_PORT", "18080"))
RELEASE = os.environ.get("LEDGER_RELEASE", "G42")

STATE: dict = {"fd": None, "release": None, "catalog": None, "objects": None, "digests": {}}
LOCK = threading.Lock()


def _read(name: str, size: int = 1 << 20) -> bytes:
    with os.fdopen(os.open(name, os.O_RDONLY, dir_fd=STATE["fd"]), "rb") as handle:
        return handle.read(size)


def reject(reason: str) -> None:
    print("startup rejected: %s" % reason, flush=True)
    raise SystemExit(1)


def load_view() -> None:
    fd = os.open(DATA_ROOT, os.O_RDONLY | os.O_DIRECTORY)
    STATE["fd"] = fd
    current = _read("CURRENT").decode("utf-8", "replace").strip()
    if not current.startswith("release="):
        reject("CURRENT marker is malformed")
    release = current.split()[0].split("=", 1)[1]
    if release != RELEASE:
        reject("CURRENT names release %s, probe expects %s" % (release, RELEASE))

    app = json.loads(_read("app.json").decode("utf-8"))
    catalog_bytes = _read("catalog.json")
    catalog = json.loads(catalog_bytes.decode("utf-8"))
    if hashlib.sha256(catalog_bytes).hexdigest() != app["catalog_sha256"]:
        reject("catalog digest does not match the release manifest")

    objects = {}
    for object_id, digest in sorted(app["objects"].items()):
        raw = _read("objects/%s.json" % object_id)
        if hashlib.sha256(raw).hexdigest() != digest:
            reject("object digest mismatch: %s" % object_id)
        record = json.loads(raw.decode("utf-8"))
        if record.get("id") != object_id:
            reject("object identity mismatch: %s" % object_id)
        objects[object_id] = record

    if catalog.get("count") != len(objects):
        reject("catalog count does not match published objects")
    total = sum(int(record["amount"]) for record in objects.values())
    if int(catalog.get("total_amount", -1)) != total:
        reject("catalog total does not match published objects")

    STATE.update(fd=fd, release=release, catalog=catalog, objects=objects, digests=app["objects"])


def view_ok() -> tuple[bool, str]:
    """Re-read through the same FD; never re-open the path."""
    try:
        state = STATE
        if state["fd"] is None or state["objects"] is None:
            return False, "data view is not loaded"
        catalog_bytes = _read("catalog.json")
        app = json.loads(_read("app.json").decode("utf-8"))
        if hashlib.sha256(catalog_bytes).hexdigest() != app["catalog_sha256"]:
            return False, "catalog changed under the open data view"
        for object_id, digest in sorted(app["objects"].items()):
            if hashlib.sha256(_read("objects/%s.json" % object_id)).hexdigest() != digest:
                return False, "object changed under the open data view: %s" % object_id
        current = _read("CURRENT").decode("utf-8", "replace").strip()
        if not current.startswith("release=%s" % RELEASE):
            return False, "CURRENT no longer names the expected release"
        return True, "ok"
    except (OSError, ValueError, KeyError) as exc:
        return False, "%s: %s" % (type(exc).__name__, exc)


class Handler(BaseHTTPRequestHandler):
    server_version = "ledgerapi/1"
    protocol_version = "HTTP/1.1"

    def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:  # keep journal readable
        sys.stderr.write("ledgerapi: " + fmt % args + "\n")

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        with LOCK:
            if path == "/livez":
                self._send(200, b'{"live":true}')
                return
            ok, detail = view_ok()
            if path == "/readyz":
                if ok:
                    self._send(200, json.dumps({"ready": True, "release": RELEASE}).encode())
                else:
                    self._send(503, json.dumps({"ready": False, "detail": detail}).encode())
                return
            if not ok:
                self._send(503, json.dumps({"error": "data view not ready", "detail": detail}).encode())
                return
            if path == "/v1/catalog":
                self._send(200, json.dumps({"release": RELEASE, "catalog": STATE["catalog"]}, sort_keys=True).encode())
                return
            if path == "/v1/summary":
                total = sum(int(r["amount"]) for r in STATE["objects"].values())
                body = {"release": RELEASE, "count": len(STATE["objects"]), "total_amount": total}
                self._send(200, json.dumps(body, sort_keys=True).encode())
                return
            if path.startswith("/v1/objects/"):
                object_id = path.split("/", 3)[3]
                record = STATE["objects"].get(object_id)
                if record is None:
                    self._send(404, b'{"error":"unknown object"}')
                    return
                raw = _read("objects/%s.json" % object_id)
                body = {"object": record, "sha256": hashlib.sha256(raw).hexdigest()}
                self._send(200, json.dumps(body, sort_keys=True).encode())
                return
            self._send(404, b'{"error":"not found"}')


def main() -> int:
    load_view()
    print("ledgerapi ready: release=%s objects=%d root_fd=%d" % (RELEASE, len(STATE["objects"]), STATE["fd"]), flush=True)
    server = ThreadingHTTPServer((BIND, PORT), Handler)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())