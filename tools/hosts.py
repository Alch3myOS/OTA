# Where a build's files go. Every maintainer picks one per phone (`upload --setup`):
#
#   sourceforge   the Alch3myOS SourceForge project: SF_USER + your SSH key on SourceForge
#   rclone        Google Drive, OneDrive, Dropbox, MEGA, pCloud, Backblaze... any rclone remote
#   server        your own server: copied over SSH (rsync/scp), downloaded from its web address
#   manual        you upload the files yourself and paste the links
#
# Settings (yours, in ~/.config/alch3my/release.conf; KEY_<device> wins over KEY):
#   UPLOAD_HOST=sourceforge|rclone|server|manual
#   SF_USER=you                       SF_PATH={device}/{version}       (SF_PROJECT is in tools/release.conf)
#     SourceForge is one project for every phone, so a folder without {device} is taken as one inside
#     the phone's own. Start it with / to mean the project's home instead.
#   RCLONE_REMOTE=gdrive:             RCLONE_PATH=Alch3myOS/{device}/{version}
#   SERVER_DEST=you@host:/srv/files/{device}/{version}
#   SERVER_URL=https://files.example.com/{device}/{version}
# IMGS_FOLDER in tools/release.conf: the folder inside it that separate .img files go in.
import json
import os
import re
import shutil
import subprocess
import urllib.parse

import sfupload

NAMES = {"sourceforge": "SourceForge", "rclone": "rclone (Google Drive, OneDrive, Dropbox, MEGA...)",
         "server": "Your own server (SSH)", "manual": "By hand (paste the links)"}
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20"] + sfupload.SSH_OPTS


class HostError(Exception):
    pass


def conf_for(conf, key, device):
    return conf.get("%s_%s" % (key, device), conf.get(key, ""))


def host_of(conf, device):
    h = (conf_for(conf, "UPLOAD_HOST", device) or "").lower()
    return h if h in NAMES else "sourceforge"


def fill(tpl, device, version):
    return (tpl or "").replace("{device}", device).replace("{version}", version or "")


def in_phone(tpl, device):
    """A SourceForge folder, inside the phone's own one: "1.2" is "{device}/1.2". One that starts with /
    is left alone: that's counted from the project's home."""
    parts = [p.strip() for p in (tpl or "").split("/") if p.strip()]
    if (tpl or "").startswith("/") and parts:
        return "/" + "/".join(parts)
    parts = ["{device}" if p.lower() == device else p for p in parts]
    if not any("{device}" in p for p in parts):
        parts.insert(0, "{device}")
    return "/".join(parts)


def usual(conf, device):
    """The folder this phone's files go in when nothing else was picked, as a template. A version in the
    SourceForge setting stands for each build's own: "1.1" doesn't keep 1.2 in it."""
    h = host_of(conf, device)
    if h == "sourceforge":
        saved = "/".join("{version}" if re.match(r"\s*\d+(\.\d+)+\s*$", p) else p for p in conf_for(conf, "SF_PATH", device).split("/"))
        return in_phone(saved or "{device}/{version}", device)
    if h == "rclone":
        return conf_for(conf, "RCLONE_PATH", device) or "Alch3myOS/{device}/{version}"
    return conf_for(conf, "SERVER_DEST", device) if h == "server" else ""


def where(conf, device, version, override=None):
    """The folder the files go in, for this phone's host (the template filled in)."""
    h = host_of(conf, device)
    if h == "sourceforge":
        return fill(in_phone(override, device) if override else usual(conf, device), device, version).strip("/")
    if h == "rclone":
        return fill(override or usual(conf, device), device, version).rstrip("/")
    if h == "server":
        return fill(override or usual(conf, device), device, version).rstrip("/")
    return ""


def exactly(conf, device, folder):
    """A folder where() already filled in, as an override that where() leaves as it is."""
    return "/" + folder if host_of(conf, device) == "sourceforge" and folder else folder


