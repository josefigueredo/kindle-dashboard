"""Everything the panel shows, read from the database and from Claude Code's files.

The files under <account>/sessions and <account>/.claude.json are not a documented
interface. They only add details, so an unexpected format is ignored.
"""
import glob
import json
import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime

import store

STALE = 24 * 3600  # sessions and subagents without news for a day are not shown
SORTS = ("active", "created")  # the first one is the default
LIMITS = ("five_hour", "seven_day")
PLANS = {"claude_pro": "Pro", "claude_max": "Max", "claude_team": "Team", "claude_enterprise": "Enterprise"}
# Plans that always have a 5 hour limit. It is not reported until something is used, unlike on
# Ultra, where a verified account has none, and Enterprise, where it depends on the contract.
WITH_SESSION = ("Pro", "Max", "Team")
UNEXPECTED = (OSError, ValueError, KeyError, TypeError, AttributeError)


def query(sql, args=()):
    """Rows as dictionaries; none while the database does not exist yet."""
    if not os.path.exists(store.DB):
        return []
    try:
        with closing(store.connect()) as con:
            return [dict(r) for r in con.execute(sql, args)]
    except sqlite3.OperationalError:
        return []


# --- Sessions -----------------------------------------------------------------

def registry(accounts):
    """Open terminals according to Claude Code itself: {session id: data}."""
    found = {}
    for account, _ in accounts:
        for path in glob.glob(glob.escape(account) + "/sessions/*.json"):
            try:
                with open(path, encoding="utf-8") as f:
                    data = {"startedAt": os.path.getmtime(path) * 1000, **json.load(f), "account": account}
                if data.get("kind") == "interactive" and data.get("sessionId") and store.alive(data["pid"]):
                    found[data["sessionId"]] = data
            except UNEXPECTED:
                pass
    return found


def started(data):
    """When the terminal was opened. It survives /clear, which changes the session id."""
    at = data.get("startedAt")
    return at / 1000 if isinstance(at, (int, float)) else 0


def without_hooks(sid, data):
    """A terminal that was opened before the hooks were installed."""
    since = data.get("statusUpdatedAt") or data["startedAt"]
    since = since / 1000 if isinstance(since, (int, float)) else 0
    return {"id": sid, "cwd": str(data.get("cwd") or ""), "transcript": "", "detail": "no_hooks",
            "state": "working" if data.get("status") == "busy" else "idle", "since": since, "last": since,
            "pid": data["pid"], "wait_key": "", "name": str(data.get("name") or ""),
            "account": data["account"], "started": started(data)}


def load(accounts):
    """Every open session, in the order in which the terminals were opened."""
    known = registry(accounts)
    rows = [r for r in query("SELECT * FROM sessions WHERE last>?", (time.time() - STALE,)) if store.alive(r["pid"])]
    for r in rows:
        data = known.get(r["id"], {})
        r["name"] = str(data.get("name") or "")
        r["started"] = started(data)
        r["account"] = next((a for a, _ in accounts if r["transcript"].startswith(a + "/")),
                            data.get("account") or accounts[0][0])
    seen = {r["id"] for r in rows}
    rows += [without_hooks(sid, data) for sid, data in known.items() if sid not in seen]
    return sorted(rows, key=lambda r: (r["started"], r["id"]))


def arrange(rows, agents, how):
    """"active": waiting for you, then working (even if only its subagents are), then the rest."""
    def group(r):
        if r["state"] in ("waiting", "error"):
            return 0
        return 1 if r["state"] == "working" or agents.get(r["id"]) else 2
    return sorted(rows, key=group) if how == "active" else rows


def load_agents(rows):
    """{session id: [running subagents]}, with the task that Claude gave to each one."""
    transcripts = {r["id"]: r["transcript"] for r in rows}
    result = {}
    for agent in query("SELECT * FROM agents WHERE started>? ORDER BY started", (time.time() - STALE,)):
        if agent["sid"] not in transcripts:
            continue
        task = agent_task(transcripts[agent["sid"]], agent)
        if task:
            result.setdefault(agent["sid"], []).append({**agent, "task": task})
    return result


