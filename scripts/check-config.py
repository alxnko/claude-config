#!/usr/bin/env python3
"""Configuration doctor: checks that agents, CLAUDE.md and skills agree with orchestration-policy.json.

Usage: check-config.py [--root DIR] [--project DIR [--routing-only]]

--root     the config repo to check (default: the repo this script lives in, i.e. ~/.claude)
--project  also compare DIR/.claude/agents/*.md with the personal agents and REPORT drift
           (never overwrites). A project file carrying `# config-doctor: allow-diff` is an
           intentional customization and is reported as allowed, not as drift.

Checks: the policy file itself; the `verification` policy (review tiers, gate, approve-before-merge, ledger stages) against phrases that CLAUDE.md, the skill and agents must state; agent frontmatter (name == filename, model in allowed_models,
effort == default_effort, maxTurns int == policy); every policy agent has a file and vice versa;
references to ~/.claude/... files, sibling skill files, agent types and `§ Section` / `file.md § N`
headings resolve; the optional `wave_batching` policy (shape + docs that must mention it); agent tables in docs
match the policy; no retired rule (policy "retired_rules") appears in CLAUDE.md, skills or agents.
Exit 0 = clean, 1 = problems found, 2 = the policy itself is unusable. Stdlib only.
"""
import argparse, difflib, json, pathlib, re, sys

EFFORTS = {"low", "medium", "high", "xhigh", "max"}
ALLOW_MARKER = "# config-doctor: allow-diff"
# Files named in prose that live outside this repo (third-party skills).
EXTERNAL_FILES = {"code-reviewer.md", "CLAUDE.md", "AGENTS.md", "SKILL.md", "README.md"}
HOME_REF = re.compile(r"~/\.claude/([A-Za-z0-9_./*-]+)")
SIBLING_REF = re.compile(r"`([A-Za-z0-9_-]+\.md)`")
AGENT_REF = re.compile(r"`((?:haiku|sonnet|opus)-[a-z]+(?:-[a-z]+)*)`")
SECTION_REF = re.compile(r"(?:`?([A-Za-z0-9_-]+\.md)`?\s+)?§\s*([0-9]+|[A-Za-z][A-Za-z -]*[A-Za-z](?![A-Za-z]|\.[A-Za-z]))")
HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*$")
TABLE_ROW = re.compile(r"^\|\s*`([a-z-]+)`\s*\|\s*(\w+)\s*\|\s*(\d+)\s*\|")