def outside(conf, device, folder):
    """Is this SourceForge folder somewhere else than in the phone's own?"""
    return host_of(conf, device) == "sourceforge" and device not in folder.lower().split("/")


def home(conf, device, folder):
    """The folder to look around in for this phone: its own one, or the one above the files."""
    parts = folder.split("/")
    for i, p in enumerate(parts[:-1]):
        if p.lower() == device:
            return "/".join(parts[:i + 1])
    if parts[-1].lower() == device or len(parts) == 1:
        return folder
    return "/".join(parts[:-1])


def as_template(conf, device, version, folder):
    """A folder with this phone and version in it, the way the settings write it."""
    parts = ["{device}" if p.lower() == device else p for p in folder.split("/")]
    if version:
        parts = [re.sub(r"(?<![\d.])%s(?!\.?\d)" % re.escape(version), "{version}", p) for p in parts]
    return ("/" if outside(conf, device, folder) else "") + "/".join(parts)


def typed(conf, device, version, folder, text):
    """What someone typed as a template: a folder in the phone's own one, or with a / in front, one from
    the top. folder: where the files go now."""
    h, text = host_of(conf, device), text.strip()
    parts = [p.strip() for p in text.split("/") if p.strip()]
    if h == "server" and re.match(r"[^/]+@?[^/]*:", text):
        return text.rstrip("/")
    if text.startswith("/"):
        return {"sourceforge": "/", "server": folder.split(":", 1)[0] + ":/"}.get(h, "") + "/".join(parts)
    base = "{device}" if outside(conf, device, folder) else as_template(conf, device, version, home(conf, device, folder))
    top = fill(base, device, version).lower().split("/")
    if fill("/".join(parts), device, version).lower().split("/")[:len(top)] == top:
        parts = parts[len(top):]
    elif parts and parts[0].lower() in (device, "{device}") and top[-1] == device:
        parts = parts[1:]
    return "/".join([base] + parts)


def under(folder, sub):
    return "%s/%s" % (folder.rstrip("/"), sub) if sub else folder


def imgs_folder(conf, device, version, override=None):
    """The folder the separate .img files get inside the phone's (IMGS_FOLDER). "" = next to the ROM."""
    if host_of(conf, device) == "manual":
        return ""
    name = fill(conf_for(conf, "IMGS_FOLDER", device) if override is None else override, device, version)
    return re.sub(r"[^\w.+-]+", "-", name.strip().strip("/")).strip("-.")


def template_key(conf, device):
    """The setting that holds this host's folder template (what `f) another folder` changes)."""
    return {"sourceforge": "SF_PATH", "rclone": "RCLONE_PATH", "server": "SERVER_DEST"}.get(host_of(conf, device))


def describe(conf, device, version, folder):
    """One line: where this phone's files go."""
    h = host_of(conf, device)
    if h == "sourceforge":
        return "sourceforge.net/projects/%s/files/%s/" % (conf.get("SF_PROJECT", "?"), folder)
    if h == "rclone":
        return "%s%s/" % (remote(conf, device), folder)
    if h == "server":
        return "%s/  (downloads from %s/)" % (folder, server_url(conf, device, version, folder))
    return "wherever you upload them (you paste the links)"


def remote(conf, device):
    r = conf_for(conf, "RCLONE_REMOTE", device)
    return r if r.endswith(":") or not r else r + ":"


def server_url(conf, device, version, folder=None):
    """The web address of a folder on your server: SERVER_URL, or the one next to it when the files go
    to another folder than SERVER_DEST says."""
    dest, url = conf_for(conf, "SERVER_DEST", device), conf_for(conf, "SERVER_URL", device)
    mine, web = fill(dest, device, version).rstrip("/"), fill(url, device, version).rstrip("/")
    if not web or not folder or folder == mine:
        return web
    if folder.startswith(mine + "/"):
        return web + folder[len(mine):]
    a, b = (t[:t.index("{")].rpartition("/")[0] if "{" in t else t.rstrip("/") for t in (dest, url))
    if folder.startswith(a + "/") and dest[len(a):].strip("/") == url[len(b):].strip("/"):
        return b + folder[len(a):]
    return web


