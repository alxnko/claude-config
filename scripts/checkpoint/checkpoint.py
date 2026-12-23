#!/usr/bin/env python3
"""Context checkpoint pilot (EXPERIMENTAL, stdlib only, fail open).

Entry points (argv[1]):
  statusline   gauge from statusline stdin JSON; one short line, no subprocess
  stop         Stop-hook nudge: non-blocking systemMessage at a verified safe boundary
  write        write a checkpoint JSON from verified git/gh state (--reason R, --print)
  resume-line  SessionStart pointer: one line, once, only after verifying references
  suppressed   print suppressed-notification counts (reason codes only)

Every entry point exits 0 and never prints on error. Kill switch: env
CLAUDE_CHECKPOINT=off or file <state>/checkpoint.disabled. State dir: env
CKPT_STATE_DIR, default ~/.claude/state. Never writes outside the state dir.
No source code, prompts, diffs, titles or credentials are stored; only ids,
shas, numbers, states, branch names.
"""
import fcntl, hashlib, json, os, subprocess, sys, time, uuid

def _env_int(names, default):
    for n in names:
        v = os.environ.get(n, "")
        if v.isdigit() and int(v) > 0:
            return int(v)
    return default


# Defaults: 150k warn (advisory text only) / 200k red (passive indicator + checkpoint at a safe boundary).
# CHECKPOINT_WARN_TOKENS / CHECKPOINT_RED_TOKENS exist ONLY so tests can lower them (CKPT_SOFT/HARD: legacy aliases).
WARN = _env_int(("CHECKPOINT_WARN_TOKENS", "CKPT_SOFT"), 150_000)
RED = _env_int(("CHECKPOINT_RED_TOKENS", "CKPT_HARD"), 200_000)
SOFT, HARD = WARN, RED
LEVELS = [WARN, RED]
GH_THROTTLE_S = 60
POINTER_MAX_AGE_S = 48 * 3600
TAIL_START = 256 * 1024
TAIL_MAX = 8 * 1024 * 1024
STDIN_MAX = 2 * 1024 * 1024
SUBPROC_TIMEOUT = 3.0
LOG_CAP = 200 * 1024


def state_dir():
    return os.environ.get("CKPT_STATE_DIR") or os.path.expanduser("~/.claude/state")


def disabled():
    return os.environ.get("CLAUDE_CHECKPOINT", "").lower() == "off" or os.path.exists(
        os.path.join(state_dir(), "checkpoint.disabled"))


def log(entry, exc):
    """Type name + line only: no paths, no message text."""
    try:
        p = os.path.join(state_dir(), "checkpoint.log")
        if os.path.exists(p) and os.path.getsize(p) > LOG_CAP:
            os.replace(p, p + ".1")
        tb = exc.__traceback__
        while tb and tb.tb_next:
            tb = tb.tb_next
        with open(p, "a") as f:
            f.write("%s %s %s line=%s\n" % (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), entry,
                                            type(exc).__name__, tb.tb_lineno if tb else "?"))
    except BaseException:
        pass


def read_stdin():
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        raw = sys.stdin.buffer.read(STDIN_MAX)
        d = json.loads(raw.decode("utf-8", "replace"))
        return d if isinstance(d, dict) else {}
    except BaseException:
        return {}


# ---------------------------------------------------------------- fs helpers
def ensure_dir(path):
    """Create dir (and missing parents) 0700; chmod only dirs we created."""
    if os.path.isdir(path):
        return
    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        ensure_dir(parent)
    try:
        os.mkdir(path, 0o700)
        os.chmod(path, 0o700)
    except FileExistsError:
        pass


def atomic_write(path, text):
    ensure_dir(os.path.dirname(path))
    tmp = "%s.tmp.%d.%d" % (path, os.getpid(), time.monotonic_ns())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        try:  # make the rename durable
            dfd = os.open(os.path.dirname(path), os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def safe_name(s):
    return "".join(c for c in str(s) if c.isalnum() or c in "-_")[:40] or "x"


# ------------------------------------------------------------ context size
def usage_ctx(u):
    """Context size = input + cache_creation + cache_read (same as statusline total_input_tokens)."""
    if not isinstance(u, dict):
        return None
    try:
        return int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0) + int(
            u.get("cache_read_input_tokens") or 0)
    except (TypeError, ValueError):
        return None


