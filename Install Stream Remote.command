#!/bin/bash
# Double-click installer for the Mac — Finder opens this file in
# Terminal and runs it. Equivalent to typing `deploy/install.sh`.
cd "$(dirname "$0")" || {
    echo "Couldn't find the extracted stream-remote folder."
    echo "Extract the download first, then double-click this file again."
    read -r _; exit 1; }
bash deploy/install.sh
echo
echo "== finished — you can close this window =="
read -r _
