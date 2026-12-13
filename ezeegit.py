#!/usr/bin/env python3
"""eg: a small, friendly git guider for everyday work.

Run it inside a git repository (outside one, it offers init or clone):

    c commit      z undo        d discard     h history     v changes
    b branch      l pull        p push        r pull requests   g GitHub   ? help
    q quit
    f fix conflicts (only when there are conflicts)          Space refreshes

The main screen suggests what to do next; Enter does it.

c can also commit just some of the changes inside a file, or add to (and reword) the
last commit while it isn't on GitHub yet. b, then m, moves commits made on the wrong
branch to a new or existing branch.

Commit takes care of staging for you: it commits all your changes, or the
files you pick. Switching branches keeps unfinished changes with their
branch, and brings them back when you return: no stashing needed.

z undoes your local actions (and the ones before), and redoes them. Discards
keep a full copy (large files too), deleted branches get a local backup, and
committed files stay in history: z brings them back. A merge or rebase that
stops for conflict fixes is undone as a whole (fixes one at a time while it waits).

What undo can't do: take back anything already on GitHub (pushed commits, a
branch deleted there), recreate a merge you cancelled, or bring back files that
were never committed and never discarded through eg. eg says so before those steps.
If eg is stopped in the middle of an action, the next start offers to go back.

What undo covers: committed files, the staging area, and new files up to 20 MB
(the first 5,000). Ignored files (.gitignore), and new files that are bigger or
beyond that count, are left alone: undo neither saves nor removes them, and the
undo screen lists them. Discard is the exception: it keeps a full copy.
Each linked worktree has its own undo list.

b also finishes a branch (brings it into main) and deletes branches.
g puts a project on GitHub, connects an existing repo, sets up your login,
or changes the name and email on your commits.

When eg opens a repo it checks, and asks only if something is missing: your
name and email, a connection to GitHub, the branch's link to GitHub, the
original repo of a fork ("upstream"), and a GitHub login on this computer.

eg runs git quietly in the background. To see the commands (to learn git),
press ? then s.

Needs Python 3.8+, git 2.28+, and `rich` (pip install rich). Runs on Linux and macOS.

eg used to be called gg: its undo history, safety copies and settings are moved
over the first time eg opens a repository.

Contact: ssmaity.us@gmail.com
"""
import getpass
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse
from dataclasses import dataclass
from enum import Enum

try:
    from rich.console import Console
    from rich.text import Text
except ImportError:
    sys.exit("eg needs the 'rich' package. Install it with:  pip install rich")

if os.name == "nt":
    sys.exit("eg runs on Linux and macOS. On Windows, use it inside WSL.")

console = Console(highlight=False)
STYLES = {"h": "bold", "d": "dim", "ok": "green", "cmd": "cyan", "w": "yellow", "e": "red", "tip": "bold magenta"}
KIND = {"M": "modified", "A": "new", "D": "deleted", "R": "renamed", "T": "type changed", "?": "new", "U": "conflict"}


class Screen:
    """What eg printed since begin(), so questions can disappear once answered.
    Only lines eg printed itself are erased; if another program wrote to the terminal
    (editor, pager, gh), everything is left as it is."""
    rows = 0           # terminal rows printed since begin()
    unknown = False    # something else wrote to the terminal
    kept = None        # result lines to show again after erasing


def rows_of(text):
    import math
    from rich.cells import cell_len
    width = max(20, console.size.width)
    return sum(max(1, math.ceil(cell_len(line) / width)) for line in text.split("\n"))


def begin():
    Screen.rows, Screen.unknown, Screen.kept = 0, False, []


def external():
    """Another program is about to use the terminal: don't erase anything this time."""
    Screen.unknown = True


def end():
    """Erase everything printed since begin(), then show only the kept result lines again."""
    kept, Screen.kept = Screen.kept or [], None
    if sys.stdout.isatty() and not Screen.unknown and 0 < Screen.rows < console.size.height - 1:
        sys.stdout.write(f"\x1b[{Screen.rows}F\x1b[J")
        sys.stdout.flush()
        Screen.rows = 0
        for text, style in kept:
            out(text, style)


CREDENTIALS = re.compile(r"(https?://)[^\s/@]+@")


def redact(text):
    """Hide logins written into URLs (https://user:token@host/...) before anything is shown."""
    return CREDENTIALS.sub(r"\1<credentials>@", text)


def out(text="", style=None, keep=False):
    text = redact(text)
    console.print(Text(text, style=STYLES.get(style, style or "")))
    Screen.rows += rows_of(text)
    if keep and Screen.kept is not None:
        Screen.kept.append((text, style))


def ok(msg):
    out("  ✓ " + msg, "ok", keep=True)


def note(msg, style="d"):
    out("  " + msg, style, keep=True)


def plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


# ───────────────────────── input ─────────────────────────

def getkey():
    """One keypress: 'esc', 'enter', or a lowercase character."""
    if not sys.stdin.isatty():  # piped input (scripts, tests): one key per line
        line = sys.stdin.readline()
        if not line:
            raise EOFError
        if line.rstrip("\r\n") == " ":
            return " "
        line = line.strip()
        return "enter" if not line else ("esc" if line == "esc" else line[0].lower())
    ch = _read_key()
    if ch == "\x03":
        raise KeyboardInterrupt
    if ch == "\x04":  # Ctrl+D
        raise EOFError
    return {"\x1b": "esc", "\r": "enter", "\n": "enter"}.get(ch, ch.lower())


def _read_key():
    import select
    import termios
    import tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = os.read(fd, 1).decode(errors="ignore")
        if ch == "\x1b" and select.select([fd], [], [], 0.05)[0]:
            os.read(fd, 16)  # arrow keys: ignore
            ch = ""
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    return ch


def choose(opts, hidden=()):
    bar = Text("  ")
    for i, (k, label) in enumerate(opts):
        bar.append(("  " if i else "") + k, style="bold cyan")
        if label:
            bar.append(" " + label, style="dim")
    console.print(bar)
    Screen.rows += rows_of(bar.plain)
    console.print(Text("› ", style="bold"), end="")
    valid = {k for k, _ in opts} | set(hidden)
    while True:
        k = getkey()
        if k in valid:
            console.print("" if k == "enter" else k)
            Screen.rows += 1
            return k


def ask(question, hint=None):
    out()
    out("? " + question, "h")
    if hint:
        out("  " + hint, "d")
    try:
        answer = input("  > ")
        Screen.rows += rows_of("  > " + answer)
        return answer.strip()
    except (KeyboardInterrupt, EOFError):
        print()
        Screen.rows += 1
        return None


def confirm(question, warn=None):
    if warn:
        out("  ⚠ " + warn, "w")
    out("? " + question, "h")
    return choose([("y", "yes"), ("n", "no")], hidden=("esc",)) == "y"


def pick(items, question, label, allow_all=True, single=None):
    """Pick one item (or all). Returns a list, or None if cancelled.
    With just one item there's nothing to choose: eg asks a plain yes/no instead
    (single(item) gives that question; pressing 1 still works too)."""
    if len(items) == 1:
        out()
        if single:
            out("? " + single(items[0]), "h")
        else:
            out("? " + question, "h")
            out(f"  {label(items[0])}")
        k = choose([("y", "yes"), ("esc", "cancel")], hidden=("1", "a", "n"))
        return None if k in ("esc", "n") else [items[0]]
    out()
    out("? " + question, "h")
    for i, it in enumerate(items, 1):
        out(f"  {i}. {label(it)}")
    if len(items) <= 9:
        opts = [(str(i), "") for i in range(1, len(items) + 1)]
        if allow_all and len(items) > 1:
            opts.append(("a", "all"))
        k = choose(opts + [("esc", "cancel")])
        return None if k == "esc" else list(items) if k == "a" else [items[int(k) - 1]]
    s = ask("Which ones?", "Numbers separated by spaces" + (", or a for all" if allow_all else "") + ".")
    if not s:
        return None
    if allow_all and s.lower() == "a":
        return list(items)
    try:
        return [items[int(x) - 1] for x in s.replace(",", " ").split() if 0 < int(x) <= len(items)] or None
    except ValueError:
        return None


# ───────────────────────── git ─────────────────────────

ENV = {**os.environ, "GIT_EDITOR": "true", "GIT_PAGER": "cat", "GIT_MERGE_AUTOEDIT": "no"}

# Common errors → what to do. First match wins.
HINTS = [
    ("identity", ("please tell me who you are", "unable to auto-detect email"),
     "git doesn't know your name and email yet. g, then w, sets them."),
    ("ssh", ("permission denied (publickey)",), "Your SSH key isn't set up. g, then l, switches you to a simpler login."),
    ("auth", ("authentication failed", "could not read username", "invalid username", "terminal prompts disabled",
              "error: 403", "denied to"), "GitHub didn't accept your login. g, then l, sets it up."),
    ("notfound", ("repository not found",), "Repository not found. Check the URL; private repos need a login (g, then l)."),
    ("network", ("could not resolve host", "failed to connect", "connection timed out", "network is unreachable"),
     "Can't reach the server. Check your internet, VPN, or proxy."),
    ("rejected", ("non-fast-forward", "fetch first", "[rejected]"), "GitHub has commits you don't have. Pull first (l), then push."),
    ("dirty", ("would be overwritten",), "Your uncommitted changes are in the way. Commit them (c) first."),
    ("conflict", ("conflict", "could not apply", "could not revert"), "There are conflicts. Press f to fix them, then c."),
    ("lock", ("index.lock",), "Another git command is running or crashed. If none is running, delete .git/index.lock."),
    ("bigfile", ("exceeds github's file size limit", "gh001"),
     "A file is over 100 MB, which GitHub refuses. Undo the commit (z), and keep that file out (c, then i)."),
]
LAST = {"kind": None}
EXTERNAL_EFFECTS = []  # things the current action did on GitHub, which undo can't reverse


class GitStateError(RuntimeError):
    """A git command failed while recording or restoring state eg relies on for undo."""

    def __init__(self, args, message=""):
        super().__init__(f"git {' '.join(args)}: {message.strip() or 'failed'}")


def checked_git(*args, data=None, env=None):
    """Run git for snapshot, journal and restore steps: any failure stops the whole step,
    because carrying on could leave an incomplete undo record."""
    p = subprocess.run(["git", *args], env=env or ENV, input=data, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise GitStateError(args, p.stderr or p.stdout)
    return p.stdout


def explain(text):
    """Print a plain-language hint for a git error. True if there was one."""
    low = text.lower()
    LAST["kind"] = None
    for kind, needles, hint in HINTS:
        if any(n in low for n in needles):
            LAST["kind"] = kind
            out("  → " + hint, "w", keep=True)
            return True
    return False


# eg runs git quietly. People learning git can turn the commands on: ? then s.
SHOW = {"on": False}
ACTIVITY = {"fetch": "Checking GitHub for new commits…", "push": "Sending your commits to GitHub…",
            "pull": "Getting the newest commits…", "clone": "Downloading the project (big ones take a while)…",
            "submodule": "Downloading the projects it includes…"}


def show_cmd(args, prog="git"):
    if SHOW["on"]:
        out(f"  $ {prog} " + " ".join(shlex.quote(a) for a in args), "cmd", keep=True)


def failed(msg, prog="git"):
    """Say something went wrong in plain words; git's own text only when there's no explanation."""
    if SHOW["on"]:
        for ln in msg.strip().splitlines()[-6:]:
            out("    " + ln, "e", keep=True)
        out(f"  ✗ {prog} reported an error.", "e", keep=True)
        explain(msg)
        return
    out("  ✗ That didn't work.", "e", keep=True)
    if not explain(msg):
        lines = [ln.strip() for ln in msg.strip().splitlines() if ln.strip()][-3:]
        for ln in lines:
            out(f"    {prog} says: {ln}", "d", keep=True)


DEBUG = os.environ.get("EG_DEBUG") == "1"
STATS = {"git": 0}  # git processes started (EG_DEBUG=1 shows how many each screen costs)


def git(*args):
    STATS["git"] += 1
    p = subprocess.run(["git", *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=ENV)
    return p.returncode, p.stdout, p.stderr


def run(*args, live=False):
    """Run git (quietly, unless commands are shown) and explain errors in plain language."""
    show_cmd(args)
    LAST["kind"] = None
    if live and SHOW["on"]:  # network commands, shown: git's progress and password prompts appear
        external()
        cmd = ["git", args[0], "--progress", *args[1:]] if sys.stderr.isatty() else ["git", *args]
        p = subprocess.Popen(cmd, env=ENV, stderr=subprocess.PIPE)
        err = bytearray()
        while chunk := p.stderr.read1(4096):
            sys.stderr.buffer.write(chunk)
            sys.stderr.buffer.flush()
            err += chunk
        if p.wait() == 0:
            return True
        failed(err.decode(errors="replace"))
        return False
    if live:  # network commands, quiet: a plain status line; a missing login fails fast (then eg offers to fix it)
        out("  " + ACTIVITY.get(args[0], "Working…"), "d")
        p = subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env={**ENV, "GIT_TERMINAL_PROMPT": "0"})
        code, o, e = p.returncode, p.stdout, p.stderr
    else:
        code, o, e = git(*args)
    if code == 0:
        return True
    failed((e or o).strip())
    return False


def view(*args):
    """Show output full-screen and scrollable (q closes)."""
    show_cmd(args)
    if not sys.stdout.isatty():
        return print(git(*args)[1], end="")
    env = {k: v for k, v in ENV.items() if k != "GIT_PAGER"}
    env["LESS"] = os.environ.get("LESS", "FRX")
    external()
    subprocess.run(["git", "-c", "color.ui=always", *args], env=env)


_DIRS = {}


def git_dirs():
    """(this worktree's git folder, the folder shared by all worktrees), looked up once per repo."""
    cwd = os.getcwd()
    if cwd not in _DIRS:
        o = git("rev-parse", "--absolute-git-dir", "--git-common-dir")[1].splitlines()
        if len(o) < 2:
            return "", ""
        _DIRS[cwd] = (o[0], os.path.abspath(o[1]))
    return _DIRS[cwd]


class Repo:
    def refresh(self):
        """Read the repository's state. Three git calls in the usual case (status, config, refs),
        plus one or two counts on a branch or a fork, and the stash list only if there is one."""
        started, calls = time.perf_counter(), STATS["git"]
        self.branch = self.oid = self.upstream = self.op = None
        self.ahead = self.behind = 0
        self.staged, self.changes, self.untracked, self.conflicts = [], [], [], []
        toks = git("status", "--porcelain=v2", "--branch", "-z")[1].split("\0")
        i = 0
        while i < len(toks):
            t, i = toks[i], i + 1
            if t.startswith("# "):
                key, _, val = t[2:].partition(" ")
                if key == "branch.head" and val != "(detached)":
                    self.branch = val
                elif key == "branch.oid" and val != "(initial)":
                    self.oid = val
                elif key == "branch.upstream":
                    self.upstream = val
                elif key == "branch.ab":
                    a, b = val.split()
                    self.ahead, self.behind = int(a), abs(int(b))
            elif t[:1] in ("1", "2"):
                p = t.split(" ", 8 if t[0] == "1" else 9)
                orig = None
                if t[0] == "2":
                    orig, i = toks[i], i + 1
                if p[1][0] != ".":
                    self.staged.append((p[-1], p[1][0], orig))
                if p[1][1] != ".":
                    self.changes.append((p[-1], p[1][1], orig))
            elif t[:1] == "u":
                self.conflicts.append((t.split(" ", 10)[10], "U", None))
            elif t[:1] == "?":
                self.untracked.append((t[2:], "?", None))
        gd, common = git_dirs()
        for name, op in (("MERGE_HEAD", "merge"), ("REVERT_HEAD", "revert"), ("CHERRY_PICK_HEAD", "cherry-pick"),
                         ("rebase-merge", "rebase"), ("rebase-apply", "rebase")):
            if os.path.exists(os.path.join(gd, name)):
                self.op = op
                break

        # One config read: remotes, and this branch's linked pull request (with its last known state).
        self.urls, self.pr, self.pr_state = {}, "", ""
        prefix = f"branch.{self.branch}.".lower() if self.branch else None
        for ln in git("config", "--get-regexp", r"^(remote\..*\.url|branch\..*\.egpr(state)?)$")[1].splitlines():
            key, _, val = ln.partition(" ")
            if key.startswith("remote."):
                self.urls[key[len("remote."):-len(".url")]] = val
            elif prefix and key.lower() == prefix + "egpr":
                self.pr = val.strip()
            elif prefix and key.lower() == prefix + "egprstate":
                self.pr_state = val.strip()
        self.remotes = list(self.urls)

        # One refs read: branches, remote-tracking branches, and eg's set-aside copies.
        self.branches, remote_refs, subjects = [], set(), []
        for ln in git("for-each-ref", "--format=%(refname)%1f%(subject)", "refs/heads", "refs/remotes",
                      ASIDE)[1].splitlines():
            ref, _, subj = ln.partition("\x1f")
            if ref.startswith("refs/heads/"):
                self.branches.append(ref[len("refs/heads/"):])
            elif ref.startswith("refs/remotes/"):
                remote_refs.add(ref[len("refs/remotes/"):])
            elif subj:
                subjects.append(legacy_label(subj))
        self.base = next((b for b in ("main", "master") if b in self.branches), None)
        self.base_ref = self.base
        self.behind_base = 0  # a branch: new commits on main it doesn't have yet (as of the last check)
        if self.base and self.branch and self.branch != self.base and self.oid:
            self.base_ref = next((f"{rem}/{self.base}" for rem in ("upstream", "origin")
                                  if rem in self.urls and f"{rem}/{self.base}" in remote_refs), self.base)
            code, n, _ = git("rev-list", "--count", f"HEAD..{self.base_ref}")
            self.behind_base = int(n.strip()) if code == 0 and n.strip() else 0
        self.fork_behind = 0  # forks: new commits in the original project (as of the last check)
        if "upstream" in self.urls and self.base and self.branch == self.base and self.oid \
                and f"upstream/{self.base}" in remote_refs:
            code, n, _ = git("rev-list", "--count", f"HEAD..refs/remotes/upstream/{self.base}")
            self.fork_behind = int(n.strip()) if code == 0 and n.strip() else 0
        try:  # the stash is shared by all worktrees, so its log is in the common folder
            with open(os.path.join(common, "logs", "refs", "stash")) as f:
                self.stashes = sum(1 for ln in f if ln.strip())
        except OSError:
            self.stashes = 0
        if self.stashes:
            subjects += [legacy_label(s_) for s_ in git("stash", "list", "--format=%s")[1].splitlines()]
        self.set_aside = 0
        for subject in subjects:  # changes parked for another existing branch come back by themselves: not counted
            parked_for = subject.split(": " + AUTO, 1)[1] if ": " + AUTO in subject else None
            if parked_for is None or (parked_for not in self.branches and parked_for != self.branch):
                self.set_aside += 1
        if DEBUG:
            out(f"  [refresh: {STATS['git'] - calls} git calls, {(time.perf_counter() - started) * 1000:.0f} ms]", "d")

    def dirty(self):
        return bool(self.staged or self.changes or self.untracked or self.conflicts)


def label(f):
    return f"{f[0]}  ({KIND.get(f[1], 'changed')})"


def all_changes(r):
    """Every changed path once, staged or not (people shouldn't need to care)."""
    seen, files = set(), []
    for f in r.conflicts + r.staged + r.changes + r.untracked:
        if f[0] not in seen:
            seen.add(f[0])
            files.append(f)
    return files


def has_markers(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return any(ln.startswith(("<<<<<<< ", ">>>>>>> ")) for ln in fh)
    except OSError:
        return False


# What a leaked secret usually looks like. Checked on the lines a commit adds, in any file.
SECRET_PATTERNS = [
    ("a private key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")),
    ("a GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})")),
    ("an AWS access key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("a Slack token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("a Google API key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}")),
    ("a Stripe key", re.compile(r"\b[sr]k_live_[0-9A-Za-z]{20,}")),
    ("an API key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{32,}")),
    ("a login written into a URL", re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/:@'\"]+:[^\s/@'\"]{3,}@")),
    ("a password or key in the code", re.compile(
        r"""(?i)\b[\w.-]*(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?key|auth[_-]?token|access[_-]?token)"""
        r"""["']?\s*[:=]\s*["']([^"'\s]{8,})["']""")),
]
PLACEHOLDER = re.compile(r"(?i)[${}<>%*]|example|changeme|your[_-]|xxxx|dummy|test|fake|placeholder|redacted")
SCAN_LIMIT = 2 * 1024 * 1024  # new files bigger than this are not read


def secret_hits(lines):
    """[(line number, what it looks like, a masked preview)] for (number, text) pairs."""
    hits = []
    for n, text in lines:
        for what, pattern in SECRET_PATTERNS:
            m = pattern.search(text)
            if not m:
                continue
            value = m.group(m.lastindex or 0)
            if m.lastindex and PLACEHOLDER.search(value):  # password = "changeme", api_key = "${KEY}"
                continue
            shown = value[:4] + "…" + value[-2:] if len(value) > 10 else "…"
            hits.append((n, what, shown))
            break
    return hits


