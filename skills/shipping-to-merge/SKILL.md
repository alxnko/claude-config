---
name: shipping-to-merge
description: Use when taking repo changes all the way to merged — planning capabilities, building them in isolated worktrees (yourself or via builder subagents), independent review, integration, one authoritative verification of the exact candidate under the repository's own policy, exact-head merge, deploy check and acceptance evidence. Triggers include "ship this", "open a PR and merge when it's green", "take this to main", running a merge train, or driving an existing PR to merge.
---

# Shipping to Merge

## Overview

Drive changes from plan to merged and accepted, with no skipped gate. Agents repeatedly merge too early, claim "fixed" without pushing, gate stale or unreviewed candidates, or lose work in conflicts; every step below is an observed failure turned into a checkpoint.

**Core principle:** never advance a stage until the prior stage is *verified with command output*. Evidence before assertions (REQUIRED BACKGROUND: `superpowers:verification-before-completion`).

**Unit of work:** one coherent capability per branch and PR. Independent capabilities and independent repos run in parallel, each with its own pipeline. Dependent changes are integrated together (see § 5).

**Verification policy belongs to the repository.** This skill never hardcodes a command. Before shipping, read the repo's own instructions (`CLAUDE.md`/`AGENTS.md`/`CONTRIBUTING`) and record three things: the **fast checks** (seconds; format, lint, types), the **scoped tests** for a changed area, and the **authoritative verification** (hosted CI, a local gate, or a trusted task-level evidence system) plus any admission tool that schedules expensive commands. If the repo documents none, ask once, then use its CI as authoritative.

## The pipeline

```
plan capabilities → build in worktrees (parallel) → scoped checks + push (draft PR) → independent review
  → integration → authoritative verification of the exact candidate → exact-head merge + deploy check → acceptance evidence
```

| Stage | Owner | Gate before advancing |
|---|---|---|
| 1. Plan | orchestrator | each capability has requirements, acceptance outcomes, high-risk notes, file/ownership map |
| 2. Build | builder (or you) | fast checks + scoped tests green, committed, `HEAD == @{u}` |
| 3. Draft PR | builder or orchestrator | status line present; a draft never triggers the authoritative gate by itself |
| 4. Review | orchestrator dispatches, reviewer reads | review tier per change type done once (or an existing valid review reused); Critical/Important fixed or ruled out with evidence |
| 5. Integration | orchestrator | base current, shared files/migrations/generated contracts resolved, scoped checks on the integrated tree |
| 6. Verify | orchestrator, repo policy | ONE authoritative selective verdict for the EXACT final candidate SHA/tree |
| 7. Merge + deploy | orchestrator | step-7 checklist; `--match-head-commit`; deployed version observed when the repo deploys on merge |
| 8. Accept | orchestrator | required outcomes established with evidence; only then close issues |

### 1. Plan capabilities
- One capability = one user-visible outcome with everything it needs (API, data, contracts, generated clients, web/mobile/admin clients, localization, tests, docs). Split only at a genuine **review, deployment, compatibility, irreversible-migration or rollback** boundary — not by platform or line count.
- For each capability write: governing requirements (spec/plan/ADR excerpt), acceptance outcomes, edge cases settled up front (NULL/empty, lock modes, failure after an irreversible effect), files it will own, shared files it will touch (registries, translations, migrations, generated code) and the reviewer tier it will need.
- Decide the merge shape now: independent capabilities merge individually; coupled ones go through integration as one batch (§ 5).

### 2. Build — isolated worktree + branch
- **Worktree location is fixed: `<repo>/.claude/worktrees/<branch>`** — never the repo root, never a sibling dir:
  ```bash
  root=$(git rev-parse --show-toplevel)
  def=$(gh repo view --json defaultBranchRef -q .defaultBranchRef.name)   # NOT always main/master
  git -C "$root" fetch origin && git -C "$root" worktree add "$root/.claude/worktrees/<branch>" -b <branch> "origin/$def"
  ```
  `.claude/worktrees/` must be gitignored; add it if not. Confirm `git rev-parse --show-toplevel` and `git branch --show-current` before editing.
