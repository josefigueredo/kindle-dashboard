"""Draws every screen as a grayscale PNG for the Kindle.

These functions only turn data into pixels: they read no files and keep no state.
Each one returns (png, regions), where regions is a list of ((x0, y0, x1, y1), action)
with the areas that react to a tap.
"""
import io
import json
import os
import secrets
from datetime import datetime

from PIL import Image, ImageDraw, ImageFont

from i18n import STATES, day, describe, describe_step, quantity, tx

BAR = 56                         # strip on top where the Kindle itself draws the time and its battery
W, H, M = 1072, 1448 - BAR, 48   # the rest of a Paperwhite 3 screen, and margin
BLACK, WHITE, GRAY = 0, 255, 170
BUTTONS_Y = (H - 198, H - 48)   # bottom row of requests and questions

SANS = "/System/Library/Fonts/Supplemental/Arial.ttf"
SANS_BOLD = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
MONO = "/System/Library/Fonts/Menlo.ttc"
FONTS = {name: ImageFont.truetype(path, size) for name, path, size in (
    ("title", SANS_BOLD, 56), ("name", SANS_BOLD, 50), ("text", SANS, 34), ("bold", SANS_BOLD, 34),
    ("small", SANS, 28), ("tiny", SANS, 18), ("big", SANS_BOLD, 84), ("corner", SANS_BOLD, 42), ("mono", MONO, 30))}

# Quick answers for a terminal that is free. The text on the button is what gets typed.
REPLIES = (("Continue", "Seguí"), ("Yes, go ahead", "Sí, dale"), ("No", "No"))

# Commands of a terminal: name, and the question to confirm it (None sends it right away).
COMMANDS = {
    "stop": (("Interrupt", "Interrumpir"), None),
    "compact": (("Compact", "Compactar"), (
        "Summarizes the conversation to free up context. It uses tokens and can't be undone.",
        "Resume la conversación para liberar contexto. Gasta tokens y no se puede deshacer.")),
    "rename": (("Rename", "Renombrar"), (
        "Claude picks a name from the conversation and replaces the current one.",
        "Claude le pone un nombre según la conversación y reemplaza el actual.")),
    "clear": (("Clear", "Limpiar"), (
        "Starts a new conversation. The current one is saved and can be reopened with /resume.",
        "Empieza una conversación nueva. La actual queda guardada y se recupera con /resume.")),
    "exit": (("Exit", "Salir"), (
        "Closes Claude in that terminal. The conversation is saved and can be reopened with /resume.",
        "Cierra Claude en esa terminal. La conversación queda guardada y se recupera con /resume.")),
}


# --- Text ---------------------------------------------------------------------

def printable(c):
    return (c.isprintable() and ord(c) < 0x250) or c in "–—‘’“”…•→"


def plain(text):
    """Text for reading: no Markdown marks, nor symbols that the font lacks."""
    return "".join(c for c in text.replace("**", "").replace("`", "") if c == "\n" or printable(c))


def visible(text):
    """Text for approving: shows anything that could disguise a command.

    Control characters, bidirectional marks and look-alike letters become \\u{...}.
    """
    return "".join(c if c == "\n" or printable(c) else "\\t" if c == "\t" else f"\\u{{{ord(c):x}}}" for c in text)


def fit(d, text, font, width):
    """Shorten a line with an ellipsis."""
    if d.textlength(text, font=font) <= width:
        return text
    while text and d.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def wrap(d, text, font, width, limit):
    """Split a text into at most `limit` lines."""
    out = []
    for paragraph in plain(text).split("\n"):
        line = ""
        for word in paragraph.split():
            while d.textlength(word, font=font) > width:  # endless paths and URLs
                n = next(i for i in range(len(word), 0, -1) if d.textlength(word[:i], font=font) <= width)
                out += [line] if line else []
                out, line, word = [*out, word[:n]], "", word[n:]
            longer = f"{line} {word}".strip()
            if d.textlength(longer, font=font) > width:
                out, line = [*out, line], word
            else:
                line = longer
        out += [line] if line else []
        if len(out) > limit:
            return out[:limit - 1] + [fit(d, out[limit - 1] + " …", font, width)] if limit else []
    return out


def paginate(text, rows):
    """Split a long text into pages of `rows` lines, keeping the space between paragraphs."""
    d, lines = canvas()[1], []
    for paragraph in text.split("\n"):
        lines += wrap(d, paragraph, FONTS["text"], W - 2 * M, len(paragraph) + 1) or [""]
    pages = []
    while lines:
        while lines and not lines[0]:
            lines.pop(0)
        if lines:
            pages.append(lines[:rows])
        lines = lines[rows:]
    return pages or [[""]]


def clock(timestamp, now):
    t = datetime.fromtimestamp(timestamp)
    return f"{t:%H:%M}" if t.date() == now.date() else tx(f"{day(t, True)[5:]} ", f"{t.day}/{t.month} ") + f"{t:%H:%M}"


