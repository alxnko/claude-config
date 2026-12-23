#!/usr/bin/env bash
# Run a local bash script as root on another machine.
#   remote-sudo.sh HOST SCRIPT [PASSWORD_FILE]     (no file: the host has passwordless sudo)
# Works whatever the remote login shell is (fish included): the script is copied first and run
# with bash, and the password travels only on stdin. A rejected password is never retried,
# because repeated failures lock the account.
set -euo pipefail
host=$1 script=$2 pwfile=${3:-}
sudo_cmd=${REMOTE_SUDO:-sudo}   # override only for testing
ssh_() { ssh -o BatchMode=yes -o ServerAliveInterval=30 "$host" "$@"; }
password() { if [ -n "$pwfile" ]; then tr -d '\r\n' < "$pwfile"; echo; fi; }

[ -z "$pwfile" ] || [ -s "$pwfile" ] || { echo "password file is missing or empty; not contacting sudo" >&2; exit 2; }
remote=$(ssh_ mktemp)
trap 'ssh_ "rm -f $remote"' EXIT
ssh_ "cat > $remote" < "$script"
password | ssh_ "$sudo_cmd -S -k -p '' true" || { echo "sudo rejected the password; not retrying" >&2; exit 1; }
password | ssh_ "$sudo_cmd -S -k -p '' bash -c 'bash $remote </dev/null'"