def agent_task(transcript, agent):
    """'type: description', or None when the subagent finished without telling."""
    # The id becomes part of a path, so anything unusual is left out.
    if not transcript or not agent["id"].replace("-", "").replace("_", "").isalnum():
        return agent["type"]
    base, name = transcript[:-len(".jsonl")] + "/subagents/", f"agent-{agent['id']}.meta.json"
    path = base + name
    if not os.path.exists(path):
        path = next(iter(glob.glob(glob.escape(base) + "**/" + name, recursive=True)), "")
    try:
        with open(path, encoding="utf-8") as f:
            meta = json.load(f)
        if meta.get("finished") and os.path.getmtime(path) > agent["started"] + 2:
            return None
        return f"{agent['type']}: {meta['description']}" if meta.get("description") else agent["type"]
    except UNEXPECTED:
        return agent["type"]


def load_talk(sid):
    """(last prompt, last words of Claude), or None."""
    rows = query("SELECT prompt, says FROM talk WHERE sid=?", (sid,))
    return (rows[0]["prompt"], rows[0]["says"]) if rows else None


def load_step(sid):
    """("tool:subject", when) of the last thing done in this turn, or None."""
    rows = query("SELECT step, at FROM steps WHERE sid=?", (sid,))
    return (rows[0]["step"], rows[0]["at"]) if rows else None


def load_prompts():
    return [r["prompt"] for r in query("SELECT prompt FROM talk WHERE prompt<>''")]


def load_requests():
    """Requests whose hook is still waiting, oldest first."""
    return query("SELECT * FROM requests WHERE decision IS NULL AND beat>? ORDER BY created",
                 (time.time() - store.REQUEST_FRESH,))


# --- Usage --------------------------------------------------------------------

def load_stats():
    """{session id: (model, % of context used)}."""
    return {r["sid"]: (r["model"], None if r["ctx"] is None else round(r["ctx"]))
            for r in query("SELECT * FROM stats")}


def account_file(account):
    """What Claude Code remembers about an account."""
    path = os.path.join(account, ".claude.json")
    if not os.path.exists(path) and account == os.path.expanduser("~/.claude"):
        path = os.path.expanduser("~/.claude.json")  # where it is unless CLAUDE_CONFIG_DIR is set
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def usage_cache(account):
    return account_file(account)["cachedUsageUtilization"]


def load_plan(account):
    """Name of the subscription (a value of PLANS, or whatever Claude Code calls it), or ""."""
    try:
        data = account_file(account)["oauthAccount"]
        kind, tier = data.get("organizationType"), str(data.get("organizationRateLimitTier") or "")
        if kind == "claude_max":  # one type for two plans; Ultra was called Max 20x
            return "Ultra" if tier.endswith("_20x") else "Max"
        return PLANS.get(kind) or str(data.get("planDisplayName") or "")[:20]
    except UNEXPECTED:
        return ""


def model_limits(account):
    """[(model, %)] of the weekly limits that some plans have for a single model, once in use."""
    try:
        found = usage_cache(account)["utilization"].get("limits") or []
        return [(str(w["scope"]["model"]["display_name"])[:20], round(w["percent"])) for w in found
                if w.get("kind") == "weekly_scoped" and w["percent"] >= 1
                and datetime.fromisoformat(w["resets_at"]).timestamp() > time.time()]
    except UNEXPECTED:
        return []


def usage_time(account):
    """When /usage was last opened in this account, as a Unix time (0 if never)."""
    try:
        return usage_cache(account)["fetchedAtMs"] / 1000
    except UNEXPECTED:
        return 0


def money(amount):
    return f"{amount['currency']} {amount['amount_minor'] / 10 ** amount['exponent']:.2f}"