def scan_for_secrets(files, has_commits):
    """{path: hits} for the lines these files would add: changes to tracked files, and new files whole."""
    found = {}
    tracked = [p for f in files if f[1] not in ("?", "D") for p in (f[0],)]
    if tracked and has_commits:
        path, n = None, 0
        for ln in git("diff", "HEAD", "-U0", "--no-color", "--no-ext-diff", "--", *tracked)[1].splitlines():
            if ln.startswith("+++ "):
                path = ln[6:] if ln.startswith("+++ b/") else None
            elif ln.startswith("@@"):
                m = re.search(r"\+(\d+)", ln)
                n = int(m.group(1)) if m else 0
            elif ln.startswith("+") and path:
                for hit in secret_hits([(n, ln[1:])]):
                    found.setdefault(path, []).append(hit)
                n += 1
    for f in files:
        if f[1] != "?" and not (f[1] == "A" and not has_commits):
            continue
        paths = [f[0]]
        if f[0].endswith("/"):  # a whole new folder
            paths = [os.path.join(root, name) for root, _, names in os.walk(f[0]) for name in names][:500]
        for p in paths:
            try:
                if os.path.getsize(p) > SCAN_LIMIT:
                    continue
                with open(p, "rb") as fh:
                    data = fh.read()
            except OSError:
                continue
            if b"\0" in data[:8000]:  # binary
                continue
            lines = enumerate(data.decode("utf-8", errors="replace").splitlines(), 1)
            hits = secret_hits(lines)
            if hits:
                found[p] = hits
    return found


JUNK = {"node_modules", "__pycache__", ".DS_Store", "Thumbs.db", ".venv", "venv", ".ipynb_checkpoints"}


def is_junk(path):
    """Files that almost never belong in git: secrets, caches, installed packages."""
    name = path.rstrip("/").split("/")[-1]
    secret = (name == ".env" or name.startswith(".env.")) and not name.endswith((".example", ".sample"))
    return secret or name in JUNK or name.endswith((".pyc", ".log"))


def ignore(paths):
    """Add paths to .gitignore so git leaves them alone from now on."""
    lines = []
    for p in paths:
        name = p.rstrip("/").split("/")[-1]
        lines.append(name + ("/" if p.endswith("/") else "") if is_junk(p) else "/" + p)
    old = open(".gitignore").read() if os.path.exists(".gitignore") else ""
    new = [ln for ln in dict.fromkeys(lines) if ln not in old.splitlines()]
    with open(".gitignore", "a") as fh:
        fh.write(("" if not old or old.endswith("\n") else "\n") + "".join(ln + "\n" for ln in new))
    out("  + added " + ", ".join(new or lines) + " to .gitignore", "cmd", keep=True)


def names(files, limit=6):
    n = [f[0] for f in files]
    return ", ".join(n[:limit]) + (f", +{len(n) - limit} more" if len(n) > limit else "")


def tip(r):
    if r.conflicts:
        return (f"Some files have conflicts. Fix them, then c to continue"
                f"{f' (x cancels the {r.op})' if r.op else ''}. Press f for help.")
    if r.op:
        return f"c to finish the {r.op}, or x to cancel it."
    if r.dirty():
        return "You have changes. c to commit, d to discard."
    if not r.oid:
        return "No commits yet. Add some files, then c to commit."
    if not r.remotes:
        return "Not on GitHub yet. g to put it there."
    if r.behind and r.ahead and r.branch not in SHARED and r.branch != r.base:
        return "Your branch and GitHub's copy have split. p to sort it out."
    if r.behind:
        return f"The remote has {plural(r.behind, 'new commit')}. l to pull."
    state = pr_state(r)
    if r.ahead and r.pr and state not in ("MERGED", "CLOSED"):
        return f"{plural(r.ahead, 'commit')} not pushed. p updates pull request #{r.pr}."
    if r.ahead:
        return f"{plural(r.ahead, 'commit')} not pushed. p to push, z to undo."
    if r.branch and not r.upstream:
        return "This branch isn't on the remote yet. p to publish it."
    if r.fork_behind:
        return (f"The original project has {plural(r.fork_behind, 'new commit')}. "
                f"g then y gets {'it' if r.fork_behind == 1 else 'them'}.")
    if r.behind_base:
        return (f"{r.base_ref} has {plural(r.behind_base, 'new commit')}. "
                f"b then u brings {'it' if r.behind_base == 1 else 'them'} into this branch.")
    if r.pr and r.branch != r.base:
        return {"OPEN": f"Pull request #{r.pr} is open for this branch. r to see it.",
                "DRAFT": f"Pull request #{r.pr} is a draft. r to see it, or mark it ready on GitHub.",
                "MERGED": f"Pull request #{r.pr} was merged. b then w goes back to {r.base or 'main'}; "
                          "then l gets the merged work.",
                "CLOSED": f"Pull request #{r.pr} was closed without merging. r to see it."}.get(
            state, f"This branch is linked to pull request #{r.pr}. r to see its status.")
    if r.base and r.branch and r.branch != r.base:
        return f"When this branch is done, b then f brings it into {r.base}."
    if r.set_aside:
        return f"You have {plural(r.set_aside, 'set')} of changes set aside. z, then f, brings {'it' if r.set_aside == 1 else 'them'} back."
    return "All committed and pushed."


def status(r):
    out()
    head = f"● On {r.branch}" if r.branch else f"● Not on a branch (at {(r.oid or '?')[:7]})"
    if r.ahead:
        head += f"  ↑{r.ahead} to push"
    if getattr(r, "pr", ""):
        state = pr_state(r)
        head += f"  · pull request #{r.pr}" + (f" ({state.lower()})" if state else "")
    if r.behind:
        head += f"  ↓{r.behind} to pull"
    out(head, "h")
    if r.op:
        out(f"  ⚠ A {r.op} is in progress.", "w")
    files = all_changes(r)
    conflicted = {f[0] for f in r.conflicts}
    new = [f for f in files if f[1] in ("?", "A") and f[0] not in conflicted]
    changed = [(f[0] + (" (deleted)" if f[1] == "D" else ""),) + f[1:] for f in files
               if f[1] not in ("?", "A") and f[0] not in conflicted]
    for title, group, style in (("Conflicts: ", r.conflicts, "e"), ("Changed:   ", changed, "w"),
                                ("New:       ", new, "ok")):
        if group:
            out(f"  {title}{names(group)}", style)
    if r.set_aside:
        out(f"  Set aside: {r.set_aside}", "d")
    if not r.dirty():
        out("  Working tree clean", "d")
    nxt = suggest(r)
    if nxt:
        out(f"  Next: {nxt[1]}  (Enter)", "tip")
    else:
        out("  " + tip(r), "tip")


def suggest(r):
    """The one action that most likely comes next, as (key, what it does), or None when all is done.
    Enter runs it. Keys in capitals are steps that otherwise sit inside a menu (b, then u, ...)."""
    files = all_changes(r)
    if r.conflicts:
        return "f", "fix the conflicts"
    if r.op:
        return "c", f"finish the {r.op}"
    if files:
        return "c", f"commit your {plural(len(files), 'changed file')}"
    if not r.oid:
        return None
    if not r.remotes:
        return None if setting("noRemote") else ("g", "put it on GitHub")
    if r.behind and r.ahead and r.branch not in SHARED and r.branch != r.base:
        return "p", "sort out the split with GitHub"
    if r.behind:
        return "l", f"get the {plural(r.behind, 'new commit')}"
    state = pr_state(r)
    if r.ahead:
        return "p", f"push {plural(r.ahead, 'commit')}" + (
            f" (updates pull request #{r.pr})" if r.pr and state not in ("MERGED", "CLOSED") else "")
    if r.branch and not r.upstream:
        return "p", f"publish {r.branch}"
    if r.fork_behind:
        return "Y", "get the original project's new commits"
    if r.behind_base:
        return "U", f"bring {r.base_ref}'s new commits into this branch"
    if r.pr and state == "MERGED" and r.base:
        return "W", f"switch to {r.base}: this branch's pull request was merged"
    if r.base and r.branch and r.branch != r.base and not r.pr:
        if any("github.com" in u for u in r.urls.values()):
            return "r", "open a pull request for this branch"
        return "F", f"finish this branch (bring it into {r.base})"
    if r.set_aside:
        return "u", "bring back the changes set aside"
    return None


# ───────────────────────── actions ─────────────────────────

def pick_some(files):
    """Let the user type the numbers of the files they want."""
    while True:
        s_ = ask("Which files? Type their numbers, separated by spaces (for example: 1 3).",
                 "Leave empty to cancel.")
        if not s_:
            return None
        try:
            idx = [int(x) for x in s_.replace(",", " ").split()]
            if idx and all(0 < i <= len(files) for i in idx):
                return [files[i - 1] for i in dict.fromkeys(idx)]
        except ValueError:
            pass
        out(f"  Use numbers from 1 to {len(files)}.", "e")


def finish_op(r):
    """After fixing conflicts: save the fixes and continue the merge/rebase/etc."""
    left = [f[0] for f in r.conflicts if has_markers(f[0])]
    if left:
        return note(f"These files still have conflict markers (<<<<<<<): {', '.join(left)}. "
                    "Press f to fix them.", "w")
    if not run("add", "-A"):
        return
    if run("commit", "--no-edit") if r.op == "merge" else run(r.op, "--continue"):
        ok(f"Finished the {r.op}.")
        bring_back_after_finishing()
        if r.op == "cherry-pick":
            finish_move()


def last_commit_unpushed(r):
    """The last commit exists only on this computer (so changing it affects nobody else)."""
    return bool(r.oid) and git("rev-list", "-1", "HEAD", "--not", "--remotes")[1].strip() == r.oid


def splittable(f):
    """A changed tracked file whose changes can be picked one by one."""
    return f[1] == "M"


def act_commit(r):
    if r.op:
        return finish_op(r)
    files = all_changes(r)
    can_amend = last_commit_unpushed(r)
    last = git("log", "-1", "--format=%s")[1].strip() if r.oid else ""
    if not files:
        if can_amend and confirm(f'Nothing new to commit. Change the message of your last commit, "{last}"?',
                                 "It isn't on GitHub yet, so changing it affects nobody else."):
            return amend(r, [], last)
        return note("Nothing to commit: no changes since the last commit.")
    out()
    opts = []
    if len(files) == 1:  # one file: nothing to pick
        out(f"? Commit your change to {files[0][0]} ({KIND.get(files[0][1], 'changed')})?", "h")
        opts.append(("y", "commit"))
    else:
        out("? These changes will be committed:", "h")
        for i, f in enumerate(files, 1):
            out(f"  {i}. {label(f)}")
        opts += [("y", "commit all"), ("p", "pick files")]
    if any(splittable(f) for f in files):
        opts.append(("h", "pick changes inside files"))
    if can_amend:
        opts.append(("a", "add to the last commit"))
    k = choose(opts + [("i", "never commit " + ("this file" if len(files) == 1 else "a file")), ("esc", "cancel")],
               hidden=("enter", "1"))
    if k == "esc":
        return
    if k == "i":
        return never_commit(r, files)
    if k == "h":
        return commit_hunks(r, files)
    amending = k == "a"
    if amending:
        out(f'  Your last commit, "{last}", is not on GitHub yet: these changes become part of it.', "d")
        if len(files) > 1:
            out("? Add which changes to it?", "h")
            k = choose([("y", "all of them"), ("p", "pick files"), ("esc", "cancel")], hidden=("enter",))
            if k == "esc":
                return
        else:
            k = "y"
    chosen = files if k in ("y", "enter", "1") else pick_some(files)
    if not chosen:
        return

    # Safety nets, since everything is included by default.
    marked = [f[0] for f in chosen if f in r.conflicts and has_markers(f[0])]
    if marked:
        return note(f"{', '.join(marked)} still has conflict markers (<<<<<<<). Press f to fix it, "
                    "then commit.", "w")
    junk = [f for f in chosen if f[1] == "?" and is_junk(f[0])]
    extra = []
    if junk:
        secret = any(f[0].split("/")[-1].startswith(".env") for f in junk)
        out(f"  ⚠ {names(junk)} usually shouldn't be committed"
            + (" (it may contain passwords or keys)." if secret else " (caches or installed packages)."), "w")
        out("? What do you want to do?", "h")
        j = choose([("i", "leave them out and ignore them (recommended)"), ("y", "include them"), ("esc", "cancel")])
        if j == "esc":
            return
        if j == "i":
            ignore([f[0] for f in junk])
            chosen = [f for f in chosen if f not in junk]
            extra = [".gitignore"]
    secrets = scan_for_secrets(chosen, bool(r.oid))
    if secrets:
        out()
        out("  ⚠ This looks like a password, key or token. Once it's pushed, it's in the project's history "
            "for good.", "w")
        for path, hits in secrets.items():
            for n, what, shown in hits[:3]:
                out(f"    {path}, line {n}: {what} ({shown})", "w")
            if len(hits) > 3:
                out(f"    {path}: {len(hits) - 3} more", "w")
        out("  Keep secrets in a file git ignores (like .env) or in environment variables instead.", "d")
        out("? What do you want to do?", "h")
        s_ = choose([("l", "leave these files out of this commit"), ("y", "commit anyway (it's not a real secret)"),
                     ("esc", "cancel")])
        if s_ == "esc":
            return
        if s_ == "l":
            flagged = set(secrets)
            chosen = [f for f in chosen if f[0] not in flagged and not any(
                p.startswith(f[0]) for p in flagged if f[0].endswith("/"))]
            out(f"  Left out: {', '.join(sorted(flagged))}", "d", keep=True)
    deleted = [f for f in chosen if f[1] == "D"]
    if deleted:
        out(f"  ⚠ These files were deleted and would be removed from the project: {names(deleted)}", "w")
        out("  (They stay in the project's history, and z, then f, can bring them back later.)", "d")
        out("? Include the deletions in this commit?", "h")
        d = choose([("y", "yes, I deleted them on purpose"), ("n", "no, leave them out"), ("esc", "cancel")])
        if d == "esc":
            return
        if d == "n":
            chosen = [f for f in chosen if f not in deleted]
            out("  Left out. To get them back right away: z, then f.", "d", keep=True)
    big = [f[0] for f in chosen if os.path.isfile(f[0]) and os.path.getsize(f[0]) >= 50 * 1024 * 1024]
    if big and not confirm("Commit anyway?", f"{', '.join(big)} is very large. GitHub refuses files over 100 MB" +
                           "; i on the commit screen keeps a file out of git."):
        return
    if not chosen and not extra:
        return note("Nothing left to commit.")
    if amending:
        return amend(r, chosen + [(p, "M", None) for p in extra], last, everything=chosen == files and not extra)

    msg = ask("Describe this change:", "A short summary, for example: Fix login bug. Leave empty to cancel.")
    if not msg:
        return
    if chosen == files and not extra:
        done = run("add", "-A") and run("commit", "-q", "-m", msg)
    elif not chosen and not extra:
        return
    else:
        paths = [p for f in chosen for p in (f[0], f[2]) if p] + extra
        done = run("add", "-A", "--", *paths) and run("commit", "-q", "-m", msg, "--", *paths)
    if done:
        ok(f"Committed {plural(len(chosen) + len(extra), 'file')}.")


def amend(r, chosen, last, everything=False):
    """Fix the last commit (only ever one that isn't pushed): add changes to it, and/or reword it."""
    msg = ask(f'Message for the commit (Enter keeps "{last}"):', "Type a new one to change it.")
    if msg is None:
        return
    msg = msg or last
    if not chosen and msg == last:
        return note("Nothing changed.")
    if everything:
        done = run("add", "-A") and run("commit", "--amend", "-q", "-m", msg)
    elif chosen:
        paths = [p for f in chosen for p in (f[0], f[2]) if p]
        done = run("add", "-A", "--", *paths) and run("commit", "--amend", "-q", "-m", msg, "--", *paths)
    else:  # just the message; whatever is staged stays staged, not added
        done = run("commit", "--amend", "-q", "--only", "-m", msg)
    if done:
        ACTION_LABEL["label"] = f'fix the last commit "{msg}"'
        what = f"added {plural(len(chosen), 'file')}" if chosen else "reworded it"
        ok(f'Fixed the last commit ({what}): "{msg}". z undoes it.')


# ───────────────────────── commit only some changes inside a file ─────────────────────────

def file_hunks(path):
    """(header lines, [hunk lines]) of a tracked file's changes since the last commit."""
    diff = git("diff", "HEAD", "--no-color", "--no-ext-diff", "-U3", "--", path)[1]
    header, hunks = [], []
    for ln in diff.splitlines(keepends=True):
        if ln.startswith("@@"):
            hunks.append([ln])
        elif hunks:
            hunks[-1].append(ln)
        else:
            header.append(ln)
    if any(ln.startswith("Binary files") for ln in header):
        return header, []
    return header, hunks


def show_hunk(hunk, limit=20):
    m = re.match(r"@@ -(\d+)", hunk[0])
    out(f"    at line {m.group(1) if m else '?'}", "d")
    body = hunk[1:]
    for ln in body[:limit]:
        text = ln.rstrip("\r\n")
        out("    " + text, "ok" if ln.startswith("+") else "e" if ln.startswith("-") else "d")
    if len(body) > limit:
        out(f"    ... {len(body) - limit} more lines", "d")


def commit_hunks(r, files):
    """Go through the changes one place at a time and commit only the ones picked. The rest stay in
    your files, uncommitted. Built in a separate staging area, so nothing else gets swept in."""
    patch, whole, picked = [], [], 0
    for f in files:
        if splittable(f):
            header, hunks = file_hunks(f[0])
        else:
            header, hunks = [], []
        if not hunks:
            out()
            out(f"? Include {label(f)}?", "h")
            k = choose([("y", "yes"), ("n", "no"), ("q", "stop here"), ("esc", "cancel")])
            if k == "esc":
                return
            if k == "q":
                break
            if k == "y":
                whole.append(f)
            continue
        chosen = []
        for n, hunk in enumerate(hunks, 1):
            out()
            out(f"  {f[0]}: change {n} of {len(hunks)}", "h")
            show_hunk(hunk)
            out("? Commit this change?", "h")
            k = choose([("y", "yes"), ("n", "no"), ("a", "this and the rest of the file"),
                        ("d", "none of the rest of the file"), ("q", "stop here"), ("esc", "cancel")])
            if k == "esc":
                return
            if k in ("q", "d"):
                break
            if k == "a":
                chosen += hunks[n - 1:]
                break
            if k == "y":
                chosen.append(hunk)
        if chosen:
            patch += header + [ln for h in chosen for ln in h]
            picked += len(chosen)
        if k == "q":
            break
    if not patch and not whole:
        return note("Nothing picked, so nothing was committed.")
    added = [ln[1:] for ln in patch if ln.startswith("+") and not ln.startswith("+++")]
    hits = secret_hits(enumerate(added, 1))
    whole_secrets = scan_for_secrets(whole, bool(r.oid))
    if (hits or whole_secrets) and not confirm(
            "Commit anyway?", "The picked changes look like they contain a password, key or token: "
            + ", ".join({h[1] for h in hits} | {h[1] for v in whole_secrets.values() for h in v}) + "."):
        return
    msg = ask("Describe this change:", "A short summary, for example: Fix login bug. Leave empty to cancel.")
    if not msg:
        return
    gd = git_dirs()[0]
    tmp = os.path.join(gd, "eg-partial-index")
    env = {**ENV, "GIT_INDEX_FILE": tmp}
    try:
        start = ["read-tree", "HEAD"] if r.oid else ["read-tree", "--empty"]
        steps = [subprocess.run(["git", *start], env=env, capture_output=True, text=True)]
        if patch:
            steps.append(subprocess.run(["git", "apply", "--cached", "--recount", "-"], env=env, input="".join(patch),
                                        capture_output=True, text=True))
        paths = [p for f in whole for p in (f[0], f[2]) if p]
        if paths:
            steps.append(subprocess.run(["git", "add", "-A", "--", *paths], env=env, capture_output=True, text=True))
        bad = next((p for p in steps if p.returncode), None)
        if bad:
            return failed(bad.stderr)
        show_cmd(["commit", "-m", msg])
        p = subprocess.run(["git", "commit", "-q", "-m", msg], env=env, capture_output=True, text=True)
        if p.returncode:
            return failed(p.stderr or p.stdout)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    # The real staging area still has the old version of the committed files: bring it up to date,
    # so the changes that weren't picked show as uncommitted (staged versions you made stay staged).
    old = {ln.split("\t", 1)[1]: ln.split()[2] for ln in git("ls-tree", "-r", "HEAD~1")[1].splitlines()} \
        if git("rev-parse", "-q", "--verify", "HEAD~1")[0] == 0 else {}
    touched = {ln[len("+++ b/"):].rstrip("\n") for ln in patch if ln.startswith("+++ b/")} | set(paths)
    for path in touched:
        staged = git("ls-files", "-s", "--", path)[1].split()
        if not staged or (len(staged) > 1 and staged[1] == old.get(path)):
            git("reset", "-q", "--", path)
    n = picked + len(whole)
    ok(f"Committed {plural(n, 'picked change')}. The rest are still in your files, not committed.")


