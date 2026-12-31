# Getting files onto SourceForge (and, with send(), any SSH server), for publish.py.
#
#   - the folders: SourceForge only takes a file into a folder that already exists, so
#     ensure_folders() makes each level first (over SFTP, with your SSH key)
#   - the copy: rsync (resumes a dropped upload, skips a file that's already there) or scp
#     (always starts over). UPLOAD_TOOL in release.conf picks one; auto = rsync if you have it
#   - the progress: both tools' own progress output is turned into one plain progress bar
import os
import re
import select
import shutil
import subprocess
import sys
import tempfile
import time

HOST = "frs.sourceforge.net"
_CTL_DIR = tempfile.gettempdir()
_CTL_PATH = os.path.join(_CTL_DIR, "alch3my_sf_%r@%h:%p")
SSH_OPTS = [
    "-o", "ServerAliveInterval=30",
    "-o", "ServerAliveCountMax=6",
    "-o", "ControlMaster=auto",
    "-o", "ControlPath=" + _CTL_PATH,
    "-o", "ControlPersist=120",
    "-o", "StrictHostKeyChecking=accept-new",
]
TTY = sys.stdout.isatty()
COLOR = TTY and not os.environ.get("NO_COLOR")
R, B, DIM = ("\033[0m", "\033[1m", "\033[2m") if COLOR else ("", "", "")
TRUECOLOR = os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit")
ANSI_RE = re.compile(r"\033\[[0-9;]*m")


def _fg(rgb, c256):
    if not COLOR:
        return ""
    return "\033[38;2;%d;%d;%dm" % rgb if TRUECOLOR else "\033[38;5;%dm" % c256


def _bg(rgb, c256):
    if not COLOR:
        return ""
    return "\033[48;2;%d;%d;%dm" % rgb if TRUECOLOR else "\033[48;5;%dm" % c256


GREEN, TRACK, RED = _fg((43, 230, 140), 42), _fg((52, 58, 66), 237), _fg((255, 95, 95), 203)
TRACK_BG = _bg((52, 58, 66), 237)
EIGHTHS = " ▏▎▍▌▋▊▉"


class UploadError(Exception):
    pass


def login(user):
    """The name to log in with: SourceForge usernames are lower case."""
    return (user or "").strip().lower()


_NOISE = re.compile(r"(?i)^(connection closed\.?|couldn't read packet|subsystem request failed|"
                    r"debug\d?:|warning: permanently added)")


def reason(stderr, fallback="login failed"):
    """The line that says why: sftp ends with "Connection closed", which never does."""
    lines = [l.strip() for l in (stderr or "").splitlines() if l.strip()]
    useful = [l for l in lines if not _NOISE.match(l)]
    return (useful or lines or [fallback])[-1]


def _truncate_ansi(line, max_cols):
    """Truncate `line` to `max_cols` visible characters while preserving ANSI sequences."""
    if max_cols <= 0:
        return ""
    vis = 0
    out = []
    pos = 0
    for m in ANSI_RE.finditer(line):
        chunk = line[pos:m.start()]
        if vis + len(chunk) >= max_cols:
            out.append(chunk[:max(0, max_cols - vis)])
            out.append(R)
            return "".join(out)
        out.append(chunk)
        vis += len(chunk)
        out.append(m.group(0))
        pos = m.end()
    rem = line[pos:]
    if vis + len(rem) > max_cols:
        out.append(rem[:max(0, max_cols - vis)])
        out.append(R)
    else:
        out.append(rem)
    return "".join(out)


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return "%d %s" % (n, unit) if unit == "B" else "%.*f %s" % (2 if unit == "GB" else 1, n, unit)
        n /= 1000.0


