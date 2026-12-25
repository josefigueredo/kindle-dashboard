# Kindle dashboard for Claude Code

A jailbroken Kindle that shows your open Claude Code terminals and lets you answer them: approve permissions, reply to questions, and send a few commands. Looking at it costs no tokens.

[Español](README.es.md) · [Security](SECURITY.md)

![A permission request, two questions and a reply, answered from the Kindle](docs/img/demo.gif)

**Try it without a Kindle:** download [`docs/demo.html`](docs/demo.html) and open it in a browser. It is a clickable simulation, drawn by the project's own code with invented data.

| Overview | Questions | One terminal |
|---|---|---|
| ![List of terminals](docs/img/dashboard.png) | ![A question with tabs](docs/img/question.png) | ![Detail with quick replies](docs/img/terminal.png) |

This is an independent project. It is not affiliated with Anthropic or Amazon.

## What it does

- **Overview:** state, model, context and running subagents of every terminal, today's tokens, and your plan limits.
- **Two orders** for the list: by activity (waiting for you, working, the rest) or as the terminals were opened.
- **One terminal:** the last step it took, its subagents, and the whole last message in pages.
- **Permissions:** shows the whole action. You can approve it once, deny it, or leave it for the terminal.
- **Plans:** read them in pages, and approve or deny them from the last one. Later actions still ask for permission.
- **Questions:** several questions at a time, single or multiple choice.
- **Replies:** "Continue", "Yes, go ahead", "No", or the next prompt that Claude itself suggests.
- **Commands:** interrupt, compact, rename, clear and exit. The last four ask first.
- **Several accounts**, with a button to switch. Requests from any of them always come up.
- **Time and battery** of the Kindle, in place of its own status bar.
- **English and Spanish**, following the language of the Kindle, or the one you write to Claude in when the Kindle does not tell. It can also be fixed.

A request that nobody answers for 3 minutes turns into a sign that can be read from across the room.

You can always answer in the terminal instead: the first answer wins. Runs without a terminal (`claude -p`) never ask on the Kindle.

## Requirements

