"""Store immutable snapshots. Only the manifest contains references."""

import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

FENCE = re.compile(r"(```[^\n]*\n.*?```|~~~[^\n]*\n.*?~~~)", re.DOTALL)


def encode(value):
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


class Vault:
    def __init__(self, path):
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.close(os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600))
        with self.connect() as db:
            db.executescript("""
   PRAGMA journal_mode=WAL;
   CREATE TABLE IF NOT EXISTS blobs(hash TEXT PRIMARY KEY, data BLOB NOT NULL);
   CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, session TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP, manifest BLOB, reply BLOB);
   CREATE INDEX IF NOT EXISTS sessions ON history(session,id);
   CREATE TABLE IF NOT EXISTS metrics(id INTEGER PRIMARY KEY, unit TEXT, original INTEGER, compact INTEGER, usd REAL);
   """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        try:
            with db:
                yield db
        finally:
            db.close()

    def save(self, session, payload):
        blobs = {}

        def pack(v):
            if isinstance(v, dict):
                return {k: pack(x) for k, x in v.items()}
            if isinstance(v, list):
                return [pack(x) for x in v]
            if not isinstance(v, str):
                return v
            refs = []
            for chunk in FENCE.split(v) if "```" in v or "~~~" in v else [v]:
                data = chunk.encode()
                digest = hashlib.sha256(data).hexdigest()
                blobs[digest] = data
                refs.append(digest)
            return "".join(refs)

        manifest = encode(pack(payload))
        with self.connect() as db:
            db.executemany("INSERT OR IGNORE INTO blobs VALUES (?,?)", blobs.items())
            return db.execute(
                "INSERT INTO history(session,manifest) VALUES (?,?)",
                (session, manifest),
            ).lastrowid

    def load(self, session):
        with self.connect() as db:
            cache = {}

            def unpack(v):
                if isinstance(v, list):
                    return [unpack(x) for x in v]
                if isinstance(v, dict):
                    return {k: unpack(x) for k, x in v.items()}
                if not isinstance(v, str):
                    return v
                chunks = []
                for i in range(0, len(v), 64):
                    h = v[i : i + 64]
                    if h not in cache:
                        cache[h] = (
                            db.execute("SELECT data FROM blobs WHERE hash=?", (h,))
                            .fetchone()[0]
                            .decode()
                        )
                    chunks.append(cache[h])
                return "".join(chunks)

            return [
                (unpack(json.loads(m)), reply)
                for m, reply in db.execute(
                    "SELECT manifest,reply FROM history WHERE session=? ORDER BY id",
                    (session,),
                )
            ]

    def finish(self, row, reply, unit, before, after, rate):
        with self.connect() as db:
            db.execute("UPDATE history SET reply=? WHERE id=?", (reply, row))
            db.execute(
                "INSERT INTO metrics VALUES(?,?,?,?,?)",
                (
                    row,
                    unit,
                    before,
                    after,
                    (before - after) * rate / 1e6 if unit != "bytes" else None,
                ),
            )

    def stats(self):
        with self.connect() as db:
            return [
                {
                    "unit": u,
                    "requests": n,
                    "before": b,
                    "after": a,
                    "saved_percent": round(100 * (b - a) / b, 4) if b else 0,
                    "estimated_usd_saved": cost,
                }
                for u, n, b, a, cost in db.execute(
                    "SELECT unit,count(*),sum(original),sum(compact),sum(usd) FROM metrics GROUP BY unit"
                )
            ]
