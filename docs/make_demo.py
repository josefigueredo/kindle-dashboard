"""Builds docs/demo.html: a clickable simulation made with the real drawing code.

Every project, person and figure in it is invented. Usage, from the project folder:

    .venv/bin/python docs/make_demo.py            # only the page
    .venv/bin/python docs/make_demo.py --images   # and docs/img, with Google Chrome and ffmpeg
"""
import base64
import io
import itertools
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

DOCS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(DOCS))
from PIL import Image, ImageDraw

import i18n
import screens
from i18n import tx

screens.stamp = lambda d: None  # the same input always gives the same page
NOW = datetime(2026, 3, 12, 10, 42)
T = NOW.timestamp()
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

# Scene and tap of each frame of the animation.
TOUR = [("dash", None), ("ask", None), ("ask", "allow"), ("approved", None), ("q-0--", None), ("q-0--", "pick:1"),
        ("q-1-1-", "pick:0"), ("q-1-1-0", "send"), ("done", "open:shop"), ("detail", "say"), ("sent", None)]
STILLS = {"dashboard": "dash", "permission": "ask", "question": "q-1-1-0", "terminal": "detail", "work": "work",
          "working": "busy", "reader": "read-0", "plan": "plan-0"}


def row(sid, folder, state, minutes, detail="", name=""):
    return {"id": sid, "cwd": "/code/" + folder, "name": name or sid, "state": state, "detail": detail,
            "since": T - 60 * minutes, "last": T}


def agent(task, minutes):
    return {"id": task, "task": task, "started": T - 60 * minutes}


def with_bar(image):
    """The time and the battery, which on a real Kindle are drawn by Dashboard.sh."""
    img, buffer = Image.open(io.BytesIO(image)), io.BytesIO()
    d = ImageDraw.Draw(img)
    d.text((48, 28), f"{NOW:%H:%M}", font=screens.FONTS["bold"], fill=0, anchor="lm")
    d.text((926, 28), "83%", font=screens.FONTS["bold"], fill=0, anchor="rm")
    d.rectangle((944, 14, 1017, 45), outline=0, width=4)
    d.rectangle((1018, 23, 1023, 36), fill=0)
    d.rectangle((951, 21, 951 + 49, 38), fill=0)
    img.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


