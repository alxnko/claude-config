#!/usr/bin/env bash
# Submit a branch tip to the gate VM and retire every older job of that branch (queued or running).
# usage: gate-submit.sh <branch> <40-hex-sha> <p0|p1|p2|p3> [--full] [reason...]
# The host is machine-local: ~/.claude/gate.env (mode 0600, never committed) sets
#   GATE_SSH_HOST=user@host  GATE_SSH_KEY=/path/to/key  GATE_REPO_DIR=path/under/the/remote/home
set -euo pipefail
[ -f "$HOME/.claude/gate.env" ] && . "$HOME/.claude/gate.env"
: "${GATE_SSH_HOST:?set GATE_SSH_HOST in ~/.claude/gate.env}" "${GATE_SSH_KEY:?set GATE_SSH_KEY in ~/.claude/gate.env}" \
  "${GATE_REPO_DIR:?set GATE_REPO_DIR in ~/.claude/gate.env}"
branch=$1; sha=$2; prio=$3; shift 3
full=""; [ "${1:-}" = "--full" ] && { full="--full"; shift; }
reason=${*:-gate}
# ssh joins its arguments and the remote shell parses them again, so only plain characters may pass.
[[ $sha =~ ^[0-9a-f]{40}$ ]] || { echo "need the full 40-hex sha" >&2; exit 2; }
[[ $prio =~ ^p[0-3]$ ]] || { echo "priority must be p0, p1, p2 or p3" >&2; exit 2; }
[[ $branch =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ ]] || { echo "unsupported branch name" >&2; exit 2; }
[[ $GATE_REPO_DIR =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ ]] || { echo "GATE_REPO_DIR must be a plain path under the remote home" >&2; exit 2; }
ssh -i "$GATE_SSH_KEY" "$GATE_SSH_HOST" bash -s -- "$branch" "$sha" "$prio" "${full:---none}" "$(printf %s "$reason" | tr -c 'A-Za-z0-9._-' _)" "$GATE_REPO_DIR" <<'REMOTE'
set -euo pipefail
branch=$1; sha=$2; prio=$3; full=$4; reason=$5; dir=$6
[ "$full" = "--none" ] && full=""
cd ~/"$dir"
git fetch -q origin "$branch"
[ "$(git rev-parse "origin/$branch")" = "$sha" ] || { echo "origin/$branch is not $sha: push first" >&2; exit 3; }
S="$HOME/.local/bin/mise exec -- bun run ci:supervise"
$S submit "$sha" --branch "$branch" --priority "$prio" $full --reason "$reason" | tail -1
$S watch-branches "$branch" | tail -1   # supersedes (and kills) older active jobs of this branch
$S status | grep -E "^${sha:0:12}|queued|running" | cut -c1-110
REMOTE
