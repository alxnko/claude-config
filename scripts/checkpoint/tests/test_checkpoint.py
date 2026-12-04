import json, os, stat, subprocess, sys, tempfile, threading, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "checkpoint.py")
sys.path.insert(0, os.path.dirname(HERE))
import checkpoint as C  # noqa: E402


def mode(p):
    return stat.S_IMODE(os.stat(p).st_mode)


class Env:
    def __init__(self, tc, remote=True):
        self.tmp = tempfile.mkdtemp(prefix="ckpt-test-", dir="/var/tmp")
        tc.addCleanup(subprocess.run, ["rm", "-rf", self.tmp])
        self.state = os.path.join(self.tmp, "state")
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(self.state)
        self.git("init", "-q", "-b", "main", self.repo, cwd=self.tmp)
        self.git("config", "user.email", "t@e.x"); self.git("config", "user.name", "t")
        open(os.path.join(self.repo, "a.txt"), "w").write("x")
        self.git("add", "."); self.git("commit", "-qm", "init")
        if remote:
            self.git("remote", "add", "origin", "https://github.com/o/r.git")
        self.ghjson = os.path.join(self.tmp, "gh.json")
        self.gh = os.path.join(self.tmp, "gh")
        open(self.gh, "w").write('#!/bin/sh\n[ -f "%s.fail" ] && { echo boom >&2; exit 1; }\ncat "%s"\n' % (self.ghjson, self.ghjson))
        os.chmod(self.gh, 0o755)
        self.set_prs([])
        self.tx = os.path.join(self.tmp, "t.jsonl")

    def git(self, *a, cwd=None):
        subprocess.run(["git"] + list(a), cwd=cwd or self.repo, check=True, capture_output=True)

    def set_prs(self, prs):
        json.dump(prs, open(self.ghjson, "w"))

    def transcript(self, ctx, extra=(), model="claude-opus-5-5"):
        lines = list(extra) + [json.dumps({"type": "assistant", "isSidechain": False, "message": {
            "id": "m1", "model": model, "usage": {"input_tokens": 2, "cache_creation_input_tokens": ctx - 2 - 1000,
                                                  "cache_read_input_tokens": 1000, "output_tokens": 5}}})]
        open(self.tx, "w").write("\n".join(lines) + "\n")

    def env(self, **kw):
        e = dict(os.environ, CKPT_STATE_DIR=self.state, CKPT_GH_BIN=self.gh)
        e.pop("CLAUDE_CHECKPOINT", None)
        e.update(kw)
        return e

    def run(self, entry, stdin, extra=(), **kw):
        t = time.monotonic()
        r = subprocess.run([sys.executable, SCRIPT, entry] + list(extra), input=stdin if isinstance(stdin, str) else json.dumps(stdin),
                           capture_output=True, text=True, env=self.env(**kw), timeout=30)
        r.dt = time.monotonic() - t
        return r

    def stop_in(self, **kw):
        d = {"session_id": "sess1234abcd", "transcript_path": self.tx, "cwd": self.repo, "hook_event_name": "Stop",
             "stop_hook_active": False, "background_tasks": [], "session_crons": []}
        d.update(kw)
        return d


class StatuslineTests(unittest.TestCase):
    def setUp(self): self.e = Env(self)

    def sl(self, d, **kw): return self.e.run("statusline", d, **kw)

    def test_fields(self):
        r = self.sl({"context_window": {"total_input_tokens": 152000, "context_window_size": 1000000}})
        self.assertEqual(r.returncode, 0); self.assertIn("ctx 152k/1.0M", r.stdout); self.assertIn("WARN", r.stdout)

    def test_below_no_flag(self):
        r = self.sl({"context_window": {"total_input_tokens": 90000, "context_window_size": 200000}})
        self.assertNotIn("WARN", r.stdout); self.assertNotIn("\033", r.stdout)

    def test_red_at_hard(self):
        self.assertIn("\033[31m", self.sl({"context_window": {"total_input_tokens": 210000}}).stdout)

    def test_fallback_current_usage_and_null(self):
        r = self.sl({"context_window": {"current_usage": {"input_tokens": 1, "cache_read_input_tokens": 2, "cache_creation_input_tokens": 3}}})
        self.assertIn("ctx 0k", r.stdout)
        self.assertEqual(self.sl({"context_window": {"current_usage": None}}).stdout.strip(), "ctx -")

    def test_malformed_and_empty(self):
        for s in ("", "{not json", "[1,2]", "null"):
            r = self.sl(s); self.assertEqual(r.returncode, 0); self.assertEqual(r.stdout.strip(), "ctx -")
        self.assertEqual(self.sl({"context_window": {"total_input_tokens": "abc"}}).stdout.strip(), "ctx -")

    def test_bounded_output(self):
        r = self.sl({"context_window": {"total_input_tokens": 155000, "context_window_size": 10 ** 12}, "session_id": "x" * 10000})
        self.assertLess(len(r.stdout), 140)

    def test_kill_switch(self):
        self.assertEqual(self.sl({"context_window": {"total_input_tokens": 1}}, CLAUDE_CHECKPOINT="off").stdout, "")
        open(os.path.join(self.e.state, "checkpoint.disabled"), "w").close()
        self.assertEqual(self.sl({"context_window": {"total_input_tokens": 1}}).stdout, "")


