"""Adds the dashboard hooks to Claude Code's settings.json, or removes them.

Only its own entries are touched, and a backup is left in backup/ before writing.
"""
import argparse
import copy
import json
import os
import re
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK, APPROVE, STATUS = (os.path.join(HERE, name) for name in ("hook.py", "approve.py", "status.py"))
PYTHON = shutil.which("python3") or "/usr/bin/python3"
FLAGS = ["-I", "-S"]  # isolated and without site-packages: starts faster

# Event -> matcher. PreToolUse is limited to the tools that ask something.
EVENTS = {"SessionStart": None, "UserPromptSubmit": None, "PreToolUse": "AskUserQuestion|ExitPlanMode",
          "PostToolUse": "*", "PostToolUseFailure": "*", "PermissionRequest": "*", "Notification": None,
          "Stop": None, "StopFailure": None, "SubagentStart": None, "SubagentStop": None, "SessionEnd": None}

# The status line keeps working as it is; a copy of its input goes to status.py.
READ = "input=$(cat);"
COPY = f" printf '%s' \"$input\" | {PYTHON} -I -S '{STATUS}' >/dev/null 2>&1 &"
FEED = " printf '%s' \"$input\" | "
OLD_COPY = re.compile(r""" printf '%s' "\$input" \| \S+ -I -S '""" + re.escape(STATUS) + r"""' >/dev/null 2>&1 &""")


def hook_entry(event, matcher):
    hook = {"type": "command", "command": PYTHON, "args": [*FLAGS, HOOK], "timeout": 5}
    if event != "SessionEnd":  # that one has to finish before Claude Code exits
        hook["async"] = True
    return {**({"matcher": matcher} if matcher else {}), "hooks": [hook]}


def approve_entry():
    return {"matcher": "*", "hooks": [
        {"type": "command", "command": PYTHON, "args": [*FLAGS, APPROVE], "timeout": 600}]}


def is_ours(group):
    return any({HOOK, APPROVE} & set(hook.get("args") or []) for hook in group.get("hooks", []))


def without_ours(settings):
    settings = copy.deepcopy(settings)
    hooks = settings.get("hooks", {})
    for event in list(hooks):
        kept = [group for group in hooks[event] if not is_ours(group)]
        if kept or not hooks[event]:
            hooks[event] = kept
        else:
            del hooks[event]
    if not hooks and "hooks" in settings:
        del settings["hooks"]
    line = settings.get("statusLine") or {}
    command = line.get("command", "")
    clean = OLD_COPY.sub("", command)
    if clean != command:
        # A command that had to be wrapped goes back to its original form.
        line["command"] = clean[len(READ + FEED):] if clean.startswith(READ + FEED) else clean
    return settings


def with_ours(settings, buttons):
    settings = without_ours(settings)
    hooks = settings.setdefault("hooks", {})
    for event, matcher in EVENTS.items():
        hooks.setdefault(event, []).append(hook_entry(event, matcher))
    if buttons:
        hooks["PermissionRequest"].append(approve_entry())
    line = settings.get("statusLine") or {}
    command = line.get("command", "")
    if command.startswith(READ):
        line["command"] = READ + COPY + command[len(READ):]
    elif command and not set(command) & set(";&|\n"):
        line["command"] = READ + COPY + FEED + command
    else:
        print("note: no status line that can be extended, so model, context and live limits will not be shown")
    return settings


def write(path, settings, raw):
    """Back up and replace the file in one step, following symbolic links."""
    backup = os.path.join(HERE, "backup")
    os.makedirs(backup, mode=0o700, exist_ok=True)
    account = os.path.basename(os.path.dirname(path)).lstrip(".")
    saved = os.path.join(backup, f"{account}-settings-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.json")
    with os.fdopen(os.open(saved, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        f.write(raw)
    real = os.path.realpath(path)
    handle, temporary = tempfile.mkstemp(dir=os.path.dirname(real))
    with os.fdopen(handle, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)
        f.write("\n" if raw.endswith("\n") else "")
    if os.path.exists(real):
        shutil.copymode(real, temporary)
    os.replace(temporary, real)
    print("done; backup in", saved)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config-dir", default="~/.claude", help="Claude Code folder (default: %(default)s)")
    parser.add_argument("--remove", action="store_true", help="remove the hooks")
    parser.add_argument("--no-buttons", action="store_true", help="show the state only: never offer requests on the Kindle")
    options = parser.parse_args()

    folder = os.path.abspath(os.path.expanduser(options.config_dir))
    if not os.path.isdir(folder):
        sys.exit(f"{folder} does not exist")
    path = os.path.join(folder, "settings.json")
    raw = "{}\n"
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            raw = f.read()
    old = json.loads(raw)
    new = without_ours(old) if options.remove else with_ours(old, not options.no_buttons)
    if without_ours(new) != without_ours(old):
        sys.exit("this would change settings that are not ours: nothing was written")
    write(path, new, raw)


if __name__ == "__main__":
    main()
