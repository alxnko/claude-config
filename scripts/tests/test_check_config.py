"""Tests for scripts/check-config.py (the configuration doctor). Stdlib only; fake repos in a temp dir."""
import json, pathlib, shutil, subprocess, sys, tempfile, unittest

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "check-config.py"

# The fixture reuses the real verification policy minus its phrase lists (those name real files).
VERIFICATION = {k: v for k, v in json.loads((REPO / "orchestration-policy.json").read_text())["verification"].items()
                if k not in ("required_phrases", "agent_phrases")}
VERIFICATION["review_by_change_type"] = {"docs_translations_formatting": "self-review", "ordinary": "sonnet-worker",
                                         "complex_fullstack": "interaction review",
                                         "auth_money_migrations_security": "opus-reviewer"}

POLICY = {
    "verification": VERIFICATION,
    "allowed_models": ["opus", "sonnet", "haiku"],
    "default_effort": "medium",
    "unmanaged_agent_prefixes": ["vendor-"],
    "agents": {"sonnet-worker": {"model": "sonnet", "maxTurns": 150},
               "opus-reviewer": {"model": "opus", "maxTurns": 120}},
    "managed_docs": ["CLAUDE.md", "skills/demo/SKILL.md"],
    "retired_rules": [{"pattern": "at most 3 concurrent", "replacement": "admission classes"},
                      {"pattern": "~?75 tool calls", "replacement": "checkpoint"}],
}


def agent(name, model="sonnet", effort="medium", turns=150, body="Body.\n", desc="Does things"):
    return f"---\nname: {name}\ndescription: {desc}\nmodel: {model}\neffort: {effort}\nmaxTurns: {turns}\n---\n\n{body}"


class Base(unittest.TestCase):
    def setUp(self):
        base = pathlib.Path("/var/tmp") if pathlib.Path("/var/tmp").is_dir() else None
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="doctor-", dir=base))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "cfg"
        self.write("orchestration-policy.json", json.dumps(POLICY))
        self.write("CLAUDE.md", "Use `sonnet-worker`. See ~/.claude/skills/demo/SKILL.md.\n")
        self.write("skills/demo/SKILL.md", "Read `other.md` first.\n")
        self.write("skills/demo/other.md", "ok\n")
        self.write("agents/sonnet-worker.md", agent("sonnet-worker"))
        self.write("agents/opus-reviewer.md", agent("opus-reviewer", model="opus", turns=120))
        self.write("scripts/gate-submit.sh", "# helper named by the verification policy\n")
        self.write("agents/vendor-thing.md", "no frontmatter, unmanaged\n")

    def write(self, rel, text, root=None):
        p = (root or self.root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    def run_doctor(self, *args, root=None):
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(root or self.root), *args],
                              capture_output=True, text=True)

    def assertProblem(self, p, text):
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn(text, p.stdout)


class TestVerification(Base):
    def test_missing_verification_is_a_problem(self):
        self.write("orchestration-policy.json", json.dumps({k: v for k, v in POLICY.items() if k != "verification"}))
        self.assertProblem(self.run_doctor(), "'verification' missing")

    def test_missing_phrase_is_a_problem(self):
        v = dict(VERIFICATION, required_phrases={"CLAUDE.md": ["one authoritative gate"]})
        self.write("orchestration-policy.json", json.dumps(dict(POLICY, verification=v)))
        self.assertProblem(self.run_doctor(), "must state 'one authoritative gate'")


class TestClean(Base):
    def test_clean_fixture_passes(self):
        p = self.run_doctor()
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("2 agents", p.stdout)

    def test_real_repo_is_clean(self):
        p = self.run_doctor(root=REPO)
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("0 problem(s)", p.stdout)


