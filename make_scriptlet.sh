#!/bin/sh
# Writes Dashboard.sh, the program for the Kindle, with this Mac's address and the secrets.
# Usage: ./make_scriptlet.sh [IP]
set -eu
cd "$(dirname "$0")"
umask 077
IP=${1:-$(ipconfig getifaddr "$(route -n get default | awk '/interface/{print $2}')")}
case "$IP" in ''|*[!0-9.]*) echo "Could not find the IP address: pass it as an argument"; exit 1 ;; esac
PORT=$(jq -r .port config.json) TOKEN=$(jq -r .token config.json) KEY=$(jq -r .key config.json)
case "$PORT$TOKEN$KEY" in *[!0-9A-Za-z]*) echo "port, token and key can only have letters and digits"; exit 1 ;; esac
sed -e "s/@IP@/$IP/" -e "s/@PORT@/$PORT/" -e "s/@TOKEN@/$TOKEN/" -e "s/@KEY@/$KEY/" Dashboard.sh.template > Dashboard.sh
echo "Dashboard.sh points to $IP:$PORT"
