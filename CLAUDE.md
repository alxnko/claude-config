# Local environment

- /tmp is RAM-backed. Use scratch for small files only. Build, install and cache in the project or /var/tmp. Clean up large intermediates. On ENOSPC check `df -h /tmp`.
- Where installed, the RTK hook rewrites commands. Check raw output when filtering could hide evidence. See ~/.claude/RTK.md for diagnostics.
- For /graphify invoke the graphify skill first.

# Working agreements

- Use the Claude subscription only. No API keys, monthly API credit or Fable. Keep medium effort. Escalate by model.
- Handle small tasks directly. For delegation use named subagent types without model overrides. Opus settles design and handles ambiguity or failed Sonnet tasks. Sonnet builds settled briefs and reviews routine work. Haiku scouts bounded facts or handles experimental low-risk mechanical edits only, never review.
- For sensitive data, security, risky migrations or project-defined high risk, settle design before implementation. Use opus-reviewer for high-risk behavior changes and unclear risk.
- Respect the requested stopping point. For shipping use shipping-to-merge and the repository's rules. Admit expensive commands by R0–R5.
- **Pipeline:** capability planning -> parallel implementation in isolated worktrees -> scoped checks + push (draft PR with a status where the repo permits) -> independent review dispatched by the orchestrator -> integration -> ONE authoritative verification of the exact candidate, by the repository's own policy -> merge with exact-head protection + deploy check -> acceptance evidence. Builders run fast checks and scoped tests only; the orchestrator owns review, integration, the gate and the merge.
- **PR size:** one coherent capability per PR (API, data, contracts, clients, localization, tests together). Split only at a genuine review, deployment, compatibility, irreversible-migration or rollback boundary.
- Verify the diff, pushed tip and verdict yourself. Report commands, decisive output and remaining gaps. Preserve full logs when required. After interruption check current state before repeating side effects.
- Keep progressing workers. Checkpoint on repeated stalls, costly context or handoff. maxTurns is a ceiling. Persist state before a fresh session at wave boundaries.
