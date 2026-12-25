"""The whole trip: hook, server, a Kindle that decrypts and signs, and back to the hook."""
import hashlib
import hmac
import io
import os
import subprocess
import threading
import unittest
import unittest.mock
import urllib.error
import urllib.request

import support
from support import PERSONAL, WORK, decision, fire, start_approve, until

from PIL import Image

import config
import sessions
import term
from board import Board
from server import Server

QUESTIONS = [
    {"question": "Which color?", "header": "Color", "options": [{"label": "Red"}, {"label": "Blue"}]},
    {"question": "Which fruits?", "header": "Fruits", "multiSelect": True,
     "options": [{"label": "Pear"}, {"label": "Fig"}, {"label": "Plum"}]}]


class Kindle:
    """What the scriptlet does, in Python. It learns the buttons from the board."""

    def __init__(self, url, board):
        self.url, self.board = url, board

    def look(self):
        with urllib.request.urlopen(f"{self.url}/v2/panel?touch=1&token={support.SETTINGS['token']}", timeout=20) as r:
            box, self.view = r.read(), r.headers["X-View"]
        image = subprocess.run(["/usr/bin/openssl", "enc", "-d", "-aes-256-cbc", "-md", "sha256", "-pass",
                                "pass:" + support.SETTINGS["key"]], input=box, capture_output=True, check=True).stdout
        self.size, self.sha = Image.open(io.BytesIO(image)).size, hashlib.sha256(image).hexdigest()
        return dict((action, box) for box, action in self.board.images.get(self.sha, (None, []))[1])

    def wait_for(self, action):
        """Look until a button is on screen, and return its area."""
        area = until(lambda: self.look().get(action))
        if not area:
            raise AssertionError(f"{action} is not on screen: {list(self.look())}")
        return area

    def post(self, at, sha=None, key=support.SETTINGS["key"]):
        sha = sha or self.sha
        signature = hmac.new(key.encode(), f"{at}|{sha}".encode(), hashlib.sha256).hexdigest()
        try:
            data = f"sha={sha}&at={at}&sig={signature}".encode()
            return urllib.request.urlopen(f"{self.url}/v2/answer", data, timeout=10).status
        except urllib.error.HTTPError as e:
            return e.code

    def tap(self, action):
        x0, y0, x1, y1 = self.wait_for(action)
        x, y = (x0 + x1) // 2, (y0 + y1) // 2
        return self.post(f"{x},{y},{x},{y}")


