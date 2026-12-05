"""Tamper-evident audit trail: every row is chained to the previous row's SHA-256."""

import hashlib
import json

from . import db

GENESIS = "0" * 64


def _digest(prev_hash, ts, actor, action, detail_json):
    payload = f"{prev_hash}|{ts}|{actor}|{action}|{detail_json}"
    return hashlib.sha256(payload.encode()).hexdigest()


def log(action: str, detail: dict | None = None, actor: str = "user"):
    detail_json = json.dumps(detail or {}, sort_keys=True, default=str)
    with db.ENGINE_LOCK:
        last = db.query_one("SELECT hash FROM audit ORDER BY id DESC LIMIT 1")
        prev = last["hash"] if last else GENESIS
        t = db.ts()
        h = _digest(prev, t, actor, action, detail_json)
        db.execute(
            "INSERT INTO audit(ts,actor,action,detail,prev_hash,hash) VALUES(?,?,?,?,?,?)",
            (t, actor, action, detail_json, prev, h),
        )


def recent(limit=300, action_filter: str | None = None):
    if action_filter:
        rows = db.query(
            "SELECT * FROM audit WHERE action LIKE ? ORDER BY id DESC LIMIT ?",
            (f"%{action_filter}%", limit),
        )
    else:
        rows = db.query("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        r["detail"] = json.loads(r["detail"])
    return rows


def verify():
    prev = GENESIS
    count = 0
    for r in db.query("SELECT * FROM audit ORDER BY id"):
        if r["prev_hash"] != prev or _digest(prev, r["ts"], r["actor"], r["action"], r["detail"]) != r["hash"]:
            return {"ok": False, "brokenAt": r["id"], "checked": count}
        prev = r["hash"]
        count += 1
    return {"ok": True, "checked": count}