def act_discard(r):
    if r.op:
        return note(f"Finish (c) or cancel (x) the {r.op} first.", "w")
    if not r.oid:
        return note("Before the first commit there's nothing to go back to. Edit or delete files yourself.")
    items = [f for f in all_changes(r) if f[1] != "U"]
    if not items:
        return note("Nothing to discard.")
    if len(items) == 1:  # one file: straight to the question
        sel = items
        if not confirm(f"Discard changes to {items[0][0]}?", "It goes back to how it was in the last commit."):
            return
    else:
        sel = pick(items, "Which changes do you want to throw away?", label)
        if not sel or not confirm("Discard?", "The files go back to how they were in the last commit."):
            return
    # A copy is kept (out of sight). It includes large files too, so undo can always put
    # everything back, whatever the size limits of ordinary undo snapshots.
    paths = [p for f in sel for p in (f[0], f[2]) if p]
    saved = aside_push("eg: discarded " + names(sel), paths)
    if saved.failed:
        return note("Nothing was discarded: eg couldn't make its safety copy first.", "e")
    if saved:
        DISCARDED.update(ref=saved.ref, sha=saved.sha, label="eg: discarded " + names(sel))
        ok("Discarded. A copy is kept, just in case (z undoes it).")
        discards = [i for i in aside_list() if i[0].startswith(ASIDE) and ": eg: discarded " in i[2]]
        for where, _, _ in discards[KEEP_DISCARDS:]:
            git("update-ref", "-d", where)


DISCARDED = {}  # the copy made by the discard currently running (for its undo record)


def kept_label(subject):
    """Turn git's stash descriptions into plain words."""
    m = re.match(r"^(?:WIP on|On) ([^:]+): (.*)$", subject)
    if not m:
        return subject
    branch, what = m.groups()
    if subject.startswith("WIP on"):
        what = "unnamed changes"
    elif what.startswith("eg: discarded "):
        what = "discarded: " + what[len("eg: discarded "):]
    elif what.startswith(AUTO):
        owner = what[len(AUTO):]
        exists = git("rev-parse", "-q", "--verify", f"refs/heads/{owner}")[0] == 0
        return f"unfinished work on {owner}" + (" (comes back by itself when you switch to it)" if exists
                                                  else " (that branch was deleted)")
    elif what.startswith("eg-auto: "):
        what = "set aside " + what[len("eg-auto: "):]
    return f"{what}  (from {branch})"


AUTO = "eg-auto: unfinished work on "
WHILE = "eg-auto: while "
ASIDE = "refs/eg-aside/"  # eg's own safety copies: kept inside .git, out of git's stash list
KEEP_DISCARDS = 20


# ── eg used to be called gg: its records and settings move over once per repository

LEGACY_LABELS = (("gg-auto: ", "eg-auto: "), ("gg: discarded ", "eg: discarded "))
LEGACY_REFS = ("refs/gg-undo/", "refs/gg-redo/", "refs/gg-aside/", "refs/gg-backup/")
LEGACY_SETTINGS = ("noRemote", "forkChecked", "forkOffered", "loginSkipped")


def legacy_label(subject):
    """Descriptions written by gg read like eg's own."""
    for old, new in LEGACY_LABELS:
        subject = subject.replace(old, new)
    return subject


def legacy_ref(ref):
    return "refs/eg-" + ref[len("refs/gg-"):] if ref and ref.startswith("refs/gg-") else ref


def migrate_from_gg():
    """Move gg's undo history, safety copies, branch backups and settings to eg's names.
    One git transaction for the refs: either all of them move, or none do."""
    moves = []
    for ln in git("for-each-ref", "--format=%(objectname) %(refname)", *LEGACY_REFS)[1].splitlines():
        sha, ref = ln.split(" ", 1)
        moves.append(f"create {legacy_ref(ref)} {sha}\ndelete {ref} {sha}\n")
    if moves:
        p = subprocess.run(["git", "update-ref", "--stdin"], input="".join(moves), text=True,
                           capture_output=True, env=ENV)
        if p.returncode:
            note("Couldn't move gg's undo history to eg (it's kept as it was): " + p.stderr.strip(), "w")
            return
    for key in LEGACY_SETTINGS:
        val = git("config", "--local", f"gg.{key}")[1].strip()
        if val:
            git("config", "--local", f"eg.{key}", val)
            git("config", "--local", "--unset", f"gg.{key}")
    for ln in git("config", "--local", "--get-regexp", r"^branch\..*\.ggpr$")[1].splitlines():
        key, _, val = ln.partition(" ")
        git("config", "--local", key[:-len("ggpr")] + "egPr", val)
        git("config", "--local", "--unset", key)
    if not git("config", "--global", "eg.showCommands")[1].strip():
        old = git("config", "--global", "gg.showCommands")[1].strip()
        if old:
            git("config", "--global", "eg.showCommands", old)
    if moves:
        note(f"Moved gg's undo history and safety copies to eg ({plural(len(moves), 'record')}).")


class AsideStatus(Enum):
    EMPTY = "nothing to save"
    SAVED = "saved"
    FAILED = "failed"


@dataclass
class AsideResult:
    status: AsideStatus
    ref: str = ""
    sha: str = ""

    def __bool__(self):  # "if parked:" means "something was really saved"
        return self.status is AsideStatus.SAVED

    @property
    def failed(self):
        return self.status is AsideStatus.FAILED


def aside_push(label, paths=()):
    """Put uncommitted changes (all, or just `paths`) somewhere safe, out of sight.
    git's stash does the work; the copy then moves to eg's own storage, so `git stash list`
    (and tools like VS Code) stay clean. Nothing to save, saved, and failed are kept apart:
    a failed safety copy must stop whatever was about to happen."""
    spec = ["--", *paths] if paths else []
    if not git("status", "--porcelain", *spec)[1].strip():
        return AsideResult(AsideStatus.EMPTY)
    before = git("rev-parse", "-q", "--verify", "refs/stash")[1].strip()
    if not run("stash", "push", "--include-untracked", "-m", label, *spec):
        return AsideResult(AsideStatus.FAILED)
    sha = git("rev-parse", "-q", "--verify", "refs/stash")[1].strip()
    if not sha or sha == before:
        return AsideResult(AsideStatus.FAILED)
    ref = f"{ASIDE}{time.time_ns():020d}"
    if git("update-ref", ref, sha)[0] != 0:
        return AsideResult(AsideStatus.SAVED, "", sha)  # still safe: it stays in git's stash list
    git("stash", "drop", "-q")
    return AsideResult(AsideStatus.SAVED, ref, sha)


def aside_list():
    """[(where, sha, subject)], newest first: eg's copies, then stashes made outside eg (or by older eg)."""
    items = []
    for ln in git("for-each-ref", "--sort=-refname", "--format=%(refname)%1f%(objectname)%1f%(subject)", ASIDE)[1].splitlines():
        ref, sha, subject = ln.split("\x1f", 2)
        items.append((ref, sha, legacy_label(subject)))
    for ln in git("stash", "list", "--format=%gd%x1f%H%x1f%gs")[1].splitlines():
        ref, sha, subject = ln.split("\x1f", 2)
        items.append((ref, sha, legacy_label(subject)))
    return items


def aside_apply(item):
    """Put one set-aside copy back into the files. True if it went back cleanly."""
    where, sha, _ = item
    if not apply_copy(sha):
        return False
    if where.startswith(ASIDE):
        git("update-ref", "-d", where)
    else:
        git("stash", "drop", "-q", where)
    return True


def apply_copy(sha):
    """Put a saved copy back exactly: staged changes staged, the rest unstaged. If the staging
    part can't go back as it was, the changes still come back, all unstaged."""
    show_cmd(["stash", "apply", "--index", sha])
    if git("stash", "apply", "--index", sha)[0] == 0:
        return True
    return run("stash", "apply", sha)  # --index refuses before changing anything


def set_aside(label):
    return aside_push(label)


def find_set_aside(label):
    return next((i for i in aside_list() if i[2].endswith(": " + label)), None)


def bring_back(label, message):
    """Put changes that were set aside back into the files."""
    item = find_set_aside(label)
    if not item:
        return
    if aside_apply(item):
        ok(message)
    else:
        out("  Your changes are safe: z, then f, brings them back once the clash is fixed.", "d", keep=True)


def bring_back_after_finishing():
    """Changes set aside while finishing, reversing, etc. come back once that's done (or cancelled)."""
    for item in reversed([i for i in aside_list() if (": " + WHILE) in i[2]]):
        if aside_apply(item):
            ok("Your uncommitted changes are back.")
        else:
            out("  Your uncommitted changes are safe: z, then f, brings them back.", "d", keep=True)


def switch_branch(r, target):
    """Switch branches; unfinished changes stay with the branch they were made on."""
    here = r.branch
    parked = set_aside(AUTO + here) if here else AsideResult(AsideStatus.EMPTY)
    if parked.failed:
        note("Didn't switch: eg couldn't put your unfinished changes somewhere safe first.", "e")
        return False
    if not run("switch", target):
        if parked:
            bring_back(AUTO + here, "Your changes are back where they were.")
        return False
    ok(f"Switched to {target}")
    if parked:
        out(f"  Your unfinished changes stay with {here}. They come back when you switch to it again.", "d", keep=True)
    bring_back(AUTO + target, f"Your unfinished changes on {target} are back.")
    return True


def act_reverse(r):
    if not r.oid:
        return note("No commits yet.")
    unpushed = set(git("rev-list", "HEAD", "--not", "--remotes")[1].split())
    commits = [ln.split("\x1f") for ln in git("log", "-n9", "--format=%h%x1f%H%x1f%s")[1].splitlines()]
    sel = pick(commits, "Which commit do you want to reverse? (newest first)",
               lambda c: f"{c[0]}  {c[2]}  ({'not pushed' if c[1] in unpushed else 'pushed'})", allow_all=False)
    if not sel:
        return
    short, full, subject = sel[0]
    if full == commits[0][1] and full in unpushed:  # latest and not pushed: can be undone cleanly
        out()
        out(f'? Reverse "{subject}"', "h")
        out("  u. Uncommit it: the changes stay in your files, just not committed")
        out("  n. Add a new commit that cancels it (the changes disappear from your files)")
        k = choose([("u", "uncommit"), ("n", "new commit"), ("esc", "cancel")])
        if k == "u":
            if run("reset", "-q", "HEAD~1") if git("rev-parse", "-q", "--verify", "HEAD~1")[0] == 0 \
                    else run("update-ref", "-d", "HEAD"):
                ok("Uncommitted. Your changes are still in the files: fix them and commit again (c).")
            return
        if k != "n":
            return
    else:
        why = ("It's already pushed, so it can't just be removed." if full not in unpushed
               else "It isn't the latest commit, so it can't just be removed.")
        if not confirm(f'Add a new commit that cancels "{subject}"?', why):
            return
    if r.conflicts:
        return note("Fix the conflicts first (f).", "w")
    parked = set_aside("eg-auto: while reversing a commit")
    if parked.failed:
        return note("Didn't reverse: eg couldn't put your uncommitted changes somewhere safe first.", "e")
    if run("revert", "--no-edit", short):
        ok("Reversed with a new commit. Push it (p) to share the fix.")
        if parked:
            bring_back("eg-auto: while reversing a commit", "Your uncommitted changes are back.")
    elif parked:
        out("  Your uncommitted changes are put aside until you finish (c) or cancel (x); "
            "they come back automatically.", "d", keep=True)


def act_branch(r):
    branches = git("branch", "--format=%(refname:short)")[1].split()
    out()
    out("? Branches", "h")
    for b in branches:
        out(("  * " if b == r.branch else "    ") + b, "ok" if b == r.branch else None)
    opts = [("n", "new"), ("w", "switch")]
    if r.base and r.branch and r.branch != r.base:
        opts.append(("u", f"update with {r.base}"))
        opts.append(("f", f"finish (bring into {r.base})"))
    if r.branch and r.oid and not r.op:
        opts.append(("m", "move commits to another branch"))
    if len(branches) > 1:
        opts.append(("x", "delete"))
    k = choose(opts + [("esc", "cancel")])
    if k == "m":
        return move_commits(r, [b for b in branches if b != r.branch])
    if k == "f":
        return finish_branch(r)
    if k == "u":
        return update_branch(r)
    if k == "x":
        return delete_branch(r, [b for b in branches if b != r.branch])
    if k == "n":
        name = ask("New branch name:", "No spaces. Leave empty to cancel.")
        if not name:
            return
        if git("check-ref-format", "--branch", name)[0] != 0:
            return note("That isn't a valid branch name.", "e")
        if run("switch", "-c", name):
            ok(f"Switched to new branch {name}")
    elif k == "w":
        others = [b for b in branches if b != r.branch]
        if not others:
            return note("No other branches. Press b then n to create one.")
        sel = pick(others, "Switch to which branch?", str, allow_all=False, single=lambda b: f"Switch to {b}?")
        if sel:
            switch_branch(r, sel[0])


# ───────────────────────── commits made on the wrong branch ─────────────────────────

def pending_move():
    """A move waiting for conflict fixes: (from branch, its tip then, where it goes back to, to branch)."""
    parts = git("config", "--local", "eg.pendingMove")[1].split()
    return parts if len(parts) == 4 else None


def finish_move():
    """After the copied commits are in, take them off the branch they came from."""
    move = pending_move()
    if not move:
        return
    source, tip, back, target = move
    git("config", "--local", "--unset", "eg.pendingMove")
    here = git("branch", "--show-current")[1].strip()
    if here != target or git("rev-parse", "-q", "--verify", f"refs/heads/{source}")[1].strip() != tip:
        return note(f"{source} changed in the meantime, so it was left as it is.", "w")
    if run("branch", "-f", source, back):
        ok(f"The commits are now on {target}, and {source} is back where it was before them.")
    bring_back(AUTO + target, f"Your unfinished changes on {target} are back.")


def move_commits(r, others):
    """Move the newest commits (only ones not on GitHub yet) from this branch to a new or existing one."""
    if r.op or r.conflicts:
        return note("Finish (c) or cancel (x) what you're doing first.", "w")
    local = git("log", "--first-parent", "-n20", "--format=%H%x1f%h%x1f%s%x1f%P", "HEAD", "--not", "--remotes")[1]
    commits = [ln.split("\x1f") for ln in local.splitlines() if ln]
    if not commits:
        return note("All commits on this branch are already on GitHub, so they can't be moved without "
                    "changing GitHub's copy. To take one back: z, then c.", "w")
    commits = commits[:next((i for i, c in enumerate(commits) if len(c[3].split()) > 1), len(commits))]
    if not commits:
        return note("The newest commit combines two branches (a merge), so it can't be moved.", "w")
    if len(commits) == 1:
        sel = [commits[0]] if confirm(f'Move "{commits[0][2]}" to another branch?') else None
    else:
        sel = pick(commits, "Which commits belong on another branch? Pick the oldest: it and every newer one move.",
                   lambda c: f"{c[1]}  {c[2]}", allow_all=False)
    if not sel:
        return
    n = commits.index(sel[0]) + 1
    moving = commits[:n]
    source, tip = r.branch, commits[0][0]
    back = git("rev-parse", f"{tip}~{n}")[1].strip()
    if not back:
        return note("Those are the first commits of the project: there's nothing for the branch to go back to.", "w")
    back_subject = git("log", "-1", "--format=%s", back)[1].strip()
    out()
    out("? Move them where?", "h")
    opts = [("n", "a new branch")] + ([("e", "a branch that exists")] if others else [])
    k = choose(opts + [("esc", "cancel")])
    if k == "esc":
        return
    if k == "n":
        target = ask("New branch name:", "No spaces. Leave empty to cancel.")
        if not target:
            return
        if git("check-ref-format", "--branch", target)[0] != 0:
            return note("That isn't a valid branch name.", "e")
        if target in others or target == source:
            return note(f"{target} already exists.", "e")
    else:
        sel_b = pick(others, "Move them to which branch?", str, allow_all=False, single=lambda b: f"Move them to {b}?")
        if not sel_b:
            return
        target = sel_b[0]
    out()
    out(f"  These {plural(n, 'commit')} move to {target}:", "h")
    for c in moving:
        out(f"    {c[1]}  {c[2]}")
    out(f'  {source} goes back to "{back_subject}" ({back[:7]}). You continue on {target}.', "d")
    if k == "n":
        out("  Your uncommitted changes come along.", "d")
    else:
        out(f"  They're copied on top of {target}'s newest commit. Uncommitted changes stay with {source} "
            "and come back when you switch to it.", "d")
    if not confirm("Move them?"):
        return
    ACTION_LABEL["label"] = f"move {plural(n, 'commit')} from {source} to {target}"
    if k == "n":
        if run("switch", "-c", target) and run("branch", "-f", source, back):
            ok(f"Moved {plural(n, 'commit')} to the new branch {target}. {source} is back where it was.")
        return
    parked = set_aside(AUTO + source)
    if parked.failed:
        return note("Didn't move anything: eg couldn't put your unfinished changes somewhere safe first.", "e")
    if not run("switch", target):
        if parked:
            bring_back(AUTO + source, "Your changes are back where they were.")
        return
    git("config", "--local", "eg.pendingMove", f"{source} {tip} {back} {target}")
    show_cmd(["cherry-pick", f"{back}..{tip}"])
    code, o, e = git("cherry-pick", f"{back}..{tip}")
    if code == 0:
        return finish_move()
    if git("rev-parse", "-q", "--verify", "CHERRY_PICK_HEAD")[0] == 0:
        out(f"  Some of them clash with what's on {target}. Press f to fix the clashes, then c to finish: "
            f"{source} goes back once that's done (x cancels the move).", "w", keep=True)
        return
    git("config", "--local", "--unset", "eg.pendingMove")
    failed(e or o)


# ───────────────────────── combining work: rebase when safe, merge otherwise ─────────────────────────

SHARED = {"main", "master", "develop", "dev"}


def rebase_in_progress():
    gd = git("rev-parse", "--absolute-git-dir")[1].strip()
    return any(os.path.exists(os.path.join(gd, d)) for d in ("rebase-merge", "rebase-apply"))


def try_rebase(*args):
    """Rebase; if it clashes, undo it right away. Returns "ok", "clash" or "error"."""
    show_cmd(["rebase", *args])
    code, o, e = git("rebase", *args)
    if code == 0:
        return "ok"
    if rebase_in_progress():
        show_cmd(["rebase", "--abort"])
        git("rebase", "--abort")
        return "clash"
    failed(e or o)
    return "error"


def only_unpushed(rng):
    """True if every commit in the range exists only on this computer (safe to rebase)."""
    commits = git("rev-list", rng)[1].split()
    if not commits or git("rev-list", "--merges", rng)[1].strip():
        return False
    unpushed = set(git("rev-list", rng, "--not", "--remotes")[1].split())
    return all(c in unpushed for c in commits)


def merge(target, autostash=True):
    """Merge, treating clashes as a normal step (a calm message), not an error."""
    args = ["merge", "--no-edit"] + (["--autostash"] if autostash else []) + [target]
    show_cmd(args)
    code, o, e = git(*args)
    if code == 0:
        return True
    clashing = git("diff", "--name-only", "--diff-filter=U")[1].split()
    if clashing:
        out(f"  Some changes clash in {', '.join(clashing)}: both sides edited the same lines.", "w", keep=True)
        out("  Press f to choose what to keep, then c to finish (x cancels).", "w", keep=True)
        if git("rev-parse", "-q", "--verify", "MERGE_AUTOSTASH")[0] == 0:
            out("  Your uncommitted changes are put aside until then; they come back automatically.", "d", keep=True)
    else:
        failed(e or o)
    return False


def combine(target, rebase_ok):
    """Bring target's new commits into this branch: rebase (straight history) when allowed,
    merge otherwise. A clashing rebase is undone and merged instead, so conflicts come up only once."""
    if rebase_ok:
        res = try_rebase("--autostash", target)
        if res == "ok":
            return True
        if res == "error":
            return False
        out("  That clashed with your changes, so eg undid it and merges instead: you fix the clashes just once.", "w", keep=True)
    return merge(target)


def base_ref(r):
    """Where main's newest commits live: the original project for forks, else GitHub, else local."""
    for rem in (["upstream"] if "upstream" in r.urls else []) + (["origin"] if "origin" in r.urls else []):
        if git("rev-parse", "-q", "--verify", f"refs/remotes/{rem}/{r.base}")[0] == 0:
            return f"{rem}/{r.base}"
    return r.base


def update_branch(r):
    """Bring main's newest commits into the current branch."""
    if r.op or r.conflicts:
        return note("Finish (c) or cancel (x) what you're doing first.", "w")
    ref = base_ref(r)
    out()
    if "/" in ref and not run("fetch", "-q", ref.split("/", 1)[0], live=True):
        return offer_login()
    n = int(git("rev-list", "--count", f"HEAD..{ref}")[1].strip() or 0)
    if not n:
        return ok(f"{r.branch} already has everything from {ref}.")
    mine = f"{ref}..HEAD"
    rebase_ok, rewrites = True, False
    if git("rev-list", mine)[1].strip() and not only_unpushed(mine):
        out(f"  {r.branch} is already on GitHub.", "d")
        out("? How do you want to bring in the new commits?", "h")
        out("  r. Rebase: clean history. GitHub's copy then gets replaced (a force push),")
        out("     which is fine for your own branch or pull request, not one others work on.")
        out("  m. Merge: adds a merge commit. Nothing is rewritten.")
        k = choose([("r", "rebase"), ("m", "merge"), ("esc", "cancel")])
        if k == "esc":
            return
        rebase_ok = rewrites = k == "r"
    if not combine(ref, rebase_ok):
        return
    ok(f"{r.branch} now has the {plural(n, 'new commit')} from {ref}.")
    r.refresh()
    if rewrites and r.ahead and r.behind and confirm_force_push(r, "Update GitHub's copy of this branch now?"):
        if run("push", *force_args(r), live=True):
            ok("GitHub's copy of the branch is updated too.")
            EXTERNAL_EFFECTS.append(f"replaced {r.branch} on GitHub (force push)")
        else:
            offer_login()



