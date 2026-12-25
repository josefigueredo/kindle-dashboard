"""Stores what Claude Code sends to the status line: model, context and plan limits.

It runs in the background next to the real status line. It never prints or fails.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # "python -I" leaves it out
import store

STALE = 600           # seconds after which a lower percentage is believed
SAME_WINDOW = 3600    # reset times closer than this belong to the same window


def number(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def save_limit(con, account, kind, window, now):
    """Store a limit, ignoring old figures that an idle terminal keeps repeating."""
    pct, reset = number(window.get("used_percentage")), number(window.get("resets_at"))
    if pct is None or reset is None:
        return
    old = con.execute("SELECT * FROM windows WHERE account=? AND kind=?", (account, kind)).fetchone()
    if old:
        if reset < old["reset"] - SAME_WINDOW:
            return
        same = abs(reset - old["reset"]) <= SAME_WINDOW
        if same and pct < old["pct"] and now - old["at"] <= STALE:
            return
    con.execute("INSERT OR REPLACE INTO windows VALUES(?,?,?,?,?)", (account, kind, pct, reset, now))


def main():
    data = json.load(sys.stdin)
    sid, now = data.get("session_id"), time.time()
    if not sid or not os.path.exists(store.DB):
        return
    model = str((data.get("model") or {}).get("display_name") or "")[:40]
    context = number((data.get("context_window") or {}).get("used_percentage"))
    # An account is its configuration folder: ~/.claude, ~/.claude-work...
    account = str(data.get("transcript_path") or "").split("/projects/")[0]
    con = store.connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("INSERT OR REPLACE INTO stats VALUES(?,?,?,?)", (sid, model, context, now))
        if account:
            for kind in ("five_hour", "seven_day"):
                save_limit(con, account, kind, (data.get("rate_limits") or {}).get(kind) or {}, now)
        con.execute("COMMIT")
    finally:
        con.close()


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except Exception:  # by design: see the module docstring
        pass
    sys.exit(0)
