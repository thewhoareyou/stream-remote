#!/bin/bash
# stream-remote macOS — guided privacy grants (helper model).
#
# One binary holds everything: streamremote-helper. This builds it,
# starts its LaunchAgent, and asks it to pop the native macOS grant
# dialogs — you just flip its toggle in each dialog's settings pane.
set -uo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"

echo "== stream-remote permissions setup =="
echo "All grants go to ONE binary: streamremote-helper."
echo

echo "-- install/refresh helper --"
bash "$REPO/deploy/macos/install-helper.sh" || exit 1

echo
echo "-- requesting grants --"
python3 "$REPO/agent/macos_perms.py" --request
echo
echo "Two system dialogs will appear (or two Settings panes). Enable"
echo "'streamremote-helper' in Screen Recording AND Accessibility."
read -r -p "press Enter when done " _

echo
echo "-- verify --"
python3 "$REPO/agent/macos_perms.py" --check
echo
echo "All true? From the phone: Mac zone -> 'open youtube and play <x>'."
