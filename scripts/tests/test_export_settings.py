import hashlib, json, os, sys, unittest
sys.path.insert(0, os.path.dirname(__file__))
from _helpers import Sandbox, hook

CAV = ("'$HOME/.caveman/bin/caveman-proxy' native-hook claude --adapter "
       "'$HOME/.local/lib/node_modules/@caveman-ai/cli/dist/native-hook-fast.js'")


class ExportTests(Sandbox):
    def export(self):
        r = self.run_script("export-settings.py")
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads((self.repo / "settings.portable.json").read_text())

    def test_tracked_automode_kept_verbatim(self):
        am = {"soft_deny": ["$defaults", "generic"], "environment": ["generic env"]}
        self.write_portable({"autoMode": am})
        self.write_live({"autoMode": {"soft_deny": ["aits-specific"], "environment": ["host x.run.app"]}})
        self.assertEqual(self.export()["autoMode"], am)

    def test_live_automode_not_exported_when_untracked(self):
        self.write_portable({})
        self.write_live({"autoMode": {"environment": ["secret"]}})
        self.assertNotIn("autoMode", self.export())

    def test_excluded_hooks_dropped(self):
        self.write_portable({})
        self.write_live({"hooks": {"PostCompact": [hook(CAV)], "Stop": [hook("other")]}})
        h = self.export()["hooks"]
        self.assertNotIn("PostCompact", h)
        self.assertIn("Stop", h)

    def test_keys_install_never_applies_are_dropped(self):
        self.write_portable({})
        self.write_live({"model": "m", "effortLevel": "medium", "advisorModel": "opus"})
        self.assertEqual(set(self.export()), {"model", "env"})

    def test_writes_into_own_repo_and_never_touches_live(self):
        self.write_portable({})
        self.write_live({"env": {"A": "1", "OTEL_X": "drop"}, "model": "m"})
        before = hashlib.sha256(self.live.read_bytes()).hexdigest()
        out = self.export()
        self.assertEqual(out["env"], {"A": "1"})
        self.assertTrue((self.repo / "skills-manifest.txt").exists())
        self.assertFalse((self.home / ".claude" / "settings.portable.json").exists())
        self.assertFalse((self.home / ".claude" / "skills-manifest.txt").exists())
        self.assertEqual(hashlib.sha256(self.live.read_bytes()).hexdigest(), before)

    def test_home_path_replaced(self):
        self.write_portable({})
        self.write_live({"hooks": {"Stop": [hook(f"{self.home}/bin/x")]}})
        self.assertEqual(self.export()["hooks"]["Stop"][0]["hooks"][0]["command"], "$HOME/bin/x")

    def test_home_root_does_not_mangle(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("exp", self.repo / "scripts" / "export-settings.py")
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        d = {"a": "/usr/bin/x"}
        self.assertEqual(m.portable_text(d, "/"), json.dumps(d, indent=2))
        self.assertEqual(m.portable_text({"a": "/h/u/x"}, "/h/u"), json.dumps({"a": "$HOME/x"}, indent=2))

    def test_similar_hook_not_dropped(self):
        self.write_portable({})
        self.write_live({"hooks": {"PostCompact": [hook(CAV), hook("/opt/caveman-proxy-v2 post-compact")]}})
        h = self.export()["hooks"]["PostCompact"]
        self.assertEqual(h, [hook("/opt/caveman-proxy-v2 post-compact")])


if __name__ == "__main__":
    unittest.main()
