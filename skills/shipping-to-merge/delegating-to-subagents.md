# Delegating to subagents

You may delegate building and read-only review. You may not delegate integration decisions, the authoritative verdict or the merge.

Numbers (turn caps, classes, states, time boxes) live in `~/.claude/orchestration-policy.json`; `scripts/check-config.py` keeps this file, `CLAUDE.md` and `agents/*.md` in step with it.

## Builder brief
The worker's agent file already carries the standing rules (build only, no gate, no merge, push proof, evidence report). The brief adds what only you know:
1. **Outcome:** the user-visible result, the acceptance examples, and where to stop (`review-ready` unless you say otherwise). Give the goal and the constraints, not a keystroke plan.
2. **Requirements:** the governing spec or plan text itself, not only a path, with edge cases already settled (NULL/empty, lock modes, failure after an irreversible effect).
3. **Where:** repo, base branch and commit, and the worktree `<repo>/.claude/worktrees/<branch>`.
4. **Files:** what it owns; which shared files it may touch and how (append its entries as one block in stable order, provisional migration number, regenerate generated files); what must not change.
5. **Checks:** the repo's fast checks and scoped tests by name, through its admission tool if it has one. Runtime changes need a behaviour check or an explicit "not run".
6. **Git:** draft PR at the first push (`gh pr create --draft`, `Status:` line, `Refs #n`). Temp files such as a PR body go in a per-branch scratch folder.
7. **Known traps:** what was ruled out, which claims about the code are unproven.

The report is evidence only: branch, `HEAD` and `@{u}`, files, commands with exit codes and the verbatim verdict or first failure lines, the safety-assumption proof, deviations, unmet outcomes, state. An outcome replaced by something smaller is reported as unmet.

## Model routing
Dispatch by `subagent_type`; it carries model, effort and turn cap. Give a one-line reason for each choice. A bare `model:` override cannot set effort. Everything runs at medium; escalate by model.

| Agent | Model | maxTurns | Use for |
|---|---|---|---|
| `haiku-scout` | haiku | 200 | one bounded read-only lookup; never a verdict |
| `haiku-worker` | haiku | 200 | experimental small low-risk mechanical edits with a scoped check |
| `sonnet-worker` | sonnet | 300 | default builder for a settled brief, high-risk areas included |
| `sonnet-fullstack-builder` | sonnet | 300 | one capability across API, data, contracts, clients, localization and tests |
| `sonnet-reviewer` | sonnet | 200 | routine review |
| `opus-worker` | opus | 300 | judgment that cannot be settled up front; a task Sonnet failed |
| `opus-reviewer` | opus | 250 | high-risk behaviour and unclear risk |

- High-risk work: settle approach, invariants, files and proving tests in the brief; Sonnet builds; `opus-reviewer` reviews. Touching a high-risk file is not a reason for Opus, unresolved judgment is. If settling the design needs investigation, do it yourself or ask `opus-worker` for a design-only pass.
- A Sonnet worker that repeats a failure or needs major correction goes to `opus-worker` with what was learned. A Haiku misunderstanding goes to `sonnet-worker`.
- Haiku is priced in two tiers around a 100k prompt: give it narrow input. `haiku-scout` does not see `CLAUDE.md`, so its brief carries any path exclusions.
- A repo's `.claude/agents/<name>.md` overrides the personal file. `check-config.py --project <repo> --routing-only` checks shared roles; `--project <repo>` alone reports every difference (`# config-doctor: allow-diff` marks an intended one).
- The aliases follow the installed Claude Code. After an update, check the model that actually ran (`/tasks`, the transcript or `scripts/subagent-usage.py`).

## Review routing
The tiers are in SKILL.md § 4. Also:
- A complex fullstack capability gets its interaction review from `sonnet-reviewer`, or from `opus-reviewer` when it touches high-risk behaviour.
- A reviewed member in a batch is not re-reviewed; review the interactions and integration edits. A small correction gets no re-review. Reuse a valid review; never launch one just to generate an approval.
- Reviewers get the diff range and the requirement text, not the build history. They never edit or run gates. You post the verdict with `gh pr review`.
- For a delta, resume the same reviewer while its context is small; otherwise a fresh one gets the prior findings and the delta range.

