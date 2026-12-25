# This machine

- `/tmp` is RAM. The scratchpad holds small notes, diffs and logs only. Builds, installs and caches (`GRADLE_USER_HOME`, `npm_config_cache`, `CARGO_TARGET_DIR`) go in the project or `/var/tmp`. Delete large intermediates when done. On ENOSPC run `df -h /tmp` first.
- Command output is condensed by the RTK hook. Treat it as complete and batch related commands. Use `rtk bypass <cmd>` when a result is empty, garbled or contradicts its exit code, and for diffs and logs you will rely on as evidence.
- `/graphify` means: invoke the `graphify` skill first.

# Minimal footprint (strict, owner 2026-12-25)

Use the least disk, memory, CPU and time that still proves the work, on every machine.
- One build/target directory per repository and machine, shared by its branches and worktrees; never a new one per branch.
- Keep only: active worktrees, the current build and the one before it for rollback, and data the user needs. Delete the rest the same day, not at the end of the project.
- Before finishing any task, remove what it created (worktrees, targets, trees, test data, harnesses, downloaded files, processes) and report what was freed.
- Run the narrowest check that proves the change; one gate per final commit. A slow or oversized gate or build is a defect: measure it and fix it.
- Do not start an agent, build or download whose result is not needed. Delete only what is regenerable or proven merged; never uncommitted or unpushed work.

# Models and delegation

- Subscription only: no API keys, no monthly API credit, never Fable. Every model runs at medium effort; escalate by model, not by effort.
- Opus decides, Sonnet builds. Do small work directly. Delegate independent work by `subagent_type`, without a `model:` override; each agent's description says when to use it. A project's own `.claude/agents/` wins over the personal copy.
- High-risk work (security, privacy, auth, money, data lifecycle, migrations, what the project names high-risk): settle the design before building, then have `opus-reviewer` review the behaviour change.
- Context is the main cost. One focused task per agent. Keep a worker that is progressing; hand off when it repeats a failure or its context is mostly stale. Save state and start a fresh session between waves of work.

# Shipping

- Stop where the user asked: local diff, draft PR or merge. For a PR or a merge, follow the `shipping-to-merge` skill and the repository's own rules; the repository decides which checks count. Before dispatching builders, read `delegating-to-subagents.md` in that skill.
- One coherent capability per PR, built in an isolated worktree.
- Fast checks and scoped tests while building, one independent review by the consequence of the change, then one authoritative gate on the final commit. Docs, translations and formatting need no reviewer.
- Merge commits only, pinned with `--match-head-commit`. Never force-push a shared branch, use `--no-verify`, or weaken a test or gate to get green.
- Track unfinished work in the claude-mem list `wave-ledger`. Merged is not done until the deployed result is checked.
- Clean up as part of finishing, on every machine used (owner 2026-12-23). Once content is proven on the default branch, remove its worktree, local and remote branch, build and target directories, CI/gate trees and caches, test data, harnesses, leftover servers and processes, and superseded builds and logs. Keep only what active work or the user needs; report what was freed.

# Evidence

- A subagent's report is a claim. Read the diff, the pushed commit and the verdict yourself.
- Say what was run, what it printed, and what was not checked.
- Record an owner decision once, with its date. An outside review does not reverse it.

Over SSH, assume the login shell may be fish: pipe scripts to `bash -ls`. Run remote sudo with `~/.claude/scripts/remote-sudo.sh` and never retry a rejected password.
