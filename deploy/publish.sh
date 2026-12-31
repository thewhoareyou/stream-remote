#!/bin/bash
# stream-remote publish — snapshot the COMMITTED private tree into the
# public mirror (github.com/thewhoareyou/stream-remote). Public history
# is squash-release commits only: private history, identifiers, and
# work-in-progress never leave the private repo.
#
#   deploy/publish.sh "release note"   # sync + commit + push
#   deploy/publish.sh --check          # dry run: show what would change
set -euo pipefail
PRIVATE="$(cd "$(dirname "$0")/.." && pwd)"
PUBLIC="${STREAM_REMOTE_PUBLIC:-$HOME/Code/stream-remote-public}"

[ -d "$PUBLIC/.git" ] || {
    echo "public clone missing: $PUBLIC"
    echo "  git clone https://github.com/thewhoareyou/stream-remote \"$PUBLIC\""
    exit 1; }

# exact committed tree — never uncommitted or untracked files
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
git -C "$PRIVATE" archive HEAD | tar -x -C "$tmp"

# LICENSE + .git exist only in the public clone — --delete must skip both
rsync -a --delete --exclude=LICENSE --exclude=.git "$tmp/" "$PUBLIC/"

cd "$PUBLIC"
git add -A
if [ "${1:-}" = "--check" ]; then
    git status --short
    echo "(dry run — nothing committed)"
    exit 0
fi
if git diff --cached --quiet; then
    echo "public already in sync — nothing to publish"
    exit 0
fi
git -c user.name="thewhoareyou" \
    -c user.email="33607499+thewhoareyou@users.noreply.github.com" \
    commit -q -m "${1:-stream-remote — snapshot update}"
git push -q origin main
git log --oneline -1
