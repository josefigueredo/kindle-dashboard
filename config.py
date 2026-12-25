"""Loads config.json, which holds the shared secrets and the accounts to show."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.environ.get("KDASH_CONFIG") or os.path.join(HERE, "config.json")
MIN_SECRET = 32  # characters


class Config:
    def __init__(self, data):
        self.port = int(os.environ.get("KDASH_PORT") or data.get("port", 8765))
        self.token, self.key = data["token"], data["key"]
        self.lang = data.get("lang", "auto")
        self.commands = bool(data.get("commands", True))
        # Quick answers offered on a free terminal; None means the built-in ones.
        self.replies = [str(r) for r in data["replies"]][:3] if data.get("replies") else None
        # Asked before answering or sending anything; "" means no PIN.
        self.pin = str(data.get("pin") or "")
        if self.pin and not (self.pin.isascii() and self.pin.isdigit() and 4 <= len(self.pin) <= 8):
            raise ValueError("pin has to be 4 to 8 digits, between quotes")
        # [(configuration folder, name on screen)]; the first one is the default.
        self.accounts = [(os.path.expanduser(a["dir"]).rstrip("/"), a["name"])
                         for a in data.get("accounts") or [{"dir": "~/.claude", "name": ""}]]
        if min(len(self.token), len(self.key)) < MIN_SECRET:
            raise ValueError(f"token and key need at least {MIN_SECRET} characters; run ./setup.sh")


def load(path=PATH):
    try:
        if os.stat(path).st_mode & 0o077:
            raise ValueError(f"{path} is readable by other users; run: chmod 600 '{path}'")
        with open(path, encoding="utf-8") as f:
            return Config(json.load(f))
    except FileNotFoundError:
        sys.exit("config.json is missing: run ./setup.sh first")
    except (ValueError, KeyError, TypeError) as e:
        sys.exit(f"config.json: {e}")
