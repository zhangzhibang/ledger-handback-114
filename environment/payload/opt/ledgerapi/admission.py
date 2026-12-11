#!/usr/bin/env python3
"""Business admission.

Checks that the running API serves the release recorded in the acceptance file:
every published object, the catalog membership and the derived summary.  It only
reports that admission is pending; it never names the storage chain.
"""
from __future__ import annotations

import hashlib
import json
import sys
import urllib.error
import urllib.request

ACCEPTANCE = "/etc/ledgerapi/acceptance.json"
APP = "http://127.0.0.1:18080"


def get_json(path: str, timeout: float = 10.0):
    with urllib.request.urlopen(APP + path, timeout=timeout) as response:
        return response.status, json.loads(response.read(1 << 20).decode("utf-8"))


def main() -> int:
    with open(ACCEPTANCE, "r", encoding="utf-8") as handle:
        acceptance = json.load(handle)

    problems: list[str] = []
    try:
        status, ready = get_json("/readyz")
        if status != 200 or not ready.get("ready"):
            problems.append("ready endpoint is not ready")
        status, catalog = get_json("/v1/catalog")
        if status != 200:
            problems.append("catalog endpoint returned %s" % status)
        for object_id, digest in sorted(acceptance["objects"].items()):
            status, body = get_json("/v1/objects/%s" % object_id)
            if status != 200:
                problems.append("object %s returned %s" % (object_id, status))
            elif body.get("sha256") != digest:
                problems.append("object %s digest differs from acceptance" % object_id)
        status, summary = get_json("/v1/summary")
        expected = acceptance["summary"]
        if summary.get("count") != expected["count"] or int(summary.get("total_amount", -1)) != int(expected["total_amount"]):
            problems.append("summary does not match acceptance")
        for shard, members in sorted(acceptance["shards"].items()):
            served = catalog.get("catalog", {}).get("shards", {}).get(shard, [])
            if sorted(served) != sorted(members):
                problems.append("shard %s membership differs from acceptance" % shard)
    except (urllib.error.URLError, OSError, ValueError, KeyError) as exc:
        problems.append("%s: %s" % (type(exc).__name__, exc))

    if problems:
        print("admission pending:")
        for problem in problems:
            print("  - " + problem)
        return 1
    digest = hashlib.sha256(json.dumps(acceptance, sort_keys=True).encode()).hexdigest()[:16]
    print("admission passed: %d objects summary=%s acceptance=%s"
          % (len(acceptance["objects"]), acceptance["summary"], digest))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())