## Wave roles
| Role | Does | Done at |
|---|---|---|
| builder | one capability in its own worktree | `review-ready`: pushed, scoped checks green, handoff in the PR body (branch + SHA, files, checks, traps, dependencies) |
| reviewer | read-only review of a member, or of the batch interactions and integration edits | verdict |
| integration owner | forms the batch, dispatches review, runs the gate, merges, drops red members | merge and acceptance evidence |
| batch fixer | repairs the batch branch, never a member branch | `review-ready` on the batch branch |

A builder never waits for siblings or the gate. A batch fixer gets the batch tip, the failing evidence verbatim and an exact file scope; overlapping fixes are serialized.

## Agent concurrency vs command concurrency
Agents are cheap to run in parallel; expensive commands are what overload a machine.

| Class | Work | Admission |
|---|---|---|
| R0 | reading, editing, reasoning | immediate |
| R1 | fast checks of changed code | immediate |
| R2 | scoped tests | bounded machine-wide |
| R3 | the authoritative gate | reserved lease, one candidate at a time, orchestrator only |
| R4 | experiments, benchmarks | isolated, never holding or waiting on the gate |
| R5 | trusted attestation, deploy | highest priority |

- Use the repo's admission tool and check it before dispatching a wave. Without one, keep R2 jobs to about the core count divided by one run's parallelism, and run R3 alone.
- A queued command is recorded by its queue id and the agent continues with other work. Wait on completion notifications, not polling loops.
- Gates run at normal priority. `nice`/`ionice` is for background work that must not disturb the desktop; on the critical path it causes false timeouts.
- Never two agents on the same files. Never search the whole filesystem.
- States: `working`, `queued`, `testing`, `blocked`, `review-ready`, `integration-ready`, `done`.

## Experiments
Speed-ups, tool swaps and benchmarks are class R4: first observation within 15 minutes and a first number within 30, or stop and report. Compare the same checks on the same tree, machine, toolchain and cache state, and report both numbers with the variance.

## Checkpoints and hand-offs
Keep a worker while it is progressing. Hand off (push WIP, return done / remaining / traps / branch + SHA) when most of its context is irrelevant, the same failure repeats without a clear cause, the task needs different judgment, or a phase ends. Never stop inside an atomic step such as a migration and its callers. `maxTurns` is an emergency brake: a truncated worker costs more than one that finishes.

Fix rounds go to a fresh agent with a precise handoff (branch + SHA, each finding with file:line and failing behaviour, invariants). Resume the old one only while its context is small and the fix needs what it knows.

## After a worker reports
- Read the real diff (`rtk bypass git diff origin/<default>...<branch>`) against the brief, and confirm the pushed tip. "All green" without output means not run.
- Close skipped gaps (behaviour check, safety assumption) before merge. Map unmet outcomes onto the issue.
- Then review, integrate, gate, merge, deploy check, accept (SKILL.md § 4 onward).

## Cost
Cost is roughly calls times context; output and cache writes cost far more per token than cache reads.
- Cheapest correct tool first: a direct command, `haiku-scout`, a Sonnet builder, `opus-worker`. A lookup or edit of a few calls stays in the main session.
- Settle edge cases in every ruling. Omitted cases are a recurring source of Critical findings.
- Save state (PRs and SHAs, findings, verdicts, queue ids, next action) and start a fresh session at a new wave; `/compact` for the same task; keep the context in the middle of a review or investigation.
- Measure after a wave: `python3 ~/.claude/scripts/subagent-usage.py <project-dir> --since <date> --prices ~/.claude/scripts/prices.json [--accepted accepted.txt]`. The metric is priced cost per accepted capability including rework. API-equivalent dollars are not subscription quota; compare with `/usage`.
- Track findings by where they came from and the first-pass rate.
- Change one routing rule per wave, then look at the data.