def folder(row):
    return plain(os.path.basename(row["cwd"].rstrip("/"))) or "?"


def title(row):
    return " ".join(plain(row.get("name") or "").split()) or folder(row)


def status(row, live):
    """One-line state of a session with `live` running subagents."""
    if live and row["state"] in ("done", "idle"):
        return tx(f"{live} subagent{'s' * (live > 1)} working",
                  "Trabaja 1 subagente" if live == 1 else f"Trabajan {live} subagentes")
    parts = [tx(*STATES[row["state"]]) if row["state"] in STATES else row["state"]]
    if row["detail"]:
        parts.append(describe(row["detail"]))
    if live:
        parts.append(f"{live} " + tx("subagent", "subagente") + "s" * (live > 1))
    return " · ".join(parts)


# --- Shapes -------------------------------------------------------------------

def canvas():
    img = Image.new("L", (W, H), WHITE)
    return img, ImageDraw.Draw(img)


def finish(img, regions):
    """Put a drawing under the empty strip. Returns (png, regions) in screen coordinates."""
    screen, buffer = Image.new("L", (W, H + BAR), WHITE), io.BytesIO()
    screen.paste(img, (0, BAR))
    screen.save(buffer, "PNG", optimize=True)
    return buffer.getvalue(), [((x0, y0 + BAR, x1, y1 + BAR), action) for (x0, y0, x1, y1), action in regions]


def button(d, box, text, hot=False, minor=False):
    """`hot` is the main action of a screen; `minor` buttons are lighter on purpose."""
    font = FONTS["small" if minor else "bold"]
    d.rounded_rectangle(box, 18, fill=BLACK if hot else WHITE, outline=BLACK, width=2 if minor else 4)
    center = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
    d.text(center, fit(d, text, font, box[2] - box[0] - 24), font=font, fill=WHITE if hot else BLACK, anchor="mm")


