import json, os, sys, unittest
sys.path.insert(0, os.path.dirname(__file__))
from _helpers import Sandbox, hook


class InstallTests(Sandbox):
    def install(self):
        r = self.run_script("install-settings.py")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def result(self):
        return json.loads(self.live.read_text())

    def test_idempotent_no_second_backup(self):
        p = self.make_prog()
        self.write_portable({"theme": "dark", "env": {"A": "1"}, "hooks": {"Stop": [hook(p)]},
                             "autoMode": {"soft_deny": ["$defaults", "x"]}})
        self.write_live({"env": {"L": "2"}, "permissions": {"deny": ["Bash(rm:*)"]}})
        self.install()
        first = self.live.read_bytes()
        self.assertEqual(len(self.backups()), 1)
        r = self.install()
        self.assertEqual(self.live.read_bytes(), first)
        self.assertEqual(len(self.backups()), 1)
        self.assertIn("already up to date", r.stdout)

    def test_local_only_hook_survives(self):
        p = self.make_prog("a"); q = self.make_prog("b")
        self.write_portable({"hooks": {"PreToolUse": [hook(p, "Bash")]}})
        self.write_live({"hooks": {"PreToolUse": [hook(q, "Edit")], "Stop": [hook(q)]}})
        self.install()
        h = self.result()["hooks"]
        self.assertIn(hook(q, "Edit"), h["PreToolUse"])
        self.assertIn(hook(p, "Bash"), h["PreToolUse"])
        self.assertEqual(h["Stop"], [hook(q)])

    def test_same_hook_in_both_appears_once(self):
        p = self.make_prog()
        self.write_portable({"hooks": {"Stop": [hook(p)]}})
        self.write_live({"hooks": {"Stop": [hook(p)]}})
        self.install()
        self.assertEqual(self.result()["hooks"]["Stop"], [hook(p)])

    def test_missing_program_skipped_local_survives(self):
        q = self.make_prog("local")
        missing = str(self.tmp / "nope")
        self.write_portable({"hooks": {"PreToolUse": [hook(missing)]}})
        self.write_live({"hooks": {"PreToolUse": [hook(q)]}})
        r = self.install()
        self.assertEqual(self.result()["hooks"]["PreToolUse"], [hook(q)])
        self.assertIn("SECURITY HOOK NOT INSTALLED", r.stderr)

    def test_security_lists_never_shrink(self):
        self.write_portable({"permissions": {"deny": ["P"], "allow": ["PA"]},
                             "autoMode": {"soft_deny": ["$defaults", "P"], "environment": ["PE"]}})
        self.write_live({"permissions": {"deny": ["L1", "L2"], "ask": ["LA"]},
                         "autoMode": {"soft_deny": ["L"], "environment": ["LE"], "other": 1}})
        self.install()
        r = self.result()
        self.assertEqual(r["permissions"]["deny"], ["L1", "L2", "P"])
        self.assertEqual(r["permissions"]["ask"], ["LA"])
        self.assertEqual(r["permissions"]["allow"], ["PA"])
        self.assertEqual(r["autoMode"]["soft_deny"], ["L", "$defaults", "P"])
        self.assertEqual(r["autoMode"]["environment"], ["LE", "PE"])
        self.assertEqual(r["autoMode"]["other"], 1)

    def test_local_automode_environment_survives_empty_portable(self):
        self.write_portable({"autoMode": {"soft_deny": ["$defaults"]}})
        self.write_live({"autoMode": {"environment": ["secret local context"]}})
        self.install()
        self.assertEqual(self.result()["autoMode"]["environment"], ["secret local context"])

    def test_env_portable_wins_local_kept_scalars_portable_win(self):
        self.write_portable({"env": {"A": "p"}, "theme": "dark"})
        self.write_live({"env": {"A": "l", "TOKEN_X": "t"}, "theme": "light", "mine": 1})
        self.install()
        r = self.result()
        self.assertEqual(r["env"], {"A": "p", "TOKEN_X": "t"})
        self.assertEqual((r["theme"], r["mine"]), ("dark", 1))


if __name__ == "__main__":
    unittest.main()