class TestFrontmatter(Base):
    def test_name_must_match_filename(self):
        self.write("agents/sonnet-worker.md", agent("sonnet-wrkr"))
        self.assertProblem(self.run_doctor(), "name 'sonnet-wrkr' != filename 'sonnet-worker'")

    def test_model_must_be_allowed(self):
        self.write("agents/sonnet-worker.md", agent("sonnet-worker", model="fable"))
        self.assertProblem(self.run_doctor(), "model 'fable' not in")

    def test_effort_must_match_policy(self):
        self.write("agents/sonnet-worker.md", agent("sonnet-worker", effort="high"))
        self.assertProblem(self.run_doctor(), "effort 'high' != policy 'medium'")

    def test_maxturns_must_equal_policy(self):
        self.write("agents/sonnet-worker.md", agent("sonnet-worker", turns=110))
        self.assertProblem(self.run_doctor(), "maxTurns 110 != policy 150")

    def test_maxturns_must_be_int(self):
        self.write("agents/sonnet-worker.md", agent("sonnet-worker", turns="lots"))
        self.assertProblem(self.run_doctor(), "maxTurns 'lots' is not an integer")

    def test_description_colon_space_rejected(self):
        self.write("agents/sonnet-worker.md", agent("sonnet-worker", desc="Worker: builds"))
        self.assertProblem(self.run_doctor(), "description contains ': '")

    def test_policy_agent_without_file(self):
        (self.root / "agents/opus-reviewer.md").unlink()
        self.assertProblem(self.run_doctor(), "policy agent 'opus-reviewer' has no agents/opus-reviewer.md")

    def test_agent_file_not_in_policy(self):
        self.write("agents/rogue-agent.md", agent("rogue-agent"))
        self.assertProblem(self.run_doctor(), "agents/rogue-agent.md: agent not listed")

    def test_bad_policy_exits_2(self):
        self.write("orchestration-policy.json", json.dumps({**POLICY, "agents": []}))
        self.assertEqual(self.run_doctor().returncode, 2)

    def test_policy_model_not_allowed(self):
        bad = json.loads(json.dumps(POLICY))
        bad["agents"]["sonnet-worker"]["model"] = "gpt"
        self.write("orchestration-policy.json", json.dumps(bad))
        self.assertProblem(self.run_doctor(), "agent 'sonnet-worker': model must be one of")


class TestReferences(Base):
    def test_missing_home_reference(self):
        self.write("CLAUDE.md", "See ~/.claude/skills/demo/MISSING.md now.\n")
        self.assertProblem(self.run_doctor(), "CLAUDE.md:1: reference ~/.claude/skills/demo/MISSING.md does not exist")

    def test_untracked_home_reference_ignored(self):
        self.write("CLAUDE.md", "Transcripts live in ~/.claude/projects/x.\n")
        self.assertEqual(self.run_doctor().returncode, 0)

    def test_missing_sibling_reference(self):
        self.write("skills/demo/SKILL.md", "Read `gone.md` first.\n")
        self.assertProblem(self.run_doctor(), "sibling reference gone.md does not exist")

    def test_unknown_agent_type(self):
        self.write("CLAUDE.md", "Dispatch `sonnet-wizard`.\n")
        self.assertProblem(self.run_doctor(), "unknown agent type 'sonnet-wizard'")

    def test_doc_table_must_match_policy(self):
        self.write("CLAUDE.md", "| `sonnet-worker` | sonnet | 110 | default |\n")
        self.assertProblem(self.run_doctor(), "table says sonnet-worker = sonnet/110, policy sonnet/150")


class TestContradictions(Base):
    def test_retired_rule_in_doc(self):
        self.write("skills/demo/SKILL.md", "Run At Most 3 Concurrent builders.\n")
        self.assertProblem(self.run_doctor(), "skills/demo/SKILL.md:1: retired rule /at most 3 concurrent/")

    def test_retired_rule_in_agent(self):
        self.write("agents/sonnet-worker.md", agent("sonnet-worker", body="Hand off at ~75 tool calls.\n"))
        self.assertProblem(self.run_doctor(), "agents/sonnet-worker.md:9: retired rule")

    def test_unmanaged_agent_not_scanned(self):
        self.write("agents/vendor-thing.md", "at most 3 concurrent\n")
        self.assertEqual(self.run_doctor().returncode, 0)