def force_args(r):
    """Replace GitHub's copy only if it is still exactly the commit eg showed before asking:
    an explicit lease. If anything reached GitHub since (or a background fetch, an editor's say,
    changed what eg knows), the push is refused instead of removing commits nobody saw."""
    remote, _, branch = r.upstream.partition("/")
    seen = git("rev-parse", "-q", "--verify", "@{u}")[1].strip()
    return [f"--force-with-lease=refs/heads/{branch}:{seen}", remote, f"HEAD:refs/heads/{branch}"]


def confirm_force_push(r, question):
    """Say exactly which commits a force push takes off GitHub's copy, then ask."""
    gone = git("log", "--format=%h  %s  (%an)", "HEAD..@{u}")[1].splitlines()
    out()
    if gone:
        out(f"  These {plural(len(gone), 'commit')} on GitHub are not in your branch and will be removed from it:", "w")
        for ln in gone[:8]:
            out("    " + ln, "w")
        if len(gone) > 8:
            out(f"    ... and {len(gone) - 8} more", "w")
    out("  The push is refused if GitHub got other commits since eg last checked, so nobody's new work "
        "is overwritten by surprise. It does remove the commits listed above: that's what replacing means.", "d")
    return confirm(question, "Only do this on a branch that's yours alone.")


def link_branch(r):
    """A branch that was never linked to GitHub's: look there, and link it if GitHub has one of
    the same name. True when linked (r is refreshed); False with a message otherwise."""
    if not r.branch:
        return note("You're not on a branch. Switch to one (b).") or False
    if not r.remotes:
        return note("Not connected to GitHub yet. Press g to put it there.") or False
    remote = "origin" if "origin" in r.remotes else r.remotes[0]
    if not run("fetch", "-q", remote, live=True):
        return offer_login() or False
    if git("rev-parse", "-q", "--verify", f"refs/remotes/{remote}/{r.branch}")[0] != 0:
        return note(f"{remote} has no {r.branch} branch yet, so there's nothing to get: p publishes it.") or False
    if not run("branch", "-q", f"--set-upstream-to={remote}/{r.branch}"):
        return False
    ok(f"Linked {r.branch} to {remote}/{r.branch}, so pull and push know where to go.")
    r.refresh()
    return True


def unrelated_histories(r):
    """Your branch and GitHub's share no commit at all: typically a repository created on GitHub with a
    README or licence, and a folder with its own commits connected to it afterwards. Explain, and
    let the user keep both or replace GitHub's copy. True if it was sorted out."""
    theirs = git("log", "--format=%h  %s", "-n5", "@{u}")[1].splitlines()
    files = git("ls-tree", "-r", "--name-only", "@{u}")[1].splitlines()
    out()
    out(f"  Your {r.branch} and GitHub's {r.upstream} were started separately: they share no history.", "w")
    out(f"  GitHub's copy has {plural(r.behind, 'commit')} with {plural(len(files), 'file')}: "
        + ", ".join(files[:6]) + (f", +{len(files) - 6} more" if len(files) > 6 else ""), "d")
    for ln in theirs[:3]:
        out("    " + ln, "d")
    out("  (This usually happens when the repository was created on GitHub with a README or licence.)", "d")
    out("? What do you want to do?", "h")
    out("  m. Keep both: combine GitHub's files with yours (recommended)")
    out("  r. Replace GitHub's copy with yours: its commits above are removed from GitHub")
    k = choose([("m", "keep both"), ("r", "replace GitHub's"), ("esc", "cancel")])
    if k == "m":
        show_cmd(["merge", "--allow-unrelated-histories", "--no-edit", "@{u}"])
        code, o, e = git("merge", "--allow-unrelated-histories", "--no-edit", "--autostash", "@{u}")
        if code == 0:
            ok(f"Combined: {r.branch} now has GitHub's files and yours. p sends them to GitHub.")
            return True
        if git("diff", "--name-only", "--diff-filter=U")[1].strip():
            out("  Some files exist on both sides with different contents. Press f to choose what to keep, "
                "then c to finish (x cancels).", "w", keep=True)
        else:
            failed(e or o)
        return False
    if k == "r" and confirm_force_push(r, "Replace GitHub's copy with yours?"):
        if run("push", *force_args(r), live=True):
            EXTERNAL_EFFECTS.append(f"replaced {r.branch} on GitHub (force push)")
            ok("GitHub's copy now matches yours.")
            return True
        offer_login()
    return False


def act_pull(r):
    if r.op:
        return note(f"Finish (c) or cancel (x) the {r.op} first.", "w")
    out()
    if not r.upstream:
        if not link_branch(r):
            return
    elif not run("fetch", "-q", r.upstream.split("/", 1)[0], live=True):
        return offer_login()
    r.refresh()
    if not r.behind:
        return ok("Already up to date.")
    if r.ahead and git("merge-base", "HEAD", "@{u}")[0] != 0:
        unrelated_histories(r)
        return
    # --autostash tucks uncommitted changes away and puts them back after.
    if not r.ahead:
        if run("merge", "--ff-only", "--autostash", "@{u}"):
            ok(f"Got {plural(r.behind, 'new commit')}.")
        return
    safe = only_unpushed("@{u}..HEAD")
    if safe:
        out(f"  Putting your {plural(r.ahead, 'commit')} on top of the {plural(r.behind, 'new one')} "
            "(rebase), for a clean history.", "d")
    if combine("@{u}", safe):
        ok(f"Got {plural(r.behind, 'new commit')}. Your {plural(r.ahead, 'commit')} "
           f"{'are' if r.ahead > 1 else 'is'} ready to push (p).")


def act_push(r):
    if not r.branch or not r.oid:
        return note("Nothing to push yet." if r.branch else "You're not on a branch. Switch to one (b).")
    if not r.remotes:
        return note("Not connected to GitHub yet. Press g to put it there.")
    if r.behind:
        if not r.ahead or r.branch in SHARED or r.branch == r.base:
            return note(f"GitHub has {plural(r.behind, 'commit')} you don't have. Pull first (l).", "w")
        out()
        out(f"  Your branch and GitHub's copy have split (↑{r.ahead} ↓{r.behind}).", "w")
        out("? What happened?", "h")
        out("  l. Someone else pushed to this branch: get their commits first (choose this if unsure)")
        out("  f. I updated or rebased this branch myself: replace GitHub's copy (force push)")
        k = choose([("l", "get theirs"), ("f", "replace"), ("esc", "cancel")])
        if k == "l":
            return act_pull(r)
        if k == "f" and confirm_force_push(r, "Replace GitHub's copy?"):
            if run("push", *force_args(r), live=True):
                return ok("GitHub's copy now matches yours.")
            offer_login()
        return
    out()
    if not r.upstream:
        remote = "origin" if "origin" in r.remotes else r.remotes[0]
        if run("push", "-u", remote, r.branch, live=True):
            return ok(f"Published {r.branch} to {remote}")
        if LAST["kind"] == "rejected":  # GitHub already has this branch, with commits you don't have
            if confirm(f"Get GitHub's {r.branch} and combine it with yours now?",
                       f"GitHub already has a {r.branch} branch that this one was never linked to."):
                act_pull(r)
                r.refresh()
                if r.upstream and r.ahead and not r.behind and not r.op and confirm("Push now?"):
                    if run("push", live=True):
                        return ok(f"Pushed {plural(r.ahead, 'commit')}")
                    offer_login()
            return
    elif not r.ahead:
        return note("Nothing to push.")
    elif run("push", live=True):
        return ok(f"Pushed {plural(r.ahead, 'commit')}")
    offer_login()


def act_history(r):
    if not r.oid:
        return note("No commits yet.")
    view("log", "--date=format-local:%b %d %H:%M",
         "--format=%C(yellow)%h%C(reset)  %C(dim)%ad%C(reset)  %s  %C(dim)(%an)%C(reset)%C(auto)%d")


def act_changes(r):
    if not r.dirty():
        return note("No changes since the last commit.")
    if r.oid:
        view("diff", "--patch-with-stat", "HEAD")
    new = [f[0] for f in r.untracked]
    if new:
        out(f"  New files (not shown above): {', '.join(new[:8])}{' ...' if len(new) > 8 else ''}", "d")


def act_abort(r):
    if r.op and confirm(f"Cancel the {r.op}?", "Your files go back to how they were before it started. "
                                                "This can't be undone, but you can start it again (for example l)."):
        if run(r.op, "--abort"):
            ok(f"Cancelled the {r.op}")
            bring_back_after_finishing()
            if pending_move():
                git("config", "--local", "--unset", "eg.pendingMove")
                note("Nothing was moved: the commits are still on the branch they were made on.")
                here = git("branch", "--show-current")[1].strip()
                if here:
                    bring_back(AUTO + here, f"Your unfinished changes on {here} are back.")


# ───────────────────────── never commit a file ─────────────────────────

def never_commit(r, files):
    # With one file, pressing i ("never commit this file") already said which: no second question.
    sel = files if len(files) == 1 else pick(files, "Which file should git never commit?", label)
    if not sel:
        return
    path = sel[0][0]
    tracked = sel[0][1] not in ("?", "A")
    if tracked:  # already in history: stop tracking it, but keep it on disk
        if not run("rm", "-r", "--cached", "-q", "--", path.rstrip("/")):
            return
    ignore([path])
    ok(f"git will ignore {path} from now on. It stays on your disk.")
    out("  .gitignore changed: commit it (c) so the rule is saved." +
        (" If the file had passwords and was ever pushed, change them: old commits still have it."
         if is_junk(path) and tracked else ""), "d", keep=True)


# ───────────────────────── fix conflicts ─────────────────────────

ORIG_ENV = dict(os.environ)


def editor():
    """The user's editor; nano for people who never chose one (vi is hard to quit)."""
    chosen = (ORIG_ENV.get("GIT_EDITOR") or git("config", "core.editor")[1].strip()
              or ORIG_ENV.get("VISUAL") or ORIG_ENV.get("EDITOR"))
    return chosen or ("nano" if shutil.which("nano") else "vi")


def edit_file(path):
    """Open path in the user's editor (a shell command, as git runs it) and wait."""
    subprocess.run(f"{editor()} {shlex.quote(path)}", shell=True, env=ORIG_ENV)


def conflict_blocks(path):
    """[(line, A lines, B lines)] for each <<<<<<< ======= >>>>>>> block."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return []
    blocks, i = [], 0
    while i < len(lines):
        if lines[i].startswith("<<<<<<<"):
            start, a, b, part = i + 1, [], [], "a"
            i += 1
            while i < len(lines) and not lines[i].startswith(">>>>>>>"):
                ln = lines[i]
                if ln.startswith("|||||||"):
                    part = "base"
                elif ln.startswith("=======") and part != "b":
                    part = "b"
                elif part in ("a", "b"):
                    (a if part == "a" else b).append(ln)
                i += 1
            blocks.append((start, a, b))
        i += 1
    return blocks


def read_conflict_file(path):
    """The file as a list of pieces: plain lines (str), and conflicts
    {"a": [...], "b": [...], "raw": [...], "line": n}. Lines keep their own endings, and bytes
    that aren't UTF-8 survive unchanged, so writing the pieces back changes only what was chosen."""
    with open(path, encoding="utf-8", errors="surrogateescape", newline="") as fh:
        lines = fh.read().splitlines(keepends=True)
    pieces, i = [], 0
    while i < len(lines):
        if not lines[i].startswith("<<<<<<<"):
            pieces.append(lines[i])
            i += 1
            continue
        block = {"a": [], "b": [], "raw": [lines[i]], "line": i + 1}
        part, i = "a", i + 1
        while i < len(lines) and not lines[i].startswith(">>>>>>>"):
            ln = lines[i]
            block["raw"].append(ln)
            if ln.startswith("|||||||"):
                part = "base"
            elif ln.startswith("=======") and part != "b":
                part = "b"
            elif part in ("a", "b"):
                block[part].append(ln)
            i += 1
        if i < len(lines):
            block["raw"].append(lines[i])  # the >>>>>>> line
            i += 1
        pieces.append(block)
    return pieces


def show_side(tag, lines, style, who, limit=12):
    out(f"    {tag}, {who}:", style)
    for ln in (lines[:limit] or ["(nothing: these lines were removed)"]):
        out("      " + ln.rstrip("\r\n"), style)
    if len(lines) > limit:
        out(f"      ... {len(lines) - limit} more lines", "d")


def fix_block_by_block(path, a_is, b_is):
    """Go through the conflicts in a file one at a time. Returns how many are left unresolved
    (0: the file is fully fixed), or None if cancelled before anything was written."""
    pieces = read_conflict_file(path)
    blocks = [p for p in pieces if isinstance(p, dict)]
    for n, block in enumerate(blocks, 1):
        out()
        out(f"  Conflict {n} of {len(blocks)} in {path} (line {block['line']})", "h")
        at = pieces.index(block)
        context = [p for p in pieces[max(0, at - 2):at] if isinstance(p, str)]
        for ln in context:
            out("      " + ln.rstrip("\r\n"), "d")
        show_side("A", block["a"], "ok", a_is)
        show_side("B", block["b"], "cmd", b_is)
        out("? Keep which lines here?", "h")
        k = choose([("a", "A"), ("b", "B"), ("1", "both, A first"), ("2", "both, B first"),
                    ("s", "skip (decide later)"), ("esc", "stop")])
        if k == "esc":
            if n == 1:
                return None
            break
        block["choice"] = k
    text = []
    left = 0
    for p in pieces:
        if isinstance(p, str):
            text.append(p)
            continue
        choice = p.get("choice")
        if choice in (None, "s"):
            text += p["raw"]
            left += 1
            continue
        a, b = p["a"], p["b"]
        lines = {"a": a, "b": b, "1": a + b, "2": b + a}[choice]
        if lines and not lines[-1].endswith(("\n", "\r")):  # a side ending the file without a newline
            following = pieces.index(p) < len(pieces) - 1
            if following:
                lines = lines[:-1] + [lines[-1] + "\n"]
        text += lines
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write("".join(text))
    return left


def act_fix(r):
    if not r.conflicts:
        return note("No conflicts right now.")
    # What "ours" (A) and "theirs" (B) mean depends on what was happening.
    a_is, b_is = {"merge": ("your version", "the version coming in"),
                  "rebase": ("the latest version you're updating to", "your change"),
                  "cherry-pick": ("your version", "the copied change"),
                  "revert": ("your version", "the reversal")}.get(r.op, ("your version", "the version brought back"))
    counts = {f[0]: len(conflict_blocks(f[0])) for f in r.conflicts}
    sel = pick(r.conflicts, "Which file do you want to fix?",
               lambda f: f"{f[0]}  ({plural(counts[f[0]], 'conflict')})" if counts[f[0]] else f"{f[0]}  (whole file)",
               allow_all=False)
    if not sel:
        return
    path = sel[0][0]
    stages = conflict_stages(path)  # 1 = the common original, 2 = A (ours), 3 = B (theirs)
    has_a, has_b = 2 in stages, 3 in stages
    blocks = conflict_blocks(path)
    out()
    if blocks:
        out(f"  Both sides changed the same lines in {path} ({plural(len(blocks), 'place')}):", "d")
        for n, (line, a, b) in enumerate(blocks[:3], 1):
            out(f"  Conflict {n} (line {line})", "h")
            show_side("A", a, "ok", a_is, limit=6)
            show_side("B", b, "cmd", b_is, limit=6)
        if len(blocks) > 3:
            out(f"  ...and {len(blocks) - 3} more in this file.", "d")
    elif not has_a or not has_b:
        out(f"  {'A (' + a_is + ')' if not has_a else 'B (' + b_is + ')'} deleted this file; the other side changed it.",
            "d")
    else:
        out("  One side renamed this file, or it isn't text, so pick a whole version.", "d")
    out("? How do you want to fix it?", "h")
    opts = []
    if blocks:
        out("  p. Conflict by conflict: for each place, keep A, B, or both (recommended)")
        opts.append(("p", "one by one"))
    whole = " (replaces the whole file: changes from the other side that didn't clash are dropped too)" \
        if blocks else ""
    out(f"  a. Keep A for the whole file ({a_is}){whole}" if has_a else f"  a. Delete the file, like A ({a_is})")
    out(f"  b. Keep B for the whole file ({b_is}){whole}" if has_b else f"  b. Delete the file, like B ({b_is})")
    opts += [("a", "all A" if has_a else "delete it"), ("b", "all B" if has_b else "delete it")]
    if blocks:
        out(f"  e. Edit it myself in {editor()}: keep the lines you want and delete the <<<<<<< ======= >>>>>>> lines")
        opts.append(("e", "edit"))
    k = choose(opts + [("esc", "cancel")])
    done = False
    if k == "p":
        left = fix_block_by_block(path, a_is, b_is)
        if left is None:
            return
        if left:
            return note(f"{plural(left, 'conflict')} still in {path} (the rest are saved). "
                        "Press f to keep going.", "w")
        done = run("add", "--", path)
        if done:
            ok(f"{path} is fixed.")
    elif k in ("a", "b"):
        if blocks and not confirm(f"Replace all of {path} with {k.upper()}?",
                                  f"Every change {b_is if k == 'a' else a_is} made to this file is dropped, "
                                  "not just the clashing lines."):
            return
        if (has_a if k == "a" else has_b):
            done = run("checkout", "--ours" if k == "a" else "--theirs", "--", path) and run("add", "--", path)
            if done:
                ok(f"{path} is fixed (kept {k.upper()} for the whole file).")
        else:
            done = run("rm", "-q", "-f", "--", path)
            if done:
                ok(f"{path} is fixed (deleted).")
    elif k == "e":
        external()
        edit_file(path)
        left = len(conflict_blocks(path))
        if left:
            return note(f"{plural(left, 'conflict')} still in {path}. Press f to keep going.", "w")
        done = run("add", "--", path)
        if done:
            ok(f"{path} is fixed.")
    else:
        return
    if not done:
        return
    try:
        save_conflict_fix(path, r.op, stages)
    except GitStateError as e:
        note(f"The file is fixed, but its undo record couldn't be saved ({e}).", "w")
    r.refresh()
    if not r.conflicts:
        ok("All conflicts are fixed. " + (f"Press c to finish the {r.op}." if r.op else "Press c to commit."))


# ───────────────────────── branches: finish and delete ─────────────────────────

def remote_branch_exists(name):
    return git("rev-parse", "-q", "--verify", f"refs/remotes/origin/{name}")[0] == 0


def backup_branch(name):
    """Remember where a branch pointed, so it can be brought back after it's deleted."""
    sha = git("rev-parse", "-q", "--verify", f"refs/heads/{name}")[1].strip()
    if sha:
        run("update-ref", f"refs/eg-backup/branches/{name}", sha)


def delete_branch(r, others):
    sel = others if len(others) == 1 else pick(others, "Delete which branch?", str, allow_all=False)
    if not sel or not confirm(f"Delete {sel[0]}?"):
        return
    name = sel[0]
    backup_branch(name)
    show_cmd(["branch", "-d", name])
    code, _, e = git("branch", "-d", name)
    if code != 0:
        if "not fully merged" not in e:
            return failed(e)
        if not confirm("Delete it anyway?", f"{name} has commits that aren't in any other branch. "
                                            "A backup is kept, so z can bring it back."):
            return
        if not run("branch", "-D", name):
            return
    ok(f"Deleted {name}. (z undoes it.)")
    if remote_branch_exists(name) and confirm(f"Also delete {name} on GitHub?", "Undo can bring the branch "
                                                                             "back on this computer, but not on GitHub."):
        if run("push", "origin", "--delete", name, live=True):
            ok("Deleted on GitHub too.")
            EXTERNAL_EFFECTS.append(f"deleted the branch {name} on GitHub")