def sf_hint(why):
    """What to do about a SourceForge login that failed, from what ssh said."""
    w = why.lower()
    if "permission denied" in w or "publickey" in w:
        return ("SourceForge didn't take any key this computer offered. Check: SF_USER is your "
                "SourceForge username; the key on SourceForge > Account > SSH Settings is this "
                "computer's (cat ~/.ssh/id_ed25519.pub or id_rsa.pub); a key with a passphrase "
                "needs `ssh-add` first, since uploads can't type it; a key added in the last few "
                "minutes may not work yet")
    if "host key" in w:
        return ("SourceForge's host key changed or can't be checked: "
                "ssh-keygen -R frs.sourceforge.net, then run this again")
    if "could not resolve" in w or "timed out" in w or "unreachable" in w or "refused" in w:
        return "this computer can't reach frs.sourceforge.net right now (network or firewall)"
    return ("see the whole answer with: echo pwd | sftp -v -b - USER@frs.sourceforge.net, "
            "and check your key is on SourceForge > Account > SSH Settings")


def check(conf, device):
    """(ok, message): can this phone's files be uploaded right now?"""
    h = host_of(conf, device)
    if h == "sourceforge":
        user = conf_for(conf, "SF_USER", device)
        if not user:
            return False, "no SourceForge username (SF_USER)"
        if "@" in user:
            return False, ("SF_USER is %s, an email address: it needs your SourceForge username "
                           "(sourceforge.net > your avatar > Account). Fix it with: upload --setup" % user)
        ok, why = sfupload.check_login(user)
        if ok:
            return True, "SourceForge login works (%s)" % sfupload.login(user)
        return False, "SourceForge login failed for %s: %s. %s" % (sfupload.login(user), why.rstrip("."), sf_hint(why))
    if h == "rclone":
        if not shutil.which("rclone"):
            return False, "rclone isn't installed: https://rclone.org/install/ (or: sudo apt install rclone)"
        r = remote(conf, device)
        if not r:
            return False, "no rclone remote set (RCLONE_REMOTE)"
        try:
            p = subprocess.run(["rclone", "lsd", r, "--max-depth", "1"], capture_output=True, text=True, timeout=90)
        except subprocess.TimeoutExpired:
            return False, "%s didn't answer" % r
        if p.returncode != 0:
            return False, "rclone can't open %s: %s. Fix it with: rclone config reconnect %s" % (
                r, (p.stderr.strip().splitlines() or ["?"])[-1], r)
        if can_link(r) is False:
            return False, ("%s can't make public download links, so phones couldn't download from it. Pick a "
                           "remote that can (Google Drive, OneDrive, Dropbox, MEGA, pCloud...)" % r)
        return True, "rclone can reach %s" % r
    if h == "server":
        dest = conf_for(conf, "SERVER_DEST", device)
        if ":" not in dest or not conf_for(conf, "SERVER_URL", device):
            return False, "SERVER_DEST (you@host:/folder) and SERVER_URL (its web address) are both needed"
        host = dest.split(":", 1)[0]
        try:
            p = subprocess.run(SSH + [host, "true"], capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            return False, "%s didn't answer" % host
        return (True, "SSH login works (%s)" % host) if p.returncode == 0 else \
            (False, "can't log in to %s without a password: %s. Set up an SSH key: ssh-copy-id %s"
             % (host, (p.stderr.strip().splitlines() or ["?"])[-1], host))
    return True, "you upload by hand and paste the links"


def upload(conf, device, folder, files):
    """Uploads files for this phone. Raises HostError."""
    h = host_of(conf, device)
    try:
        if h == "sourceforge":
            user = conf_for(conf, "SF_USER", device)
            if not user or not conf.get("SF_PROJECT"):
                raise HostError("uploading to SourceForge needs SF_USER and SF_PROJECT (`upload --setup`)")
            proj = conf["SF_PROJECT"]
            print(" Making sure %s/%s exists on SourceForge ..." % (proj, folder))
            ok, why = sfupload.ensure_folders(user, proj, folder)
            if not ok:
                print(" Couldn't check the folder: %s. If the upload fails, make it in the browser:\n"
                      "   sourceforge.net/projects/%s/files/ -> Add Folder: %s" % (why, proj, " then ".join(folder.split("/"))))
            sfupload.upload(user, proj, folder, files, conf.get("UPLOAD_TOOL", "auto").lower())
        elif h == "server":
            host, path = folder.split(":", 1)
            subprocess.run(SSH + [host, "mkdir -p %s" % shquote(path)], check=False, timeout=60)
            print(" Uploading to %s" % folder)
            sfupload.send(files, folder.rstrip("/") + "/", conf.get("UPLOAD_TOOL", "auto").lower())
            bad = []
            for f in files:
                p = subprocess.run(SSH + [host, "stat -c %%s %s" % shquote(path.rstrip("/") + "/" + os.path.basename(f))],
                                   capture_output=True, text=True, timeout=60)
                if p.returncode == 0 and p.stdout.strip().isdigit() and int(p.stdout) != os.path.getsize(f):
                    bad.append(os.path.basename(f))
            if bad:
                raise HostError("not complete on the server: %s. Run upload again." % ", ".join(bad))
        elif h == "rclone":
            rclone_upload(remote(conf, device) + folder, files)
        else:
            print(" Upload these yourself, then paste their links when asked:")
            for f in files:
                print("   %s  (%s)" % (f, sfupload.human(os.path.getsize(f))))
    except sfupload.UploadError as e:
        raise HostError(str(e))


def find_rom(conf, device, version, folder, rom):
    """Another folder on SourceForge that has this ROM zip already, all of it: usually where it landed
    before the folder was right. None when there's none (or on another host)."""
    if host_of(conf, device) != "sourceforge":
        return None
    others = ["", device, version, "%s/%s" % (device, version), conf_for(conf, "SF_PATH", device), usual(conf, device)]
    others = [fill(o, device, version).strip("/") for o in others]
    there = sfupload.find(conf_for(conf, "SF_USER", device), conf.get("SF_PROJECT", ""),
                          [folder] + [o for o in dict.fromkeys(others) if o != folder],
                          os.path.basename(rom), os.path.getsize(rom))
    return None if not there or folder in there else there[0]


def look(conf, device, folder):
    """What's in a folder on this phone's host: ([folders], [files], why). why: "" when it could be
    seen, "new" when the folder isn't there yet."""
    h = host_of(conf, device)
    try:
        if h == "sourceforge":
            return sfupload.look(conf_for(conf, "SF_USER", device), conf.get("SF_PROJECT", ""), folder)
        if h == "rclone":
            p = subprocess.run(["rclone", "lsf", remote(conf, device) + folder], capture_output=True, text=True, timeout=60)
            gone = p.returncode == 3
        elif h == "server":
            host, path = folder.split(":", 1)
            p = subprocess.run(SSH + [host, "[ -d %s ] || exit 44; ls -1p %s" % ((shquote(path or "."),) * 2)],
                               capture_output=True, text=True, timeout=60)
            gone = p.returncode == 44
        else:
            return [], [], "you upload by hand"
    except (subprocess.TimeoutExpired, OSError):
        return [], [], "%s didn't answer" % NAMES[h].split(" (")[0]
    if p.returncode != 0:
        return [], [], "new" if gone else (p.stderr.strip().splitlines() or ["it can't be opened"])[-1]
    names = [n for n in p.stdout.splitlines() if n]
    return [n[:-1] for n in names if n.endswith("/")], [n for n in names if not n.endswith("/")], ""


TESTING, PULLED = "testing", "pulled-back"


def move(conf, device, src, dst, names):
    """Moves files on this phone's host from one folder to another, without sending them again.
    Raises HostError when it can't."""
    h = host_of(conf, device)
    try:
        if h == "sourceforge":
            user = conf_for(conf, "SF_USER", device)
            if not user or not conf.get("SF_PROJECT"):
                raise HostError("no SourceForge login (`upload --setup`)")
            sfupload.move(user, conf["SF_PROJECT"], src.strip("/"), dst.strip("/"), names)
        elif h == "server":
            host, a = src.split(":", 1)
            b = dst.split(":", 1)[1]
            cmd = "set -e; mkdir -p %s; " % shquote(b) + "".join(
                "if [ -e %s ]; then mv -f %s %s; else [ -e %s ]; fi; " % (
                    shquote(a + "/" + n), shquote(a + "/" + n), shquote(b + "/" + n), shquote(b + "/" + n)) for n in names)
            p = subprocess.run(SSH + [host, cmd + "rmdir %s 2>/dev/null || true" % shquote(a)],
                               capture_output=True, text=True, timeout=120)
            if p.returncode != 0:
                raise HostError("couldn't move them on %s: %s" % (host, (p.stderr.strip().splitlines() or ["?"])[-1]))
        elif h == "rclone":
            r = remote(conf, device)
            there = subprocess.run(["rclone", "lsf", r + dst, "--files-only"], capture_output=True, text=True,
                                   timeout=120).stdout.splitlines()
            for n in names:
                p = subprocess.run(["rclone", "moveto", "%s%s/%s" % (r, src, n), "%s%s/%s" % (r, dst, n)],
                                   capture_output=True, text=True, timeout=600)
                if p.returncode != 0 and n not in there:
                    raise HostError("couldn't move %s on %s: %s" % (n, r, (p.stderr.strip().splitlines() or ["?"])[-1]))
            subprocess.run(["rclone", "rmdir", r + src], capture_output=True, text=True, timeout=60)
    except sfupload.UploadError as e:
        raise HostError(str(e))
    except subprocess.TimeoutExpired:
        raise HostError("%s didn't answer" % NAMES[h].split(" (")[0])


def shquote(s):
    return "'" + s.replace("'", "'\\''") + "'"


RCLONE_STATS = re.compile(r"([\d.]+\s*\w*B)\s*/\s*([\d.]+\s*\w*B),\s*(\d+)%,\s*([\d.]+\s*\w*B/s)(?:,\s*ETA\s*(\S+))?")


def rclone_upload(dest, files):
    if not shutil.which("rclone"):
        raise HostError("rclone isn't installed: https://rclone.org/install/")
    print(" Uploading with rclone to %s/" % dest)
    for n, f in enumerate(files, 1):
        size = os.path.getsize(f)
        bar = sfupload.Bar("%d/%d" % (n, len(files)), os.path.basename(f), size)

        def parse(line):
            m = RCLONE_STATS.search(line)
            if not m:
                return any(w in line for w in ("Transferred:", "Elapsed time:", "Checks:", "Transferring:"))
            pct = int(m.group(3))
            bar.update(pct, size * pct // 100, m.group(4), (m.group(5) or "").strip("-"))
            return True

        cmd = ["rclone", "copyto", f, "%s/%s" % (dest, os.path.basename(f)), "--stats", "1s", "--stats-one-line",
               "--stats-log-level", "NOTICE", "--retries", "3", "--low-level-retries", "10"]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        bar.update(0, 0)
        said = sfupload._pump(p.stdout.fileno(), bar, parse, p)
        rc = p.wait()
        p.stdout.close()
        if rc != 0:
            bar.fail()
            raise HostError("%s didn't upload (rclone exit %d). Run upload again.%s" % (
                os.path.basename(f), rc, ("\n   " + said) if said else ""))
        bar.finish()
    p = subprocess.run(["rclone", "lsjson", dest, "--files-only"], capture_output=True, text=True, timeout=120)
    try:
        there = {x["Name"]: x["Size"] for x in json.loads(p.stdout or "[]")}
    except ValueError:
        there = None
    if there is not None:
        bad = [os.path.basename(f) for f in files if there.get(os.path.basename(f)) not in (os.path.getsize(f), -1)]
        if bad:
            raise HostError("not complete on %s: %s. Run upload again." % (dest, ", ".join(bad)))
        print(" %s✔%s Checked: every file is there, full size" % (sfupload.GREEN, sfupload.R))


def link(conf, device, version, folder, filename, planned=False):
    """The download link for a file that's been uploaded (planned: before it's uploaded, a preview)."""
    h = host_of(conf, device)
    if h == "sourceforge":
        proj = conf.get("SF_PROJECT")
        if not proj:
            raise HostError("no download link: set SF_PROJECT in release.conf, or pass --url")
        return "https://sourceforge.net/projects/%s/files/%s/%s/download" % (proj, folder, filename)
    if h == "server":
        base = server_url(conf, device, version, folder)
        if not base:
            raise HostError("SERVER_URL isn't set, so there's no download link")
        return "%s/%s" % (base, urllib.parse.quote(filename))
    if h == "rclone":
        if planned:
            return "https://(made by rclone after the upload)/%s" % filename
        target = "%s%s/%s" % (remote(conf, device), folder, filename)
        try:
            p = subprocess.run(["rclone", "link", target], capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            p = None
        url = (p.stdout.strip().splitlines() or [""])[-1] if p and p.returncode == 0 else ""
        if not url.startswith("http"):
            raise HostError("rclone couldn't make a public link for %s%s. Some remotes can't share links; "
                            "pass --url, or pick another host with `upload --setup`" % (
                                target, (": " + (p.stderr.strip().splitlines() or [""])[-1]) if p else ""))
        return direct(url)
    key = "_LINK_" + filename
    if conf.get(key):
        return conf[key]
    if planned:
        return "https://(the link you paste)/%s" % filename
    raise HostError("%s is uploaded by hand: pass its link with --url (or --boot-url)" % filename)


def folder_link(conf, device, version, folder, sub=""):
    """A web page listing the folder's files (or its folder sub's), where the host has one (else "")."""
    h = host_of(conf, device)
    if h == "sourceforge" and conf.get("SF_PROJECT"):
        return "https://sourceforge.net/projects/%s/files/%s/" % (conf["SF_PROJECT"], under(folder.strip("/"), sub))
    if h == "server":
        base = server_url(conf, device, version, folder)
        return under(base, sub) + "/" if base else ""
    return ""


def direct(url):
    """A share link as a link that downloads the file itself: the phone's Updater can't click through
    Google Drive's "can't scan this file for viruses" page."""
    m = re.search(r"drive\.google\.com/(?:open\?id=|file/d/|uc\?(?:[^#]*&)?id=)([\w-]+)", url)
    if m:
        return "https://drive.usercontent.google.com/download?id=%s&export=download&confirm=t" % m.group(1)
    if "dropbox.com/" in url:
        return re.sub(r"([?&])dl=0", r"\1dl=1", url) if "dl=0" in url else url + ("&" if "?" in url else "?") + "dl=1"
    return url


def can_link(r):
    """Can this rclone remote make public links? None when rclone won't say."""
    try:
        p = subprocess.run(["rclone", "backend", "features", r], capture_output=True, text=True, timeout=60)
        return bool(json.loads(p.stdout).get("Features", {}).get("PublicLink"))
    except (subprocess.TimeoutExpired, ValueError, OSError):
        return None


def remotes():
    """The rclone remotes set up on this computer."""
    if not shutil.which("rclone"):
        return []
    try:
        p = subprocess.run(["rclone", "listremotes"], capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        return []
    return [l.strip() for l in p.stdout.splitlines() if l.strip().endswith(":")]