class TestWaveBatching(Base):
    WAVE = {"builder_stop_state": "review-ready", "review_ready_means": "pushed and scoped checks green",
            "batch_unit": "one capability family", "one_interaction_review": True, "one_gate": True,
            "fixers_edit_batch_branch": True, "drop_red_member_rule": True,
            "preserve_member_refs_until_merge": True,
            "integration_review_required_when": ["conflict resolutions"], "dropped_member_requires": ["re-verification"],
            "mentioned_in": {"CLAUDE.md": "Wave batches"}}

    def policy(self, **over):
        pol = dict(POLICY, agent_states=["review-ready"], wave_batching=dict(self.WAVE, **over))
        self.write("orchestration-policy.json", json.dumps(pol))

    def test_valid_wave_policy_passes(self):
        self.policy(); self.write("CLAUDE.md", "Use `sonnet-worker`. Wave batches: x\n")
        self.assertEqual(self.run_doctor().returncode, 0)

    def test_doc_must_mention_rule(self):
        self.policy()
        self.assertProblem(self.run_doctor(), "CLAUDE.md must mention 'Wave batches'")

    def test_flag_must_be_true(self):
        self.policy(one_gate=False); self.write("CLAUDE.md", "Wave batches\n")
        self.assertProblem(self.run_doctor(), "wave_batching.one_gate must be true")

    def test_stop_state_must_be_known(self):
        self.policy(builder_stop_state="done"); self.write("CLAUDE.md", "Wave batches\n")
        self.assertProblem(self.run_doctor(), "not an agent state")

    def test_real_repo_has_wave_policy(self):
        self.assertIn("wave_batching", json.loads((REPO / "orchestration-policy.json").read_text()))

    def test_separate_gating_text_is_contradiction(self):
        real = json.loads((REPO / "orchestration-policy.json").read_text())
        self.write("orchestration-policy.json", json.dumps(dict(POLICY, retired_rules=real["retired_rules"])))
        self.write("CLAUDE.md", "Every PR must be gated separately.\n")
        self.assertProblem(self.run_doctor(), "CLAUDE.md:1: retired rule")


class TestProjectDrift(Base):
    def setUp(self):
        super().setUp()
        self.proj = self.tmp / "proj"

    def test_shared_routing(self):
        def check():
            return self.run_doctor("--project", str(self.proj), "--routing-only")

        self.assertProblem(check(), "missing project agent")
        self.write(".claude/agents/opus-reviewer.md", agent("opus-reviewer", model="opus"), root=self.proj)
        path = ".claude/agents/sonnet-worker.md"
        self.write(path, agent("sonnet-worker", turns=300, desc="Does things Local exception.",
                               body="Local handoff."), root=self.proj)
        result = check()
        self.assertEqual(result.returncode, 0, result.stdout)
        for key, value in [("model", "opus"), ("effort", "high"), ("description", "stale"),
                           ("maxTurns", "0"), ("tools", "Bash"), ("permissionMode", "plan")]:
            with self.subTest(key=key):
                lines = agent("sonnet-worker", body="# config-doctor: allow-diff").splitlines()
                lines = [line for line in lines if not line.startswith(key + ":")]
                lines.insert(2, f"{key}: {value}")
                self.write(path, "\n".join(lines), root=self.proj)
                self.assertProblem(check(), key)

    def test_in_sync(self):
        self.write(".claude/agents/sonnet-worker.md", agent("sonnet-worker"), root=self.proj)
        p = self.run_doctor("--project", str(self.proj))
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("in sync: sonnet-worker.md", p.stdout)

    def test_drift_reported_not_overwritten(self):
        f = self.write(".claude/agents/sonnet-worker.md", agent("sonnet-worker", turns=110, body="Old.\n"), root=self.proj)
        before = f.read_text()
        p = self.run_doctor("--project", str(self.proj))
        self.assertProblem(p, "DRIFT")
        self.assertIn("maxTurns '150'->'110'", p.stdout)
        self.assertEqual(f.read_text(), before)

    def test_allow_diff_marker(self):
        self.write(".claude/agents/sonnet-worker.md",
                   agent("sonnet-worker", body="# config-doctor: allow-diff\nProject rules.\n"), root=self.proj)
        p = self.run_doctor("--project", str(self.proj))
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("allowed diff (marker): sonnet-worker.md", p.stdout)

    def test_project_only_agent_noted(self):
        self.write(".claude/agents/local-helper.md", agent("local-helper"), root=self.proj)
        p = self.run_doctor("--project", str(self.proj))
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("project-only agent", p.stdout)

    def test_no_agents_dir(self):
        self.proj.mkdir()
        p = self.run_doctor("--project", str(self.proj))
        self.assertEqual(p.returncode, 0)
        self.assertIn("no .claude/agents directory", p.stdout)


