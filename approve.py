"""Synchronous PermissionRequest hook: offers the request on the Kindle and waits.

The dialog stays available in the terminal the whole time, and an answer given
there wins. When no Kindle is watching, or when anything goes wrong, the hook
ends without an opinion and the normal dialog is all there is.

Runs without a terminal ("claude -p") are left alone: Claude Code denies there
whatever is not allowed beforehand, and waiting would only hold up the script.
"""
import json
import os
import secrets
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # "python -I" leaves it out
import hook
import store

WAIT = 590          # seconds; the hook's own timeout in settings.json is 600
KINDLE_FRESH = 75   # the Kindle polls at least every ~50 seconds
HEARTBEAT = 2       # seconds between signs of life, so orphan requests disappear


def kindle_watching(con):
    row = con.execute("SELECT last FROM kindle").fetchone()
    return bool(row) and time.time() - row["last"] <= KINDLE_FRESH


def wait_for_answer(con, event):
    """Publish the request and block until it is answered here, there, or never."""
    rid, start, parent = secrets.token_hex(6), time.time(), os.getppid()
    con.execute("INSERT INTO requests VALUES(?,?,?,?,?,?,?,?,?,NULL)", (
        rid, event.get("session_id") or "", event.get("agent_id") or "", event["tool_name"],
        json.dumps(event.get("tool_input") or {}, ensure_ascii=False), hook.digest(event),
        os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or "", start, start))
    beat = start
    try:
        while time.time() - start < WAIT and os.getppid() == parent:
            row = con.execute("SELECT decision FROM requests WHERE id=?", (rid,)).fetchone()
            if not row:  # answered in the terminal
                return None
            if row["decision"]:
                return row["decision"]
            if time.time() - beat > HEARTBEAT:
                beat = time.time()
                con.execute("UPDATE requests SET beat=? WHERE id=?", (beat, rid))
            time.sleep(0.25)
        return None
    finally:
        con.execute("DELETE FROM requests WHERE id=?", (rid,))


def to_decision(event, answer):
    """Translate the stored answer into the hook's output, or None for no opinion."""
    if event["tool_name"] == "AskUserQuestion":  # answered with the chosen options
        if not answer.startswith("{"):
            return None
        return {"behavior": "allow", "updatedInput": {**event["tool_input"], "answers": json.loads(answer)}}
    plan = event["tool_name"] == "ExitPlanMode"
    if answer == "allow":  # a plan is only approved when its input is given back
        return {"behavior": "allow", **({"updatedInput": event["tool_input"]} if plan else {})}
    if answer == "deny" and plan:
        return {"behavior": "deny", "message": "The user rejected this plan from the Kindle. Ask what to change."}
    if answer == "deny":
        return {"behavior": "deny", "message": "The user rejected this action from the Kindle."}
    return None


def main():
    event = json.load(sys.stdin)
    tool = event.get("tool_name") or ""
    if event.get("hook_event_name") != "PermissionRequest" or not tool \
            or not hook.has_terminal() or not os.path.exists(store.DB):
        return
    con = store.connect()
    if not kindle_watching(con):
        return
    answer = wait_for_answer(con, event)
    decision = to_decision(event, answer) if answer else None
    if not decision:
        return
    now = time.time()
    con.execute("UPDATE sessions SET state='working', detail='', wait_key='', since=?, last=? "
                "WHERE id=? AND state='waiting' AND wait_key=?",
                (now, now, event.get("session_id"), f"{event.get('agent_id') or ''}|{tool}"))
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}))


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except Exception:  # no output means no opinion: the normal dialog remains
        pass
    sys.exit(0)