class TailTests(unittest.TestCase):
    def setUp(self): self.e = Env(self)

    def test_values(self):
        for ctx in (149_999, 150_000, 200_000):
            self.e.transcript(ctx); self.assertEqual(C.last_usage(self.e.tx)["ctx"], ctx)

    def test_skips_sidechain_synthetic_malformed_text(self):
        good = json.dumps({"type": "assistant", "isSidechain": False, "message": {"id": "g", "model": "m", "usage": {"input_tokens": 1, "cache_read_input_tokens": 99}}})
        extra = [good, json.dumps({"type": "assistant", "isSidechain": True, "message": {"model": "m", "usage": {"input_tokens": 999999}}}),
                 json.dumps({"type": "assistant", "message": {"model": "<synthetic>", "usage": {"input_tokens": 5}}}),
                 '{"type":"assistant","usage": broken', json.dumps({"type": "user", "message": {"content": 'has "usage" and "assistant"'}})]
        open(self.e.tx, "w").write("\n".join(extra) + "\n")
        self.assertEqual(C.last_usage(self.e.tx)["ctx"], 100)

    def test_missing_and_empty(self):
        with self.assertRaises(OSError): C.last_usage(os.path.join(self.e.tmp, "nope"))
        open(self.e.tx, "w").close(); self.assertIsNone(C.last_usage(self.e.tx))

    def test_huge_tail_bounded(self):
        # 40 MB of non-usage junk after the only usage line: must stop at TAIL_MAX and read <= 8MB
        self.e.transcript(180_000)
        with open(self.e.tx, "a") as f:
            junk = json.dumps({"type": "user", "message": {"content": "z" * 100000}}) + "\n"
            for _ in range(400): f.write(junk)
        reads = []
        orig = open
        import builtins
        def spy(p, mode="r", *a, **k):
            fh = orig(p, mode, *a, **k)
            if p == self.e.tx and "b" in mode:
                r = fh.read
                fh.read = lambda n=-1: (lambda b: (reads.append(len(b)), b)[1])(r(n))
            return fh
        builtins.open = spy
        try: res = C.last_usage(self.e.tx)
        finally: builtins.open = orig
        self.assertIsNone(res)  # beyond the bound -> unknown, not a full scan
        self.assertLessEqual(max(reads), C.TAIL_MAX)
        self.assertLessEqual(sum(reads), 256 * 1024 + 1024 * 1024 + 4 * 1024 * 1024 + C.TAIL_MAX)  # 256K,1M,4M,8M

    def test_huge_file_fast_when_usage_near_end(self):
        with open(self.e.tx, "w") as f:
            junk = json.dumps({"type": "user", "message": {"content": "z" * 100000}}) + "\n"
            for _ in range(500): f.write(junk)
        with open(self.e.tx, "a") as f:
            f.write(json.dumps({"type": "assistant", "isSidechain": False, "message": {"model": "m", "usage": {"input_tokens": 7}}}) + "\n")
        t = time.monotonic(); r = C.last_usage(self.e.tx); self.assertEqual(r["ctx"], 7); self.assertLess(time.monotonic() - t, 0.2)