- Implement; after each phase run the fast checks and the scoped tests for that area, then commit (Conventional Commits, never `--no-verify`).
- **Builders never run the authoritative gate.** Expensive commands go through the repo's admission tool when it has one (see `delegating-to-subagents.md` § Agent concurrency vs command concurrency). A builder that is queued keeps working on other parts and reports its queue id; it never sits blocked.
- **Blast-radius proof (behaviour changes):** name the ONE assumption that makes the change safe ("no other caller passes NULL here"), verify it with the cheapest executable check, and report its output — or report the uncertainty. A brief's claims about existing code are hypotheses.
- Runtime changes (UI, endpoint, CLI) need behavioural verification: run it and observe, or say explicitly that it was not run.

### 3. Push and draft PR
- Push and prove it: `git rev-parse HEAD` == `git rev-parse @{u}`.
- Where the repo permits drafts, open a **draft PR early** with a status line in the body: `Status: implementing | reviewed | integration-ready | verifying`. Update it as the work moves. A draft PR is a coordination surface; it never starts the authoritative verification on its own and is never merged while in draft. Where hosted CI runs automatically on every push, treat that run as advisory until stage 6.
- Every started branch gets its draft PR at its FIRST push (owner 2026-12-10), never later.
- PR body: the capability, requirements covered, acceptance outcomes, high-risk notes, test evidence, the status line.

### 4. Independent review (REQUIRED SUB-SKILL: `superpowers:requesting-code-review`)
The orchestrator dispatches the reviewer, never the builder and never the builder's own pick. Green tests are not review: every bug this stage catches shipped green. One review per candidate, by change type:

| Change type | Review |
|---|---|
| docs, translations, formatting | self-review + automated checks, no reviewer |
| ordinary implementation | one `sonnet-reviewer` |
| complex fullstack capability | one interaction review (how the layers fit together) |
| auth, money, migrations, security | one `opus-reviewer` |

Tier by consequence, not path (see `delegating-to-subagents.md` § Review routing); config-only changes may skip, say so explicitly.
- **Fill the skill's template** (`code-reviewer.md` in that skill) — `{DESCRIPTION}`, `{PLAN_OR_REQUIREMENTS}` (the governing text pasted, not a path), `{BASE_SHA}`, `{HEAD_SHA}` — and add: *"Trace what this change breaks elsewhere — list every existing read/write path that depends on what it altered"* and *"if the PLAN or SPEC itself is wrong, say so"*. A diff that is internally clean but fails a governing requirement is a FAIL.
- **No threat lists.** Enumerating your suspected risks narrows the reviewer to them. Anchor in requirements; targeted probes only after an open-ended pass.
- **A finding is a claim.** Verify each against the committed file before acting; equally, never dismiss one because tests pass — sequential tests pass while a race ships.
- **No review loop.** A small correction after review is verified against the finding by the orchestrator, with no re-review. Only a material change to reviewed security behaviour gets a targeted delta review (plus, for it, the invariant it touches across the combined diff). Unresolved Critical/Important findings block; a reviewer that timed out or did not see the reviewed tip means the review is incomplete, not an approval. Nonblocking Minor suggestions go to a follow-up list. A push never resolves a finding by itself.
- **Reuse, don't regenerate.** If a valid review already covers the change (same reviewed behaviour, corrections verified against its findings), use it; never launch a reviewer just to generate an approval.
- **Post the review on the PR.** The orchestrator turns the verdict into an explicit GitHub review: `gh pr review <n> --approve -b <evidence>` or `--request-changes -b <findings>`. A plain comment is not a review. AI reviews are attributed transparently as AI. GitHub blocks authors approving their own PR, so an own-author PR needs another eligible reviewer; if none exists, STOP and report it (open owner question), never admin-bypass it.
- Fixes go back to a builder (fresh agent with a precise handoff unless the previous one is still small); set the PR status to `reviewed` once the review is valid for the candidate.

