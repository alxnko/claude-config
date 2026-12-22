# Delegating to Subagents

You MAY hand **building** (pipeline stages 2–3) to builder subagents and **reviewing** (stage 4) to read-only reviewers. You MUST NOT hand off integration decisions, the authoritative verification verdict, or the merge. A subagent's final message is a *claim*; verify it yourself.

Numbers (turn caps, admission classes, states, time boxes) are defined in `~/.claude/orchestration-policy.json`; `scripts/check-config.py` keeps this file, `CLAUDE.md` and `agents/*.md` consistent with it.

## Builder brief — what every build prompt MUST contain
Copy these into the prompt; an omitted requirement is a skipped gate.
1. **Worktree:** the exact command and fixed location `<repo>/.claude/worktrees/<branch>` off `origin/<default-branch>` (detected, not assumed); confirm `git rev-parse --show-toplevel` and `git branch --show-current` before editing; work only there.
2. **The capability:** requirements and acceptance outcomes (governing spec/plan text pasted, not a path), edge cases already settled (NULL/empty, lock modes, failure after an irreversible effect), files it owns, shared files it may touch and how (append its entries as a separate block in stable order; provisional migration number; never hand-edit generated files — regenerate), and what must not change.
3. **Checks it runs:** the repo's fast checks (directly) and the scoped tests for the touched areas (through the repo's admission tool when one exists). **Never the authoritative gate**: it is the orchestrator's reserved R3 job, with no exception.
4. **Behavioural verification** for runtime changes (UI, endpoint, CLI), or an explicit "not run" so the orchestrator does it.
5. **Blast-radius proof:** the one assumption that makes the change safe, verified by the cheapest executable check, or the uncertainty stated.
6. **Git:** Conventional Commits, never `--no-verify`; commit after each green phase; push; prove `HEAD == @{u}`; **open a draft PR at your FIRST push** (`gh pr create --draft`, `Status:` line, `Refs #n`); never merge; never review its own work; never dispatch reviewers or builders (one-shot `haiku-scout` lookups only).
7. **Private scratch:** temp files (PR body, commit message) under a per-branch scratch subdirectory, never a shared name; publish with `&&` after the write succeeds.
8. **States and queue ids:** report `working / queued / testing / blocked / review-ready` honestly; when an expensive command is queued, give its queue id and keep working on other parts — never sit in a blocking wait.
9. **Report (evidence only):** branch, `HEAD` and `@{u}`, files, verbatim check output, blast-radius proof, deviations, unresolved items, final state. No narrative.

## Model routing — route by judgment, not size
Three models, all at `effort: medium`; escalate by **model**, never by effort. Dispatch by `subagent_type` (it carries model, effort and `maxTurns`); never a bare `model:` override, which cannot set effort and bypasses routing.

| Agent | Model | maxTurns | Use for |
|---|---|---|---|
| `haiku-scout` | haiku | 200 | one bounded read-only lookup/extraction; never a verdict |
| `haiku-worker` | haiku | 200 | EXPERIMENTAL small isolated low-risk edits with a scoped check |
| `sonnet-worker` | sonnet | 300 | default builder for settled, bounded work, including high-risk areas once the design is in the brief |
| `sonnet-fullstack-builder` | sonnet | 300 | one coherent fullstack capability (API + data + contracts + clients + localization + tests) |
| `sonnet-reviewer` | sonnet | 200 | routine review |
| `opus-worker` | opus | 300 | judgment that cannot be settled up front; any task a Sonnet worker failed |
| `opus-reviewer` | opus | 250 | high-risk behaviour changes and anything whose risk is unclear |

- **Opus decides, Sonnet builds.** For security/privacy, data lifecycle, risky migrations and the project's declared high-risk domains, the orchestrator settles the approach, invariants, files and proving tests in the brief; a Sonnet builder implements; `opus-reviewer` reviews. Touching a high-risk file is not a reason for Opus; unresolved judgment is. If settling the design needs investigation, do it yourself or dispatch `opus-worker` for a design-only pass that returns a brief.
- **Escalate, don't crank effort:** a Sonnet worker that fails, repeats the same failure, or needs significant correction → re-dispatch to `opus-worker` with what was learned.
- **Haiku:** cheap only while its prompt stays small (it is priced in two tiers around a 100k prompt), so give it narrow inputs and bounded tool output. A first-attempt misunderstanding escalates to `sonnet-worker`; never high-risk areas, ambiguous briefs or failed tasks. Its brief must carry any path exclusions (`haiku-scout` does not see `CLAUDE.md`).
- **Tracked copies:** a repo's `.claude/agents/<name>.md` overrides the personal file for sessions in that repo. Keep it in sync; `check-config.py --project <repo>` reports drift (an intentional customization carries `# config-doctor: allow-diff`).
- **Verify routing happened:** when testing the setup or when behaviour looks like the wrong tier, check the model that actually ran (`/tasks`, the transcript, `effective_model` where exposed).
- Put the chosen type and a one-line reason in each dispatch note.