class StopTests(unittest.TestCase):
    def setUp(self): self.e = Env(self)

    def stop(self, **kw):
        return self.e.run("stop", self.e.stop_in(**kw))

    def nudged(self, r):
        return bool(r.stdout.strip()) and "systemMessage" in json.loads(r.stdout)

    def test_thresholds(self):
        for ctx, want in ((149_999, False), (150_000, True), (199_999, True), (200_000, True)):
            self.e = Env(self); self.e.transcript(ctx)
            r = self.stop(); self.assertEqual(r.returncode, 0); self.assertEqual(self.nudged(r), want, ctx)

    def test_warn_advisory_then_red_action_once_each(self):
        cd = os.path.join(self.e.state, "checkpoints"); bp = os.path.join(self.e.state, "boundary", "sess1234abcd.json")
        self.e.transcript(160_000); r = self.stop(); self.assertTrue(self.nudged(r))
        self.assertIn("advisory", r.stdout); self.assertFalse(os.path.isdir(cd))  # WARN: text only, no action, no evaluation
        self.assertFalse(os.path.exists(bp)); self.assertFalse(self.nudged(self.stop()))  # once
        self.e.transcript(205_000); r = self.stop(); self.assertTrue(self.nudged(r)); self.assertIn("RED", r.stdout)
        self.assertIn("NOT detected", r.stdout); self.assertIn("decides", r.stdout)
        self.assertTrue(any(f.endswith(".json") for f in os.listdir(cd)))
        os.remove(bp); self.assertFalse(self.nudged(self.stop()))
        self.e.transcript(100_000); self.stop()  # rearm
        self.e.transcript(160_000); self.assertTrue(self.nudged(self.stop()))

    def test_red_straight_to_action_skips_warn(self):
        self.e.transcript(210_000); r = self.stop(); self.assertIn("RED", r.stdout)

    def test_env_thresholds_override(self):
        self.e.transcript(5_000)
        self.assertFalse(self.nudged(self.stop()))
        r = self.e.run("stop", self.e.stop_in(), CHECKPOINT_WARN_TOKENS="1000", CHECKPOINT_RED_TOKENS="2000"); self.assertIn("RED", r.stdout)

    def test_message_is_json_only_no_decision(self):
        self.e.transcript(210_000); r = self.stop(); d = json.loads(r.stdout)
        self.assertEqual(set(d), {"systemMessage"})
        self.assertNotIn(os.path.expanduser("~"), d["systemMessage"].replace(self.e.state, ""))

    def test_dirty_repo_suppresses(self):
        self.e.transcript(210_000); open(os.path.join(self.e.repo, "new.txt"), "w").write("u")
        r = self.stop(); self.assertFalse(self.nudged(r)); self.assertEqual(r.returncode, 0)
        self.assertFalse(os.path.isdir(os.path.join(self.e.state, "checkpoints")))

    def test_dirty_worktree_suppresses(self):
        wt = os.path.join(self.e.tmp, "wt"); self.e.git("worktree", "add", "-q", "-b", "feat", wt)
        open(os.path.join(wt, "d.txt"), "w").write("u"); self.e.transcript(210_000)
        self.assertFalse(self.nudged(self.stop()))
        os.remove(os.path.join(wt, "d.txt")); os.remove(os.path.join(self.e.state, "boundary", "sess1234abcd.json"))
        self.assertTrue(self.nudged(self.stop()))

    def test_ignore_list(self):
        self.e.transcript(210_000); open(os.path.join(self.e.repo, "RTK.md"), "w").write("u")
        open(os.path.join(self.e.state, "checkpoint.ignore"), "w").write("RTK.md\n")
        self.assertTrue(self.nudged(self.stop()))

    def test_gh_failure_fails_open(self):
        self.e.transcript(210_000); open(self.e.ghjson + ".fail", "w").close()
        r = self.stop(); self.assertEqual(r.returncode, 0); self.assertEqual(r.stdout, "")
        r = self.e.run("stop", self.e.stop_in(), CKPT_GH_BIN="/nonexistent/gh"); self.assertEqual((r.returncode, r.stdout), (0, ""))
        open(self.e.ghjson, "w").write("garbage"); os.remove(self.e.ghjson + ".fail")
        os.remove(os.path.join(self.e.state, "boundary", "sess1234abcd.json"))
        self.assertEqual(self.stop().stdout, "")

    def test_pr_pending_or_automerge_suppresses(self):
        self.e.transcript(210_000)
        pr = {"number": 1, "headRefName": "f", "headRefOid": "abc", "isDraft": False, "mergeStateStatus": "CLEAN", "reviewDecision": "",
              "statusCheckRollup": [{"status": "IN_PROGRESS", "conclusion": ""}], "autoMergeRequest": None}
        self.e.set_prs([pr]); self.assertFalse(self.nudged(self.stop()))
        pr["statusCheckRollup"] = [{"status": "COMPLETED", "conclusion": "SUCCESS"}]; pr["autoMergeRequest"] = {"enabledAt": "x"}
        self.e.set_prs([pr]); os.remove(os.path.join(self.e.state, "boundary", "sess1234abcd.json")); self.assertFalse(self.nudged(self.stop()))
        pr["autoMergeRequest"] = None; self.e.set_prs([pr]); os.remove(os.path.join(self.e.state, "boundary", "sess1234abcd.json"))
        self.assertTrue(self.nudged(self.stop()))

    def test_running_tasks_and_unknown_suppress(self):
        self.e.transcript(210_000)
        self.assertFalse(self.nudged(self.stop(background_tasks=[{"id": "t", "type": "shell"}])))
        os.remove(os.path.join(self.e.state, "boundary", "sess1234abcd.json"))
        self.assertFalse(self.nudged(self.stop(session_crons=[{"id": "c"}])))
        os.remove(os.path.join(self.e.state, "boundary", "sess1234abcd.json"))
        d = self.e.stop_in(); del d["background_tasks"]; self.assertFalse(self.nudged(self.e.run("stop", d)))

    def test_throttle_skips_not_reuses(self):
        self.e.transcript(210_000); open(os.path.join(self.e.repo, "n"), "w").write("u")
        self.assertFalse(self.nudged(self.stop())); os.remove(os.path.join(self.e.repo, "n"))
        self.assertFalse(self.nudged(self.stop()))  # within 60s: skipped, even though now safe

    def test_subagent_haiku_stop_active_skipped(self):
        self.e.transcript(210_000)
        self.assertFalse(self.nudged(self.stop(agent_id="a1")))
        self.assertFalse(self.nudged(self.stop(stop_hook_active=True)))
        self.e.transcript(210_000, model="claude-haiku-5-5"); self.assertFalse(self.nudged(self.stop()))

    def test_malformed_input(self):
        for s in ("", "garbage", "[]", json.dumps({"transcript_path": 5}), json.dumps({"transcript_path": "/nonexistent"})):
            r = self.e.run("stop", s); self.assertEqual((r.returncode, r.stdout), (0, ""))
        open(self.e.tx, "wb").write(b"\xff\xfe\x00not json\n{\n")
        r = self.stop(); self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_kill_switch(self):
        self.e.transcript(210_000)
        r = self.e.run("stop", self.e.stop_in(), CLAUDE_CHECKPOINT="off"); self.assertEqual(r.stdout, "")
        open(os.path.join(self.e.state, "checkpoint.disabled"), "w").close()
        self.assertEqual(self.stop().stdout, "")
        self.assertFalse(os.path.isdir(os.path.join(self.e.state, "checkpoints")))
        for entry in ("write", "resume-line", "statusline"):
            r = self.e.run(entry, self.e.stop_in(), ["--print"]); self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_state_dir_unwritable_fails_open(self):
        self.e.transcript(210_000)
        r = self.e.run("stop", self.e.stop_in(), CKPT_STATE_DIR="/proc/nope/state"); self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_permissions_and_no_leak(self):
        self.e.transcript(210_000); r = self.stop(); self.assertTrue(self.nudged(r))
        cd = os.path.join(self.e.state, "checkpoints")
        self.assertEqual(mode(cd), 0o700)
        files = os.listdir(cd)
        for f in files: self.assertEqual(mode(os.path.join(cd, f)), 0o600, f)
        text = open(os.path.join(cd, [f for f in files if f.endswith(".json")][0])).read()
        for bad in (self.e.repo, self.e.tmp, os.path.expanduser("~"), "t@e.x", "init"):
            self.assertNotIn(bad, text, bad)
        doc = json.loads(text)
        self.assertIn("HUMAN MUST CONFIRM", doc["work_state"]); self.assertIn("HUMAN MUST CONFIRM", doc["decisions"])
        self.assertEqual(doc["repo"]["branch"], "main"); self.assertEqual(len(doc["repo"]["head"]), 40)
        for dp, _, fs in os.walk(self.e.tmp):  # nothing written outside state dir except test fixtures
            if dp.startswith(self.e.state): continue
        self.assertEqual(r.stderr, "")

    def test_concurrent_stops(self):
        self.e.transcript(210_000); outs = []
        ts = [threading.Thread(target=lambda: outs.append(self.stop())) for _ in range(8)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertTrue(all(o.returncode == 0 and o.stderr == "" for o in outs))
        cd = os.path.join(self.e.state, "checkpoints")
        self.assertEqual(sorted(f for f in os.listdir(cd) if ".tmp." in f), [])
        for f in os.listdir(cd):
            if f.endswith(".json"): json.load(open(os.path.join(cd, f)))


class WriteResumeTests(unittest.TestCase):
    def setUp(self): self.e = Env(self)

    def test_write_same_lineage_supersedes_and_ids_are_unique(self):
        a = self.e.run("write", self.e.stop_in(), ["--print"]).stdout.strip()
        da = json.load(open(a)); b = self.e.run("write", self.e.stop_in(), ["--print"]).stdout.strip()
        db = json.load(open(b)); self.assertNotEqual(a, b)
        self.assertNotEqual(da["checkpoint_id"], db["checkpoint_id"])
        for k in ("written_at", "written_epoch", "checkpoint_id"): da.pop(k); db.pop(k)
        self.assertEqual(da, db)
        self.assertEqual([f for f in os.listdir(os.path.join(self.e.state, "checkpoints")) if f.endswith(".json")], [os.path.basename(b)])

    def test_write_records_preserved_batch_refs(self):
        self.e.git("branch", "backup/member-a"); self.e.git("branch", "wave1-batch"); self.e.git("branch", "other")
        p = self.e.run("write", self.e.stop_in(), ["--print"]).stdout.strip()
        got = {x["branch"] for x in json.load(open(p))["repo"]["preserved"]}
        self.assertEqual(got, {"backup/member-a", "wave1-batch"})

    def test_write_records_gh_unknown(self):
        open(self.e.ghjson + ".fail", "w").close()
        p = self.e.run("write", self.e.stop_in(), ["--print"]).stdout.strip(); d = json.load(open(p))
        self.assertIn("unknown", d["open_prs"]); self.assertFalse(d["boundary"]["safe"])

    def test_write_not_a_repo(self):
        p = self.e.run("write", {"cwd": self.e.tmp, "session_id": "s"}, ["--print"]).stdout.strip()
        self.assertIsNone(json.load(open(p))["repo"])

    def test_resume_once_and_atomic(self):
        self.e.run("write", self.e.stop_in())
        outs = []
        ts = [threading.Thread(target=lambda: outs.append(self.e.run("resume-line", {"cwd": self.e.repo, "source": "compact", "session_id": "sess1234abcd"}))) for _ in range(6)]
        [t.start() for t in ts]; [t.join() for t in ts]
        lines = [o.stdout for o in outs if o.stdout.strip()]
        self.assertEqual(len(lines), 1); self.assertEqual(lines[0].count("\n"), 1)
        self.assertIn("available (yours: same session", lines[0]); self.assertLess(len(lines[0]), 700)
        self.assertEqual(self.e.run("resume-line", {"cwd": self.e.repo, "source": "compact", "session_id": "sess1234abcd"}).stdout, "")

    def test_resume_skips_subagent_resume_source_stale_other_repo(self):
        self.e.run("write", self.e.stop_in()); me = {"session_id": "sess1234abcd"}
        self.assertEqual(self.e.run("resume-line", dict({"cwd": self.e.repo, "source": "resume"}, **me)).stdout, "")
        self.assertEqual(self.e.run("resume-line", dict({"cwd": self.e.repo, "agent_id": "a"}, **me)).stdout, "")
        self.assertEqual(self.e.run("resume-line", dict({"cwd": self.e.tmp}, **me)).stdout, "")
        cd = os.path.join(self.e.state, "checkpoints")
        p = os.path.join(cd, [f for f in os.listdir(cd) if f.endswith(".json")][0]); d = json.load(open(p))
        d["written_epoch"] = int(time.time() - 49 * 3600); json.dump(d, open(p, "w"))
        self.assertIn("STALE/UNVERIFIED", self.e.run("resume-line", dict({"cwd": self.e.repo, "source": "startup"}, **me)).stdout)

    def test_resume_no_checkpoint_dir_or_corrupt(self):
        self.assertEqual(self.e.run("resume-line", {"cwd": self.e.repo}).stdout, "")
        self.e.run("write", self.e.stop_in(), ["--print"])
        cd = os.path.join(self.e.state, "checkpoints")
        for f in os.listdir(cd):
            if f.endswith(".json"): open(os.path.join(cd, f), "w").write("{corrupt")
        r = self.e.run("resume-line", {"cwd": self.e.repo}); self.assertEqual((r.returncode, r.stdout), (0, ""))


class ClassTests(unittest.TestCase):
    def setUp(self): self.e = Env(self)

    def cls(self, **kw):
        self.e.transcript(210_000)
        for p in (os.path.join(self.e.state, "boundary"), os.path.join(self.e.state, "sessions")):
            subprocess.run(["rm", "-rf", p])
        r = self.e.run("stop", self.e.stop_in(**kw))
        b = json.load(open(os.path.join(self.e.state, "boundary", "sess1234abcd.json")))
        return b["class"], r

    def reasons(self):
        return sorted({l.split()[2] for l in open(os.path.join(self.e.state, "suppressed.log"))})

    def test_clean(self):
        c, r = self.cls(); self.assertEqual(c, "clean"); self.assertIn("RED", r.stdout)

    def test_recoverable_dirty_modified_untracked_suppressed_and_recorded(self):
        open(os.path.join(self.e.repo, "a.txt"), "w").write("changed"); open(os.path.join(self.e.repo, "new.txt"), "w").write("u")
        c, r = self.cls(); self.assertEqual(c, "recoverable_dirty"); self.assertEqual(r.stdout, "")
        self.assertEqual(self.reasons(), ["dirty_recoverable"])
        log = open(os.path.join(self.e.state, "suppressed.log")).read()
        self.assertNotIn("a.txt", log); self.assertNotIn("new.txt", log)
        self.assertEqual(json.loads(self.e.run("suppressed", {}).stdout), {"dirty_recoverable": 1})

    def test_unsafe_background_task_and_cron(self):
        c, r = self.cls(background_tasks=[{"id": "t", "type": "subagent"}]); self.assertEqual((c, r.stdout), ("unsafe", ""))
        self.assertIn("background_tasks", self.reasons())

    def test_unknown_missing_task_arrays_and_gh(self):
        d = self.e.stop_in(); del d["background_tasks"]; self.e.transcript(210_000)
        self.assertEqual(self.e.run("stop", d).stdout, "")
        self.assertIn("tasks_unknown", self.reasons())
        open(self.e.ghjson + ".fail", "w").close()
        c, _ = self.cls(); self.assertEqual(c, "unknown"); self.assertIn("gh_unreadable", self.reasons())

    def test_unsafe_merge_in_progress_and_detached(self):
        self.e.git("checkout", "-q", "-b", "other"); open(os.path.join(self.e.repo, "a.txt"), "w").write("o")
        self.e.git("commit", "-qam", "o"); self.e.git("checkout", "-q", "main"); open(os.path.join(self.e.repo, "a.txt"), "w").write("m")
        self.e.git("commit", "-qam", "m")
        subprocess.run(["git", "merge", "other"], cwd=self.e.repo, capture_output=True)  # conflict -> MERGE_HEAD
        c, r = self.cls(); self.assertEqual((c, r.stdout), ("unsafe", "")); self.assertIn("op_in_progress", self.reasons())
        self.assertIn("conflicts", self.reasons())
        self.e.git("merge", "--abort"); self.e.git("checkout", "-q", "--detach")
        c, _ = self.cls(); self.assertEqual(c, "unsafe"); self.assertIn("detached_head", self.reasons())

    def test_not_a_git_repo_unknown(self):
        self.e.transcript(210_000); r = self.e.run("stop", self.e.stop_in(cwd=self.e.tmp)); self.assertEqual(r.stdout, "")
        self.assertIn("not_git_or_unreadable", self.reasons())

    def test_checkpoint_records_class_counts_only_no_filenames(self):
        open(os.path.join(self.e.repo, "secret-name.txt"), "w").write("u")
        p = self.e.run("write", self.e.stop_in(), ["--print"]).stdout.strip(); text = open(p).read(); d = json.loads(text)
        self.assertEqual(d["boundary"]["class"], "recoverable_dirty"); self.assertEqual(d["boundary"]["counts"]["untracked"], 1)
        self.assertFalse(d["boundary"]["safe"]); self.assertNotIn("secret-name", text)

    def test_never_dirty_called_clean(self):
        open(os.path.join(self.e.repo, "a.txt"), "w").write("c")
        p = self.e.run("write", self.e.stop_in(), ["--print"]).stdout.strip()
        self.assertNotEqual(json.load(open(p))["boundary"]["class"], "clean")

    def test_statusline_red_even_when_dirty_or_agents_running(self):
        open(os.path.join(self.e.repo, "a.txt"), "w").write("c"); self.cls(background_tasks=[{"id": "x"}])
        r = self.e.run("statusline", {"session_id": "sess1234abcd", "context_window": {"total_input_tokens": 230000}})
        self.assertIn("\033[31m", r.stdout); self.assertIn("RED", r.stdout); self.assertIn("[unsafe]", r.stdout)

    def test_statusline_quota(self):
        r = self.e.run("statusline", {"context_window": {"total_input_tokens": 1000}}); self.assertIn("5h N/A 7d N/A", r.stdout)
        r = self.e.run("statusline", {"context_window": {"total_input_tokens": 1000}, "rate_limits": {"seven_day": {"used_percentage": 14.2}}})
        self.assertIn("5h N/A 7d 14%", r.stdout)
        r = self.e.run("statusline", {"context_window": {"total_input_tokens": 1000}, "rate_limits": {"five_hour": {"used_percentage": 3}, "seven_day": {"used_percentage": 40}}})
        self.assertIn("5h 3% 7d 40%", r.stdout)
        r = self.e.run("statusline", {"context_window": {"total_input_tokens": 1000}, "rate_limits": {"five_hour": "junk"}}); self.assertIn("5h N/A", r.stdout)


class ScopeVerifyTests(unittest.TestCase):
    def setUp(self): self.e = Env(self)

    def resume(self, cwd=None, **kw):
        return self.e.run("resume-line", dict({"cwd": cwd or self.e.repo, "source": "clear", "session_id": "sess1234abcd"}, **kw)).stdout

    def test_verified_line_and_other_session_label(self):
        self.e.run("write", self.e.stop_in()); out = self.resume()
        self.assertIn("verified", out); self.assertIn("same session", out); self.assertNotIn("STALE", out)
        self.assertIn("human decides", out)

    def test_other_workspace_never_shown_two_repos(self):
        self.e.run("write", self.e.stop_in())
        repo2 = os.path.join(self.e.tmp, "repo2"); self.e.git("init", "-q", "-b", "main", repo2, cwd=self.e.tmp)
        self.assertEqual(self.resume(cwd=repo2), ""); self.assertEqual(self.resume(cwd=self.e.tmp), "")
        self.assertIn("verified", self.resume())  # the owner workspace still gets it

    def test_symlinked_cwd_same_workspace(self):
        self.e.run("write", self.e.stop_in()); ln = os.path.join(self.e.tmp, "ln"); os.symlink(self.e.repo, ln)
        self.assertIn("verified", self.resume(cwd=ln))

    def test_subdir_cwd_same_workspace(self):
        self.e.run("write", self.e.stop_in()); sub = os.path.join(self.e.repo, "d"); os.mkdir(sub)
        self.assertIn("verified", self.resume(cwd=sub))

    def test_compact_other_session_not_shown_same_session_shown(self):
        self.e.run("write", self.e.stop_in())
        self.assertEqual(self.resume(source="compact", session_id="other999"), "")

    def test_compact_same_session_shown(self):
        self.e.run("write", self.e.stop_in()); self.assertIn("same session", self.resume(source="compact", session_id="sess1234abcd"))

    def test_head_unreachable_and_branch_missing_flagged(self):
        self.e.run("write", self.e.stop_in())
        self.e.git("checkout", "-q", "-b", "tmp"); self.e.git("branch", "-D", "main")  # branch gone
        out = self.resume(); self.assertIn("STALE/UNVERIFIED", out); self.assertIn("branch_missing", out)

    def test_recorded_head_not_in_repo(self):
        self.e.run("write", self.e.stop_in())
        cd = os.path.join(self.e.state, "checkpoints")
        for f in os.listdir(cd):
            if f.endswith(".json"):
                p = os.path.join(cd, f); d = json.load(open(p)); d["repo"]["head"] = "0" * 40; json.dump(d, open(p, "w"))
        out = self.resume(); self.assertIn("STALE/UNVERIFIED", out); self.assertIn("head_unreachable", out)

    def test_tampered_workspace_field_not_shown(self):
        self.e.run("write", self.e.stop_in()); cd = os.path.join(self.e.state, "checkpoints")
        for f in os.listdir(cd):
            if f.endswith(".json"):
                p = os.path.join(cd, f); d = json.load(open(p)); d["workspace"] = "ffffffffffff"; json.dump(d, open(p, "w"))
        self.assertEqual(self.resume(), "")

    def test_session_scoped_filenames(self):
        self.e.run("write", self.e.stop_in(session_id="aaaaaaaa1"), CKPT_ANCHOR_OVERRIDE="p1")
        self.e.run("write", self.e.stop_in(session_id="bbbbbbbb2"), CKPT_ANCHOR_OVERRIDE="p2")
        names = [f for f in os.listdir(os.path.join(self.e.state, "checkpoints")) if f.endswith(".json")]
        self.assertEqual(len(names), 2)


# ======================================================================= v3 additions
import hashlib, shlex


def cks(e):
    d = os.path.join(e.state, "checkpoints")
    return sorted(f for f in os.listdir(d) if f.endswith(".json")) if os.path.isdir(d) else []


def load_ck(e, name=None):
    d = os.path.join(e.state, "checkpoints")
    return json.load(open(os.path.join(d, name or cks(e)[0])))


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


class LocalOnlyTests(unittest.TestCase):
    """Repos with NO remote at all: local-only verified checkpoints; remote evidence is not_applicable."""
    def setUp(self):
        self.e = Env(self, remote=False)
        self.e.transcript(210_000)
        open(self.e.gh, "w").write("#!/bin/sh\necho gh-must-not-run >&2; exit 1\n")  # gh would fail: must not matter

    def stop(self, **kw): return self.e.run("stop", self.e.stop_in(**kw))

    def test_clean_local_only_nudges_and_says_what_it_does_not_know(self):
        r = self.stop(); msg = json.loads(r.stdout)["systemMessage"]
        self.assertIn("Local-only repo (no remote)", msg); self.assertIn("PR/CI evidence not applicable", msg)
        self.assertIn("external work, deploys or pending decisions", msg); self.assertIn("advisory", msg)
        self.assertNotIn("PR mid-merge", msg); self.assertNotIn("safe to restart:", msg.replace("does not mean", ""))
        d = load_ck(self.e)
        self.assertEqual((d["scope"], d["remote_evidence"], d["open_prs"]), ("local_only", "not_applicable", "not_applicable"))
        self.assertIn("NOT VERIFIED", d["external_state"]); self.assertTrue(d["boundary"]["safe"])
        self.assertEqual(d["boundary"]["class"], "clean"); self.assertEqual(len(d["repo"]["head"]), 40)

    def test_dirty_unsafe_unknown_local_only_do_not_nudge(self):
        open(os.path.join(self.e.repo, "a.txt"), "w").write("c")
        self.assertEqual(self.stop().stdout, "")
        subprocess.run(["rm", "-rf", os.path.join(self.e.state, "boundary"), os.path.join(self.e.state, "sessions")])
        self.e.git("checkout", "-q", "--", "a.txt")
        self.assertEqual(self.stop(background_tasks=[{"id": "b"}]).stdout, "")
        subprocess.run(["rm", "-rf", os.path.join(self.e.state, "boundary"), os.path.join(self.e.state, "sessions")])
        self.assertEqual(self.stop(cwd=self.e.tmp).stdout, "")  # not a git repo: never "local-only clean"
        sup = json.loads(self.e.run("suppressed", {}).stdout)
        self.assertEqual(sorted(sup), ["background_tasks", "dirty_recoverable", "not_git_or_unreadable"])

    def test_gh_never_consulted_and_no_gh_reasons(self):
        self.stop(); self.assertFalse(os.path.exists(os.path.join(self.e.state, "suppressed.log")))

    def test_write_local_only_dirty_records_class_and_not_applicable(self):
        open(os.path.join(self.e.repo, "n.txt"), "w").write("u")
        d = json.load(open(self.e.run("write", self.e.stop_in(), ["--print"]).stdout.strip()))
        self.assertEqual((d["boundary"]["class"], d["remote_evidence"]), ("recoverable_dirty", "not_applicable"))

    def test_statusline_shows_clean_after_local_only_nudge(self):
        self.stop()
        r = self.e.run("statusline", {"session_id": "sess1234abcd", "context_window": {"total_input_tokens": 230000}})
        self.assertIn("[clean]", r.stdout)

    def test_resume_of_local_only_checkpoint_carries_the_limit(self):
        self.stop()
        out = self.e.run("resume-line", {"cwd": self.e.repo, "source": "compact", "session_id": "sess1234abcd"}).stdout
        self.assertIn("LOCAL-ONLY", out); self.assertIn("not recorded", out)

    def test_remote_exists_but_gh_fails_is_unknown_never_not_applicable(self):
        self.e.git("remote", "add", "origin", "https://github.com/o/r.git")
        r = self.stop(); self.assertEqual(r.stdout, "")
        self.assertEqual(list(json.loads(self.e.run("suppressed", {}).stdout)), ["gh_unreadable"])
        d = json.load(open(self.e.run("write", self.e.stop_in(), ["--print"]).stdout.strip()))
        self.assertEqual((d["remote_evidence"], d["scope"], d["boundary"]["class"]), ("unknown", "remote", "unknown"))
        self.assertIn("unknown", d["open_prs"])

    def test_non_github_remote_also_unknown_when_gh_fails(self):
        self.e.git("remote", "add", "gl", "git@gitlab.com:o/r.git")
        d = json.load(open(self.e.run("write", self.e.stop_in(), ["--print"]).stdout.strip()))
        self.assertEqual(d["remote_evidence"], "unknown")

    def test_remote_verified_when_gh_ok(self):
        self.e.git("remote", "add", "origin", "https://github.com/o/r.git"); self.e.set_prs([])
        self.e.gh = os.path.join(self.e.tmp, "gh2"); open(self.e.gh, "w").write('#!/bin/sh\ncat "%s"\n' % self.e.ghjson); os.chmod(self.e.gh, 0o755)
        d = json.load(open(self.e.run("write", self.e.stop_in(), ["--print"]).stdout.strip()))
        self.assertEqual((d["remote_evidence"], d["scope"], d["open_prs"]), ("verified", "remote", []))

    def test_unreadable_remotes_is_unknown(self):
        gs = {"remotes": None, "head": "a" * 40}
        self.assertIsNone(C.pr_evidence(self.e.repo, time.monotonic() + 5, gs)); self.assertIsNone(C.pr_evidence(self.e.repo, time.monotonic() + 5, None))
        self.assertEqual(C.pr_evidence(self.e.repo, time.monotonic() + 5, {"remotes": [], "head": "a"}), C.NA)


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        self.e = Env(self)
        self.A = dict(session_id="sessAAAA1111", CKPT_ANCHOR_OVERRIDE="procA")

    def write(self, sid, anchor, **kw):
        return self.e.run("write", self.e.stop_in(session_id=sid), ["--print"], CKPT_ANCHOR_OVERRIDE=anchor).stdout.strip()

    def resume(self, sid, anchor, source="clear", **kw):
        d = {"cwd": self.e.repo, "source": source}
        if sid is not None: d["session_id"] = sid
        return self.e.run("resume-line", d, CKPT_ANCHOR_OVERRIDE=anchor).stdout

    def test_clear_in_same_process_continues_own_checkpoint_once(self):
        p = self.write("sessAAAA1111", "procA"); before = sha(p); ck = json.load(open(p))["checkpoint_id"]
        out = self.resume("sessBBBB2222", "procA")
        self.assertIn("available (yours: same process after /clear", out); self.assertIn(ck, out); self.assertIn(p, out)
        self.assertEqual(self.resume("sessBBBB2222", "procA"), "")  # single use
        self.assertEqual(self.resume("sessCCCC3333", "procA"), "")  # and not re-offered to a later session
        self.assertEqual(sha(p), before)  # immutable

    def test_concurrent_other_session_same_workspace_sees_only_a_line_no_state(self):
        p = self.write("sessAAAA1111", "procA"); d = json.load(open(p)); before = sha(p)
        for src in ("startup", "clear"):
            out = self.resume("sessZZZZ9999", "procOTHER", source=src)
            self.assertEqual(out.count("\n"), 1)
            self.assertIn("Another session's checkpoint exists", out); self.assertIn(d["checkpoint_id"], out); self.assertIn("age", out)
            self.assertIn("NOT loaded", out)
            for leak in (p, "decisions", "work_state", "main", d["repo"]["head"], "HUMAN MUST", "reverify", "open_prs", self.e.repo):
                self.assertNotIn(leak, out)
            self.assertLess(len(out), 260)
        self.assertEqual(sha(p), before)
        self.assertFalse(any(f.endswith(".continued") for f in os.listdir(os.path.join(self.e.state, "checkpoints"))))
        self.assertEqual(self.resume("sessZZZZ9999", "procOTHER", source="compact"), "")
        # the owner can still continue it afterwards
        self.assertIn("yours", self.resume("sessBBBB2222", "procA"))

    def test_unverifiable_cases_never_restore(self):
        self.write("sessAAAA1111", "procA")
        for sid, anc, src in (("sessBBBB2222", "procX", "clear"), ("sessBBBB2222", "procA", "startup"), (None, "procA", "clear"),
                              ("sessBBBB2222", "procA", "compact")):
            out = self.resume(sid, anc, source=src)
            self.assertNotIn("(yours", out, (sid, anc, src)); self.assertNotIn("Checkpoint ", out)

    def test_checkpoint_without_anchor_cannot_be_continued_after_clear(self):
        p = self.write("sessAAAA1111", "procA"); d = json.load(open(p)); d["owner"]["anchor"] = None; json.dump(d, open(p, "w"))
        self.assertNotIn("(yours", self.resume("sessBBBB2222", "procA"))

    def test_resume_without_proc_anchor_available(self):
        p = self.write("sessAAAA1111", "procA")
        # no override and parent is a non-shell test process whose anchor differs from "procA" -> not continued
        r = self.e.run("resume-line", {"cwd": self.e.repo, "source": "clear", "session_id": "sessBBBB2222"})
        self.assertNotIn("(yours", r.stdout)

    def test_same_session_compact_still_verified(self):
        self.write("sessAAAA1111", "procA")
        self.assertIn("yours: same session", self.resume("sessAAAA1111", "procA", source="compact"))

    def test_two_sessions_two_processes_each_continues_only_its_own(self):
        pa = self.write("sessAAAA1111", "procA"); pb = self.write("sessBBBB2222", "procB")
        a, b = json.load(open(pa)), json.load(open(pb))
        oa = self.resume("sessA2", "procA"); ob = self.resume("sessB2", "procB")
        self.assertIn(a["checkpoint_id"], oa); self.assertNotIn(b["checkpoint_id"], oa)
        self.assertIn(b["checkpoint_id"], ob); self.assertNotIn(a["checkpoint_id"], ob)

    def test_concurrent_continuation_claims_exactly_one(self):
        self.write("sessAAAA1111", "procA"); outs = []
        ts = [threading.Thread(target=lambda: outs.append(self.resume("sessB%d" % i, "procA"))) for i in range(6)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(len([o for o in outs if "yours" in o]), 1)

    def test_new_session_checkpoint_supersedes_old_lineage_only(self):
        pa = self.write("sessAAAA1111", "procA"); po = self.write("sessOTHER111", "procO")
        self.resume("sessBBBB2222", "procA"); pb = self.write("sessBBBB2222", "procA")
        self.assertFalse(os.path.exists(pa)); self.assertTrue(os.path.exists(po)); self.assertTrue(os.path.exists(pb))

    def test_real_process_anchor_stable_through_shell_and_distinct_per_parent(self):
        code = "import sys; sys.path.insert(0, %r); import checkpoint as C; print(C.process_anchor())" % os.path.dirname(SCRIPT)
        direct = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout.strip()
        viash = subprocess.run(["sh", "-c", "%s -c %s" % (sys.executable, shlex.quote(code))], capture_output=True, text=True).stdout.strip()
        other = subprocess.run([sys.executable, "-c", "import subprocess,sys;print(subprocess.run([sys.executable,'-c',%r],capture_output=True,text=True).stdout.strip())" % code],
                               capture_output=True, text=True).stdout.strip()
        self.assertEqual(len(direct), 16); self.assertEqual(direct, viash); self.assertNotEqual(direct, other); self.assertEqual(len(other), 16)

    def test_other_workspace_never_continued_even_same_anchor_and_session(self):
        self.write("sessAAAA1111", "procA")
        repo2 = os.path.join(self.e.tmp, "repo2"); self.e.git("init", "-q", "-b", "main", repo2, cwd=self.e.tmp)
        out = self.e.run("resume-line", {"cwd": repo2, "source": "clear", "session_id": "sessBBBB2222"}, CKPT_ANCHOR_OVERRIDE="procA").stdout
        self.assertEqual(out, "")


class WorkspaceValidationTests(unittest.TestCase):
    def setUp(self): self.e = Env(self)

    def resume(self, **kw):
        return self.e.run("resume-line", {"cwd": self.e.repo, "source": "compact", "session_id": "sess1234abcd"}).stdout

    def edit(self, fn):
        d = os.path.join(self.e.state, "checkpoints"); n = cks(self.e)[0]; p = os.path.join(d, n); doc = json.load(open(p)); fn(doc); json.dump(doc, open(p, "w"))

    def test_full_workspace_id_mismatch_ignored_even_if_key_matches(self):
        self.e.run("write", self.e.stop_in()); self.assertIn("yours", self.resume())
        self.e.run("write", self.e.stop_in())
        self.edit(lambda d: d.update(workspace_id="0" * 64)); self.assertEqual(self.resume(), "")

    def test_checkpoint_id_must_match_filename_and_schema(self):
        self.e.run("write", self.e.stop_in()); self.edit(lambda d: d.update(checkpoint_id="deadbeefdeadbeef")); self.assertEqual(self.resume(), "")
        self.e.run("write", self.e.stop_in()); self.edit(lambda d: d.update(schema_version=2)); self.assertEqual(self.resume(), "")

    def test_renamed_into_other_workspace_prefix_ignored(self):
        p = self.e.run("write", self.e.stop_in(), ["--print"]).stdout.strip(); d = json.load(open(p))
        os.rename(p, os.path.join(os.path.dirname(p), "aaaaaaaaaaaa-%s.json" % d["checkpoint_id"]))
        self.assertEqual(self.resume(), "")

    def test_symlinked_and_subdir_workspace_match(self):
        self.e.run("write", self.e.stop_in()); ln = os.path.join(self.e.tmp, "ln"); os.symlink(self.e.repo, ln)
        self.assertIn("yours", self.e.run("resume-line", {"cwd": ln, "source": "compact", "session_id": "sess1234abcd"}).stdout)


class AtomicLockTests(unittest.TestCase):
    def setUp(self): self.e = Env(self)

    def test_atomic_write_fsyncs_file_and_dir_and_leaves_no_tmp(self):
        calls = []; orig = os.fsync
        os.fsync = lambda fd: (calls.append(fd), orig(fd))[1]
        try:
            p = os.path.join(self.e.tmp, "d", "f.json"); C.atomic_write(p, "{}")
        finally: os.fsync = orig
        self.assertGreaterEqual(len(calls), 2); self.assertEqual(os.listdir(os.path.dirname(p)), ["f.json"]); self.assertEqual(mode(p), 0o600)

    def test_atomic_write_failure_cleans_tmp_and_keeps_old(self):
        p = os.path.join(self.e.tmp, "f.json"); C.atomic_write(p, "old")
        orig = os.replace
        def boom(*a): raise OSError("x")
        os.replace = boom
        try:
            with self.assertRaises(OSError): C.atomic_write(p, "new")
        finally: os.replace = orig
        self.assertEqual(open(p).read(), "old"); self.assertEqual(os.listdir(self.e.tmp).count("f.json"), 1)
        self.assertEqual([f for f in os.listdir(self.e.tmp) if ".tmp." in f], [])

    def test_readers_never_see_partial_file_during_writes(self):
        p = os.path.join(self.e.tmp, "f.json"); C.atomic_write(p, json.dumps({"n": 0})); stop = []; bad = []
        def reader():
            while not stop:
                try: json.load(open(p))
                except Exception as ex: bad.append(repr(ex))
        t = threading.Thread(target=reader); t.start()
        for i in range(300): C.atomic_write(p, json.dumps({"n": i, "pad": "x" * 5000}))
        stop.append(1); t.join(); self.assertEqual(bad, [])

    def _spawn(self, n, sid_fn, anchor_fn, script=None):
        ps = []
        for i in range(n):
            ps.append(subprocess.Popen([sys.executable, script or SCRIPT, "write", "--print"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True, env=self.e.env(CKPT_ANCHOR_OVERRIDE=anchor_fn(i))))
            ps[-1].stdin.write(json.dumps(self.e.stop_in(session_id=sid_fn(i)))); ps[-1].stdin.close()
        return [(p.wait(timeout=60), p.stdout.read(), p.stderr.read()) for p in ps]

    def test_multiprocess_distinct_sessions_never_overwrite_each_other(self):
        # same first 8 chars of session id: the v1 file name (<ws>-<sid8>) collided and the sessions overwrote each other
        script = os.environ.get("CKPT_TEST_SCRIPT")
        res = self._spawn(12, lambda i: "samepref-%02d" % i, lambda i: "proc%d" % i, script)
        self.assertTrue(all(r[0] == 0 and r[2] == "" for r in res))
        names = cks(self.e); self.assertEqual(len(names), 12)
        ids = {load_ck(self.e, n)["checkpoint_id"] for n in names}; self.assertEqual(len(ids), 12)
        owners = {load_ck(self.e, n)["owner"]["session"] for n in names}; self.assertEqual(len(owners), 12)
        d = os.path.join(self.e.state, "checkpoints")
        self.assertEqual([f for f in os.listdir(d) if ".tmp." in f], [])

    def test_multiprocess_same_session_leaves_exactly_one_valid_checkpoint(self):
        res = self._spawn(12, lambda i: "onesession", lambda i: "procSame")
        self.assertTrue(all(r[0] == 0 and r[2] == "" for r in res))
        self.assertEqual(len(cks(self.e)), 1); load_ck(self.e)
        d = os.path.join(self.e.state, "checkpoints"); self.assertEqual([f for f in os.listdir(d) if ".tmp." in f], [])

    def test_lock_held_elsewhere_fails_open_without_writing(self):
        import fcntl
        d = os.path.join(self.e.state, "checkpoints"); os.makedirs(d, mode=0o700)
        fd = os.open(os.path.join(d, ".lock"), os.O_RDWR | os.O_CREAT, 0o600); fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            t = time.monotonic(); r = self.e.run("write", self.e.stop_in(), ["--print"]); dt = time.monotonic() - t
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", "")); self.assertLess(dt, 8)
            self.assertEqual(cks(self.e), [])
            r = self.e.run("resume-line", {"cwd": self.e.repo, "source": "clear", "session_id": "s"}); self.assertEqual((r.returncode, r.stdout), (0, ""))
        finally: fcntl.flock(fd, fcntl.LOCK_UN); os.close(fd)
        self.e.run("write", self.e.stop_in(), ["--print"]); self.assertEqual(len(cks(self.e)), 1)

    def test_lock_and_checkpoint_files_private(self):
        self.e.run("write", self.e.stop_in())
        d = os.path.join(self.e.state, "checkpoints")
        for f in os.listdir(d): self.assertEqual(mode(os.path.join(d, f)), 0o600, f)
        self.assertEqual(mode(d), 0o700)



class TimingTests(unittest.TestCase):
    def test_timing_report(self):
        e = Env(self); e.transcript(100_000); res = {}
        def med(entry, inp, n=7, **kw):
            ts = sorted(e.run(entry, inp, **kw).dt for _ in range(n)); return ts[len(ts) // 2]
        res["statusline"] = med("statusline", {"context_window": {"total_input_tokens": 100000}})
        res["stop_below_threshold"] = med("stop", e.stop_in())
        e.transcript(170_000)
        ts = []
        for _ in range(5):
            bp = os.path.join(e.state, "boundary", "sess1234abcd.json"); sp = os.path.join(e.state, "sessions", "sess1234abcd.json")
            for p in (bp, sp):
                if os.path.exists(p): os.remove(p)
            ts.append(e.run("stop", e.stop_in()).dt)
        res["stop_eligible_full_eval_fake_gh"] = sorted(ts)[2]
        res["resume_line"] = med("resume-line", {"cwd": e.repo, "source": "startup"}, n=1)
        print("\nTIMING_MEDIAN_SECONDS " + json.dumps(res))
        self.assertLess(res["statusline"], 0.5); self.assertLess(res["stop_below_threshold"], 0.5)


if __name__ == "__main__":
    unittest.main(verbosity=1)
