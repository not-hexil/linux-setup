"""The journal: one row per reply in which a model changed a project. Standard library only, so the hooks start fast.

Rows are saved at once. server.py turns them into graph facts later, when no other local model is busy.
"""

import json
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path

ROOT = Path.home() / "Projects"
DB = Path(__file__).resolve().parent.parent / "services" / "memory" / "journal.db"
SECRETS = [
    re.compile(r"(?i)\b((?:api[_-]?key|token|secret|passw(?:or)?d|pass|pwd|authorization|bearer)\b\s*(?:is|[:=])?\s*)[\"'`]?[^\s\"'`,;]{6,}"),
    re.compile(r"()\b(?:sk|ghp|gho|hf|xox[bap]|AKIA)[-_]?[A-Za-z0-9_-]{16,}"),
    re.compile(r"()-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S),
]


def connect() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript("""
        CREATE TABLE IF NOT EXISTS entries(
            id INTEGER PRIMARY KEY, ts TEXT NOT NULL, project TEXT NOT NULL, agent TEXT NOT NULL, model TEXT NOT NULL,
            session TEXT, files TEXT NOT NULL, commits TEXT NOT NULL, summary TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0, error TEXT);
        CREATE INDEX IF NOT EXISTS entries_state ON entries(state, id);
        CREATE TABLE IF NOT EXISTS snapshots(session TEXT PRIMARY KEY, at REAL NOT NULL, data TEXT NOT NULL);
    """)
    return c


def clean(text: str, limit: int = 3000) -> str:
    for p in SECRETS:
        text = p.sub(lambda m: m.group(1) + "[removed]", text)
    text = text.strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " …"


def slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "-", name)


def add(project: str, agent: str, model: str, summary: str, files=(), commits=(), session: str | None = None) -> int:
    with connect() as c:
        return c.execute(
            "INSERT INTO entries(ts,project,agent,model,session,files,commits,summary) VALUES(?,?,?,?,?,?,?,?)",
            (datetime.now().astimezone().isoformat(timespec="seconds"), slug(project), agent, model, session,
             json.dumps(list(files)[:200]), json.dumps([clean(x, 200) for x in list(commits)[:30]]), clean(summary))).lastrowid


def save_snapshot(session: str, data: dict) -> None:
    with connect() as c:
        c.execute("INSERT OR REPLACE INTO snapshots VALUES(?,?,?)", (session, time.time(), json.dumps(data)))
        c.execute("DELETE FROM snapshots WHERE at < ?", (time.time() - 14 * 86400,))


def load_snapshot(session: str) -> dict | None:
    with connect() as c:
        r = c.execute("SELECT data FROM snapshots WHERE session=?", (session,)).fetchone()
    return json.loads(r["data"]) if r else None


def recent(project: str | None, limit: int) -> list[dict]:
    with connect() as c:
        rows = c.execute("SELECT * FROM entries WHERE (?1 IS NULL OR project=?1) ORDER BY id DESC LIMIT ?2",
                         (slug(project) if project else None, limit)).fetchall()
    return [dict(r) | {"files": json.loads(r["files"]), "commits": json.loads(r["commits"])} for r in rows]
