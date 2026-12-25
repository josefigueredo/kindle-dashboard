"""Types commands into a Claude Code terminal that runs inside Rex.

Nothing is typed unless the pane really belongs to that session and its input box
is empty: never on top of a draft, and never into an open dialog.
"""
import json
import os
import re
import shutil
import subprocess
import time

REX = os.environ.get("KDASH_REX") or shutil.which("rex") or os.path.expanduser(
    "~/Library/Application Support/com.superlogical.rex/RexServer/Versions/Current/Rex Server.app/Contents/MacOS/rex")
ESCAPES = re.compile(r"\x1b\[([0-9;:?]*)([a-zA-Z])|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
EXTENDED_COLOR = re.compile(r"[34]8;(?:5;\d+|2;\d+;\d+;\d+)")
RULE = "─" * 10       # the input box sits between two horizontal rules
MAX_FOOTER = 25       # lines that may follow the box

_panes = {}           # pid -> pane id, "" when the process is not in Rex


class Refused(Exception):
    """Nothing was sent. The arguments are the reason, in English and Spanish."""


DIALOG = ("Not sent: a dialog is open in the terminal", "No se envió: hay un diálogo abierto en la terminal")
DRAFT = ("Not sent: there is unsent text in the terminal", "No se envió: hay texto a medio escribir en la terminal")


def _rex(*args):
    try:
        done = subprocess.run([REX, *args], capture_output=True, timeout=8)
    except (OSError, subprocess.SubprocessError):
        raise Refused("Could not reach Rex", "No pude hablar con Rex") from None
    if done.returncode:
        raise Refused("Rex refused the request", "Rex rechazó el envío")
    return done.stdout.decode("utf8", "replace")


def _at(pane):
    return "-s", pane, "-b", pane  # a pane id also identifies its session


def pane_of(pid):
    """Rex pane where the process was started, or ''."""
    if pid not in _panes:
        env = subprocess.run(["/bin/ps", "eww", "-o", "command=", "-p", str(int(pid))],
                             capture_output=True, text=True, errors="replace").stdout
        _panes[pid] = next(iter(re.findall(r" REX_BLOCK=(block:[0-9a-f-]+)", env)[-1:]), "")
    return _panes[pid]


def _split(line):
    """(solid, dimmed) text of a line. Claude's suggestions are the dimmed part."""
    out, dim, position = ["", ""], False, 0
    for m in ESCAPES.finditer(line):
        out[dim] += line[position:m.start()]
        position = m.end()
        if m[2] == "m":
            for code in EXTENDED_COLOR.sub("", m[1]).split(";"):
                if code == "2":
                    dim = True
                elif code in ("", "0", "22"):
                    dim = False
    out[dim] += line[position:]
    return out


def read_box(screen):
    """(typed text, suggestion) of the input box, or None when the box is not on screen."""
    lines = [line.rstrip("\r") for line in screen.rstrip().split("\n")]
    plain = [ESCAPES.sub("", line) for line in lines]
    rules = [i for i, line in enumerate(plain) if line.strip().startswith(RULE)]
    if len(rules) < 2 or len(lines) - rules[-1] > MAX_FOOTER:
        return None
    top, bottom = rules[-2:]
    if bottom - top < 2 or not plain[top + 1].startswith("❯"):
        return None
    typed, dimmed = zip(*(_split(line) for line in lines[top + 1:bottom]))
    return " ".join(" ".join(typed).replace("❯", "", 1).split()), " ".join(" ".join(dimmed).replace("❯", "", 1).split())


def _look(pane):
    """Typed text, or None when the input box is not on screen."""
    box = read_box(_rex("capture", *_at(pane), "--trim", "--format", "vt"))
    return box[0] if box else None


def suggestion(pid):
    """The next prompt that Claude suggests in an empty input box, or ''."""
    try:
        box = read_box(_rex("capture", *_at(_find(pid)), "--trim", "--format", "vt"))
    except Refused:
        return ""
    if not box or box[0] or not box[1] or box[1].startswith('Try "'):  # the generic example of a new session
        return ""
    # "!" would run a shell command right away, and "/" a Claude Code command.
    return box[1] if box[1][0].isalnum() or box[1][0] in "¿¡" else ""


def _find(pid):
    """The pane of a process, only if that process is the one in front."""
    pane = pane_of(pid)
    if not pane:
        raise Refused("That terminal is not running in Rex", "Esa terminal no corre en Rex")
    try:
        front = json.loads(_rex("block", "call", *_at(pane), "process")).get("foreground") or {}
    except ValueError:
        front = {}
    if front.get("pid") != pid:
        raise Refused("Could not confirm which pane it is", "No pude confirmar qué panel es")
    return pane


def _same(a, b):
    """Compare ignoring spaces, because the box wraps long lines."""
    return a is not None and "".join(a.split()) == "".join(b.split())


def send(pid, text):
    """Type `text` into the empty input box, check that it arrived whole, and submit it."""
    pane = _find(pid)
    draft = _look(pane)
    if draft is None:
        raise Refused(*DIALOG)
    if draft:
        raise Refused(*DRAFT)
    _rex("send", *_at(pane), text)
    for _ in range(12):
        time.sleep(0.2)
        if _same(_look(pane), text):
            _rex("send-key", *_at(pane), "enter")
            return pane
    raise Refused("Typed but not sent: check it in the terminal", "Quedó escrito sin enviar: revisalo en la terminal")


def interrupt(pid):
    """Press Escape, unless a dialog is open (there it would mean "no")."""
    pane = _find(pid)
    if _look(pane) is None:
        raise Refused(*DIALOG)
    _rex("send-key", *_at(pane), "escape")


def refresh_usage(pid, is_fresh):
    """Open /usage (it costs no tokens), wait for Claude Code to store it, and close it."""
    pane, opened = send(pid, "/usage"), False
    for _ in range(40):
        time.sleep(0.25)
        opened = opened or _look(pane) is None
        if opened and is_fresh():
            break
    if opened and _look(pane) is None:
        _rex("send-key", *_at(pane), "escape")
    if not is_fresh():
        raise Refused("Claude Code reported no limits", "Claude Code no informó límites")