class Trip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.board = Board(config.Config(support.SETTINGS))
        term._panes[os.getpid()] = support.PANE
        cls.server = Server(("127.0.0.1", 0), cls.board.config, cls.board)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        threading.Thread(target=cls.board.loop, daemon=True).start()
        cls.kindle = Kindle(f"http://127.0.0.1:{cls.server.server_port}", cls.board)
        fire("UserPromptSubmit", "s1", prompt="hi")
        fire("Stop", "s1", last_assistant_message="Shall I?")
        fire("UserPromptSubmit", "w1", WORK, prompt="hi")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        for path in (support.REX_LOG, support.REX_BOX):
            if os.path.exists(path):
                os.remove(path)
        self.board._navigate("account", PERSONAL)
        self.board.note = self.board.confirm = None
        self.board.wake.set()
        self.kindle.wait_for("open:s1")

    def typed(self):
        if not os.path.exists(support.REX_LOG):
            return []
        with open(support.REX_LOG, encoding="utf-8") as f:
            return f.read().splitlines()

    def test_access(self):
        self.assertEqual(self.kindle.size, (1072, 1448))
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(self.kindle.url + "/v2/panel?token=wrong", timeout=5)
        self.assertEqual(e.exception.code, 403)
        self.assertEqual(self.kindle.post("1,1,1,1", key="x"), 403)
        self.assertEqual(self.kindle.post("nonsense"), 400)
        self.assertEqual(self.kindle.post("1,1,1,1", sha="0" * 64), 409)
        self.assertEqual(self.kindle.post("5,5,5,5"), 204)

    def test_approve_once(self):
        for answer, behavior in (("allow", "allow"), ("deny", "deny")):
            process = start_approve("Bash", {"command": "ls"})
            x0, y0, x1, y1 = self.kindle.wait_for(answer)
            self.assertEqual(self.kindle.view, "ask")
            self.assertEqual(self.kindle.post(f"60,{y0 + 5},{x1 - 5 if answer == 'allow' else 1000},{y0 + 5}"), 204)  # a drag
            at = f"{x0 + 9},{y0 + 9},{x0 + 9},{y0 + 9}"
            sha = self.kindle.sha
            self.assertEqual(self.kindle.post(at), 200)
            self.assertEqual(decision(process)["behavior"], behavior)
            self.assertEqual(self.kindle.post(at, sha), 409)  # replayed

    def test_runs_without_a_terminal_are_left_alone(self):
        fire("UserPromptSubmit", prompt="hi")
        self.kindle.look()  # someone is watching
        with unittest.mock.patch.dict(os.environ, CLAUDE_CODE_ENTRYPOINT="sdk-cli"):
            process = start_approve("Bash", {"command": "ls"})
            self.assertEqual(process.wait(timeout=5), 0)
        self.assertEqual(process.stdout.read(), "")
        process.stdout.close()
        self.assertEqual(sessions.load_requests(), [])
        self.assertEqual(sessions.query("SELECT state FROM sessions WHERE id='s1'")[0]["state"], "working")

    def test_answering_in_the_terminal_wins(self):
        process = start_approve("Bash", {"command": "ls"})
        self.kindle.wait_for("allow")
        fire("PostToolUse", tool_name="Bash", tool_input={"command": "ls"})
        self.assertIsNone(decision(process))

    def test_questions(self):
        process = start_approve("AskUserQuestion", {"questions": QUESTIONS})
        self.assertEqual(self.kindle.tap("pick:1"), 200)       # moves on to the second question
        self.assertEqual(self.kindle.tap("pick:2"), 200)
        self.kindle.wait_for("send")
        self.assertEqual(self.kindle.tap("pick:0"), 200)
        self.assertEqual(self.kindle.tap("send"), 200)
        answer = decision(process)
        self.assertEqual(answer["updatedInput"]["answers"], {"Which color?": "Blue", "Which fruits?": "Pear, Plum"})
        self.assertEqual(answer["updatedInput"]["questions"], QUESTIONS)

    def test_plans(self):
        plan = "\n\n".join(f"Step {i}: " + "words " * 30 for i in range(12))
        for answer in ("allow", "deny"):
            process = start_approve("ExitPlanMode", {"plan": plan, "planFilePath": "/x.md"})
            self.kindle.wait_for("page:1")
            page = 1
            while answer not in self.kindle.look():
                self.assertEqual(self.kindle.tap(f"page:{page}"), 200)
                page += 1
                until(lambda: f"page:{page}" in self.kindle.look() or answer in self.kindle.look())
            self.assertEqual(self.kindle.tap(answer), 200)
            result = decision(process)
            self.assertEqual(result["behavior"], answer)
            if answer == "allow":
                self.assertEqual(result["updatedInput"], {"plan": plan, "planFilePath": "/x.md"})

    def test_a_plan_without_text_stays_in_the_terminal(self):
        self.assertIsNone(decision(start_approve("ExitPlanMode", {})))

    def test_forgotten_requests_turn_into_a_sign(self):
        process = start_approve("Bash", {"command": "ls"})
        self.kindle.wait_for("allow")
        self.board.attended = (self.board.attended[0], 0)
        self.assertEqual(self.kindle.tap("look"), 200)
        self.assertEqual(self.kindle.tap("deny"), 200)
        self.assertEqual(decision(process)["behavior"], "deny")

    def test_pin(self):
        self.board.config.pin, self.board.unlocked_at = "1230", 0
        try:
            process = start_approve("Bash", {"command": "ls"})
            self.kindle.tap("allow")
            for digit in "9999":
                self.kindle.tap("pin:" + digit)
            self.assertEqual(self.board.pin_failures, 1)
            self.assertIsNone(process.poll())
            for digit in "1230":
                self.kindle.tap("pin:" + digit)
            self.assertEqual(self.kindle.tap("allow"), 200)    # the answer is given again
            self.assertEqual(decision(process)["behavior"], "allow")
            self.board.unlocked_at = 0
            fire("Stop", "s1", last_assistant_message="ok")
            self.kindle.tap("open:s1")                          # looking does not need it
            self.kindle.tap("cmd:clear")
            for _ in range(5):
                for digit in "0000":
                    self.kindle.tap("pin:" + digit)
            for digit in "1230":
                self.kindle.tap("pin:" + digit)
            self.assertEqual(self.board.unlocked_at, 0)         # blocked after five wrong ones
            self.kindle.tap("pin:cancel")
        finally:
            self.board.config.pin, self.board.pin, self.board.pin_blocked_until = "", None, 0

    def test_order(self):
        rows = [{"id": i, "state": s} for i, s in (("a", "idle"), ("b", "done"), ("c", "working"), ("d", "waiting"))]
        ids = lambda how: "".join(r["id"] for r in sessions.arrange(rows, {"b": ["subagent"]}, how))
        self.assertEqual((ids("active"), ids("created")), ("dbca", "abcd"))
        self.assertEqual(self.kindle.tap("sort"), 200)
        self.assertEqual(self.board.sort, "created")
        self.kindle.wait_for("sort")
        self.kindle.tap("sort")

    def test_leaving(self):
        self.board.device_language("none")
        self.assertEqual(self.kindle.tap("leave"), 205)
        self.assertIsNone(decision(start_approve("Bash", {"command": "ls"})))  # nobody is watching any more
        fire("PostToolUse", tool_name="Bash", tool_input={"command": "ls"})

    def test_reading_and_neighbours(self):
        fire("UserPromptSubmit", "s2", prompt="hi")
        fire("Stop", "s1", last_assistant_message="\n".join(f"line {i}" for i in range(60)))
        self.kindle.tap("open:s1")
        self.kindle.tap("read:0")
        self.kindle.tap("read:1")
        self.kindle.wait_for("read:2")
        self.kindle.tap("open:s1")
        self.kindle.wait_for("read:0")
        self.kindle.tap("open:s2")
        self.kindle.wait_for("cmd:stop")
        fire("SessionEnd", "s2")

    def test_strange_questions_stay_in_the_terminal(self):
        self.assertIsNone(decision(start_approve("AskUserQuestion", {"questions": "?"})))

    def test_accounts(self):
        self.assertNotIn("open:w1", self.kindle.look())
        self.assertEqual(self.kindle.tap("account:" + WORK), 200)
        self.kindle.wait_for("open:w1")

    def test_commands(self):
        fire("Stop", "s1", last_assistant_message="Shall I?")
        self.kindle.tap("open:s1")
        self.assertEqual(self.kindle.tap("say:Yes, go ahead"), 200)
        self.assertTrue(until(lambda: self.typed() == ["send Yes, go ahead", "key enter"]), self.typed())
        self.kindle.tap("cmd:clear")
        self.kindle.wait_for("yes:clear")
        self.assertEqual(len(self.typed()), 2)                 # asks first
        self.kindle.tap("no")
        self.kindle.tap("cmd:clear")
        self.kindle.tap("yes:clear")
        self.assertTrue(until(lambda: self.typed()[2:] == ["send /clear", "key enter"]), self.typed())

    def test_never_types_over_a_draft_or_a_dialog(self):
        for path in (support.REX_BOX, support.REX_BOX + ".dialog"):
            with open(path, "w", encoding="utf-8") as f:
                f.write("a draft")
            with self.assertRaises(term.Refused):
                term.send(os.getpid(), "/clear")
            os.remove(path)
        self.assertEqual(self.typed(), [])


if __name__ == "__main__":
    unittest.main()
