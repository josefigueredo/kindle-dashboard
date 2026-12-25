"""SQLite storage shared by the hooks (writers) and the server (reader).

Everything in here is short-lived state about open terminals, so a schema change
simply starts over instead of migrating. Only the standard library is used: the
hooks run on every tool call and have to start fast.
"""
import os
import sqlite3
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("KDASH_DB") or os.path.join(HERE, "data", "state.db")

TALK_TTL = 7 * 86400     # seconds that the texts of a vanished session may survive
REQUEST_FRESH = 10       # seconds without a heartbeat before a request is considered dead

SCHEMA_VERSION = 2
SCHEMA = (
    # One row per Claude Code session that has fired at least one hook.
    """CREATE TABLE sessions(
         id TEXT PRIMARY KEY, cwd TEXT, transcript TEXT, state TEXT, detail TEXT,
         since REAL, last REAL, pid INTEGER, wait_key TEXT)""",
    # Permission requests and questions waiting for an answer from the Kindle.
    """CREATE TABLE requests(
         id TEXT PRIMARY KEY, sid TEXT, agent TEXT, tool TEXT, input TEXT, digest TEXT,
         cwd TEXT, created REAL, beat REAL, decision TEXT)""",
    # Last time a Kindle with a working touch screen polled the server.
    "CREATE TABLE kindle(one INTEGER PRIMARY KEY CHECK(one=1), last REAL)",
    # Model and context usage, as reported to the status line.
    "CREATE TABLE stats(sid TEXT PRIMARY KEY, model TEXT, ctx REAL, at REAL)",
    # Plan limits per account ('five_hour', 'seven_day').
    """CREATE TABLE windows(
         account TEXT, kind TEXT, pct REAL, reset REAL, at REAL, PRIMARY KEY(account, kind))""",
    # Subagents that are running right now.
    "CREATE TABLE agents(id TEXT PRIMARY KEY, sid TEXT, type TEXT, started REAL)",
    # Last prompt and last message of each session.
    "CREATE TABLE talk(sid TEXT PRIMARY KEY, prompt TEXT, says TEXT, at REAL)",
    # Last tool that each session finished using, as "tool:subject".
    "CREATE TABLE steps(sid TEXT PRIMARY KEY, step TEXT, at REAL)",
)


def connect():
    """Open the database, creating it (or replacing an old schema) when needed."""
    os.makedirs(os.path.dirname(DB), mode=0o700, exist_ok=True)
    con = sqlite3.connect(DB, timeout=3, isolation_level=None)
    con.row_factory = sqlite3.Row
    if _version(con) != SCHEMA_VERSION:
        _create(con)
    return con


def _version(con):
    return con.execute("PRAGMA user_version").fetchone()[0]


def _create(con):
    os.chmod(DB, 0o600)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("BEGIN IMMEDIATE")
    if _version(con) != SCHEMA_VERSION:  # another process may have been faster
        for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            con.execute(f'DROP TABLE "{name}"')
        for statement in SCHEMA:
            con.execute(statement)
        con.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    con.execute("COMMIT")


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except (PermissionError, TypeError, OverflowError):
        return True


def purge(con):
    """Forget sessions whose process is gone, including the texts they left behind."""
    for row in con.execute("SELECT id, pid FROM sessions").fetchall():
        if not alive(row["pid"]):
            forget(con, row["id"])
    con.execute("DELETE FROM talk WHERE at<?", (time.time() - TALK_TTL,))


def forget(con, sid):
    con.execute("DELETE FROM sessions WHERE id=?", (sid,))
    for table in ("requests", "agents", "talk", "stats", "steps"):
        con.execute(f"DELETE FROM {table} WHERE sid=?", (sid,))
