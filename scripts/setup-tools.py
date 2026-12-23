#!/usr/bin/env python3
"""Install the latest third-party skills, plugins and tools from their own sources.

Sources are listed in tools-manifest.json; plugins come from settings.portable.json.
Safe to re-run: it is also how you update. Run it after install-settings.py.

    python3 scripts/setup-tools.py                 # everything
    python3 scripts/setup-tools.py --only skills   # one or more steps
    python3 scripts/setup-tools.py --dry-run

These commands download and run code from the listed projects at their newest
release. Review changes to tools-manifest.json like code."""
import argparse, hashlib, io, json, os, platform, shutil, subprocess, sys, tarfile, urllib.request, zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((REPO / "tools-manifest.json").read_text(encoding="utf-8"))
BIN = Path.home() / ".local" / "bin"
WINDOWS = os.name == "nt"
failed = []
dry = False


def run(*cmd):
    print("$", " ".join(cmd))
    if dry:
        return
    exe = shutil.which(cmd[0])
    if not exe:
        failed.append(f"{cmd[0]} is not installed (needed for: {' '.join(cmd)})")
        return
    if subprocess.run([exe, *cmd[1:]], stdin=subprocess.DEVNULL).returncode:
        failed.append(" ".join(cmd))


def plugins():
    s = json.loads((REPO / "settings.portable.json").read_text(encoding="utf-8"))
    for market in s.get("extraKnownMarketplaces", {}).values():
        run("claude", "plugin", "marketplace", "add", market["source"]["repo"])
    run("claude", "plugin", "marketplace", "update")
    for name, on in s.get("enabledPlugins", {}).items():
        if on:
            run("claude", "plugin", "install", name)
            run("claude", "plugin", "update", name)


def skills():
    for repo, names in MANIFEST["skills"].items():
        run("npx", "-y", "skills@latest", "add", repo, "-g", "-a", "claude-code", "-y", "-s", *names)
    run("npx", "-y", "impeccable@latest", "install", "--yes", "--providers=claude", "--scope=global", "--force")
    # ui-ux-pro-max also ships banner-design, brand, design, design-system, slides, ui-styling
    run("npx", "-y", "ui-ux-pro-max-cli@latest", "init", "--ai", "claude", "--global", "--force")


def rtk():
    arch = "aarch64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"
    target = {"Windows": "pc-windows-msvc.zip", "Darwin": "apple-darwin.tar.gz",
              "Linux": "unknown-linux-gnu.tar.gz" if arch == "aarch64" else "unknown-linux-musl.tar.gz"}[platform.system()]
    name = f"rtk-{arch}-{target}"
    base = "https://github.com/rtk-ai/rtk/releases/latest/download/"
    print("download", base + name)
    if dry:
        return
    try:
        data = urllib.request.urlopen(base + name, timeout=120).read()
        sums = urllib.request.urlopen(base + "checksums.txt", timeout=60).read().decode()
        if f"{hashlib.sha256(data).hexdigest()}  {name}" not in sums:
            raise ValueError("checksum mismatch")
        exe = "rtk.exe" if WINDOWS else "rtk"
        if name.endswith(".zip"):
            blob = zipfile.ZipFile(io.BytesIO(data)).read(exe)
        else:
            with tarfile.open(fileobj=io.BytesIO(data)) as tar:
                blob = tar.extractfile(exe).read()
        BIN.mkdir(parents=True, exist_ok=True)
        (BIN / exe).write_bytes(blob)
        (BIN / exe).chmod(0o755)
        print(f"installed {BIN / exe}; make sure {BIN} is on PATH")
    except Exception as e:  # keep going with the other steps
        failed.append(f"rtk: {e}")


def tools():
    for pkg in MANIFEST["npm"]:
        run("npm", "install", "-g", f"{pkg}@latest")
    for pkg in MANIFEST["uvTools"]:
        run("uv", "tool", "install", "--upgrade", pkg)
    rtk()
    # Downloads caveman's signed binaries, wires its hooks and MCP server, starts the local proxy.
    run("caveman", "setup", "--yes", "--agents", "claude")


def mcp():
    npm = shutil.which("npm")
    if dry or not npm:
        print("$ claude mcp add -s user rea -- node <npm root>/rea-agents/... mcp")
        return
    root = subprocess.run([npm, "root", "-g"], capture_output=True, text=True).stdout.strip()
    pkg = Path(root) / "rea-agents"
    try:
        entry = json.loads((pkg / "package.json").read_text(encoding="utf-8"))["bin"]
    except (OSError, KeyError) as e:
        failed.append(f"rea MCP: {e}")
        return
    script = pkg / (entry if isinstance(entry, str) else entry["rea"])
    claude = shutil.which("claude")
    if claude and subprocess.run([claude, "mcp", "get", "rea"], capture_output=True).returncode:
        run("claude", "mcp", "add", "-s", "user", "rea", "--", "node", script.as_posix(), "mcp")


STEPS = {"plugins": plugins, "skills": skills, "tools": tools, "mcp": mcp}


def main():
    global dry
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="+", choices=STEPS, help="run only these steps")
    ap.add_argument("--dry-run", action="store_true", help="print what would run")
    args = ap.parse_args()
    dry = args.dry_run
    for name, step in STEPS.items():
        if not args.only or name in args.only:
            print(f"\n== {name}")
            step()
    if failed:
        print("\nFailed:\n  " + "\n  ".join(failed))
        sys.exit(1)
    print("\nDone. Restart Claude Code.")


if __name__ == "__main__":
    main()
