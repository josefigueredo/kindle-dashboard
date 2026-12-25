import json
import os
import subprocess
import sys
import unittest
from contextlib import closing

import support
from support import event, fire

import sessions
import status
import store

ACCOUNTS = [(support.PERSONAL, "personal"), (support.WORK, "work")]


def state(sid="s1"):
    rows = sessions.query("SELECT state, detail FROM sessions WHERE id=?", (sid,))
    return (rows[0]["state"], rows[0]["detail"]) if rows else None


class Hooks(unittest.TestCase):
    def setUp(self):
        with closing(store.connect()) as con:
            store.forget(con, "s1")

    def test_a_turn(self):
        fire("SessionStart")
        self.assertEqual(state(), ("idle", ""))
        fire("UserPromptSubmit", prompt="hello")
        self.assertEqual(state(), ("working", ""))
        fire("Stop", last_assistant_message="bye")
        self.assertEqual(state(), ("done", ""))
        self.assertEqual(sessions.load_talk("s1"), ("hello", "bye"))
        fire("SessionEnd")
        self.assertIsNone(state())
        self.assertIsNone(sessions.load_talk("s1"))

    def test_waiting_ends_only_with_the_same_call(self):
        fire("PermissionRequest", tool_name="Bash", tool_input={"command": "ls"})
        self.assertEqual(state(), ("waiting", "permission:Bash"))
        fire("PostToolUse", tool_name="Read", agent_id="a1")
        self.assertEqual(state()[0], "waiting")
        fire("PostToolUse", tool_name="Bash")
        self.assertEqual(state()[0], "working")

    def test_questions_plans_and_errors(self):
        fire("PreToolUse", tool_name="AskUserQuestion", tool_input={"questions": [{"question": "Why?"}]})
        self.assertEqual(state(), ("waiting", "question"))
        self.assertEqual(sessions.load_talk("s1")[1], "Why?")
        fire("PreToolUse", tool_name="ExitPlanMode")
        self.assertEqual(state(), ("waiting", "plan"))
        fire("StopFailure", error="rate_limit")
        self.assertEqual(state(), ("error", "error:rate_limit"))

    def test_internal_prompts_are_not_shown(self):
        fire("UserPromptSubmit", prompt="mine")
        fire("UserPromptSubmit", prompt="<task-notification>done")
        self.assertEqual(sessions.load_talk("s1")[0], "mine")

    def test_last_step_keeps_no_command(self):
        fire("PostToolUse", tool_name="Edit", tool_input={"file_path": "/code/shop/cart.py"})
        self.assertEqual(sessions.load_step("s1")[0], "Edit:cart.py")
        fire("PostToolUse", tool_name="Bash", tool_input={"command": "curl -H 'token: secret' x"})
        self.assertEqual(sessions.load_step("s1")[0], "Bash:curl")
        fire("PostToolUse", tool_name="Read", agent_id="a1", tool_input={"file_path": "/other"})
        self.assertEqual(sessions.load_step("s1")[0], "Bash:curl")
        fire("UserPromptSubmit", prompt="next")
        self.assertIsNone(sessions.load_step("s1"))

    def test_subagents(self):
        fire("UserPromptSubmit", prompt="go")
        for agent in ("a1", "a2", "../../etc"):
            fire("SubagentStart", agent_id=agent, agent_type="Explore")
        folder = f"{support.PERSONAL}/projects/p/s1/subagents"
        os.makedirs(folder, exist_ok=True)
        with open(f"{folder}/agent-a1.meta.json", "w", encoding="utf-8") as f:
            json.dump({"description": "read the docs"}, f)
        found = sessions.load_agents(sessions.load(ACCOUNTS))["s1"]
        self.assertEqual([a["task"] for a in found], ["Explore: read the docs", "Explore", "Explore"])
        fire("SubagentStop", agent_id="a1")
        self.assertEqual(len(sessions.load_agents(sessions.load(ACCOUNTS))["s1"]), 2)
        fire("Stop", background_tasks=[{"type": "subagent"}])
        self.assertEqual(len(sessions.load_agents(sessions.load(ACCOUNTS))["s1"]), 2)
        fire("Stop", background_tasks=[])
        self.assertEqual(sessions.load_agents(sessions.load(ACCOUNTS)), {})

    def test_purge_forgets_dead_terminals(self):
        import hook
        hook.handle(event("UserPromptSubmit", prompt="secret"), pid=999999)
        with closing(store.connect()) as con:
            store.purge(con)
        self.assertIsNone(state())
        self.assertIsNone(sessions.load_talk("s1"))

    def test_scripts_stay_silent_with_broken_input(self):
        for script in ("hook.py", "approve.py", "status.py"):
            done = subprocess.run([sys.executable, "-I", "-S", os.path.join(support.ROOT, script)],
                                  input="{broken", capture_output=True, text=True, env=os.environ)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""), script)

    def test_database_is_private(self):
        self.assertEqual(os.stat(store.DB).st_mode & 0o077, 0)
        self.assertEqual(os.stat(os.path.dirname(store.DB)).st_mode & 0o077, 0)


