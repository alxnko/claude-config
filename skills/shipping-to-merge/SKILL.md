---
name: shipping-to-merge
description: Use when taking repo changes all the way to merged — planning capabilities, building them in isolated worktrees (yourself or via builder subagents), independent review, integration, one authoritative verification of the exact candidate under the repository's own policy, exact-head merge, deploy check and acceptance evidence. Triggers include "ship this", "open a PR and merge when it's green", "take this to main", running a merge train, or driving an existing PR to merge.
---

# Shipping to merge

Advance a stage only when the previous one is proven by command output. Each rule below exists because agents merged too early, reported unpushed fixes, gated stale commits, or lost work in a conflict.

**The repository owns the verification policy.** Read its `CLAUDE.md`/`AGENTS.md`/`CONTRIBUTING` first and note the fast checks, the scoped tests, the authoritative verification (hosted CI, a local gate, or an evidence system) and any admission tool for expensive commands. A project's own `shipping-to-merge` skill wins over this one. If nothing is documented, ask once, then treat its CI as authoritative.

**Scale to the change.** A docs or small low-risk fix is: branch, edit, fast checks, PR, the review its consequence calls for (§ 4), the repository's gate, merge. Waves, batches and subagents are for work that needs them.

```
plan → build in worktrees → push + draft PR → independent review → integrate → one gate on the final commit → merge + deploy check → accept
```

The orchestrator owns planning, review dispatch, integration, the gate and the merge. Building and read-only review may be delegated: read `delegating-to-subagents.md` before you dispatch anyone.

## 1. Plan
- One capability is one user-visible outcome with everything it needs: API, data, contracts, generated clients, every client app, localization, tests, docs. Split only at a real review, deployment, compatibility, irreversible-migration or rollback boundary, never by platform or line count.
- Write down the governing requirements, the acceptance outcomes, the edge cases settled up front (NULL/empty, lock modes, failure after an irreversible effect), the files it owns, the shared files it touches, and the review tier.
- Independent capabilities ship separately and in parallel. Coupled ones are integrated as one batch (§ 5).

## 2. Build
- Worktree: `<repo>/.claude/worktrees/<branch>`, gitignored, never the repo root or a sibling folder.
  ```bash
  root=$(git rev-parse --show-toplevel)
  def=$(gh repo view --json defaultBranchRef -q .defaultBranchRef.name)   # not always main
  git -C "$root" fetch origin && git -C "$root" worktree add "$root/.claude/worktrees/<branch>" -b <branch> "origin/$def"
  ```
  Confirm the toplevel and the branch before editing.
- After each phase run the fast checks and the scoped tests, then commit (Conventional Commits, never `--no-verify`). Builders never run the authoritative gate.
- For a behaviour change, name the one assumption that makes it safe ("no other caller passes NULL here"), check it with the cheapest command, and report the output or the uncertainty. What a brief says about existing code is a hypothesis.
- For a runtime change (UI, endpoint, CLI), run it and observe, or say it was not run.

## 3. Push and draft PR
- Prove the push: `git rev-parse HEAD` equals `git rev-parse @{u}`.
- Open a draft PR at the branch's first push (owner 2026-12-10) where the repo permits drafts, with `Status: implementing | reviewed | integration-ready | verifying` in the body. A draft shows work in progress; it starts no gate and is never merged. Treat hosted CI that runs on every push as advisory until § 6.
- The body states the capability, the requirements covered, acceptance outcomes, high-risk notes, test evidence and the status.

## 4. Independent review
Green tests are not review. The orchestrator picks the reviewer, never the builder. One review per candidate:

| Change | Review |
|---|---|
| docs, translations, formatting | self-review + automated checks |
| ordinary implementation | one `sonnet-reviewer` |
| complex fullstack capability | one interaction review: how the layers fit together |
| auth, money, migrations, security, unclear risk | one `opus-reviewer` |

- Tier by consequence, not by file path. A config-only change may skip review if you say so.
- Give the reviewer the base and head SHA, a description, and the governing requirement text itself (the `superpowers:requesting-code-review` template does this). Ask it to trace every read and write path that depends on what changed, and to say when the plan or spec itself is wrong. Do not hand over a list of suspected risks: it narrows the search.
- A finding is a claim: check it against the committed file. Do not dismiss one because tests pass. Critical and Important findings block; Minor ones go to a follow-up list unless the repo says otherwise.
- A small correction is verified against the finding, with no second review. Only a material change to reviewed security behaviour gets a targeted delta review, which also checks the invariant it touches across the combined diff. A reviewer that timed out or saw another commit has not approved anything.
- Reuse a valid review; never launch a reviewer just to generate an approval.
- Post the verdict as an explicit GitHub review, marked as AI: `gh pr review <n> --approve -b <evidence>` or `--request-changes -b <findings>`. A plain comment is not a review.
- **Own-author PRs** (owner 2026-12-22, every repository): the approval rule is for other people's PRs, which need a real approve. GitHub blocks approving your own, so post the review evidence as a comment and merge it with `--admin` when a required approval is the only thing missing.

## 5. Integrate
- Merge the current default branch in. On any conflict, and for semantic conflicts git does not flag, follow `resolving-conflicts.md`.
- Union append-only registries, regenerate generated files, renumber migrations into final order (never one already applied anywhere).
- Run the fast checks and scoped tests of every touched area on the integrated tree. Review the interactions and integration edits once; a reviewed member is not re-reviewed.
- **Wave integration branch** (default for related work): builders stop at `review-ready`; merge every ready, compatible branch of one capability family into one `<wave>-batch` branch. From then on that branch and its PR are the unit: one interaction review at the highest member's tier, one gate, one merge.
  - Fixes are new commits on the batch branch. Two fixers never edit the same files.
  - Drop a member that stays red: work out what the others relied on, verify the resulting tree again, and keep tracking the member.
  - The PR body lists every member's issues and evidence. Keep all member refs until the batch is merged.