### 5. Integration — make the candidate
Integration is where parallel work becomes one tree. The orchestrator owns it (or one explicitly named integration owner).
- Bring each reviewed branch onto the current default branch (merge-in; see `resolving-conflicts.md` for any conflict, and for semantic conflicts that git does not flag).
- Resolve shared surfaces deliberately: append-only registries by structured union; generated files **regenerated**, never hand-merged; migrations renumbered into the final order (never renumber or rewrite one that was already applied anywhere).
- Run fast checks and the scoped tests of every touched area on the integrated tree. Integration edits are reviewed once (the interactions and the edits themselves, by the tier of the change); a reviewed member is not re-reviewed.
- Choose the train shape and record it:
  - **Atomic batch:** the combined tree is verified once and lands as one unit (one merge of an integration branch). Nothing lands separately.
  - **Individual train:** members land one by one, and EVERY intermediate tree that will exist on the default branch gets its own authoritative verdict. A green final tree proves nothing about the intermediate ones.
- **Wave integration branch (default for related work).** Builders keep working in their own worktrees/branches and stop at `review-ready` (scoped checks, pushed). The orchestrator then merges every ready, compatible branch of a wave into ONE `<wave>-batch` branch (merge commits, backup refs, migrations renumbered in merge order, generated files regenerated), and from then on ONE branch/PR is the unit: one interaction review (individually reviewed members are not re-reviewed), one gate, one merge. Fixes found by review or the gate are made ON the batch branch by fixer agents (new commits there; the member branches are left as preserved history and are not kept in sync). Rules: batch only ready, compatible work (never because branches exist); a member that stays red or high-risk-open is dropped from the batch and lands later alone, so one stubborn member never blocks the rest; a batch is one capability family (core product, ops/admin, mobile, CI, compliance), never all work in one tree; review the combined diff by the highest-risk member's tier; PR body lists every member's `Closes`/Evidence; split again only at a real review, deploy, compatibility or rollback boundary. A fresh fixer agent gets the batch branch tip, the failing evidence and the exact scope; two fixers never edit the same files at once. **Review validity:** a member's earlier review stays valid where the reviewed behaviour survives integration unchanged; conflict resolutions and changed high-risk behaviour are reviewed once at integration (tier by risk). **Dropping a red member** needs dependency reconciliation (what the rest of the batch relied on from it), re-verification of the resulting tree (the dropped tree was never what was verified), and the member stays tracked until it lands or is closed; keep every member ref until the batch is merged. Roles: `delegating-to-subagents.md` § Wave roles.
- Set PR status `integration-ready`. **Never submit a candidate for verification before review and integration** — unreviewed or stale candidates are the main source of wasted gate runs.

### 6. Authoritative verification of the exact candidate
- Run the repository's authoritative verification once, selectively (what the change affects), on the exact final integrated SHA/tree, under the repo's own policy (hosted CI, local gate through its admission/lease, or a trusted evidence system). `--full` only for CI/gate-infrastructure changes and trusted release qualification. The orchestrator runs it at **normal priority**; it is the reserved R3 job. No duplicate pre-entry gate on an identical tree.
- **Only the latest tip is verified.** Submit through `~/.claude/scripts/gate-submit.sh <branch> <full-sha> <p0-p3> [--full] [reason]`, which also retires every older queued or running job of that branch. Never cancel a pinned release attestation, never kill an execution another candidate needs, never release admission locks before the children exit, and do not discard useful evidence for unrelated main changes. A verdict for a superseded SHA is never used for a merge.
- **Paperwork before the gate (owner 2026-12-10):** finish ALL of it first (PR body, issue/closing path, review record, deferrals, evidence comments) and run `bun run pr:check <pr> --preflight` (PR paperwork, repos that have it; not `bun run preflight`, the pre-gate checks; `PREFLIGHT OK` is not merge evidence). Only the final `CI-LOCAL OK` line is pasted after the gate; never dispatch a paperwork agent after the gate.
- **Session start and after every merge:** run `bun run work unmerged` (repos that have it) and reconcile the wave-ledger against it; it, not memory, is the source of truth for unfinished work.
- Record `<verified-sha>` and the verbatim verdict lines. Set PR status `verifying`, then report the result.
- **On red:** read the actual failure. A failure with no assertion failure under load is contention: re-run that test, never loosen it. A repeated failure is diagnosed once and fixed with a deterministic pattern (completion signals or a fake clock, no sleeps). For a failed batch, find the failing member by gating **subsets with interaction checks** (members that touch the same surface are tested together), not by assuming monotonic bisection.
- **After a later commit:** rerun only the AFFECTED verification, but the final candidate must still carry the required authoritative evidence under the repo's policy. A CSS change can break accessibility or overflow checks and a fixture change can invalidate the verification itself, so neither is free; prose docs that nothing reads need no rerun. `CLAUDE.md`/`AGENTS.md`, generated specs, CI files and anything a test parses are executable.
- **Freeze scope** once reviewed; new builders for the next wave MAY start while finished branches gate and merge (owner 2026-12-15: only the gate is serialized, building is not). Prepare the PR body, issue references and evidence while the gate runs, and merge within 2 minutes of the verdict when every step-7 box holds.