def cached_usage(account):
    """({kind: (kind, %, reset)}, (credits used, credit limit) or None) from the last /usage."""
    windows, credits = {}, None
    try:
        usage = usage_cache(account)["utilization"]
        for kind in LIMITS:
            w = usage.get(kind) or {}
            if w.get("resets_at") and w.get("utilization") is not None:
                windows[kind] = (kind, round(w["utilization"]), datetime.fromisoformat(w["resets_at"]).timestamp())
        spend = usage.get("spend") or {}
        used, limit = spend.get("used"), spend.get("limit")
        if spend.get("enabled") and used and (used["amount_minor"] or (limit or {}).get("amount_minor")):
            credits = (money(used), money(limit) if limit else "")
    except UNEXPECTED:
        pass
    return windows, credits


def load_limits(account):
    """Plan limits: live figures from the status line, completed with the last /usage.

    What the account reports is always shown; the plan only explains what is missing.
    """
    now = time.time()
    live = {w["kind"]: (w["kind"], round(w["pct"]), round(w["reset"] / 60) * 60)
            for w in query("SELECT * FROM windows WHERE account=? AND reset>?", (account, now))}
    cached, credits = cached_usage(account)
    cached = {k: w for k, w in cached.items() if w[2] > now and k not in live}
    merged = {**cached, **live}
    plan = load_plan(account)
    if plan in WITH_SESSION and "seven_day" in merged and "five_hour" not in merged:
        merged["five_hour"] = ("five_hour", 0, None)
    return {"plan": plan, "models": model_limits(account),
            "windows": [merged[k] for k in LIMITS if k in merged], "credits": credits,
            "measured": usage_time(account) if cached else None}


class Tokens:
    """Adds up today's tokens, reading only what is new in each transcript."""

    def __init__(self):
        self.positions, self.messages, self.day, self.owner = {}, {}, None, {}

    def scan(self, rows):
        today = datetime.now().date()
        if today != self.day:
            self.messages, self.day = {}, today
        for r in rows:
            self.owner[r["id"]] = r["account"]
            if r["transcript"]:
                folder = r["transcript"][:-len(".jsonl")]
                for path in [r["transcript"], *glob.glob(glob.escape(folder) + "/subagents/**/*.jsonl", recursive=True)]:
                    self._read(path, r["id"])

    def _read(self, path, sid):
        try:
            size, position = os.path.getsize(path), self.positions.get(path, 0)
            if size == position:
                return
            with open(path, "rb") as f:
                f.seek(position if size > position else 0)
                position = f.tell()
                for line in f:
                    if not line.endswith(b"\n"):
                        break  # still being written: read it next time
                    position += len(line)
                    if b'"usage"' in line:
                        self._add(line, sid)
            self.positions[path] = position
        except OSError:
            pass

    def _add(self, line, sid):
        try:
            record = json.loads(line)
            if record.get("type") != "assistant":
                return
            message, usage = record["message"], record["message"]["usage"]
            when = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00")).astimezone()
            if when.date() != self.day:
                return
            new = (usage.get("input_tokens") or 0) + (usage.get("cache_creation_input_tokens") or 0)
            out, cached = usage.get("output_tokens") or 0, usage.get("cache_read_input_tokens") or 0
        except UNEXPECTED:
            return
        # A message spans several lines that repeat its usage: count it once.
        old = self.messages.get(message.get("id"))
        self.messages[message.get("id")] = (old[0] if old else sid, new, max(out, old[2] if old else 0), cached)

    def totals(self, account):
        """({session id: output tokens}, (input, output, cached)) for one account."""
        per_session, total = {}, [0, 0, 0]
        for sid, new, out, cached in self.messages.values():
            if self.owner.get(sid) == account:
                per_session[sid] = per_session.get(sid, 0) + out
                total = [total[0] + new, total[1] + out, total[2] + cached]
        return per_session, tuple(total)
