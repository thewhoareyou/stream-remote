#!/bin/bash
# stream-remote publish — snapshot the COMMITTED private tree into the
# public mirror (github.com/thewhoareyou/stream-remote). Public history
# is squash-release commits only: private history, identifiers, and
# work-in-progress never leave the private repo.
#
#   deploy/publish.sh "release note"   # sync + commit + push
#   deploy/publish.sh --check          # true dry run: touch nothing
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

if [ "${1:-}" = "--check" ]; then
    # rsync dry-run: list what WOULD change, write nothing, stage nothing
    rsync -a --delete --itemize-changes --dry-run \
        --exclude=LICENSE --exclude=.git --exclude=AGENTS.md \
        "$tmp/" "$PUBLIC/" |
        grep -v '^\.d' || echo "(mirror already in sync)"
    if ! git -C "$PUBLIC" diff --quiet || ! git -C "$PUBLIC" diff --cached --quiet; then
        echo "note: mirror has uncommitted changes (would be overwritten)"
    fi
    exit 0
fi

# refuse to clobber mirror-local uncommitted work
if ! git -C "$PUBLIC" diff --quiet || ! git -C "$PUBLIC" diff --cached --quiet \
   || [ -n "$(git -C "$PUBLIC" status --porcelain --untracked-files=normal \
                  -- ':!LICENSE')" ]; then
    echo "mirror has uncommitted/untracked changes — refusing to overwrite:"
    git -C "$PUBLIC" status --short | head -20
    exit 1
fi

# LICENSE + .git exist only in the public clone — --delete must skip
# both. AGENTS.md carries host-specific paths/addresses for local
# agents — private repo only, never mirrored.
rsync -a --delete --exclude=LICENSE --exclude=.git \
    --exclude=AGENTS.md "$tmp/" "$PUBLIC/"

cd "$PUBLIC"
git add -A
if git diff --cached --quiet; then
    echo "public already in sync — nothing to publish"
    exit 0
fi
git -c user.name="thewhoareyou" \
    -c user.email="33607499+thewhoareyou@users.noreply.github.com" \
    commit -q -m "${1:-stream-remote — snapshot update}"
git push -q origin main
git log --oneline -1
