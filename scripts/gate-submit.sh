#!/usr/bin/env bash
# Submit a branch tip to the BolBol gate VM and retire every older job of that branch (queued or running).
# usage: gate-submit.sh <branch> <40-hex-sha> <p0|p1|p2|p3> [--full] [reason...]
# The host is machine-local: put GATE_SSH_HOST=user@host and GATE_SSH_KEY=/path in ~/.claude/gate.env (never committed).
set -euo pipefail
[ -f "$HOME/.claude/gate.env" ] && . "$HOME/.claude/gate.env"
: "${GATE_SSH_HOST:?set GATE_SSH_HOST in ~/.claude/gate.env}" "${GATE_SSH_KEY:?set GATE_SSH_KEY in ~/.claude/gate.env}"
branch=$1; sha=$2; prio=$3; shift 3
full=""; [ "${1:-}" = "--full" ] && { full="--full"; shift; }
reason=${*:-gate}
[ "${#sha}" -eq 40 ] || { echo "need the full 40-hex sha" >&2; exit 2; }
ssh -i "$GATE_SSH_KEY" "$GATE_SSH_HOST" bash -s -- "$branch" "$sha" "$prio" "${full:---none}" "$(printf %s "$reason" | tr -c 'A-Za-z0-9._-' _)" <<'REMOTE'
set -euo pipefail
branch=$1; sha=$2; prio=$3; full=$4; reason=$5
[ "$full" = "--none" ] && full=""
cd ~/gate/taxi
git fetch -q origin "$branch"
[ "$(git rev-parse "origin/$branch")" = "$sha" ] || { echo "origin/$branch is not $sha: push first" >&2; exit 3; }
S="$HOME/.local/bin/mise exec -- bun run ci:supervise"
$S submit "$sha" --branch "$branch" --priority "$prio" $full --reason "$reason" | tail -1
$S watch-branches "$branch" | tail -1   # supersedes (and kills) older active jobs of this branch
$S status | grep -E "^${sha:0:12}|queued|running" | cut -c1-110
REMOTE