def finish_branch(r):
    """Bring a finished branch into main, then tidy up."""
    feature, base = r.branch, r.base
    if r.conflicts:
        return note("Fix the conflicts first (f).", "w")
    label = f"eg-auto: while finishing {feature}"
    parked = set_aside(label)
    if parked.failed:
        return note("Didn't finish: eg couldn't put your uncommitted changes somewhere safe first.", "e")
    waiting_for_fixes = False
    try:  # whatever happens below, parked work comes back (see finally)
        n = int(git("rev-list", "--count", f"{base}..{feature}")[1].strip() or 0)
        if not n:
            note(f"{feature} has nothing that isn't already in {base}.")
        elif not confirm(f"Bring the {plural(n, 'commit')} from {feature} into {base}?"):
            return
        else:
            if not run("switch", base):
                return
            if git("rev-parse", "-q", "--verify", f"{base}@{{u}}")[0] == 0:  # get the newest main first
                if not run("pull", "--ff-only", live=True) and not run("pull", "--no-rebase", live=True):
                    return offer_login()
            merged = False
            if only_unpushed(f"{base}..{feature}"):  # replay the branch on top of main: no merge commit
                res = try_rebase(base, feature)
                if res == "ok":
                    merged = run("switch", base) and run("merge", "--ff-only", feature)
                elif res == "clash":
                    out("  That clashed, so eg merges instead: you fix the clashes just once.", "w", keep=True)
                if res != "ok" and git("branch", "--show-current")[1].strip() != base and not run("switch", base):
                    return
            if not merged and not merge(feature, autostash=False):
                # A merge now waits for conflict fixes: parked work comes back when it's finished
                # (c) or cancelled (x), not now, where it could get mixed into the conflict.
                waiting_for_fixes = rebase_in_progress() or git("rev-parse", "-q", "--verify", "MERGE_HEAD")[0] == 0
                if waiting_for_fixes and parked:
                    out("  Your uncommitted changes are put aside until then; they come back automatically.", "d",
                        keep=True)
                return
            ok(f"{feature} is now part of {base}.")
        if confirm(f"Delete the branch {feature}? (Its commits are safe in {base}.)"):
            if git("branch", "--show-current")[1].strip() == feature and not run("switch", base):
                return
            backup_branch(feature)
            if run("branch", "-d", feature):
                ok(f"Deleted {feature}.")
                if remote_branch_exists(feature) and confirm(
                        f"Also delete {feature} on GitHub?", "Undo can bring the branch back on this computer, "
                                                             "but not on GitHub."):
                    if run("push", "origin", "--delete", feature, live=True):
                        EXTERNAL_EFFECTS.append(f"deleted the branch {feature} on GitHub")
    finally:
        if parked and not waiting_for_fixes:
            bring_back(label, "Your uncommitted changes are back.")
    r.refresh()
    if r.remotes and r.branch == base and (r.ahead or not r.upstream) and confirm(f"Push {base} to GitHub now?"):
        ahead = r.ahead
        act_push(r)
        r.refresh()
        if ahead and not r.ahead:
            EXTERNAL_EFFECTS.append(f"pushed {plural(ahead, 'commit')} of {base} to GitHub")


# ───────────────────────── GitHub: put it there, connect, log in ─────────────────────────

def gh_ready():
    """The GitHub CLI creates repos for us. Make sure it's installed and logged in."""
    if not shutil.which("gh"):
        out("  This needs the GitHub CLI. Install it from https://cli.github.com (macOS: brew install gh).", "w")
        out("  Or create the repo on github.com (the + button, New repository), then use g, then u.", "d")
        return False
    if subprocess.run(["gh", "auth", "status"], capture_output=True).returncode == 0:
        return True
    if not confirm("Log in to GitHub now?", "The GitHub CLI isn't logged in."):
        return False
    show_cmd(["auth", "login"], "gh")
    external()
    return subprocess.run(["gh", "auth", "login"]).returncode == 0


def put_on_github(r):
    if not gh_ready():
        return
    default = re.sub(r"[^A-Za-z0-9._-]+", "-", os.path.basename(os.getcwd())).strip("-.") or "my-project"
    name = ask("Name for the GitHub repository:", f"Leave empty for {default}.")
    if name is None:
        return
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.") or default
    out("? Who can see it?", "h")
    vis = choose([("p", "only me (private)"), ("u", "everyone (public)"), ("esc", "cancel")])
    if vis == "esc":
        return
    args = ["repo", "create", name, "--private" if vis == "p" else "--public", "--source=.", "--remote=origin"]
    if r.oid:
        args.append("--push")
    show_cmd(args, "gh")
    external()
    if subprocess.run(["gh", *args]).returncode == 0:
        ok(f"{name} is on GitHub" + (" with your commits." if r.oid else ". Commit (c), then push (p)."))
    else:
        out("  ✗ That didn't work (see above).", "e")


def connect_repo(r):
    url = ask("Address of the GitHub repository:", "Copy it from the green Code button on GitHub, "
                                                  "or type owner/repo. Leave empty to cancel.")
    if not url:
        return
    if "://" not in url and not url.startswith("git@") and url.count("/") == 1:
        url = f"https://github.com/{url.strip('/')}.git"
    if not run("remote", "add", "origin", url):
        return
    ok("Connected to " + url)
    if r.oid and r.branch and confirm("Push your commits to it now?"):
        if run("push", "-u", "origin", r.branch, live=True):
            ok("Pushed.")
        else:
            offer_login()


def credential_helper():
    """Make sure git has somewhere to keep logins: the Keychain on a Mac, else a private file."""
    helper = git("config", "--get-all", "credential.helper")[1].strip()
    if helper:
        return helper
    exec_path = git("--exec-path")[1].strip()
    helper = "osxkeychain" if os.path.exists(os.path.join(exec_path, "git-credential-osxkeychain")) else "store"
    run("config", "--global", "credential.helper", helper)
    return helper


def credential_save(host, owner):
    """Save a token with git's own credential storage. Logging in again (e.g. after the token
    expired) replaces the old one. ~/.netrc is never rewritten."""
    out()
    out("  1. Open https://github.com/settings/tokens and create a fine-grained token.", "d")
    out("  2. Choose your repositories, give Contents: Read and write, and set an expiry date.", "d")
    out("  3. Copy the token and paste it below.", "d")
    user = ask("Your GitHub username:", f"Leave empty for {owner}." if owner else None)
    if user is None or not (user or owner):
        return False
    try:
        token = getpass.getpass("  Token (hidden while you paste): ").strip()
        Screen.rows += 1
    except (KeyboardInterrupt, EOFError):
        return False
    if not token:
        return False
    helper = credential_helper()
    where = {"osxkeychain": "your Mac's Keychain",
             "store": "~/.git-credentials (only you can read it; plain text, so use a token that expires)"}.get(
        helper.split()[-1] if helper else "", f"git's '{helper}' login store")
    query = f"protocol=https\nhost={host}\n"
    subprocess.run(["git", "credential", "reject"], input=query + "\n", text=True, capture_output=True, env=ENV)
    p = subprocess.run(["git", "credential", "approve"], input=f"{query}username={user or owner}\npassword={token}\n\n",
                       text=True, capture_output=True, env=ENV)
    if p.returncode != 0:
        return note("git couldn't save the login.", "e") or False
    out(f"  + saved your login in {where}", "cmd", keep=True)
    try:
        words = open(os.path.expanduser("~/.netrc")).read().split()
        if any(w == "machine" and nxt == host for w, nxt in zip(words, words[1:])):
            out(f"  ~/.netrc also has a login for {host}, and git tries that one first. "
                "If it's an old token, delete those lines from ~/.netrc.", "w", keep=True)
    except OSError:
        pass
    return True


def log_in(r):
    url = r.urls.get("origin", "")
    https = re.match(r"^https?://(?:[^@/]+@)?([^/]+)/([^/]+)/", url)
    ssh = re.match(r"^(?:ssh://)?git@([^:/]+)[:/](.+?)(?:\.git)?/?$", url)
    host, owner = (https.group(1), https.group(2)) if https else ("github.com", "")
    if ssh:  # tokens only work over https
        if not confirm("Switch to the simpler login?", "This repo uses an SSH key to log in."):
            return
        host, owner = ssh.group(1), ssh.group(2).split("/")[0]
        if not run("remote", "set-url", "origin", f"https://{host}/{ssh.group(2)}.git"):
            return
    out()
    out("? How do you want to log in?", "h")
    opts = []
    if shutil.which("gh") and host == "github.com":
        out("  g. With the GitHub CLI (easiest: log in through your browser)")
        opts.append(("g", "GitHub CLI"))
    out("  t. With a personal access token, saved by git (works anywhere, e.g. on HPC clusters)")
    k = choose(opts + [("t", "token"), ("esc", "cancel")])
    if k == "g":
        if not gh_ready():
            return
        show_cmd(["auth", "setup-git"], "gh")
        external()
        if subprocess.run(["gh", "auth", "setup-git"]).returncode != 0:
            return
    elif k != "t" or not credential_save(host, owner):
        return
    if "origin" in r.urls and r.oid:  # a dry-run push needs a real login; nothing is uploaded
        p = subprocess.run(["git", "push", "--dry-run", "origin", "HEAD"], capture_output=True, text=True,
                           env={**ENV, "GIT_TERMINAL_PROMPT": "0"})
        if p.returncode == 0 or "rejected" in p.stderr:
            return ok("Logged in: GitHub accepted it.")
        out("    " + p.stderr.strip().splitlines()[-1] if p.stderr.strip() else "", "e")
        return explain(p.stderr)
    ok("Login saved.")


def offer_login():
    if LAST["kind"] not in ("auth", "ssh"):
        return
    r = Repo()
    r.refresh()
    slug = github_slug(r.urls.get("origin", ""))
    if slug and "upstream" not in r.urls and gh_usable() and cannot_push(slug):
        if confirm(f"Make your own copy (fork) of {slug} and push there instead?",
                   f"You can't push to {slug}: it's someone else's project."):
            if fork_here(r):
                out("  Now push again (p): it goes to your copy.", "d", keep=True)
        return
    if confirm("Set up your GitHub login now?"):
        log_in(r)


def act_github(r):
    out()
    out("? GitHub", "h")
    for name, url in r.urls.items():
        out(f"  {name}: {url}", "d")
    opts = []
    if "origin" not in r.urls:
        out("  n. Put this project on GitHub (create a new repository)")
        out("  u. Connect to a repository that already exists on GitHub")
        opts += [("n", "new repo"), ("u", "connect")]
    if github_slug(r.urls.get("origin", "")) and "upstream" not in r.urls:
        out("  f. Fork: make your own copy of this project on GitHub, to contribute to it")
        opts.append(("f", "fork"))
    out('  l. Log in (fixes "authentication failed" when pushing or pulling)')
    out("  w. Your name and email on commits")
    if "upstream" in r.urls:
        out("  y. Get updates from the original project (this is a fork)")
        opts.append(("y", "get updates"))
    k = choose(opts + [("l", "log in"), ("w", "name and email"), ("esc", "cancel")])
    if k == "n":
        put_on_github(r)
    elif k == "u":
        connect_repo(r)
    elif k == "l":
        log_in(r)
    elif k == "w":
        change_identity(r)
    elif k == "y":
        sync_upstream(r)
    elif k == "f":
        fork_here(r)


# ───────────────────────── first-run checks ─────────────────────────

def has_login(url):
    """Is there a way to log in to this remote? Only local checks, no network."""
    https = re.match(r"^https?://(?:([^@/]+)@)?([^/]+)/", url)
    if https:
        if https.group(1):
            return True  # login written into the URL itself
        host = https.group(2)
        try:
            words = open(os.path.expanduser("~/.netrc")).read().split()
            if any(w == "machine" and nxt == host for w, nxt in zip(words, words[1:])):
                return True
        except OSError:
            pass
        try:  # git's own saved logins (e.g. the macOS keychain); never prompts
            p = subprocess.run(["git", "credential", "fill"], input=f"protocol=https\nhost={host}\n\n",
                               capture_output=True, text=True, timeout=10,
                               env={**ENV, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "SSH_ASKPASS": ""})
            return p.returncode == 0 and "password=" in p.stdout
        except subprocess.TimeoutExpired:
            return True
    if re.match(r"^(?:ssh://)?git@", url):
        return any(os.path.exists(os.path.expanduser(f"~/.ssh/{k}")) for k in ("id_ed25519", "id_rsa", "id_ecdsa"))
    return True  # a folder or other server: nothing to check


def setting(key):
    return git("config", "--local", f"eg.{key}")[1].strip()


def first_run_checks(r):
    """Get the repo ready to share: connected, branch linked, fork linked, login set up."""
    if not r.urls and not setting("noRemote"):
        out()
        out("  This project isn't connected to GitHub yet, so it only exists on this computer.", "w")
        out("? Connect it now?", "h")
        out("  n. Put it on GitHub as a new repository")
        out("  u. Connect to a repository that already exists on GitHub")
        out("  s. Not now")
        out("  x. Never ask for this project (keep it on this computer only)")
        k = choose([("n", "new"), ("u", "connect"), ("s", "not now"), ("x", "never")], hidden=("esc",))
        if k == "n":
            put_on_github(r)
        elif k == "u":
            connect_repo(r)
        elif k == "x":
            git("config", "--local", "eg.noRemote", "true")
            out("  OK. Press g any time if you change your mind.", "d", keep=True)
        r.refresh()
    origin = r.urls.get("origin", "")
    if not origin:
        return

    # Link the branch to its GitHub counterpart so pull and push know where to go.
    if r.branch and r.oid and not r.upstream and \
            git("rev-parse", "-q", "--verify", f"refs/remotes/origin/{r.branch}")[0] == 0:
        if run("branch", "-q", f"--set-upstream-to=origin/{r.branch}"):
            ok(f"Linked {r.branch} to origin/{r.branch}, so pull and push know where to go.")

    # A fork: remember the original repo as "upstream" (checked once per repo).
    slug = re.search(r"github\.com[/:]([^/]+/[^/]+?)(?:\.git)?/?$", origin)
    if slug and "upstream" not in r.urls and not setting("forkChecked") and shutil.which("gh") and \
            subprocess.run(["gh", "auth", "token"], capture_output=True).returncode == 0:
        git("config", "--local", "eg.forkChecked", "true")
        p = subprocess.run(["gh", "repo", "view", slug.group(1), "--json", "parent",
                            "--jq", '.parent | select(.) | .owner.login + "/" + .name'],
                           capture_output=True, text=True)
        parent = p.stdout.strip()
        if p.returncode == 0 and parent:
            out(f"  This repo is a fork of {parent}.", "d", keep=True)
            if run("remote", "add", "upstream", f"https://github.com/{parent}.git"):
                ok("Added the original as upstream, so you can get its updates later (g, then y).")

    # Someone else's project: offer a fork, so pushing and pull requests work (asked once).
    if slug and "upstream" not in git("remote")[1].split() and not setting("forkOffered") and gh_usable():
        git("config", "--local", "eg.forkOffered", "true")
        if cannot_push(slug.group(1)):
            out()
            out(f"  You can't push to {slug.group(1)}: it's someone else's project.", "w")
            out("  To contribute, eg can make your own copy on GitHub (a fork). You push to your copy,", "d")
            out("  and your pull requests go to the original.", "d")
            out("? Fork it now?", "h")
            if choose([("y", "fork it"), ("n", "no, I only want to use it")], hidden=("esc",)) == "y":
                r.refresh()
                fork_here(r)
                r.refresh()
                origin = r.urls.get("origin", "")
            else:
                out("  OK. g, then f, forks it later.", "d", keep=True)

    # A login, so the first push doesn't fail.
    if not setting("loginSkipped") and not has_login(origin):
        out()
        out("  There's no GitHub login on this computer yet, so pushing would fail.", "w")
        out("? Set it up now?", "h")
        k = choose([("y", "yes"), ("n", "not now"), ("x", "don't ask again")], hidden=("esc",))
        if k == "y":
            log_in(r)
        elif k == "x":
            git("config", "--local", "eg.loginSkipped", "true")


def change_identity(r):
    name = git("config", "user.name")[1].strip()
    email = git("config", "user.email")[1].strip()
    where = git("config", "--show-origin", "user.email")[1].split("\t")[0].replace("file:", "")
    out()
    out(f"  Your commits are labeled: {name or '(no name)'} <{email or 'no email'}>", "h")
    if where:
        out(f"  (set in {where})", "d")
    if not confirm("Change it?"):
        return
    new_name = ask("Your name:", f"Leave empty to keep {name}." if name else None)
    new_email = ask("Your email:", f"Leave empty to keep {email}." if email else
                    "Use your GitHub email so commits link to your profile.")
    if new_name is None or new_email is None:
        return
    new_name, new_email = new_name or name, new_email or email
    if not new_name or "@" not in new_email:
        return note("A name and a valid email are both needed.", "e")
    scope = identity_scope("this repository")
    if not scope:
        return
    if not (run("config", f"--{scope}", "user.name", new_name) and run("config", f"--{scope}", "user.email", new_email)):
        return
    local = [k for k in ("user.name", "user.email") if git("config", "--local", k)[1].strip()]
    if scope == "global" and local:
        here = f"{git('config', '--local', 'user.name')[1].strip()} <{git('config', '--local', 'user.email')[1].strip()}>"
        if confirm("Remove this repository's own label too?",
                   f"This repository has its own label ({here}), which wins over the one for all repositories."):
            for key in local:
                run("config", "--local", "--unset", key)
        else:
            ok(f"Other repositories use {new_name} <{new_email}>; this one keeps {here}.")
            return
    where = "in this repository" if scope == "local" else "in all your repositories"
    ok(f"From now on, commits {where} are labeled {new_name} <{new_email}>.")
    # Offer to fix the last commit if it has the old label and isn't pushed yet.
    if r.oid:
        author = git("log", "-1", "--format=%an <%ae>")[1].strip()
        pushed = git("rev-list", "-1", "HEAD", "--not", "--remotes")[1].strip() == ""
        if not pushed and author != f"{new_name} <{new_email}>" and \
                confirm(f"Your last commit is labeled {author}. Fix it too?"):
            if run("commit", "--amend", "--reset-author", "--no-edit", "-q"):
                ok("Fixed the last commit's label.")



# ───────────────────────── reconnect a downloaded copy ─────────────────────────

def reconnect():
    """Turn a ZIP download into a real clone, keeping every file as it is."""
    out()
    out("  This links the folder to the original repo's history. Your files aren't changed.", "d")
    src = ask("Where did it come from?", "owner/repo (for example pencil-code/pencil-code) or a URL.")
    if not src:
        return False
    if "://" not in src and not src.startswith("git@") and src.count("/") == 1:
        src = f"https://github.com/{src}.git"
    if not (run("init", "-q") and run("remote", "add", "origin", src) and run("fetch", "origin", live=True)):
        return False
    git("remote", "set-head", "origin", "--auto")
    head = git("symbolic-ref", "--short", "refs/remotes/origin/HEAD")[1].strip()
    remote_heads = git("for-each-ref", "--format=%(refname:short)", "refs/remotes/origin")[1].split()
    branch = head.split("/", 1)[1] if head else next(
        (b for b in ("main", "master") if f"origin/{b}" in remote_heads), None)
    if not branch:
        return note("The repository has no branches.", "w") or False
    # A plain reset moves git's records to the latest commit without touching any file.
    if not (run("reset", "-q", f"origin/{branch}") and run("branch", "-M", branch)
            and run("branch", "-q", f"--set-upstream-to=origin/{branch}")):
        return False
    ok(f"Connected to {src} ({branch}).")
    lines = git("status", "--porcelain")[1].splitlines()
    changed = [ln for ln in lines if not ln.startswith("??")]
    if changed:
        out(("  1 project file differs" if len(changed) == 1 else f"  {len(changed)} project files differ")
            + " from the latest version (your copy may just be older).", "w")
        if confirm("Update them to the latest version?", "Only if you never edited them. Your own new files stay."):
            run("restore", ".")
    if os.path.exists(".gitmodules") and confirm("This project uses submodules. Download them now?"):
        run("submodule", "update", "--init", "--recursive", live=True)
    return True



# ───────────────────────── restore (backups for deleted things) ─────────────────────────

def deleted_files(r):
    """Files you can get back: deleted but not committed yet, or deleted in a past commit."""
    items, seen = [], set()
    for f in r.staged + r.changes:
        if f[1] == "D" and f[0] not in seen:
            seen.add(f[0])
            items.append((f[0], "HEAD", "deleted, not committed yet"))
    code, o, _ = git("log", "-n200", "--diff-filter=D", "--name-only", "--format=\x1f%h\x1f%ar\x1f%s")
    sha = when = subject = ""
    for ln in o.splitlines():
        if ln.startswith("\x1f"):
            _, sha, when, subject = ln.split("\x1f", 3)
        elif ln and ln not in seen and not os.path.exists(ln):
            seen.add(ln)
            items.append((ln, f"{sha}~1", f"deleted {when} in \"{subject}\""))
        if len(items) >= 30:
            break
    return items


def act_restore(r):
    files = deleted_files(r)
    branches = [ln.split(" ", 1) for ln in git("for-each-ref", "--format=%(refname) %(objectname:short)",
                                                "refs/eg-backup/branches")[1].splitlines()]
    branches = [(ref[len("refs/eg-backup/branches/"):], sha) for ref, sha in branches
                if ref[len("refs/eg-backup/branches/"):] not in r.branches]
    discarded = aside_list()
    out()
    out("? What do you want to bring back?", "h")
    opts = []
    for key, label_, items in (("1", "A deleted file", files), ("2", "A deleted branch", branches),
                               ("3", "Changes that were set aside or discarded", discarded)):
        if items:
            out(f"  {key}. {label_} ({len(items)} available)")
            opts.append((key, ""))
    if not opts:
        return note("Nothing to bring back. Files that were never committed can't be recovered, "
                    "so commit early and often.")
    k = choose(opts + [("esc", "cancel")])
    if k == "1":
        sel = pick(files, "Which file?", lambda f: f"{f[0]}  ({f[2]})", allow_all=False)
        if not sel:
            return
        path, source, _ = sel[0]
        if source == "HEAD":
            done = run("restore", "--source=HEAD", "--staged", "--worktree", "--", path)
        else:
            done = run("restore", f"--source={source}", "--worktree", "--", path)
        if done:
            ok(f"{path} is back." + ("" if source == "HEAD" else " Commit it (c) to keep it in the project."))
    elif k == "2":
        sel = pick(branches, "Which branch?", lambda b: f"{b[0]}  (last commit {b[1]})", allow_all=False)
        if sel and run("branch", sel[0][0], sel[0][1]):
            ok(f"{sel[0][0]} is back. Switch to it with b then w.")
    elif k == "3":
        sel = pick(discarded, "Which one?", lambda s_: kept_label(s_[2]), allow_all=False,
                   single=lambda s_: f"Bring back {kept_label(s_[2])}?")
        if sel and aside_apply(sel[0]):
            ok("Those changes are back in the files.")


