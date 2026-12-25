#!/bin/sh
# Prepares the Mac: Python environment, secrets, and the server as a login item.
# It can be run again at any time; an existing config.json is kept.
set -eu
cd "$(dirname "$0")"
umask 077
LABEL=com.josefigueredo.kindle-dashboard
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/kindle-dashboard.log"

[ "$(uname)" = Darwin ] || { echo "This only works on macOS"; exit 1; }
command -v jq >/dev/null || { echo "jq is missing: brew install jq"; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "Python 3.11 or later is needed"; exit 1; }

[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements.txt

if [ ! -e config.json ]; then
  jq --arg token "$(openssl rand -hex 24)" --arg key "$(openssl rand -hex 32)" \
    '.token = $token | .key = $key' config.example.json > config.json
  echo "Created config.json with new secrets"
fi

mkdir -p "$(dirname "$PLIST")" "$(dirname "$LOG")"
plutil -create xml1 "$PLIST"
plutil -insert Label -string "$LABEL" "$PLIST"
plutil -insert ProgramArguments -array "$PLIST"
plutil -insert ProgramArguments.0 -string "$PWD/.venv/bin/python" "$PLIST"
plutil -insert ProgramArguments.1 -string "$PWD/server.py" "$PLIST"
plutil -insert RunAtLoad -bool true "$PLIST"
plutil -insert KeepAlive -bool true "$PLIST"
plutil -insert StandardOutPath -string "$LOG" "$PLIST"
plutil -insert StandardErrorPath -string "$LOG" "$PLIST"

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
for _ in 1 2 3 4 5; do
  launchctl bootstrap "gui/$(id -u)" "$PLIST" 2>/dev/null && { echo "The server is running (log: $LOG)"; exit 0; }
  sleep 1  # the previous one may still be closing
done
echo "Could not start the server: see $LOG"
exit 1
