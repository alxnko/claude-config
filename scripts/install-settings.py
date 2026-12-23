#!/usr/bin/env python3
"""Additively merge this repo's settings.portable.json into $HOME/.claude/settings.json.

Never weakens local security CONTROLS: nothing local is removed or rewritten, with ONE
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
- other top-level keys: ONLY the keys listed in PREFERENCE_KEYS (portable value
  wins: model, theme...), RESTRICT_FLAGS (enforceAvailableModels:
  portable may only turn it on) and DICT_KEYS (enabledPlugins,
  extraKnownMarketplaces, modelSettings: merged key by key, recursively, LOCAL
  wins) are applied. Every other portable key (safety switches, MCP server
  lists, apiKeyHelper, statusLine, sandbox...) is never applied, only listed.
- claudeMdExcludes: the list only grows (local entries first).
- env: merged per key, LOCAL wins; portable only adds missing keys listed in
  ENV_KEYS (others are listed by name; values are never printed).
- autoMode: only soft_deny/environment are taken from portable; other portable
  autoMode keys are never applied.
- a malformed portable file (wrong types) aborts the install with nothing written.
- RETIRED_HOOKS is the ONLY removal path: matching hooks are removed from local
  settings with a printed notice (empty groups/events are dropped).
Residual by design: portable hooks, enabledPlugins and extraKnownMarketplaces run
code on every machine that installs, so whoever can merge to this repo's main can
run code there. Review hook/plugin changes like code.
Idempotent: if nothing changes, nothing is written and no backup is made.
Writes only $HOME/.claude/settings.json and one backup next to it."""
import json, os, shlex, shutil, stat, sys, time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
# Forward slashes: a Windows backslash path spliced into JSON text is an invalid escape.
HOME = (os.environ.get("HOME") or str(Path.home())).replace("\\", "/")
TARGET = Path(HOME) / ".claude" / "settings.json"


OLD_CAVEMAN = ("'$HOME/.caveman/bin/caveman-proxy' native-hook claude --adapter "
               "'$HOME/.local/lib/node_modules/@caveman-ai/cli/dist/native-hook-fast.js'")
CAVEMAN_EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure",
                  "PreCompact", "SubagentStart", "SubagentStop", "Stop", "SessionEnd")
