#!/bin/bash
# stream-remote installer — detects the host OS and delegates to the
# platform installer. Nothing here assumes a particular network,
# hostname, or session layout; those are install-time choices.
#
#   deploy/install.sh [--bridge|--agent]
#
# macOS: one personality — desktop agent (open/apps/clicks + devin CLI).
# Linux: --bridge = managed-Firefox media bridge (extension + native
#        host + dedicated profile, the Disney+/car rig);
#        --agent  = controller + task agent only (needs a Firefox with
#        -marionette you launch yourself for the VLM tier).
#        No flag = you'll be asked.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

case "$(uname -s)" in
    Darwin)
        exec "$HERE/macos/install.sh" "$@"
        ;;
    Linux)
        exec "$HERE/linux/install.sh" "$@"
        ;;
    *)
        echo "unsupported host OS: $(uname -s)" >&2
        echo "(supported: macOS, Linux)" >&2
        exit 1
        ;;
esac
