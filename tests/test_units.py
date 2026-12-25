import json
import os
import tempfile
import unittest

import support  # noqa: F401  (prepares the environment)

import config
import i18n
import install_hooks
import screens
import term

RULE = "─" * 40


def request(command, **extra):
    return {"id": "r", "cwd": "/code/shop", "name": "shop", "tool": "Bash", "agent": "", "created": 0,
            "input": json.dumps({"command": command}), **extra}


class InputBox(unittest.TestCase):
    def box(self, *lines):
        return term.read_box("\n".join(["output", RULE, *lines, RULE, "footer"]))

    def test_empty_draft_and_suggestion(self):
        self.assertEqual(self.box("❯\xa0"), ("", ""))
        self.assertEqual(self.box("❯ half a", "  sentence"), ("half a sentence", ""))
        self.assertEqual(self.box("❯\xa0\x1b[0m\x1b[2mrun the tests\x1b[0m"), ("", "run the tests"))
        self.assertEqual(self.box("\x1b[38;2;2;2;2m❯\x1b[0m real"), ("real", ""))  # a colour is not "dim"

    def test_a_dialog_is_not_a_box(self):
        self.assertIsNone(term.read_box(f"{RULE}\n Allow?\n ❯ 1. Yes\n   2. No"))
        self.assertIsNone(term.read_box(f"{RULE}\n{RULE}\n Settings"))


class Language(unittest.TestCase):
    def test_guess(self):
        self.assertEqual(i18n.guess("fix the login bug and add a test for it"), "en")
        self.assertEqual(i18n.guess("agregá un botón para ver la otra cuenta"), "es")
        self.assertIsNone(i18n.guess("ok"))

    def test_votes(self):
        en, es = "please fix the parser", "quiero que hagas esto"
        self.assertEqual(i18n.choose("auto", [en, es, es], "en"), "es")
        self.assertEqual(i18n.choose("auto", [en, es], "en"), "en")
        self.assertEqual(i18n.choose("en", [es, es], "es"), "en")
        self.assertEqual(i18n.choose("auto", [es, es], "es", "en_US"), "en")   # the Kindle's own wins
        self.assertEqual(i18n.choose("auto", [es, es], "en", "fr_FR"), "es")
        self.assertEqual(i18n.choose("es", [en], "en", "en_US"), "es")


class Screens(unittest.TestCase):
    def actions(self, screen):
        return [action for _, action in screen[1]]

    def test_only_whole_requests_can_be_approved(self):
        self.assertIn("allow", self.actions(screens.draw_request(request("ls"), 1)))
        self.assertNotIn("allow", self.actions(screens.draw_request(request("ls\n" * 60), 1)))

    def test_buttons_are_inside_the_screen_and_apart(self):
        options = [{"label": f"Option {i}", "description": "words " * 30} for i in range(4)]
        questions = [{"question": "Which one? " * 20, "header": "Tab", "options": options}] * 4
        row = {"id": "a", "cwd": "/code/shop", "name": "", "state": "done", "detail": "", "since": 0}
        for screen in (screens.draw_request(request("ls"), 1), screens.draw_question(request("ls"), questions, 0, [[0]] * 4, 1),
                       screens.draw_confirm(row, "clear", 1),
                       screens.draw_detail(row, ("ask " * 400, "say " * 400), [], None, ["Continue", "Yes", "No"],
                                           "run the tests", ["compact", "rename", "clear", "exit"], neighbours=[row, row]),
                       screens.draw_plan(request("ls"), [["a"]] * 3, 1, 2), screens.draw_reader(row, [["a"]] * 3, 1),
                       screens.draw_pin(2, ""), screens.draw_alert(request("ls"), 2)):
            boxes = [box for box, _ in screen[1]]
            for i, (x0, y0, x1, y1) in enumerate(boxes):
                self.assertTrue(0 <= x0 < x1 <= 1072 and screens.BAR <= y0 < y1 <= 1448, boxes[i])
                for a0, b0, a1, b1 in boxes[:i]:
                    self.assertFalse(x0 < a1 and a0 < x1 and y0 < b1 and b0 < y1, (boxes[i], (a0, b0, a1, b1)))

    def test_disguises_become_visible(self):
        self.assertEqual(screens.visible("a\u202eb\tс\x1b"), "a\\u{202e}b\\t\\u{441}\\u{1b}")

    def test_every_image_is_unique(self):
        self.assertNotEqual(screens.draw_request(request("ls"), 1)[0], screens.draw_request(request("ls"), 1)[0])

    def test_pages_keep_every_word(self):
        text = "\n\n".join(f"paragraph {i} " + "word " * 40 for i in range(30))
        pages = screens.paginate(text, 20)
        self.assertGreater(len(pages), 1)
        self.assertTrue(all(len(p) <= 20 for p in pages))
        self.assertEqual(" ".join(" ".join(p) for p in pages).split(), text.split())

    def test_a_plan_is_approved_from_its_last_page_only(self):
        pages = [["one"], ["two"]]
        self.assertNotIn("allow", self.actions(screens.draw_plan(request("x"), pages, 0, 1)))
        self.assertIn("allow", self.actions(screens.draw_plan(request("x"), pages, 1, 1)))

    def test_long_suggestions_are_not_offered(self):
        row = {"id": "a", "cwd": "/code/shop", "name": "", "state": "done", "detail": "", "since": 0}
        short = screens.draw_detail(row, None, [], None, ["Continue"], "run the tests", ["clear"])
        long = screens.draw_detail(row, None, [], None, ["Continue"], "word " * 100, ["clear"])
        self.assertIn("say:run the tests", self.actions(short))
        self.assertEqual([a for a in self.actions(long) if a.startswith("say:")], ["say:Continue"])


class Settings(unittest.TestCase):
    def test_install_and_remove(self):
        for line in ("bash ~/line.sh", "input=$(cat); echo hi", "a | b", None):
            old = {"theme": "dark", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "mine"}]}]}}
            if line:
                old["statusLine"] = {"type": "command", "command": line}
            new = install_hooks.with_ours(old, True)
            self.assertEqual(install_hooks.with_ours(new, True), new)
            self.assertEqual(install_hooks.without_ours(new), old)

    def test_config_refuses_weak_or_public_secrets(self):
        good = {"token": "a" * 48, "key": "b" * 64}
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "config.json")
            for data, mode, ok in ((good, 0o600, True), ({**good, "pin": "0042"}, 0o600, True), ({**good, "pin": "12"}, 0o600, False),
                                    (good, 0o644, False), ({**good, "key": ""}, 0o600, False)):
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(data, f)
                os.chmod(path, mode)
                if ok:
                    self.assertEqual(config.load(path).key, good["key"])
                else:
                    self.assertRaises(SystemExit, config.load, path)


if __name__ == "__main__":
    unittest.main()