def corner_button(d, text, hot=False):
    """Top right button, as wide as its text. Returns the area that reacts to a tap."""
    x = W - M - int(d.textlength(text, font=FONTS["corner"])) - 40
    d.rounded_rectangle((x, 38, W - M, 106), 14, fill=BLACK if hot else WHITE, outline=BLACK, width=4)
    d.text(((x + W - M) // 2, 72), text, font=FONTS["corner"], fill=WHITE if hot else BLACK, anchor="mm")
    return x - 24, 0, W, 128


def header(d, text, created):
    d.rectangle((0, 0, W, 120), fill=BLACK)
    d.text((M, 32), text, font=FONTS["name"], fill=WHITE)
    d.text((W - M, 44), f"{datetime.fromtimestamp(created):%H:%M}", font=FONTS["text"], fill=WHITE, anchor="ra")


def stamp(d):
    """Makes every image unique, so that a signed tap is never valid twice."""
    d.text((W - M, H - 10), secrets.token_hex(4), font=FONTS["tiny"], fill=120, anchor="rs")


# --- Dashboard ----------------------------------------------------------------

def draw_dashboard(rows, agents, stats, limits, tokens, changed, label="", other=None,
                   measurable=True, note="", sort="active", leave=True):
    """The list of terminals of one account.

    `tokens` comes from sessions.Tokens.totals(), `changed` is when the data last changed,
    and `other` is (folder, name, sessions waiting) of the account behind the button.
    With `measurable`, tapping the limits asks Claude Code for new figures; `note` tells how it went.
    """
    img, d = canvas()
    now, regions = datetime.fromtimestamp(changed), []
    heading = f"Claude {label or 'Code'}"
    d.text((M, 40), heading, font=FONTS["title"], fill=BLACK)
    room = W - M
    if other:
        account, name, waiting = other
        text = tx(f"{name} · {waiting} waiting", f"{name} · {waiting} espera" + "n" * (waiting > 1)) if waiting \
            else tx("View ", "Ver ") + name
        area = corner_button(d, text, waiting > 0)
        regions.append((area, "account:" + account))
        room = area[0]
    x = M + d.textlength(heading, font=FONTS["title"]) + 22
    if limits.get("plan") and x + d.textlength(limits["plan"], font=FONTS["text"]) < room:
        d.text((x, 91), limits["plan"], font=FONTS["text"], fill=BLACK, anchor="ls")
    _draw_counts(d, rows, agents)
    regions.append((_draw_sort(d, sort), "sort"))

    y, bottom, height = 312, H - 290, 132
    room = (bottom - y) // height
    shown = rows if len(rows) <= room else rows[:room - 1]
    names = [title(r) for r in rows]
    for row in shown:
        name = title(row)
        if names.count(name) > 1:
            name += " · " + row["id"][:4]
        _draw_row(d, y, height, row, name, len(agents.get(row["id"], ())), stats.get(row["id"]),
                  tokens[0].get(row["id"]), now)
        regions.append(((0, y, W, y + height), "open:" + row["id"]))
        y += height
    hidden = len(rows) - len(shown)
    if hidden:
        d.text((M, y + 30), _hidden(rows[len(shown):]), font=FONTS["text"], fill=BLACK)
    if not rows:
        d.text((W // 2, 700), tx("No open sessions", "No hay sesiones abiertas"), font=FONTS["name"], fill=BLACK, anchor="mm")
    if leave:
        box = (W - M - 176, H - 108, W - M, H - 32)
        button(d, box, tx("Library", "Biblioteca"), minor=True)
        regions.append(((box[0] - 20, H - 104, W, H), "leave"))
    _draw_footer(d, limits, tokens[1], now, measurable, note, W - 2 * M - (200 if leave else 0))
    if measurable:
        regions.append(((0, H - 262, W, H - 104), "limits"))
    return finish(img, regions)


def _hidden(rows):
    waiting = sum(r["state"] == "waiting" for r in rows)
    text = tx(f"and {len(rows)} more", f"y {len(rows)} más")
    return text + (tx(f", {waiting} waiting for you", f", {waiting} te espera" + "n" * (waiting > 1)) if waiting else "")


def _draw_sort(d, sort):
    """Button that switches the order of the list, with the current one under it. Returns its area."""
    x1, y0 = W - M, 134
    x0 = x1 - 104
    d.rounded_rectangle((x0, y0, x1, y0 + 80), 14, fill=WHITE, outline=BLACK, width=4)
    for i, length in enumerate((44, 32, 20)):  # shorter and shorter lines, and an arrow down
        d.rectangle((x0 + 46, y0 + 22 + 15 * i, x0 + 46 + length, y0 + 27 + 15 * i), fill=BLACK)
    d.line((x0 + 27, y0 + 20, x0 + 27, y0 + 54), fill=BLACK, width=5)
    d.polygon((x0 + 15, y0 + 46, x0 + 39, y0 + 46, x0 + 27, y0 + 61), fill=BLACK)
    text = tx("by opening", "por apertura") if sort == "created" else tx("by activity", "por actividad")
    d.text((x1, y0 + 92), text, font=FONTS["small"], fill=BLACK, anchor="ra")
    return x0 - 80, 130, W, 288


def _draw_counts(d, rows, agents):
    busy = {r["id"] for r in rows
            if r["state"] == "working" or (agents.get(r["id"]) and r["state"] in ("done", "idle"))}
    waiting = sum(r["state"] == "waiting" for r in rows)
    counts = ((waiting, tx("need you", "te esperan")), (len(busy), tx("working", "trabajando")),
              (len(rows) - waiting - len(busy), tx("free", "libres")))
    for i, (n, text) in enumerate(counts):
        x = M + i * (W - 2 * M) // 3
        d.text((x, 130), str(n), font=FONTS["big"], fill=BLACK)
        d.text((x, 228), text, font=FONTS["text"], fill=BLACK)
    d.line((M, 292, W - M, 292), fill=BLACK, width=4)


def _draw_row(d, y, height, row, name, live, stat, tokens, now):
    hot = row["state"] == "waiting"
    ink = WHITE if hot else BLACK
    if hot:
        d.rounded_rectangle((M - 20, y, W - M + 20, y + height - 12), 16, fill=BLACK)
    else:
        d.line((M, y + height - 6, W - M, y + height - 6), fill=GRAY, width=2)
    d.text((W - M, y + 20), clock(row["since"], now), font=FONTS["text"], fill=ink, anchor="ra")

    place = folder(row) if folder(row) != title(row) else ""
    room = W - 2 * M - 200
    if place:
        place = fit(d, place, FONTS["small"], 300)
        room -= d.textlength(place, font=FONTS["small"]) + 20
    name = fit(d, name, FONTS["name"], room)
    d.text((M, y + 10), name, font=FONTS["name"], fill=ink)
    d.text((M + d.textlength(name, font=FONTS["name"]) + 20, y + 57), place, font=FONTS["small"], fill=ink, anchor="ls")

    info = [stat[0]] if stat and stat[0] else []
    if stat and stat[1] is not None:
        info.append(f"ctx {stat[1]}%")
    if tokens:
        info.append(quantity(tokens) + " tok")
    info = " · ".join(info)
    d.text((W - M, y + 74), info, font=FONTS["small"], fill=ink, anchor="ra")
    room = W - 2 * M - d.textlength(info, font=FONTS["small"]) - 24
    font = FONTS["bold" if row["state"] in ("waiting", "error") else "text"]
    d.text((M, y + 70), fit(d, status(row, live), font, room), font=font, fill=ink)


def _draw_footer(d, limits, total, now, measurable, note, width_below):
    d.line((M, H - 262, W - M, H - 262), fill=BLACK, width=4)
    live, gap = [w for w in limits["windows"] if w[2] is None or w[2] > now.timestamp()], 44
    width = (W - 2 * M - gap * (len(live) - 1)) // max(len(live), 1)
    for i, (kind, pct, reset) in enumerate(live):
        x, pct, at = M + i * (width + gap), min(max(pct, 0), 100), reset and datetime.fromtimestamp(reset)
        name = tx("5 h session", "Sesión 5 h") if kind == "five_hour" else tx("7-day limit", "Límite 7 días")
        d.text((x, H - 250), f"{name}: {pct:.0f}%", font=FONTS["bold"], fill=BLACK)
        d.rectangle((x, H - 206, x + width, H - 184), outline=BLACK, width=3)
        d.rectangle((x, H - 206, x + int(width * pct / 100), H - 184), fill=BLACK)
        if at:
            when = f"{at:%H:%M}" if at.date() == now.date() else f"{day(at, True)} {at:%H:%M}"
            when = tx("resets ", "se reinicia ") + when
        else:
            when = tx("starts with your next message", "empieza con tu próximo mensaje")
        d.text((x, H - 176), fit(d, when, FONTS["small"], width), font=FONTS["small"], fill=BLACK)
    if not live:
        d.text((M, H - 226), tx("Limits: tap here to check them", "Límites: tocá acá para medirlos") if measurable else
               tx("Limits: type /usage in a terminal", "Límites: escribí /usage en una terminal"), font=FONTS["text"], fill=BLACK)
    notes = [tx(f"{model} this week: {pct}%", f"{model} esta semana: {pct}%") for model, pct in limits.get("models", ())]
    if limits["measured"]:
        notes.append(tx("Limits measured ", "Límites medidos ") + clock(limits["measured"], now)
                     + (tx(", tap to update", ", tocá para actualizar") if measurable else ""))
    if limits["credits"]:
        used, cap = limits["credits"]
        notes.append(tx("extra credits: ", "créditos extra: ") + used + (tx(" of ", " de ") + cap if cap else ""))
    d.text((M, H - 134), fit(d, note or " · ".join(notes), FONTS["small"], W - 2 * M), font=FONTS["small"], fill=BLACK)
    new, out, cached = map(quantity, total)
    today = tx(f"Today: {out} output · {new} input · {cached} cached (tokens)",
               f"Hoy: {out} salida · {new} entrada · {cached} caché (tokens)")
    d.text((M, H - 96), fit(d, today, FONTS["small"], width_below), font=FONTS["small"], fill=BLACK)
    d.text((M, H - 56), day(now) + tx(f" · last change {now:%H:%M}", f" · último cambio {now:%H:%M}"),
           font=FONTS["small"], fill=BLACK)


# --- One terminal -------------------------------------------------------------

def draw_detail(row, talk, agents, stat, replies=(), suggested="", commands=(), note="", now=None,
                step=None, neighbours=()):
    """A terminal: what you asked, what it needs or said, its subagents, and what you can tell it.

    `step` is (last thing done, when), and `neighbours` are the previous and next terminals.
    """
    img, d = canvas()
    now, width = now or datetime.now(), W - 2 * M
    back = corner_button(d, tx("Back", "Volver"))
    d.text((M, 36), fit(d, title(row), FONTS["title"], width - 260), font=FONTS["title"], fill=BLACK)
    line = status(row, len(agents)) + tx(" · since ", " · desde ") + clock(row["since"], now)
    d.text((M, 116), fit(d, line, FONTS["text"], width), font=FONTS["text"], fill=BLACK)
    info = [folder(row)] if folder(row) != title(row) else []
    if stat:
        info += [stat[0]] * bool(stat[0]) + ([tx("context", "contexto") + f" {stat[1]}%"] if stat[1] is not None else [])
    d.text((M, 164), fit(d, " · ".join(info), FONTS["small"], width), font=FONTS["small"], fill=BLACK)
    d.line((M, 212, W - M, 212), fill=BLACK, width=4)

    # The buttons take the bottom, the subagents what they need, and the texts the rest.
    around = _draw_neighbours(d, neighbours)
    end, regions = _draw_controls(d, replies, suggested, commands, note, H - 36 - (76 if around else 0))
    needed = 88 + 62 * min(len(agents), 6) if agents else 0
    top = 230
    if step and row["state"] == "working":
        d.rectangle((M, top + 6, W - M, top + 126), fill=BLACK)
        d.text((M + 28, top + 20), tx("Last step, at ", "Último paso, a las ") + clock(step[1], now), font=FONTS["small"], fill=WHITE)
        d.text((M + 28, top + 66), fit(d, plain(describe_step(step[0])), FONTS["bold"], width - 56), font=FONTS["bold"], fill=WHITE)
        top += 150
    y, more = _draw_talk(d, top, row, talk, max(8, (end - top - needed - 128) // 42))
    if agents:
        _draw_agents(d, y, end - 10, agents, now)
    stamp(d)
    return finish(img, [(back, "back"), *more, *regions, *around])


def _draw_neighbours(d, neighbours):
    """Names at the very bottom that lead to the terminals before and after this one."""
    regions, half, y = [], W // 2, H - 68
    for i, row in enumerate(neighbours):
        text = fit(d, title(row), FONTS["bold"], half - M - 70)
        if i == 0 and len(neighbours) > 1:
            d.text((M, y), "‹ " + text, font=FONTS["bold"], fill=BLACK, anchor="lm")
            regions.append(((0, y - 36, half, H), "open:" + row["id"]))
        else:
            d.text((W - M, y), text + " ›", font=FONTS["bold"], fill=BLACK, anchor="rm")
            regions.append(((half, y - 36, W, H), "open:" + row["id"]))
    return regions


def _draw_controls(d, replies, suggested, commands, note, y):
    """Buttons from `y` up: rarely used commands, then answers, then the suggestion.

    Returns (top of the area, regions).
    """
    regions, width = [], W - 2 * M

    def button_row(items, height, gap, **style):
        nonlocal y
        y -= height
        w = (width - gap * (len(items) - 1)) // len(items)
        for i, (text, action) in enumerate(items):
            box = (M + i * (w + gap), y, M + i * (w + gap) + w, y + height)
            button(d, box, text, hot=style.get("main") == i, minor=style.get("minor", False))
            regions.append((box, action))

    if commands == ["stop"]:
        button_row([(tx(*COMMANDS["stop"][0]), "cmd:stop")], 100, 0)
        y -= 16
    elif commands:
        button_row([(tx(*COMMANDS[c][0]), "cmd:" + c) for c in commands], 76, 12, minor=True)
        y -= 28
        d.line((M, y, W - M, y), fill=GRAY, width=2)
        y -= 24
    if replies:
        button_row([(text, "say:" + text) for text in replies], 104, 16, main=0)
        y -= 16
    lines = wrap(d, suggested, FONTS["text"], width - 60, 3) if suggested else []
    if lines and len(lines) <= 2 and plain(suggested) == suggested:  # only offered when all of it can be read
        height = 40 + 42 * len(lines) + 34
        y -= height
        d.rounded_rectangle((M, y, W - M, y + height), 18, outline=BLACK, width=4)
        d.text((M + 30, y + 16), tx("Suggested by Claude", "Sugerencia de Claude"), font=FONTS["small"], fill=BLACK)
        for i, line in enumerate(lines):
            d.text((M + 30, y + 54 + 42 * i), line, font=FONTS["text"], fill=BLACK)
        regions.append(((M, y, W - M, y + height), "say:" + suggested))
        y -= 16
    if note:
        y -= 36
        d.text((M, y), fit(d, note, FONTS["small"], width), font=FONTS["small"], fill=BLACK)
        y -= 8
    return y, regions


def _draw_talk(d, y, row, talk, lines):
    """Returns (where it ends, regions): a message that does not fit can be opened."""
    regions = []
    prompt, says = talk or ("", "")
    if row["state"] == "working":
        says = ""  # it belongs to the previous turn
    if says == "@plan":
        says = tx("It proposes a plan. Review it in the terminal.", "Te propone un plan. Revisalo en la terminal.")
    prompt = prompt or tx("(shown from your next message on)", "(se va a ver desde tu próximo mensaje)")
    blocks = [(tx("You asked", "Le pediste"), prompt, max(4, lines // 2) if says else lines)]
    if says:
        heading = {"waiting": ("Waiting for your answer", "Espera que respondas"),
                   "error": ("Stopped with", "Se cortó con")}.get(row["state"], ("Last thing it said", "Lo último que dijo"))
        blocks.append((tx(*heading), says, max(4, lines - lines // 2)))
    for heading, text, limit in blocks:
        d.text((M, y), heading, font=FONTS["bold"], fill=BLACK)
        shown = wrap(d, text, FONTS["text"], W - 2 * M, limit)
        if text is says and shown != wrap(d, text, FONTS["text"], W - 2 * M, len(text) + 1):
            d.text((W - M, y), tx("read it all ›", "leer completo ›"), font=FONTS["bold"], fill=BLACK, anchor="ra")
            regions.append(((0, y - 12, W, y + 46 + 42 * len(shown)), "read:0"))
        y += 46
        for line in shown:
            d.text((M, y), line, font=FONTS["text"], fill=BLACK)
            y += 42
        y += 18
    return y, regions


def _draw_agents(d, y, end, agents, now):
    d.line((M, y, W - M, y), fill=BLACK, width=3)
    d.text((M, y + 14), tx("Live subagents", "Subagentes vivos") + f": {len(agents)}", font=FONTS["bold"], fill=BLACK)
    y += 68
    room = max(1, (end - y) // 62)
    shown = agents if len(agents) <= room else agents[:room - 1]
    for agent in shown:
        d.text((W - M, y + 4), clock(agent["started"], now), font=FONTS["small"], fill=BLACK, anchor="ra")
        d.text((M, y), fit(d, "• " + plain(agent["task"]), FONTS["text"], W - 2 * M - 170), font=FONTS["text"], fill=BLACK)
        y += 62
    hidden = len(agents) - len(shown)
    if hidden:
        d.text((M, y), tx(f"and {hidden} more", f"y {hidden} más"), font=FONTS["text"], fill=BLACK)


def _draw_page(d, y, lines):
    for i, line in enumerate(lines):
        d.text((M, y + 42 * i), line, font=FONTS["text"], fill=BLACK)


def _button_row(d, items):
    """The bottom row of a full-screen decision: [(text, action, main)]."""
    regions, gap = [], 16
    w = (W - 2 * M - gap * (len(items) - 1)) // len(items)
    for i, (text, action, main) in enumerate(items):
        box = (M + i * (w + gap), BUTTONS_Y[0], M + i * (w + gap) + w, BUTTONS_Y[1])
        button(d, box, text, main)
        regions.append((box, action))
    return regions


READER_ROWS = 23
PLAN_ROWS = 20


def draw_reader(row, pages, page):
    """Claude's last message, whole."""
    img, d = canvas()
    regions = [(corner_button(d, tx("Back", "Volver")), "open:" + row["id"])]
    d.text((M, 36), fit(d, title(row), FONTS["title"], W - 2 * M - 260), font=FONTS["title"], fill=BLACK)
    d.text((M, 116), tx("Last thing it said", "Lo último que dijo")
           + (tx(f" · page {page + 1} of {len(pages)}", f" · página {page + 1} de {len(pages)}") if len(pages) > 1 else ""),
           font=FONTS["text"], fill=BLACK)
    d.line((M, 176, W - M, 176), fill=BLACK, width=4)
    _draw_page(d, 200, pages[page])
    items = [(tx("Previous", "Anterior"), f"read:{page - 1}", False)] if page else []
    if page + 1 < len(pages):
        items.append((tx("Next", "Siguiente"), f"read:{page + 1}", True))
    return finish(img, regions + (_button_row(d, items) if items else []))


def draw_confirm(row, command, live):
    """Asks before sending a command that is hard to take back."""
    img, d = canvas()
    name, why = COMMANDS[command]
    d.text((M, 150), fit(d, f"{tx(*name)}: {title(row)}", FONTS["title"], W - 2 * M), font=FONTS["title"], fill=BLACK)
    text = tx(*why)
    if live and command in ("clear", "exit"):
        s = "s" * (live > 1)
        text += "\n" + tx(f"Careful: it has {live} subagent{s} working.", f"Ojo: tiene {live} subagente{s} trabajando.")
    for i, line in enumerate(wrap(d, text, FONTS["text"], W - 2 * M, 10)):
        d.text((M, 250 + i * 46), line, font=FONTS["text"], fill=BLACK)
    no, yes = (M, 620, 510, 770), (562, 620, W - M, 770)
    button(d, no, tx("Cancel", "Cancelar"))
    button(d, yes, tx(*name), True)
    stamp(d)
    return finish(img, [(no, "no"), (yes, "yes:" + command)])


# --- Requests -----------------------------------------------------------------

def request_lines(request, columns):
    """The whole tool input, the most telling fields first, cut into fixed-width lines."""
    data = json.loads(request["input"])
    first = [k for k in ("command", "file_path", "url") if k in data]
    out = []
    for key in first + [k for k in data if k not in first]:
        value = data[key] if isinstance(data[key], str) else json.dumps(data[key], ensure_ascii=False)
        for i, line in enumerate(visible(f"{key}: {value}").split("\n")):
            line = ("  " if i else "") + line
            out += [line[j:j + columns] for j in range(0, len(line), columns)] or [""]
    return out


def draw_request(request, pending):
    """A permission request. It can only be approved when all of it fits on the screen."""
    img, d = canvas()
    header(d, tx("Claude needs permission", "Claude pide permiso"), request["created"])
    place = visible(os.path.basename(request["cwd"].rstrip("/")) or "?")
    name = visible(" ".join((request.get("name") or "").split())) or place
    d.text((M, 145), fit(d, name, FONTS["title"], W - 2 * M), font=FONTS["title"], fill=BLACK)
    who = [request["label"]] if request.get("label") else []
    who.append(visible(request["tool"]))
    if place != name:
        who.append(tx("in ", "en ") + place)
    if request["agent"]:
        who.append(tx("subagent", "subagente"))
    if pending > 1:
        who.append(tx(f"and {pending - 1} more", f"y {pending - 1} más"))
    d.text((M, 218), fit(d, " · ".join(who), FONTS["text"], W - 2 * M), font=FONTS["text"], fill=BLACK)
    d.line((M, 276, W - M, 276), fill=BLACK, width=3)

    lines = request_lines(request, int((W - 2 * M) // d.textlength("M", font=FONTS["mono"])))
    line_height, room = 38, 23
    whole = len(lines) <= room
    for i, line in enumerate(lines if whole else lines[:room - 1]):
        d.text((M, 292 + i * line_height), line, font=FONTS["mono"], fill=BLACK)
    if not whole:
        hidden = len(lines) - room + 1
        d.text((M, 292 + (room - 1) * line_height),
               tx(f"… {hidden} more lines: review it in the terminal", f"… {hidden} líneas más: revisalo en la terminal"),
               font=FONTS["bold"], fill=BLACK)

    buttons = [("deny", 48, 348, tx("Deny", "Rechazar")), ("skip", 386, 686, tx("In terminal", "En terminal"))]
    if whole:
        buttons.append(("allow", 724, 1024, tx("Approve", "Aprobar")))
    regions = []
    for action, x0, x1, text in buttons:
        button(d, (x0, BUTTONS_Y[0], x1, BUTTONS_Y[1]), text, action == "allow")
        regions.append(((x0, BUTTONS_Y[0] - 10, x1, BUTTONS_Y[1] + 10), action))
    d.text((W // 2, H - 24), tx("just this once", "solo esta vez"), font=FONTS["small"], fill=BLACK, anchor="mm")
    stamp(d)
    return finish(img, regions)


def draw_plan(request, pages, page, pending):
    """A plan, in pages. It can only be approved from the last one."""
    img, d = canvas()
    header(d, tx("Claude proposes a plan", "Claude propone un plan"), request["created"])
    who = [request["label"]] if request.get("label") else []
    who.append(title(request))
    if len(pages) > 1:
        who.append(tx(f"page {page + 1} of {len(pages)}", f"página {page + 1} de {len(pages)}"))
    if pending > 1:
        who.append(tx(f"and {pending - 1} more", f"y {pending - 1} más"))
    d.text((M, 140), fit(d, " · ".join(who), FONTS["bold"], W - 2 * M), font=FONTS["bold"], fill=BLACK)
    d.line((M, 196, W - M, 196), fill=BLACK, width=3)
    _draw_page(d, 216, pages[page])
    items = [(tx("Previous", "Anterior"), f"page:{page - 1}", False)] if page else []
    if page + 1 < len(pages):
        items += [(tx("In terminal", "En terminal"), "skip", False), (tx("Next", "Siguiente"), f"page:{page + 1}", True)]
    else:
        items += [(tx("Deny", "Rechazar"), "deny", False), (tx("In terminal", "En terminal"), "skip", False),
                  (tx("Approve", "Aprobar"), "allow", True)]
    regions = _button_row(d, items)
    stamp(d)
    return finish(img, regions)


def draw_alert(request, pending):
    """A request that nobody has answered for a while, readable from across the room."""
    img, d = canvas()
    d.rectangle((0, 0, W, H), fill=BLACK)
    name, size = title(request), 240
    while size > 90 and d.textlength(name, font=ImageFont.truetype(SANS_BOLD, size)) > W - 2 * M:
        size -= 10
    big = ImageFont.truetype(SANS_BOLD, size)
    d.text((W // 2, 520), fit(d, name, big, W - 2 * M), font=big, fill=WHITE, anchor="mm")
    since = f"{datetime.fromtimestamp(request['created']):%H:%M}"
    d.text((W // 2, 740), tx("is waiting for you", "te está esperando"), font=ImageFont.truetype(SANS_BOLD, 76), fill=WHITE, anchor="mm")
    more = tx(f" · and {pending - 1} more", f" · y {pending - 1} más") if pending > 1 else ""
    d.text((W // 2, 840), tx("since ", "desde las ") + since + more, font=FONTS["name"], fill=WHITE, anchor="mm")
    d.text((W // 2, H - 90), tx("Tap to see it", "Tocá para verlo"), font=FONTS["text"], fill=WHITE, anchor="mm")
    return finish(img, [((0, 0, W, H), "look")])


def draw_pin(typed, wrong):
    """The keypad that comes before answering or sending. `wrong` is why it is asked again."""
    img, d = canvas()
    regions = [(corner_button(d, tx("Cancel", "Cancelar")), "pin:cancel")]
    d.text((M, 36), "PIN", font=FONTS["title"], fill=BLACK)
    d.text((M, 130), wrong or tx("Type it to go on", "Escribilo para seguir"), font=FONTS["text"], fill=BLACK)
    for i in range(max(4, typed)):
        x = W // 2 + (i * 2 - max(4, typed) + 1) * 42
        d.ellipse((x - 18, 262, x + 18, 298), outline=BLACK, width=4, fill=BLACK if i < typed else WHITE)
    keys = [*"123456789", "", "0", "<"]
    for i, key in enumerate(keys):
        if not key:
            continue
        x, y = M + i % 3 * 332, 370 + i // 3 * 240
        button(d, (x, y, x + 312, y + 220), tx("Erase", "Borrar") if key == "<" else key)
        if key != "<":
            d.rectangle((x + 90, y + 50, x + 222, y + 170), fill=WHITE)
            d.text((x + 156, y + 110), key, font=FONTS["big"], fill=BLACK, anchor="mm")
        regions.append(((x, y, x + 312, y + 220), "pin:" + key))
    stamp(d)
    return finish(img, regions)


def draw_question(request, questions, step, picks, pending):
    """One of Claude's questions; with several of them there is a tab for each."""
    img, d = canvas()
    question, width, regions = questions[step], W - 2 * M, []
    header(d, tx("Claude is asking", "Claude pregunta"), request["created"])
    who = [request["label"]] if request.get("label") else []
    who.append(title(request))
    if pending > 1:
        who.append(tx(f"and {pending - 1} more", f"y {pending - 1} más"))
    d.text((M, 136), fit(d, " · ".join(who), FONTS["text"], width), font=FONTS["text"], fill=BLACK)
    y = 196
    if len(questions) > 1:
        regions += _draw_tabs(d, y, questions, step, picks)
        y += 92
    for line in wrap(d, question["question"], FONTS["bold"], width, 5):
        d.text((M, y), line, font=FONTS["bold"], fill=BLACK)
        y += 44
    several = bool(question.get("multiSelect"))
    hint = tx("You can pick several", "Podés elegir varias") if several else tx("Pick one", "Elegí una")
    d.text((M, y + 2), hint, font=FONTS["small"], fill=BLACK)
    y += 48

    options, gap = question["options"], 14
    height = min(190, (BUTTONS_Y[0] - 24 - y - gap * (len(options) - 1)) // len(options))
    for i, option in enumerate(options):
        box = (M, y, W - M, y + height)
        _draw_option(d, box, option, i in picks[step], several)
        regions.append((box, f"pick:{i}"))
        y += height + gap

    left, right = (M, BUTTONS_Y[0], 510, BUTTONS_Y[1]), (562, BUTTONS_Y[0], W - M, BUTTONS_Y[1])
    button(d, left, tx("Answer in the terminal", "Ir a la terminal"))
    regions.append((left, "skip"))
    if all(picks):
        button(d, right, tx("Send", "Enviar"), True)
        regions.append((right, "send"))
    elif picks[step]:
        button(d, right, tx("Next", "Siguiente"))
        regions.append((right, f"tab:{next(i for i, p in enumerate(picks) if not p)}"))
    note = tx("Another answer: in the terminal", "Otra respuesta: en la terminal")
    if any(o.get("preview") for o in options):
        note = tx("There's a preview in the terminal", "Hay una vista previa en la terminal")
    d.text((M, H - 40), note, font=FONTS["small"], fill=BLACK)
    stamp(d)
    return finish(img, regions)


def _draw_tabs(d, y, questions, step, picks):
    regions, gap = [], 12
    w = (W - 2 * M - gap * (len(questions) - 1)) // len(questions)
    for i, question in enumerate(questions):
        x, ink = M + i * (w + gap), WHITE if i == step else BLACK
        d.rounded_rectangle((x, y, x + w, y + 70), 12, fill=BLACK if i == step else WHITE, outline=BLACK, width=3)
        text = f"{i + 1}. " + (plain(str(question.get("header") or "")) or tx("Question", "Pregunta"))
        d.text((x + w // 2, y + 35), fit(d, text, FONTS["small"], w - 50), font=FONTS["small"], fill=ink, anchor="mm")
        if picks[i]:  # check mark
            d.line((x + w - 34, y + 36, x + w - 26, y + 46, x + w - 12, y + 24), fill=ink, width=5)
        regions.append(((x, y - 8, x + w, y + 78), f"tab:{i}"))
    return regions


def _draw_option(d, box, option, chosen, several):
    x0, y0, x1, y1 = box
    height, middle, width = y1 - y0, (y0 + y1) // 2, x1 - x0 - 110
    d.rounded_rectangle(box, 16, outline=BLACK, width=8 if chosen else 3)
    mark, look = (x0 + 24, middle - 20, x0 + 64, middle + 20), {"fill": BLACK if chosen else WHITE, "outline": BLACK, "width": 4}
    if several:
        d.rounded_rectangle(mark, 6, **look)
    else:
        d.ellipse(mark, **look)
    label = wrap(d, option["label"], FONTS["bold"], width, 2 if height >= 110 else 1)
    room = (height - 20 - 42 * len(label)) // 34
    body = wrap(d, str(option.get("description") or ""), FONTS["small"], width, room) if room > 0 else []
    y = middle - (42 * len(label) + 34 * len(body)) // 2
    for lines, font, step in ((label, FONTS["bold"], 42), (body, FONTS["small"], 34)):
        for line in lines:
            d.text((x0 + 88, y), line, font=font, fill=BLACK)
            y += step