## Review routing (by change type and consequence, not path or worker)
One review per candidate; reuse a valid existing review instead of launching a reviewer just to generate an approval.
| Change | Review |
|---|---|
| docs, translations, formatting | self-review + automated checks, no reviewer |
| ordinary implementation | `sonnet-reviewer` |
| complex fullstack capability | one interaction review (`sonnet-reviewer`, or `opus-reviewer` when it touches high-risk behaviour) |
| auth, money, migrations, security (high-risk behaviour) | `opus-reviewer` |
| unclear risk | `opus-reviewer` |
| small correction after review | verified against the finding by the orchestrator, no re-review |
| material change to reviewed security behaviour | targeted delta review by `opus-reviewer` (the delta + the invariant across the combined diff) |
| reviewed member merged into a batch | not re-reviewed; review the interactions and the integration edits only |

Reviewers get the diff range and the governing requirement text, not the build history; they are read-only and never run gates. The orchestrator posts the verdict as an explicit GitHub review (`gh pr review --approve` or `--request-changes`; a plain comment is not a review). A resumed reviewer is fine for a targeted delta while its context is modest; otherwise a fresh one gets the prior findings and the delta range.

## Wave roles (batch workflow; see SKILL.md § 5, Wave integration branch)
| Role | Does | Stops at |
|---|---|---|
| builder | one capability in its own worktree/branch | `review-ready`: pushed, scoped checks green, plus a durable handoff (branch + SHA, files, check output, traps, dependencies on other members) |
| reviewer | read-only review of a member (first review) or of the batch interactions and integration edits | verdict; never runs gates |
| integration owner (orchestrator) | forms the batch branch, reviews interactions, runs the one gate, merges, drops red members | merge and acceptance evidence |
| batch fixer | repairs the batch branch itself, never a member branch | review-ready on the batch branch |

- A builder never waits for siblings or the gate: `review-ready` is its done state. Its handoff lives in the pushed branch/PR body, not in its chat.
- A batch fixer gets the batch tip SHA, the failing evidence (verbatim) and the exact file scope. **Two fixers never share files**; overlapping fixes are serialized.
- Member branches and `backup/<member>` refs stay until the batch is merged and verified.

## Agent concurrency vs command concurrency
Agents and commands are different resources. **Many agents may read, edit and review at once**; what overloads a machine is expensive commands. Bound commands, not agents:

| Class | Work | Admission |
|---|---|---|
| R0 | reading, editing, reasoning | immediate |
| R1 | fast checks (format, lint, types of changed code) | immediate |
| R2 | scoped tests | bounded machine-wide slots |
| R3 | the authoritative gate | reserved lease, one candidate at a time, orchestrator only |
| R4 | experiments, benchmarks | isolated; never hold or wait on the gate lease |
| R5 | trusted attestation, deploy | highest priority |

- Use the repository's admission tool when it has one; check its status before dispatching a wave and do not launch builders into a saturated R2 queue. Without a tool, keep R2 jobs few (start with roughly the core count divided by a test run's own parallelism) and run R3 alone.
- **Asynchronous queues, not blocking waits:** an agent that queues a command records the queue id, continues with other work, and reports `queued` with that id. The orchestrator waits on completion notifications, never on polling loops.
- **Priorities:** the authoritative gate runs at normal priority. Low CPU/IO priority (`nice`/`ionice`) is an explicit opt-in for background work that must not disturb an interactive desktop; never apply it to gates or to anything on the critical path, where it causes starvation and false timeouts.
- **Agent states** (report and track them): `working`, `queued`, `testing`, `blocked`, `review-ready`, `integration-ready`, `done`.
- **Parallelise only independent work:** never two agents on the same files; shared append-only surfaces are fine with the block-append rule and integration-time union.
- A failure with no assertion failure under heavy load is contention: re-run that test, never loosen it.
- Never search the whole filesystem; search the repo (and caches with a depth limit).

