# claude-config

My portable Claude Code setup: global instructions, agents, my own skills, and
a secrets-free settings template. The repo **is** `~/.claude`, with an
allowlist `.gitignore`: everything is ignored except the files named in it. So
transcripts, memory, history, caches, plugin downloads and credentials can
never be committed.

## What's in it

| Path | What |
|---|---|
| `CLAUDE.md`, `RTK.md` | Global instructions and on-demand RTK diagnostics |
| `agents/` | `sonnet-worker`, `sonnet-fullstack-builder`, `opus-worker`, `sonnet-reviewer`, `opus-reviewer`, `haiku-scout`, `haiku-worker` (all medium effort) |
| `orchestration-policy.json` | Machine-readable orchestration policy: allowed models, effort, per-agent `maxTurns`, admission classes, retired rules |
| `skills/shipping-to-merge/`, `skills/graphify/` | My own skills |
| `settings.portable.json` | `settings.json` with secrets and machine-local values removed (`$HOME` for paths) |
| `tools-manifest.json`, `scripts/setup-tools.py` | Where each third-party skill and tool comes from, and the one command that installs or updates them all |
| `scripts/remote-sudo.sh` | Run a script as root on another machine, safe for fish login shells |
| `skills/babysit/` | My PR babysitting skill |
| `skills-manifest.txt` | Third-party skills that were symlinks, so not committed; reinstall from their sources |
| `hooks/prune-scratchpads.sh` | SessionStart hook |
| `scripts/subagent-usage.py` | From local transcripts: dispatches, tokens/cost by model, role and worktree, turns, tool calls, command and response times, review rounds, cost per accepted capability (`--accepted`) |
| `scripts/check-config.py` | Configuration doctor: agents, `CLAUDE.md` and skills against `orchestration-policy.json`; `--project <repo>` reports drift of a repo's tracked `.claude/agents` |
| `scripts/checkpoint/` | Experimental context checkpoint: statusline gauge, Stop-hook nudge, verified git/PR state snapshot and resume pointer (state under `~/.claude/state`, not committed) |
| `apply-model-ceiling.py` | Enforces the model policy (no Fable; Opus orchestrator, Sonnet default worker, medium effort) |
| `scripts/` | `export-settings.py`, `install-settings.py`, `pre-commit` |

**Never committed, by design:** `settings.json` (it holds tokens), `.credentials.json`,
`.claude.json`, `projects/` (transcripts and per-project memory), `history.jsonl`,
`plugins/` (downloaded), and every cache or backup.

