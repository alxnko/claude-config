@RTK.md
# graphify
- **graphify** (`~/.claude/skills/graphify/SKILL.md`) - any input to knowledge graph. Trigger: `/graphify`
When the user types `/graphify`, invoke the Skill tool with `skill: "graphify"` before doing anything else.

# Scratch space discipline

`/tmp` is a RAM-backed tmpfs (~16G, 50% of RAM) and is swap-compressed into zram.
Anything written there consumes physical memory, not disk.

- The session scratchpad is for **small** working files: diffs, logs, notes, short scripts.
- **Never** run builds, installs, or artifact-producing jobs inside the scratchpad.
  Build output goes in the project's own build dir, or under `/var/tmp` (real disk).
- Never point `GRADLE_USER_HOME`, `npm_config_cache`, `CARGO_TARGET_DIR`, or any
  build/cache root at `/tmp`.
- Delete large intermediates as soon as you're done with them; don't leave
  multi-hundred-MB trees behind for the next session to inherit.
- If a Bash call fails with ENOSPC, check `df -h /tmp` before anything else.

# Orchestration and model routing

Machine-readable limits live in `~/.claude/orchestration-policy.json`; prose rules in `~/.claude/skills/shipping-to-merge/` (`SKILL.md` pipeline, `delegating-to-subagents.md` routing/briefs/admission, `resolving-conflicts.md` integration). `python3 ~/.claude/scripts/check-config.py` checks that all of them agree.

- **Models:** three, all at `effort: medium`. **Opus decides, Sonnet builds.** Opus is the orchestrator and handles escalations and high-risk/unclear review; Sonnet is the default builder and routine reviewer; Haiku does read-only lookups (`haiku-scout`) and, experimentally, small low-risk builds (`haiku-worker`), never judgment or review. Never use Fable. Escalate by model, never by effort. Claude Code work never uses API keys or the subscription plan's monthly API credit (reserved for other work).
- **Agent types** (`subagent_type`, never a bare `model:` override): `sonnet-worker` (default), `sonnet-fullstack-builder` (one coherent fullstack capability), `opus-worker` (unsettled judgment, or a task Sonnet failed), `sonnet-reviewer` (routine), `opus-reviewer` (high-risk or unclear), `haiku-scout`, `haiku-worker`. A repo's tracked `.claude/agents/` copy overrides the personal one; `check-config.py --project <repo>` reports drift.
- **Route by the judgment a task needs, not its size.** For high-risk work (security/privacy, data lifecycle, risky migrations, the project's declared high-risk domains) the orchestrator settles the design in the brief, a Sonnet builder implements it, and `opus-reviewer` reviews behaviour changes.
- **Pipeline:** capability planning -> parallel implementation in isolated worktrees -> scoped checks + push (draft PR with a status where the repo permits) -> independent review dispatched by the orchestrator -> integration -> ONE authoritative verification of the exact candidate, by the repository's own policy -> merge with exact-head protection + deploy check -> acceptance evidence. Builders run fast checks and scoped tests only; the orchestrator owns review, integration, the gate and the merge.
- **Wave batches:** builders stop at `review-ready`; the orchestrator merges ready, compatible branches of a wave into one batch branch/PR (one interaction review, one gate, one merge); fixers repair the batch branch itself; a member that stays red is dropped, not waited for (see the shipping-to-merge skill, integration).
- **PR size:** one coherent capability per PR (API, data, contracts, clients, localization, tests together). Split only at a genuine review, deployment, compatibility, irreversible-migration or rollback boundary.
- **Concurrency:** agents are cheap to run in parallel (reading, editing, reviewing); expensive commands are not. Bound commands by the admission classes R0-R5, not by an agent count. Independent repos may ship in parallel, each with its own pipeline.
- **Context is the cost** (cost ~ calls x context; output and cache writes cost most). One focused task per agent; checkpoint and hand off when context is inefficient, attempts repeat without progress, different judgment is needed, or a natural boundary is reached; keep a worker that is progressing cheaply. `maxTurns` is an emergency brake, never a target. Orchestrator: persist state, then a fresh session at wave boundaries. Measure with `~/.claude/scripts/subagent-usage.py --prices ~/.claude/scripts/prices.json`; the primary metric is priced cost per accepted, verified capability including rework.
- **Evidence over claims:** a worker's report is a claim. The orchestrator re-verifies diff, pushed tip and gate verdict before merging, and checks the model that actually ran when routing is in doubt.