def clock(s):
    s = int(max(s, 0))
    return "%d:%02d:%02d" % (s // 3600, s % 3600 // 60, s % 60) if s >= 3600 else "%d:%02d" % (s // 60, s % 60)


def remote_dir(project, folder):
    clean = folder.strip("/")
    base = "/home/frs/project/%s" % project
    return "%s/%s" % (base, clean) if clean else base


def branches(names, sub="", sub_names=(), pad="   "):
    """Files as branches, with a folder of its own (sub) for some of them at the end."""
    out = ["%s%s %s" % (pad, "└─" if i == len(names) - 1 and not sub_names else "├─", n) for i, n in enumerate(names)]
    if sub_names:
        out += ["%s└─ %s%s/%s" % (pad, B, sub, R)] + branches(sub_names, pad=pad + "   ")
    return out


def tree(project, folder, names, sub="", sub_names=()):
    """The folder plan, as a little tree."""
    parts = [p for p in folder.strip("/").split("/") if p]
    out = ["   %ssourceforge.net/projects/%s/files/%s" % (DIM, project, R)]
    pad = "   "
    for p in parts:
        out.append("%s└─ %s%s/%s" % (pad, B, p, R))
        pad += "   "
    return out + branches(names, sub, sub_names, pad)


def ensure_folders(user, project, folder, quiet=False):
    """Makes every level of the folder over SFTP (levels that exist are left alone).
    Returns (ok, message)."""
    if not shutil.which("sftp"):
        return False, "no sftp here"
    parts = [p for p in folder.strip("/").split("/") if p]
    if not parts:
        return True, "ready"
    base = "/home/frs/project/%s/" % project
    levels = [base + "/".join(parts[:i]) for i in range(1, len(parts) + 1)]
    batch = "".join('-mkdir "%s"\n' % l for l in levels) + 'ls -1 "%s"\n' % levels[-1]
    r = _sftp(user, batch, 120)
    if r is None:
        return False, "SourceForge didn't answer"
    if r.returncode != 0:
        return False, reason(r.stderr, "sftp failed")
    return True, "ready"


def _sftp(user, batch, timeout=60, retries=2):
    if not shutil.which("sftp"):
        return None
    last = None
    for attempt in range(retries + 1):
        try:
            last = subprocess.run(
                ["sftp", "-b", "-"] + SSH_OPTS + ["-o", "ConnectTimeout=20", "%s@%s" % (login(user), HOST)],
                input=batch,
                text=True,
                capture_output=True,
                timeout=timeout,
            )
            if last.returncode == 0:
                return last
        except subprocess.TimeoutExpired:
            last = None
        if attempt < retries:
            time.sleep(2 * (attempt + 1))
    return last


def check_login(user):
    """(ok, message): can we log in to SourceForge with this user and an SSH key?"""
    r = _sftp(user, "pwd\n", 45, retries=1)
    if r is None:
        return False, "no sftp here, or SourceForge didn't answer"
    if r.returncode != 0:
        return False, reason(r.stderr)
    return True, "ok"


def check_project(user, project):
    """(ok, message): can this user open the project's file area (is it a member)?"""
    r = _sftp(user, 'ls -1 "%s"\n' % remote_dir(project, ""), 60, retries=1)
    if r is None:
        return False, "no sftp here, or SourceForge didn't answer"
    if r.returncode != 0:
        return False, ("%s can't open the %s project's files: ask its admin to add you "
                       "(Admin > User Permissions, Release Technician)" % (user, project))
    return True, "%s can upload to %s" % (user, project)


def listing(user, project, folder):
    """{name: size} of the files in a folder, or None when it can't be listed (or isn't there)."""
    r = _sftp(user, 'ls -l "%s"\n' % remote_dir(project, folder), 90, retries=2)
    if r is None or r.returncode != 0:
        return None
    sizes = {}
    for line in r.stdout.splitlines():
        parts = line.split(None, 8)
        if len(parts) == 9 and parts[0].startswith("-") and parts[4].isdigit():
            sizes[os.path.basename(parts[8].strip())] = int(parts[4])
    return sizes


def look(user, project, folder):
    """([folders], [files], why) of a folder. why: "" when it could be seen, "new" when it isn't there."""
    r = _sftp(user, 'ls -l "%s"\n' % remote_dir(project, folder), 45, retries=0)
    if r is None:
        return [], [], "SourceForge didn't answer"
    if r.returncode != 0:
        gone = re.search(r"(?i)not found|no such file", r.stderr or "")
        return [], [], "new" if gone else reason(r.stderr, "it can't be opened")
    found = {"d": [], "-": []}
    for line in r.stdout.splitlines():
        parts = line.split(None, 8)
        if len(parts) == 9 and parts[0][0] in found:
            found[parts[0][0]].append(os.path.basename(parts[8].strip()))
    return found["d"], found["-"], ""


def find(user, project, folders, name, size):
    """The folders that have a file of this name and size, in the order given."""
    paths = {f: remote_dir(project, "%s/%s" % (f, name) if f else name) for f in folders}
    r = _sftp(user, "".join('-ls -l "%s"\n' % p for p in paths.values()), 45, retries=0)
    there = []
    for line in (r.stdout.splitlines() if r is not None else []):
        parts = line.split(None, 8)
        if len(parts) == 9 and parts[0].startswith("-") and parts[4] == str(size):
            there.append("/" + parts[8].strip().lstrip("/"))
    return [f for f, p in paths.items() if any(p.endswith(t) for t in there)]


def move(user, project, src, dst, names):
    """Moves files from one folder to another on SourceForge, without sending them again.
    Raises UploadError. What was moved before is left alone."""
    ok, why = ensure_folders(user, project, dst)
    if not ok:
        raise UploadError("couldn't make %s/ on SourceForge: %s" % (dst, why))
    old, new = listing(user, project, src) or {}, listing(user, project, dst) or {}
    todo = [n for n in names if n in old]
    lost = [n for n in names if n not in old and n not in new]
    if lost:
        raise UploadError("%s isn't in %s/ on SourceForge" % (", ".join(lost), src))
    a, b = remote_dir(project, src), remote_dir(project, dst)
    batch = "".join(('rm "%s/%s"\n' % (b, n) if n in new else "") + 'rename "%s/%s" "%s/%s"\n' % (a, n, b, n)
                    for n in todo)
    if todo:
        r = _sftp(user, batch, 120, retries=0)
        now = listing(user, project, dst) or {}
        bad = [n for n in todo if now.get(n) != old[n]]
        if bad:
            raise UploadError("SourceForge didn't move %s: %s" % (
                ", ".join(bad), reason(r.stderr, "no answer") if r is not None else "no answer"))
    _sftp(user, '-rmdir "%s"\n' % a, 60, retries=0)


def verify(user, project, folder, files):
    """Checks every file is on SourceForge at its full size. Returns a list of problems."""
    sizes = listing(user, project, folder)
    if sizes is None:
        return None
    problems = []
    for f in files:
        n, want = os.path.basename(f), os.path.getsize(f)
        if n not in sizes:
            problems.append("%s isn't there" % n)
        elif sizes[n] != want:
            problems.append("%s is %s there, should be %s" % (n, human(sizes[n]), human(want)))
    return problems


def upload(user, project, folder, files, tool="auto"):
    """Uploads files into project/folder with the Alch3myOS bar. Raises UploadError."""
    dest = "%s@%s:%s/" % (login(user), HOST, remote_dir(project, folder))
    print(" Uploading with %s to %s/%s/" % (pick_tool(tool), project, folder.strip("/")))
    send(files, dest, tool)
    problems = verify(user, project, folder, files)
    if problems is None:
        print(" %s(couldn't list the folder to double-check the sizes)%s" % (DIM, R))
    elif problems:
        raise UploadError("the upload isn't complete: " + "; ".join(problems) + ". Run upload again.")
    else:
        print(" %s✔%s Checked on SourceForge: every file is there, full size" % (GREEN, R))


def pick_tool(tool="auto"):
    if tool == "auto":
        tool = "rsync" if shutil.which("rsync") else "scp"
    if not shutil.which(tool):
        raise UploadError("%s isn't installed (set UPLOAD_TOOL=%s in release.conf, or install it)"
                          % (tool, "scp" if tool == "rsync" else "rsync"))
    return tool


def send(files, dest, tool="auto", retries=2):
    """Copies files to dest (user@host:/folder/) over SSH, one bar per file. Raises UploadError."""
    tool = pick_tool(tool)
    total, t0 = sum(os.path.getsize(f) for f in files), time.time()
    for n, f in enumerate(files, 1):
        size = os.path.getsize(f)
        bar = Bar("%d/%d" % (n, len(files)), os.path.basename(f), size)
        rc, said = 1, ""
        for attempt in range(retries + 1):
            if tool == "rsync":
                rc, said = _rsync(f, dest, bar, checksum=(attempt > 0))
            else:
                rc, said = _scp(f, dest, bar)
            if rc == 0:
                break
            if attempt < retries:
                bar.note("connection dropped (exit %d); retrying (%d/%d)..." % (rc, attempt + 1, retries))
                time.sleep(3 * (attempt + 1))
        if rc != 0:
            bar.fail()
            hint = "Run upload again: rsync picks up where it stopped." if tool == "rsync" else \
                "Run upload again (scp starts the file over; rsync would resume it)."
            raise UploadError("%s didn't upload (%s exit %d). %s%s" % (
                os.path.basename(f), tool, rc, hint, ("\n   " + said) if said else ""))
        bar.finish()
    took = max(time.time() - t0, 0.001)
    print("\n Uploaded %d file%s: %s in %s (%s/s)" % (
        len(files), "" if len(files) == 1 else "s", human(total), clock(took), human(total / took)))


class Bar:
    """A solid progress bar: Alch3myOS green on a dark track, a smooth leading edge, a spinner."""
    SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    def __init__(self, count, name, size):
        self.count, self.name, self.size = count, name, size
        self.pct, self.done, self.speed, self.eta = 0, 0, "", ""
        self.t0, self.frame, self.drawn, self.logged = time.time(), 0, False, -10
        self.cols = shutil.get_terminal_size((80, 24)).columns
        self.w = max(10, min(36, self.cols - 48))
        print("\n %s%s%s  %s%s%s  %s%s%s" % (DIM, count, R, B, name, R, DIM, human(size), R))

    def update(self, pct=None, done=None, speed=None, eta=None):
        if pct is not None:
            self.pct = max(0, min(100, pct))
        if done is not None:
            self.done = min(done, self.size)
        if speed:
            self.speed = speed
        if eta is not None:
            self.eta = eta
        if not TTY:
            if self.pct >= self.logged + 10 or (self.pct == 100 and self.logged < 100):
                self.logged = self.pct - self.pct % 10
                print("   %3d%%  %s of %s  %s%s" % (self.pct, human(self.done), human(self.size), self.speed,
                                                  ("  %s left" % self.eta) if self.eta and self.pct < 100 else ""))
            return
        self.draw()

    def _bar(self, pct, color):
        w = self.w
        exact = w * pct / 100.0
        full, part = int(exact), int((exact - int(exact)) * 8)
        if not COLOR:
            s = "█" * full + (EIGHTHS[part] if part and full < w else "")
            return s + "░" * (w - len(s))
        s = color + "█" * full
        if full < w:
            s += (TRACK_BG + color + EIGHTHS[part] + R if part else TRACK + "█") + TRACK + "█" * (w - full - 1)
        return s + R

    def draw(self, final=False, failed=False):
        if not TTY:
            return
        self.frame += 1
        cols = shutil.get_terminal_size((self.cols, 24)).columns
        if final:
            took = time.time() - self.t0
            pct = self.pct if failed else 100
            mark = RED + "✗" + R if failed else GREEN + "✔" + R
            tail = "failed" if failed else "%s in %s  %s·%s  %s/s" % (
                human(self.size), clock(took), DIM, R, human(self.size / max(took, 0.001)))
            line = "   %s  %s  %s%3d%%%s  %s" % (mark, self._bar(pct, RED if failed else GREEN), B, pct, R, tail)
        else:
            tail = "%s%s%s / %s" % (B, human(self.done), R, human(self.size))
            if self.speed:
                tail += "  %s·%s  %s" % (DIM, R, self.speed)
            if self.eta and self.pct < 100:
                tail += "  %s·%s  %s left" % (DIM, R, self.eta)
            line = "   %s%s%s  %s  %s%3d%%%s  %s" % (GREEN, self.SPIN[self.frame % len(self.SPIN)], R,
                                                  self._bar(self.pct, GREEN), B, self.pct, R, tail)
        line = _truncate_ansi(line, max(20, cols - 1))
        sys.stdout.write("\r" + line + "\033[K")
        sys.stdout.flush()
        self.drawn = True

    def tick(self):
        if TTY and self.drawn:
            self.draw()

    def finish(self):
        self.pct, self.done = 100, self.size
        if TTY:
            self.draw(final=True)
            sys.stdout.write("\n")
        else:
            if self.logged < 100:
                self.update(100, self.size)
            took = time.time() - self.t0
            print("   done: %s in %s (%s/s)" % (human(self.size), clock(took), human(self.size / max(took, 0.001))))

    def fail(self):
        if TTY and self.drawn:
            self.draw(final=True, failed=True)
            sys.stdout.write("\n")

    def note(self, line):
        """Prints a message from the tool (an error, a prompt) without breaking the bar."""
        if TTY and self.drawn:
            sys.stdout.write("\r\033[K")
            self.drawn = False
        print("   " + line)


RSYNC_LINE = re.compile(r"^\s*([\d,.]+)\s+(\d+)%\s+(\S+/s)\s+(\d+:\d\d:\d\d)")
SCP_LINE = re.compile(r"(\d+)%\s+([\d.]+\s*[KMGT]?B)\s+([\d.]+\s*[KMGT]?B/s)\s+(--:--|\d+:\d\d(?::\d\d)?)")


def _speed(s):
    m = re.match(r"([\d.,]+)\s*([kKMGT]?)B/s", s)
    return "%s %sB/s" % (m.group(1), m.group(2).upper()) if m else s


def _pump(fd, bar, parse, proc):
    """Reads the tool's output, feeds the bar, animates it between updates. Returns what else it said."""
    said, buf = [], b""
    while True:
        r, _, _ = select.select([fd], [], [], 0.08)
        if r:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                chunk = b""
            if not chunk:
                break
            buf += chunk
            parts = re.split(rb"[\r\n]", buf)
            buf = parts.pop()
            for raw in parts:
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                if not parse(line):
                    if not line.startswith(("sending incremental", "sent ", "total size")):
                        bar.note(line)
                        said.append(line)
        else:
            bar.tick()
            if proc.poll() is not None and not r:
                try:
                    rest = os.read(fd, 65536)
                except OSError:
                    rest = b""
                if not rest:
                    break
                buf += rest
    return "\n".join(said[-3:])


def _rsync(f, dest, bar, checksum=False):
    def parse(line):
        m = RSYNC_LINE.match(line)
        if not m:
            return False
        h, mi, s = (int(x) for x in m.group(4).split(":"))
        bar.update(int(m.group(2)), int(re.sub(r"[,.]", "", m.group(1))), _speed(m.group(3)), clock(h * 3600 + mi * 60 + s))
        return True

    cmd = ["rsync", "-a", "--partial", "--inplace", "--info=progress2"]
    if checksum:
        cmd.append("--checksum")
    cmd += ["-e", "ssh " + " ".join(SSH_OPTS), f, dest]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    bar.update(0, 0)
    said = _pump(p.stdout.fileno(), bar, parse, p)
    rc = p.wait()
    p.stdout.close()
    return rc, said


def _scp(f, dest, bar):
    """scp only shows progress on a terminal, so it gets a pseudo-terminal of its own."""
    import pty
    size = bar.size

    def parse(line):
        m = SCP_LINE.search(line)
        if not m:
            return False
        pct = int(m.group(1))
        bar.update(pct, size * pct // 100, _speed(m.group(3)), "" if m.group(4) == "--:--" else m.group(4))
        return True

    master, slave = pty.openpty()
    p = subprocess.Popen(["scp"] + SSH_OPTS + [f, dest], stdin=slave, stdout=slave, stderr=slave, close_fds=True)
    os.close(slave)
    bar.update(0, 0)
    said = _pump(master, bar, parse, p)
    os.close(master)
    return p.wait(), said
