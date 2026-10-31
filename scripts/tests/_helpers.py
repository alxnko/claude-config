import json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]


class Sandbox(unittest.TestCase):
    """Fake repo (scripts copied in) + temp HOME, both under /var/tmp."""

    def setUp(self):
        base = Path("/var/tmp") if Path("/var/tmp").is_dir() else None
        self.tmp = Path(tempfile.mkdtemp(prefix="cfgtest-", dir=base))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        (self.home / ".claude" / "skills").mkdir(parents=True)
        self.repo = self.tmp / "repo"
        (self.repo / "scripts").mkdir(parents=True)
        for n in ("install-settings.py", "export-settings.py"):
            shutil.copy2(SCRIPTS / n, self.repo / "scripts" / n)
        self.live = self.home / ".claude" / "settings.json"

    def write_live(self, d):
        self.live.write_text(json.dumps(d, indent=2) + "\n")

    def write_portable(self, d):
        (self.repo / "settings.portable.json").write_text(json.dumps(d, indent=2) + "\n")

    def run_script(self, name):
        env = {**os.environ, "HOME": str(self.home)}
        return subprocess.run([sys.executable, str(self.repo / "scripts" / name)],
                              env=env, capture_output=True, text=True)

    def backups(self):
        return sorted(p.name for p in self.live.parent.glob("settings.json.bak-*"))

    def make_prog(self, name="prog"):
        p = self.tmp / name
        p.write_text("#!/bin/sh\n"); p.chmod(0o755)
        return str(p)


def hook(cmd, matcher=None):
    g = {"hooks": [{"type": "command", "command": cmd}]}
    if matcher:
        g["matcher"] = matcher
    return g