### 7. Merge + deploy check
All must be true, each checked with output, not memory:
- [ ] Authoritative verdict green for `<verified-sha>` (not an earlier run); required hosted checks green for that SHA.
- [ ] A valid independent review covers the candidate (tier per change type; later corrections verified against its findings); every Critical/Important fixed or ruled out with recorded evidence; review threads resolved. If a spec governed the change, the review checked the code against it.
- [ ] An explicit GitHub approve is on the PR (re-read `reviewDecision` now, not memory); a plain comment is not an approval.
- [ ] PR is out of draft; **head re-read now** (`gh pr view <n> --json headRefOid -q .headRefOid`) equals `<verified-sha>`. Differs → STOP: verify the new commits against the review findings (targeted delta review only for a material change to reviewed security behaviour) and re-verify the affected parts of the new tip.
- [ ] Base current, or the verified candidate already contains the current base.
- [ ] Conflicts: state "none occurred", or paste the loss-check output from `resolving-conflicts.md`. Silence is not evidence.
- [ ] Repo invariants hold (e.g. a single migration head).

```bash
gh pr merge <n> --merge --match-head-commit <verified-sha>
```
Merge only with an approve on the PR; admin bypass of a missing approval is not the normal path.
**Merge commit only. Never squash, never rebase-merge.** If a repository mandates squash or rebase merges, STOP and get an explicit owner decision before merging: those modes rewrite the branch's commits and defeat the backup-branch loss check in `resolving-conflicts.md`.
Never weaken branch protection or approvals to get past a refusal; get the missing review or re-verify instead. After merge, confirm the merged content (`git diff` of the merge) is what was verified. If the repo deploys on merge, observe the deployed version/revision and a health signal before calling it shipped. Deploy/promotion beyond what the repo does on merge is NOT covered by this skill.

### 8. Acceptance evidence
- Close an issue only when its required outcomes are established with evidence (the scenario run, the deployed revision, the screenshot/recording/log the project asks for). "Merged" is not "accepted".
- Report progress as merged capabilities, deployed versions and accepted outcomes — never as running agents or open branches.

### 9. Clean up (housekeeping, tracked apart from the stages)
Cleanup is not a delivery stage: track it separately and do it only after the replacement content is merged and verified:
```bash
root=$(git -C <main-checkout> rev-parse --show-toplevel)   # from the MAIN checkout
git -C "$root" worktree remove "$root/.claude/worktrees/<branch>" --force
rm -rf "$root/.claude/worktrees/<branch>"; git -C "$root" worktree prune
git -C "$root" branch -d <branch>
test -d "$root/.claude/worktrees/<branch>" && echo STILL-THERE || echo removed   # confirm the folder is gone
```
Delete `backup/<branch>` too if you made one during conflict resolution.
**Redundancy is proven by content, never by ancestry or line counts:** before deleting a branch or worktree that was not merged as-is, show that its added lines/functionality survive on the default branch (or were deliberately superseded), and that the worktree has no uncommitted work or running process. Keep refs until the replacement merges.