class Demo:
    """All the scenes in one language."""

    def __init__(self, language):
        i18n.set_language(language)
        self.scenes = {}
        self.prompt = tx("Add gift cards to the checkout", "Agregá tarjetas de regalo al checkout")
        self.command = "npm run migrate -- --name add_gift_cards"
        self.questions = [
            {"question": tx("Where should the gift card field go?", "¿Dónde va el campo de la tarjeta de regalo?"),
             "header": tx("Place", "Lugar"), "options": [
                 {"label": tx("Next to the total", "Junto al total"),
                  "description": tx("Always visible, one step less", "Siempre visible, un paso menos")},
                 {"label": tx("In the payment step", "En el paso de pago"),
                  "description": tx("Together with the cards and the wallet", "Junto a las tarjetas y la billetera")}]},
            {"question": tx("What else should I include?", "¿Qué más incluyo?"), "header": "Extras", "multiSelect": True,
             "options": [
                 {"label": tx("Tests", "Pruebas"), "description": tx("Partial balance and expired cards", "Saldo parcial y tarjetas vencidas")},
                 {"label": tx("Email with the balance", "Correo con el saldo"),
                  "description": tx("Sent after each purchase", "Se envía después de cada compra")}]}]
        self.build()

    # --- Screens ---

    def add(self, name, screen, goto, terminal):
        image, regions = with_bar(screen[0]), screen[1]
        spots = [[*box, action, goto[action.partition(":")[0] if action not in goto else action]]
                 for box, action in regions if action in goto or action.partition(":")[0] in goto]
        self.scenes[name] = {"png": base64.b64encode(image).decode(), "spots": spots, "terminal": terminal}

    def dashboard(self, shop, live=(), work=False, waiting=0, sort="active"):
        rows = [shop, row("recipes", "recipes-app", "done", 12), row("notes", "field-notes", "idle", 95)]
        stats = {"shop": ("Opus 5.6", 38), "recipes": ("Sonnet 5.6", 21), "notes": ("Haiku 5.5", 4)}
        limits = [("five_hour", 31, T + 7300), ("seven_day", 54, T + 3.1 * 86400)]
        tokens = ({"shop": 48_200, "recipes": 9_100}, (61_000, 57_300, 4_200_000))
        if work:
            rows = [row("invoices", "billing-service", "working", 3), row("on-call", "status-page", "done", 26)]
            stats = {"invoices": ("Opus 5.6", 57), "on-call": ("Sonnet 5.6", 12)}
            limits = [("five_hour", 12, T + 11_000), ("seven_day", 23, T + 5 * 86400)]
            tokens = ({"invoices": 21_400, "on-call": 3_300}, (35_000, 24_700, 2_600_000))
        other = ("personal", "personal", waiting) if work else ("work", "work", 0)
        if sort == "created":
            rows = [rows[2], rows[0], rows[1]]
        return screens.draw_dashboard(rows, {"shop": list(live)}, stats,
                                      {"windows": limits, "credits": None, "measured": None,
                                       "plan": "Team" if work else "Max"}, tokens, T,
                                      "work" if work else "personal", other, sort=sort)

    def request(self, tool, data):
        return {"id": "demo", "cwd": "/code/online-shop", "name": "shop", "tool": tool, "agent": "", "created": T,
                "input": json.dumps(data)}

    # --- Terminal ---

    def terminal(self, *lines):
        return [["prompt", self.prompt], *map(list, lines)]

    def build(self):
        docs = agent("Explore: " + tx("find every use of the cart total", "buscar los usos del total del carrito"), 1)
        reading = ("tool", tx("Read 14 files, 1 agent working", "Leyó 14 archivos, 1 agente trabajando"))
        working = row("shop", "online-shop", "working", 2)
        self.add("dash", self.dashboard(working, [docs]), {"open:shop": "busy", "account": "work", "sort": "sorted"},
                 self.terminal(reading))
        self.add("sorted", self.dashboard(working, [docs], sort="created"),
                 {"open:shop": "busy", "account": "work", "sort": "dash"}, self.terminal(reading))
        around = [row("recipes", "recipes-app", "done", 12), row("notes", "field-notes", "idle", 95)]
        self.add("busy", screens.draw_detail(working, (self.prompt, ""), [docs], ("Opus 5.6", 38), commands=["stop"], now=NOW,
                                             step=("Edit:checkout.py", T - 60), neighbours=around),
                 {"back": "dash"}, self.terminal(reading))
        self.add("work", self.dashboard(None, work=True), {"account": "dash"}, self.terminal(reading))

        asking = self.terminal(reading, ("tool", f"Bash({self.command})"),
                               ("dialog", tx("Do you want to proceed?\n❯ 1. Yes\n  2. No", "¿Querés continuar?\n❯ 1. Sí\n  2. No")))
        self.add("ask", screens.draw_request(self.request("Bash", {
            "command": self.command, "description": tx("Create the gift_cards table", "Crear la tabla gift_cards")}), 1),
            {"allow": "approved", "deny": "denied", "skip": "waiting"}, asking)
        self.add("waiting", self.dashboard(row("shop", "online-shop", "waiting", 0, "permission:Bash")), {"account": "work"}, asking)
        ran = ("tool", f"Bash({self.command})\n⎿  " + tx("Allowed from the Kindle", "Permitido desde el Kindle"))
        self.add("approved", self.dashboard(working), {"account": "work"}, self.terminal(reading, ran))
        self.add("denied", self.dashboard(working), {"account": "work"}, self.terminal(
            reading, ("tool", f"Bash({self.command})\n⎿  " + tx("Rejected from the Kindle", "Rechazado desde el Kindle"))))

        self.build_questions(reading, ran)

        answered = ("tool", tx("Answered from the Kindle", "Respondido desde el Kindle"))
        says = tx("Gift cards work in the checkout and all 42 tests pass.\n\nShall I open a pull request?",
                  "Las tarjetas de regalo funcionan en el checkout y pasan las 42 pruebas.\n\n¿Abro un pull request?")
        says += "\n\n" + tx(
            "Two things are worth a look before merging.\n\n"
            "Refunds: when an order paid with a gift card is refunded, the amount goes back to the same card, even if it has "
            "expired by then. The shop has no rule for this yet, so I kept the simplest behaviour and left a test that "
            "describes it.\n\nEmails: the message with the remaining balance is also sent when the balance is zero. Skipping "
            "it takes one condition, but the support team may be relying on that message as a receipt.\n\n"
            "The migration only adds a table, so it can be undone without touching existing orders.",
            "Hay dos cosas para mirar antes de integrar.\n\n"
            "Devoluciones: si se devuelve una compra pagada con una tarjeta de regalo, el importe vuelve a la misma tarjeta, "
            "aunque ya esté vencida. La tienda no tiene una regla para eso, así que dejé lo más simple y una prueba que lo "
            "describe.\n\nCorreos: el mensaje con el saldo se manda también cuando el saldo es cero. Evitarlo es una "
            "condición, pero el equipo de soporte quizás use ese mensaje como comprobante.\n\n"
            "La migración solo agrega una tabla: se puede deshacer sin tocar los pedidos existentes.")
        suggested = tx("open the pull request and add screenshots", "abrí el pull request y sumá capturas")
        finished = row("shop", "online-shop", "done", 0)
        end = self.terminal(ran, answered, ("claude", says), ("suggestion", suggested))
        self.add("done", self.dashboard(finished), {"open:shop": "detail", "account": "work"}, end)
        replies = [tx(*r) for r in screens.REPLIES]
        self.add("detail", screens.draw_detail(finished, (self.prompt, says), [], ("Opus 5.6", 41), replies, suggested,
                                               ["compact", "rename", "clear", "exit"], now=NOW,
                                               neighbours=around),
                 {"back": "done", "read:0": "read-0", "say:" + suggested: "sent", "cmd:clear": "confirm"}, end)
        self.add("confirm", screens.draw_confirm(finished, "clear", 0), {"no": "detail"}, end)
        pages = screens.paginate(says, screens.READER_ROWS)
        for i in range(len(pages)):
            self.add(f"read-{i}", screens.draw_reader(finished, pages, i),
                     {"open:shop": "detail", f"read:{i - 1}": f"read-{i - 1}", f"read:{i + 1}": f"read-{i + 1}"}, end)
        plan = tx("Add gift cards to the checkout\n\n1. Create the gift_cards table, with balance and expiry date.\n\n"
                  "2. Add the field to the payment step, and check the code as it is typed.\n\n"
                  "3. Take the balance first and charge the rest to the chosen payment method.\n\n"
                  "4. When an order is refunded, give the amount back to the same card.\n\n",
                  "Agregar tarjetas de regalo al checkout\n\n1. Crear la tabla gift_cards, con saldo y vencimiento.\n\n"
                  "2. Agregar el campo en el paso de pago y verificar el código mientras se escribe.\n\n"
                  "3. Descontar primero el saldo y cobrar el resto con el medio de pago elegido.\n\n"
                  "4. Si se devuelve una compra, reintegrar el importe a la misma tarjeta.\n\n") + tx(
                  "5. Test partial balance, expired cards, wrong codes and refunds.\n\n6. Send an email with the remaining "
                  "balance.\n\nOut of scope: selling gift cards, and cards from other shops.",
                  "5. Probar saldo parcial, tarjetas vencidas, códigos incorrectos y devoluciones.\n\n6. Mandar un correo con "
                  "el saldo que queda.\n\nQueda afuera: vender tarjetas de regalo y usar las de otras tiendas.")
        pages, proposing = screens.paginate(plan, screens.PLAN_ROWS), self.terminal(
            ("dialog", tx("Ready to code?\n❯ 1. Yes\n  2. No, keep planning", "¿Empiezo?\n❯ 1. Sí\n  2. No, seguir planificando")))
        for i in range(len(pages)):
            self.add(f"plan-{i}", screens.draw_plan(self.request("ExitPlanMode", {}), pages, i, 1),
                     {"allow": "dash", "deny": "dash", "skip": "dash", f"page:{i - 1}": f"plan-{i - 1}",
                      f"page:{i + 1}": f"plan-{i + 1}"}, proposing)
        again = row("shop", "online-shop", "working", 0)
        agents = [agent("general-purpose: " + tx("take the screenshots", "sacar las capturas"), 0),
                  agent("Explore: " + tx("review the diff", "revisar los cambios"), 0)]
        self.add("sent", screens.draw_detail(again, (suggested, ""), agents, ("Opus 5.6", 42), commands=["stop"], now=NOW,
                                             note=tx("Sent: ", "Enviado: ") + suggested),
                 {"back": "dash"}, self.terminal(ran, answered, ("claude", says), ("prompt", suggested),
                                                 ("tool", tx("2 agents working", "2 agentes trabajando"))))

    def build_questions(self, reading, ran):
        """One scene for every combination of tab and marked options."""
        def scene(step, first, second):
            return f"q-{step}-{''.join(map(str, first))}-{''.join(map(str, second))}"

        request = self.request("AskUserQuestion", {"questions": self.questions})
        choices = [[], [0], [1]], [[], [0], [1], [0, 1]]
        for step, first, second in itertools.product((0, 1), *choices):
            goto = {"tab:0": scene(0, first, second), "tab:1": scene(1, first, second), "send": "done", "skip": "dash"}
            for i in (0, 1):
                goto[f"pick:{i}"] = scene(step if first else 1, [i], second) if step == 0 else \
                    scene(1, first, sorted(set(second) ^ {i}))
            dialog = "\n".join([self.questions[step]["question"]] + [
                f"{'❯' if i == 0 else ' '} {i + 1}. {o['label']}" for i, o in enumerate(self.questions[step]["options"])])
            self.add(scene(step, first, second), screens.draw_question(request, self.questions, step, [first, second], 1),
                     goto, self.terminal(reading, ran, ("dialog", dialog)))