# ───────────────────────── fork: get updates from the original project ─────────────────────────

def sync_upstream(r):
    base = r.base
    if not base:
        return note("No main branch found.")
    if r.op or r.conflicts:
        return note("Finish (c) or cancel (x) what you're doing first.", "w")
    out()
    if not run("fetch", "-q", "upstream", live=True):
        return
    ref = f"refs/remotes/upstream/{base}"
    if git("rev-parse", "-q", "--verify", ref)[0] != 0:
        return note(f"The original project has no {base} branch.")
    n = int(git("rev-list", "--count", f"{base}..{ref}")[1].strip() or 0)
    if not n:
        return ok(f"Your {base} already has everything from the original project.")
    if r.branch != base:
        if not confirm(f"Switch to {base} to get the {plural(n, 'new commit')}?"):
            return
        if not switch_branch(r, base):
            return
    if not merge(f"upstream/{base}"):
        return
    ok(f"Got {plural(n, 'new commit')} from the original project.")
    r.refresh()
    if "origin" in r.urls and (r.ahead or not r.upstream) and confirm("Update your copy on GitHub too (push)?"):
        act_push(r)


# ───────────────────────── init with a README, .gitignore and first commit ─────────────────────────

GITIGNORE = """# Secrets (never commit these)
.env
.env.*
!.env.example

# Python
__pycache__/
*.pyc
.venv/
venv/
.ipynb_checkpoints/

# Build output
*.o
*.mod
*.so
build/
dist/
node_modules/

# System and editor files
.DS_Store
Thumbs.db
.vscode/
.idea/

# Logs
*.log
"""


def init_repo():
    if not run("init", "-q", "-b", "main"):
        return False
    ok("Created an empty repository.")
    name = os.path.basename(os.getcwd())
    if not any(os.path.exists(f) for f in ("README.md", "README", "README.txt")):
        desc = ask("Describe the project in one line (for its README):", "Leave empty to skip the README.")
        if desc:
            with open("README.md", "w") as fh:
                fh.write(f"# {name}\n\n{desc}\n")
            out("  + created README.md", "cmd", keep=True)
    if not os.path.exists(".gitignore") and \
            confirm("Add a .gitignore, so secrets, caches and build files are never committed?"):
        with open(".gitignore", "w") as fh:
            fh.write(GITIGNORE)
        out("  + created .gitignore", "cmd", keep=True)
    if git("status", "--porcelain")[1].strip() and confirm("Commit everything now as the first version?") \
            and (has_identity() or ensure_identity() or has_identity()):
        if run("add", "-A") and run("commit", "-q", "-m", "First version"):
            ok("First commit done.")
    return True


# ───────────────────────── undo and redo (an operation log, like jj's) ─────────────────────────
#
# Before an action changes anything, eg saves a pending record of the whole state: HEAD and every
# branch, the staging area, what's set aside, and every file (tracked or new; ignored files and new
# files over 20 MB are left alone). When the action is done the record is completed; if eg was
# stopped halfway, the next start offers to go back to it.
# Discards keep their own copy (large files included) and are undone by putting it back.
# A merge, rebase or revert that stops for conflict fixes is one unit: while it waits, each fix can
# be undone on its own; undoing anything else goes back to before the whole thing started.
# Records are commits under refs/eg-undo/ (redo: refs/eg-redo/), so git keeps them safe.

UNDO_REFS, REDO_REFS, KEEP_OPS = "refs/eg-undo/", "refs/eg-redo/", 50
BIG_NEW_FILE = 20 * 1024 * 1024
CONFLICT_FIX = "conflict-fix"
EG_ENV = {**ENV, "GIT_AUTHOR_NAME": "eg", "GIT_AUTHOR_EMAIL": "eg@localhost",
          "GIT_COMMITTER_NAME": "eg", "GIT_COMMITTER_EMAIL": "eg@localhost"}


def _git_env(env, *args, data=None):
    return subprocess.run(["git", *args], env=env, capture_output=True, input=data)


MAX_NEW_FILES = 5000


def _add_everything(env):
    """Like `git add -A`, but new files that are huge (data, outputs) or very many are left out,
    so ordinary undo never touches them. Returns the new files left out (undo doesn't cover them)."""
    p = _git_env(env, "add", "-u")
    if p.returncode:
        raise GitStateError(("add", "-u"), p.stderr.decode(errors="replace"))
    new = [p for p in _git_env(env, "ls-files", "-o", "--exclude-standard", "-z").stdout.split(b"\0")
           if p and os.path.isfile(p)]
    small = [p for p in new if os.path.getsize(p) <= BIG_NEW_FILE]
    skipped = [p for p in new if os.path.getsize(p) > BIG_NEW_FILE] + small[MAX_NEW_FILES:]
    small = small[:MAX_NEW_FILES]
    if small:
        p = _git_env(env, "add", "--pathspec-from-file=-", "--pathspec-file-nul", data=b"\0".join(small))
        if p.returncode:
            raise GitStateError(("add", "new files"), p.stderr.decode(errors="replace"))
    return [p.decode(errors="replace") for p in skipped]


def this_worktree():
    return os.path.realpath(git_dirs()[0])


def branches_elsewhere():
    """Branches checked out in another linked worktree: undo in this one never moves them."""
    gd, common = git_dirs()
    if not os.path.isdir(os.path.join(common, "worktrees")):
        return set()
    here = os.path.realpath(git("rev-parse", "--show-toplevel")[1].strip())
    names, path = set(), None
    for ln in git("worktree", "list", "--porcelain")[1].splitlines():
        if ln.startswith("worktree "):
            path = os.path.realpath(ln[len("worktree "):])
        elif ln.startswith("branch refs/heads/") and path != here:
            names.add(ln[len("branch refs/heads/"):])
    return names


def parked_in_other_worktree(subject):
    """A copy eg set aside for a branch that another worktree has checked out ("On feat: ...")."""
    m = re.match(r"^(?:WIP on|On) ([^:]+): ", subject)
    return bool(m and m.group(1) in branches_elsewhere())


def _empty_tree():
    return checked_git("mktree", data="").strip()


def capture():
    """The whole state, recorded without changing anything."""
    gd = checked_git("rev-parse", "--absolute-git-dir").strip()
    head = git("symbolic-ref", "-q", "HEAD")[1].strip() or git("rev-parse", "-q", "--verify", "HEAD")[1].strip()
    elsewhere = branches_elsewhere()
    branches = {}
    for ln in git("for-each-ref", "--format=%(objectname) %(refname:short)", "refs/heads")[1].splitlines():
        sha, name = ln.split(" ", 1)
        if name not in elsewhere:
            branches[name] = sha
    code, idx, _ = git("write-tree")  # the staging area (can't be recorded during a conflict)
    tmp = os.path.join(gd, "eg-undo-index")
    try:  # every file, via a temporary staging area, so the real one isn't touched
        if os.path.exists(os.path.join(gd, "index")):
            shutil.copyfile(os.path.join(gd, "index"), tmp)
        env = {**ENV, "GIT_INDEX_FILE": tmp}
        skipped = _add_everything(env)
        files = checked_git("write-tree", env=env).strip()
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    stash = [ln.split("\x1f", 1) for ln in git("stash", "list", "--format=%H%x1f%gs")[1].splitlines() if ln]
    aside = dict(ln.split(" ", 1)[::-1] for ln in
                 git("for-each-ref", "--format=%(objectname) %(refname)", ASIDE)[1].splitlines() if ln)
    return {"head": head, "branches": branches, "index": idx.strip() if code == 0 else None,
            "files": files or None, "stash": stash, "aside": aside, "skipped": skipped}


def same_state(a, b):
    return all(a.get(k) == b.get(k) for k in ("head", "branches", "index", "files", "stash", "aside"))


def save_op(prefix, state, label, after_files=None, ref=None, extra=None):
    """Store a snapshot as a commit whose parents keep every branch tip and stash alive.
    after_files is how the files looked right after the action, to spot edits made since.
    Returns the record's ref (reuse it to complete a pending record)."""
    tree = state["files"] or _empty_tree()
    keep = list(state["branches"].values()) + [sha for sha, _ in state["stash"]] + \
        list(state.get("aside", {}).values())
    later = (extra or {}).get("after_state") or {}
    keep += list(later.get("branches", {}).values()) + [sha for sha, _ in later.get("stash", [])]
    for extra_tree in (state.get("index"), after_files, later.get("index")):  # keep these trees alive too
        if extra_tree:
            keep.append(checked_git("commit-tree", extra_tree, "-m", "eg snapshot", env=EG_ENV).strip())
    parents = []
    for sha in keep:
        if sha and sha not in parents:
            parents += [sha]
    meta = {**state, "label": label, "time": int(time.time()), "after_files": after_files,
            "worktree": this_worktree(), **(extra or {})}
    meta["skipped"] = meta.get("skipped", [])[:50]
    commit = checked_git("commit-tree", tree, *[x for sha in parents for x in ("-p", sha)],
                         "-m", "eg undo\n\n" + json.dumps(meta), env=EG_ENV).strip()
    ref = ref or f"{prefix}{time.time_ns():020d}"
    checked_git("update-ref", ref, commit)
    for old in list_ops(prefix)[KEEP_OPS:]:
        git("update-ref", "-d", old[0])
    return ref


def _load_meta(body):
    """A record's details; records written by gg name gg's refs, which now have eg's names."""
    meta = json.loads(body)
    if meta.get("aside"):
        meta["aside"] = {legacy_ref(ref): sha for ref, sha in meta["aside"].items()}
    if meta.get("discard", {}).get("ref"):
        meta["discard"]["ref"] = legacy_ref(meta["discard"]["ref"])
    return meta


def all_ops(prefix):
    """[(ref, meta)] of every worktree, newest first: one git call for all of them."""
    ops = []
    parts = git("for-each-ref", "--sort=-refname", "--format=%(refname)%00%(body)%00", prefix)[1].split("\0")
    for ref, body in zip(parts[0::2], parts[1::2]):
        try:
            ops.append((ref.strip(), _load_meta(body.strip())))
        except ValueError:
            continue
    return ops


def mine(meta):
    """Records belong to the worktree they were made in (older records: the main one)."""
    return os.path.realpath(meta.get("worktree") or git_dirs()[1]) == this_worktree()


def list_ops(prefix, include_pending=False):
    """[(ref, meta)] of this worktree, newest first."""
    return [(ref, m) for ref, m in all_ops(prefix) if mine(m) and (include_pending or not m.get("pending"))]


def clear_ops(prefix):
    for ref, _ in list_ops(prefix, include_pending=True):
        git("update-ref", "-d", ref)


def restore_state(st):
    """Put branches, files, staging area and set-aside changes back as recorded, then check.
    Returns what doesn't match (an empty list when everything does)."""
    elsewhere = branches_elsewhere()
    head = st["head"]
    if head.startswith("refs/heads/") and head[len("refs/heads/"):] in elsewhere:
        raise GitStateError(("restore",), f"{head[len('refs/heads/'):]} is checked out in another worktree; "
                                          "switch that worktree to another branch first")
    now = {ln.split(" ", 1)[1]: ln.split(" ", 1)[0] for ln in
           git("for-each-ref", "--format=%(objectname) %(refname:short)", "refs/heads")[1].splitlines()}
    now = {n: sha for n, sha in now.items() if n not in elsewhere}
    left_alone = sorted(n for n in st["branches"] if n in elsewhere)
    if head.startswith("refs/heads/"):
        checked_git("symbolic-ref", "HEAD", head)
    elif head:
        checked_git("update-ref", "--no-deref", "HEAD", head)
    for name, sha in st["branches"].items():
        if name not in elsewhere:
            checked_git("update-ref", f"refs/heads/{name}", sha)
    for name in now:
        if name not in st["branches"]:
            checked_git("update-ref", "-d", f"refs/heads/{name}")
    _add_everything(ENV)  # so files that didn't exist back then get removed (big new files are never added)
    checked_git("read-tree", "-u", "--reset", st["files"] or _empty_tree())
    if st["index"]:
        checked_git("read-tree", st["index"])
    elif git("rev-parse", "-q", "--verify", "HEAD")[0] == 0:
        checked_git("read-tree", "HEAD")
    else:
        checked_git("read-tree", "--empty")
    if [x[0] for x in heads_now()[2]] != [x[0] for x in st["stash"]]:  # only rewrite the list if it changed
        checked_git("stash", "clear")
        for sha, subject in reversed(st["stash"]):
            checked_git("stash", "store", "-m", subject, sha)
    # eg's own copies go back as they were, except discard copies: those are always kept.
    for ln in git("for-each-ref", "--format=%(refname)%1f%(subject)", ASIDE)[1].splitlines():
        ref, _, subject = ln.partition("\x1f")
        if ref not in st.get("aside", {}) and ": eg: discarded " not in legacy_label(subject) \
                and not parked_in_other_worktree(subject):
            checked_git("update-ref", "-d", ref)
    for ref, sha in st.get("aside", {}).items():
        checked_git("update-ref", ref, sha)
    got = capture()  # check the result instead of assuming it; compare only what was recorded
    wanted = {**st, "branches": {n: sha for n, sha in st["branches"].items() if n not in elsewhere}}
    wrong = [k for k in ("head", "branches", "files", "stash") if got[k] != wanted.get(k)]
    if left_alone:
        out(f"  Left alone: {', '.join(left_alone)} (checked out in another worktree).", "w", keep=True)
    if st.get("index") and got["index"] != st["index"]:
        wrong.append("staging area")
    if any(got["aside"].get(ref) != sha for ref, sha in st.get("aside", {}).items()):
        wrong.append("set-aside changes")
    return wrong


# ── conflict fixes: each one can be undone while its merge/rebase/revert is still waiting

def conflict_stages(path):
    """The versions git keeps for a path in conflict: 1 the common original, 2 A (ours), 3 B (theirs)."""
    stages = {}
    for rec in checked_git("ls-files", "--stage", "-z", "--", path).split("\0"):
        if rec:
            header, _ = rec.split("\t", 1)
            mode, sha, stage = header.split(" ")
            if int(stage):
                stages[int(stage)] = {"mode": mode, "sha": sha}
    return stages


def save_conflict_fix(path, op, stages):
    if not stages:
        return
    entries = "".join(f"{e['mode']} {'commit' if e['mode'] == '160000' else 'blob'} {e['sha']}\tstage-{n}\n"
                      for n, e in sorted(stages.items()))
    tree = checked_git("mktree", data=entries).strip()  # keeps the versions safe from cleanup
    meta = {"kind": CONFLICT_FIX, "label": f"fix the conflict in {path}", "time": int(time.time()),
            "worktree": this_worktree(),
            "path": path, "op": op, "stages": {str(n): e for n, e in stages.items()}}
    commit = checked_git("commit-tree", tree, "-m", "eg undo\n\n" + json.dumps(meta), env=EG_ENV).strip()
    checked_git("update-ref", f"{UNDO_REFS}{time.time_ns():020d}", commit)
    clear_ops(REDO_REFS)


def restore_conflict_fix(meta, r):
    """Turn a fixed file back into a conflict, with its <<<<<<< markers."""
    path = meta["path"]
    stages = {int(n): e for n, e in meta["stages"].items()}
    if r.op != meta.get("op"):
        note(f"The {meta.get('op') or 'merge'} this fix belonged to is over, so the conflict can't come back.", "w")
        return False
    checked_git("update-index", "--force-remove", "--", path)
    checked_git("update-index", "-z", "--index-info",
                data="".join(f"{e['mode']} {e['sha']} {n}\t{path}\0" for n, e in sorted(stages.items())))
    if 2 in stages and 3 in stages:
        checked_git("checkout", "-m", "--", path)
    else:  # one side deleted the file: show the other side's version, as git did
        kept = stages.get(2) or stages.get(3)
        blob = _git_env(ENV, "cat-file", "blob", kept["sha"]).stdout
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(blob)
    if not conflict_stages(path):
        raise GitStateError(("restore conflict", path), "the file isn't in conflict again")
    ok(f"The conflict in {path} is back.")
    return True


def describe(key, before, after):
    """A plain name for what an action did, for the undo list."""
    subject = lambda ref: git("log", "-1", "--format=%s", ref)[1].strip()
    if ACTION_LABEL.get("label"):
        return ACTION_LABEL["label"]
    if before["head"] != after["head"] and after["head"].startswith("refs/heads/") and \
            set(before["branches"]) == set(after["branches"]):
        return "switch to " + after["head"][len("refs/heads/"):]
    added = set(after["branches"]) - set(before["branches"])
    gone = set(before["branches"]) - set(after["branches"])
    if key == "c":
        return f'commit "{subject("HEAD")}"'
    if key == "r":
        return PR_DONE.get("label", "pull request")
    if key == "R":
        new = subject("HEAD")
        return f"reverse ({new})" if new.startswith("Revert") else "uncommit"
    if key == "b" and added:
        return "new branch " + ", ".join(sorted(added))
    if key == "b" and gone:
        return "finish or delete branch " + ", ".join(sorted(gone))
    return {"d": "discard changes", "u": "bring back", "b": "branch change", "l": "pull"}.get(key, "change")


def ago(ts):
    s_ = int(time.time()) - ts
    for n, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if s_ >= n:
            return f"{plural(s_ // n, unit)} ago"
    return "just now"


def pushed_commits_lost(target, records):
    """Commits that undo would take off this computer's branches although they were pushed to
    GitHub after the action. Each record notes what was on GitHub right after its action, so
    commits that came from GitHub (like a pull's) don't count: undoing a pull only moves your
    branch back, and pulling again brings them back."""
    seen_then = sorted({sha for _, m in records for sha in m.get("remotes_after", [])})
    lost = 0
    for ln in git("for-each-ref", "--format=%(objectname) %(refname:short)", "refs/heads")[1].splitlines():
        sha, name = ln.split(" ", 1)
        old = target["branches"].get(name)
        rng = [sha, "^" + old] if old else [sha]
        not_there_then = set(git("rev-list", *rng, *(["--not", *seen_then] if seen_then else []))[1].split())
        not_there_now = set(git("rev-list", *rng, "--not", "--remotes")[1].split())
        lost += len(not_there_then - not_there_now)
    return lost


def undo_span(ops, i, busy):
    """How far back undoing ops[i] really goes. A merge, rebase or revert that stopped for fixes
    is one unit: undoing any part of it goes back to before it started.
    Returns (index of the last record to undo, whether it's such a unit), or None when the unit
    started outside eg (so eg has no record of the state before it)."""
    need_start = unit = bool(busy)
    last = i
    for n, (_, m) in enumerate(ops):
        if n > last and not need_start:
            break
        if m.get("kind") == CONFLICT_FIX or m.get("during"):
            need_start = unit = True
        if m.get("opens") and need_start:
            need_start, last = False, max(last, n)
    return None if need_start else (last, unit)


def go_to(target, action_files):
    """Restore a snapshot, but keep edits made after the action (only the action is taken back).
    Returns (the state before, the files after) so the move itself can be reversed."""
    now = capture()
    patch = b""
    if action_files and now["files"] and now["files"] != action_files:
        patch = _git_env(ENV, "diff", "--binary", action_files, now["files"]).stdout
    wrong = restore_state(target)
    if patch:
        if _git_env(ENV, "apply", "--binary", "-", data=patch).returncode == 0:
            out("  Edits you made since then are kept.", "d", keep=True)
        else:
            out("  Edits you made since then clash with this, so they weren't put back. "
                "Redo (z, then y) brings everything back.", "w", keep=True)
    if wrong:
        out(f"  Undo finished, but part of the result ({', '.join(wrong)}) doesn't match the record. "
            "z, then y, puts back how it was.", "w", keep=True)
    return now, capture()["files"]


def undo_discard(ref, meta):
    """A discard is undone by putting its own copy back: exact, large files included."""
    now = capture()
    copy = meta["discard"]
    if not apply_copy(copy["sha"]):
        note("The discarded changes clash with edits made since, so they stay safe: z, then f.", "w")
        return False
    if copy.get("ref"):
        git("update-ref", "-d", copy["ref"])
    save_op(REDO_REFS, now, meta["label"], capture()["files"])
    git("update-ref", "-d", ref)
    return True


def act_undo(r):
    if not acquire_lock():
        return
    try:
        undo_menu(r)
    except GitStateError as e:
        note(f"Undo stopped: {e}. Nothing is lost: eg's records are kept.", "e")
    finally:
        release_lock()