# (event, EXACT old command as in the old portable file (with $HOME), reason).
# Matching LOCAL command hooks are removed on install (compared after $HOME expansion).
# When you change or remove a portable hook, add its OLD form here.
RETIRED_HOOKS = [
    ("PostCompact", OLD_CAVEMAN,
     "emits hookSpecificOutput.hookEventName 'PostCompact', which Claude Code 2.1.316 "
     "rejects ('Hook JSON output validation failed') on every compaction"),
    *[(e, OLD_CAVEMAN, "replaced by the form with --node; both together would run the hook twice")
      for e in CAVEMAN_EVENTS],
    ("PreToolUse", "'$HOME/.local/bin/caveman' shrink-hook",
     "replaced by the form that starts with '/usr/bin/node'; both together would run it twice"),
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


# The ONLY top-level portable keys install applies. Anything else in the portable file
# (safety switches such as disableAllHooks / skipDangerousModePermissionPrompt /
# enableAllProjectMcpServers, MCP allow/deny lists, apiKeyHelper and other command
# keys, statusLine, sandbox...) is never applied, only listed by name as "not applied".
PREFERENCE_KEYS = ("cleanupPeriodDays", "model", "availableModels",
                   "theme", "switchModelsOnFlag")  # portable value wins
# Restrict-only booleans: portable may turn them ON, never off.
RESTRICT_FLAGS = ("enforceAvailableModels",)
DICT_KEYS = ("enabledPlugins", "extraKnownMarketplaces", "modelSettings")  # merged, local wins
SPECIAL_KEYS = ("hooks", "autoMode", "permissions", "env")
APPLIED_KEYS = PREFERENCE_KEYS + RESTRICT_FLAGS + DICT_KEYS + SPECIAL_KEYS + ("claudeMdExcludes",)
# env keys portable may ADD (a local value always wins). Others (NODE_OPTIONS, proxies,
# ANTHROPIC_BASE_URL...) could redirect traffic or run code, so they are never added.
ENV_KEYS = ("ENABLE_TOOL_SEARCH", "CLAUDE_CODE_SUBAGENT_MODEL")


def check_shapes(portable: dict) -> None:
    """Fail closed (no write) on a malformed portable file."""
    for k in DICT_KEYS + SPECIAL_KEYS:
        if k in portable and not isinstance(portable[k], dict):
            sys.exit(f"settings.portable.json: {k} must be an object; nothing written")
    for parent, k in (("permissions", "deny"), ("permissions", "ask"),
                      ("autoMode", "soft_deny"), ("autoMode", "environment")):
        v = portable.get(parent, {}).get(k, [])
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            sys.exit(f"settings.portable.json: {parent}.{k} must be a list of strings; nothing written")
    for event, groups in portable.get("hooks", {}).items():
        if not isinstance(groups, list) or not all(
                isinstance(g, dict) and isinstance(g.get("hooks", []), list)
                and all(isinstance(h, dict) for h in g.get("hooks", [])) for g in groups):
            sys.exit(f"settings.portable.json: hooks.{event} is malformed; nothing written")


def merge(local: dict, portable: dict, skipped: list, notes: list) -> dict:
    check_shapes(portable)
    merged = dict(local)
    ignored = sorted(k for k in portable if k not in APPLIED_KEYS)
    if ignored:
        notes.append("top-level keys not applied (not portable): " + ", ".join(ignored))
    for k in PREFERENCE_KEYS:
        if k in portable:
            merged[k] = portable[k]
    if portable.get("claudeMdExcludes"):  # union: a device keeps its own exclusions
        have = local.get("claudeMdExcludes") or []
        merged["claudeMdExcludes"] = have + [x for x in portable["claudeMdExcludes"] if x not in have]
    for k in RESTRICT_FLAGS:
        if portable.get(k) is True:
            merged[k] = True
        elif k in portable and local.get(k) is not False and portable[k] != local.get(k):
            notes.append(f"{k} not applied (portable may only turn it on)")
    for k in DICT_KEYS:
        if k in portable:
            lv = local.get(k)
            merged[k] = deep_merge(lv, portable[k]) if isinstance(lv, dict) else (
                portable[k] if lv is None else lv)
    le, pe = local.get("env", {}), portable.get("env", {})
    env = dict(le)
    for k in sorted(pe):
        if k in le:
            if le[k] != pe[k]:
                notes.append(f"env {k}: local value kept (portable differs)")
        elif k in ENV_KEYS:
            env[k] = pe[k]
        else:
            notes.append(f"env {k} not applied (not in ENV_KEYS)")
    if env:
        merged["env"] = env
    else:
        merged.pop("env", None)
    if "hooks" in local or "hooks" in portable:
        merged["hooks"] = merge_hooks(local.get("hooks", {}), portable.get("hooks", {}), skipped)
    if "autoMode" in portable:
        la, pa = local.get("autoMode", {}), portable["autoMode"]
        am = dict(la)
        for k in ("soft_deny", "environment"):
            if k in la or k in pa:
                am[k] = union(la.get(k, []), pa.get(k, []))
        extra = sorted(k for k in pa if k not in ("soft_deny", "environment") and la.get(k) != pa[k])
        if extra:
            notes.append("autoMode keys not applied (portable may only restrict): " + ", ".join(extra))
        merged["autoMode"] = am
    if "permissions" in portable:
        lp, pp = local.get("permissions", {}), portable["permissions"]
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
    return merged


def write_atomic(real: str, text: str, mode: int) -> None:
    tmp = os.path.join(os.path.dirname(real), f".settings.json.tmp-{os.getpid()}")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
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
    portable = json.loads((REPO / "settings.portable.json").read_text(encoding="utf-8").replace("$HOME", HOME))
    local = json.loads(TARGET.read_text(encoding="utf-8")) if TARGET.exists() else {}
    skipped: list = []
    removed: list = []
    notes: list = []
    if "hooks" in local:
        local_h = retire_hooks(local["hooks"], removed)
        local = {**local, "hooks": local_h}
    orig = json.loads(TARGET.read_text(encoding="utf-8")) if TARGET.exists() else {}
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
