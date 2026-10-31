#!/usr/bin/env python3
"""Write settings.portable.json (secrets and machine-local values removed) and
skills-manifest.txt into THE REPO THIS SCRIPT LIVES IN, from the live
$HOME/.claude. The live settings.json is only ever read.

- `autoMode` is hand-curated in the tracked settings.portable.json and is kept
  verbatim; the live autoMode (which can hold machine/org-specific context) is
  never exported.
- Hooks matching EXCLUDED_HOOKS are dropped from the export."""
import json, os, re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HOME = os.environ.get("HOME") or str(Path.home())
LIVE = Path(HOME) / ".claude"

# env keys that are secrets or point at services on THIS machine only
DROP_ENV = re.compile(r"^(OTEL_|ANTHROPIC_BASE_URL$|ANTHROPIC_API_KEY$|ANTHROPIC_AUTH_TOKEN$|_CLAUDE_CODE_ASSUME_FIRST_PARTY_BASE_URL$|CLAUDE_CODE_ENABLE_TELEMETRY$|CLAUDE_CODE_ENHANCED_TELEMETRY_BETA$)")
SECRETISH = re.compile(r"(?i)(bearer\s+[a-z0-9._-]{12,}|token|secret|password|api[_-]?key)")

# (event, command substring, reason) -- matching hooks are never exported.
EXCLUDED_HOOKS = [
    ("PostCompact", "caveman-proxy",
     "emits hookSpecificOutput.hookEventName 'PostCompact', which Claude Code 2.1.316 "
     "rejects ('Hook JSON output validation failed') on every compaction"),
]


def excluded(event: str, command: str) -> bool:
    return any(event == e and sub in command for e, sub, _ in EXCLUDED_HOOKS)


def filter_hooks(hooks: dict) -> dict:
    out = {}
    for event, groups in hooks.items():
        kept = []
        for g in groups:
            hs = [h for h in g.get("hooks", []) if not excluded(event, h.get("command", ""))]
            if hs:
                kept.append({**g, "hooks": hs})
        if kept:
            out[event] = kept
    return out


def portable_text(s: dict, home: str) -> str:
    text = json.dumps(s, indent=2)
    return text.replace(home, "$HOME") if len(home) > 1 else text


def main() -> None:
    s = json.loads((LIVE / "settings.json").read_text())
    env = {k: v for k, v in s.get("env", {}).items() if not DROP_ENV.match(k)}
    for k, v in env.items():
        if SECRETISH.search(k) or SECRETISH.search(v):
            raise SystemExit(f"refusing: env {k} looks secret; add it to DROP_ENV or remove it")
    s["env"] = env
    if "hooks" in s:
        s["hooks"] = filter_hooks(s["hooks"])

    tracked_path = REPO / "settings.portable.json"
    tracked = json.loads(tracked_path.read_text()) if tracked_path.exists() else {}
    if "autoMode" in tracked:
        s["autoMode"] = tracked["autoMode"]  # in place if live has the key, else appended
    else:
        s.pop("autoMode", None)

    text = portable_text(s, HOME)
    tracked_path.write_text(text + "\n")

    lines = []
    skills = LIVE / "skills"
    if skills.is_dir():
        for p in sorted(skills.iterdir()):
            if p.is_symlink():
                lines.append(f"{p.name} -> {os.readlink(p).replace(HOME, '$HOME') if len(HOME) > 1 else os.readlink(p)}")
    (REPO / "skills-manifest.txt").write_text(
        "# Third-party skills installed as symlinks on the source machine (not committed).\n"
        "# Reinstall them from their own sources on a new device.\n" + "\n".join(lines) + "\n")
    print(f"wrote {REPO}/settings.portable.json ({len(env)} env keys kept) and skills-manifest.txt ({len(lines)} skills)")


if __name__ == "__main__":
    main()
