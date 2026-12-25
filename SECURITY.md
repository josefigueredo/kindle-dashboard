# Security

**Whoever holds the Kindle with the dashboard open, or the secrets, can approve actions and send commands to your terminals.** By default there is no password on the Kindle. Read this before using it with an account that matters.

Setting a `pin` in `config.json` changes that: the server asks for it before any answer or command, and stops accepting it for 5 minutes after five wrong ones. Looking at the screen and leaving a request for the terminal do not need it. The position of each tap travels unencrypted, so someone who records the network traffic could work out the PIN.

## What is protected

| Threat on the local network | Protection |
|---|---|
| Reading the screens | Images are encrypted with AES-256-CBC |
| Forging a tap | Taps are signed with HMAC-SHA256 |
| Replaying a tap | A tap is bound to the SHA-256 of the exact image that was on screen. Images with buttons that answer or send something are unique and work once |
| Altering an image | A changed image has another hash, so the server rejects its taps |
| Approving something you did not see | Only whole requests can be approved, and plans only from their last page. Longer requests have to be reviewed in the terminal |
| Disguised commands | Control characters, bidirectional marks and look-alike letters are shown as codes |
| Access from outside | Connections from public addresses are refused, and connections are limited in number and in time |

An approval covers that single action, never "always allow". The Kindle cannot send free text: only the buttons on screen, whose text lives on the server. Claude's suggestions that start with `/` or `!` are never offered, because they would run directly.

If the Kindle, the server or a hook fails, there is no answer and Claude Code's own dialog stays in charge.

## What is not protected

- **Physical access.** `Dashboard.sh` holds the secrets in plain text, and anyone who plugs the Kindle in can read it.
- **The token.** It travels in clear text over HTTP. It only allows downloading the encrypted image and making the server believe that a Kindle is watching. Approving needs the other secret, `key`, which is never sent.
- **Metadata.** Someone on the network can see when the screen changes and roughly how much is on it.
- **Availability.** Someone on the network can keep the server busy. Requests can still be answered in the terminal.
- **Your user account on the Mac.** Any program running as you can read `config.json`.

Use it only on a network you trust, and do not forward the port to the internet.

## What is stored

In `data/`, unencrypted and readable only by your user: the last prompt (up to 1500 characters) and the last message (up to 20,000) of each terminal, the last step it took, and pending requests. They are deleted when the session ends, or within about an hour if the terminal was killed while the server is running. `backup/` holds copies of your `settings.json`.

For a work account, check first that your company allows this.

## If the Kindle is lost or a secret leaks

Change both secrets and restart the server. The old ones stop working at once.
```bash
(umask 077; jq --arg t "$(openssl rand -hex 24)" --arg k "$(openssl rand -hex 32)" '.token=$t | .key=$k' config.json > config.new && mv config.new config.json)
launchctl kickstart -k gui/$(id -u)/com.josefigueredo.kindle-dashboard
```
Then run `./make_scriptlet.sh` and copy `Dashboard.sh` to the Kindle again.

## Reporting a problem

Please use a private security advisory on GitHub (Security → Report a vulnerability) instead of a public issue.