- **Individual train** (members land one by one): every intermediate tree needs its own verdict. A green final tree proves nothing about the ones before it.
- Set the status to `integration-ready`. Unreviewed or stale candidates are the main source of wasted gate runs.

## 6. One authoritative gate on the final commit
- Finish the paperwork first (PR body, issue references, review record, deferrals; `Closes #n` only when the merge itself satisfies the issue or the repo requires it, otherwise `Refs #n`) and run the repo's PR preflight if it has one, for example `bun run pr:check <pr> --preflight` (`PREFLIGHT OK` is not merge evidence, and `bun run preflight` is a different check). After the gate, only its verdict line is added. You write the paperwork: no separate agent for it, before or after the gate.
- Run the repository's gate once, selectively, at normal priority, on the exact integrated commit. `--full` is only for CI or gate-infrastructure changes and release qualification.
- Only the latest tip counts. A verdict for a superseded SHA never justifies a merge. For a repo that uses the gate VM, submit with `~/.claude/scripts/gate-submit.sh <branch> <full-sha> <p0-p3> [--full] [reason]`, which also retires that branch's older jobs. Do not discard useful evidence because of unrelated changes on the default branch. Never cancel a pinned release attestation or a run another candidate needs, and never release admission locks before the children exit.
- Record the verified SHA and the verbatim verdict lines. Read them from a log, not through `| tail`.
- **Red:** read the real failure. No assertion failure under load suggests contention: re-run that test once and keep both results. A repeated failure is diagnosed once and fixed with a deterministic pattern (completion signal or fake clock, no sleeps). For a red batch, gate subsets that share a surface; members interact, so plain bisection misleads.
- **A later commit** needs only the AFFECTED verification again, but the final candidate keeps the authoritative evidence the repo requires. CSS, fixtures, `CLAUDE.md`/`AGENTS.md`, generated specs and anything a test parses count as affected; prose nothing reads does not.
- Freeze scope once reviewed. Builders for the next wave may start meanwhile (owner 2026-12-15); only the gate is serialized. Merge within 2 minutes of a green verdict when every box in § 7 holds.

## 7. Merge and deploy check
Check each with output now, not from memory:
- [ ] The authoritative verdict and the required hosted checks are green for `<verified-sha>`.
- [ ] A valid review covers the candidate; every Critical/Important finding is fixed or ruled out with evidence; threads are resolved.
- [ ] Approval: `reviewDecision` re-read now, or it is the owner's own PR (§ 4).
- [ ] Out of draft, and `gh pr view <n> --json headRefOid -q .headRefOid` equals `<verified-sha>`. If not, stop and verify the new commits.
- [ ] The candidate contains the current base.
- [ ] Conflicts: "none", or the loss-check output from `resolving-conflicts.md`.
- [ ] Repo invariants hold (for example one migration head).

```bash
gh pr merge <n> --merge --match-head-commit <verified-sha>
```
- Merge commits only. If a repository mandates squash or rebase, get an explicit owner decision first: both rewrite commits and break the loss check.
- `--admin` covers only the missing approval on an own-author PR. Never use it to pass a failing, pending or missing check, and never weaken protection.
- After the merge, confirm the merged content is what was verified. If the repo deploys on merge, observe the deployed revision and a health signal. Any other deploy or promotion is outside this skill.
- Unless the user set an earlier stopping point, this skill is standing authority to merge once every box is proven. Any open box: stop and report.

## 8. Accept
Close an issue only when its required outcomes were observed (the scenario run, the deployed revision, the screenshot or log the project asks for). Report merged capabilities, deployed versions and accepted outcomes, not running agents or open branches.

## 9. Clean up
Housekeeping, tracked apart from the stages, only after the content is proven to be on the default branch:
```bash
root=$(git -C <main-checkout> rev-parse --show-toplevel)
git -C "$root" worktree remove "$root/.claude/worktrees/<branch>" && git -C "$root" branch -d <branch>
test -d "$root/.claude/worktrees/<branch>" && echo STILL-THERE || echo removed
```
If git refuses, find out why (uncommitted work, a running process) before forcing. For a branch that did not merge as-is, show that its added lines survive or were deliberately replaced; ancestry and line counts prove nothing. Delete `backup/<branch>` last.

## Tracking
Each work item is a row in the claude-mem work state list `wave-ledger`: branch, tip, stage, next action, blocker. Stages: Built > Reviewed > Verified > Merged > Deployed > Accepted. Update it at every change. At session start, after every merge and at each wave boundary, reconcile it with `git worktree list`, the open PRs and the repo's own list (`bun run work unmerged` where it exists), then finish or explicitly drop each row. After a merge, merge the default branch into the remaining active branches and requeue only those whose tip changed. Keep every machine busy with eligible queued jobs. Targets: one review and one successful gate per candidate, no duplicate runs, no untracked findings.

## Waiting on PRs and CI
Use one event-driven watcher per PR, or a few widely spaced checks; no polling loops. A wake-up is news, not a merge decision: re-run § 7. Unwatch before hand-off. If CI, review or mergeability cannot be read, the PR is not ready. Answer every review comment with a fix or evidence.

## Conflicts
When git prints `CONFLICT`, a merge exits non-zero, or two branches change the same key, registry, migration sequence or generated file: stop and read `resolving-conflicts.md` before opening any file. Its first step is a backup ref, which is worthless afterwards. Read its stale-PR section before reviving an old PR.
