"""Asynchronous Claude Code hook: records what every session is doing.

It never prints (hook output may enter the model's context) and never fails:
whatever happens it exits with 0, so it cannot get in Claude's way.
"""
import hashlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # "python -I" leaves it out
import store

MAX_PROMPT = 1500   # characters kept of the last prompt
MAX_SAYS = 20000    # and of Claude's last message, which can be read in pages
BACKGROUND_AGENTS = ("subagent", "teammate", "workflow")
INTERNAL_PROMPTS = ("<task-notification", "[SYSTEM NOTIFICATION")  # not typed by the user


def digest(event):
    """Fingerprint of a tool input, to match a request with the call that resolved it."""
    return hashlib.sha256(json.dumps(event.get("tool_input") or {}, sort_keys=True).encode()).hexdigest()


def clear_requests(con, name, event, sid):
    """Drop requests that were already answered in the terminal."""
    agent = event.get("agent_id") or ""
    if name in ("PostToolUse", "PostToolUseFailure"):
        same = "sid=? AND agent=? AND tool=?"
        args = (sid, agent, event.get("tool_name") or "")
        if not con.execute(f"DELETE FROM requests WHERE {same} AND digest=?", (*args, digest(event))).rowcount:
            # The input can change on its way (e.g. a question gains its answers).
            if con.execute(f"SELECT count(*) FROM requests WHERE {same}", args).fetchone()[0] == 1:
                con.execute(f"DELETE FROM requests WHERE {same}", args)
    elif not agent and name in ("UserPromptSubmit", "Stop", "StopFailure"):
        con.execute("DELETE FROM requests WHERE sid=?", (sid,))


def track_agents(con, name, event, sid, now):
    """Keep the list of running subagents."""
    agent = event.get("agent_id") or ""
    if name == "SubagentStart" and agent and event.get("agent_type"):
        con.execute("INSERT OR REPLACE INTO agents VALUES(?,?,?,?)", (agent, sid, str(event["agent_type"])[:60], now))
    elif name == "SubagentStop":
        con.execute("DELETE FROM agents WHERE id=?", (agent,))
    elif name == "Stop" and not agent and isinstance(event.get("background_tasks"), list):
        # With nothing left in the background, the ones still listed were cut short.
        if not any(t.get("type") in BACKGROUND_AGENTS for t in event["background_tasks"]):
            con.execute("DELETE FROM agents WHERE sid=?", (sid,))


def last_words(name, event):
    """What Claude is asking or has just said, or None when this event adds nothing."""
    tool, args = event.get("tool_name") or "", event.get("tool_input") or {}
    if tool == "AskUserQuestion" and name in ("PreToolUse", "PermissionRequest"):
        questions = args.get("questions")
        if not isinstance(questions, list):
            return ""
        return "\n".join(str(q.get("question", "")) for q in questions if isinstance(q, dict))
    if tool == "ExitPlanMode" and name in ("PreToolUse", "PermissionRequest"):
        return "@plan"  # translated when it is drawn
    if name == "PermissionRequest":
        subject = next((args[k] for k in ("command", "file_path", "url") if args.get(k)), "")
        return f"{tool}: {subject}" if subject else tool
    if name in ("Stop", "StopFailure") and not event.get("agent_id"):
        return str(event.get("last_assistant_message") or "")
    return None


def track_talk(con, name, event, sid, now):
    """Keep the last prompt and Claude's last words, on this machine only."""
    if name == "UserPromptSubmit":
        text = str(event.get("prompt") or "").strip()
        if text and not text.startswith(INTERNAL_PROMPTS):
            con.execute("INSERT OR REPLACE INTO talk VALUES(?,?,'',?)", (sid, text[:MAX_PROMPT], now))
        return
    says = last_words(name, event)
    if says is not None:
        con.execute("INSERT OR IGNORE INTO talk VALUES(?,'','',?)", (sid, now))
        con.execute("UPDATE talk SET says=?, at=? WHERE sid=?", (says.strip()[:MAX_SAYS], now, sid))


