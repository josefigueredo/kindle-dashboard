"""Isolated environment for the tests: its own database, secrets and fake terminal.

Import it before any module of the project.
"""
import json
import os
import stat
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="kdash-test-")
PERSONAL, WORK = os.path.join(TMP, "personal"), os.path.join(TMP, "work")
REX_LOG, REX_BOX, REX_PID = (os.path.join(TMP, name) for name in ("rex.log", "rex.box", "rex.pid"))
PANE = "block:00000000-0000-0000-0000-000000000000"

FAKE_REX = f"""#!/bin/sh
# Stands in for Rex: keeps what is typed and draws an input box around it.
rule=────────────────────
case "$1" in
  block) printf '{{"foreground": {{"pid": %s}}}}' "$(cat '{REX_PID}')" ;;
  capture) if [ -e '{REX_BOX}.dialog' ]; then printf '%s\\n 1. Yes\\n' $rule
           else printf '%s\\n❯ %s\\n%s\\n' $rule "$(cat '{REX_BOX}' 2>/dev/null)" $rule; fi ;;
  send) echo "send $6" >> '{REX_LOG}'; printf '%s' "$6" > '{REX_BOX}' ;;
  send-key) echo "key $6" >> '{REX_LOG}'; rm -f '{REX_BOX}' ;;
esac
"""

for folder in (PERSONAL, WORK):
    os.makedirs(os.path.join(folder, "sessions"))
rex = os.path.join(TMP, "rex")
with open(rex, "w", encoding="utf-8") as f:
    f.write(FAKE_REX)
os.chmod(rex, stat.S_IRWXU)
with open(REX_PID, "w", encoding="utf-8") as f:
    f.write(str(os.getpid()))

SETTINGS = {"token": "t" * 48, "key": "k" * 64, "lang": "en",
            "accounts": [{"dir": PERSONAL, "name": "personal"}, {"dir": WORK, "name": "work"}]}
os.environ.update(KDASH_DB=os.path.join(TMP, "data", "state.db"), KDASH_REX=rex)
os.environ.pop("CLAUDE_PROJECT_DIR", None)
os.environ.pop("CLAUDE_CODE_ENTRYPOINT", None)
sys.path.insert(0, ROOT)


def event(name, sid="s1", account=PERSONAL, **data):
    return {"hook_event_name": name, "session_id": sid, "cwd": f"/code/{sid}",
            "transcript_path": f"{account}/projects/p/{sid}.jsonl", **data}


def fire(name, *args, **data):
    """Handle a hook event as if this process were Claude Code."""
    import hook
    hook.handle(event(name, *args, **data), pid=os.getpid())


def start_approve(tool, tool_input, sid="s1", **data):
    """Run approve.py like Claude Code does, next to the state hook."""
    fire("PermissionRequest", sid, tool_name=tool, tool_input=tool_input, **data)
    process = subprocess.Popen([sys.executable, "-I", "-S", os.path.join(ROOT, "approve.py")], text=True,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=os.environ)
    process.stdin.write(json.dumps(event("PermissionRequest", sid, tool_name=tool, tool_input=tool_input, **data)))
    process.stdin.close()
    return process


def decision(process):
    out = process.stdout.read()
    process.stdout.close()
    process.wait(10)
    return json.loads(out)["hookSpecificOutput"]["decision"] if out else None


def until(condition, seconds=8):
    end = time.time() + seconds
    while time.time() < end:
        value = condition()
        if value:
            return value
        time.sleep(0.05)
    return None