## Experiments (class R4)
Speed-ups, tool swaps and benchmarks are experiments, not shipping work.
- Isolated from the gate lease; time-boxed: **first observation within 15 minutes and a first quantified result within 30 minutes of execution**, or stop and report.
- Compare like with like: **coverage equivalence** (the optimized path runs the same checks/tests) and a baseline on the **same tree, machine, toolchain and cache state** (cold vs cold, warm vs warm). Report both numbers and the variance.

## Checkpoints and hand-offs (not a call count)
A worker hands off — commits/pushes WIP and returns `done / remaining / traps / branch + SHA` — when:
- its context is no longer efficient (it has read several large files or logs and much of that is now irrelevant);
- attempts repeat without progress (same failure twice without a clear root cause);
- the task turns out to need different judgment (a design decision → escalate);
- a natural boundary is reached (a phase, a capability, review-ready).

Keep the same worker while it is making progress and its context is cheaper than rebuilding it in a fresh agent. Never stop in the middle of an atomic step — e.g. integrating an API with its clients, or a migration with the code that uses it — just to hit a budget. `maxTurns` (it counts turns, not tool calls) is an emergency brake that returns a partial result; a truncated worker that must be rebuilt costs more than one that finishes.

**Fix rounds:** a fresh agent with a precise handoff by default (branch + SHA, each finding with file:line and the failing behaviour, invariants, what must not change); resume the previous worker only while its context is modest and the fix depends on knowledge the handoff cannot carry; escalate to `opus-worker` for design, state-machine or architecture problems.

## Orchestrator duties after a worker reports
- Read the actual diff (`rtk proxy git diff origin/<default>...<branch>`), not the description; check it against the brief.
- Confirm the pushed tip (`HEAD == @{u}`) and the verbatim check output; "all green" with no output = not run.
- Dispatch the independent reviewer once per candidate (§ Review routing) unless a valid review already exists; triage findings yourself.
- Integrate (SKILL.md § 5, `resolving-conflicts.md`), run the single authoritative verification, merge, check deploy, collect acceptance evidence.
- Close any gap the worker skipped (behavioural check, blast-radius proof) before merge.

## Cost discipline
Cost ≈ calls × context. Output and cache writes cost far more per token than cache reads, so rank savings by **priced** cost, not token share.
- **Don't spawn for trivia.** A lookup or edit that takes a few tool calls stays in the main session. Cheapest correct tool first: a direct command, then `haiku-scout`, then a Sonnet builder, then `opus-worker`.
- **No idle waiting:** no Monitor/probe loops, no periodic polling; one completion notification per job.
- **Settle edge cases in every ruling** (NULL/empty, lock mode and its conflicts, failure after an irreversible external effect, effect on approval/acceptance rates): omitted cases in rulings are a recurring source of Critical review findings.
- **Orchestrator context is a cost too.** Persist state (active PRs + SHAs, findings and rulings, verification state per candidate, queue/job ids, next action), then reset at logical boundaries: a new wave → fresh session; same task with useful history → `/compact`; mid-review or mid-investigation → keep the context.
- **Measure after each wave:** `python3 ~/.claude/scripts/subagent-usage.py <project-dir> --since <date> --prices ~/.claude/scripts/prices.json [--accepted accepted.txt]`. Primary metric: priced cost per accepted, verified capability including rework rounds. Also track review rounds, first-pass verification rate, queue time, peak context, and confirmed Critical/Important findings by ORIGIN (builder defect / orchestrator gap / shared). API-equivalent dollars are not subscription quota; cross-check with `/usage`.
- **Change control:** every model stays at medium; change one routing rule per wave of data, then optimise the next bottleneck the data shows.

## Haiku UI tester (pilot, not enabled)
A black-box tester using the running app as a new user would: an extra QA signal on user-facing changes, never a merge gate or a correctness/security/permission verdict. Enable only once a browser tool is available to subagents. Local dev app, synthetic identities, one scenario per agent (15–20 actions). The report lists steps, each finding with repro, expected vs observed and a screenshot or console error. The orchestrator confirms each finding; a confirmed defect gets a fix and a permanent deterministic test.
