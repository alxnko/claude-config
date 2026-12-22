# Resolving Conflicts Safely (nothing broken, nothing lost)

Read this the moment any git command prints `CONFLICT`, or when integration finds two branches changing the same key, registry, migration sequence or generated artifact — before you touch a file.

The failure mode is **silent loss**: one side taken wholesale, a rebase dropping commits, or two "clean" merges that together are wrong. The merge looks clean and verification passes, because it can only check the code that survived.

## 0. Integration ownership
One owner per integration: the orchestrator, or an integration owner it names. Builders never resolve conflicts against another builder's branch on their own; they report the overlap. The owner decides the final shape of every shared surface and records each decision.

## 1. Snapshot first
```bash
rtk bypass git rev-parse HEAD          # record your tip; recoverable via reflog
rtk bypass git branch backup/<branch>  # cheap safety ref
```
Do this BEFORE resolving. It is the difference between "undo" and "reconstruct from memory".

## 2. Prefer merge-in over rebase
```bash
rtk bypass git fetch origin
rtk bypass git merge origin/<default-branch>   # merge, not rebase
```
Merge keeps your commits and gives one resolution point. If the repo demands linear history, get an explicit owner decision first (SKILL.md § 7), then compare content before and after, since the commit-based loss check no longer applies.

## 3. Resolve by understanding BOTH sides — never blanket-accept
- Never `git checkout --ours/--theirs` or `git merge -X ours/theirs` across the board: that discards a side and looks clean.
- Read both sides of each conflict and keep the **intent of both**. If you cannot tell what a side meant, STOP and ask.
- Delete-vs-edit and rename conflicts lose content most often; decide them explicitly.

### Conflict classes that need a rule, not a guess
- **Semantic conflicts (git shows none):** two branches set the same key, route, permission, flag, config value or translation id to *different* values, or one changes a contract another still calls the old way. Same key with different values is a real conflict even when the textual merge is clean: pick deliberately, record why, and have the resolution reviewed once at integration if behaviour changes (no re-review of the members themselves). Look for them at integration by diffing shared registries and contracts across the members, not only by reading `CONFLICT` lines.
- **Append-only registries** (translation catalogs, route/permission tables, changelogs, acceptance tables, checklists): **structured union** — keep every entry from both sides, in the file's stable order, with no duplicates; a duplicate key with different values is a semantic conflict (above). Prefer a parser or the repo's formatter over hand-editing to keep the file valid.
- **Generated files** (API clients, schemas, lockfiles, snapshots): never hand-merge. Resolve the *sources*, then **regenerate** with the repo's generator and commit the output.
- **Migrations:** renumber into the final order at integration so the sequence is linear and has one head; never renumber, edit or reorder a migration that has already been applied in any shared environment — write a new one instead. Re-run the migration checks on the integrated tree.

## 4. Verify nothing was lost — with output
```bash
# before committing the merge
rtk bypass git diff --stat HEAD                      # files touched by the merge
rtk bypass git diff backup/<branch>                  # what changed vs your pre-merge work: every removed line needs a reason
rtk bypass git grep -nE '^(<<<<<<<|=======|>>>>>>>)' || echo clean
# after committing it: both must print nothing
rtk bypass git log --oneline HEAD..backup/<branch>   # your commits missing from the result
rtk bypass git log --oneline HEAD..origin/<default-branch>   # their commits missing from the result
```
Then run the fast checks and the scoped tests of every area the resolution touched. A resolution is new code: a mechanical one is covered by the loss check and the scoped checks, a behaviour-changing one is reviewed once at integration, and the integrated candidate goes through the one authoritative verification (SKILL.md § 6) before merge.

## 5. Branch redundancy is proven by content
Before declaring a branch, worktree or PR redundant ("already included", "superseded", "stacked"):
- Show that each of its added lines or behaviours survives on the target (e.g. `git diff <target>...<branch>` reviewed hunk by hunk, `git log -S'<symbol>' <target>`), or is deliberately superseded, with the superseding commit named.
- Ancestry (`merge-base`, `rev-list A ^B`) and line counts are not proof: rewritten, cherry-picked and squashed work defeat them both.
- Keep the ref (branch, backup, worktree) until the replacement is merged and verified.

## 6. If it goes wrong
- Mid-merge: `git merge --abort`
- After: `git reset --hard <recorded-tip>` or `git reset --hard backup/<branch>`

Nothing is lost while the backup ref and the reflog exist. Delete `backup/<branch>` only after the PR is merged and verified.

## Report
State what conflicted (textual and semantic), how each was resolved and why, which files were regenerated, which migrations were renumbered, and paste the § 4 output. "Resolved conflicts" with no evidence = unverified.

## Stale-PR triage — only when asked to revive or take over an old PR
Before touching it, recommend ONE of REVIVE / REWORK / CLOSE-PROPOSAL, with evidence:
- Did the base touch the PR's files? `git diff --stat <merge-base>..origin/<default> -- <pr files>`
- Did the idea already land? `git log origin/<default> --oneline -S'<key symbol>'` / `git grep` on the base — content, per § 5.
- Already landed → CLOSE-PROPOSAL; still valid and base untouched or trivially merged → REVIVE; base changed the same area or the approach no longer fits → REWORK.

Then follow the procedure above (backup ref + merge-in; no rebase + force-push). Never close the PR, force-push or merge without explicit user authorization; CLOSE-PROPOSAL is a recommendation.
