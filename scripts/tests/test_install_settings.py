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
        self.assertIn("PreToolUse hook skipped (program missing)", r.stderr)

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

    def test_dict_keys_merge_local_wins(self):
        self.write_portable({"enabledPlugins": {"a@m": True, "new@m": True},
                             "extraKnownMarketplaces": {"pm": {"x": 1}},
                             "modelSettings": {"n": {"k": 1, "j": 2}}})
        self.write_live({"enabledPlugins": {"a@m": False}, "extraKnownMarketplaces": {"lm": {"y": 2}},
                         "modelSettings": {"n": {"k": 9}}})
        self.install()
        r = self.result()
        self.assertEqual(r["enabledPlugins"], {"a@m": False, "new@m": True})
        self.assertEqual(r["extraKnownMarketplaces"], {"lm": {"y": 2}, "pm": {"x": 1}})
        self.assertEqual(r["modelSettings"], {"n": {"k": 9, "j": 2}})

    def test_prompt_hook_single_after_three_installs(self):
        ph = {"hooks": [{"type": "prompt", "prompt": "be careful"}]}
        self.write_portable({"hooks": {"Stop": [ph]}})
        self.write_live({})
        self.install()
        first = self.live.read_bytes()
        for _ in range(2):
            r = self.install()
            self.assertIn("already up to date", r.stdout)
        self.assertEqual(self.live.read_bytes(), first)
        self.assertEqual(len(self.backups()), 1)  # only the first run backed up
        self.assertEqual(self.result()["hooks"]["Stop"], [ph])

    def test_literal_home_and_expanded_are_same_hook(self):
        p = self.make_prog("x")
        self.write_portable({"hooks": {"Stop": [hook(p.replace(str(self.home), "$HOME"))]}})
        # local uses the literal $HOME form, portable the expanded one
        self.write_live({"hooks": {"Stop": [hook("$HOME/bin/x")]}})
        (self.home / "bin").mkdir(); q = self.home / "bin" / "x"
        q.write_text("#!/bin/sh\n"); q.chmod(0o755)
        self.write_portable({"hooks": {"Stop": [hook("$HOME/bin/x")]}})  # install expands $HOME
        self.install()
        self.assertEqual(self.result()["hooks"]["Stop"], [hook("$HOME/bin/x")])

    def test_retired_hook_removed_others_kept(self):
        cav = "'/h/.caveman/bin/caveman-proxy' native-hook claude"
        keep = self.make_prog("keep")
        self.write_portable({})
        self.write_live({"hooks": {"PostCompact": [hook(cav), hook(keep)], "Stop": [hook(keep)],
                                   "PreCompact": [hook(cav)]}})
        r = self.install()
        self.assertIn("removed retired hook PostCompact", r.stdout)
        h = self.result()["hooks"]
        self.assertEqual(h["PostCompact"], [hook(keep)])
        self.assertEqual(h["Stop"], [hook(keep)])
        self.assertEqual(h["PreCompact"], [hook(cav)])

    def test_retired_only_group_and_event_dropped(self):
        cav = "'/h/.caveman/bin/caveman-proxy' native-hook claude"
        self.write_portable({})
        self.write_live({"hooks": {"PostCompact": [hook(cav)]}})
        self.install()
        self.assertNotIn("PostCompact", self.result()["hooks"])

    def test_same_command_two_matchers_both_kept(self):
        p = self.make_prog()
        self.write_portable({"hooks": {"PreToolUse": [hook(p, "Bash"), hook(p, "Edit")]}})
        self.write_live({})
        self.install()
        self.assertEqual(self.result()["hooks"]["PreToolUse"], [hook(p, "Bash"), hook(p, "Edit")])


if __name__ == "__main__":
    unittest.main()