**Other agents (Codex, OpenCode, Antigravity) and new providers or devices:** follow the private
[`alxnko/t3-balanced`](https://github.com/alxnko/t3-balanced) README, which starts with this repo.

## Claude Code 5.6

Checked against the official docs and a live install on 2026-12-22.

- **Update first.** `opus` and `sonnet` follow the installed client: 2.1.353 still ran 5.5, 2.1.354 runs 5.6.
  Check what really ran: `claude -p ok --model sonnet --output-format json | jq '.modelUsage | keys'`.
- **Effort.** Medium is the default for both models. User settings ignore a top-level `effortLevel` for 5.5 and
  newer, so effort lives in `modelSettings` per model ID.
- **CLAUDE.md** stays under 200 lines with rules that change what Claude does. An `@import` costs as much as
  inline text. Rules for some files go in `.claude/rules/` with `paths:`; workflows go in skills.
- **Do not delete and regenerate it.** Nothing official advises that. `/init` proposes changes to an existing file and
  `/doctor prompt-audit` lists instructions that are stale, contradictory or written for older models.
- **Drop from prompts:** ALL-CAPS emphasis, "think hard", "be thorough", "keep going", forced status messages.
  Current models over-apply them. A rule that must never bend belongs in a hook, a test or branch protection.
- Claude Code already adds its own model-specific prompting. Do not paste the API prompting snippets here.

### Task starters

- **Build** — Deliver [user outcome] across [surfaces]. Preserve [invariants].
  Reproduce [failure] first. Verify [observable acceptance cases]. Stop at
  [local diff / draft PR / approved merge]. Report evidence and gaps.
- **Review** — Review [base..head] for [risks]. Trace affected callers.
  For each finding give file and line, triggering input, impact and a
  regression check. Flag missing evidence. Leave files unchanged.
- **Resume** — Read [checkpoint], verify current HEAD, PR and running jobs,
  then finish [remaining outcomes]. Reuse evidence only where repo policy permits.

### Measure before tuning

Compare old and new instructions on the same commits with the same resolved
models, effort, tools and cache conditions in fresh sessions. Try a scoped fix,
a cross-layer change and a review with a known defect. Keep the same acceptance
checks. Record elapsed time, rework, missed defects and unnecessary edits.
Compare output and cache writes per accepted change including retries.
Use separate transcript directories or date windows for each variant.

```bash
python3 ~/.claude/scripts/subagent-usage.py --prices ~/.claude/scripts/prices.json --strict
python3 ~/.claude/scripts/check-config.py --project "$PWD"
```

Run these from the project. The first command estimates standard API costs,
which do not measure subscription limits. The second reports local agent
overrides. Preserve intentional differences like project-specific handoffs.

[Model aliases](https://code.claude.com/docs/en/model-config) ·
[Memory](https://code.claude.com/docs/en/memory) ·
[Pricing](https://platform.claude.com/docs/en/about-claude/pricing)

### Shared team agents

Use personal agents by default. Commit standalone copies for projects where
all contributors need the same roles. Keep local setup, credentials, hooks
and subscription preferences personal. After a role change run this from
each project that carries the full set, including a fresh checkout.

```bash
python3 ~/.claude/scripts/check-config.py --project "$PWD" --routing-only
```

This read-only check expects every policy agent, matching names, model, effort,
tool lists, permission mode and the same description with optional appended
project exceptions. It accepts different positive turn limits and local bodies.
It checks flat frontmatter only. Review behavioral differences with the full
`--project` diff report. Neither mode overwrites project files. Resolve drift
in a reviewed branch and keep local routing tables in sync.

## New device

**Order: install Claude Code first, then pull this repo into `~/.claude`.**
Logging in creates `~/.claude` and your credentials, which stay local. The
repo then only adds its tracked files on top.

```bash
# 1. Install Claude Code (https://docs.claude.com/en/docs/claude-code), run it once and log in
claude            # then /exit

# 2. Pull this repo into the existing ~/.claude (the folder is not empty, so no plain `git clone`)
cd ~/.claude
git init -b main
git remote add origin git@github.com:alxnko/claude-config.git   # or https://github.com/alxnko/claude-config.git
git fetch origin
git checkout -f -B main --track origin/main   # overwrites only the tracked files listed above

# 3. Build this machine's settings.json from the template.
#    It keeps local tokens and endpoints, backs the old file up, and skips hooks whose program is missing.
python3 scripts/install-settings.py
python3 apply-model-ceiling.py        # optional: re-asserts the model policy

# 4. Protect future commits
ln -sf ../../scripts/pre-commit .git/hooks/pre-commit

# 5. Only if this machine submits to the gate VM: host, key and checkout for scripts/gate-submit.sh (ignored by git)
install -m 600 /dev/null gate.env     # then set GATE_SSH_HOST, GATE_SSH_KEY and GATE_REPO_DIR in it

# 6. Install the plugins, third-party skills, rtk, caveman and MCP servers at their latest
#    versions. Needs Node.js (npm, npx), Python, uv and git. Re-run any time to update.
python3 scripts/setup-tools.py

# 7. Restart Claude Code.
```

**Windows** (Git Bash): install Git, Node.js, Python and uv with `winget`, and use `python` where the
steps say `python3`. `install-settings.py` skips the Linux hook commands; `caveman setup` (step 6)
writes the Windows ones. The pre-commit hook does not re-export settings on Windows.

**Not installed by any script:** logins, tokens, `gate.env` and its SSH key, per-project memory,
the claude-mem database (`~/.claude-mem/claude-mem.db`, copy it over SSH if you want the history).

**Cloning first also works.** `git clone git@github.com:alxnko/claude-config.git ~/.claude`
into a folder that doesn't exist yet, then install Claude Code, run
`python3 ~/.claude/scripts/install-settings.py`, and log in. Claude Code adds its
own files next to the repo's, and the allowlist keeps them untracked.

**Optional tools the hooks call:** `rtk`, `caveman`. Without them,
`install-settings.py` leaves those hooks out and lists them. Install the tools
and re-run it to enable them.

**Machine-local settings** (telemetry endpoints and tokens, a local API proxy) are
never exported. Add them to `~/.claude/settings.json` by hand on each device; the
installer preserves them on every later run.

## Wave-batch workflow

Related work ships as a wave. Builders stop at `review-ready` (pushed, scoped checks green, handoff in the branch). The orchestrator merges the ready, compatible branches of one capability family into one batch branch: one interaction review, one gate, one merge. Fixers repair the batch branch; a member that stays red is dropped, reconciled, re-verified and tracked separately. Rules: `skills/shipping-to-merge/`; machine-readable form: `wave_batching` in `orchestration-policy.json`, checked by `check-config.py`. `scripts/checkpoint/` (experimental context-checkpoint hooks) also records `backup/*` and `*-batch` branches so unfinished members survive a session reset.

## What install and export do

- `scripts/install-settings.py` is an **additive merge** into `$HOME/.claude/settings.json`. It never removes or rewrites a local deny rule or `autoMode` entry, and removes a local hook only if it exactly matches a `RETIRED_HOOKS` entry: hooks are unioned by their identity (below), and `permissions.deny/ask` and `autoMode.soft_deny/environment` only grow (local entries first). Portable settings can only restrict permissions: portable `permissions.allow` and every other portable `permissions` key (`defaultMode`, `additionalDirectories`...) are never applied, only listed as "not applied" so you can add them locally. Install applies ONLY an allowlist of top-level keys: the preferences in `PREFERENCE_KEYS` (`model`, `availableModels`, `theme`...) take the portable value; `enabledPlugins`, `extraKnownMarketplaces` and `modelSettings` are merged key by key, recursively, local winning conflicts (a locally disabled plugin stays disabled); `claudeMdExcludes` only grows; every other portable key (safety switches such as `disableAllHooks`, `skipDangerousModePermissionPrompt`, `enableAllProjectMcpServers`, MCP server lists, `apiKeyHelper`, `statusLine`, `sandbox`...) is never applied, only listed by name. Of `autoMode`, only `soft_deny`/`environment` are taken. `env` merges per key with local winning; portable may only add keys listed in `ENV_KEYS` (differing or unlisted keys are listed by name, never by value). A malformed portable file aborts the install with nothing written. A test keeps the tracked `settings.portable.json` inside the allowlist. `enforceAvailableModels` can only be turned on by portable. **Residual by design:** portable hooks, `enabledPlugins` and `extraKnownMarketplaces` run code on every machine that installs, so anyone who can merge to `main` here can run code there; review hook and plugin changes like code. Hook identity is (event, matcher, type, command/prompt/url), with a literal `$HOME` equal to the expanded path; on a match the local entry is kept as is (local timeouts win). `RETIRED_HOOKS` entries hold the exact old command string; `EXCLUDED_HOOKS` in the export script must list the same pairs (tested). Install preserves the mode of `settings.json` (0600 for a new file) and follows a symlinked file. Portable hooks whose program is missing are skipped (a skipped `PreToolUse` hook is reported loudly). `RETIRED_HOOKS` (in the script) is the only removal path: matching local hooks are removed with a printed notice. When you change or remove a portable hook, add its old form to `RETIRED_HOOKS` so old copies do not pile up. A second run changes nothing and makes no backup. Writes are atomic.
- `scripts/export-settings.py` reads the live settings read-only and writes `settings.portable.json` and `skills-manifest.txt` into the repo the script lives in. `autoMode` is **hand-curated** in `settings.portable.json` (generic rules only, no org, host, repo or path names) and is never taken from the live file. Hooks listed in `EXCLUDED_HOOKS` (in the script, each with a reason) are left out of the export.
- Tests: `python3 -m unittest discover -s scripts/tests -v` (temporary HOME, never the live settings).
- Doctor: `python3 scripts/check-config.py` (exit 0 = consistent). The pre-commit hook runs it.
- **The pre-commit hook re-exports your LIVE settings** into `settings.portable.json` and stages it on every commit from the main checkout, so any local hook or env change rides along. Review `git diff --cached -- settings.portable.json` before each commit. In a linked worktree (`git worktree add`) the hook skips the export; check `git diff origin/main -- settings.portable.json` before pushing a branch.
- **Project copies override these agents.** A repo's tracked `.claude/agents/<name>.md` replaces the personal file of the same name in sessions started there. After changing agents here, run `python3 ~/.claude/scripts/check-config.py --project <repo>` for each such repo; it reports drift and never overwrites (mark intentional differences with `# config-doctor: allow-diff`).

Text removed from `settings.portable.json` stays in git history; this repo is public, so treat anything once committed as published.

## When changes take effect

Checked against the Claude Code docs (sub-agents, skills, memory pages) for current versions; behaviour can differ in older releases.

| Change | Takes effect |
|---|---|
| `skills/**/SKILL.md` and files a skill reads | In running sessions: skill directories are watched. Run `/reload-skills` if a new skill does not appear. |
| `agents/*.md` (edited or new, incl. `maxTurns`) | The next delegation in running sessions: `~/.claude/agents/` and `.claude/agents/` are watched. An agent already running keeps its old definition. Restart if a new agent type is not found, if the session runs with `--disable-slash-commands`, or if the agent lives in an `--add-dir` directory. |
| `CLAUDE.md` / `RTK.md` | Read at session start: start a fresh session. (After `/compact` the docs say the project-root `CLAUDE.md` is re-read; whether that also applies to the user-level `~/.claude/CLAUDE.md` is not stated, so do not rely on it.) |
| `settings.json` (via `install-settings.py`) | Not covered by this note (not verified here); restart Claude Code to be safe. |
| `orchestration-policy.json` | Read only by `check-config.py`; no session effect. |

Uncertain: whether the orchestrator's agent list (the types it is told about) refreshes mid-session in every client; if a new type is missing from the list, start a new session.

## Keeping devices in sync

```bash
# after changing instructions, agents, skills or settings on any device
cd ~/.claude
git add -A && git commit -m "…" && git push     # the pre-commit hook re-exports settings and scans for secrets

# on the other devices
cd ~/.claude && git pull && python3 scripts/install-settings.py && python3 scripts/check-config.py
```

`git add -A` is safe here: the allowlist means only the files above can ever be
staged.
