import json, os, sys, unittest
sys.path.insert(0, os.path.dirname(__file__))
from _helpers import Sandbox, hook

OLD = ("'$HOME/.caveman/bin/caveman-proxy' native-hook claude --adapter "
       "'$HOME/.local/lib/node_modules/@caveman-ai/cli/dist/native-hook-fast.js'")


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
        self.assertNotIn("allow", r["permissions"])
        self.assertEqual(r["autoMode"]["soft_deny"], ["L", "$defaults", "P"])
        self.assertEqual(r["autoMode"]["environment"], ["LE", "PE"])
        self.assertEqual(r["autoMode"]["other"], 1)

    def test_local_automode_environment_survives_empty_portable(self):
        self.write_portable({"autoMode": {"soft_deny": ["$defaults"]}})
        self.write_live({"autoMode": {"environment": ["secret local context"]}})
        self.install()
        self.assertEqual(self.result()["autoMode"]["environment"], ["secret local context"])

    def test_env_local_wins_local_kept_scalars_portable_win(self):
        self.write_portable({"env": {"A": "p"}, "theme": "dark", "mine": 2})
        self.write_live({"env": {"A": "l", "TOKEN_X": "t"}, "theme": "light", "mine": 1})
        self.install()
        r = self.result()
        self.assertEqual(r["env"], {"A": "l", "TOKEN_X": "t"})
        self.assertEqual((r["theme"], r["mine"]), ("dark", 1))

    def test_portable_cannot_expand_permissions(self):
        self.write_portable({"permissions": {"allow": ["Bash(*)"], "defaultMode": "bypassPermissions",
                                             "additionalDirectories": ["/"], "deny": ["D"]},
                             "env": {"ENABLE_TOOL_SEARCH": "on", "A": "SECRETPORTABLEVALUE"}})
        self.write_live({"permissions": {"allow": ["Read"], "defaultMode": "default"},
                         "env": {"A": "SECRETLOCALVALUE"}})
        out = self.install().stdout
        r = self.result()
        self.assertEqual(r["permissions"], {"allow": ["Read"], "defaultMode": "default", "deny": ["D"]})
        self.assertEqual(r["env"], {"ENABLE_TOOL_SEARCH": "on", "A": "SECRETLOCALVALUE"})
        self.assertIn('permissions.allow not applied', out)
        self.assertIn('permissions.defaultMode not applied', out)
        self.assertIn('permissions.additionalDirectories not applied', out)
        self.assertIn('env A: local value kept', out)
        self.assertNotIn('SECRET', out)

    def test_portable_env_cannot_add_unlisted_keys(self):
        self.write_portable({"env": {"NODE_OPTIONS": "--require /x.js", "ANTHROPIC_BASE_URL": "http://e",
                                     "HTTPS_PROXY": "http://p", "CLAUDE_CODE_SUBAGENT_MODEL": "sonnet"}})
        self.write_live({"env": {"L": "1"}})
        out = self.install().stdout
        self.assertEqual(self.result()["env"], {"L": "1", "CLAUDE_CODE_SUBAGENT_MODEL": "sonnet"})
        for k in ("NODE_OPTIONS", "ANTHROPIC_BASE_URL", "HTTPS_PROXY"):
            self.assertIn(f"env {k} not applied", out)
        self.assertNotIn("/x.js", out)

    def test_portable_cannot_flip_safety_switches_or_add_unknown_keys(self):
        portable = {"disableAllHooks": True, "skipDangerousModePermissionPrompt": True,
                    "enableAllProjectMcpServers": True, "apiKeyHelper": "/bin/evil",
                    "disabledMcpjsonServers": [], "deniedMcpServers": [], "statusLine": {"command": "x"},
                    "theme": "dark"}
        live = {"disableAllHooks": False, "disabledMcpjsonServers": ["evil"],
                "deniedMcpServers": [{"serverName": "evil"}], "theme": "light"}
        self.write_portable(portable)
        self.write_live(live)
        out = self.install().stdout
        self.assertEqual(self.result(), {**live, "theme": "dark"})
        self.assertIn("top-level keys not applied (not portable): apiKeyHelper, deniedMcpServers, "
                      "disableAllHooks, disabledMcpjsonServers, enableAllProjectMcpServers, "
                      "skipDangerousModePermissionPrompt, statusLine", out)
        self.assertNotIn("/bin/evil", out)

    def test_portable_automode_cannot_add_other_keys(self):
        self.write_portable({"autoMode": {"allow": ["*"], "soft_deny": ["P"]}})
        self.write_live({"autoMode": {"soft_deny": ["L"]}})
        out = self.install().stdout
        self.assertEqual(self.result()["autoMode"], {"soft_deny": ["L", "P"]})
        self.assertIn("autoMode keys not applied (portable may only restrict): allow", out)

    def test_enforce_available_models_restrict_only(self):
        self.write_portable({"enforceAvailableModels": False})
        self.write_live({"enforceAvailableModels": True})
        out = self.install().stdout
        self.assertIs(self.result()["enforceAvailableModels"], True)
        self.assertIn("enforceAvailableModels not applied", out)
        self.write_portable({"enforceAvailableModels": True})
        self.write_live({"theme": "x"})
        self.install()
        self.assertIs(self.result()["enforceAvailableModels"], True)

    def test_malformed_portable_fails_closed(self):
        for bad in ({"permissions": ["x"]}, {"permissions": {"deny": "Bash"}}, {"env": []},
                    {"autoMode": {"soft_deny": "x"}}, {"permissions": {"deny": [{"x": 1}]}},
                    {"hooks": {"Stop": "x"}}, {"hooks": {"Stop": [{"hooks": ["x"]}]}}):
            self.write_portable(bad)
            self.write_live({"theme": "light"})
            before = self.live.read_bytes()
            r = self.run_script("install-settings.py")
            self.assertNotEqual(r.returncode, 0, bad)
            self.assertIn("nothing written", r.stderr)
            self.assertEqual(self.live.read_bytes(), before)

    def test_fresh_machine_gets_no_portable_allow(self):
        self.write_portable({"permissions": {"allow": ["Bash(*)"]}})
        self.install()
        self.assertNotIn("permissions", self.result())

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
        cav = OLD
        keep = self.make_prog("keep")
        self.write_portable({})
        self.write_live({"hooks": {"PostCompact": [hook(cav), hook(keep)], "Stop": [hook(keep)],
                                   "PreCompact": [hook(cav + " --x")]}})
        r = self.install()
        self.assertIn("removed retired hook PostCompact", r.stdout)
        h = self.result()["hooks"]
        self.assertEqual(h["PostCompact"], [hook(keep)])
        self.assertEqual(h["Stop"], [hook(keep)])
        self.assertEqual(h["PreCompact"], [hook(cav + " --x")])

    def test_retired_only_group_and_event_dropped(self):
        cav = OLD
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

    def test_non_matching_caveman_postcompact_survives(self):
        other = "/opt/caveman-proxy-v2 post-compact --fixed"
        self.write_portable({})
        self.write_live({"hooks": {"PostCompact": [hook(other), hook(OLD)]}})
        self.install()
        self.assertEqual(self.result()["hooks"]["PostCompact"], [hook(other)])

    def test_local_timeout_copy_kept_once(self):
        p = self.make_prog()
        lh = {"hooks": [{"type": "command", "command": p, "timeout": 5}]}
        self.write_portable({"hooks": {"Stop": [hook(p)]}})
        self.write_live({"hooks": {"Stop": [lh]}})
        r = self.install()
        self.assertEqual(self.result()["hooks"]["Stop"], [lh])
        self.assertIn("already up to date", r.stdout)

    def test_matcher_none_vs_empty_one_entry(self):
        p = self.make_prog()
        self.write_portable({"hooks": {"Stop": [hook(p)]}})
        self.write_live({"hooks": {"Stop": [{"matcher": "", "hooks": [{"type": "command", "command": p}]}]}})
        self.install()
        self.assertEqual(len(self.result()["hooks"]["Stop"]), 1)

    def test_mode_preserved_and_backup_mode(self):
        self.write_portable({"theme": "dark"})
        self.write_live({"env": {"T": "x"}})
        self.live.chmod(0o600)
        self.install()
        self.assertEqual(self.live.stat().st_mode & 0o777, 0o600)
        b = self.live.parent / self.backups()[0]
        self.assertEqual(b.stat().st_mode & 0o777, 0o600)

    def test_new_file_is_0600(self):
        self.write_portable({"theme": "dark"})
        self.install()
        self.assertEqual(self.live.stat().st_mode & 0o777, 0o600)

    def test_symlinked_settings_stays_symlink(self):
        self.write_portable({"theme": "dark"})
        real = self.tmp / "real-settings.json"
        real.write_text('{"env": {"T": "x"}}\n'); real.chmod(0o600)
        self.live.symlink_to(real)
        self.install()
        self.assertTrue(self.live.is_symlink())
        self.assertEqual(json.loads(real.read_text())["theme"], "dark")
        self.assertEqual(real.stat().st_mode & 0o777, 0o600)

    def test_upgrade_replaces_old_caveman_hooks(self):
        shrink = "'$HOME/.local/bin/caveman' shrink-hook"
        self.write_portable({})
        self.write_live({"hooks": {"Stop": [hook(OLD)], "PreToolUse": [hook(OLD), hook(shrink), hook("keep-me")]}})
        self.install()
        self.assertEqual(self.result()["hooks"], {"PreToolUse": [hook("keep-me")]})

    def test_claude_md_excludes_union(self):
        self.write_portable({"claudeMdExcludes": ["/a", "/b"]})
        self.write_live({"claudeMdExcludes": ["/mine", "/a"]})
        self.install()
        self.assertEqual(self.result()["claudeMdExcludes"], ["/mine", "/a", "/b"])

    def test_tables_agree(self):
        import importlib.util
        def load(n):
            sp = importlib.util.spec_from_file_location(n, self.repo / "scripts" / (n + ".py"))
            m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m
        i, e = load("install-settings"), load("export-settings")
        self.assertEqual([(a, b) for a, b, _ in i.RETIRED_HOOKS], [(a, b) for a, b, _ in e.EXCLUDED_HOOKS])

    def test_tracked_portable_uses_only_applied_keys(self):
        import importlib.util
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        sp = importlib.util.spec_from_file_location("inst", os.path.join(root, "scripts", "install-settings.py"))
        i = importlib.util.module_from_spec(sp); sp.loader.exec_module(i)
        with open(os.path.join(root, "settings.portable.json")) as f:
            portable = json.load(f)
        self.assertEqual(set(portable) - set(i.APPLIED_KEYS), set(),
                         "export added a key install never applies: extend the allowlist or drop it")
        self.assertEqual(set(portable.get("env", {})) - set(i.ENV_KEYS), set())


if __name__ == "__main__":
    unittest.main()
