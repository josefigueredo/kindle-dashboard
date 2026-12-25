"""Decides what the Kindle shows and what each tap does.

A single thread runs Board.loop(): it reads the state, draws when something changed and
publishes the encrypted image. The HTTP threads only wait for a new image or hand in a tap.
"""
import collections
import hashlib
import hmac
import json
import os
import subprocess
import threading
import time
from contextlib import closing
from datetime import datetime

import i18n
import screens
import sessions
import store
import term
from i18n import tx

DATA = os.path.dirname(store.DB)
ACCOUNT_FILE = os.path.join(DATA, "account")   # last account shown
SORT_FILE = os.path.join(DATA, "sort")         # last order chosen for the list
DEVICE_FILE = os.path.join(DATA, "device")     # language that the Kindle reported
LANGUAGE_FILE = os.path.join(DATA, "lang")     # last language detected

TICK = 0.5            # seconds between looks at the state
USAGE_EVERY = 300     # token counts alone do not refresh the screen more often than this
AGENTS_EVERY = 4      # subagents start in bursts: group them into one refresh
DETAIL_FOR = 300      # a terminal's screen goes back to the list by itself
SUGGESTION_EVERY = 10  # seconds between looks at the input box of the open terminal
NOTE_FOR = 60         # how long the result of a command stays on screen
PURGE_EVERY = 3600
STEP_EVERY = 15       # the last step alone does not refresh the screen more often than this
ALERT_AFTER = 180     # a request left alone this long turns into a big sign
UNLOCKED_FOR = 600    # after the PIN, until this long without answering or sending
PIN_TRIES = 5
PIN_PAUSE = 300       # after that many wrong ones
PIN_SHOWN = 60        # an abandoned keypad goes away
REMEMBERED = 20       # images whose taps are still understood
MAX_QUESTIONS = MAX_OPTIONS = 6

PROTECTED = ("allow", "deny", "send", "say", "cmd", "yes", "limits")  # what the PIN guards

LEAVE = 205           # tells the Kindle to close the dashboard
GONE = 409            # the image that was tapped is not valid any more

# What is typed for each command. "stop" is a key, not a text.
TYPED = {"compact": "/compact", "rename": "/rename", "clear": "/clear", "exit": "/exit"}

Frame = collections.namedtuple("Frame", "box version view")     # box: encrypted PNG
Pin = collections.namedtuple("Pin", "typed wrong at")
Form = collections.namedtuple("Form", "request step picks changes")


