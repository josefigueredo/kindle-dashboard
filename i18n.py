"""English and Spanish texts, and the guess of which one to use."""
import re
import subprocess

LANGUAGES = ("en", "es")
_lang = "en"

DAYS = (("Monday", "lunes"), ("Tuesday", "martes"), ("Wednesday", "miércoles"), ("Thursday", "jueves"),
        ("Friday", "viernes"), ("Saturday", "sábado"), ("Sunday", "domingo"))
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()

STATES = {"waiting": ("NEEDS YOU", "TE ESPERA"), "error": ("ERROR", "ERROR"), "done": ("Done", "Terminó"),
          "working": ("Working", "Trabajando"), "idle": ("Open", "Abierta")}

# Codes that the hooks store in sessions.detail, before the optional ":argument".
DETAILS = {"permission": ("permission", "permiso"), "question": ("question", "pregunta"), "plan": ("plan", "plan"),
           "no_hooks": ("no hooks", "sin hooks")}
ERRORS = {"rate_limit": ("usage limit", "límite de uso"), "server_error": ("server error", "error del servidor"),
          "authentication_failed": ("login needed", "hay que iniciar sesión"),
          "billing_error": ("billing problem", "problema de facturación"),
          "max_output_tokens": ("response too long", "respuesta demasiado larga")}

# Very common words are enough to tell the two languages apart.
WORDS = {
    "en": set("the an of to in for with is are this that it and or but how what when where can you i my your please "
              "do does be on at from have has was want need should could would make add fix".split()),
    "es": set("el los las una que de del en por para con como pero esta este hay sí más qué cómo donde cuando y o lo "
              "se le me mi tu su al es son hacer hacé podés puedo quiero tenes tengo ya".split()),
}


def language():
    return _lang


def set_language(code):
    global _lang
    _lang = code


def tx(en, es):
    """Pick the text for the current language."""
    return es if _lang == "es" else en


# What finishing each tool is called; %s is a file, a description or a program.
STEPS = {"Edit": ("Edited %s", "Editó %s"), "Write": ("Wrote %s", "Escribió %s"), "Read": ("Read %s", "Leyó %s"),
         "NotebookEdit": ("Edited %s", "Editó %s"), "Bash": ("Ran: %s", "Corrió: %s"),
         "Grep": ("Searched the code", "Buscó en el código"), "Glob": ("Searched for files", "Buscó archivos"),
         "WebFetch": ("Read a web page", "Leyó una página web"), "WebSearch": ("Searched the web", "Buscó en la web"),
         "Agent": ("Launched a subagent: %s", "Lanzó un subagente: %s")}


def describe_step(step):
    tool, _, subject = step.partition(":")
    text = tx(*STEPS[tool]) if tool in STEPS else tx("Used ", "Usó ") + tool.rpartition("__")[2]
    return text.replace("%s", subject).rstrip(": ")


def describe(detail):
    """Text for a sessions.detail code."""
    code, _, arg = detail.partition(":")
    if code == "error":
        return tx(*ERRORS[arg]) if arg in ERRORS else arg
    text = tx(*DETAILS[code]) if code in DETAILS else code
    return f"{text}: {arg}" if arg else text


def day(moment, short=False):
    name = tx(*DAYS[moment.weekday()])
    name = name[:3] if short else name
    return tx(f"{name}, {MONTHS[moment.month - 1]} {moment.day}", f"{name} {moment.day}/{moment.month}")


def quantity(n):
    if n >= 999_500:
        return tx(f"{n / 1e6:.1f}M", f"{n / 1e6:.1f} M".replace(".", ","))
    return f"{n / 1e3:.0f}" + tx("k", " k") if n >= 1000 else str(n)


def guess(text):
    """'en', 'es', or None when it is not clear."""
    text = text.lower()
    words = re.findall(r"[a-záéíóúñü]+", text)
    en, es = (sum(w in WORDS[code] for w in words) for code in LANGUAGES)
    es += 2 * len(re.findall(r"[ñ¿¡áéíóú]", text))
    if en >= 2 and en > 1.5 * es:
        return "en"
    return "es" if es >= 2 and es > 1.5 * en else None


def system_language():
    try:
        out = subprocess.run(["/usr/bin/defaults", "read", "-g", "AppleLanguages"],
                             capture_output=True, text=True, timeout=3).stdout
        return next(iter(re.findall(r"\b(en|es)\b", out)), "en")
    except (OSError, subprocess.SubprocessError):
        return "en"


def choose(setting, prompts, current, device=""):
    """The setting wins, then the language of the Kindle (such as "en_US").

    For a Kindle in another language, every terminal votes with its last prompt; a tie keeps the current one.
    """
    for wanted in (setting, device[:2].lower()):
        if wanted in LANGUAGES:
            return wanted
    votes = [guess(p) for p in prompts]
    en, es = votes.count("en"), votes.count("es")
    if en != es:
        return "en" if en > es else "es"
    return current if current in LANGUAGES else system_language()
