# Local environment

- /tmp is RAM-backed. Use scratch for small files only. Build, install and cache in the project or /var/tmp. Clean up large intermediates. On ENOSPC check `df -h /tmp`.
- Where installed, the RTK hook rewrites commands. Check raw output when filtering could hide evidence. See ~/.claude/RTK.md for diagnostics.
- For /graphify invoke the graphify skill first.

# Working agreements

- Use the Claude subscription only. No API keys, monthly API credit or Fable. Keep medium effort. Escalate by model.
- Handle small tasks directly. For delegation use named subagent types without model overrides. Opus settles design and handles ambiguity or failed Sonnet tasks. Sonnet builds settled briefs and reviews routine work. Haiku scouts bounded facts or handles experimental low-risk mechanical edits only, never review.
- For sensitive data, security, risky migrations or project-defined high risk, settle design before implementation. Use opus-reviewer for high-risk behavior changes and unclear risk.
- Follow repo policy and the requested stopping point. For shipping use shipping-to-merge. Keep one capability together across layers unless review, compatibility, rollout or rollback needs a boundary.
- Parallelize independent work in isolated worktrees. Admit expensive commands by R0–R5. Builders run fast and scoped checks. The orchestrator owns independent review, integration, one authoritative gate on the exact candidate, protected merge and deployment evidence.
- Verify the diff, pushed tip and verdict yourself. Report commands, decisive output and remaining gaps. Preserve full logs when required. After interruption check current state before repeating side effects.
- Keep progressing workers. Checkpoint on repeated stalls, costly context or handoff. maxTurns is a ceiling. Persist state before a fresh session at wave boundaries.
