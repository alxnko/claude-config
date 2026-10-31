#!/usr/bin/env python3
"""Additively merge this repo's settings.portable.json into $HOME/.claude/settings.json.

Never weakens local security: nothing local is removed or rewritten.
- hooks: per event, local groups kept; portable hooks added when their identity
  (event, matcher, command) is not already present. Portable hooks whose program
  is missing here are skipped with a warning.
- autoMode.soft_deny / autoMode.environment, permissions.allow/deny/ask: lists
  only grow (local entries first). Other autoMode/permissions keys: local wins.
- other top-level keys: when local and portable are both dicts (enabledPlugins,
  extraKnownMarketplaces, modelSettings, sandbox, statusLine...), merged key by
  key, recursively, LOCAL wins on conflicts and portable only adds missing keys.
  Scalars and lists: portable wins.
- env: portable wins per key.
- RETIRED_HOOKS is the ONLY removal path: matching hooks are removed from local
  settings with a printed notice (empty groups/events are dropped).
Idempotent: if nothing changes, nothing is written and no backup is made.
Writes only $HOME/.claude/settings.json and one backup next to it."""
import json, os, shlex, shutil, sys, time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HOME = os.environ.get("HOME") or str(Path.home())
TARGET = Path(HOME) / ".claude" / "settings.json"


# (event, command substring, reason) -- matching LOCAL hooks are removed on install.
# When you change or remove a portable hook, add its OLD form here.
RETIRED_HOOKS = [
    ("PostCompact", "caveman-proxy",
     "emits hookSpecificOutput.hookEventName 'PostCompact', which Claude Code 2.1.316 "
     "rejects ('Hook JSON output validation failed') on every compaction"),
]


def retire_hooks(hooks: dict, removed: list) -> dict:
    out = {}
    for event, groups in hooks.items():
        kept = []
        for g in groups:
            hs = []
            for h in g.get("hooks", []):
                cmd = h.get("command", "")
                hit = [r for e, sub, r in RETIRED_HOOKS if e == event and sub in cmd]
                if hit:
                    removed.append((event, cmd, hit[0]))
                else:
                    hs.append(h)
            if hs:
                kept.append({**g, "hooks": hs})
            elif not g.get("hooks"):
                kept.append(g)  # group that was already empty: not ours to touch
        if kept:
            out[event] = kept
    return out


def hook_id(event: str, matcher, h: dict) -> tuple:
    h = dict(h)
    if isinstance(h.get("command"), str):
        h["command"] = h["command"].replace("$HOME", HOME)
    return (event, matcher, json.dumps(h, sort_keys=True))


def deep_merge(local: dict, portable: dict) -> dict:
    out = dict(local)
    for k, v in portable.items():
        if k not in out:
            out[k] = v
        elif isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = deep_merge(out[k], v)
    return out


def program_exists(cmd: str) -> bool:
    try:
        prog = shlex.split(cmd)[0]
    except (ValueError, IndexError):
        return False
    return os.path.exists(prog) if "/" in prog else shutil.which(prog) is not None


def union(local: list, extra: list) -> list:
    out = list(local)
    for x in extra:
        if x not in out:
            out.append(x)
    return out


def merge_hooks(local: dict, portable: dict, skipped: list) -> dict:
    out = {e: list(gs) for e, gs in local.items()}
    for event, groups in portable.items():
        have = {hook_id(event, g.get("matcher"), h)
                for g in out.get(event, []) for h in g.get("hooks", [])}
        for g in groups:
            new = []
            for h in g.get("hooks", []):
                if h.get("type", "command") == "command" and not program_exists(h.get("command", "")):
                    skipped.append((event, h.get("command", "")))
                    continue
                key = hook_id(event, g.get("matcher"), h)
                if key in have:
                    continue
                have.add(key)
                new.append(h)
            if new:
                out.setdefault(event, []).append({**g, "hooks": new})
    return out


def merge(local: dict, portable: dict, skipped: list) -> dict:
    merged = {**local, **portable}
    special = {"hooks", "autoMode", "permissions", "env"}
    for k in portable:
        if k not in special and isinstance(local.get(k), dict) and isinstance(portable[k], dict):
            merged[k] = deep_merge(local[k], portable[k])
    merged["env"] = {**local.get("env", {}), **portable.get("env", {})}
    if not merged["env"]:
        merged.pop("env")
    if "hooks" in local or "hooks" in portable:
        merged["hooks"] = merge_hooks(local.get("hooks", {}), portable.get("hooks", {}), skipped)
    if "autoMode" in local or "autoMode" in portable:
        la, pa = local.get("autoMode", {}), portable.get("autoMode", {})
        am = {**pa, **la}
        for k in ("soft_deny", "environment"):
            if k in la or k in pa:
                am[k] = union(la.get(k, []), pa.get(k, []))
        merged["autoMode"] = am
    if "permissions" in local or "permissions" in portable:
        lp, pp = local.get("permissions", {}), portable.get("permissions", {})
        perms = {**pp, **lp}
        for k in ("allow", "deny", "ask"):
            if k in lp or k in pp:
                perms[k] = union(lp.get(k, []), pp.get(k, []))
        merged["permissions"] = perms
    return merged


def main() -> None:
    portable = json.loads((REPO / "settings.portable.json").read_text().replace("$HOME", HOME))
    local = json.loads(TARGET.read_text()) if TARGET.exists() else {}
    skipped: list = []
    removed: list = []
    if "hooks" in local:
        local_h = retire_hooks(local["hooks"], removed)
        local = {**local, "hooks": local_h}
    orig = json.loads(TARGET.read_text()) if TARGET.exists() else {}
    merged = merge(local, portable, skipped)
    for event, cmd, why in removed:
        print(f"  removed retired hook {event}: {cmd[:80]} ({why})")
    for event, cmd in skipped:
        if event == "PreToolUse":
            print(f"WARNING: PreToolUse hook skipped (program missing): {cmd[:80]} -- "
                  "if this is a security control, install the program and re-run", file=sys.stderr)
        else:
            print(f"  skipped hook (program not installed here): {event}: {cmd[:80]}")
    if TARGET.exists() and merged == orig:
        print("already up to date")
        return
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    if TARGET.exists():
        shutil.copy2(TARGET, TARGET.with_name(f"settings.json.bak-{time.time_ns()}"))
    tmp = TARGET.with_name(f".settings.json.tmp-{os.getpid()}")
    tmp.write_text(json.dumps(merged, indent=2) + "\n")
    os.replace(tmp, TARGET)
    print("merged settings.portable.json into settings.json")


if __name__ == "__main__":
    main()