def frontmatter(text):
    """Flat `key: value` frontmatter between the first two `---` lines (enough for agent files)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    out = {}
    for ln in lines[1:]:
        if ln.strip() == "---":
            return out
        if ln.startswith("#") or not ln.strip() or ":" not in ln:
            continue
        k, v = ln.split(":", 1)
        out[k.strip()] = v.strip()
    return None


class Doctor:
    def __init__(self, root):
        self.root = pathlib.Path(root).resolve()
        self.problems = []
        self.notes = []

    def err(self, where, msg):
        self.problems.append(f"ERROR {where}: {msg}")

    # -- policy ---------------------------------------------------------------------------------
    def load_policy(self):
        p = self.root / "orchestration-policy.json"
        try:
            pol = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            self.err(p.name, f"unreadable policy: {e}")
            return None
        need = {"allowed_models": list, "default_effort": str, "agents": dict, "retired_rules": list,
                "managed_docs": list, "unmanaged_agent_prefixes": list}
        for k, t in need.items():
            if not isinstance(pol.get(k), t):
                self.err(p.name, f"'{k}' missing or not a {t.__name__}")
        if any(e.startswith(f"ERROR {p.name}") for e in self.problems):
            return None
        if pol["default_effort"] not in EFFORTS:
            self.err(p.name, f"default_effort '{pol['default_effort']}' not one of {sorted(EFFORTS)}")
        for name, a in pol["agents"].items():
            if not isinstance(a, dict) or a.get("model") not in pol["allowed_models"]:
                self.err(p.name, f"agent '{name}': model must be one of {pol['allowed_models']}")
            t = a.get("maxTurns") if isinstance(a, dict) else None
            if not isinstance(t, int) or isinstance(t, bool) or t <= 0:
                self.err(p.name, f"agent '{name}': maxTurns must be a positive integer")
        for r in pol["retired_rules"]:
            try:
                re.compile(r["pattern"])
            except (KeyError, TypeError, re.error) as e:
                self.err(p.name, f"bad retired_rules entry {r!r}: {e}")
        for d in pol["managed_docs"]:
            if not (self.root / d).is_file():
                self.err(p.name, f"managed doc '{d}' does not exist")
        self.check_wave(pol, p.name)
        self.check_verification(pol, p.name)
        return pol

    def check_wave(self, pol, where):
        """Optional `wave_batching` policy: shape, and every named doc still mentions the rule."""
        w = pol.get("wave_batching")
        if w is None:
            return
        if not isinstance(w, dict):
            return self.err(where, "'wave_batching' must be an object")
        for k in ("builder_stop_state", "review_ready_means", "batch_unit"):
            if not isinstance(w.get(k), str) or not w[k]:
                self.err(where, f"wave_batching.{k} must be a non-empty string")
        for k in ("one_interaction_review", "one_gate", "fixers_edit_batch_branch", "drop_red_member_rule",
                  "preserve_member_refs_until_merge"):
            if w.get(k) is not True:
                self.err(where, f"wave_batching.{k} must be true")
        for k in ("integration_review_required_when", "dropped_member_requires"):
            v = w.get(k)
            if not isinstance(v, list) or not v or not all(isinstance(x, str) and x for x in v):
                self.err(where, f"wave_batching.{k} must be a non-empty list of strings")
        if w.get("builder_stop_state") not in pol.get("agent_states", [w.get("builder_stop_state")]):
            self.err(where, f"wave_batching.builder_stop_state '{w.get('builder_stop_state')}' is not an agent state")
        for doc, marker in (w.get("mentioned_in") or {}).items():
            f = self.root / doc
            if not f.is_file() or marker.lower() not in f.read_text(encoding="utf-8").lower():
                self.err(where, f"{doc} must mention '{marker}' (wave_batching.mentioned_in)")

    def check_verification(self, pol, where):
        """`verification` policy: exact values, and every doc/agent still states the rule (grep-able phrases)."""
        v = pol.get("verification")
        if not isinstance(v, dict):
            return self.err(where, "'verification' missing or not an object")
        g = v.get("gate") if isinstance(v.get("gate"), dict) else {}
        want = [("reviewsPerCandidate", v.get("reviewsPerCandidate"), 1),
                ("rereviewReviewedMemberInBatch", v.get("rereviewReviewedMemberInBatch"), False),
                ("reuseValidReview", v.get("reuseValidReview"), True),
                ("requireExplicitGithubReview", v.get("requireExplicitGithubReview"), True),
                ("requireApproveBeforeMerge", v.get("requireApproveBeforeMerge"), True),
                ("matchHeadCommit", v.get("matchHeadCommit"), True),
                ("adminBypassIsNormalPath", v.get("adminBypassIsNormalPath"), False),
                ("gate.selectivePerCandidate", g.get("selectivePerCandidate"), True),
                ("gate.supersedeOldJobs", g.get("supersedeOldJobs"), True),
                ("gate.rerunOnlyAffected", g.get("rerunOnlyAffected"), True),
                ("gate.keepAuthoritativeEvidenceForFinalCandidate", g.get("keepAuthoritativeEvidenceForFinalCandidate"), True),
                ("gate.fullOnlyFor", sorted(g.get("fullOnlyFor") or []), ["ci-infra", "release-qualification"]),
                ("ledger.stages", (v.get("ledger") or {}).get("stages"),
                 ["Built", "Reviewed", "Verified", "Merged", "Deployed", "Accepted"]),
                ("ledger.cleanupIsHousekeeping", (v.get("ledger") or {}).get("cleanupIsHousekeeping"), True)]
        for k, got, exp in want:
            if got != exp:
                self.err(where, f"verification.{k} is {got!r}, must be {exp!r}")
        tiers = v.get("review_by_change_type") or {}
        for k in ("docs_translations_formatting", "ordinary", "complex_fullstack", "auth_money_migrations_security"):
            if not tiers.get(k):
                self.err(where, f"verification.review_by_change_type.{k} missing")
        for k in ("ordinary", "auth_money_migrations_security"):
            if tiers.get(k) not in pol["agents"]:
                self.err(where, f"verification.review_by_change_type.{k} '{tiers.get(k)}' is not a policy agent")
        helper = g.get("supersedeHelper")
        if not helper or not (self.root / helper).is_file():
            self.err(where, f"verification.gate.supersedeHelper '{helper}' does not exist")
        if "review_round_budget" in pol:
            self.err(where, "review_round_budget is retired (one review per candidate)")
        for doc, phrases in (v.get("required_phrases") or {}).items():
            f = self.root / doc
            text = f.read_text(encoding="utf-8").lower() if f.is_file() else ""
            for ph in phrases:
                if ph.lower() not in text:
                    self.err(doc, f"must state '{ph}' (verification.required_phrases)")
        for name, phrases in (v.get("agent_phrases") or {}).items():
            f = self.root / "agents" / f"{name}.md"
            text = f.read_text(encoding="utf-8").lower() if f.is_file() else ""
            for ph in phrases:
                if ph.lower() not in text:
                    self.err(f"agents/{name}.md", f"must state '{ph}' (verification.agent_phrases)")

    def managed_agents(self, pol):
        return sorted(f for f in (self.root / "agents").glob("*.md")
                      if not any(f.name.startswith(x) for x in pol["unmanaged_agent_prefixes"]))

    # -- agents ---------------------------------------------------------------------------------
    def check_agents(self, pol):
        files = self.managed_agents(pol)
        for f in files:
            rel = f.relative_to(self.root)
            fm = frontmatter(f.read_text(encoding="utf-8"))
            if fm is None:
                self.err(rel, "no frontmatter")
                continue
            want = pol["agents"].get(f.stem)
            if fm.get("name") != f.stem:
                self.err(rel, f"name '{fm.get('name')}' != filename '{f.stem}'")
            if fm.get("model") not in pol["allowed_models"]:
                self.err(rel, f"model '{fm.get('model')}' not in {pol['allowed_models']}")
            if fm.get("effort") != pol["default_effort"]:
                self.err(rel, f"effort '{fm.get('effort')}' != policy '{pol['default_effort']}'")
            if not fm.get("description"):
                self.err(rel, "empty description")
            elif ": " in fm["description"]:
                self.err(rel, "description contains ': ' (invalid in a plain YAML scalar); use a dash")
            turns = fm.get("maxTurns", "")
            if not turns.isdigit():
                self.err(rel, f"maxTurns '{turns}' is not an integer")
            elif want and int(turns) != want["maxTurns"]:
                self.err(rel, f"maxTurns {turns} != policy {want['maxTurns']}")
            if want is None:
                self.err(rel, "agent not listed in orchestration-policy.json")
            elif fm.get("model") != want["model"]:
                self.err(rel, f"model '{fm.get('model')}' != policy '{want['model']}'")
        have = {f.stem for f in files}
        for name in pol["agents"]:
            if name not in have:
                self.err("agents/", f"policy agent '{name}' has no agents/{name}.md")
        return files

    # -- docs -----------------------------------------------------------------------------------
    def scan_files(self, pol, agent_files):
        return [self.root / d for d in pol["managed_docs"] if (self.root / d).is_file()] + agent_files

    def check_text(self, pol, files):
        rules = [(re.compile(r["pattern"], re.I), r.get("replacement", "")) for r in pol["retired_rules"]]
        for f in files:
            rel = f.relative_to(self.root)
            for n, ln in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                where = f"{rel}:{n}"
                for rx, repl in rules:
                    if rx.search(ln):
                        self.err(where, f"retired rule /{rx.pattern}/ (now: {repl})")
                for m in HOME_REF.finditer(ln):
                    path = m.group(1).rstrip(".,;:)`'\"")
                    if "*" in path or path.split("/")[0] not in self.tracked_tops():
                        continue
                    if not (self.root / path).exists():
                        self.err(where, f"reference ~/.claude/{path} does not exist")
                if f.parent.parent.name == "skills":
                    for m in SIBLING_REF.finditer(ln):
                        if m.group(1) not in EXTERNAL_FILES and not (f.parent / m.group(1)).exists():
                            self.err(where, f"sibling reference {m.group(1)} does not exist")
                for m in AGENT_REF.finditer(ln):
                    if m.group(1) not in pol["agents"]:
                        self.err(where, f"unknown agent type '{m.group(1)}'")
                for m in SECTION_REF.finditer(ln):
                    target = f.parent / m.group(1) if m.group(1) else f
                    if not target.is_file():
                        self.err(where, f"§ reference to missing file {m.group(1)}")
                    elif not self.has_section(target, m.group(2)):
                        self.err(where, f"§ {m.group(2)} has no matching heading in {target.name}")
                row = TABLE_ROW.match(ln)
                if row and row.group(1) in pol["agents"]:
                    want = pol["agents"][row.group(1)]
                    if row.group(2) != want["model"] or int(row.group(3)) != want["maxTurns"]:
                        self.err(where, f"table says {row.group(1)} = {row.group(2)}/{row.group(3)}, "
                                        f"policy {want['model']}/{want['maxTurns']}")

    @staticmethod
    def has_section(path, ref):
        """`§ 5` matches a heading numbered 5; `§ Words` matches a heading that starts with them."""
        heads = [m.group(1) for m in map(HEADING.match, path.read_text(encoding="utf-8").splitlines()) if m]
        if ref.isdigit():
            return any(re.match(rf"{ref}\.(\s|$)", h) for h in heads)
        ref = ref.lower()
        # the captured phrase may run on into prose ("§ Review routing and ..."): accept either prefix
        for h in (re.sub(r"^[0-9.]+\s*", "", h).lower() for h in heads):
            if h.startswith(ref) or re.match(re.escape(h) + r"(\s|$)", ref):
                return True
        return False

    def tracked_tops(self):
        return {p.name for p in self.root.iterdir() if not p.name.startswith(".")}

    # -- project drift --------------------------------------------------------------------------
    def check_routing(self, pol, project):
        """Require the shared roster. Project prose and positive turn limits may differ."""
        pdir = pathlib.Path(project).resolve() / ".claude" / "agents"
        for name in pol["agents"]:
            mine = self.root / "agents" / (name + ".md")
            f = pdir / mine.name
            if not f.is_file():
                self.err(f, "missing project agent")
                continue
            if not mine.is_file():
                continue  # check_agents already reports the missing personal agent
            expected = frontmatter(mine.read_text(encoding="utf-8")) or {}
            actual = frontmatter(f.read_text(encoding="utf-8")) or {}
            for key in ("name", "model", "effort", "tools", "disallowedTools", "permissionMode"):
                if actual.get(key) != expected.get(key):
                    self.err(f, f"routing mismatch: {key}")
            desc = expected.get("description", "")
            local = actual.get("description", "")
            if local != desc and not local.startswith(desc + " "):
                self.err(f, "routing mismatch: description (append project exceptions)")
            if not re.fullmatch(r"[1-9][0-9]*", actual.get("maxTurns", "")):
                self.err(f, "expected a positive maxTurns")
        self.notes.append(f"checked shared routing for {len(pol['agents'])} roles in {project}")

    def check_project(self, pol, project):
        pdir = pathlib.Path(project).resolve() / ".claude" / "agents"
        if not pdir.is_dir():
            self.notes.append(f"project {project}: no .claude/agents directory (uses personal agents)")
            return
        for f in sorted(pdir.glob("*.md")):
            mine = self.root / "agents" / f.name
            theirs = f.read_text(encoding="utf-8")
            if not mine.is_file():
                self.notes.append(f"project-only agent {f} (not compared)")
                continue
            a, b = mine.read_text(encoding="utf-8").rstrip().splitlines(), theirs.rstrip().splitlines()
            if a == b:
                self.notes.append(f"in sync: {f.name}")
                continue
            if ALLOW_MARKER in theirs:
                self.notes.append(f"allowed diff (marker): {f.name}")
                continue
            fa, fb = frontmatter("\n".join(a)) or {}, frontmatter("\n".join(b)) or {}
            keys = [k for k in ("model", "effort", "maxTurns", "tools") if fa.get(k) != fb.get(k)]
            delta = sum(1 for ln in difflib.unified_diff(a, b, lineterm="", n=0)
                        if ln[:1] in "+-" and not ln.startswith(("+++", "---")))
            self.problems.append(f"DRIFT {f}: differs from personal agents/{f.name} ({delta} changed lines"
                                 + (f"; frontmatter: {', '.join(f'{k} {fa.get(k)!r}->{fb.get(k)!r}' for k in keys)}" if keys else "")
                                 + f"); sync it or add '{ALLOW_MARKER}'")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=str(pathlib.Path(__file__).resolve().parents[1]))
    ap.add_argument("--project")
    ap.add_argument("--routing-only", action="store_true",
                    help="require all shared roles and compare routing, allowing project prose and turn limits")
    a = ap.parse_args(argv)
    if a.routing_only and not a.project:
        ap.error("--routing-only requires --project")
    d = Doctor(a.root)
    pol = d.load_policy()
    if pol is None:
        print("\n".join(d.problems))
        return 2
    agents = d.check_agents(pol)
    files = d.scan_files(pol, agents)
    d.check_text(pol, files)
    if a.routing_only:
        d.check_routing(pol, a.project)
    elif a.project:
        d.check_project(pol, a.project)
    for n in d.notes:
        print(f"note  {n}")
    for p in d.problems:
        print(p)
    print(f"config-doctor: {len(agents)} agents, {len(files)} files checked, {len(d.problems)} problem(s)")
    return 1 if d.problems else 0


if __name__ == "__main__":
    sys.exit(main())