class TestSectionRefs(Base):
    def test_section_ref_resolves(self):
        self.write("skills/demo/other.md", "# Other\n## 5. Integration\n## Review routing\n")
        self.write("skills/demo/SKILL.md", "See `other.md` § Review routing and other.md § 5.\n")
        self.assertEqual(self.run_doctor().returncode, 0, self.run_doctor().stdout)

    def test_missing_named_section(self):
        self.write("skills/demo/SKILL.md", "## Intro\nSee `other.md` § Admission.\n")
        self.assertProblem(self.run_doctor(), "§ Admission has no matching heading in other.md")

    def test_missing_numbered_section_same_file(self):
        self.write("skills/demo/SKILL.md", "## 1. Plan\nSee § 7.\n")
        self.assertProblem(self.run_doctor(), "§ 7 has no matching heading in SKILL.md")


# Real retired_rules against the real pre-modernization wording (commit 01bf1ed).
OLD = "01bf1ed"
OLD_HITS = [
    ("CLAUDE.md", 24, "75 tool"), ("CLAUDE.md", 24, "split by platform"),
    ("skills/shipping-to-merge/SKILL.md", 25, "FULL verify"),
    ("skills/shipping-to-merge/SKILL.md", 47, "open the PR only when"),
    ("skills/shipping-to-merge/SKILL.md", 53, "re-run the"),
    ("skills/shipping-to-merge/SKILL.md", 157, "full gate is mandatory"),
    ("skills/shipping-to-merge/SKILL.md", 169, "re-run the"),
    ("skills/shipping-to-merge/SKILL.md", 178, "cap at 3"),
    ("skills/shipping-to-merge/SKILL.md", 190, "full gate green"),
    ("skills/shipping-to-merge/resolving-conflicts.md", 47, "re-run the"),
    ("skills/shipping-to-merge/delegating-to-subagents.md", 8, "COMPLETE pre-PR gate"),
    ("skills/shipping-to-merge/delegating-to-subagents.md", 12, "dispatch a reviewer"),
    ("skills/shipping-to-merge/delegating-to-subagents.md", 13, "ionice"),
    ("skills/shipping-to-merge/delegating-to-subagents.md", 46, "at most 3 concurrent"),
    ("skills/shipping-to-merge/delegating-to-subagents.md", 62, "1,500"),
    ("skills/shipping-to-merge/delegating-to-subagents.md", 65, "75 tool"),
    ("agents/sonnet-worker.md", 14, "ionice"), ("agents/sonnet-worker.md", 18, "75 tool"),
    ("agents/sonnet-worker.md", 19, "unless the brief"), ("agents/haiku-worker.md", 14, "ionice"),
    ("agents/opus-worker.md", 17, "75 tool"), ("agents/opus-worker.md", 18, "unless the brief"),
]


class TestRealOldWording(Base):
    def test_policy_denylist_catches_old_files(self):
        files = sorted({f for f, _, _ in OLD_HITS} | {"README.md"})
        for f in files:
            g = subprocess.run(["git", "-C", str(REPO), "show", f"{OLD}:{f}"], capture_output=True, text=True)
            if g.returncode:
                self.skipTest(f"commit {OLD} not available: {g.stderr.strip()}")
            self.write(f, g.stdout)
        self.write("orchestration-policy.json", (REPO / "orchestration-policy.json").read_text())
        out = self.run_doctor().stdout
        for f, n, text in OLD_HITS:
            hits = [ln for ln in out.splitlines() if ln.startswith(f"ERROR {f}:{n}: retired rule")]
            self.assertTrue(hits, f"no retired-rule hit at {f}:{n} ({text})\n{out}")
            line = (self.root / f).read_text().splitlines()[n - 1]
            self.assertIn(text.lower(), line.lower(), f"{f}:{n} is not the expected old line")


if __name__ == "__main__":
    unittest.main()