def last_usage(path, end=None):
    """Bounded tail read: last main-session assistant usage. `end` is a byte
    offset (replay/testing). Returns dict(ctx, model, id, truncated) or None."""
    size = os.stat(path).st_size
    end = size if end is None else min(end, size)
    window = TAIL_START
    while True:
        start = max(0, end - window)
        with open(path, "rb") as f:
            f.seek(start)
            data = f.read(end - start)
        lines = data.split(b"\n")
        if start > 0:
            lines = lines[1:]  # first line may be partial
        for line in reversed(lines):
            if b'"usage"' not in line or b'"assistant"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue  # partial/malformed
            if not isinstance(d, dict) or d.get("type") != "assistant" or d.get("isSidechain"):
                continue
            m = d.get("message") if isinstance(d.get("message"), dict) else {}
            ctx = usage_ctx(m.get("usage"))
            if not ctx or m.get("model") == "<synthetic>":
                continue
            return {"ctx": ctx, "model": m.get("model") or "", "id": m.get("id"), "truncated": False}
        if start == 0 or window >= TAIL_MAX:
            return None
        window = min(window * 4, TAIL_MAX)


# --------------------------------------------------------------- git / gh
def run(cmd, cwd, deadline, extra_env=None):
    """Returns (rc, stdout) or (None, '') on timeout/missing binary."""
    left = deadline - time.monotonic()
    if left <= 0.05:
        return None, ""
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GH_PROMPT_DISABLED="1", NO_COLOR="1", GIT_TERMINAL_PROMPT="0")
    if extra_env:
        env.update(extra_env)
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=min(SUBPROC_TIMEOUT, left), env=env,
                           stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout.decode("utf-8", "replace")
    except (subprocess.TimeoutExpired, OSError):
        return None, ""


def gh_bin():
    return os.environ.get("CKPT_GH_BIN") or "gh"


def ignore_list():
    try:
        with open(os.path.join(state_dir(), "checkpoint.ignore")) as f:
            return [l.strip() for l in f if l.strip() and not l.startswith("#")]
    except OSError:
        return []


CONFLICT_XY = {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}
OP_MARKERS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "BISECT_LOG")


def status_counts(path, deadline):
    """Counts only (never names): dict or None when unreadable. Honors the ignore list."""
    rc, out = run(["git", "--no-optional-locks", "status", "--porcelain"], path, deadline)
    if rc != 0:
        return None
    ign = ignore_list()
    c = {"staged": 0, "modified": 0, "untracked": 0, "conflicted": 0}
    for line in out.splitlines():
        if len(line) < 4:
            continue
        xy, p = line[:2], line[3:].split(" -> ")[-1].strip().strip('"')
        if any(p == i or p.startswith(i.rstrip("/") + "/") for i in ign):
            continue
        if xy == "??":
            c["untracked"] += 1
        elif xy in CONFLICT_XY:
            c["conflicted"] += 1
        else:
            c["staged"] += xy[0] in "MADRCT"
            c["modified"] += xy[1] in "MDT"
    return c


def op_in_progress(path, deadline):
    """'' when none, marker name when a merge/rebase/etc. is in progress, None when unreadable."""
    rc, gd = run(["git", "rev-parse", "--absolute-git-dir"], path, deadline)
    if rc != 0 or not gd.strip():
        return None
    for m in OP_MARKERS:
        if os.path.exists(os.path.join(gd.strip(), m)):
            return m
    return ""


def dirty(path, deadline):
    """True/False, or None when unknown."""
    c = status_counts(path, deadline)
    return None if c is None else any(c.values())


def workspace_key(path, n=12):
    return hashlib.sha256(os.path.realpath(path).encode()).hexdigest()[:n]


def sid_hash(sid):
    """Stable owner identity of a session: hash of the full session_id (never stored raw). None when absent."""
    return hashlib.sha256(str(sid).encode()).hexdigest()[:16] if sid else None


SHELLS = {"sh", "bash", "dash", "zsh", "fish", "ash"}


def _proc_stat(pid):
    """(comm, ppid, starttime) from /proc, or None."""
    try:
        raw = open("/proc/%d/stat" % pid).read()
        comm = raw[raw.index("(") + 1:raw.rindex(")")]
        rest = raw[raw.rindex(")") + 2:].split()
        return comm, int(rest[1]), rest[19]
    except (OSError, ValueError, IndexError):
        return None