def track_step(con, name, event, sid, now):
    """Keep the last thing Claude did. Of a command only its description or program is stored."""
    if event.get("agent_id"):
        return
    if name == "UserPromptSubmit":
        con.execute("DELETE FROM steps WHERE sid=?", (sid,))
    elif name in ("PostToolUse", "PostToolUseFailure") and event.get("tool_name"):
        args = event.get("tool_input") or {}
        path = args.get("file_path") or args.get("notebook_path") or ""
        subject = os.path.basename(str(path)) or args.get("description") or (str(args.get("command") or "").split() or [""])[0]
        con.execute("INSERT OR REPLACE INTO steps VALUES(?,?,?)", (sid, f"{event['tool_name']}:{str(subject)[:120]}", now))


def next_state(name, event, row, now):
    """Return (state, detail, wait_key), or None when the event changes nothing.

    `detail` is a code, optionally followed by ":argument"; see i18n.DETAILS.
    `wait_key` names the tool call that the session is blocked on.
    """
    state = row["state"] if row else None
    agent, tool = event.get("agent_id") or "", event.get("tool_name") or ""
    key = f"{agent}|{tool}"
    asking = {"AskUserQuestion": "question", "ExitPlanMode": "plan"}

    if name == "PermissionRequest":
        return "waiting", asking.get(tool, f"permission:{tool or '?'}"), key
    if name in ("PostToolUse", "PostToolUseFailure") and state == "waiting":
        if row["wait_key"] == key or (row["wait_key"] == "" and not agent):
            return "working", "", ""
        return None
    if agent:  # nothing else that a subagent does changes its session
        return None
    if name == "SessionStart":
        return None if row and event.get("source") == "compact" else ("idle", "", "")
    if name == "UserPromptSubmit":
        return "working", "", ""
    if name == "PreToolUse":  # registered for AskUserQuestion and ExitPlanMode only
        return "waiting", asking.get(tool, "question"), key
    if name in ("PostToolUse", "PostToolUseFailure"):
        # A turn that started by itself, e.g. because a background task ended.
        if state != "working" and (not row or now - row["since"] > 3):
            return "working", "", ""
        return None
    if name == "Notification":
        kind = event.get("notification_type")
        if kind in ("permission_prompt", "elicitation_dialog", "elicitation_url_dialog"):
            detail = "permission" if kind == "permission_prompt" else "question"
            return None if state == "waiting" else ("waiting", detail, "")
        return ("done", "", "") if kind == "idle_prompt" and state != "waiting" else None
    if name == "Stop":
        return "done", "", ""
    if name == "StopFailure":
        return "error", f"error:{event.get('error') or 'unknown'}", ""
    return None


def has_terminal():
    """False in runs like "claude -p", launched by scripts: they have no dialog to answer."""
    return not os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk")


def handle(event, now=None, pid=None):
    now = now or time.time()
    sid, name = event.get("session_id"), event.get("hook_event_name")
    if not sid or not name:
        return
    if name == "PermissionRequest" and not has_terminal():  # nobody is being asked
        return
    con = store.connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        if name == "SessionEnd":
            store.forget(con, sid)
        else:
            clear_requests(con, name, event, sid)
            track_agents(con, name, event, sid, now)
            track_talk(con, name, event, sid, now)
            track_step(con, name, event, sid, now)
            row = con.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
            new = next_state(name, event, row, now)
            if new:
                state, detail, wait_key = new
                same = row and (row["state"], row["detail"]) == (state, detail)
                since = row["since"] if same and name != "UserPromptSubmit" else now
                cwd = os.environ.get("CLAUDE_PROJECT_DIR") or (row["cwd"] if row else None) or event.get("cwd") or ""
                con.execute("INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?,?,?,?,?)",
                            (sid, cwd, event.get("transcript_path") or "", state, detail, since, now,
                             pid or os.getppid(), wait_key))
        con.execute("COMMIT")
    finally:
        con.close()


if __name__ == "__main__":
    os.umask(0o077)
    try:
        handle(json.load(sys.stdin))
    except Exception:  # by design: see the module docstring
        pass
    sys.exit(0)
