#!/usr/bin/env python3
"""Additively merge this repo's settings.portable.json into $HOME/.claude/settings.json.

Never weakens local security: nothing local is removed or rewritten.
- hooks: per event, local groups kept; portable hooks added when their identity
  (event, matcher, command) is not already present. Portable hooks whose program
  is missing here are skipped with a warning.
- autoMode.soft_deny / autoMode.environment, permissions.allow/deny/ask: lists
  only grow (local entries first). Other autoMode/permissions keys: local wins.
- env: portable wins per key; other top-level scalars: portable wins.
Idempotent: if nothing changes, nothing is written and no backup is made.
Writes only $HOME/.claude/settings.json and one backup next to it."""
import json, os, shlex, shutil, sys, time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HOME = os.environ.get("HOME") or str(Path.home())
TARGET = Path(HOME) / ".claude" / "settings.json"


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
        have = {(g.get("matcher"), h.get("command"))
                for g in out.get(event, []) for h in g.get("hooks", [])}
        for g in groups:
            new = []
            for h in g.get("hooks", []):
                if h.get("type", "command") == "command":
                    if not program_exists(h.get("command", "")):
                        skipped.append((event, h.get("command", "")))
                        continue
                    key = (g.get("matcher"), h.get("command"))
                    if key in have:
                        continue
                    have.add(key)
                new.append(h)
            if new:
                out.setdefault(event, []).append({**g, "hooks": new})
    return out


def merge(local: dict, portable: dict, skipped: list) -> dict:
    merged = {**local, **portable}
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
    merged = merge(local, portable, skipped)
    for event, cmd in skipped:
        loud = event == "PreToolUse"
        print(("!!! WARNING: SECURITY HOOK NOT INSTALLED " if loud else "  skipped hook (program not installed here): ")
              + f"{event}: {cmd[:80]}", file=sys.stderr if loud else sys.stdout)
    if TARGET.exists() and merged == local:
        print("already up to date")
        return
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    if TARGET.exists():
        shutil.copy2(TARGET, TARGET.with_name(f"settings.json.bak-{int(time.time())}"))
    TARGET.write_text(json.dumps(merged, indent=2) + "\n")
    print("merged settings.portable.json into settings.json")


if __name__ == "__main__":
    main()