def undo_menu(r):
    """One place to take things back: undo/redo eg actions, older or pushed commits, deleted things."""
    notice_outside_changes(r)
    busy = r.op
    ops = list_ops(UNDO_REFS)
    if not busy:  # fix records only mean something while their merge is still waiting
        for ref, meta in ops:
            if meta.get("kind") == CONFLICT_FIX:
                git("update-ref", "-d", ref)
        ops = [o for o in ops if o[1].get("kind") != CONFLICT_FIX]
    redos = [] if busy else list_ops(REDO_REFS)
    out()
    out("? Undo or bring something back", "h")
    skipped = list(dict.fromkeys(p for _, m in ops[:15] for p in m.get("skipped", [])))
    if skipped:
        shown = ", ".join(skipped[:4]) + (f", +{len(skipped) - 4} more" if len(skipped) > 4 else "")
        out(f"  Not covered by undo, so left as they are: {shown}", "w")
        out(f"  (new files over {BIG_NEW_FILE // (1024 * 1024)} MB or beyond the first {MAX_NEW_FILES:,}; "
            "ignored files are never covered.)", "d")
    opts = []
    fix_first = bool(busy and ops and ops[0][1].get("kind") == CONFLICT_FIX)
    span = undo_span(ops, 0, busy) if ops else None
    if fix_first:
        out(f"  z. Undo your last fix: {ops[0][1]['label']} ({ago(ops[0][1]['time'])})")
        opts.append(("z", "undo it"))
    elif span:
        last, unit = span
        what = ops[last][1]["label"]
        if busy:
            out(f"  z. Undo {what}: this cancels the {busy} that's waiting for fixes")
        elif ops[0][1].get("outside"):
            out(f"  z. Undo the {what} ({ago(ops[0][1]['time'])})")
        elif unit:
            out(f"  z. Undo {what}, including finishing the {ops[0][1].get('during', 'merge')} "
                f"({ago(ops[0][1]['time'])})")
        else:
            out(f"  z. Undo your last action: {what} ({ago(ops[0][1]['time'])})")
        opts.append(("z", "undo it"))
    elif busy:
        out(f"  (This {busy} wasn't started in eg, so undo can't go back past it: x cancels it.)", "d")
    if not busy:
        if len(ops) > 1:
            out("  e. Go back further: pick an earlier action to undo back to")
            opts.append(("e", "go back further"))
        if redos:
            out(f"  y. Redo {redos[0][1]['label']}, which you undid")
            opts.append(("y", "redo"))
        if r.oid:
            out("  c. Take back an older commit, or one that's already on GitHub")
            opts.append(("c", "older commit"))
        out("  f. Bring back a deleted file, a deleted branch, or changes set aside or discarded")
        opts.append(("f", "bring back"))
        if not ops and not redos:
            out("  (Nothing to undo yet: eg remembers your actions from now on, the last 50.)", "d")
    k = choose(opts + [("esc", "cancel")])
    if k == "esc":
        return
    if k == "c":
        return recorded("R", r)
    if k == "f":
        return recorded("u", r)
    if k == "y":
        return redo(r, redos[0])
    if fix_first:
        if restore_conflict_fix(ops[0][1], r):
            git("update-ref", "-d", ops[0][0])
        return
    i = 0
    if k == "e":
        sel = pick(ops[:15], "Go back to before which action? (newest first)",
                   lambda o: f"{o[1]['label']}  ({ago(o[1]['time'])})", allow_all=False)
        if not sel:
            return
        i = ops.index(sel[0])
    do_undo(r, ops, i)


def do_undo(r, ops, i):
    span = undo_span(ops, i, r.op)
    if span is None:
        return note(f"This {r.op or 'merge'} wasn't started in eg, so undo can't go back past it. x cancels it.", "w")
    last, unit = span
    target = ops[last][1]
    # One question covering everything undo can't reverse on GitHub.
    lost = pushed_commits_lost(target, ops[:last + 1])
    effects = [e for _, m in ops[:last + 1] for e in m.get("effects", [])]
    if lost:
        effects.insert(0, f"{plural(lost, 'commit')} of yours already pushed (z, then c, takes "
                          f"{'it' if lost == 1 else 'them'} back everywhere)")
    if effects and not confirm("Undo the part on this computer?",
                               "Undo only changes this computer. It can't reverse, on GitHub: "
                               + "; ".join(effects) + "."):
        return
    if unit:  # the whole merge/rebase/revert, as one step
        busy = r.op
        if busy:
            checked_git(busy, "--abort")
        if pending_move():  # a move that was waiting for fixes is undone with it
            git("config", "--local", "--unset", "eg.pendingMove")
        label = target["label"] + ("" if busy else f", including finishing the {ops[0][1].get('during', 'merge')}")
        now, after = go_to(target, None if busy else ops[0][1].get("after_files"))
        if not busy:  # a merge that was waiting for fixes can't be recreated, so there's no redo for it
            save_op(REDO_REFS, now, label, after)
        for ref, _ in ops[:last + 1]:
            git("update-ref", "-d", ref)
        return ok(f"Undone: {label}." + ("" if busy else " (z, then y, redoes it.)"))
    outside = [m["label"] for _, m in ops[:last + 1] if m.get("outside")]
    if outside and last > 0 and not confirm("Undo anyway?", "This also takes back " + "; ".join(outside) + "."):
        return
    # One action at a time, newest first (like pressing z repeatedly), so edits you made
    # between actions are kept: each step takes back only its own action.
    for ref, meta in ops[:last + 1]:
        if meta.get("soft"):  # commits made outside eg: take them back, keep their changes in the files
            now = capture()
            restore_state({**meta, "files": now["files"], "index": None})
            save_op(REDO_REFS, now, meta["label"], capture()["files"])
            git("update-ref", "-d", ref)
            continue
        if meta.get("discard"):
            if not undo_discard(ref, meta):
                return
            continue
        now, after = go_to(meta, None if meta.get("opens") else meta.get("after_files"))
        save_op(REDO_REFS, now, meta["label"], after)
        git("update-ref", "-d", ref)
    label = ops[0][1]["label"] if last == 0 else f"the last {last + 1} actions"
    ok(f"Undone: {label}. (z, then y, redoes {'it' if last == 0 else 'them one at a time'}.)")


def redo(r, op):
    if r.op:
        return note(f"Finish (c) or cancel (x) the {r.op} first.", "w")
    now, after = go_to(op[1], op[1].get("after_files"))
    save_op(UNDO_REFS, now, op[1]["label"], after, extra={"after_state": after_state(capture())})
    git("update-ref", "-d", op[0])
    ok(f"Redone: {op[1]['label']}.")


# ── work done outside eg (VS Code, a terminal, another tool): noticed, and put in the undo list in order

def heads_now():
    """Where HEAD, the branches and the stash are: a cheap check (three small git queries)."""
    head = git("symbolic-ref", "-q", "HEAD")[1].strip() or git("rev-parse", "-q", "--verify", "HEAD")[1].strip()
    elsewhere = branches_elsewhere()
    branches = {}
    for ln in git("for-each-ref", "--format=%(objectname) %(refname:short)", "refs/heads")[1].splitlines():
        sha, name = ln.split(" ", 1)
        if name not in elsewhere:
            branches[name] = sha
    stash = [ln.split("\x1f", 1) for ln in git("stash", "list", "--format=%H%x1f%gs")[1].splitlines() if ln]
    return head, branches, stash


def after_state(state):
    return {k: state[k] for k in ("head", "branches", "stash", "files", "index")}


def describe_outside(then, now):
    parts = []
    for name in sorted(set(then["branches"]) | set(now["branches"])):
        a, b = then["branches"].get(name), now["branches"].get(name)
        if a == b:
            continue
        if a is None:
            parts.append(f"new branch {name}")
        elif b is None:
            parts.append(f"deleted branch {name}")
        else:
            added = git("log", "--format=%s", f"{a}..{b}")[1].splitlines()
            removed = git("rev-list", "--count", f"{b}..{a}")[1].strip()
            if added and removed == "0":
                parts.append(f"{plural(len(added), 'commit')} on {name}" + (f' ("{added[0]}")' if len(added) == 1 else ""))
            elif not added:
                parts.append(f"{plural(int(removed or 0), 'commit')} taken off {name}")
            else:
                parts.append(f"{name} rewritten")
    if then["head"] != now["head"] and now["head"].startswith("refs/heads/") and then["branches"] == now["branches"]:
        parts.append("switched to " + now["head"][len("refs/heads/"):])
    old, new = [s_ for s_, _ in then["stash"]], [s_ for s_, _ in now["stash"]]
    if old != new:
        parts.append("stash changed")
    return "changes made outside eg: " + (", ".join(parts) or "branches changed")


def only_new_commits(then, now):
    """Just commits added on the current branch (like a commit in VS Code): undoing them can keep
    their changes in the files, the way eg's own uncommit does."""
    if then["head"] != now["head"] or not now["head"].startswith("refs/heads/") or then["stash"] != now["stash"]:
        return False
    name = now["head"][len("refs/heads/"):]
    others_same = all(then["branches"].get(b) == now["branches"].get(b)
                      for b in set(then["branches"]) | set(now["branches"]) if b != name)
    a, b = then["branches"].get(name), now["branches"].get(name)
    return bool(others_same and a and b and a != b and git("merge-base", "--is-ancestor", a, b)[0] == 0)


def notice_outside_changes(r):
    """If commits, branches or the stash changed since eg's last action, record that as its own
    step, so undo stays in order and never takes it back silently."""
    if r.op:
        return
    last = next((m for _, m in list_ops(UNDO_REFS) if m.get("kind") != CONFLICT_FIX), None)
    if not last or "after_state" not in last:
        return  # nothing recorded yet (or an older record): nothing to compare with
    then = dict(last["after_state"])
    head, branches, stash = heads_now()
    elsewhere = branches_elsewhere()  # a branch another worktree took over isn't an outside change here
    then["branches"] = {n: sha for n, sha in then["branches"].items() if n not in elsewhere}
    if head == then["head"] and branches == then["branches"] and [x[0] for x in stash] == [x[0] for x in then["stash"]]:
        return
    now = capture()
    label = describe_outside(then, now)
    extra = {"key": "outside", "outside": True, "soft": only_new_commits(then, now),
             "after_state": after_state(now),
             "remotes_after": git("for-each-ref", "--format=%(objectname)", "refs/remotes")[1].split()}
    save_op(UNDO_REFS, {**then, "aside": now["aside"]}, label, now["files"], extra=extra)
    clear_ops(REDO_REFS)
    out(f"  Noticed {label}. z can undo {'it' if ' 1 ' in f' {label} ' else 'them'} if needed.", "d", keep=True)


def adopt_git_leftovers(before):
    """git itself sometimes leaves a copy of your edits in the stash list (e.g. when edits clash
    with commits a pull brought in). Move such copies to eg's own storage, so the stash list stays
    yours alone; z, then f, still brings them back."""
    known = {sha for sha, _ in before}
    entries = [ln.split("\x1f") for ln in git("stash", "list", "--format=%gd%x1f%H%x1f%gs")[1].splitlines() if ln]
    moved = False
    for ref, sha, subject in reversed(entries):  # highest index first, so the others keep their numbers
        if sha not in known and "autostash" in subject.lower():
            if git("update-ref", f"{ASIDE}{time.time_ns():020d}", sha)[0] == 0 and git("stash", "drop", "-q", ref)[0] == 0:
                moved = True
    if moved:
        out("  Your uncommitted edits clash with the new commits. They're safe: z, then f, brings them back.",
            "w", keep=True)



def recover_pending_operation():
    """If a eg action was stopped halfway (crash, killed, power cut), offer to go back."""
    pending = [o for o in list_ops(UNDO_REFS, include_pending=True) if o[1].get("pending")]
    if not pending or not acquire_lock():  # locked: another eg is working, its record isn't abandoned
        return True
    try:
        for ref, meta in pending:
            if same_state(meta, capture()):
                git("update-ref", "-d", ref)  # nothing had changed yet
                continue
            out()
            out(f"  An earlier eg action didn't finish (it started {ago(meta['time'])}; eg was stopped "
                "in the middle).", "w")
            out("? What should eg do?", "h")
            k = choose([("r", "go back to how things were before it"), ("k", "keep things as they are now"),
                        ("esc", "decide later")])
            if k == "esc":
                return True
            if k == "r":
                wrong = restore_state(meta)
                ok("Back to how things were before that action." if not wrong else
                   "Restored, but part of it doesn't match the record: " + ", ".join(wrong) + ".")
            git("update-ref", "-d", ref)
    except GitStateError as e:
        note(f"Couldn't finish recovery ({e}). eg kept its record: run eg again to retry.", "e")
    finally:
        release_lock()
    return True


# ───────────────────────── forks: your own copy of someone else's project ─────────────────────────

def gh_permission(slug):
    """What you may do on a GitHub project: ADMIN, MAINTAIN, WRITE, TRIAGE, READ ('' if unknown)."""
    p = subprocess.run(["gh", "repo", "view", slug, "--json", "viewerPermission", "--jq", ".viewerPermission"],
                       capture_output=True, text=True, env=ENV)
    return p.stdout.strip() if p.returncode == 0 else ""


def cannot_push(slug):
    return gh_permission(slug) in ("READ", "TRIAGE", "NONE")


def fork_here(r):
    """Make your own copy of this project on GitHub: origin becomes your copy (you push there),
    upstream the original (updates come from there, pull requests go there)."""
    slug = github_slug(r.urls.get("origin", ""))
    if not slug:
        return note("Forking needs a project on GitHub as origin.") or False
    if "upstream" in r.urls:
        return note("This is already a fork: it has an upstream (the original).") or False
    if not gh_ready():
        return False
    out("  Making your copy on GitHub…", "d")
    args = ["repo", "fork", "--remote"]  # renames origin to upstream, adds your copy as origin
    show_cmd(args, "gh")
    p = subprocess.run(["gh", *args], capture_output=True, text=True, env=ENV)
    if p.returncode != 0:
        return failed(p.stderr or p.stdout, prog="gh") or False
    r.refresh()
    if "upstream" not in r.urls:  # older gh versions: add it ourselves
        run("remote", "add", "upstream", f"https://github.com/{slug}.git")
    mine = github_slug(git("config", "remote.origin.url")[1].strip()) or "your copy"
    if run("fetch", "-q", "origin", live=True) and r.branch and \
            git("rev-parse", "-q", "--verify", f"refs/remotes/origin/{r.branch}")[0] == 0:
        run("branch", "-q", f"--set-upstream-to=origin/{r.branch}")  # pushes go to your copy
    git("config", "--local", "eg.forkChecked", "true")
    git("config", "--local", "eg.forkOffered", "true")
    ok(f"Forked {slug}: origin is now your copy ({mine}), upstream is the original.")
    return True


def do_fork():
    """From the start screen: fork someone's project on GitHub and download your copy."""
    if not shutil.which("gh"):
        out("  Forking needs the GitHub CLI: https://cli.github.com (macOS: brew install gh).", "w")
        out("  Or click Fork on the project's GitHub page, then clone your copy here (c).", "d")
        return False
    if not gh_ready():
        return False
    src = ask("Which GitHub project do you want to fork?", "owner/repo, or its address. Leave empty to cancel.")
    if not src:
        return False
    slug = github_slug(src) or (src.strip("/") if re.fullmatch(r"[\w.-]+/[\w.-]+", src.strip("/")) else None)
    if not slug:
        return note("That doesn't look like a GitHub project. Use the form owner/repo.", "e") or False
    folder = slug.split("/")[1]
    if os.path.exists(folder):
        return note(f"A folder named {folder} already exists here.", "e") or False
    out("  Making your copy on GitHub and downloading it…", "d")
    args = ["repo", "fork", slug, "--clone"]
    show_cmd(args, "gh")
    p = subprocess.run(["gh", *args], capture_output=True, text=True, env=ENV)
    if p.returncode != 0 or not os.path.isdir(folder):
        return failed(p.stderr or p.stdout or "the fork wasn't downloaded", prog="gh") or False
    os.chdir(folder)
    if "upstream" not in git("remote")[1].split():
        run("remote", "add", "upstream", f"https://github.com/{slug}.git")
    git("config", "--local", "eg.forkChecked", "true")
    git("config", "--local", "eg.forkOffered", "true")
    ok(f"Forked {slug} into {folder}: origin is your copy, upstream is the original.")
    return True


# ───────────────────────── pull requests ─────────────────────────
# With the GitHub CLI (gh) logged in, eg creates and lists pull requests itself. Without it,
# eg opens GitHub's own "new pull request" page with everything filled in (or prints the link,
# e.g. on an HPC login node with no browser). Reviewing and merging stay on github.com.

PR_DONE = {}  # what the pull request action did, for the undo list
ACTION_LABEL = {}  # a plain name an action gives itself for the undo list (else describe() guesses)


def github_slug(url):
    m = re.search(r"github\.com[/:]([^/\s]+/[^/\s]+?)(?:\.git)?/?$", url or "")
    return m.group(1) if m else None


def gh_usable():
    """gh is installed and logged in (checked without any prompt)."""
    return bool(shutil.which("gh")) and \
        subprocess.run(["gh", "auth", "status"], capture_output=True).returncode == 0


def gh_json(*args):
    """Run a gh command that prints JSON. Returns the data, or None (with a plain message)."""
    p = subprocess.run(["gh", *args], capture_output=True, text=True, env=ENV)
    if p.returncode != 0:
        failed(p.stderr or p.stdout, prog="gh")
        return None
    try:
        return json.loads(p.stdout or "null")
    except ValueError:
        return None


def open_url(url):
    """Open a page in the browser; where there's none (e.g. an HPC login node), show the link."""
    opener = "open" if sys.platform == "darwin" else (
        "xdg-open" if shutil.which("xdg-open") and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
        else None)
    if opener and subprocess.run([opener, url], capture_output=True).returncode == 0:
        out("  Opened in your browser.", "d", keep=True)
    else:
        out("  Open this link in your browser:", "d", keep=True)
        out("  " + url, "cmd", keep=True)


def pr_target(r):
    """Where pull requests go: the original project for a fork, else this repository on GitHub.
    Returns (repository, its main branch, where that branch is here, your GitHub name) or None."""
    origin = github_slug(r.urls.get("origin", ""))
    upstream = github_slug(r.urls.get("upstream", ""))
    target = upstream or origin
    if not target:
        return None
    remote = "upstream" if upstream else "origin"
    base = None
    if gh_usable():
        p = subprocess.run(["gh", "repo", "view", target, "--json", "defaultBranchRef", "--jq",
                            ".defaultBranchRef.name"], capture_output=True, text=True, env=ENV)
        base = p.stdout.strip() if p.returncode == 0 else None
    if not base:
        head = git("symbolic-ref", "-q", "--short", f"refs/remotes/{remote}/HEAD")[1].strip()
        base = head.split("/", 1)[1] if "/" in head else (r.base or "main")
    base_ref = f"{remote}/{base}" if git("rev-parse", "-q", "--verify", f"refs/remotes/{remote}/{base}")[0] == 0 \
        else base
    return target, base, base_ref, (origin or target).split("/")[0], bool(upstream and upstream != origin)


def remember_pr(branch, number, state=None):
    if branch and number:
        git("config", f"branch.{branch}.egPr", str(number))
        if state:
            git("config", f"branch.{branch}.egPrState", f"{state} {int(time.time())}")


PR_STATE_MAX_AGE = 300  # seconds: GitHub is asked again at most every 5 minutes


def pr_state(r):
    """OPEN, DRAFT, MERGED or CLOSED as last seen on GitHub, or '' when unknown."""
    state, _, when = (getattr(r, "pr_state", "") or "").partition(" ")
    return state if state and when.isdigit() else ""


def check_pr_state(r):
    """Ask GitHub for the linked pull request's state, if the saved one is old (needs gh, logged in).
    Quiet: on any problem the state just stays unknown."""
    if not r.pr or not r.branch or not shutil.which("gh"):
        return
    _, _, when = (r.pr_state or "").partition(" ")
    if when.isdigit() and time.time() - int(when) < PR_STATE_MAX_AGE:
        return
    repo = github_slug(r.urls.get("upstream", "")) or github_slug(r.urls.get("origin", ""))
    if not repo:
        return
    try:
        p = subprocess.run(["gh", "pr", "view", r.pr, "--repo", repo, "--json", "state,isDraft"],
                           capture_output=True, text=True, env=ENV, timeout=8)
        data = json.loads(p.stdout) if p.returncode == 0 else None
    except (subprocess.TimeoutExpired, ValueError, OSError):
        data = None
    if data:
        state = "DRAFT" if data.get("isDraft") and data.get("state") == "OPEN" else data.get("state", "")
        remember_pr(r.branch, r.pr, state)
        r.pr_state = f"{state} {int(time.time())}"


def ask_lines(question, hint):
    """Several lines of text; an empty line ends. None if cancelled."""
    out()
    out("? " + question, "h")
    out("  " + hint, "d")
    lines = []
    try:
        while True:
            ln = input("  | ")
            Screen.rows += rows_of("  | " + ln)
            if not ln.strip():
                return "\n".join(lines)
            lines.append(ln.rstrip())
    except (KeyboardInterrupt, EOFError):
        print()
        Screen.rows += 1
        return None