class Limits(unittest.TestCase):
    def test_an_idle_terminal_does_not_lower_the_figure(self):
        with closing(store.connect()) as con:
            def save(pct, reset, now):
                status.save_limit(con, "x", "five_hour", {"used_percentage": pct, "resets_at": reset}, now)
                return con.execute("SELECT pct FROM windows WHERE account='x'").fetchone()[0]
            self.assertEqual(save(40, 10_000, 0), 40)
            self.assertEqual(save(35, 10_000, 10), 40)       # repeated by an idle terminal
            self.assertEqual(save(35, 10_000, 1_000), 35)    # believable after a while
            self.assertEqual(save(2, 28_000, 1_010), 2)      # a new window starts over
            self.assertEqual(save(90, 10_000, 1_020), 2)     # the previous window is history

    def test_unfamiliar_usage_files_are_ignored(self):
        path = f"{support.WORK}/.claude.json"
        for content in ("{broken", "[]", '{"cachedUsageUtilization": null}',
                        '{"cachedUsageUtilization": {"utilization": {"spend": {"enabled": true, "used": 5}}}}'):
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            self.assertEqual(sessions.load_limits(support.WORK),
                             {"plan": "", "models": [], "windows": [], "credits": None, "measured": None})
        os.remove(path)


    def test_plans(self):
        path, week = f"{support.WORK}/.claude.json", "2999-01-01T00:00:00+00:00"
        def limits(kind, tier="", **windows):
            usage = {k: {"utilization": v, "resets_at": week} for k, v in windows.items()}
            usage["limits"] = [{"kind": "weekly_scoped", "percent": 12, "resets_at": week,
                                "scope": {"model": {"display_name": "Fable"}}}]
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"oauthAccount": {"organizationType": kind, "organizationRateLimitTier": tier},
                           "cachedUsageUtilization": {"fetchedAtMs": 1000, "utilization": usage}}, f)
            found = sessions.load_limits(support.WORK)
            return found["plan"], [w[0] for w in found["windows"]]
        both, week_only = ["five_hour", "seven_day"], ["seven_day"]
        self.assertEqual(limits("claude_max", "default_claude_max_20x", seven_day=30), ("Ultra", week_only))
        self.assertEqual(limits("claude_max", "default_claude_max_20x", seven_day=30, five_hour=5), ("Ultra", both))
        self.assertEqual(limits("claude_max", "default_claude_max_5x", seven_day=30), ("Max", both))
        self.assertEqual(limits("claude_pro", seven_day=30), ("Pro", both))
        self.assertEqual(limits("claude_team", "default_raven", seven_day=30), ("Team", both))
        self.assertEqual(limits("claude_enterprise"), ("Enterprise", []))
        self.assertEqual(limits("something_new", seven_day=30), ("", week_only))
        self.assertEqual(sessions.load_limits(support.WORK)["models"], [("Fable", 12)])
        os.remove(path)


if __name__ == "__main__":
    unittest.main()
