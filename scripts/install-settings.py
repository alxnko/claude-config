#!/usr/bin/env python3
"""Additively merge this repo's settings.portable.json into $HOME/.claude/settings.json.

Never weakens local security: nothing local is removed or rewritten, with ONE
exception: hooks listed (exact command) in RETIRED_HOOKS are removed.
- hooks: per event, local groups kept; portable hooks added when their identity
  (event, matcher, type, command/prompt/url) is not already present; on an identity
  match the LOCAL entry is kept unchanged (so local timeouts/options win). Portable hooks whose program
  is missing here are skipped with a warning.
- autoMode.soft_deny / autoMode.environment, permissions.deny/ask: lists only
  grow (local entries first). Other autoMode keys: local wins.
- permissions: portable can only RESTRICT. Portable permissions.allow and every
  other portable permissions key (defaultMode, additionalDirectories, ...) are
  never applied; they are listed as "not applied" so you can add them locally.
- other top-level keys: when local and portable are both dicts (enabledPlugins,
  extraKnownMarketplaces, modelSettings, sandbox, statusLine...), merged key by
  key, recursively, LOCAL wins on conflicts and portable only adds missing keys.
  Scalars and lists: portable wins.
- env: merged per key, LOCAL wins; portable only adds missing keys (differing
  keys are listed by name, values never printed).
- RETIRED_HOOKS is the ONLY removal path: matching hooks are removed from local
  settings with a printed notice (empty groups/events are dropped).
Idempotent: if nothing changes, nothing is written and no backup is made.
Writes only $HOME/.claude/settings.json and one backup next to it."""
import json, os, shlex, shutil, stat, sys, time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HOME = os.environ.get("HOME") or str(Path.home())
TARGET = Path(HOME) / ".claude" / "settings.json"


OLD_CAVEMAN = ("'$HOME/.caveman/bin/caveman-proxy' native-hook claude --adapter "
               "'$HOME/.local/lib/node_modules/@caveman-ai/cli/dist/native-hook-fast.js'")
# (event, EXACT old command as in the old portable file (with $HOME), reason).
# Matching LOCAL command hooks are removed on install (compared after $HOME expansion).
# When you change or remove a portable hook, add its OLD form here.
RETIRED_HOOKS = [
    ("PostCompact", OLD_CAVEMAN,
     "emits hookSpecificOutput.hookEventName 'PostCompact', which Claude Code 2.1.316 "
     "rejects ('Hook JSON output validation failed') on every compaction"),
]


def expand(cmd: str) -> str:
    return cmd.replace("$HOME", HOME)


def retire_hooks(hooks: dict, removed: list) -> dict:
    out = {}
    for event, groups in hooks.items():
        kept = []
        for g in groups:
            hs = []
            for h in g.get("hooks", []):
                cmd = h.get("command")
                hit = [r for e, c, r in RETIRED_HOOKS
                       if e == event and h.get("type", "command") == "command"
                       and isinstance(cmd, str) and expand(cmd) == expand(c)]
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
    t = h.get("type", "command")
    key = {"command": "command", "prompt": "prompt", "http": "url"}.get(t)
    if key and isinstance(h.get(key), str):
        payload = expand(h[key]) if key == "command" else h[key]
    else:
        payload = json.dumps({k: v for k, v in h.items() if k != "timeout"}, sort_keys=True)
    return (event, matcher or "", t, payload)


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


def merge(local: dict, portable: dict, skipped: list, notes: list) -> dict:
    merged = {**local, **portable}
    special = {"hooks", "autoMode", "permissions", "env"}
    for k in portable:
        if k not in special and isinstance(local.get(k), dict) and isinstance(portable[k], dict):
            merged[k] = deep_merge(local[k], portable[k])
    le, pe = local.get("env", {}), portable.get("env", {})
    merged["env"] = {**pe, **le}
    for k in sorted(pe):
        if k in le and le[k] != pe[k]:
            notes.append(f"env {k}: local value kept (portable differs)")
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
        perms = dict(lp)
        for k in ("deny", "ask"):
            if k in lp or k in pp:
                perms[k] = union(lp.get(k, []), pp.get(k, []))
        for k, v in pp.items():
            if k in ("deny", "ask"):
                continue
            extra = [x for x in v if x not in lp.get(k, [])] if isinstance(v, list) else (
                [] if lp.get(k) == v else [v])
            if extra:
                notes.append(f"permissions.{k} not applied (portable may only restrict): "
                             + ", ".join(json.dumps(x) for x in extra)[:300])
        if perms:
            merged["permissions"] = perms
        else:
            merged.pop("permissions", None)
    return merged


def write_atomic(real: str, text: str, mode: int) -> None:
    tmp = os.path.join(os.path.dirname(real), f".settings.json.tmp-{os.getpid()}")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, real)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def main() -> None:
    portable = json.loads((REPO / "settings.portable.json").read_text().replace("$HOME", HOME))
    local = json.loads(TARGET.read_text()) if TARGET.exists() else {}
    skipped: list = []
    removed: list = []
    notes: list = []
    if "hooks" in local:
        local_h = retire_hooks(local["hooks"], removed)
        local = {**local, "hooks": local_h}
    orig = json.loads(TARGET.read_text()) if TARGET.exists() else {}
    merged = merge(local, portable, skipped, notes)
    for n in notes:
        print(f"  {n}")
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
    real = os.path.realpath(TARGET)
    mode = 0o600
    if os.path.exists(real):
        mode = stat.S_IMODE(os.stat(real).st_mode)
        shutil.copy2(real, TARGET.with_name(f"settings.json.bak-{time.time_ns()}"))
    write_atomic(real, json.dumps(merged, indent=2) + "\n", mode)
    print("merged settings.portable.json into settings.json")


if __name__ == "__main__":
    main()