## Tracking
Every individually tracked work item is a row in claude-mem work state list `wave-ledger` (branch, tip, stage, next action, blocker). Stages in order: Built > Reviewed > Verified > Merged > Deployed > Accepted. Update the row at every state change; after each merge, merge main into the remaining active branches and requeue only those whose tip changed; reconcile against `git worktree list` and open PRs at each wave boundary and finish or explicitly drop every row. Cleanup (§ 9) is housekeeping tracked separately, after content proof.

## Supervising PRs and CI
- Prefer ONE event-driven watcher per PR when the client offers one; otherwise bounded, widely spaced checks. Never model-polling loops, never two watchers on one PR. A watcher wake is news, not a merge decision — re-run the step-7 checks. Unwatch before handoff.
- If required CI, review, protection or mergeability evidence cannot be read (rate limit, API error), the PR is not ready. Never infer readiness from a missing response.
- Triage every review comment: fix real findings, reply with evidence on false ones.

## DELEGATING — load the requirements first
**Trigger: you are about to dispatch any subagent for this work.** Read `delegating-to-subagents.md` in this directory and copy its builder-brief requirements into the prompt. A subagent only does what its prompt says; an omitted requirement is a skipped gate. You MAY delegate building (stages 2–3) and reviewing (stage 4, read-only). You MUST NOT delegate integration decisions, the authoritative verification verdict or the merge.

## CONFLICT — stop and load the procedure
**Trigger: any git command prints `CONFLICT`, a merge/rebase/cherry-pick exits non-zero, or two branches change the same key, registry, migration sequence or generated artifact.** STOP. Read `resolving-conflicts.md` in this directory first — its first step (a backup ref) is worthless if read afterwards. When asked to revive or take over a stale PR, read its stale-PR triage section before touching the branch.

## Merge autonomy
This skill grants standing authority to merge once every step-7 box is verified with output; any unchecked box → STOP and report. Deploy/promotion is not covered unless the repository does it on merge.

## Red flags — STOP

| Thought | Reality |
|---|---|
| "Run the full gate before review, to be safe" | Review and integration come first; one selective authoritative verification runs on the integrated candidate; `--full` only for CI infrastructure and release qualification. |
| "The builder should run the gate too" | Builders run fast checks + scoped tests. One authoritative run per candidate, owned by the orchestrator. |
| "Let the builder pick its reviewer" | The orchestrator dispatches an independent reviewer by consequence. |
| "Open the PR only when everything is green" | Draft PRs with a status line are fine; a draft never triggers or replaces the authoritative verification. |
| "Split it by platform to keep it small" | One coherent capability per PR; split only at a real review/deploy/compat/migration/rollback boundary. |
| "The final tree is green, so every step was" | Only for an atomic batch. An individual train needs a verdict per intermediate tree. |
| "Bisect the failing batch" | Members interact; gate subsets with interaction checks. |
| "More agents means the gate is busier" | Agents are cheap; commands are bounded by admission classes. Queue commands, not thinking. |
| "Run the gate at low priority so the desktop stays smooth" | Low priority starves the gate. Gates run at normal priority; low priority only for explicit opt-in background work. |
| "CI was green last I looked" | Confirm the verdict for the exact current SHA. |
| "I pushed the fix" | Prove `HEAD == @{u}`. |
| "The branch is an ancestor / has fewer lines, delete it" | Prove its content survives; keep the ref until its replacement merges. |
| "Accept ours/theirs to clear the conflict" | That discards a side silently. Keep both intents; regenerate generated files. |
| "The subagent says it's green and pushed" | A claim. Read the diff, check the tip, read the verdict yourself. |
| "Launch a reviewer so the PR has an approval" | Reuse a valid review; one review per candidate, then post it as an explicit GitHub review. |
| "A plain PR comment is my review" | Post `gh pr review --approve` or `--request-changes`; merge needs an approve. |
| "Docs/CSS/fixtures never need a regate" | Rerun the AFFECTED verification and keep the authoritative evidence for the final candidate; only docs nothing reads are free. |
| "Merged, close the issue" | Close only when the required outcomes are established with evidence. |
| "`rtk git diff`/`log` shows it" | Filtered output summarises; use `rtk proxy git ...` for anything load-bearing. |