**Mac**
- macOS with Claude Code (tested with 2.1.358), Python 3.11 or later, and `jq`.
- [Rex](#replies-and-commands) as your terminal, only for replies and commands.

**Kindle**
- A jailbreak that can open `.sh` files from the library. Tested on a Paperwhite 3 with firmware 5.16.2.1.1. The layout is fixed at 1072 × 1448 pixels.
- Not confirmed on a real Kindle yet, only in simulated tests: plans, PIN, reading a whole message, quick replies, the 3-minute sign, and leaving with the power button.
- KOReader in `/mnt/us/koreader` (its LuaJIT reads the touch screen) and `fbink` in `/mnt/us/libkh/bin`.
- The same network as the Mac.

## Install

**1. Server.** Creates the Python environment, `config.json` with new secrets, and a login item:
```bash
./setup.sh
```

**2. Hooks.** Adds its own entries to `~/.claude/settings.json`, and leaves a backup in `backup/`:
```bash
python3 install_hooks.py
```
For another account, repeat it with `--config-dir ~/.claude-work` and add that folder to `accounts` in `config.json`. With `--no-buttons`, requests are never offered on the Kindle.

**3. Kindle.** Plug it in and run:
```bash
./make_scriptlet.sh
cp -X Dashboard.sh /Volumes/Kindle/documents/
rm -f /Volumes/Kindle/documents/._Dashboard.sh
diskutil eject /Volumes/Kindle
```
The Mac's IP address is written into `Dashboard.sh`. Reserve it in your router, or repeat this step when it changes.

**4.** Open **Dashboard** in the Kindle's library. Leave it with **Library**, or with the power button.

Terminals that were already open may say "no hooks". If a message does not fix it, close them and reopen them with `claude --resume`.

## Replies and commands

They are typed into the terminal through Rex's command line. Nothing is sent when there is unsent text in the input box or an open dialog, and there are no buttons while Claude waits for an answer.

| Button | What it does | Asks first | Uses tokens |
|---|---|---|---|
| Replies and suggestion | Types the text on the button | No | Yes |
| Interrupt | Presses Escape | No | No |
| Compact | `/compact` | Yes | Yes |
| Rename | `/rename`, with a name chosen by Claude | Yes | A few |
| Clear, Exit | `/clear`, `/exit`. Both can be undone with `/resume` | Yes | No |

Tapping the limits at the bottom of the overview opens `/usage` in a free terminal, reads the figures and closes it. It uses no tokens.

## Settings

`config.json`:

| Key | Meaning |
|---|---|
| `port` | Port of the server |
| `token`, `key` | Secrets. See [SECURITY.md](SECURITY.md) |
| `lang` | `"auto"` (the language of the Kindle), `"en"` or `"es"` |
| `commands` | `false` removes the replies and commands |
| `replies` | Up to three texts of your own, e.g. `["Continue", "Run the tests"]` |
| `pin` | Optional, 4 to 8 digits between quotes. Asked before answering or sending anything, again after 10 minutes without doing so |
| `accounts` | List of `{"dir": "~/.claude", "name": "personal"}`. The first one is the default |

Restart the server after a change. If you changed `port`, `token` or `key`, repeat step 3 too.
```bash
launchctl kickstart -k gui/$(id -u)/com.josefigueredo.kindle-dashboard
```

## Plans

The server recognizes the plan of each account and shows it next to its name.

| Plan | Limits on screen |
|---|---|
| Pro, Max, Team | 5 hours and 7 days |
| Ultra (formerly Max 20x) | 7 days. Also 5 hours while Anthropic has not verified the account |
| Enterprise | Whatever the account reports. Usage-based contracts have none |

What the account reports always wins over this table. The separate weekly limit for Fable appears once you start using it, with figures from the last `/usage`.

## How it works

```
Claude Code ── hooks, status line ──> SQLite ──> server.py ── encrypted image ──> Kindle
     ^                                               ^                              │
     ├── approve.py: permissions, questions ─────────┼──────── signed taps ─────────┘
     └── term.py: replies, commands (Rex) ───────────┘
```

The Mac draws every screen and the Kindle only displays an image, so it stays fast on old hardware. The Kindle waits on an open request and refreshes only when something changes.

| File | Role |
|---|---|
| `hook.py` | Records the state of each session. Never prints, never blocks Claude |
| `approve.py` | Offers requests on the Kindle and waits for the answer |
| `status.py` | Stores the model, context and limits sent to the status line |
| `store.py`, `sessions.py` | Database, and everything read from it and from Claude Code's files |
| `board.py`, `screens.py`, `i18n.py` | What to show and what each tap does, drawing, texts |
| `term.py` | Types into a Rex pane |
| `server.py`, `config.py` | HTTP and settings |
| `Dashboard.sh.template` | The program for the Kindle |

Permissions and questions use documented hooks. Terminal names, the figures from `/usage`, and the replies and commands depend on undocumented details of Claude Code and Rex, so an update may break them.

## Troubleshooting

| Problem | Check |
|---|---|
| "No connection to the server" | The Mac is awake, on the same network, and still has the same IP address |
| Requests do not arrive | The dashboard is open on the Kindle. After 75 seconds without news from it, requests stay in the terminal |
| No limits | Tap the bottom of the overview while a terminal of that account is free |
| The Kindle's interface does not respond after a crash | Wait 10 seconds. If it stays frozen, hold the power button to restart it |
| No replies or commands | The terminal runs in Rex and is not waiting for an answer |

The log is in `~/Library/Logs/kindle-dashboard.log`.

## Development

```bash
.venv/bin/python -m unittest discover -s tests
.venv/bin/python docs/make_demo.py --images
```
The tests use a temporary database, a simulated Kindle and a fake Rex: they do not touch your sessions. The second command rebuilds the demo and the images of this page, and needs Google Chrome and `ffmpeg`.

## Uninstall

```bash
python3 install_hooks.py --remove
launchctl bootout gui/$(id -u)/com.josefigueredo.kindle-dashboard
rm ~/Library/LaunchAgents/com.josefigueredo.kindle-dashboard.plist
```
Repeat the first line with `--config-dir` for each extra account. Close the open terminals before deleting this folder, because they keep calling the hooks. Then delete `Dashboard.sh` from the Kindle.

## License

[MIT](LICENSE)