def act_pr(r):
    t = pr_target(r)
    if not t:
        return note("Pull requests need a GitHub repository. Press g to put this project on GitHub or connect one.")
    repo, base, _, _, _ = t
    mine = r.branch and r.pr
    out()
    out(f"? Pull requests on {repo}", "h")
    opts = []
    if r.branch and r.branch != base:
        out(f"  n. Open a pull request for this branch ({r.branch} → {base})")
        opts.append(("n", "new"))
    if mine:
        out(f"  v. See this branch's pull request (#{r.pr})")
        opts.append(("v", "see mine"))
    out("  l. List open pull requests (open one in the browser, or check it out to test it)")
    opts.append(("l", "list"))
    if r.branch == base:
        out(f"  (You're on {base}. Pull requests come from a separate branch: b then n makes one.)", "d")
    k = choose(opts + [("esc", "cancel")], hidden=("n",))
    if k == "n":
        pr_create(r, t)
    elif k == "v":
        pr_view_mine(r, t)
    elif k == "l":
        pr_list(r, t)


def pr_create(r, t):
    repo, base, base_ref, owner, is_fork = t
    if not r.branch:
        return note("You're not on a branch. Switch to one first (b).")
    if r.branch == base:
        return note(f"You're on {base}. Pull requests come from a separate branch: make one with b then n "
                    "(your commits come along), then press r again.", "w")
    if r.op or r.conflicts:
        return note(f"Finish (c) or cancel (x) the {r.op or 'merge'} first.", "w")
    subjects = git("log", "--reverse", "--format=%s", f"{base_ref}..HEAD")[1].splitlines()
    if not subjects:
        return note(f"{r.branch} has no commits that aren't already in {base_ref}. Commit your work first (c).")
    if r.dirty():
        out("  Note: uncommitted changes aren't part of the pull request until you commit (c) and push them.",
            "w", keep=True)
    if not r.upstream or r.ahead:
        why = "isn't on GitHub yet" if not r.upstream else f"has {plural(r.ahead, 'commit')} not pushed yet"
        if not confirm("Push it now?", f"{r.branch} {why}. A pull request shows what's on GitHub."):
            return
        remote = "origin" if "origin" in r.urls else r.remotes[0]
        if not (run("push", "-u", remote, r.branch, live=True) if not r.upstream else run("push", live=True)):
            return offer_login()
        EXTERNAL_EFFECTS.append(f"pushed {r.branch} to GitHub")
    default = subjects[0] if len(subjects) == 1 else \
        re.sub(r"[-_]+", " ", r.branch.split("/")[-1]).strip().capitalize()
    title = ask("Title of the pull request:", f"Leave empty for: {default}")
    if title is None:
        return
    title = title or default
    body = ask_lines("Description (optional):", "What does it change, and why? Empty line to finish"
                     + (" (leave it empty to list your commits instead)." if len(subjects) > 1 else "."))
    if body is None:
        return
    if not body and len(subjects) > 1:
        body = "\n".join(f"- {s_}" for s_ in subjects)
    head = f"{owner}:{r.branch}" if is_fork else r.branch
    mode = "gh" if gh_usable() else "browser"
    if mode == "browser" and shutil.which("gh"):
        out("  The GitHub CLI isn't logged in.", "w")
        k = choose([("l", "log in to it"), ("b", "use the browser instead"), ("esc", "cancel")])
        if k == "esc":
            return
        if k == "l":
            mode = "gh" if gh_ready() else "browser"
    if mode == "browser":
        query = urllib.parse.urlencode({"expand": 1, "title": title, "body": body}, quote_via=urllib.parse.quote)
        open_url(f"https://github.com/{repo}/compare/{base}...{head}?{query}")
        if not shutil.which("gh"):
            out("  Tip: with the GitHub CLI (https://cli.github.com), eg creates pull requests directly.", "d")
        PR_DONE["label"] = f"prepare a pull request for {r.branch}"
        return ok("Check the page, then click \"Create pull request\" on GitHub.")
    draft = False
    out("? Is it ready for review?", "h")
    k = choose([("r", "ready"), ("d", "draft (still working on it)"), ("esc", "cancel")])
    if k == "esc":
        return
    draft = k == "d"
    args = ["pr", "create", "--repo", repo, "--base", base, "--head", head, "--title", title, "--body", body] + \
        (["--draft"] if draft else [])
    show_cmd(args, "gh")
    p = subprocess.run(["gh", *args], capture_output=True, text=True, env=ENV)
    if p.returncode != 0:
        return failed(p.stderr or p.stdout, prog="gh")
    url = (p.stdout.strip().splitlines() or [""])[-1]
    number = url.rstrip("/").split("/")[-1] if "/pull/" in url else ""
    remember_pr(r.branch, number, "DRAFT" if draft else "OPEN")
    PR_DONE["label"] = f"open pull request #{number}" if number else "open a pull request"
    EXTERNAL_EFFECTS.append(f"opened pull request #{number} on GitHub" if number else "opened a pull request on GitHub")
    ok(f"Pull request #{number} is open{' as a draft' if draft else ''}: {url}" if number else f"Pull request opened: {url}")
    out("  To update it, commit (c) and push (p) to this branch.", "d", keep=True)


def pr_view_mine(r, t):
    repo = t[0]
    if not gh_usable():
        return open_url(f"https://github.com/{repo}/pull/{r.pr}")
    data = gh_json("pr", "list", "--repo", repo, "--head", r.branch, "--state", "all", "--limit", "1",
                   "--json", "number,title,state,isDraft,url")
    if not data:
        return note("GitHub doesn't show a pull request for this branch.")
    p = data[0]
    state = "draft" if p.get("isDraft") and p["state"] == "OPEN" else p["state"].lower()
    remember_pr(r.branch, p["number"], state.upper())
    out()
    out(f"  #{p['number']}  {p['title']}  ({state})", "h")
    out("? Open it in the browser?", "h")
    if choose([("o", "open"), ("esc", "close")]) == "o":
        open_url(p["url"])


def pr_list(r, t):
    repo = t[0]
    if not gh_usable():
        out("  Listing pull requests here needs the GitHub CLI (https://cli.github.com).", "d")
        return open_url(f"https://github.com/{repo}/pulls")
    prs = gh_json("pr", "list", "--repo", repo, "--limit", "20",
                  "--json", "number,title,author,headRefName,isDraft,url")
    if prs is None:
        return
    if not prs:
        return note(f"No open pull requests on {repo}.")
    sel = pick(prs, "Which pull request?", lambda p: f"#{p['number']}  {p['title']}  ({p['author']['login']}"
               f"{', draft' if p.get('isDraft') else ''})", allow_all=False)
    if not sel:
        return
    p = sel[0]
    out(f"? #{p['number']}: what do you want to do?", "h")
    k = choose([("o", "open in the browser"), ("c", "check it out here to test it"), ("esc", "cancel")])
    if k == "o":
        open_url(p["url"])
    elif k == "c":
        pr_checkout(r, repo, p)


def pr_checkout(r, repo, p):
    """Get someone's pull request onto this computer to try it. Your unfinished work stays with
    your branch, exactly like switching branches."""
    if r.op or r.conflicts:
        return note(f"Finish (c) or cancel (x) the {r.op or 'merge'} first.", "w")
    here = r.branch
    parked = set_aside(AUTO + here) if here else AsideResult(AsideStatus.EMPTY)
    if parked.failed:
        return note("Didn't switch: eg couldn't put your unfinished changes somewhere safe first.", "e")
    args = ["pr", "checkout", str(p["number"]), "--repo", repo]
    show_cmd(args, "gh")
    q = subprocess.run(["gh", *args], capture_output=True, text=True, env=ENV)
    if q.returncode != 0:
        failed(q.stderr or q.stdout, prog="gh")
        if parked:
            bring_back(AUTO + here, "Your changes are back where they were.")
        return
    now = git("branch", "--show-current")[1].strip()
    remember_pr(now, p["number"])
    PR_DONE["label"] = f"check out pull request #{p['number']}"
    ok(f"You're on {now}, the branch of pull request #{p['number']}. Test it; b then w goes back.")
    if parked:
        out(f"  Your unfinished changes stay with {here}. They come back when you switch to it again.", "d",
            keep=True)
    bring_back(AUTO + now, f"Your unfinished changes on {now} are back.")



# ───────────────────────── help ─────────────────────────

HELP = [
    ("c commit", "Save your changes as a new version (a commit). Pick all files or some."),
    ("z undo", "Take things back: undo your last actions (or redo them), take back an older or pushed "
               "commit, or bring back a deleted file, a deleted branch, or discarded changes. Covers commits, "
               "staging and new files up to 20 MB; ignored files and bigger new files are left as they are."),
    ("d discard", "Throw away changes to a file since the last commit. A copy is kept, just in case."),
    ("h history", "List of all commits: when, who, and what."),
    ("v changes", "See exactly what you changed, line by line, since the last commit."),
    ("b branch", "Make a separate line of work, switch between them, update one with main's newest "
                 "commits, finish one (bring it into main), or delete one."),
    ("l pull", "Get the newest commits from GitHub. Your unpushed commits go neatly on top when that's safe."),
    ("p push", "Send your commits to GitHub."),
    ("r pull requests", "Ask for your branch to be added to the project on GitHub (a pull request), see yours, "
                        "or try someone else's. Uses the GitHub CLI if you have it, else your browser."),
    ("g GitHub", "Put the project on GitHub, connect to one, log in, change your name and email, or get "
                 "updates from the original project of a fork."),
    ("f fix", "Only when there are conflicts: go through each clash and keep A, B or both, or take one "
              "side for the whole file."),
    ("x cancel", "Only during a merge or similar: stop it and go back to how things were."),
    ("Enter", "Do what the Next line suggests (shown on the main screen, if there's something to do)."),
    ("Space", "Refresh the status (for example after editing files in another program)."),
    ("q quit", "Leave eg. Nothing is lost."),
]


def act_help(r=None):
    out()
    out("  What each key does", "h")
    for key, text in HELP:
        t = Text("  ")
        t.append(f"{key:<17}", style="bold cyan")
        t.append(text)
        console.print(t)
        Screen.rows += rows_of(t.plain)
    out("  Switching branches keeps your unfinished changes with their branch automatically.", "d")
    on = SHOW["on"]
    out(f"? Want to see the git commands eg runs? (for learning git; now {'on' if on else 'off'})", "h")
    k = choose([("s", "hide them" if on else "show them"), ("esc", "close")])
    if k == "s":
        SHOW["on"] = not on
        git("config", "--global", "eg.showCommands", "true" if SHOW["on"] else "false")
        ok("git commands will be shown." if SHOW["on"] else "git commands are hidden.")



RECORDED = set("cRrdublUFYW")  # undoable actions (conflict fixes keep their own records; cancelling can't be undone)
MAKES_COMMITS = set("cRlbUFY")  # these can create commits, so git needs a name and email first


def recorded(k, r):
    """Run an action with a pending record saved first, so z can undo it, and so an action that
    was stopped halfway can be recovered on the next start."""
    if k in MAKES_COMMITS and not has_identity():
        ensure_identity()
        if not has_identity():
            return note("A name and email are needed first (g, then w).", "w")
    if not acquire_lock():
        return
    try:
        notice_outside_changes(r)
        during = r.op
        try:
            before = capture()
            pending = None if during else save_op(UNDO_REFS, before, "unfinished action",
                                                  extra={"pending": True, "key": k})
        except GitStateError as e:
            return note(f"Nothing was done: eg couldn't record the current state first ({e}).", "e")
        EXTERNAL_EFFECTS.clear()
        DISCARDED.clear()
        PR_DONE.clear()
        ACTION_LABEL.clear()
        try:
            ACTIONS[k](r)
            adopt_git_leftovers(before["stash"])
        except BaseException:
            if pending:  # stopped at a question (Ctrl+C) or crashed: keep the record only if something changed
                try:
                    if same_state(before, capture()):
                        git("update-ref", "-d", pending)
                except GitStateError:
                    pass
            raise
        after = capture()
        r.refresh()
        if same_state(before, after):
            if pending:
                git("update-ref", "-d", pending)
            return
        extra = {"key": k, "effects": list(EXTERNAL_EFFECTS), "after_state": after_state(after),
                 "remotes_after": git("for-each-ref", "--format=%(objectname)", "refs/remotes")[1].split()}
        if during:
            extra["during"] = during
        elif r.op:
            extra["opens"] = r.op
        if DISCARDED:
            extra["discard"] = dict(DISCARDED)
        save_op(UNDO_REFS, before, describe(k, before, after), after["files"], ref=pending, extra=extra)
        clear_ops(REDO_REFS)
    except GitStateError as e:
        note(f"The action went through, but eg couldn't save its undo record ({e}).", "w")
    finally:
        release_lock()
ACTIONS = {"c": act_commit, "R": act_reverse, "r": act_pr, "z": act_undo, "d": act_discard, "h": act_history,
           "v": act_changes, "b": act_branch, "l": act_pull, "p": act_push, "g": act_github,
           "f": act_fix, "u": act_restore, "?": act_help, "x": act_abort,
           # reached with Enter when eg suggests them (otherwise inside the b and g menus)
           "U": update_branch, "F": finish_branch, "Y": sync_upstream, "W": lambda r: switch_branch(r, r.base)}


# ───────────────────────── start ─────────────────────────

def parse_git_version(text):
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text)
    return tuple(int(x or 0) for x in m.groups()) if m else None


_GIT_VERSION = []


def git_version():
    if not _GIT_VERSION:
        _GIT_VERSION.append(parse_git_version(subprocess.run(["git", "--version"], capture_output=True,
                                                             text=True).stdout) or (0, 0, 0))
    return _GIT_VERSION[0]


def require_git_version():
    if not shutil.which("git"):
        sys.exit("git isn't installed.")
    found = git_version()
    if found < (2, 28, 0):
        sys.exit(f"eg needs git 2.28 or newer (this computer has {'.'.join(map(str, found or ())) or 'unknown'}).")


# ───────────────────────── one eg at a time per repository ─────────────────────────
# Held only while an action changes something, so a second terminal can still look around.

LOCK = {"path": None, "depth": 0}


def process_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except (PermissionError, OSError):
        return True


def lock_is_stale(owner):
    if not owner:
        return True
    if owner.get("host") == socket.gethostname():
        return not process_alive(int(owner.get("pid", 0)))
    return time.time() - owner.get("started", 0) > 3600  # another computer (shared home on a cluster)


def acquire_lock():
    if LOCK["depth"]:  # already held by this action (e.g. undo calling reverse)
        LOCK["depth"] += 1
        return True
    common = git("rev-parse", "--git-common-dir")[1].strip()
    path = os.path.join(os.path.abspath(common), "eg.lock")
    try:  # an older gg still running in another terminal
        with open(os.path.join(os.path.abspath(common), "gg.lock")) as fh:
            if not lock_is_stale(json.load(fh)):
                note("gg (eg's old version) is changing this repository right now. Try again in a moment.", "w")
                return False
    except (OSError, ValueError):
        pass
    for _ in range(2):
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as fh:
                json.dump({"pid": os.getpid(), "host": socket.gethostname(), "started": int(time.time())}, fh)
            LOCK.update(path=path, depth=1)
            return True
        except FileExistsError:
            try:
                with open(path) as fh:
                    owner = json.load(fh)
            except (OSError, ValueError):
                owner = {}
            if not lock_is_stale(owner):
                note("Another eg is changing this repository right now. Try again in a moment.", "w")
                return False
            try:
                os.unlink(path)  # left behind by a eg that stopped: safe to take over
            except OSError:
                pass
    note("Couldn't lock the repository for this action.", "e")
    return False


def release_lock():
    if LOCK["depth"] > 1:
        LOCK["depth"] -= 1
        return
    if LOCK["depth"] == 1 and LOCK["path"]:
        try:
            os.unlink(LOCK["path"])
        except OSError:
            pass
    LOCK.update(path=None, depth=0)


def has_identity():
    return bool(git("config", "user.name")[1].strip() and git("config", "user.email")[1].strip())


def identity_scope(default):
    """Where a name and email apply: 'local' (this repository) or 'global' (all of them).
    Enter picks the default; None if cancelled."""
    out("? Use it for:", "h")
    first = ("r", "this repository only") if default == "this repository" else ("a", "all your repositories")
    second = ("a", "all your repositories") if first[0] == "r" else ("r", "this repository only")
    out(f"  {first[0]}. {first[1]} (Enter)")
    out(f"  {second[0]}. {second[1]}")
    k = choose([first, second, ("esc", "cancel")], hidden=("enter",))
    if k == "esc":
        return None
    if k == "enter":
        k = first[0]
    return "local" if k == "r" else "global"


def ensure_identity():
    if git("config", "user.name")[1].strip() and git("config", "user.email")[1].strip():
        return
    out()
    out("  First time here? git needs your name and email to label your commits.", "w")
    name = ask("Your name:")
    email = ask("Your email:", "Use your GitHub email so commits link to your profile.")
    if not name or not email or "@" not in email:
        return out("  Skipped. Commits will fail until your name and email are set.", "w", keep=True)
    # Nothing is set anywhere yet, so all repositories is the usual choice (g, then w, changes one repo later).
    scope = identity_scope("all your repositories")
    if not scope:
        return out("  Skipped. Commits will fail until your name and email are set.", "w", keep=True)
    if run("config", f"--{scope}", "user.name", name) and run("config", f"--{scope}", "user.email", email):
        ok(f"Commits {'in this repository' if scope == 'local' else 'everywhere'} will be labeled {name} <{email}>")


def startup():
    """True once we're inside a repo."""
    if git("rev-parse", "--show-toplevel")[0] == 0:
        return True
    out("This folder isn't a git repository.", "w")
    markers = [m for m in (".gitignore", ".gitattributes", ".gitmodules", ".github") if os.path.exists(m)]
    if markers:
        out(f"  It has {', '.join(markers)} but no .git folder, so it's probably a downloaded ZIP or a copy,", "d")
        out("  not a clone. git keeps all history and the GitHub link in .git.", "d")
    out("? What do you want to do?", "h")
    opts = []
    if markers:
        out("  r. Reconnect it to the original repo (keeps your files)")
        opts.append(("r", "reconnect"))
    out(f"  i. Start a new repo here ({os.path.basename(os.getcwd())})")
    out("  c. Clone a repo into a new subfolder")
    out("  f. Fork someone's GitHub project: your own copy, to contribute to it")
    k = choose(opts + [("i", "init"), ("c", "clone"), ("f", "fork"), ("q", "quit")], hidden=("esc",))
    if k == "f":
        return do_fork()
    if k == "r":
        return reconnect()
    if k == "i":
        return init_repo()
    if k == "c":
        src = ask("Repository to clone:", "A URL, or owner/repo for GitHub.")
        if not src:
            return False
        if "://" not in src and not src.startswith("git@") and src.count("/") == 1 and not os.path.exists(src):
            src = f"https://github.com/{src}.git"
        folder = src.rstrip("/").split("/")[-1].split(":")[-1]
        folder = folder[:-4] if folder.endswith(".git") else folder
        if os.path.exists(folder):
            return note(f"{folder} already exists here.", "e") or False
        if run("clone", src, folder, live=True):
            os.chdir(folder)
            ok(f"Cloned into {folder}")
            return True
    return False


def main():
    require_git_version()
    SHOW["on"] = git("config", "--global", "--get", "eg.showCommands")[1].strip() == "true"
    if len(sys.argv) > 1:
        if sys.argv[1] in ("-h", "--help", "help"):
            return print(__doc__)
        return print("Just run eg without anything after it: outside a repo it offers to start a new one, "
                     "clone one, or fork one.")
    if not startup():
        return out("  Bye.", "d")
    os.chdir(git("rev-parse", "--show-toplevel")[1].strip())
    out()
    out(f"eg · {os.path.basename(os.getcwd())}", "h")
    begin()
    migrate_from_gg()
    recover_pending_operation()
    r = Repo()
    r.refresh()
    first_run_checks(r)
    end()
    while True:
        begin()  # the status and key bar are redrawn in place each time
        notice_outside_changes(r)
        r.refresh()  # the only refresh per screen; actions refresh again only after changing something
        check_pr_state(r)  # at most every few minutes, and only with a linked pull request
        status(r)
        opts = [("c", "continue" if r.op else "commit"), ("z", "undo"), ("d", "discard"),
                ("h", "history"), ("v", "changes"), ("b", "branch"),
                ("l", "pull"), ("p", "push")] + \
               ([("r", "pull requests")] if any("github.com" in u for u in r.urls.values()) else []) + \
               [("g", "GitHub")] + \
               [("?", "help")] + ([("x", f"cancel {r.op}")] if r.op else []) \
            + [("q", "quit")]
        if r.conflicts:
            opts.insert(0, ("f", "fix conflicts"))
        nxt = suggest(r)
        if nxt:
            opts.insert(0, ("enter", "next"))
        k = choose(opts, hidden=("enter", " ", "r", "u"))  # u (bring back) still works for people used to it
        if k == "q":
            break
        end()
        if k == "enter" and nxt:
            k = nxt[0]
        if k in ("enter", " "):
            continue  # the top of the loop refreshes
        r.refresh()  # files may have changed while the screen waited for a key
        begin()  # the action's questions disappear once answered; results stay
        if k in RECORDED:
            recorded(k, r)
        else:
            ACTIONS[k](r)
        end()
    out("  Bye.", "d")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print()
        out("  Bye.", "d")
    except BrokenPipeError:  # output cut short (e.g. eg --help | head): nothing to do
        pass
    except GitStateError as e:
        out(f"  ✗ A safety step failed: {e}", "e")
        out("  eg kept its records: run eg again to check or recover.", "w")
    finally:
        release_lock()