def spot_center(scene, action):
    spots = {s[4]: s for s in scene["spots"]}
    x0, y0, x1, y1 = next(s for a, s in spots.items() if a == action or a.startswith(action + ":"))[:4]
    return (x0 + x1) // 2, (y0 + y1) // 2


def shoot(folder, name, fragment, size):
    """Photograph the page with headless Chrome."""
    path = os.path.join(folder, name + ".png")
    with tempfile.TemporaryDirectory() as profile:
        subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                        f"--user-data-dir={profile}", f"--window-size={size}", "--virtual-time-budget=1500",
                        f"--screenshot={path}", f"file://{DOCS}/demo.html#{fragment}"],
                       check=True, capture_output=True, timeout=40)
    return path


def make_images(demos):
    folder = os.path.join(DOCS, "img")
    os.makedirs(folder, exist_ok=True)
    with tempfile.TemporaryDirectory() as frames, ThreadPoolExecutor(4) as pool:
        jobs = []
        for language, demo in demos.items():
            suffix = "" if language == "en" else "." + language
            for name, scene in STILLS.items():
                jobs.append(pool.submit(shoot, folder, name + suffix, f"{language}/{scene}/still", "560,748"))
            for i, (scene, tap) in enumerate(TOUR):
                spot = ",".join(map(str, spot_center(demo.scenes[scene], tap))) if tap else ""
                jobs.append(pool.submit(shoot, frames, f"{language}{i:02}", f"{language}/{scene}/frame/{spot}", "1200,790"))
        for job in jobs:
            job.result()
        for language in demos:
            listing = os.path.join(frames, language + ".txt")
            with open(listing, "w", encoding="utf-8") as f:
                for i, (_, tap) in enumerate(TOUR):
                    f.write(f"file '{language}{i:02}.png'\nduration {1.1 if tap else 2.0}\n")
                f.write(f"file '{language}{len(TOUR) - 1:02}.png'\n")
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-i", listing, "-vf",
                            "fps=10,scale=1000:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=64[p];[b][p]paletteuse=dither=none",
                            os.path.join(folder, "demo" + ("" if language == "en" else "." + language) + ".gif")], check=True)


def main():
    demos = {language: Demo(language) for language in i18n.LANGUAGES}
    with open(os.path.join(DOCS, "demo.template.html"), encoding="utf-8") as f:
        page = f.read()
    data = json.dumps({language: demo.scenes for language, demo in demos.items()}, ensure_ascii=False)
    with open(os.path.join(DOCS, "demo.html"), "w", encoding="utf-8") as f:
        f.write(page.replace("/*SCENES*/{}", data.replace("</", "<\\/")))
    if "--images" in sys.argv:
        make_images(demos)


if __name__ == "__main__":
    main()