def process_anchor():
    """Identity of the long-lived Claude Code process that runs this hook: the nearest non-shell ancestor
    (pid + start time + boot id, hashed). /clear keeps the process but changes session_id, so equal anchors
    in one workspace are the continuation evidence. None when /proc is unavailable (=> unverifiable).
    CKPT_ANCHOR_OVERRIDE exists only so tests can simulate other processes."""
    o = os.environ.get("CKPT_ANCHOR_OVERRIDE")
    if o:
        return hashlib.sha256(o.encode()).hexdigest()[:16]
    pid = os.getppid()
    for _ in range(8):
        st = _proc_stat(pid)
        if not st or pid <= 1:
            return None
        comm, ppid, start = st
        if comm not in SHELLS:
            try:
                boot = open("/proc/sys/kernel/random/boot_id").read().strip()
            except OSError:
                return None
            return hashlib.sha256(("%s:%d:%s" % (boot, pid, start)).encode()).hexdigest()[:16]
        pid = ppid
    return None


class LockTimeout(Exception):
    pass


class ckpt_lock:
    """flock on <checkpoints>/.lock, bounded wait; raises LockTimeout (callers fail open)."""
    def __init__(self, wait=3.0):
        self.wait = wait

    def __enter__(self):
        ensure_dir(ckpt_dir())
        self.fd = os.open(os.path.join(ckpt_dir(), ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
        end = time.monotonic() + self.wait
        while True:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if time.monotonic() > end:
                    os.close(self.fd)
                    raise LockTimeout()
                time.sleep(0.01)

    def __exit__(self, *a):
        try:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
        finally:
            os.close(self.fd)


def git_state(cwd, deadline):
    rc, top = run(["git", "rev-parse", "--show-toplevel"], cwd, deadline)
    if rc != 0 or not top.strip():
        return None
    top = os.path.realpath(top.strip())
    g = lambda *a: run(["git"] + list(a), cwd, deadline)
    rch, head = g("rev-parse", "HEAD")
    _, br = g("rev-parse", "--abbrev-ref", "HEAD")
    rcu, up = g("rev-parse", "@{u}")
    ahead = behind = None
    if rcu == 0:
        rcl, lr = g("rev-list", "--left-right", "--count", "HEAD...@{u}")
        if rcl == 0 and len(lr.split()) == 2:
            ahead, behind = (int(x) for x in lr.split())
    rcr, rem = g("remote")
    remotes = rem.split() if rcr == 0 else None  # None = unreadable (=> unknown, never not_applicable)
    rcw, wt = g("worktree", "list", "--porcelain")
    worktrees = []
    if rcw == 0:
        for blk in wt.strip().split("\n\n"):
            f = {}
            for ln in blk.splitlines():
                k, _, v = ln.partition(" ")
                f[k] = v
            wp = f.get("worktree")
            if not wp or "prunable" in f or not os.path.isdir(wp) or os.path.realpath(wp) == top:
                continue
            wc = status_counts(wp, deadline)
            worktrees.append({"branch": f.get("branch", "").replace("refs/heads/", "") or None, "head": f.get("HEAD"),
                              "dirty_count": None if wc is None else sum(wc.values()),
                              "op": op_in_progress(wp, deadline)})
    # wave batches: backup/<member> refs and *-batch branches must outlive a session until the batch merges
    rcb, pb = g("for-each-ref", "--count=50", "--format=%(refname:short) %(objectname)", "refs/heads/backup/", "refs/heads/*-batch")
    preserved = [dict(zip(("branch", "head"), ln.split())) for ln in pb.splitlines() if len(ln.split()) == 2] if rcb == 0 else None
    counts = status_counts(cwd, deadline)
    return {"preserved": preserved, "repo_key": workspace_key(top), "workspace_id": workspace_key(top, 64), "remotes": remotes, "repo_name": os.path.basename(top),
            "branch": br.strip() or None if rch == 0 else None, "head": head.strip() if rch == 0 and head.strip() else None,
            "upstream_head": up.strip() if rcu == 0 else None, "ahead": ahead, "behind": behind,
            "counts": counts, "dirty": None if counts is None else any(counts.values()),
            "op": op_in_progress(cwd, deadline), "worktrees": worktrees}


def summarize_checks(roll):
    c = {"pending": 0, "failed": 0, "passed": 0, "other": 0}
    for it in roll or []:
        status, state, concl = it.get("status"), it.get("state"), it.get("conclusion")
        if (status and status != "COMPLETED") or state in ("PENDING", "EXPECTED"):
            c["pending"] += 1
        elif concl in ("SUCCESS", "NEUTRAL", "SKIPPED") or state == "SUCCESS":
            c["passed"] += 1
        elif concl in ("FAILURE", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE") or state in ("FAILURE", "ERROR"):
            c["failed"] += 1
        else:
            c["other"] += 1
    return c


def open_prs(cwd, deadline, local_head):
    """List of PR dicts, or None when gh state is unreadable."""
    rc, out = run([gh_bin(), "pr", "list", "--author", "@me", "--state", "open", "--limit", "30", "--json",
                   "number,headRefName,headRefOid,isDraft,mergeStateStatus,reviewDecision,statusCheckRollup,autoMergeRequest"],
                  cwd, deadline)
    if rc != 0:
        return None
    try:
        arr = json.loads(out)
        assert isinstance(arr, list)
    except (ValueError, AssertionError):
        return None
    res = []
    for p in arr:
        if not isinstance(p, dict):
            return None
        res.append({"number": p.get("number"), "branch": p.get("headRefName"), "tip": p.get("headRefOid"),
                    "draft": bool(p.get("isDraft")), "merge_state": p.get("mergeStateStatus"),
                    "review": p.get("reviewDecision") or None, "auto_merge": p.get("autoMergeRequest") is not None,
                    "checks": summarize_checks(p.get("statusCheckRollup")), "tip_matches_local_head": p.get("headRefOid") == local_head})
    return res


NA = "not_applicable"


def pr_evidence(cwd, deadline, gs):
    """PR/CI evidence: list (verified via gh), NA (repo has NO remote at all: nothing external to verify),
    or None (unknown: gh failed, or remotes unreadable, or a remote exists but gh cannot verify it)."""
    if not gs or gs.get("remotes") is None:
        return None
    if not gs["remotes"]:
        return NA
    return open_prs(cwd, deadline, gs["head"])


def classify(hook_in, gs, prs):
    """State class: 'clean' | 'recoverable_dirty' | 'unsafe' | 'unknown'.
    Returns (class, reason_codes, counts). Never calls dirty/unknown 'clean'. Counts only, no names."""
    if gs is None:
        return "unknown", ["not_git_or_unreadable"], {}
    unsafe, unknown = [], []
    if gs["op"]:
        unsafe.append("op_in_progress")
    elif gs["op"] is None:
        unknown.append("op_unreadable")
    if not gs["head"]:
        unknown.append("head_unreadable")
    elif gs["branch"] in (None, "", "HEAD"):
        unsafe.append("detached_head")
    c = gs["counts"]
    if c is None:
        unknown.append("status_unreadable")
    elif c["conflicted"]:
        unsafe.append("conflicts")
    wt_dirty = 0
    for w in gs["worktrees"]:
        if w["op"]:
            unsafe.append("worktree_op_in_progress")
        if w["dirty_count"] is None:
            unknown.append("worktree_status_unreadable")
        elif w["dirty_count"]:
            wt_dirty += 1
    bt, sc = hook_in.get("background_tasks"), hook_in.get("session_crons")
    if not isinstance(bt, list) or not isinstance(sc, list):
        unknown.append("tasks_unknown")
    elif bt or sc:
        unsafe.append("background_tasks")
    if prs is None:
        unknown.append("gh_unreadable")
    elif prs != NA and any(p["auto_merge"] or p["checks"]["pending"] for p in prs):
        unsafe.append("pr_inflight")
    counts = dict(c or {})
    counts.update({"worktrees": len(gs["worktrees"]), "worktrees_dirty": wt_dirty,
                   "background_tasks": len(bt) if isinstance(bt, list) else None,
                   "session_crons": len(sc) if isinstance(sc, list) else None,
                   "open_prs": len(prs) if isinstance(prs, list) else None})
    if unsafe:
        return "unsafe", sorted(set(unsafe)) + sorted(set(unknown)), counts
    if unknown:
        return "unknown", sorted(set(unknown)), counts
    if (c and any(c.values())) or wt_dirty:
        return "recoverable_dirty", ["dirty_recoverable"], counts
    return "clean", [], counts


def suppress(reasons, level=None):
    """Record a suppressed notification: timestamp + reason code only (no content)."""
    try:
        p = os.path.join(state_dir(), "suppressed.log")
        ensure_dir(state_dir())
        if os.path.exists(p) and os.path.getsize(p) > LOG_CAP:
            os.replace(p, p + ".1")
        with open(p, "a") as f:
            for r in reasons or ["unspecified"]:
                f.write("%d %s %s\n" % (int(time.time()), level if level is not None else "-", safe_name(r)))
    except BaseException:
        pass


def cmd_suppressed():
    counts = {}
    try:
        for ln in open(os.path.join(state_dir(), "suppressed.log")):
            parts = ln.split()
            if len(parts) == 3:
                counts[parts[2]] = counts.get(parts[2], 0) + 1
    except OSError:
        pass
    print(json.dumps(counts, sort_keys=True))


# ------------------------------------------------------------- checkpoint
REVERIFY = ["git status -sb", "git rev-parse HEAD @{u}", "git worktree list --porcelain",
            "git for-each-ref refs/heads/backup/ refs/heads/*-batch",
            "gh pr list --author @me --state open --json number,headRefOid,mergeStateStatus,statusCheckRollup,autoMergeRequest"]


def ckpt_dir():
    return os.path.join(state_dir(), "checkpoints")


CKPT_MAX_AGE_S = 7 * 24 * 3600


def valid_name(n):
    return n.endswith(".json") and "/" not in n and ".tmp." not in n


def read_checkpoints(ws, ws_full):
    """Validated checkpoints of THIS workspace: [(mtime-ordered newest first) doc]. Validation on read: schema 3,
    recorded workspace key AND full canonical workspace id equal the current ones, checkpoint_id matches the
    file name. Anything else (corrupt, tampered, other workspace, legacy) is ignored."""
    out = []
    try:
        names = os.listdir(ckpt_dir())
    except OSError:
        return out
    for n in names:
        if not n.startswith(ws + "-") or not valid_name(n):
            continue
        try:
            doc = json.load(open(os.path.join(ckpt_dir(), n)))
        except (OSError, ValueError):
            continue
        if (isinstance(doc, dict) and doc.get("schema_version") == 3 and doc.get("workspace") == ws
                and doc.get("workspace_id") == ws_full and n == "%s-%s.json" % (ws, doc.get("checkpoint_id"))
                and isinstance(doc.get("owner"), dict) and isinstance(doc.get("written_epoch"), int)):
            doc["_name"] = n
            out.append(doc)
    out.sort(key=lambda d: d["written_epoch"], reverse=True)
    return out


def write_checkpoint(hook_in, reason, ctx=None, deadline=None, gs=None, prs="unset", cls=None):
    cwd = hook_in.get("cwd") or os.getcwd()
    deadline = deadline or time.monotonic() + 8
    gs = gs if gs is not None else git_state(cwd, deadline)
    if prs == "unset":
        prs = pr_evidence(cwd, deadline, gs)
    if cls is None:
        cls = classify(hook_in, gs, prs)
    klass, reasons, counts = cls
    ws = gs["repo_key"] if gs else workspace_key(cwd)
    ws_full = gs["workspace_id"] if gs else workspace_key(cwd, 64)
    owner = sid_hash(hook_in.get("session_id"))
    anchor = process_anchor()
    repo = None
    if gs:
        repo = {k: gs[k] for k in ("repo_name", "branch", "head", "upstream_head", "ahead", "behind", "preserved")}
        repo["worktrees"] = [{k: w[k] for k in ("branch", "head", "dirty_count")} for w in gs["worktrees"]]
    evidence = "not_applicable" if prs == NA else "unknown" if prs is None else "verified"
    local_only = prs == NA
    ckid = uuid.uuid4().hex[:16]
    now = int(time.time())
    doc = {"schema_version": 3, "checkpoint_id": ckid, "written_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
           "written_epoch": now, "reason": reason, "workspace": ws, "workspace_id": ws_full,
           "owner": {"session": owner, "anchor": anchor},
           "scope": "local_only" if local_only else "remote",
           "remote_evidence": evidence,
           "context_tokens": ctx and ctx.get("ctx"), "context_source": "transcript-tail" if ctx else None,
           "repo": repo, "open_prs": NA if local_only else prs if prs is not None else "unknown (gh unreadable)",
           "boundary": {"class": klass, "reasons": reasons, "counts": counts, "safe": klass == "clean"},
           "external_state": ("NOT VERIFIED: local-only repo (no remote); external work, deploys and pending decisions are not recorded"
                              if local_only else "NOT VERIFIED beyond the git/PR fields above; external work, deploys and pending decisions are not recorded"),
           "work_state": "HUMAN MUST CONFIRM (not machine-verifiable)", "decisions": "HUMAN MUST CONFIRM (not machine-verifiable)",
           "reverify": REVERIFY, "rule": "Where checkpoint and repo disagree, repo wins; report the diff to the human."}
    path = os.path.join(ckpt_dir(), "%s-%s.json" % (ws, ckid))
    with ckpt_lock():  # tmp + fsync + os.replace inside the lock; prune the same lineage's older checkpoints
        atomic_write(path, json.dumps(doc, indent=1, sort_keys=True) + "\n")
        prune_except(ws, owner, anchor, ckid)
    return path, doc


def prune_except(ws, owner, anchor, keep_id):
    """Under the lock: drop this lineage's older checkpoints (same session, or same Claude process + workspace),
    anything older than 7 days, and orphan claim markers. Never the checkpoint just written."""
    keep = "%s-%s.json" % (ws, keep_id)
    now = time.time()
    try:
        names = os.listdir(ckpt_dir())
    except OSError:
        return
    for n in names:
        if n == keep or not n.startswith(ws + "-"):
            continue
        p = os.path.join(ckpt_dir(), n)
        try:
            if n.endswith(".continued"):
                if not os.path.exists(p[:-len(".continued")] + ".json"):
                    os.unlink(p)
                continue
            if not valid_name(n):
                continue
            d = json.load(open(p)); o = d.get("owner") or {}
            mine = (owner and o.get("session") == owner) or (anchor and o.get("anchor") == anchor)
            if mine or now - d.get("written_epoch", 0) > CKPT_MAX_AGE_S:
                os.unlink(p)
        except (OSError, ValueError, AttributeError):
            pass


# ------------------------------------------------------------ entry points
def fmt_k(n):
    return "%dk" % round(n / 1000) if n < 1_000_000 else "%.1fM" % (n / 1e6)


def pct(d, key):
    w = d.get(key) if isinstance(d, dict) else None
    try:
        return "%d%%" % round(float(w["used_percentage"]))
    except (TypeError, KeyError, ValueError):
        return "N/A"


def cmd_statusline():
    d = read_stdin()
    cw = d.get("context_window") if isinstance(d.get("context_window"), dict) else {}
    ctx = None
    try:
        ctx = cw.get("total_input_tokens")
        ctx = int(ctx) if ctx is not None else usage_ctx(cw.get("current_usage"))
    except (TypeError, ValueError):
        ctx = None
    if not ctx:
        print("ctx -")
        return
    size = cw.get("context_window_size")
    tail = "/" + fmt_k(int(size)) if isinstance(size, (int, float)) and size > 0 else ""
    # PASSIVE indicators: RED at >= RED regardless of repo state / running agents; WARN is advisory text only.
    col = "\033[31m" if ctx >= RED else "\033[33m" if ctx >= WARN else ""
    flag = " RED" if ctx >= RED else " WARN" if ctx >= WARN else ""
    body = "ctx %s%s%s" % (fmt_k(ctx), tail, flag)
    try:  # cached class from the Stop hook; display only
        b = json.load(open(os.path.join(state_dir(), "boundary", safe_name(d.get("session_id")) + ".json")))
        if time.time() - b.get("ts", 0) < 300 and b.get("class") in ("clean", "recoverable_dirty", "unsafe", "unknown"):
            body += " [%s]" % b["class"]
    except (OSError, ValueError, AttributeError):
        pass
    rl = d.get("rate_limits") if isinstance(d.get("rate_limits"), dict) else {}
    body += " 5h %s 7d %s" % (pct(rl, "five_hour"), pct(rl, "seven_day"))
    body = body[:100]
    print("%s%s%s" % (col, body, "\033[0m" if col else ""))


def session_state_path(sid):
    return os.path.join(state_dir(), "sessions", safe_name(sid) + ".json")


def cmd_stop():
    h = read_stdin()
    if h.get("agent_id") or h.get("stop_hook_active"):
        return
    tp = h.get("transcript_path")
    if not isinstance(tp, str) or not os.path.isfile(tp):
        return
    u = last_usage(tp)
    if not u or ("haiku" in u["model"].lower() and not os.environ.get("CHECKPOINT_ALLOW_HAIKU")):
        return
    sid = h.get("session_id") or "nosession"
    sp = session_state_path(sid)
    try:
        fired = json.load(open(sp)).get("fired", -1)
    except (OSError, ValueError, AttributeError):
        fired = -1
    if u["ctx"] < WARN:
        if fired != -1:  # context fell (compact/clear): re-arm
            atomic_write(sp, json.dumps({"fired": -1}))
        return
    level = 1 if u["ctx"] >= RED else 0
    if level <= fired:
        return
    if level == 0:  # WARN: advisory text only, no repo evaluation, no action
        atomic_write(sp, json.dumps({"fired": 0}))
        print(json.dumps({"systemMessage": "Context %s >= %s (advisory only; nothing done). The human/orchestrator decides if and when "
                          "to checkpoint or /clear; pending decisions and external processes are not detected." % (fmt_k(u["ctx"]), fmt_k(WARN))}))
        return
    bp = os.path.join(state_dir(), "boundary", safe_name(sid) + ".json")
    try:  # throttle: skip (never reuse) the safety verdict within GH_THROTTLE_S
        if time.time() - json.load(open(bp)).get("ts", 0) < GH_THROTTLE_S:
            suppress(["throttled"], level)
            return
    except (OSError, ValueError, AttributeError):
        pass
    deadline = time.monotonic() + 8
    cwd = h.get("cwd") or os.getcwd()
    gs = git_state(cwd, deadline)
    prs = pr_evidence(cwd, deadline, gs)
    cls = classify(h, gs, prs)
    atomic_write(bp, json.dumps({"ts": time.time(), "class": cls[0], "safe": cls[0] == "clean"}))
    if cls[0] != "clean":  # ACTION waits for a safe boundary; the statusline RED stays visible meanwhile
        suppress(cls[1] or [cls[0]], level)
        return
    path, doc = write_checkpoint(h, "stop-nudge", u, deadline, gs, prs, cls)
    if prs == NA:  # local-only repo: git state is the only evidence; say so, claim nothing external
        msg = ("Context %s >= %s (RED, advisory). Local-only repo (no remote): git state clean, PR/CI evidence not applicable, no "
               "background tasks; checkpoint %s written. This says nothing about external work, deploys or pending decisions; "
               "they are NOT detected. The human/orchestrator decides if and when to /clear." % (fmt_k(u["ctx"]), fmt_k(RED), doc["checkpoint_id"]))
    else:
        msg = ("Context %s >= %s (RED, advisory). Repo state clean, no PR mid-merge, no background tasks; checkpoint %s written. "
               "This does not mean it is safe to restart: pending decisions and external processes are NOT detected. "
               "The human/orchestrator decides if and when to /clear." % (fmt_k(u["ctx"]), fmt_k(RED), doc["checkpoint_id"]))
    atomic_write(sp, json.dumps({"fired": level}))
    print(json.dumps({"systemMessage": msg}))


def cmd_write(argv):
    reason = argv[argv.index("--reason") + 1] if "--reason" in argv and argv.index("--reason") + 1 < len(argv) else "manual"
    h = read_stdin()
    ctx = None
    tp = h.get("transcript_path")
    if isinstance(tp, str) and os.path.isfile(tp):
        ctx = last_usage(tp)
    path, _ = write_checkpoint(h, reason, ctx)
    if "--print" in argv:
        print(path)


def claim(ws, ckid, who, source):
    """Single-use continuation claim: O_EXCL marker. True only for the first claimer."""
    try:
        fd = os.open(os.path.join(ckpt_dir(), "%s-%s.continued" % (ws, ckid)), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("%s %s %d\n" % (who, source, int(time.time())))
    return True


def consumed(ws, ckid):
    return os.path.exists(os.path.join(ckpt_dir(), "%s-%s.continued" % (ws, ckid)))


def cmd_resume():
    """Own checkpoint only, via verified continuation. Evidence that makes a checkpoint YOURS (all must hold):
      (a) workspace: recorded workspace key + full canonical workspace id equal the current git root / cwd;
      (b) identity, either
          - same session: owner.session == hash(current session_id)            (compaction keeps the session id), or
          - same process after /clear: source == "clear", owner.anchor == this hook's Claude-process anchor
            (nearest non-shell ancestor pid+starttime+boot id) and owner.session != current;
      (c) single use: an O_EXCL claim marker is created (a checkpoint is continued at most once).
    Unverifiable (no /proc anchor, anchors differ, other session, other workspace, claimed): the checkpoint is NOT
    loaded; at most one line says another checkpoint exists (id + age, no path/state) on startup/clear."""
    h = read_stdin()
    source = h.get("source")
    if h.get("agent_id") or source not in (None, "startup", "clear", "compact"):
        return
    cwd = os.path.realpath(h.get("cwd") or os.getcwd())
    dl = time.monotonic() + 4
    rc, top = run(["git", "rev-parse", "--show-toplevel"], cwd, dl)
    in_git = rc == 0 and bool(top.strip())
    root = top.strip() if in_git else cwd
    ws, ws_full = workspace_key(root), workspace_key(root, 64)  # a checkpoint from another workspace is never shown
    cur = sid_hash(h.get("session_id"))
    anchor = process_anchor()
    try:
        lock = ckpt_lock(wait=2.0).__enter__()
    except (LockTimeout, OSError):
        return
    try:
        cks = [c for c in read_checkpoints(ws, ws_full) if not consumed(ws, c["checkpoint_id"])]
        own, how, other = None, None, None
        for c in cks:
            o = c["owner"]
            if cur and o.get("session") == cur:
                own, how = c, "same session"
            elif source == "clear" and anchor and cur and o.get("anchor") == anchor and o.get("session") != cur:
                own, how = c, "same process after /clear"
            elif other is None:
                other = c
            if own:
                break
        if own is None:
            if other is not None and source in (None, "startup", "clear"):
                age = time.time() - other["written_epoch"]
                if age <= POINTER_MAX_AGE_S:
                    print("Another session's checkpoint exists for this workspace (id %s, age %.1fh). It is not yours and was NOT loaded; "
                          "do not read or act on it unless the human asks." % (other["checkpoint_id"], age / 3600))
            return
        if not claim(ws, own["checkpoint_id"], cur, source or "-"):
            return
        age_h = (time.time() - own["written_epoch"]) / 3600
        problems = []
        if age_h * 3600 > POINTER_MAX_AGE_S:
            problems.append("stale>%dh" % (POINTER_MAX_AGE_S // 3600))
        repo = own.get("repo")
        if repo:
            if not in_git:
                problems.append("repo_missing")
            else:
                head, br = repo.get("head"), repo.get("branch")
                if not head or not all(c in "0123456789abcdef" for c in head):
                    problems.append("head_unrecorded")
                else:
                    r1, o1 = run(["git", "for-each-ref", "--count=1", "--contains", head], cwd, dl)
                    if r1 != 0 or not o1.strip():
                        problems.append("head_unreachable")
                if not br or run(["git", "rev-parse", "--verify", "-q", "refs/heads/" + br], cwd, dl)[0] != 0:
                    problems.append("branch_missing")
        path = os.path.join(ckpt_dir(), own["_name"])
        klass = (own.get("boundary") or {}).get("class", "?")
        local = " LOCAL-ONLY repo: no remote, PR/CI evidence not applicable; external work, deploys and pending decisions are not recorded." if own.get("scope") == "local_only" else ""
        if problems:
            print("Checkpoint %s STALE/UNVERIFIED (%s): %s. Do not trust it; re-verify every item with its 'reverify' "
                  "commands and ask the human. The human decides whether to use it.%s" % (own["checkpoint_id"], ",".join(problems), path, local))
        else:
            print("Checkpoint %s available (yours: %s; verified: workspace, repo, HEAD reachable, branch exists, age %.1fh; state at write: %s): %s. "
                  "Read it, re-verify every item with its 'reverify' commands before acting; repo wins over checkpoint. "
                  "It is a pointer only: pending decisions and external processes are not recorded; the human decides what to resume.%s"
                  % (own["checkpoint_id"], how, age_h, klass, path, local))
    finally:
        lock.__exit__(None, None, None)


def main(argv):
    try:
        if len(argv) < 2 or disabled():
            return 0
        {"statusline": lambda: cmd_statusline(), "stop": cmd_stop, "write": lambda: cmd_write(argv),
         "resume-line": cmd_resume, "suppressed": cmd_suppressed}.get(argv[1], lambda: None)()
    except BaseException as e:  # fail open, silent
        log(argv[1] if len(argv) > 1 else "?", e)
    return 0


if __name__ == "__main__":
    rc = main(sys.argv)
    try:
        sys.stdout.flush()
    except BaseException:
        pass
    sys.exit(0)