def read_text(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def write_text(path, text):
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError as e:
        print("could not save:", e, flush=True)


def encrypt(data, key):
    """AES-256-CBC in openssl's "Salted__" format, which the Kindle can decrypt.

    The key travels through a pipe because arguments are visible to other processes.
    Integrity comes from the taps, which are signed over the hash of the image seen.
    """
    reader, writer = os.pipe()
    try:
        os.write(writer, (key + "\n").encode())
        os.close(writer)
        return subprocess.run(
            ["/usr/bin/openssl", "enc", "-aes-256-cbc", "-md", "sha256", "-salt", "-pass", f"fd:{reader}"],
            input=data, stdout=subprocess.PIPE, pass_fds=(reader,), check=True).stdout
    finally:
        os.close(reader)


def questions_of(request):
    """The questions in an AskUserQuestion request, or [] if they look unfamiliar."""
    try:
        questions = json.loads(request["input"])["questions"]
        for q in questions:
            if not q["question"] or not 1 <= len(q["options"]) <= MAX_OPTIONS or not all(o["label"] for o in q["options"]):
                return []
        unique = len({q["question"] for q in questions})  # the answers are keyed by question
        return questions if unique == len(questions) <= MAX_QUESTIONS else []
    except (ValueError, KeyError, TypeError):
        return []


class Board:
    def __init__(self, config):
        self.config = config
        self.names = dict(config.accounts)
        saved = read_text(ACCOUNT_FILE)
        self.account = saved if saved in self.names else config.accounts[0][0]

        saved = read_text(SORT_FILE)
        self.sort = saved if saved in sessions.SORTS else sessions.SORTS[0]
        self.device = read_text(DEVICE_FILE)      # e.g. "en_US"
        self.can_leave = False                    # older scriptlets do not understand LEAVE

        self.frame, self.published = Frame(b"", "", "dash"), threading.Condition()
        self.images = collections.OrderedDict()   # sha256 of an image -> (request id, regions)
        self.shown = None                         # key of what is on screen
        self.tapping = threading.Lock()
        self.wake = threading.Event()

        self.open = (None, 0)          # (session on screen, since when)
        self.confirm = None            # (session, command) waiting for a confirmation
        self.note = None               # (session, (en, es), when): result of the last command
        self.form = Form("", 0, [], 0)
        self.sending = threading.Lock()

        self.reading = None            # (session, pages, page) of the message being read
        self.plan = ("", 0)            # (request, page) of the plan on screen
        self.attended = ("", 0)        # (request, when it was first shown or last tapped)
        self.step_shown = (None, None, 0)  # (session and turn, last step, when it was drawn)
        self.pin = None                # Pin while the keypad is on screen
        self.unlocked_at = self.pin_blocked_until = self.pin_failures = 0

        self.tokens = sessions.Tokens()
        self.dash = self.dash_key = self.usage = None
        self.dash_count = 0            # changes with every new drawing of the list
        self.suggested = (None, "", 0) # (session and state, text, when it was read)
        self.agent_ids, self.usage_at, self.purged_at = None, 0, 0

    # --- Drawing ---

    def loop(self):
        while True:
            self.wake.clear()
            try:
                self.step()
            except Exception as e:  # odd data must not stop the panel
                print("error:", repr(e), flush=True)
            self.wake.wait(TICK)

    def step(self):
        self._purge()
        self._pick_language()
        account = self.account
        everyone = sessions.load(self.config.accounts)
        rows = [r for r in everyone if r["account"] == account]
        agents = sessions.load_agents(rows)
        self._draw_dashboard(everyone, rows, agents, account)
        # Requests come first, whatever the account; then the open terminal, then the list.
        if not self._show_pin() and not self._show_request(everyone) and not self._show_terminal(rows, agents):
            self._show(("dash", self.dash_count), "dash", lambda: self.dash)

    def _purge(self):
        if time.time() - self.purged_at > PURGE_EVERY and os.path.exists(store.DB):
            self.purged_at = time.time()
            with closing(store.connect()) as con:
                store.purge(con)

    def device_language(self, locale):
        """Called with what the Kindle says on every request; older scriptlets say nothing."""
        if locale and not self.can_leave:
            self.can_leave = True
            self.wake.set()
        locale = "".join(c for c in locale if c.isascii() and (c.isalpha() or c == "_"))[:8]
        if locale and locale != self.device:
            print("Kindle language:", locale, flush=True)
            self.device = locale
            write_text(DEVICE_FILE, locale)
            self.wake.set()

    def _pick_language(self):
        current = i18n.language() if self.shown else read_text(LANGUAGE_FILE)
        chosen = i18n.choose(self.config.lang, sessions.load_prompts(), current, self.device)
        i18n.set_language(chosen)
        if chosen != current:
            write_text(LANGUAGE_FILE, chosen)

    def _show(self, key, view, draw, request=None):
        """Publish a screen unless it is already the one on display."""
        if key == self.shown:
            return
        image, regions = draw()
        box, version = encrypt(image, self.config.key), hashlib.sha256(image).hexdigest()
        with self.published:
            self.images[version] = (request, regions)
            self.images.move_to_end(version)
            while len(self.images) > REMEMBERED:
                self.images.popitem(last=False)
            self.frame = Frame(box, version, view)
            self.published.notify_all()
        self.shown = key

    def _draw_dashboard(self, everyone, rows, agents, account):
        """Redraw the list, kept ready in self.dash, when something relevant changed."""
        other = next(((a, n, sum(r["account"] == a and r["state"] == "waiting" for r in everyone))
                      for a, n in self.config.accounts if a != account), None)
        note = self._note(None)
        rows = sessions.arrange(rows, agents, self.sort)
        key = (i18n.language(), account, self.sort, self.can_leave, other, datetime.now().date(), note,
               tuple((r["name"], r["id"], r["state"], r["detail"], r["since"]) for r in rows))
        ids = {sid: [a["id"] for a in found] for sid, found in agents.items()}
        wait = AGENTS_EVERY if ids != self.agent_ids else USAGE_EVERY
        if key == self.dash_key and time.time() - self.usage_at < wait:
            return
        self.tokens.scan(everyone)
        stats, limits, tokens = sessions.load_stats(), sessions.load_limits(account), self.tokens.totals(account)
        usage = (tokens[1], limits, {r["id"]: stats.get(r["id"]) for r in rows})
        self.usage_at = time.time()
        if (key, usage, ids) != (self.dash_key, self.usage, self.agent_ids):
            self.dash = screens.draw_dashboard(rows, agents, stats, limits, tokens, time.time(),
                                               self.names[account], other, self.config.commands, note, self.sort, self.can_leave)
            self.dash_count += 1
            self.dash_key, self.usage, self.agent_ids = key, usage, ids

    def _show_pin(self):
        pin = self.pin
        if not pin or time.time() - pin.at > PIN_SHOWN:
            self.pin = None
            return False
        self._show(("pin", pin, i18n.language()), "detail",
                   lambda: screens.draw_pin(len(pin.typed), tx(*pin.wrong) if pin.wrong else ""))
        return True

    def _show_request(self, everyone):
        requests = sessions.load_requests()
        if not requests:
            return False
        request, pending = requests[0], len(requests)
        owner = next((r for r in everyone if r["id"] == request["sid"]), None)
        request["name"] = owner["name"] if owner else ""
        if owner and owner["account"] != self.config.accounts[0][0]:
            request["label"] = self.names[owner["account"]]
        if self.attended[0] != request["id"]:
            self.attended = (request["id"], time.time())
        if time.time() - self.attended[1] > ALERT_AFTER:
            self._show(("alert", request["id"], pending, i18n.language()), "detail",
                       lambda: screens.draw_alert(request, pending))
            return True
        if request["tool"] == "ExitPlanMode":
            return self._show_plan(request, pending)
        if request["tool"] != "AskUserQuestion":
            self._show(("request", request["id"], pending), "ask",
                       lambda: screens.draw_request(request, pending), request["id"])
            return True
        questions = questions_of(request)
        if not questions:
            self._settle(request["id"], "skip")  # let it be answered in the terminal
            return False
        if self.form.request != request["id"]:
            self.form = Form(request["id"], 0, [[] for _ in questions], 0)
        form = self.form
        self._show(("form", form, pending), "form",
                   lambda: screens.draw_question(request, questions, form.step, form.picks, pending), request["id"])
        return True

    def _show_plan(self, request, pending):
        text = json.loads(request["input"]).get("plan")
        if not isinstance(text, str) or not text.strip():
            self._settle(request["id"], "skip")  # nothing to read here: let it be answered in the terminal
            return False
        pages = screens.paginate(screens.visible(text.strip()), screens.PLAN_ROWS)
        page = min(self.plan[1], len(pages) - 1) if self.plan[0] == request["id"] else 0
        self._show(("plan", request["id"], page, pending), "form",
                   lambda: screens.draw_plan(request, pages, page, pending), request["id"])
        return True

    def _last_step(self, row):
        """The last step of a working terminal, renewed only every so often."""
        if row["state"] != "working":
            return None
        key, step = (row["id"], row["since"]), sessions.load_step(row["id"])
        if self.step_shown[0] != key or (step != self.step_shown[1] and time.time() - self.step_shown[2] > STEP_EVERY):
            self.step_shown = (key, step, time.time())
        return self.step_shown[1]

    def _show_terminal(self, rows, agents):
        sid, since = self.open
        row = next((r for r in rows if r["id"] == sid), None)
        if not row or time.time() - since > DETAIL_FOR:
            if sid:
                self.open, self.confirm = (None, 0), None
            return False
        reading = self.reading
        if reading and reading[0] == sid:
            self._show(("read", i18n.language(), row["name"], reading), "detail",
                       lambda: screens.draw_reader(row, reading[1], reading[2]))
            return True
        commands, live, confirm = self._commands(row), agents.get(sid, []), self.confirm
        if confirm and confirm[1] in commands:
            self._show(("confirm", confirm, len(live), i18n.language()), "form",
                       lambda: screens.draw_confirm(row, confirm[1], len(live)))
            return True
        self.confirm = None
        note = self._note(sid) or self._why_no_buttons(row)
        replies = self._replies() if "clear" in commands else []
        suggested = self._suggestion(row) if replies else ""
        talk, step = sessions.load_talk(sid), self._last_step(row)
        # Always as they were opened, whatever the order of the list, so that going back and forth is predictable.
        i = rows.index(row)
        around = [rows[i - 1], rows[(i + 1) % len(rows)]] if len(rows) > 2 else [r for r in rows if r is not row]
        key = ("detail", i18n.language(), sid, row["name"], row["state"], row["detail"], row["since"], talk, note, step,
               tuple((r["id"], r["name"]) for r in around), tuple(commands), suggested, tuple((a["id"], a["task"]) for a in live))
        self._show(key, "detail", lambda: screens.draw_detail(
            row, talk, live, sessions.load_stats().get(sid), replies, suggested, commands, note,
            step=step, neighbours=around))
        return True

    def _commands(self, row):
        """Buttons that make sense now. None while it waits: typing would answer the dialog."""
        if not self.config.commands or row["state"] == "waiting" or not term.pane_of(row["pid"]):
            return []
        return ["stop"] if row["state"] == "working" else ["compact", "rename", "clear", "exit"]

    def _why_no_buttons(self, row):
        if not self.config.commands:
            return ""
        if row["state"] == "waiting":
            return tx("Waiting for an answer in the terminal", "Espera una respuesta en la terminal")
        return "" if term.pane_of(row["pid"]) else tx("No buttons: this terminal is not in Rex",
                                                      "Sin botones: esta terminal no corre en Rex")

    def _replies(self):
        return self.config.replies or [tx(*r) for r in screens.REPLIES]

    def _suggestion(self, row):
        key = (row["id"], row["state"], row["since"])
        if self.suggested[0] != key or time.time() - self.suggested[2] > SUGGESTION_EVERY:
            self.suggested = (key, term.suggestion(row["pid"]), time.time())
        return self.suggested[1]

    def _note(self, sid):
        """Result of the last command of a terminal, or of the list when sid is None."""
        note = self.note
        return tx(*note[1]) if note and note[0] == sid and time.time() - note[2] < NOTE_FOR else ""

    # --- HTTP side ---

    def wait(self, seen, timeout):
        """The current frame, as soon as it is not the one already `seen`."""
        with self.published:
            self.published.wait_for(lambda: self.frame.box and self.frame.version != seen, timeout=timeout)
            return self.frame

    def tap(self, sha, x0, y0, x1, y1):
        """Handle a tap on the image with that hash. Returns an HTTP status.

        It only counts when it starts and ends inside the same region.
        """
        with self.tapping:
            request, regions = self.images.get(sha, (None, None))
            if regions is None:
                return GONE
            action = next((action for (a, b, c, d), action in regions
                           if a <= min(x0, x1) and max(x0, x1) <= c and b <= min(y0, y1) and max(y0, y1) <= d), None)
            if not action:
                return 204
            kind, _, argument = action.partition(":")
            if action == "leave":
                with closing(store.connect()) as con:
                    con.execute("DELETE FROM kindle")  # requests stay in the terminal from now on
                return LEAVE
            if request:
                self.attended = (request, time.time())
            if kind in ("account", "open", "back", "sort"):
                self._navigate(kind, argument)
                done = True
            elif kind == "look":
                self.attended = (self.attended[0], time.time())
                done = True
            elif kind == "read":
                done = self._read(int(argument))
            elif kind in PROTECTED and self._locked():
                self.pin = Pin("", None, time.time())
                done = True
            else:
                # Anything that answers or sends works once per image.
                self.images.pop(sha, None)
                self.shown = None
                if kind in ("allow", "deny", "skip"):
                    done = self._settle(request, kind)
                elif kind == "pin":
                    done = self._type_pin(argument)
                elif kind == "page":
                    self.plan = (request, int(argument))
                    done = True
                elif kind in ("tab", "pick", "send"):
                    done = self._fill(request, kind, argument)
                else:
                    done = self._command(kind, argument)
        self.wake.set()
        return 200 if done else GONE

    def _navigate(self, kind, argument):
        if kind == "account":
            self.account = argument
            write_text(ACCOUNT_FILE, argument)
        elif kind == "sort":
            self.sort = sessions.SORTS[(sessions.SORTS.index(self.sort) + 1) % len(sessions.SORTS)]
            write_text(SORT_FILE, self.sort)
        self.reading = None
        self.open = (argument, time.time()) if kind == "open" else (None, 0)

    def _read(self, page):
        """Open a page of the last message. The text stays as it was when it was opened."""
        sid, reading = self.open[0], self.reading
        if not reading or reading[0] != sid:
            talk = sessions.load_talk(sid)
            if not talk:
                return False
            reading = (sid, screens.paginate(screens.plain(talk[1]), screens.READER_ROWS), 0)
        self.reading = (sid, reading[1], max(0, min(page, len(reading[1]) - 1)))
        self.open = (sid, time.time())
        return True

    def _locked(self):
        """Whether the PIN is needed. Every protected tap extends the time without it."""
        if not self.config.pin:
            return False
        if time.time() - self.unlocked_at > UNLOCKED_FOR:
            return True
        self.unlocked_at = time.time()
        return False

    def _type_pin(self, key):
        pin, now = self.pin, time.time()
        if key == "cancel" or not pin:
            self.pin = None
            return True
        if now < self.pin_blocked_until:
            self.pin = Pin("", ("Too many attempts. Wait 5 minutes", "Demasiados intentos. Esperá 5 minutos"), now)
            return True
        typed = pin.typed[:-1] if key == "<" else pin.typed + key
        if len(typed) < len(self.config.pin):
            self.pin = Pin(typed, None, now)
        elif hmac.compare_digest(typed, self.config.pin):
            # The answer has to be tapped again, on the screen that comes back.
            self.pin, self.unlocked_at, self.pin_failures = None, now, 0
        else:
            self.pin_failures += 1
            if self.pin_failures >= PIN_TRIES:
                self.pin_failures, self.pin_blocked_until = 0, now + PIN_PAUSE
            self.pin = Pin("", ("That is not the PIN", "Ese no es el PIN"), now)
        return True

    def _settle(self, request, decision):
        """Store the answer that approve.py is waiting for."""
        with closing(store.connect()) as con:
            return con.execute("UPDATE requests SET decision=? WHERE id=? AND decision IS NULL AND beat>?",
                               (decision, request, time.time() - store.REQUEST_FRESH)).rowcount == 1

    def _fill(self, request_id, kind, argument):
        """Mark options and, once every question has an answer, send them all."""
        request = next((r for r in sessions.load_requests() if r["id"] == request_id), None)
        questions, form = questions_of(request) if request else [], self.form
        if not questions or form.request != request_id:
            return False
        if kind == "send":
            answers = {q["question"]: ", ".join(q["options"][i]["label"] for i in sorted(chosen))
                       for q, chosen in zip(questions, form.picks)}
            return all(form.picks) and self._settle(request_id, json.dumps(answers, ensure_ascii=False))
        step, picks, number = form.step, form.picks, int(argument)
        if kind == "tab":
            step = number
        else:
            before, several = picks[step], questions[step].get("multiSelect")
            if several:
                chosen = [i for i in before if i != number] if number in before else [*before, number]
            else:
                chosen = [number]
            picks = [*picks[:step], chosen, *picks[step + 1:]]
            if not several and not before:  # a single choice moves on to the next question
                step = next((i for i, p in enumerate(picks) if not p), step)
        self.form = Form(request_id, step, picks, form.changes + 1)
        return True

    # --- Commands ---

    def _command(self, kind, command):
        sid = self.open[0]
        if kind != "limits":
            if not sid:
                return False
            self.open = (sid, time.time())
        if kind == "cmd" and screens.COMMANDS[command][1]:
            self.confirm = (sid, command)
            return True
        self.confirm = None
        if kind == "no":
            return True
        if not self.sending.acquire(blocking=False):
            return False
        if kind == "limits":
            self.note = (None, ("Checking the limits…", "Midiendo los límites…"), time.time())
            threading.Thread(target=self._run, args=(None, self._measure, self.account), daemon=True).start()
            return True
        self.note = (sid, ("Sending…", "Enviando…"), time.time())
        send = self._say if kind == "say" else self._send
        threading.Thread(target=self._run, args=(sid, send, sid, command), daemon=True).start()
        return True

    def _run(self, sid, work, *args):
        """Run `work` in the background and leave its result, in both languages, as a note."""
        try:
            result = work(*args)
        except term.Refused as e:
            result = e.args
        except Exception as e:
            print("error:", repr(e), flush=True)
            result = ("Could not send it", "No se pudo enviar")
        finally:
            self.sending.release()
        self.note = (sid, result, time.time())
        self.wake.set()

    def _terminal(self, sid, command):
        """The session, checked again: it may have changed while the button was tapped."""
        row = next((r for r in sessions.load(self.config.accounts) if r["id"] == sid), None)
        if not row or command not in self._commands(row):
            raise term.Refused("Not sent: the terminal changed state", "No se envió: la terminal cambió de estado")
        return row

    def _send(self, sid, command):
        row = self._terminal(sid, command)
        if command == "stop":
            term.interrupt(row["pid"])
        else:
            term.send(row["pid"], TYPED[command])
        en, es = screens.COMMANDS[command][0]
        return f"Sent: {en}", f"Enviado: {es}"

    def _say(self, sid, text):
        term.send(self._terminal(sid, "clear")["pid"], text)  # as free as for any other command
        return f"Sent: {text}", f"Enviado: {text}"

    def _measure(self, account):
        """Refresh the plan limits through any free terminal of the account."""
        reason = term.Refused("There is no free terminal to check them", "No hay una terminal libre para medirlos")
        for row in sessions.load(self.config.accounts):
            if row["account"] == account and "clear" in self._commands(row):
                start = time.time()
                try:
                    term.refresh_usage(row["pid"], lambda: sessions.usage_time(account) >= start)
                except term.Refused as e:
                    reason = e
                    continue
                self.usage_at = 0
                return "Limits updated", "Límites actualizados"
        raise reason
