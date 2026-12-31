#!/usr/bin/env python3
# Alch3myOS release publisher: one ROM zip in, everything the Updater needs out.
#
#   upload [phone]             one screen with everything filled in: Enter releases it
#   upload --yes [phone]       the same with no questions (checks first)
#   upload --testers [phone]   only for your testers; then upload --public
#   upload undo [phone]        pull a release back (again: put it back)
#   upload verify [phone]      is it really out? download, Updater, website, Telegram
#   upload status              every phone: which version, how old, whose
#   upload add [codename]      a new phone
#   upload check | test        show the Telegram post, or send it to your test group
#   upload --setup             first time: where your files go, Telegram, git (any time again)
#   upload help                this list
#   python3 tools/publish.py ROM.zip [options]   no questions, for scripts
#
# It:
#   1. reads the zip (device, version, build type from the name; the build's own timestamp
#      from META-INF/com/android/metadata), hashes it (md5, sha256) and sizes it
#   2. optionally uploads it (--upload) where you chose for that phone: SourceForge, Google Drive or
#      any rclone remote, your own server, or by hand (tools/hosts.py; `upload --setup`)
#   3. writes builds/gapps/<device>.json in exactly the format packages/apps/Updater reads
#      (every field it requires, valid JSON, newest build first)
#   4. adds the phone's own changes to changelogs/<device>.txt, when there are any
#   5. optionally commits and pushes this repo        (--commit, --push)
#   6. optionally posts the release to Telegram        (--post; tools/telegram.py, telegram/)
#
# What goes where in this repo:
#   builds/<variant>/<device>.json   the build the Updater offers (and the website lists)
#   changelogs/source.txt            what changed for every phone. Only the project leads write it;
#                                    upload reads it and never changes it
#   changelogs/<device>.txt          what that phone's Updater shows: only that phone's changes
#   instructions/<device>.md         install steps: the website's Downloads page
#   A release without changes of its own, or without new install steps, leaves those files alone.
#
# Options:
#   --device NAME          if it can't be told from the file name
#   --variant gapps|vanilla  which builds/ folder (default gapps)
#   --url URL              download link to publish (default: the link from where it was uploaded)
#   --boot-url URL         the boot images zip's link (when you uploaded it yourself)
#   --upload               upload first, where `upload --setup` says for this phone
#   --post                 post the release to Telegram after the commit/push
#   --extra FILE           also upload this file next to the zip; repeatable
#   --boot-zip FILE        the boot images zip: uploaded, and linked in the JSON ("recovery")
#   --imgs-mode MODE       how it goes up: zip, extract (each .img) or both (IMGS_UPLOAD_MODE)
#   --where FOLDER         the folder for this build on its host (default from your settings, e.g. {device}/{version}).
#                          On SourceForge it's inside the phone's own, unless it starts with /
#   --changelog FILE       this phone's changes (a "Source changes:" part in it is left out)
#   --changelog-text TEXT  same, inline
#   --device-notes FILE    the same as --changelog
#   --instructions FILE    install instructions (Markdown)
#   --keep N               how many builds to keep in the JSON (default 1: the Updater shows the newest)
#   --conf FILE            settings (default tools/release.conf)
#   --commit / --push      git commit / commit + push this repo
#   --check                only validate every builds/*/*.json against the Updater's rules
#   --doctor               check the whole release setup, change nothing
#   --pr                   push the committed release, or open a pull request from your fork
#   --reupload / --repost  upload / post again, although this build already was (checkpoints)
#   --git-changelog SRC    no --changelog given? this phone's changes from the last CHANGELOG_DAYS (4)
#                          days of commits in the source tree SRC (--days N for another number)
#   --target-dir DIR       the device tree (e.g. device/google/grizzly): device, kernel and vendor
#                          repos only count toward the changelog when this device uses them
#   --out DIR              write the results to DIR instead of this repo (no commit, no push):
#                          DIR/<device>.json (= builds/<variant>/<device>.json), DIR/<device>-changelog.txt
#                          (= changelogs/<device>.txt, new entry on top), DIR/<device>-notes.txt (just this build) and
#                          DIR/<device>-git-changelog.txt (every commit, by repo).
#                          The ROM build runs this for you at the end of `m bacon`.
import argparse
import datetime
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sfupload  # noqa: E402
import payload  # noqa: E402
import hosts  # noqa: E402
import telegram as tgpost  # noqa: E402
import changelog  # noqa: E402
from changelog import DEVICE, clean_lines, device_part, entries, head_for, head_info, \
    put_entry, source_blocks  # noqa: E402

if __name__ == "__main__":
    sys.modules["publish"] = sys.modules["__main__"]

HERE = os.path.dirname(os.path.abspath(__file__))
C = {"b": "\033[1m", "d": "\033[2m", "g": "\033[38;5;48m", "c": "\033[38;5;51m",
     "m": "\033[38;5;207m", "y": "\033[38;5;221m", "r": "\033[38;5;203m", "0": "\033[0m"}
if not sys.stdout.isatty() or os.environ.get("NO_COLOR"):
    C = dict.fromkeys(C, "")
REPO = os.path.dirname(HERE)

REQUIRED = {"timestamp": int, "filename": str, "size": int, "download": str, "version": str}
REQUIRED_FULL = dict(REQUIRED, md5=str, maintainer=str, buildtype=str, forum=str, telegram=str, recovery=str, paypal=str)
LINK_KEYS = ["telegram", "forum", "paypal"]
WHOLE_LINK = re.compile(r"(https?|tg)://\S+$")
LINK_LABELS = {"telegram": "Telegram group", "forum": "Forum / XDA thread", "paypal": "Donations (PayPal)"}
NAME_RE = re.compile(r"^(?P<rom>[A-Za-z0-9]+)-(?P<version>\d+\.\d+(?:\.\d+)?)-(?P<device>[a-z0-9_]+)-"
                     r"(?P<type>[A-Za-z0-9]+)-(?P<date>\d{8})(?:-\d{4,6})?\.zip$")


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def utc(ts):
    """A unix time as an aware UTC datetime (utcfromtimestamp() is deprecated since Python 3.12)."""
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc)


class Fail(Exception):
    pass


def load_conf(path):
    conf = {}
    if os.path.isfile(path):
        for line in read(path).splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            conf[k.strip()] = v.strip().strip('"').strip("'")
    if os.path.abspath(path) == os.path.abspath(os.path.join(HERE, "release.conf")):
        local = os.path.expanduser("~/.config/alch3my/release.conf")
        if os.path.isfile(local) and local != os.path.abspath(path):
            conf.update(load_conf(local))
    return conf


def conf_for(conf, key, device):
    """KEY_<device> wins over KEY, so one file can hold per-device maintainers/links."""
    return conf.get("%s_%s" % (key, device), conf.get(key, ""))


def zip_info(path, hashes=False):
    name = os.path.basename(path)
    m = NAME_RE.match(name)
    info = {"filename": name, "size": os.path.getsize(path)}
    if m:
        info.update(version=m.group("version"), device=m.group("device"),
                    buildtype=m.group("type").upper())
    if hashes:
        md5, sha = hashlib.md5(), hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(8 << 20), b""):
                md5.update(chunk)
                sha.update(chunk)
        info["md5"], info["sha256"] = md5.hexdigest(), sha.hexdigest()
    try:
        with zipfile.ZipFile(path) as z:
            meta = z.read("META-INF/com/android/metadata").decode("utf-8", "replace")
        props = dict(l.split("=", 1) for l in meta.splitlines() if "=" in l)
        if props.get("post-timestamp", "").isdigit():
            info["timestamp"] = int(props["post-timestamp"])
        if not info.get("device") and props.get("pre-device"):
            info["device"] = props["pre-device"].split(",")[0]
    except (KeyError, zipfile.BadZipFile):
        pass
    if "timestamp" not in info:
        info["timestamp"] = int(os.path.getmtime(path))
        print(" NOTE: no post-timestamp in the zip; using the file's time. Check it's the build time.")
    return info


def zip_timestamp(path):
    """The build time recorded in the OTA zip (cheap: no hashing)."""
    try:
        with zipfile.ZipFile(path) as z:
            meta = z.read("META-INF/com/android/metadata").decode("utf-8", "replace")
        for l in meta.splitlines():
            if l.startswith("post-timestamp=") and l.split("=", 1)[1].strip().isdigit():
                return int(l.split("=", 1)[1])
    except (KeyError, zipfile.BadZipFile, OSError):
        pass
    return int(os.path.getmtime(path))


def announcement(conf, items, src_l):
    """A post for Telegram and the like. items: [(device, entry, device change lines)]."""
    site = (conf.get("WEBSITE") or "https://alch3myos.github.io").rstrip("/")
    names = [(d, device_facts(d)["model"], e, dl) for d, e, dl in items]
    version = items[0][1]["version"]
    if len(names) == 1:
        d, model, e, dl = names[0]
        lines = ["Alch3myOS %s for the %s (%s) is out!" % (version, model, d), "",
                 "Download: %s" % e["download"]]
        if e.get("recovery"):
            lines.append("IMGs: %s" % e["recovery"])
        lines += ["Flashing instructions: %s/install.html?device=%s" % (site, d),
                  "Source changelog: %s/changelog.html?view=source" % site,
                  "Device changelog: %s/changelog.html?device=%s" % (site, d), ""]
        if src_l:
            lines += ["Source changes:"] + src_l + [""]
        if dl:
            lines += ["Device changes:"] + dl + [""]
        lines += ["Already on Alch3myOS? Settings > System > Updater.", "Maintained by %s" % e["maintainer"]]
    else:
        lines = ["Alch3myOS %s is out for the %s!" % (version, ", ".join(m for _, m, _, _ in names[:-1])
                                                       + " and " + names[-1][1]), ""]
        for d, model, e, _ in names:
            lines += ["%s (%s), maintained by %s" % (model, d, e["maintainer"]),
                      "Download: %s" % e["download"]]
            if e.get("recovery"):
                lines.append("IMGs: %s" % e["recovery"])
            lines += ["Flashing instructions: %s/install.html?device=%s" % (site, d), ""]
        if src_l:
            lines += ["Source changes:"] + src_l + [""]
        devs = [(m, dl) for _, m, _, dl in names if dl]
        if devs:
            lines.append("Device changes:")
            for m, dl in devs:
                lines += ["%s:" % m] + dl
            lines.append("")
        lines += ["Changelog: %s/changelog.html" % site, "Already on Alch3myOS? Settings > System > Updater."]
    text = "\n".join(lines) + "\n"
    if len(text) > 4000:
        keep = [l for l in lines if not l.startswith(("•", "-"))]
        text = "\n".join(l for l in keep if l not in ("Source changes:", "Device changes:")
                         and not (l.endswith(":") and not l.startswith("http"))) + "\n"
        text += "Full changes: %s/changelog.html\n" % site
    return text


human, clock = sfupload.human, sfupload.clock



RELEASE_STATE_DIR = os.path.expanduser("~/.config/alch3my/release_state")


def release_key(info):
    """A build's checkpoint name: its zip's name, size and build time (cheap, so the menu and
    publish.py agree without hashing the zip)."""
    raw = "%s-%d-%d" % (info["filename"], info["size"], info["timestamp"])
    return re.sub(r"[^A-Za-z0-9._-]", "_", raw)


def release_key_for(rom):
    return release_key({"filename": os.path.basename(rom), "size": os.path.getsize(rom),
                        "timestamp": zip_timestamp(rom)})


def _checkpoint_path(key):
    return os.path.join(RELEASE_STATE_DIR, "%s.json" % key)


def load_checkpoint(key):
    if not key:
        return {}
    try:
        with open(_checkpoint_path(key), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_checkpoint(key, data):
    if not key:
        return
    os.makedirs(RELEASE_STATE_DIR, exist_ok=True)
    p = _checkpoint_path(key)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(p + ".tmp", p)


def mark_checkpoint(key, step, value):
    cp = load_checkpoint(key)
    cp[step] = value
    save_checkpoint(key, cp)


def generate_website_instructions(rom_path, device, version, imgs_mode="zip", extra_notes="",
                                  conf=None, boot_name=None):
    """The flashing steps for the website (instructions/<device>.md): the standard ones, with the
    partition images this ROM zip's payload really has, how the IMGs were uploaded, and an
    optional note for this phone (INSTALL_NOTE_<device> in release.conf)."""
    rom = os.path.basename(rom_path) if rom_path else "Alch3myOS-%s-%s-OFFICIAL.zip" % (version, device)
    text = standard_instructions(device, version, rom, boot_name, conf, rom_path=rom_path, imgs_mode=imgs_mode)
    if extra_notes and extra_notes.strip():
        text = text.rstrip("\n") + "\n\n## Notes for the %s\n\n%s\n" % (
            device_facts(device)["model"], extra_notes.strip())
    return text


IMGS_MODES = ("zip", "extract", "both")


def sf_readme_on(conf):
    """SF_UPLOAD_README=yes: the flashing steps also go up as README.md, which SourceForge shows
    under the folder's files. Default no: they live on the website only."""
    return (conf.get("SF_UPLOAD_README") or "no").strip().lower() in ("yes", "y", "1", "true")


def _alch3my_exclude_sf_readme(items):
    """Strip README.md / instructions markdown from SourceForge upload lists."""
    cleaned = []
    for item in items:
        name = Path(item).name.lower() if isinstance(item, (str, Path)) else str(item).lower()
        if name == "readme.md":
            continue
        cleaned.append(item)
    return cleaned


def _imgs_mode(value):
    v = (value or "").strip().lower()
    return {"zip": "zip", "extract": "extract", "extracted": "extract", "both": "both",
            "1": "extract", "true": "extract", "yes": "extract", "y": "extract",
            "0": "zip", "false": "zip", "no": "zip", "n": "zip"}.get(v, "")


def imgs_mode_setting(conf, device, args=None):
    """How the IMGs go up when it's been decided: --imgs-mode, then ALCH3MY_IMGS_MODE (or the
    older ALCH3MY_EXTRACT_IMGS), then IMGS_UPLOAD_MODE[_<device>]. "" = not decided (ask)."""
    return (_imgs_mode(getattr(args, "imgs_mode", None))
            or _imgs_mode(os.environ.get("ALCH3MY_IMGS_MODE"))
            or _imgs_mode(os.environ.get("ALCH3MY_EXTRACT_IMGS"))
            or _imgs_mode(conf_for(conf or {}, "IMGS_UPLOAD_MODE", device or "")))


def resolve_imgs_upload_choice(args=None, conf=None, device=None, interactive=False):
    """zip (one <device>-imgs.zip), extract (each .img on its own) or both. Asks only when
    nothing decides it and someone is there to answer; otherwise zip."""
    mode = imgs_mode_setting(conf, device, args)
    if mode:
        return mode
    if not interactive or os.environ.get("ALCH3MY_NONINTERACTIVE") == "1" or not sys.stdin.isatty():
        return "zip"
    topic("imgs")
    print("\n How do the IMGs go up?")
    c = pick("Choice", [("One zip", "<phone>-imgs.zip: one download, and the Updater's IMGs button"),
                        ("Separate .img files", "boot.img, init_boot.img... each its own download"),
                        ("Both", "the zip and the separate files")])
    return IMGS_MODES[c]


def _alch3my_stage_imgs(boot_zip_path, mode, temp_dir):
    """The files to upload for the IMGs: extract = the .img files out of the zip (in temp_dir),
    zip = the zip, both = the .img files and the zip."""
    out = []
    mode = _imgs_mode(mode) or "zip"
    if mode in ("extract", "both"):
        extract_dir = Path(temp_dir) / "extracted_imgs"
        extract_dir.mkdir(parents=True, exist_ok=True)
        priority = ["boot.img", "init_boot.img", "vendor_boot.img", "dtbo.img", "vendor_kernel_boot.img"]
        with zipfile.ZipFile(boot_zip_path, "r") as zf:
            for member in zf.namelist():
                fname = Path(member).name
                if member.endswith("/") or not fname.endswith(".img"):
                    continue
                with zf.open(member) as src_f, open(extract_dir / fname, "wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f, 8 << 20)
        ordered = [str(extract_dir / n) for n in priority if (extract_dir / n).is_file()]
        extras = sorted(str(p) for p in extract_dir.glob("*.img") if str(p) not in ordered)
        out.extend(ordered + extras)
    if mode in ("zip", "both"):
        out.append(str(boot_zip_path))
    return out


def prepare_boot_zip_artifacts(boot_zip_path, mode):
    """(files to upload for the IMGs, a temp folder to delete afterwards or None)."""
    if not boot_zip_path or not os.path.isfile(boot_zip_path):
        return [], None
    mode = _imgs_mode(mode) or "zip"
    if mode == "zip":
        return [boot_zip_path], None
    import tempfile
    tmp_dir = tempfile.mkdtemp(prefix="alch3my_imgs_")
    try:
        return _alch3my_stage_imgs(boot_zip_path, mode, tmp_dir), tmp_dir
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise


def imgs_names(boot_zip_name, boot_imgs, mode):
    """The file names the IMGs go up as."""
    mode = _imgs_mode(mode) or "zip"
    return ([n for n in boot_imgs] if mode in ("extract", "both") else []) + \
        ([boot_zip_name] if mode in ("zip", "both") and boot_zip_name else [])


def imgs_link(conf, device, version, folder, boot_zip, mode, planned=False, sub=""):
    """The Updater's IMGs link: the zip's own link, or, with separate .img files only, their
    folder's page where the host has one ("" when it hasn't)."""
    if (_imgs_mode(mode) or "zip") in ("zip", "both"):
        return hosts.link(conf, device, version, folder, os.path.basename(boot_zip), planned=planned)
    return hosts.folder_link(conf, device, version, folder, sub)


def upload_files(conf, device, folder, files, sub, key=None, again=False, may_move=False):
    """Uploads a build's files, the .img ones into their own folder (sub). What's up already isn't
    sent twice (key: the build's checkpoint), and with may_move, what's in another folder is moved.
    Raises HostError."""
    host = hosts.host_of(conf, device)
    imgs = [f for f in files if sub and f.endswith(".img")]
    done = {} if again or host == "manual" else load_checkpoint(key).get("uploaded") or {}
    parts = [("", folder, [f for f in files if f not in imgs]), ("imgs", hosts.under(folder, sub), imgs)]
    if may_move and done.get("folder") not in (None, folder):
        parts.reverse()
    for part, where, fs in parts:
        if not fs:
            continue
        names = sorted(os.path.basename(f) for f in fs)
        was = done.get("imgs") or {} if part else done
        up_already = was.get("host", done.get("host")) == host and set(names) <= set(was.get("files") or [])
        if up_already and was.get("folder") == where:
            print(" %s✔ Already uploaded on %s: %s (--reupload sends them again)%s" % (
                C["g"], was.get("at", "?"), ", ".join(names), C["0"]))
            continue
        if may_move:
            rom = None if part else next((f for f in fs if NAME_RE.match(os.path.basename(f))), None)
            stray = None if again or up_already or not rom else hosts.find_rom(conf, device, zip_info(rom).get("version", ""), where, rom)
            if up_already or stray is not None:
                src, mine = (was["folder"], names) if up_already else (stray, [os.path.basename(rom)])
                print(" %s online already, in %s. Moving %s to %s/ ..." % (
                    "They're" if len(mine) > 1 else "%s is" % mine[0], src + "/" if src else "the project's home",
                    "them" if len(mine) > 1 else "it", where))
                try:
                    hosts.move(conf, device, src, where, mine)
                    fs = [f for f in fs if os.path.basename(f) not in mine]
                    print(" %s✔ Moved, so nothing is sent twice%s" % (C["g"], C["0"]))
                except hosts.HostError as e:
                    print(" %sThat didn't work (%s), so it's uploaded again%s" % (C["y"], e, C["0"]))
        if fs:
            hosts.upload(conf, device, where, fs)
        if host != "manual":
            forget_replaced(key, host, where, names)
        if host != "manual" and key:
            now = {"host": host, "folder": where, "files": names, "at": time.strftime("%Y-%m-%d %H:%M")}
            up = load_checkpoint(key).get("uploaded") or {}
            mark_checkpoint(key, "uploaded", dict(up, imgs=now) if part else dict(now, **({"imgs": up["imgs"]} if up.get("imgs") else {})))


def forget_replaced(key, host, folder, names):
    """Files with the same names (the .img ones) take the place of another build's in this folder, so
    that build's checkpoint can't say they're still up."""
    for p in glob.glob(os.path.join(RELEASE_STATE_DIR, "*.json")):
        other = os.path.basename(p)[:-5]
        up = load_checkpoint(other).get("uploaded") if other != key else None
        if not up:
            continue
        top, imgs = up.get("files") or [], up.get("imgs") or {}
        now = dict(up, files=[n for n in top if n not in names] if (up.get("host"), up.get("folder")) == (host, folder) else top)
        if (imgs.get("host"), imgs.get("folder")) == (host, folder) and set(names) & set(imgs.get("files") or []):
            now.pop("imgs")
        if now != up:
            mark_checkpoint(other, "uploaded", now)


def run_doctor(conf):
    """`upload --doctor`: everything a release needs, checked without changing anything."""
    print("=== Alch3myOS Release Pre-Flight Audit (--doctor) ===")
    fails = []

    def line(level, msg):
        print("[%s]%s %s" % (level, " " * (4 - len(level)), msg))
        if level == "FAIL":
            fails.append(msg)

    name, email = _git(REPO, "config", "user.name").strip(), _git(REPO, "config", "user.email").strip()
    line("OK" if name and email else "FAIL",
         "git commits as %s <%s>" % (name, email) if name and email else "git has no name/email (upload --setup)")
    branch = conf.get("OTA_BRANCH", "17")
    can_push, _ = can_push_ota(conf)
    if can_push:
        line("OK", "OTA repo: can push to branch %s (remote %s)" % (branch, ota_remote()))
    else:
        gh_ok, who = gh_status()
        line("OK" if gh_ok else "FAIL",
             "OTA repo: no push access, so releases go to pull requests from your fork (gh: %s)" % who
             if gh_ok else "OTA repo: no push access, and %s, so a release can't reach phones "
             "(upload --setup sets it up)" % who)

    bad = []
    for root, _, files in os.walk(os.path.join(REPO, "builds")):
        for fn in sorted(files):
            if fn.endswith(".json"):
                try:
                    if any(validate(e) for e in json.loads(read(os.path.join(root, fn)))["response"]):
                        bad.append(fn)
                except Exception:
                    bad.append(fn)
    line("OK" if not bad else "FAIL", "every builds/*/*.json loads in the Updater" if not bad else
         "these JSONs wouldn't load in the Updater: %s (publish.py --check)" % ", ".join(bad))

    catch_up(conf)
    built = find_builds()
    version = NAME_RE.match(os.path.basename(built[0][1])).group("version") if built else None
    found = release_source(version) if version else None
    newest = next((t for t, _ in source_blocks(source_text())), None)
    if found:
        line("OK", "source changes for %s: \"%s\" in changelogs/source.txt (%d)" % (version, found[0], len(found[1])))
    elif version:
        line("WARN", "changelogs/source.txt has nothing for %s yet%s: a project lead adds it" % (
            version, " (its newest: \"%s\")" % newest if newest else ""))

    devices = (conf.get("MY_DEVICES") or "").split() or [d for d, _ in find_builds()][:1]
    if not devices:
        line("WARN", "no phones yet: upload --setup, or build one")
    seen = set()
    for d in devices:
        host = hosts.host_of(conf, d)
        key = (host, conf_for(conf, "SF_USER", d), hosts.remote(conf, d))
        if key in seen:
            continue
        seen.add(key)
        if host == "manual":
            line("OK", "%s: uploaded by hand (upload asks for the links)" % d)
            continue
        ok, msg = hosts.check(conf, d)
        line("OK" if ok else "FAIL", "%s: %s: %s" % (d, hosts.NAMES[host].split(" (")[0], msg))
        if ok and host == "sourceforge":
            ok, msg = sfupload.check_project(conf_for(conf, "SF_USER", d), conf.get("SF_PROJECT", ""))
            line("OK" if ok else "FAIL", "%s: %s" % (d, msg))
        line("OK", "%s: its files go to %s" % (d, hosts.describe(conf, d, "{version}", hosts.where(conf, d, "{version}"))))
        mode = imgs_mode_setting(conf, d) or "asked each time"
        line("OK", "%s: IMGs go up as %s; README.md on SourceForge: %s" % (
            d, mode, "yes" if sf_readme_on(conf) else "no"))

    tg_conf = tgpost.settings()
    token = tg_conf.get("TG_TOKEN", "").strip()
    if github_posts(conf):
        r = subprocess.run(["gh", "secret", "list", "--repo", UPSTREAM_OTA_REPO], capture_output=True, text=True) \
            if shutil.which("gh") else None
        if r is not None and r.returncode == 0:
            have = {l.split()[0] for l in r.stdout.splitlines() if l.strip()}
            missing = [k for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")
                       if k not in have and not (k == "TELEGRAM_CHAT_ID" and conf.get(k))]
            line("OK" if not missing else "FAIL",
                 "Telegram: GitHub posts releases when they land" if not missing else
                 "Telegram: GitHub posts releases, but Alch3myOS/OTA has no %s secret "
                 "(Settings > Secrets and variables > Actions)" % " or ".join(missing))
        else:
            line("OK", "Telegram: GitHub posts releases when they land (TG_POST_FROM=github)")
    elif not token:
        line("WARN", "Telegram isn't set up, so releases aren't posted (upload --setup)")
    else:
        me = tgpost.Tg(token).call("getMe", {})
        if me.get("ok"):
            line("OK", "Telegram bot: @%s" % (me.get("result") or {}).get("username", "?"))
            for label, key in (("release chat", "TG_CHAT_ID"), ("test chat", "TG_TEST_CHAT_ID")):
                for cid in tgpost.chats(tg_conf.get(key)):
                    ch = tgpost.Tg(token).call("getChat", {"chat_id": cid})
                    line("OK" if ch.get("ok") else "FAIL", "Telegram %s: %s" % (
                        label, ((ch.get("result") or {}).get("title") or cid) if ch.get("ok")
                        else "%s (%s)" % (cid, ch.get("description"))))
        else:
            line("FAIL", "Telegram bot token doesn't work: %s" % me.get("description"))

    group = tg_conf.get("TG_TESTERS_CHAT_ID", "")
    if group == tgpost.SELF:
        line("OK", "testers: you send them the message (upload --testers)")
    elif group:
        ch = tgpost.Tg(token).call("getChat", {"chat_id": group}) if token else {"description": "no bot token"}
        line("OK" if ch.get("ok") else "FAIL", "testers: your bot %s" % (
            "posts in %s" % ((ch.get("result") or {}).get("title") or group) if ch.get("ok") else
            "can't see %s (%s): upload --setup" % (group, ch.get("description"))))

    line("OK" if payload.zstd_available() else "WARN", "zstd payloads can be read" if payload.zstd_available()
         else "zstd payloads can't be read here: pip install zstandard")
    print("=== Audit Complete: %s ===" % ("all good" if not fails else "%d to fix" % len(fails)))
    return 1 if fails else 0


def make_entry(conf, device, info, version, url, recovery, style="lean"):
    """The Updater entry, in a fixed, readable order. lean: only what's set. full: every old key too."""
    e = {
        "device": device,
        "maintainer": conf_for(conf, "MAINTAINER", device) or "Alch3myOS",
        "version": version,
        "buildtype": info.get("buildtype") or conf.get("BUILDTYPE", "OFFICIAL"),
        "filename": info["filename"],
        "size": info["size"],
        "timestamp": info["timestamp"],
        "download": url,
    }
    if recovery or style == "full":
        e["recovery"] = recovery or ""
    for k in LINK_KEYS:
        v = tgpost.web_link(conf_for(conf, k.upper(), device))
        if v or style == "full":
            e[k] = v
    if style == "full":
        e["md5"], e["sha256"] = info.get("md5", ""), info.get("sha256", "")
    return e


def validate(entry, style="lean"):
    problems = []
    for k, t in (REQUIRED_FULL if style == "full" else REQUIRED).items():
        if k not in entry:
            problems.append("missing %s" % k)
        elif not isinstance(entry[k], t) or isinstance(entry[k], bool):
            problems.append("%s should be %s" % (k, t.__name__))
    if not re.fullmatch(r"\d+\.\d+(\.\d+)?", str(entry.get("version", ""))):
        problems.append("version must look like 1.1 (the Updater compares major.minor)")
    if entry.get("download", "").startswith("http") is False:
        problems.append("download must be a link")
    for k in LINK_KEYS + ["recovery"]:
        v = entry.get(k)
        if isinstance(v, str) and v and not WHOLE_LINK.match(v):
            problems.append("%s must be a whole link, with https:// (the Updater crashes on \"%s\")" % (k, v))
    return problems


def oddities(conf, device, entry):
    """What loads fine but probably isn't meant that way: [text]."""
    out, who = [], conf.get("MAINTAINER_" + device)
    if who and entry.get("maintainer") != who:
        out.append("%s says it's maintained by %s, but tools/release.conf says %s" % (
            device, entry.get("maintainer") or "nobody", who))
    m = re.search(r"sourceforge\.net/projects/[^/]+/files/(.+)/[^/]+/download", entry.get("download") or "")
    if m and device not in m.group(1).lower().split("/"):
        out.append("%s downloads from %s/ on SourceForge, not from its own folder" % (device, m.group(1)))
    return out


def check_all():
    bad, conf = 0, load_conf(os.path.join(HERE, "release.conf"))
    for root, _, files in os.walk(os.path.join(REPO, "builds")):
        for f in sorted(files):
            if not f.endswith(".json"):
                continue
            p, odd = os.path.join(root, f), []
            try:
                data = json.loads(read(p))
                entries = data["response"]
                odd = oddities(conf, f[:-5], entries[0]) if entries else []
                probs = [("#%d %s" % (i, x)) for i, e in enumerate(entries) for x in validate(e)]
            except Exception as e:
                probs = ["not valid JSON / no response list: %s" % e]
            print(" %-40s %s" % (os.path.relpath(p, REPO), "OK" if not probs else "; ".join(probs)))
            for o in odd:
                print("   · %s" % o)
            bad += bool(probs)
    return 1 if bad else 0


SOURCE_TXT = os.path.join(REPO, "changelogs", "source.txt")

GITHUB = {"ref": None}


def quiet_git(*args, timeout=None):
    """git in vendor/OTA that never stops to ask for a login. None when it takes too long."""
    try:
        return subprocess.run(["git", "-C", REPO] + list(args), capture_output=True, encoding="utf-8",
                              errors="replace", timeout=timeout, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    except subprocess.TimeoutExpired:
        return None


def catch_up(conf):
    """Before the questions: gets what's on GitHub and moves vendor/OTA up to it, when nothing here
    would be lost. True when the upload tool itself got newer."""
    branch = conf.get("OTA_BRANCH", "17")
    r = quiet_git("fetch", "-q", ota_remote(), branch, timeout=60)
    if r is None or r.returncode != 0:
        said = r.stderr.strip().splitlines() if r else []
        print(" %sCouldn't get the latest from GitHub, so this uses the vendor/OTA you have (%s).%s" % (
            C["y"], next((l for l in said if l.startswith("fatal:")), said[-1] if said else "it didn't answer"), C["0"]))
        return False
    new, old = _git(REPO, "rev-parse", "FETCH_HEAD").strip(), _git(REPO, "rev-parse", "HEAD").strip()
    GITHUB["ref"] = new
    if quiet_git("merge-base", "--is-ancestor", new, old).returncode == 0:
        return False
    if quiet_git("merge-base", "--is-ancestor", old, new).returncode != 0:
        print(" %s· vendor/OTA has commits that aren't on GitHub yet; the newer ones from GitHub are added "
              "when the release is committed.%s" % (C["d"], C["0"]))
        return False
    r = quiet_git("merge", "-q", "--ff-only", new)
    if r.returncode != 0:
        print(" %svendor/OTA has changes that aren't committed, so it couldn't be updated from GitHub "
              "(git -C vendor/OTA status).%s" % (C["y"], C["0"]))
        return False
    print(" %s✔ vendor/OTA is up to date with GitHub now%s" % (C["g"], C["0"]))
    return bool(_git(REPO, "diff", "--name-only", old, new, "--", "tools/*.py").strip())


def fresh_start(conf):
    """catch_up(), then starts over once when it brought a newer upload tool."""
    if catch_up(conf) and not os.environ.get("ALCH3MY_UPLOAD_RESTARTED"):
        print(" %sIt brought a newer upload tool: starting that one.%s\n" % (C["d"], C["0"]))
        sys.stdout.flush()
        os.environ["ALCH3MY_UPLOAD_RESTARTED"] = "1"
        os.execv(sys.executable, [sys.executable, os.path.join(HERE, "publish.py")] + sys.argv[1:])


def source_text():
    """changelogs/source.txt: GitHub's, unless the one here has changes of its own."""
    mine = read(SOURCE_TXT) if os.path.isfile(SOURCE_TXT) else ""
    ref = GITHUB["ref"]
    if not ref or _git(REPO, "status", "--porcelain", "--", "changelogs/source.txt").strip() \
            or _git(REPO, "log", "-1", "--format=%h", ref + "..HEAD", "--", "changelogs/source.txt").strip():
        return mine
    r = quiet_git("show", ref + ":changelogs/source.txt")
    return r.stdout if r.returncode == 0 else mine


def released_as(title):
    """The versions that went out under this source.txt title, from this repo's history."""
    out = set()
    for log in glob.glob(os.path.join(REPO, "changelogs", "*.txt")):
        d = os.path.basename(log)[:-4]
        if d == "source" or title not in read(log):
            continue
        first = _git(REPO, "log", "--reverse", "--format=%H", "-S" + title, "--", "changelogs/%s.txt" % d).split()
        for v in ("gapps", "vanilla"):
            try:
                at = _git(REPO, "show", "%s:builds/%s/%s.json" % (first[0], v, d))
                out.update(e.get("version") for e in json.loads(at).get("response", [])[:1])
            except (IndexError, ValueError, AttributeError):
                pass
    return out


def names_release(title, version):
    """Whether a source.txt title is this version's: it says so, or it says none and no phone went
    out with it as another version."""
    ver = head_info(title)[1]
    return ver == version if ver else not released_as(title) - {version}


def release_source(version):
    """This version's entry in changelogs/source.txt: (title, lines), or None. That's the one that
    names the version, or the newest one when it names none and no phone went out with it as another."""
    for i, (title, lines) in enumerate(source_blocks(source_text())):
        ver = head_info(title)[1]
        if ver == version or (ver is None and i == 0 and names_release(title, version)):
            return title, lines
    return None


def write_changelog(device, version, dev_lines, out=None, again=False):
    """Puts the phone's own changes on top of changelogs/<device>.txt, which the Updater shows, under
    source.txt's title for this version. Without any, nothing is added. again: this build was released
    before, so its entry is replaced. Returns (the file when it changed, the entry's title), or Nones."""
    path = os.path.join(REPO, "changelogs", device + ".txt")
    to, lines = os.path.join(out, device + "-changelog.txt") if out else path, changelog.own_lines(dev_lines)
    mine = tgpost.release_entry(device) if again else None
    if not lines:
        return (changelog.drop_entry(path, to, mine[0]) if mine else None), None
    src = release_source(version)
    head = src[0] if src and src[0] != changelog.NO_TITLE else head_for(version)
    there = [t for t, _ in entries(read(path))] if os.path.isfile(path) else []
    if mine:
        head = mine[0]
    elif head in there:
        head = head_for(version)
    return put_entry(path, to, head, [DEVICE] + lines), head


INSTRUCTIONS = """# Install Alch3myOS {version} on the {model} ({device})

## Clean install (from stock or another ROM)

This wipes the phone, so back everything up first. Unlocking the bootloader erases it too.

1. Get the latest [Android platform-tools](https://developer.android.com/tools/releases/platform-tools) (adb and fastboot), and download **{rom}**{boot_dl}.
2. {stock_step}
{unlock_step}
4. {imgs_step}, open a terminal in that folder, and with the phone in the bootloader run:
   ```
{flash_lines}
   ```
{vkb_note}5. With the volume keys choose **Recovery mode** and press power. In recovery: Factory reset > Format data/factory reset.
6. Choose Apply update > Apply from ADB, then on your computer:
   ```
   adb sideload {rom}
   ```
   Stopping at 47% or "Total xfer: 1.00x" is normal. When it's done, choose Reboot system now.
7. The first boot takes a few minutes. Want root? Patch {root_img} with Magisk and flash it.

## Updating from an older Alch3myOS build

No wipe needed: Settings > System > Updater, or sideload the new zip from recovery (step 6).

Stuck? Ask in the [Telegram group]({telegram}) with your device, build and what you did.
"""


UNLOCK_PIXEL = """3. Unlock the bootloader: Settings > About phone > tap Build number 7 times, then Developer options > turn on OEM unlocking and USB debugging.
   ```
   adb reboot bootloader
   fastboot flashing unlock
   ```"""
UNLOCK_OTHER = """3. Unlock the bootloader the way your phone's maker does it: some ask for a code or make you wait a few days first. It erases the phone. Then turn on USB debugging in Developer options again, and start the phone in its bootloader:
   ```
   adb reboot bootloader
   ```"""


def published_instructions(device):
    """instructions/<device>.md when it has something in it (an empty one counts as none)."""
    p = os.path.join(REPO, "instructions", device + ".md")
    return p if os.path.isfile(p) and read(p).strip() else None


def device_facts(device):
    """Model and stock build for a phone, from vendor/alch3my/vars/<device> (the tree this runs in)."""
    facts = {"model": device, "build_id": "", "image_url": "", "flash_url": "", "firmware": False}
    p = os.path.join(os.path.dirname(os.path.dirname(REPO)), "vendor", "alch3my", "vars", device)
    if os.path.isfile(p):
        body = read(p)
        first = body.splitlines()[0] if body else ""
        if first.startswith("#") and first.strip("# ").strip():
            facts["model"] = first.strip("# ").strip()
        for k in ("build_id", "image_url", "flash_url"):
            m = re.search(r'^\s*(?:readonly\s+)?%s="([^"]*)"' % k, body, re.M)
            if m:
                facts[k] = m.group(1)
    if facts["model"] == device:
        facts["model"] = load_conf(os.path.join(HERE, "release.conf")).get("MODEL_" + device) or device
    bcv = os.path.join(os.path.dirname(os.path.dirname(REPO)), "vendor", "google", device, "BoardConfigVendor.mk")
    if os.path.isfile(bcv):
        facts["firmware"] = bool(re.search(r"^\s+(abl|bl1|ldfw)\b", read(bcv), re.M))
    facts["pixel"] = facts["model"].startswith("Pixel") or os.path.isfile(bcv)
    return facts


STANDARD_IMGS = ["boot.img", "init_boot.img", "vendor_boot.img", "dtbo.img", "vendor_kernel_boot.img"]


def standard_instructions(device, version, rom, boot=None, conf=None, rom_path=None, imgs_mode="zip"):
    """The flashing steps for one phone. rom_path: the ROM zip, so the steps list the partition
    images its payload really has. imgs_mode: how the IMGs went up (zip, extract or both)."""
    f = device_facts(device)
    imgs = payload_boot_images(rom_path) if rom_path and os.path.isfile(rom_path) else []
    imgs = imgs or STANDARD_IMGS
    flash_lines = "\n".join("   fastboot flash --slot=all %s %s" % (i[:-4], i) for i in imgs)
    vkb_note = ("   Don't skip vendor_kernel_boot: it has to match the kernel, or Wi-Fi and Bluetooth won't work.\n"
                if "vendor_kernel_boot.img" in imgs else "")
    if (_imgs_mode(imgs_mode) or "zip") == "extract":
        named = ["**%s**" % i for i in imgs]
        imgs_step = "Download %s into one folder (the IMGs button on the [Downloads page](%s/downloads.html#%s) has them)" % (
            ", ".join(named[:-1]) + " and " + named[-1] if len(named) > 1 else named[0],
            ((conf or {}).get("WEBSITE") or "https://alch3myos.github.io").rstrip("/"), device)
        boot_dl = ""
    else:
        imgs_step = "Unzip **%s**" % (boot or "the IMGs zip")
        boot_dl = (" and **%s**" % boot) if boot else " and the IMGs zip"
    links = []
    if f["flash_url"]:
        links.append("[Android Flash Tool](%s)" % f["flash_url"])
    if f["image_url"]:
        links.append("[factory image](%s)" % f["image_url"])
    bid = f["build_id"] or "the one on the Downloads page"
    links = " or the ".join(links) if links else \
        "factory image from Google" if f["pixel"] else "official firmware for your phone"
    if f["firmware"]:
        stock_step = ("Your phone can be on stock **%s** or any older build: installing Alch3myOS also updates "
                      "the bootloader and modem to %s. On a NEWER stock build than that? Wait for the next "
                      "Alch3myOS update, which moves to it (phones can refuse older firmware)." % (bid, bid))
    elif not f["pixel"] and not f["build_id"]:
        stock_step = ("Be on the official firmware this ROM is based on. Not sure which one that is? Ask in the "
                      "Telegram group first: the wrong one can leave you without Wi-Fi, calls or a working boot.")
    else:
        stock_step = ("Be on the stock build this ROM is based on: **%s**. If your phone isn't, flash it first "
                      "with the %s." % (bid, links))
    return INSTRUCTIONS.format(
        stock_step=stock_step, version=version, model=f["model"], device=device, rom=rom,
        unlock_step=UNLOCK_PIXEL if f["pixel"] else UNLOCK_OTHER,
        root_img="init_boot.img" if "init_boot.img" in imgs else "boot.img",
        imgs_step=imgs_step, flash_lines=flash_lines, vkb_note=vkb_note, boot_dl=boot_dl,
        telegram=(conf or {}).get("TELEGRAM") or "https://t.me/Alch3myDiscussion")


def _git(path, *args):
    r = subprocess.run(["git", "-C", path] + list(args), capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else ""


def device_paths(src, target_dir, depth=2):
    """Repo paths the device tree's makefiles point at (device/google/malibu, ...kernels, ...)."""
    found, todo = set(), [target_dir] if target_dir else []
    ref = re.compile(r"\b((?:device|vendor|kernel|hardware)/[A-Za-z0-9_.-]+/[A-Za-z0-9_-]+)")
    for _ in range(depth):
        nxt = []
        for d in todo:
            found.add(d.strip("/"))
            full = os.path.join(src, d)
            if not os.path.isdir(full):
                continue
            for root, dirs, files in os.walk(full):
                dirs[:] = [x for x in dirs if not x.startswith(".")]
                for f in files:
                    if f.endswith(".mk"):
                        try:
                            body = read(os.path.join(root, f))
                        except OSError:
                            continue
                        for m in ref.findall(body):
                            if m not in found:
                                found.add(m)
                                if m.startswith("device/"):
                                    nxt.append(m)
        todo = nxt
    return found


def git_changelog(src, device, since, target_dir=None, others=()):
    """Commits to the Alch3myOS repos since `since` (unix time): [(repo, [(hash, subject)])]."""
    plist = os.path.join(src, ".repo", "project.list")
    if not os.path.isfile(plist):
        print(" NOTE: %s has no .repo/project.list; no git changelog" % src)
        return []
    mine = device_paths(src, target_dir)
    others = [o for o in others if o and o != device]
    result = []
    for proj in read(plist).split():
        if proj in ("vendor/OTA",) or proj.startswith(("prebuilts/", "out/")):
            continue
        p = os.path.join(src, proj)
        urls = _git(p, "config", "--get-regexp", r"^remote\..*\.url$").lower()
        if "alch3myos/" not in urls:
            continue
        if any(re.search(r"(^|[/_-])%s([/_.-]|$)" % re.escape(o), proj) for o in others) \
                and not re.search(r"(^|[/_-])%s([/_.-]|$)" % re.escape(device), proj):
            continue
        device_specific = proj.startswith(("device/", "kernel/")) and proj != "kernel/configs"
        if device_specific and target_dir:
            if not any(m == proj or m.startswith(proj + "/") or proj.startswith(m + "/") for m in mine):
                continue
        log = _git(p, "log", "--no-merges", "--since=@%d" % since, "--format=%h\x1f%s", "HEAD")
        commits = [tuple(l.split("\x1f", 1)) for l in log.splitlines() if "\x1f" in l]
        commits = [(h, s.strip()) for h, s in commits
                   if s.strip() and not s.lower().startswith(("merge ", "revert \"", "[skip changelog]"))]
        if commits:
            result.append((proj, commits))
    return result


def is_device_side(proj):
    return proj.startswith(("device/", "kernel/", "hardware/")) or \
        (proj.startswith("vendor/") and proj.split("/")[1] not in ("alch3my", "extras", "extra", "gms", "OTA"))


def make_notes(src, device, days, target_dir=None):
    """This phone's changes from the last `days` days of commits: (lines, [(repo, commits)])."""
    others = [os.path.splitext(f)[0] for v in ("gapps", "vanilla")
              for f in (os.listdir(os.path.join(REPO, "builds", v))
                        if os.path.isdir(os.path.join(REPO, "builds", v)) else [])]
    repos = git_changelog(src, device, time.time() - days * 86400, target_dir, others)
    lines = clean_lines("• " + s for proj, commits in repos if is_device_side(proj) for _, s in commits)
    print(" changelog: %d change%s for this phone from the last %d days" % (
        len(lines), "" if len(lines) == 1 else "s", days))
    return lines, repos


def post_card(device, entry, src_l, dev_l, info=None, key=None, repost=False):
    """Posts a release to Telegram with tools/telegram.py (the same post for every maintainer).
    key: the build's checkpoint, so running upload again doesn't post it twice."""
    done = load_checkpoint(key).get("posted") if key else None
    if done and not repost:
        print("\n %s✔ Already posted to Telegram on %s (upload test %s sends it to your test chat; "
              "--repost posts it again)%s" % (C["g"], done, device, C["0"]))
        return 0
    tconf = tgpost.settings()
    if not tconf.get("TG_TOKEN") or not tgpost.targets_for(tconf, device):
        guide("telegram", "Telegram isn't set up yet, so nothing was posted.")
        return 1
    model = device_facts(device)["model"]
    when = utc(entry.get("timestamp") or time.time())
    state = {"values": {"model": model if model != device else device.capitalize(), "device": device,
                        "version": entry.get("version", ""), "android": tconf.get("ANDROID_VERSION") or "17",
                        "status": entry.get("buildtype", ""), "maintainer_name": entry.get("maintainer", ""),
                        "date": "%s %d, %d" % (when.strftime("%B"), when.day, when.year),
                        "size_bytes": entry.get("size", 0), "filename": entry.get("filename", ""),
                        "md5": (info or {}).get("md5", "")},
             "changes": {"source": list(src_l), "device": list(dev_l)},
             "links": {"download": entry.get("download"), "boot": entry.get("recovery")}}
    print("\n %sTelegram%s" % (C["b"], C["0"]))
    rc = tgpost.release(state, tconf)
    if key and rc in (0, 2):
        mark_checkpoint(key, "posted", time.strftime("%Y-%m-%d %H:%M"))
    if rc == 1:
        print(" %sNothing went out. Fix the line above, then: upload test %s%s"
              % (C["y"], device, C["0"]))
    return rc


UPSTREAM_OTA_REPO = "Alch3myOS/OTA"
UPSTREAM_OTA_BRANCH = "17"
UPSTREAM_OTA_URL = "https://github.com/Alch3myOS/OTA.git"


def print_pr_walkthrough(fork_user=None, branch_name=None, device=None):
    """Print a beginner-friendly reminder + step-by-step PR walkthrough for vendor/OTA."""
    branch = branch_name or (f"release-{device}" if device else "17")
    owner = fork_user or "<your-github-username>"
    compare_url = f"https://github.com/{UPSTREAM_OTA_REPO}/compare/{UPSTREAM_OTA_BRANCH}...{owner}:{branch}?expand=1"
    print("")
    print("=" * 72)
    print("  REMINDER: DON'T FORGET TO OPEN A PULL REQUEST ON Alch3myOS/OTA")
    print("=" * 72)
    print("Your release commit has been pushed to your fork (only Pyrtle93 &")
    print("Libra420T have direct push privileges on Alch3myOS/OTA branch 17).")
    print("")
    print("How to open a Pull Request (step-by-step walkthrough):")
    print("  1. Open this link in your browser (or go to your fork on GitHub):")
    print(f"     {compare_url}")
    print("  2. Click the green 'Create pull request' button.")
    print(f"  3. Make sure the base repo is '{UPSTREAM_OTA_REPO}' and base branch is '{UPSTREAM_OTA_BRANCH}'.")
    print(f"  4. Make sure the head repo is '{owner}/OTA' and compare branch is '{branch}'.")
    print("  5. Review the changed files (builds/<variant>/<device>.json and")
    print("     changelogs/<device>.txt) to verify everything looks right.")
    print("  6. Click 'Create pull request' again to submit it for review.")
    print("  7. Once Pyrtle93 or Libra420T merges your PR, your build goes live!")
    print("")
    print("Shortcut (if you have GitHub CLI `gh` installed):")
    print(f"  gh pr create --repo {UPSTREAM_OTA_REPO} --base {UPSTREAM_OTA_BRANCH} --fill")
    print("=" * 72)
    print("")


def _run_git(cmd, cwd, check=False):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=check)


def _get_gh_user():
    if not shutil.which("gh"):
        return None
    r = subprocess.run(["gh", "api", "user", "-q", ".login"], capture_output=True, text=True)
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip()
    return None


def _ensure_ota_repo_present(ota_dir):
    """Check if vendor/OTA is cloned; if not, warn and optionally fork + clone it."""
    if os.path.isdir(os.path.join(ota_dir, ".git")):
        return True
    print("")
    print("[WARN] vendor/OTA is NOT cloned in your trees!")
    print(f"[WARN] Expected repository at: {ota_dir}")
    if not sys.stdin.isatty():
        print(f"[INFO] Run: git clone -b {UPSTREAM_OTA_BRANCH} {UPSTREAM_OTA_URL} {ota_dir}")
        return False
    ans = input("Fork Alch3myOS/OTA to your GitHub account and clone it into vendor/OTA now? [Y/n]: ").strip().lower()
    if ans in ("n", "no"):
        print("[INFO] Skipping auto-fork/clone.")
        return False
    os.makedirs(os.path.dirname(os.path.abspath(ota_dir)), exist_ok=True)
    gh_user = _get_gh_user()
    if gh_user:
        print("[INFO] Forking Alch3myOS/OTA to %s with the GitHub CLI (`gh`)..." % gh_user)
        subprocess.run(["gh", "repo", "fork", UPSTREAM_OTA_REPO, "--clone=false"])
        r = subprocess.run(["git", "clone", "-b", UPSTREAM_OTA_BRANCH, UPSTREAM_OTA_URL, ota_dir])
        if r.returncode == 0 and os.path.isdir(os.path.join(ota_dir, ".git")):
            _run_git(["git", "remote", "add", "upstream", UPSTREAM_OTA_URL], cwd=ota_dir)
            _run_git(["git", "remote", "add", "fork", "https://github.com/%s/OTA.git" % gh_user], cwd=ota_dir)
            print("[OK]   Cloned vendor/OTA; your fork is the remote 'fork'.")
            return True
    print("[WARN] Could not auto-fork with `gh` (is GitHub CLI installed and logged in?).")
    print("       Manual setup:")
    print(f"         1. Fork https://github.com/{UPSTREAM_OTA_REPO} on GitHub.")
    print(f"         2. git clone -b {UPSTREAM_OTA_BRANCH} https://github.com/<your-user>/OTA.git {ota_dir}")
    print(f"         3. git -C {ota_dir} remote add upstream {UPSTREAM_OTA_URL}")
    return False


def ota_remote():
    """The remote that points at Alch3myOS/OTA. repo sync names it after the manifest's remote
    (gh), a clone calls it origin; with none, it's added as upstream."""
    names = []
    for line in _git(REPO, "remote", "-v").splitlines():
        parts = line.split()
        if len(parts) >= 2 and re.search(r"[:/]alch3myos/ota(\.git)?/?$", parts[1].lower()):
            if parts[0] not in names:
                names.append(parts[0])
    for preferred in ("origin", "upstream", "gh"):
        if preferred in names:
            return preferred
    if names:
        return names[0]
    subprocess.run(["git", "-C", REPO, "remote", "add", "upstream", UPSTREAM_OTA_URL], capture_output=True)
    return "upstream"


def can_push_ota(conf, quiet=False):
    """(ok, why): can this machine push to Alch3myOS/OTA's release branch? quiet: never ask for a login."""
    branch = conf.get("OTA_BRANCH", "17")
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0") if quiet else None
    try:
        r = subprocess.run(["git", "-C", REPO, "push", "--dry-run", "-q", ota_remote(), "HEAD:%s" % branch],
                           capture_output=True, text=True, timeout=60, env=env)
    except subprocess.TimeoutExpired:
        return False, "GitHub didn't answer"
    err = r.stderr or ""
    if r.returncode != 0 and ("(fetch first)" in err or "(non-fast-forward)" in err):
        return True, "behind; catches up before pushing"
    return r.returncode == 0, ((err.strip().splitlines() or [""])[-1])


def sync_ota(conf):
    """(ok, why): vendor/OTA brought up to date with Alch3myOS/OTA's release branch before a
    release is committed, so its push isn't refused because someone else released meanwhile.
    Release commits not pushed yet stay on top."""
    branch = conf.get("OTA_BRANCH", "17")
    if subprocess.run(["git", "-C", REPO, "diff", "--quiet", "HEAD"]).returncode != 0:
        return False, ("vendor/OTA has changes that aren't committed: commit or undo them first "
                       "(git -C vendor/OTA status)")
    remote = ota_remote()
    try:
        r = subprocess.run(["git", "-C", REPO, "fetch", "-q", remote, branch],
                           capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired:
        return False, "couldn't fetch Alch3myOS/OTA: GitHub didn't answer"
    if r.returncode != 0:
        return False, "couldn't fetch Alch3myOS/OTA (%s)" % ((r.stderr.strip().splitlines() or ["?"])[-1])
    r = subprocess.run(["git", "-C", REPO, "rebase", "-q", "FETCH_HEAD"], capture_output=True, text=True)
    if r.returncode != 0:
        subprocess.run(["git", "-C", REPO, "rebase", "--abort"], capture_output=True)
        return False, ("your OTA commits that aren't pushed yet clash with Alch3myOS/OTA's latest: "
                       "look at git -C vendor/OTA log, then drop or fix them")
    return True, "up to date with Alch3myOS/OTA (%s)" % branch


def push_ota(conf):
    """(ok, why): pushes vendor/OTA to the release branch; refused because a release landed
    meanwhile, it catches up once and pushes again."""
    branch = conf.get("OTA_BRANCH", "17")
    for attempt in (1, 2):
        r = subprocess.run(["git", "-C", REPO, "push", "-q", ota_remote(), "HEAD:%s" % branch],
                           capture_output=True, text=True)
        if r.returncode == 0:
            return True, "pushed"
        why = (r.stdout + r.stderr).strip()
        if attempt == 1 and ("fetch first" in why or "non-fast-forward" in why or "rejected" in why):
            ok, msg = sync_ota(conf)
            if ok:
                continue
            return False, msg
        return False, why
    return False, "push refused"


def gh_status():
    """(ok, login or why): is the GitHub CLI there and signed in (for pull requests)?"""
    if not shutil.which("gh"):
        return False, "the GitHub CLI (gh) isn't installed"
    r = subprocess.run(["gh", "auth", "status", "--hostname", "github.com"], capture_output=True, text=True)
    if r.returncode != 0:
        return False, "gh isn't signed in to GitHub"
    return True, _get_gh_user() or "signed in"


def setup_gh():
    """Gets the GitHub CLI ready: how to install it, signing in, and letting git push with it."""
    topic("gitpush")
    while not shutil.which("gh"):
        print("   The GitHub CLI (gh) isn't installed. In another terminal:\n"
              "     sudo apt install gh          (other systems: https://cli.github.com)")
        if not yes("Installed it?"):
            return False, "gh isn't installed"
    if subprocess.run(["gh", "auth", "status", "--hostname", "github.com"], capture_output=True).returncode != 0:
        print("   Signing in to GitHub: pick HTTPS, then log in with the browser (or paste a token).")
        subprocess.call(["gh", "auth", "login", "--hostname", "github.com", "--git-protocol", "https"])
    ok, who = gh_status()
    if ok:
        subprocess.run(["gh", "auth", "setup-git", "--hostname", "github.com"], capture_output=True)
    tick(ok, "GitHub CLI signed in as %s" % who, "the GitHub CLI isn't ready: %s" % who)
    return ok, who


def release_title(conf, devices, version):
    """What a release is called on GitHub: "Pixel 11 Pro: 1.1 Update"."""
    names = [tgpost.device_model(d, conf) for d in devices]
    if len(names) > 3:
        names = names[:2] + ["%d more" % (len(names) - 2)]
    return "%s: %s Update" % (" and ".join(filter(None, [", ".join(names[:-1]), names[-1]])), version)


def _released(device):
    """The newest build in the Updater's JSON for this phone, or {}."""
    found = []
    for p in glob.glob(os.path.join(REPO, "builds", "*", device + ".json")):
        try:
            found += json.loads(read(p))["response"][:1]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return max(found, key=lambda e: e.get("timestamp") or 0, default={})


def _pr_text(conf, devices, version):
    """The pull request's title and body: the PR template, filled in from the release."""
    build = _released(devices[0]) if devices else {}
    version, buildtype = version or build.get("version"), build.get("buildtype") or "OFFICIAL"
    title = release_title(conf, devices, version) if devices and version \
        else _git(REPO, "log", "-1", "--format=%s").strip()
    lines = ["## Device Release",
             "- **Device codename:** %s" % ", ".join(devices),
             "- **ROM version:** %s" % (version or "?"),
             "- **Build type:** %s" % buildtype,
             "",
             "## Pre-Merge Checklist",
             "- [x] `upload`'s checks passed (newer than what phones have, upload login, JSON loads)",
             "- [ ] Build boots and was tested on device",
             "- [ ] `builds/<variant>/<device>.json` and `changelogs/<device>.txt` look correct",
             "",
             "The pull request check verifies every JSON loads in the Updater and the download and IMGs "
             "links really download. Telegram posts it when it's merged."]
    return title, "\n".join(lines) + "\n"


def sync_fork_and_push_pr(ota_dir, device=None, version=None, auto_open=None, devices=None, title=None):
    """Releases the committed OTA update: pushed straight to Alch3myOS/OTA when this machine may,
    else pushed to a branch on your fork and opened as a pull request (gh). auto_open: open it
    without asking (None: ask when someone is there)."""
    if not _ensure_ota_repo_present(ota_dir):
        return 1
    conf = load_conf(os.path.join(HERE, "release.conf"))
    devices = devices or ([device] if device else [])
    ok, msg = sync_ota(conf)
    if not ok:
        print("[FAIL] " + msg)
        return 1
    if can_push_ota(conf)[0]:
        ok, why = push_ota(conf)
        if ok:
            print(f"[OK]   Pushed straight to {UPSTREAM_OTA_REPO} ({conf.get('OTA_BRANCH', '17')}).")
            return 0
        print("[WARN] " + why)

    gh_ok, gh_user = gh_status()
    if not gh_ok:
        print(f"[FAIL] Can't push to {UPSTREAM_OTA_REPO}, and {gh_user}: a pull request needs the GitHub CLI.")
        print("       Set it up with: upload --setup   (or: sudo apt install gh && gh auth login)")
        print_pr_walkthrough(branch_name=None, device=device)
        return 1
    print(f"[INFO] No push access to {UPSTREAM_OTA_REPO}: the release goes to a pull request from your fork.")
    branch_name = "release/%s-%s" % ("-".join(devices) or "ota", version or time.strftime("%Y%m%d"))

    remotes = set(_git(ota_dir, "remote").split())
    if "fork" not in remotes:
        subprocess.run(["gh", "repo", "fork", UPSTREAM_OTA_REPO, "--clone=false"], cwd=ota_dir,
                       capture_output=True, text=True)
        _run_git(["git", "remote", "add", "fork", "https://github.com/%s/OTA.git" % gh_user], cwd=ota_dir)
    r_fp = _run_git(["git", "push", "--force", "fork", "HEAD:refs/heads/%s" % branch_name], cwd=ota_dir)
    if r_fp.returncode != 0:
        print("[FAIL] Couldn't push to your fork: %s" % ((r_fp.stderr.strip().splitlines() or ["?"])[-1]))
        print_pr_walkthrough(fork_user=gh_user, branch_name=branch_name, device=device)
        return 1
    print(f"[OK]   Pushed '{branch_name}' to your fork ({gh_user}/OTA).")

    if auto_open is None:
        auto_open = not sys.stdin.isatty() or yes("Open the pull request on %s now?" % UPSTREAM_OTA_REPO)
    if auto_open:
        r = subprocess.run(["gh", "pr", "list", "--repo", UPSTREAM_OTA_REPO, "--head", branch_name,
                            "--state", "open", "--json", "url", "-q", ".[0].url"], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip().startswith("http"):
            print("[OK]   Updated your open pull request: %s" % r.stdout.strip())
            return 0
        named, body = _pr_text(conf, devices, version)
        title = title or named
        r = subprocess.run(["gh", "pr", "create", "--repo", UPSTREAM_OTA_REPO, "--base", conf.get("OTA_BRANCH", "17"),
                            "--head", "%s:%s" % (gh_user, branch_name), "--title", title, "--body", body],
                           capture_output=True, text=True)
        if r.returncode == 0:
            print("[OK]   Pull request opened: %s" % (r.stdout.strip().splitlines() or [""])[-1])
            print("       It's live once Pyrtle93 or Libra420T merges it%s." % ("" if title != named else "; Telegram posts it then"))
            return 0
        print("[WARN] gh couldn't open it: %s" % ((r.stderr.strip().splitlines() or ["?"])[-1]))
    print_pr_walkthrough(fork_user=gh_user, branch_name=branch_name, device=device)
    return 0


def main(argv):
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("zip", nargs="?")
    ap.add_argument("--device"); ap.add_argument("--variant", default="gapps", choices=["gapps", "vanilla"])
    ap.add_argument("--url"); ap.add_argument("--upload", action="store_true")
    ap.add_argument("--extra", action="append", default=[], help="also upload this file next to the zip")
    ap.add_argument("--boot-zip", "--imgs", help="the boot images zip: uploaded too, and linked in the JSON")
    ap.add_argument("--where", "--sf-path", dest="where", help="the folder on the upload host (default from your settings)")
    ap.add_argument("--boot-url", help="the boot images zip's link, when you uploaded it yourself")
    ap.add_argument("--imgs-mode", choices=IMGS_MODES,
                    help="how --boot-zip goes up: zip (default), extract (each .img), both (IMGS_UPLOAD_MODE)")
    ap.add_argument("--imgs-folder", help="the folder separate .img files go in, inside the phone's (default "
                    "IMGS_FOLDER in release.conf; \"\" = next to the ROM)")
    ap.add_argument("--reupload", action="store_true", help="upload again even if this build already went up")
    ap.add_argument("--repost", action="store_true", help="post to Telegram again even if this build was posted")
    ap.add_argument("--post", action="store_true", help="post the release to Telegram")
    ap.add_argument("--changelog", help="this phone's changes, from a file")
    ap.add_argument("--changelog-text")
    ap.add_argument("--device-notes", help="this phone's own changes")
    ap.add_argument("--instructions", help="install instructions (Markdown): instructions/<device>.md")
    ap.add_argument("--keep", type=int, default=1)
    ap.add_argument("--conf", default=os.path.join(HERE, "release.conf"))
    ap.add_argument("--commit", action="store_true"); ap.add_argument("--push", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--git-changelog", metavar="SRC"); ap.add_argument("--target-dir")
    ap.add_argument("--out", metavar="DIR")
    ap.add_argument("--sf-user", help=argparse.SUPPRESS)
    ap.add_argument("--quiet-end", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--days", type=int, help="how many days of commits --git-changelog covers "
                    "(default CHANGELOG_DAYS in release.conf, else 4)")
    ap.add_argument("--setup", action="store_true")
    ap.add_argument("--doctor", action="store_true", help="verify SourceForge, Telegram, zstd, and OTA git setup")
    ap.add_argument("--pr", action="store_true",
                    help="push the committed OTA update, or open a pull request from your fork")
    a = ap.parse_args(argv)
    if getattr(a, 'doctor', False):
        _cfg = getattr(a, 'conf', None) or os.path.join(HERE, 'release.conf')
        return sys.exit(run_doctor(load_conf(_cfg) if 'load_conf' in globals() else None))
    if a.pr:
        return sys.exit(sync_fork_and_push_pr(REPO, a.device))
    if a.setup:
        return setup()
    if a.check:
        return check_all()
    if not a.zip or not os.path.isfile(a.zip):
        raise Fail("give the ROM zip (see --help)")
    conf = load_conf(a.conf)
    if a.sf_user:
        conf["SF_USER"] = a.sf_user

    style = (conf.get("JSON_STYLE") or "lean").lower()
    print(" Reading %s ..." % os.path.basename(a.zip))
    info = zip_info(a.zip, hashes=(style == "full"))
    device = a.device or info.get("device")
    version = info.get("version") or conf.get("VERSION")
    if not device:
        raise Fail("can't tell the device from the file name; pass --device")
    if not version:
        raise Fail("can't tell the version from the file name; set VERSION in release.conf")
    print(" device %s, version %s, %s, built %s, %.2f GB" % (
        device, version, info.get("buildtype", "?"),
        utc(info["timestamp"]).strftime("%Y-%m-%d %H:%M UTC"),
        info["size"] / 1e9))
    folder = hosts.where(conf, device, version, a.where)

    if a.out and (a.upload or a.commit or a.push):
        raise Fail("--out only writes files; leave out --upload/--commit/--push")
    if (a.commit or a.push) and not _git(REPO, "config", "user.email").strip():
        raise Fail("git doesn't know who you are, so it can't commit the OTA update. Run:\n"
                   "   git config --global user.name \"Your Name\"\n"
                   "   git config --global user.email you@example.com")
    if (a.commit or a.push) and not a.out:
        ok, why = sync_ota(conf)
        if not ok:
            raise Fail(why)
    if a.upload and not a.url and hosts.host_of(conf, device) == "rclone" \
            and hosts.can_link(hosts.remote(conf, device)) is False:
        raise Fail("%s can't make public download links: pass --url, or pick another remote (`upload --setup`)"
                   % hosts.remote(conf, device))
    key = release_key(info)
    imgs_mode = resolve_imgs_upload_choice(a, conf, device) if a.boot_zip else "zip"
    imgs_sub = hosts.imgs_folder(conf, device, version, a.imgs_folder)
    if a.upload:
        host = hosts.host_of(conf, device)
        boot_files, imgs_tmp = prepare_boot_zip_artifacts(a.boot_zip, imgs_mode)
        files = [a.zip] + boot_files + a.extra
        tmp = None
        try:
            steps = a.instructions or published_instructions(device)
            if host == "sourceforge" and steps and read(steps).strip() and sf_readme_on(conf):
                import tempfile
                tmp = tempfile.mkdtemp(prefix="alch3my-readme-")
                with open(os.path.join(tmp, "README.md"), "w", encoding="utf-8") as f:
                    f.write(with_this_build(read(steps), device, version, a.zip))
                files.append(os.path.join(tmp, "README.md"))
            elif host == "sourceforge":
                files = _alch3my_exclude_sf_readme(files)
            upload_files(conf, device, folder, files, imgs_sub, key, a.reupload, may_move=True)
        except hosts.HostError as e:
            raise Fail(str(e))
        finally:
            for t in (tmp, imgs_tmp):
                if t:
                    shutil.rmtree(t, ignore_errors=True)
    try:
        url = a.url or hosts.link(conf, device, version, folder, info["filename"], planned=bool(a.out))
    except hosts.HostError as e:
        raise Fail(str(e))

    src_json = os.path.join(REPO, "builds", a.variant, device + ".json")
    old = []
    if os.path.isfile(src_json):
        try:
            old = json.loads(read(src_json)).get("response", [])
        except Exception:
            print(" NOTE: the old %s wasn't valid JSON; starting it fresh" % os.path.relpath(src_json, REPO))
    recovery = conf_for(conf, "RECOVERY", device)
    if not recovery:
        if a.boot_url:
            recovery = a.boot_url
        elif a.boot_zip:
            try:
                recovery = imgs_link(conf, device, version, folder, a.boot_zip, imgs_mode, planned=bool(a.out), sub=imgs_sub)
            except hosts.HostError as e:
                print(" %sNo link for the boot images: %s%s" % (C["y"], e, C["0"]))
                recovery = ""
            if not recovery:
                print(" %sNo IMGs link in the Updater: separate .img files on %s have no folder page. "
                      "Use --imgs-mode zip or both for the IMGs button.%s"
                      % (C["y"], hosts.NAMES[hosts.host_of(conf, device)].split(" (")[0], C["0"]))
        else:
            same = next((e for e in old if e.get("filename") == info["filename"]), None)
            recovery = (same or {}).get("recovery", "")
    entry = make_entry(conf, device, info, version, url, recovery, style)
    probs = validate(entry, style)
    if probs:
        raise Fail("the entry wouldn't load in the Updater: " + "; ".join(probs))

    jpath = os.path.join(a.out, device + ".json") if a.out else src_json
    os.makedirs(os.path.dirname(jpath), exist_ok=True)
    entries_ = [entry] + [e for e in old if e.get("filename") != entry["filename"]]
    entries_.sort(key=lambda e: e.get("timestamp", 0), reverse=True)
    with open(jpath, "w", encoding="utf-8") as f:
        json.dump({"response": entries_[:max(1, a.keep)]}, f, indent=2)
        f.write("\n")
    show = (lambda p: p) if a.out else (lambda p: os.path.relpath(p, REPO))
    print(" wrote %s" % show(jpath))
    changed = [jpath]

    given = a.changelog_text or (read(a.changelog) if a.changelog else "")
    dev_l = device_part(read(a.device_notes)) if a.device_notes else device_part(given)
    if a.git_changelog and not a.device_notes:
        days = a.days or int(conf.get("CHANGELOG_DAYS") or 4)
        made, repos = make_notes(a.git_changelog, device, days, a.target_dir)
        dev_l = dev_l or made
        if a.out:
            full = os.path.join(a.out, device + "-git-changelog.txt")
            with open(full, "w", encoding="utf-8") as f:
                for proj, commits in repos:
                    f.write("%s\n%s\n" % (proj, "".join("  %s %s\n" % c for c in commits)))
            print(" wrote %s" % full)
    if a.out:
        notes = os.path.join(a.out, device + "-notes.txt")
        with open(notes, "w", encoding="utf-8") as f:
            f.write("\n".join([DEVICE] + dev_l) + "\n" if dev_l else "")
        print(" wrote %s" % notes)
    src = release_source(version)
    src_l = src[1] if src else []
    log, log_title = write_changelog(device, version, dev_l, a.out,
                                     again=bool(old) and old[0].get("filename") == info["filename"])
    if log:
        changed.append(log)
        print(" wrote %s" % show(log))
    if not log_title:
        print(" no changes just for this phone, so its changelog gets nothing for this build")

    ip = os.path.join(REPO, "instructions", device + ".md")
    if a.instructions and not a.out and read(a.instructions).strip() != (read(ip).strip() if os.path.isfile(ip) else ""):
        os.makedirs(os.path.dirname(ip), exist_ok=True)
        shutil.copy(a.instructions, ip)
        changed.append(ip)
        print(" wrote %s" % show(ip))
    if a.out:
        print(" Nothing in the OTA repo changed. To release this build, run: upload")
        return 0

    branch = conf.get("OTA_BRANCH", "17")
    if a.commit or a.push:
        rel = sorted(set(os.path.relpath(p, REPO) for p in changed))
        steps = [(["git", "-C", REPO, "add"] + rel, None),
                 (["git", "-C", REPO, "commit", "-q", "-m", release_title(conf, [device], version),
                   "-m", "Source changelog: %s\nDevice changelog: %s" % (src[0] if src else "none", log_title or "none")],
                  "Committed")]
        for cmd, done in steps:
            if done == "Committed" and subprocess.run(["git", "-C", REPO, "diff", "--cached", "--quiet"]).returncode == 0:
                print(" %s✔ Nothing new to commit: the OTA repo already has this%s" % (C["g"], C["0"]))
                continue
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode != 0:
                print((r.stdout + r.stderr).strip())
                raise Fail("%s failed: fix that, then run upload again and pick \"OTA update only\""
                           % " ".join(cmd[3:5]))
            if done:
                print(" %s✔ %s: %s%s  %s(%s)%s" % (C["g"], done, release_title(conf, [device], version), C["0"],
                                                  C["d"], ", ".join(rel), C["0"]))
        if a.push:
            ok, why = push_ota(conf)
            if not ok:
                print(why)
                raise Fail("the push failed; it's committed in vendor/OTA. Run upload --pr: it pushes "
                           "when it can, or opens a pull request from your fork")
            print(" %s✔ Pushed to GitHub (OTA, branch %s)%s" % (C["g"], branch, C["0"]))
    url = "https://raw.githubusercontent.com/Alch3myOS/OTA/refs/heads/%s/builds/%s/%s.json" % (
        branch, a.variant, device)
    if a.post and github_posts(conf):
        print(" %sTelegram: GitHub posts it when the push lands (TG_POST_FROM=github).%s" % (C["d"], C["0"]))
    elif a.post:
        post_card(device, entry, src_l, dev_l, info, key=key, repost=a.repost)
    post = announcement(conf, [(device, entry, dev_l)], src_l)
    post_path = os.path.join(os.path.dirname(os.path.abspath(a.zip)), device + "-announcement.txt")
    with open(post_path, "w", encoding="utf-8") as f:
        f.write(post)
    if a.quiet_end:
        return 0
    if a.push:
        shown = os.path.relpath(post_path) if not os.path.relpath(post_path).startswith("..") else post_path
        print("\n %sAnnouncement%s %s(ready to paste in Telegram; saved as %s)%s" % (
            C["b"], C["0"], C["d"], shown, C["0"]))
        print("   " + post.rstrip().replace("\n", "\n   "))
        print("\n %s⚗  Released!%s Phones on %s see it in Settings > System > Updater within a few minutes."
              % (C["b"] + C["m"], C["0"], device))
        print("    %s%s%s" % (C["d"], url, C["0"]))
    else:
        print(" Done. Push vendor/OTA when you're ready. Updater URL: %s" % url)
    return 0


TOP = os.path.dirname(os.path.dirname(REPO))
LOCAL_CONF = os.path.expanduser("~/.config/alch3my/release.conf")


GUIDES = {
    "build": """Which build to release: the Alch3myOS zips in out/target/product/<phone>/, newest first.
  None there yet, or not the one you want?
    1. . build/envsetup.sh
    2. lunch <your phone's target>      (e.g. lunch alch3my_grizzly-bp2a-user)
    3. m bacon                          (the zip lands in out/target/product/<phone>/)
    4. upload""",
    "screen": """Everything is filled in already. Look it over, then:
  Enter   releases it: uploads the files, updates the Updater and the website, pushes. What has
          nothing new in it (the changelog, the install steps) stays exactly as it is
  1-8     changes that line; you come back here afterwards
  t       sends it to your tester group first, with a poll. Later: upload --public
  u       only uploads the files; phones aren't told
  o       the files are online already: only tells the phones
  d       dry run: shows every step and what phones would get, changes nothing. Good first try.
  q       stops; nothing has changed
  A ✗ shows what isn't ready yet. Press Enter and it offers to fix it, or says how.""",
    "what": """What goes online:
  ROM             what people flash and what the Updater downloads.
  Boot images     boot, init_boot, vendor_boot, dtbo, vendor_kernel_boot, taken out of the ROM zip
                  itself (so they're the release-signed ones). People need them to flash from
                  stock, and to root (patch init_boot.img).
  Each on its own: they get a folder inside the phone's, and the Updater's IMGs button opens it.
  One zip: <phone>-imgs.zip, and the button downloads it.
  It starts with what the phone's last release had. For good: IMGS_UPLOAD_MODE in tools/release.conf""",
    "imgs": """How the IMGs go up:
  One zip               <phone>-imgs.zip: one download; the Updater's IMGs button links it.
  Separate .img files   each image its own download, in a folder of their own (on SourceForge the
                        IMGs button opens it; on Google Drive and the like there's no IMGs button).
  Both                  the zip and the files.
  Set it for good in tools/release.conf: IMGS_UPLOAD_MODE=zip | extract | both (or _<phone>).""",
    "instructions": """The flashing steps people see on the website (install.html?device=<phone>).
  Leave them     what's on the website stays exactly as it is. It starts there, every time: the
                 website puts the newest build's file name in them by itself.
  Write them     the standard steps for this phone, its stock build and how its boot images go up.
  Edit them      opens them in your editor (nano unless EDITOR says otherwise); plain Markdown.
  Remove them    the website shows its own standard steps again.
  upload says so on the screen when they name another stock build or other images than this ROM has.""",
    "links": """The buttons under the update in the phone's Updater (empty ones aren't shown):
  Telegram group, Forum / XDA thread, Donations.
  e) edit, then for each: Enter keeps it, a link changes it, - removes it. https:// can be left out.
  For one phone or every phone; saved for next time (in ~/.config/alch3my/release.conf).
  The IMGs button is filled in for you when you upload them.""",
    "where": """Where the phone's files go. It starts in the phone's own folder: upload knows the phone from the
  build. The tree shows what lands where, and under it are the folders the phone has already.
  Enter   it's right
  1-9     that folder instead
  a name  a new folder in the phone's own one, like beta or beta/{version}. The phone's codename
          alone means right in it
  /name   one outside it, from the project's home ({device} and {version} get filled in)
  i       the folder the separate .img files get inside it (- for none). It's made for you
  s       from now on, always the way it is now
  h       another place for this phone (SourceForge, Google Drive..., your server, by hand)
  c       check the login and make the folder now, before the upload""",
    "sourceforge": """SourceForge, set up once:
  1. Make an account at sourceforge.net, and ask the project lead to add it to the
     alch3myos project (Admin > User Permissions).
  2. An SSH key: setup makes one if you have none (~/.ssh/id_ed25519.pub).
  3. Paste that key at sourceforge.net > Account > SSH Settings (the whole line).
  4. upload --setup, choose SourceForge, give your SourceForge username.
  It checks the login; ✔ means you're done.""",
    "rclone": """Google Drive, OneDrive, Dropbox, MEGA, pCloud... with rclone, set up once:
  1. Install it:  sudo apt install rclone   (or: curl https://rclone.org/install.sh | sudo bash)
  2. rclone config  ->  n (new remote)  ->  a name (gdrive)  ->  the service (Google Drive is "drive")
     ->  Enter through the rest  ->  log in when the browser opens  ->  q to quit.
     No browser on this machine (a server)? Say n to auto config and follow what it prints.
  3. upload --setup, choose rclone, pick the remote and the folder.
  The login expired?  rclone config reconnect gdrive:""",
    "server": """Your own server, set up once:
  1. You can SSH into it without a password:  ssh-copy-id you@yourserver
     (no key yet? ssh-keygen -t ed25519 first). Test it: ssh you@yourserver true
  2. It serves the upload folder on the web (nginx, Apache, Caddy...), so files have a link.
  3. upload --setup, choose Your own server:
       Upload to:    you@yourserver:/var/www/files/{device}/{version}
       Web address:  https://files.example.com/{device}/{version}""",
    "manual": """By hand: upload the files anywhere you like (a browser upload is fine). upload makes them
  (the ROM zip, and the boot images zip next to it in out/), then asks for each one's link.
  Use a link that downloads the file itself, so the phone's Updater can fetch it.""",
    "device": """What's new: only this phone's own changes (device tree, kernel, vendor blobs). It's what
  its Updater and the website's Device changelog show.
  Enter  use them      e  edit      r  make them again from recent commits      n  none
  With none, nothing is written: its changelog stays as it is.
  What changed for every phone isn't written here: it comes from changelogs/source.txt, which only
  the project leads write. upload shows it in the Telegram post by itself and never changes it.""",
    "testers": """Testers first: the people who try your build before everyone gets it.
  upload --testers (or t on the screen) puts the build in a testing folder. The Updater, the website
  and the channel don't change. Then, whichever you picked:
    I send it to them   no bot needed. It writes the message, and a link that opens Telegram with it
                        filled in. Works for any chat, Discord and WhatsApp too.
    My bot posts it     in your tester group, with a poll. A bot is yours alone: @BotFather > /newbot
                        > copy the token. Then a link adds it to your group with one tap.
  They're happy? upload --public shows the votes, moves the files out of the testing folder and
  releases that same build. Nothing is uploaded twice.
  Another way later: upload --setup.
  The testing folder isn't linked anywhere, but someone who looks through your files can find it.""",
    "undo": """Pull a release back:
  The phone's Updater, its changelog and the website go back to the build before it, and the Telegram
  post says it was pulled back. The ROM moves to a pulled-back folder, so old links stop working.
  Phones that installed it already stay on it (an Updater never goes back) and get your next build.
  Run upload undo again to put the release back.""",
    "add": """A new phone, of any brand: its codename (what `lunch alch3my_<codename>` uses), its name as people
  know it, and who maintains it. Then the Updater, the website and the changelog are ready for its
  first release. Get its repos with: getphone <codename>""",
    "gitpush": """Releases reach GitHub one of two ways:
  Push access (the project leads): upload pushes to Alch3myOS/OTA itself.
  Everyone else: upload opens a pull request from your fork, and it's live once a lead merges it.
  Both need the GitHub CLI signed in, once:
    sudo apt install gh            (other systems: https://cli.github.com)
    gh auth login                  (GitHub.com, HTTPS, log in with the browser)
    gh auth setup-git              (lets git push with that login)
  upload --setup does all of it for you. Already committed? upload --pr sends it.""",
    "git": """git needs your name and email to commit the release (once per machine):
  git config --global user.name "Your Name"
  git config --global user.email you@example.com""",
    "telegram": """Telegram posting, set up once:
  1. The bot: use the project's (ask the lead for its token) or make one: talk to @BotFather,
     send /newbot, copy the token. It's a password: only type it into upload --setup.
  2. The release channel: channel info > Administrators > Add admin > your bot, with
     "Post messages" (and "Edit messages of others" to pin). A group: admin with "Pin messages".
  3. A test group: a private group with just you and the bot.
  4. upload --setup: at the chat questions, f finds the IDs (post in the chat, press Enter, pick it).
  Check the post any time:  upload check   (send it to your test group: upload test)""",
    "checks": """Checks before anything changes:
  newer than the build phones have   the Updater only offers a newer build
  login works                         the upload can't fail halfway on a bad login
  can push to GitHub                  the release reaches phones
  A ✗ shows how to fix it, and offers to fix it now where it can.""",
    "phones": """The codenames you release (grizzly, kodiak, tokay...), space between. Their files can each go
  to a different place in the next step.""",
}
CURRENT = [""]


def topic(name):
    """The step we're on: ? at its questions shows its walkthrough."""
    CURRENT[0] = name


def guide(name=None, why=None):
    name = name or CURRENT[0]
    text = GUIDES.get(name)
    if not text:
        print("   %sNo walkthrough for this step; see vendor/OTA/README.md.%s" % (C["d"], C["0"]))
        return
    print()
    if why:
        print(" %s%s%s" % (C["y"], why, C["0"]))
    print(" %s┌ how to%s" % (C["c"], C["0"]))
    for line in text.splitlines():
        print(" %s│%s %s" % (C["c"], C["0"], line.rstrip()))
    print(" %s└%s" % (C["c"], C["0"]))


def ask(prompt, default=""):
    while True:
        try:
            ans = input(" %s%s%s " % (C["b"], prompt, C["0"])).strip()
        except EOFError:
            raise Fail("cancelled; nothing was changed")
        if ans == "?":
            guide()
            continue
        return ans or default


def forget_keys():
    """Drops what was typed before now, so an extra Enter never answers a question that wasn't there yet."""
    if sys.stdin.isatty():
        try:
            import termios
            termios.tcflush(sys.stdin, termios.TCIFLUSH)
        except (ImportError, OSError, ValueError):
            pass


def yes(prompt, default=True):
    while True:
        a = ask("%s [%s]" % (prompt, "Y/n" if default else "y/N")).lower()
        if not a:
            return default
        if a in ("y", "yes", "n", "no"):
            return a.startswith("y")


def pick(prompt, options, default=1):
    """options: [(label, detail)]; returns the 0-based index."""
    for i, (label, detail) in enumerate(options, 1):
        print("   %s%d)%s %s%s" % (C["c"], i, C["0"], label, ("  " + C["d"] + detail + C["0"]) if detail else ""))
    while True:
        a = ask("%s [%d]:" % (prompt, default), str(default))
        if a.isdigit() and 1 <= int(a) <= len(options):
            return int(a) - 1
        print("   pick 1-%d" % len(options))


def ago(t):
    s = time.time() - t
    return "just now" if s < 90 else "%dm ago" % (s // 60) if s < 5400 else \
        "%dh ago" % (s // 3600) if s < 172800 else "%dd ago" % (s // 86400)


def find_builds(device=None):
    out = os.environ.get("OUT_DIR") or os.path.join(TOP, "out")
    found = []
    base = os.path.join(out, "target", "product")
    for dev in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        if device and dev != device:
            continue
        d = os.path.join(base, dev)
        for f in os.listdir(d):
            if NAME_RE.match(f) and not f.endswith(("-boot-images.zip", "-imgs.zip")):
                p = os.path.join(d, f)
                found.append((os.path.getmtime(p), dev, p))
    return [(dev, p) for _, dev, p in sorted(found, reverse=True)]


def build_variant(out_dir):
    for p in ("product/etc/build.prop", "system/build.prop"):
        f = os.path.join(out_dir, p)
        if os.path.isfile(f):
            for line in read(f).splitlines():
                if line.startswith("ro.alch3my.package.type="):
                    return "vanilla" if line.split("=", 1)[1].upper().startswith("VANILLA") else "gapps"
    return "gapps"


def payload_boot_images(rom):
    """The boot images the ROM zip's payload carries (none if it can't be read)."""
    try:
        return payload.boot_images(rom)
    except (payload.PayloadError, OSError, zipfile.BadZipFile):
        return []


def boot_zip_name(conf, device, version, rom):
    """The boot images zip's name: BOOT_ZIP_NAME_FORMAT in release.conf, default {device}-imgs.zip
    Also {version}, {date} (YYYYMMDD), {rom} (zip name, no .zip)."""
    fmt = conf_for(conf, "BOOT_ZIP_NAME_FORMAT", device) or "{device}-imgs.zip"
    for k, v in (("device", device), ("version", version or ""),
                 ("date", datetime.date.today().strftime("%Y%m%d")), ("rom", os.path.basename(rom)[:-4])):
        fmt = fmt.replace("{%s}" % k, v)
    return fmt if fmt.endswith(".zip") else fmt + ".zip"


def make_boot_zip(rom, name):
    """Zips the boot images the ROM zip itself installs: taken out of its payload.bin (release-signed,
    exactly what sideloading the zip writes), each checked against the payload's own hash.
    Not the copies in out/: those aren't always the same images."""
    import tempfile
    dest = os.path.join(os.path.dirname(rom), name)
    tmp = tempfile.mkdtemp(prefix="alch3my-boot-")
    try:
        print(" Taking the boot images out of %s ..." % os.path.basename(rom))
        try:
            imgs = payload.extract(rom, tmp)
        except payload.PayloadError as e:
            raise Fail("couldn't take the boot images out of the ROM zip: %s" % e)
        if not imgs:
            raise Fail("the ROM zip's payload has no boot images")
        print(" Packing %s (checked against the payload) ..." % ", ".join(os.path.basename(i) for i in imgs))
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
            for i in imgs:
                z.write(i, os.path.basename(i))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return dest


def save_local(key, value):
    """Sets KEY=value in your own settings file (value None removes the key)."""
    os.makedirs(os.path.dirname(LOCAL_CONF), exist_ok=True)
    lines = [l for l in (read(LOCAL_CONF).splitlines() if os.path.isfile(LOCAL_CONF) else [])
             if not l.startswith(key + "=")]
    if value is not None:
        lines.append("%s=%s" % (key, value))
    with open(LOCAL_CONF, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def edit(path):
    if not os.path.isfile(path):
        open(path, "w", encoding="utf-8").close()
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or \
        next((e for e in ("nano", "vim", "vi") if shutil.which(e)), None)
    if not editor:
        raise Fail("no editor found; set EDITOR, or edit %s yourself" % path)
    subprocess.call(editor.split() + [path])


def show_lines(lines, limit=10):
    for l in lines[:limit]:
        print("   " + l)
    if len(lines) > limit:
        print("   %s... and %d more%s" % (C["d"], len(lines) - limit, C["0"]))


def notes_step(model, path, remake, days):
    """The phone's own changes: see them, make them again, edit or drop them."""
    topic("device")
    while True:
        ls = device_part(read(path)) if os.path.isfile(path) else []
        print("\n %sWhat's new for the %s%s  %s(%d change%s; this is what its Updater shows)%s" % (
            C["b"], model, C["0"], C["d"], len(ls), "" if len(ls) == 1 else "s", C["0"]))
        show_lines(ls, 30) if ls else print("   %s(nothing just for this phone, so nothing is added to its changelog)%s" % (C["d"], C["0"]))
        a = ask("Enter) use %s   e) edit   r) again from the last %d days   n) none   ?) help  >" % (
            "them" if ls else "that", days)).lower()
        if a == "e":
            if not ls:
                write_lines(path, [])
            edit(path)
            if not device_part(read(path)):
                write_lines(path, [])
        elif a == "r":
            made = remake()
            if made:
                write_lines(path, made)
            else:
                print("   %sNo commits just for this phone in the last %d days.%s" % (C["y"], days, C["0"]))
        elif a == "n":
            write_lines(path, [])
            return
        elif a == "":
            return
        else:
            print("   %sPick one of the letters above, or press Enter.%s" % (C["y"], C["0"]))


def write_lines(path, lines):
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines).strip() + "\n" if lines else "")


def links_step(conf, devices):
    """The buttons the Updater shows: see them, change them for one phone or for every phone."""
    topic("links")
    while True:
        print("\n %sLinks in the Updater%s  %s(buttons under the update; empty ones are left out of the JSON)%s"
              % (C["b"], C["0"], C["d"], C["0"]))
        for d in devices:
            if len(devices) > 1:
                print("   %s%s%s" % (C["c"], d, C["0"]))
            for k in LINK_KEYS:
                v = tgpost.web_link(conf_for(conf, k.upper(), d))
                print("   %-20s %s" % (LINK_LABELS[k], v if v else C["d"] + "-" + C["0"]))
        print("   %-20s %s" % ("IMGs", C["d"] + "linked for you when you upload them" + C["0"]))
        a = ask("Enter) keep   e) edit   ?) help  >").lower()
        if a != "e":
            return
        who = devices[0]
        if len(devices) > 1:
            c = pick("Change them for", [(d, "") for d in devices] + [("Every phone", "")], len(devices) + 1)
            who = None if c == len(devices) else devices[c]
        elif not yes("Only for %s? (n = for every phone)" % who):
            who = None
        print("   %sEnter keeps a link, - removes it.%s" % (C["d"], C["0"]))
        for k in LINK_KEYS:
            cur = conf_for(conf, k.upper(), who or devices[0])
            v = ask("%s [%s]:" % (LINK_LABELS[k], cur or "-"), "\0")
            if v == "\0":
                continue
            v = "" if v == "-" else tgpost.web_link(v)
            while v and not WHOLE_LINK.match(v):
                v = tgpost.web_link(ask("That isn't a link. %s (Enter: none):" % LINK_LABELS[k])).strip("-")
            key = k.upper() + ("_" + who if who else "")
            conf[key] = v
            save_local(key, v)
            if not who:
                for d in devices:
                    conf.pop("%s_%s" % (k.upper(), d), None)
                    save_local("%s_%s" % (k.upper(), d), None)
        print("   %s✔ Saved in %s%s" % (C["g"], LOCAL_CONF.replace(os.path.expanduser("~"), "~"), C["0"]))


def tick(ok, good, bad=None):
    print("   %s %s" % (C["g"] + "✔" + C["0"] if ok else C["y"] + "✗" + C["0"], good if ok or bad is None else bad))
    return ok


def keep(cur, secret=False):
    if not cur:
        return ""
    return " [%s]" % (cur[:6] + "…" if secret and len(cur) > 10 else cur)


HOST_ORDER = ["sourceforge", "rclone", "server", "manual"]
HOST_DETAIL = {"sourceforge": "the Alch3myOS project; your SourceForge account must be added to it",
               "rclone": "Google Drive, OneDrive, Dropbox, MEGA, pCloud... (uses rclone)",
               "server": "a server you can SSH into that also serves the files on the web",
               "manual": "upload anywhere yourself, then paste the links"}


def setup_host(conf, device, devs):
    """Asks where one phone's files go (device None: every phone in devs). Saves and checks it."""
    sfx = "_" + device if device else ""
    first = device or devs[0]

    def put(key, value):
        conf[key + sfx] = value
        save_local(key + sfx, value)
        if not device:
            for d in devs:
                conf.pop("%s_%s" % (key, d), None)
                save_local("%s_%s" % (key, d), None)

    while True:
        topic("where")
        print("\n %sWhere %s's files go%s" % (C["b"], device or ("every phone" if len(devs) > 1 else first), C["0"]))
        cur = hosts.host_of(conf, first) if conf_for(conf, "UPLOAD_HOST", first) or conf.get("SF_USER") else None
        c = pick("Choice", [(hosts.NAMES[h], HOST_DETAIL[h]) for h in HOST_ORDER],
                 HOST_ORDER.index(cur) + 1 if cur else 1)
        host = HOST_ORDER[c]
        topic(host)
        print("   %s(? at the next questions: how to set up %s)%s" % (C["d"], hosts.NAMES[host].split(" (")[0], C["0"]))
        put("UPLOAD_HOST", host)
        if host == "sourceforge":
            user = ask("Your SourceForge username%s:" % keep(conf.get("SF_USER")), conf.get("SF_USER", ""))
            if user:
                conf["SF_USER"] = user
                save_local("SF_USER", user)
            keys = sorted(glob.glob(os.path.expanduser("~/.ssh/id_*.pub")))
            if not keys and yes("You have no SSH key yet. Make one now?"):
                os.makedirs(os.path.expanduser("~/.ssh"), mode=0o700, exist_ok=True)
                subprocess.call(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", os.path.expanduser("~/.ssh/id_ed25519")])
                keys = sorted(glob.glob(os.path.expanduser("~/.ssh/id_*.pub")))
            if keys:
                print("   %sSourceForge needs this key (once): sourceforge.net > Account > SSH Settings, paste:%s" % (C["d"], C["0"]))
                print("   " + read(keys[0]).strip())
            print("   %sEvery phone has a folder of its own there, and its files go inside it.%s" % (C["d"], C["0"]))
            tpl = ask("Folder ({device} and {version} get filled in)%s:" % keep(hosts.usual(conf, first)), hosts.usual(conf, first))
            put("SF_PATH", hosts.in_phone(tpl, first))
            print("   %s" % hosts.describe(conf, first, "{version}", hosts.where(conf, first, "{version}")))
        elif host == "rclone":
            while not shutil.which("rclone"):
                print("   rclone isn't installed. Install it in another terminal:\n"
                      "     sudo -v ; curl https://rclone.org/install.sh | sudo bash\n"
                      "   (or: sudo apt install rclone)")
                if not yes("Installed it?"):
                    return False
            rs = hosts.remotes()
            if not rs:
                print("   No rclone remote yet. In the next screen: n (new remote), name it (gdrive), pick the\n"
                      "   service (Google Drive is \"drive\"), Enter through the rest, log in in the browser, q to quit.")
                if yes("Open rclone config now?"):
                    subprocess.call(["rclone", "config"])
                rs = hosts.remotes()
                if not rs:
                    continue
            cur_r = hosts.remote(conf, first)
            c = pick("Which remote?", [(r, "") for r in rs], rs.index(cur_r) + 1 if cur_r in rs else 1)
            put("RCLONE_REMOTE", rs[c])
            tpl = ask("Folder in %s ({device} and {version} get filled in)%s:" % (
                rs[c], keep(conf_for(conf, "RCLONE_PATH", first) or "Alch3myOS/{device}/{version}")),
                conf_for(conf, "RCLONE_PATH", first) or "Alch3myOS/{device}/{version}")
            put("RCLONE_PATH", tpl.rstrip("/"))
            print("   %sEach file gets a public link (rclone link). Google Drive and Dropbox links are made into\n"
                  "   direct downloads, so the phone's Updater can fetch them.%s" % (C["d"], C["0"]))
        elif host == "server":
            dest = ask("Upload to (you@host:/folder, {device} and {version} get filled in)%s:" % keep(
                conf_for(conf, "SERVER_DEST", first)), conf_for(conf, "SERVER_DEST", first))
            url = ask("The web address of that folder (https://..., same placeholders)%s:" % keep(
                conf_for(conf, "SERVER_URL", first)), conf_for(conf, "SERVER_URL", first))
            put("SERVER_DEST", dest.rstrip("/"))
            put("SERVER_URL", url.rstrip("/"))
        ok, msg = hosts.check(conf, first)
        if not tick(ok, msg):
            guide(host)
        if ok or not yes("Change it?", True):
            return ok


def find_chats(token, only=()):
    """The chats the bot has seen lately (getUpdates): [(id, title)]. only: just these types."""
    r = tgpost.Tg(token).call("getUpdates", {"allowed_updates": ["message", "channel_post", "my_chat_member"]})
    seen = {}
    for u in r.get("result") if isinstance(r.get("result"), list) else []:
        for k in ("message", "channel_post", "my_chat_member", "edited_message", "edited_channel_post"):
            ch = (u.get(k) or {}).get("chat")
            if ch and (not only or ch.get("type") in only):
                seen[str(ch["id"])] = ch.get("title") or ch.get("username") or ch.get("first_name") or ch.get("type")
    return list(seen.items())


def ask_chat(token, prompt, cur):
    while True:
        v = ask("%s%s  (f = find it for me):" % (prompt, keep(cur)), cur)
        if v.lower() != "f":
            return v
        print("   Post any message in that chat now (in a channel the bot must be an admin), then press Enter.")
        ask("")
        found = find_chats(token)
        if not found:
            print("   %sThe bot hasn't seen any chat yet. Is it in the chat? Post again, then f.%s" % (C["y"], C["0"]))
            continue
        c = pick("Which one?", [(title, cid) for cid, title in found] + [("None of these", "")])
        if c < len(found):
            return found[c][0]


def ask_token(tconf):
    """Your bot's token, checked and saved. "" when you gave none."""
    while True:
        tok = ask("Bot token%s:" % keep(tconf.get("TG_TOKEN"), True), tconf.get("TG_TOKEN", ""))
        if not tok:
            return ""
        me = tgpost.Tg(tok).call("getMe", {})
        if tick(me.get("ok"), "the bot is @%s" % (me.get("result") or {}).get("username", "?"),
                "that token doesn't work (%s): copy the whole line @BotFather gave you, like 123456:ABC-..."
                % me.get("description")):
            save_local("TELEGRAM_BOT_TOKEN", tok)
            os.chmod(LOCAL_CONF, 0o600)
            return tok


def find_group(token):
    """A group for your bot: one it's in already, or one you add it to with a tap. Returns its ID, or ""."""
    import select
    kinds = ("group", "supergroup")
    known = find_chats(token, kinds)
    if known:
        c = pick("Your tester group", [(title, cid) for cid, title in known] + [("Another one", "")])
        if c < len(known):
            return known[c][0]
    me = (tgpost.Tg(token).call("getMe", {}).get("result") or {}).get("username", "")
    print("\n   Open this link, pick your tester group and tap Add:\n     %shttps://t.me/%s?startgroup=testers%s\n"
          "   %sWaiting for it. Or type the group's @name or its ID (-100...). Enter stops.%s" % (
              C["b"], me, C["0"], C["d"], C["0"]))
    for _ in range(100):
        new = [g for g in find_chats(token, kinds) if g not in known]
        if new:
            return new[0][0]
        if select.select([sys.stdin], [], [], float(os.environ.get("FIND_WAIT") or 3))[0]:
            return ask("")
    print("   %sNot found. Run it again once the bot is in the group.%s" % (C["y"], C["0"]))
    return ""


def ask_testers(tconf):
    """How your testers get a build: the ID of the group your bot posts to, tgpost.SELF, or "" when
    that wasn't decided."""
    topic("testers")
    tok, cur = tconf.get("TG_TOKEN"), tconf.get("TG_TESTERS_CHAT_ID")
    print("\n %sYour testers%s  %s(asked once; change it with upload --setup)%s" % (C["b"], C["0"], C["d"], C["0"]))
    c = pick("How do they get a build?", [
        ("I send it to them", "no bot needed: upload writes the message, for any chat"),
        ("My bot posts it", "in your group, with a poll that upload reads" + ("" if tok else "; making a bot takes a minute"))],
        2 if tok and cur != tgpost.SELF else 1)
    if c == 0:
        chat = tgpost.SELF
    else:
        if not tok:
            print("   In Telegram, talk to @BotFather, send /newbot, and copy the token it gives you.")
            tok = ask_token(tconf)
        chat = find_group(tok) if tok else ""
        if chat:
            r = tgpost.Tg(tok).call("getChat", {"chat_id": chat})
            found = r.get("result") or {}
            public = set(tgpost.targets_for(tconf, "")) | {tgpost.simple_conf(
                os.path.join(HERE, "release.conf")).get("TELEGRAM_CHAT_ID", "")}
            if {str(found.get("id")), "@" + (found.get("username") or "").lower()} & {c.lower() for c in public if c}:
                tick(False, "", "that's where releases go: your testers need a group of their own")
                chat = ""
            elif not tick(r.get("ok"), "Your bot posts in %s" % (found.get("title") or chat),
                          "the bot can't see %s (%s)" % (chat, r.get("description"))):
                chat = ""
    if chat:
        save_local("TELEGRAM_TESTERS_CHAT_ID", chat)
        os.chmod(LOCAL_CONF, 0o600)
    return chat


def setup_telegram(conf, devs):
    """Bot token, release chats and a test chat, each checked. Returns True when posting can work."""
    tconf = tgpost.settings()
    topic("telegram")
    print("\n %sTelegram%s  %s(release posts look the same for everyone: telegram/ in this repo)%s" % (
        C["b"], C["0"], C["d"], C["0"]))
    print("   1. In Telegram, talk to @BotFather: /newbot, and copy the token. (Already have the\n"
          "      project's bot? Ask for its token instead.)\n"
          "   2. Add the bot to the release channel as an admin that can post (and edit, to pin).\n"
          "   3. For test posts, make a private group with just you and the bot.")
    tok = ask_token(tconf)
    if not tok:
        return False
    official = tgpost.simple_conf(os.path.join(HERE, "release.conf")).get("TELEGRAM_CHAT_ID", "")
    if official:
        print("   %sThe project's channel is %s (from tools/release.conf); add your own chats with commas.%s"
              % (C["d"], official, C["0"]))
    chat = ask_chat(tok, "Where release posts go (@channel or -100… id)", tconf.get("TG_CHAT_ID", ""))
    if chat and chat != official:
        save_local("TELEGRAM_CHAT_ID", chat)
    test = ask_chat(tok, "Your test chat (optional)", tconf.get("TG_TEST_CHAT_ID", ""))
    if test:
        save_local("TELEGRAM_TEST_CHAT_ID", test)
    os.chmod(LOCAL_CONF, 0o600)
    tick(True, "Saved in %s (only you can read it, never committed)" % LOCAL_CONF.replace(os.path.expanduser("~"), "~"))
    if test and devs and yes("Send a test post to %s now?" % test):
        tgpost.main(["test", devs[0]])
    return bool(chat or official)


def setup():
    """`upload --setup`: what one maintainer needs, once. Each part is checked; run it again any time."""
    print("\n %s⚗  Alch3myOS release setup%s" % (C["b"] + C["m"], C["0"]))
    print("   %sYour answers go in %s: yours only, never committed.%s" % (
        C["d"], LOCAL_CONF.replace(os.path.expanduser("~"), "~"), C["0"]))
    print("   %sType ? at any question for a walkthrough of that step.%s" % (C["d"], C["0"]))
    conf = load_conf(os.path.join(HERE, "release.conf"))
    branch = conf.get("OTA_BRANCH", "17")

    print("\n %s1. Git%s  %s(the OTA update is a commit to this repo)%s" % (C["b"], C["0"], C["d"], C["0"]))
    topic("git")
    name, email = _git(REPO, "config", "user.name").strip(), _git(REPO, "config", "user.email").strip()
    if not name or not email:
        name = ask("Your name for commits%s:" % keep(name), name)
        email = ask("Your email for commits%s:" % keep(email), email)
        if name and email:
            subprocess.run(["git", "config", "--global", "user.name", name])
            subprocess.run(["git", "config", "--global", "user.email", email])
    tick(bool(name and email), "commits as %s <%s>" % (name, email), "git needs a name and email")
    can_push, _ = can_push_ota(conf)
    if not tick(can_push, "can push to GitHub (OTA, branch %s)" % branch,
                "can't push to Alch3myOS/OTA: your releases go to pull requests from your fork"):
        gh_ok, who = gh_status()
        if gh_ok:
            subprocess.run(["gh", "auth", "setup-git", "--hostname", "github.com"], capture_output=True)
            if not can_push_ota(conf)[0]:
                tick(True, "pull requests from your fork, as %s (GitHub CLI)" % who)
        elif yes("Set up the GitHub CLI (gh) for that now?"):
            setup_gh()
        if can_push_ota(conf)[0]:
            tick(True, "can push to GitHub (OTA, branch %s) now" % branch)

    print("\n %s2. Your phones%s" % (C["b"], C["0"]))
    topic("phones")
    built = sorted(os.listdir(os.path.join(TOP, "out", "target", "product"))) \
        if os.path.isdir(os.path.join(TOP, "out", "target", "product")) else []
    mine = [k[len("MAINTAINER_"):] for k, v in conf.items() if k.startswith("MAINTAINER_") and v and v.lower() == name.lower()]
    cur = conf.get("MY_DEVICES") or " ".join(sorted(set(mine) | (set(built) - {"generic"}))) or ""
    devs = ask("The codenames you release, space between%s:" % keep(cur), cur).replace(",", " ").split()
    if not devs:
        raise Fail("no phones, nothing to set up")
    save_local("MY_DEVICES", " ".join(devs))

    print("\n %s3. Where the files go%s" % (C["b"], C["0"]))
    if len(devs) == 1 or yes("The same place for all of them (%s)?" % ", ".join(devs)):
        setup_host(conf, None, devs)
    else:
        for d in devs:
            setup_host(conf, d, devs)

    print("\n %s4. Telegram%s" % (C["b"], C["0"]))
    if github_posts(conf):
        print("   %sGitHub posts every release to the project's channel when it lands, so you need no "
              "bot token.\n   A bot of your own is only for trying the post (upload test).%s" % (C["d"], C["0"]))
        tg_ok = yes("Set up a bot for test posts?", False) and setup_telegram(conf, devs)
    else:
        tg_ok = yes("Post your releases to Telegram?") and setup_telegram(conf, devs)
    group = tgpost.settings().get("TG_TESTERS_CHAT_ID")
    if group and yes("Your testers: %s. Change that?" % ("you send them the build" if group == tgpost.SELF else
                                                         "your bot posts in " + group), False):
        ask_testers(tgpost.settings())

    conf = load_conf(os.path.join(HERE, "release.conf"))
    print("\n %sAll set%s" % (C["b"] + C["g"], C["0"]))
    for d in devs:
        h = hosts.host_of(conf, d)
        print("   %-10s %s  %s%s%s" % (d, hosts.NAMES[h].split(" (")[0], C["d"],
                                       hosts.describe(conf, d, "{version}", hosts.where(conf, d, "{version}")), C["0"]))
    tconf = tgpost.settings()
    print("   %-10s %s" % ("Telegram", "GitHub posts releases" + (" (your test bot is set up)" if tg_ok else "")
                             if github_posts(conf) else
                             ", ".join(tgpost.targets_for(tconf, devs[0])) if tg_ok else "off"))
    print("\n Next: build, then run %supload%s. Change any of this: %supload --setup%s" % (C["b"], C["0"], C["b"], C["0"]))
    return 0


def manual_links(P, d, boot_zip, uploading):
    """A phone uploaded by hand: its files' links, asked for once they're up. Returns publish args."""
    rom = os.path.basename(P["rom"])
    same = P.get("links") or next((e for e in P["old"] if e.get("filename") == rom), {})
    if uploading and not P.get("links"):
        print(" Upload these where you like, then paste each one's download link:")
        print("   %s" % P["rom"])
        if boot_zip:
            print("   %s" % boot_zip)
    while True:
        url = ask("Link to %s%s:" % (rom, keep(same.get("download"))), same.get("download", ""))
        if url.startswith("http"):
            break
        print("   a link starts with https://")
    args = ["--url", url]
    if boot_zip or same.get("recovery"):
        b = ask("Link to %s%s:" % (os.path.basename(boot_zip) if boot_zip else "the boot images",
                                   keep(same.get("recovery")) or " (Enter: none)"), same.get("recovery", ""))
        if b.startswith("http"):
            args += ["--boot-url", b]
    return args


# ---- A release, planned: what `upload` shows on its screen and what every way to release uses ----

FILES = [("ROM + boot images, each on its own", ("ROM zip", "IMGs"), "extract"),
         ("ROM + one zip with the boot images", ("ROM zip", "IMGs"), "zip"),
         ("ROM + boot images, both ways", ("ROM zip", "IMGs"), "both"),
         ("Just the ROM", ("ROM zip",), "zip"),
         ("Just the boot images", ("IMGs",), "extract")]


def files_for(conf, d, P):
    """Which of FILES this phone gets: what release.conf says, else the same as its last release."""
    if not P["boot_imgs"]:
        return 3
    mode = imgs_mode_setting(conf, d)
    if not mode:
        last = next((e.get("recovery") for e in P["old"] if e.get("recovery")), "")
        pages = hosts.host_of(conf, d) in ("sourceforge", "server")
        mode = "zip" if not pages or last.endswith((".zip", "/download")) else "extract"
    return {"extract": 0, "zip": 1, "both": 2}[mode]


def set_files(conf, d, P, n):
    P["files"], P["what"], P["imgs_mode"] = n, FILES[n][1], FILES[n][2]
    P["boot_name"] = boot_zip_name(conf, d, P["version"], P["rom"])
    if "IMGs" not in P["what"]:
        same = next((e for e in P["old"] if e.get("filename") == os.path.basename(P["rom"])), {})
        link = same.get("recovery") or ""
        P["boot_name"] = link.rstrip("/").split("/")[-2] if link.endswith("/download") else None


def set_where(conf, d, P, tpl=None, imgs_tpl=None):
    """The folder on the phone's host, and the names its files go up as."""
    P["host"] = hosts.host_of(conf, d)
    P["folder"] = hosts.where(conf, d, P["version"], tpl)
    P["imgs_sub"] = hosts.imgs_folder(conf, d, P["version"], imgs_tpl)
    P["upload_names"] = ([os.path.basename(P["rom"])] if "ROM zip" in P["what"] else []) + \
        (imgs_names(P["boot_name"], P["boot_imgs"], P["imgs_mode"]) if "IMGs" in P["what"] else [])


STEPS = {"keep": "The website's stay as they are", "standard": "Written again for this build", "edited": "Edited",
         "none": "Removed: the website shows its standard ones"}
ROM_NAME = r"[A-Za-z0-9]+-\d+\.\d+(?:\.\d+)?-%s-[A-Za-z0-9]+-\d{8}(?:-\d{4,6})?\.zip"


def with_this_build(text, d, version, rom):
    """Published flashing steps, with this build's version and ROM file name in them."""
    text = re.sub(ROM_NAME % re.escape(d), os.path.basename(rom), text)
    return re.sub(r"(?m)^(# Install Alch3myOS )\S+", r"\g<1>" + version, text, count=1)


def write_steps(conf, d, P):
    """The flashing steps file for this release, the way P["steps"] says. None: they stay as they are."""
    P["instr"], now = None, published_instructions(d)
    if P["steps"] == "keep" or P["steps"] == "none" and not now:
        P["steps"] = "keep"
        return
    path = os.path.join(P["out"], d + "-instructions.md")
    if P["steps"] == "standard":
        text = generate_website_instructions(P["rom"], d, P["version"], P["imgs_mode"], conf_for(conf, "INSTALL_NOTE", d),
                                             conf, P["boot_name"])
    else:
        text = with_this_build(read(path), d, P["version"], P["rom"]) if P["steps"] == "edited" else ""
    if now and with_this_build(read(now), d, P["version"], P["rom"]).strip() == text.strip():
        P["steps"] = "keep"
        return
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    P["instr"] = path


BUILD_ID = re.compile(r"\b[A-Z0-9]{4}\.\d{6}\.\d{3}(?:\.[A-Z0-9]+)?\b")


def steps_behind(d, P):
    """What the website's flashing steps say that isn't right for this build, or ""."""
    now = published_instructions(d)
    text, said = read(now) if now else "", []
    ids, stock = set(BUILD_ID.findall(text)), P["facts"]["build_id"]
    if ids and stock and stock not in ids:
        said.append("stock build %s, and this ROM is based on %s" % (" or ".join(sorted(ids)), stock))
    flashed = set(re.findall(r"fastboot flash\b.*?\s(\w+\.img)", text))
    missing = [i for i in P["boot_imgs"] if flashed and i not in flashed and i in STANDARD_IMGS]
    if missing:
        said.append("nothing about %s, which this ROM has" % ", ".join(missing))
    zips = re.search(r"[\w.-]+-(?:imgs|boot-images)\.zip", text)
    if "IMGs" in P["what"] and flashed:
        if zips and P["imgs_mode"] == "extract":
            said.append("to unzip %s, and this release has the .img files each on its own" % zips.group())
        elif not zips and P["imgs_mode"] == "zip":
            said.append("nothing about %s, which the boot images are in" % P["boot_name"])
    return "; ".join(said)


def remake_notes(d, days):
    dev_dir = next((x for x in sorted(glob.glob(os.path.join(TOP, "device", "*", d))) if os.path.isdir(x)), None)
    return make_notes(TOP, d, days, os.path.relpath(dev_dir, TOP) if dev_dir else None)[0]


def not_told(d, lines, again):
    """Changes from the commits without what the phone's last entries have already. again: the newest one
    is this build's own."""
    own = tgpost.release_entry(d) if again else None
    last = [e for e in tgpost.changelog_entries(os.path.join(REPO, "changelogs", d + ".txt"))[:4] if not own or e[0] != own[0]]
    told = {re.sub(r"^[-•*\s]+", "", l).strip().lower() for _, ls in last[:3] for l in ls}
    return changelog.own_lines([l for l in lines if re.sub(r"^[-•*\s]+", "", l).strip().lower() not in told])


def plan_phone(conf, d, rom, days):
    """Everything a release of this build needs, filled in the usual way."""
    out_dir, m = os.path.dirname(rom), NAME_RE.match(os.path.basename(rom))
    P = {"rom": rom, "out": out_dir, "variant": build_variant(out_dir), "facts": device_facts(d),
         "version": m.group("version") if m else conf.get("VERSION", ""), "boot_imgs": payload_boot_images(rom)}
    try:
        P["old"] = json.loads(read(os.path.join(REPO, "builds", P["variant"], d + ".json"))).get("response", [])
    except (OSError, ValueError, AttributeError):
        P["old"] = []
    set_files(conf, d, P, files_for(conf, d, P))
    set_where(conf, d, P)
    P["dev_file"] = os.path.join(out_dir, d + "-device-notes.txt")
    if not (os.path.isfile(P["dev_file"]) and os.path.getmtime(P["dev_file"]) > os.path.getmtime(rom)):
        made = os.path.join(out_dir, d + "-notes.txt")
        write_lines(P["dev_file"], not_told(d, device_part(read(made)) if os.path.isfile(made) else remake_notes(d, days),
                                            bool(P["old"]) and P["old"][0].get("filename") == os.path.basename(rom)))
    P["steps"] = "keep"
    write_steps(conf, d, P)
    return P


class Plan:
    """The phones being released, their settings and the checks."""

    def __init__(self, conf, builds):
        self.conf, self.days = conf, int(conf.get("CHANGELOG_DAYS") or 4)
        self.tpls, self.imgs_tpl = {}, None
        self.logins, self.looks, self.can_push = {}, {}, None
        self.commit_only, self.pr = False, False
        self.builds(builds)
        tconf = tgpost.settings()
        self.post = not github_posts(conf) and bool(tconf.get("TG_TOKEN") and tgpost.targets_for(tconf, self.devices[0]))

    def builds(self, builds):
        self.ph = {d: plan_phone(self.conf, d, rom, self.days) for d, rom in builds}
        self.devices = list(self.ph)

    def where(self):
        for d, P in self.ph.items():
            set_where(self.conf, d, P, self.tpls.get(d), self.imgs_tpl)

    def names(self):
        return [self.ph[d]["facts"]["model"] for d in self.devices]

    def source(self, d=None):
        return release_source(self.ph[d or self.devices[0]]["version"])

    def login(self, d):
        """(ok, message) of the phone's upload login, asked once."""
        P = self.ph[d]
        key = (P["host"], conf_for(self.conf, "SF_USER", d), hosts.remote(self.conf, d), P["folder"].split(":")[0]
               if P["host"] == "server" else "")
        if key not in self.logins:
            self.logins[key] = hosts.check(self.conf, d)
        return self.logins[key]

    def look(self, d, folder):
        """hosts.look() of a folder, asked once."""
        P = self.ph[d]
        key = (P["host"], conf_for(self.conf, "SF_USER", d), hosts.remote(self.conf, d), folder)
        if key not in self.looks:
            self.looks[key] = hosts.look(self.conf, d, folder)
        return self.looks[key]

    def changes(self):
        """The files in vendor/OTA this release changes."""
        out = []
        for d, P in self.ph.items():
            out.append("builds/%s/%s.json" % (P["variant"], d))
            if device_part(read(P["dev_file"])):
                out.append("changelogs/%s.txt" % d)
            if P["instr"]:
                out.append("instructions/%s.md" % d)
        return out

    def checks(self):
        """[(what, ok, text)]. ok None: worth knowing, but nothing to fix here."""
        out, conf = [], self.conf
        name, email = _git(REPO, "config", "user.name").strip(), _git(REPO, "config", "user.email").strip()
        if not (name and email):
            out.append(("git", False, "git doesn't know your name and email, so it can't commit the release"))
        for d, P in self.ph.items():
            cur = next((e for e in P["old"] if e.get("filename") != os.path.basename(P["rom"])), None)
            if cur and zip_timestamp(P["rom"]) <= cur.get("timestamp", 0):
                out.append(("newer", False, "%s: not newer than the build phones have (%s), so the Updater won't "
                            "offer it. Build again, or pick another zip" % (d, cur.get("filename", "?"))))
            elif cur:
                out.append(("newer", True, ("%s: newer" % d if len(self.ph) > 1 else "Newer") +
                            " than the build phones have now (%s)" % cur.get("version", "?")))
        for ok, text in dict.fromkeys(self.login(d) for d in self.devices):
            out.append(("host", ok, text))
        dirty = [l[3:] for l in _git(REPO, "status", "--porcelain", "-uno").splitlines()]
        if dirty:
            out.append(("clean", False, "vendor/OTA has changes that aren't committed (%s): commit or undo them first "
                        "(git -C vendor/OTA status)" % ", ".join(dirty[:4])))
        if self.can_push is None:
            self.can_push = can_push_ota(conf)
            self.gh = (False, "") if self.can_push[0] else gh_status()
            self.pr = not self.can_push[0] and self.gh[0]
        if self.can_push[0]:
            out.append(("push", True, "Can push to GitHub"))
        elif self.pr:
            out.append(("push", True, "It goes to a pull request from your fork (%s), and it's live once a lead "
                        "merges it" % self.gh[1]))
        elif self.commit_only:
            out.append(("push", None, "Only committed here for now. Send it later with upload --pr"))
        else:
            out.append(("push", False, "Can't push to Alch3myOS/OTA, and the GitHub CLI isn't ready for a pull request"))
        for d, P in self.ph.items():
            if hosts.outside(conf, d, P["folder"]):
                out.append(("where", None, "%s's files go to %s/, outside its own folder on SourceForge (4 changes it)" % (d, P["folder"])))
            behind = steps_behind(d, P) if P["steps"] == "keep" else ""
            if behind:
                out.append(("steps", None, "The website's install steps for %s say %s (6 changes them)" % (d, behind)))
            wrong = [LINK_LABELS[k] for k in LINK_KEYS if (conf_for(conf, k.upper(), d) or "").strip() and
                     not WHOLE_LINK.match(tgpost.web_link(conf_for(conf, k.upper(), d)))]
            if wrong:
                out.append(("links", False, "%s: %s in your settings isn't a link. 8 changes it" % (d, " and ".join(wrong))))
            if conf_for(conf, "MAINTAINER", d) in ("", "Alch3myOS"):
                out.append(("who", None, "Nobody is named in tools/release.conf (MAINTAINER_%s), so the Updater says "
                            "Alch3myOS maintains it" % d))
        for v in dict.fromkeys(P["version"] for P in self.ph.values()):
            src = release_source(v)
            if not src:
                out.append(("source", None, "changelogs/source.txt has nothing for %s yet, so this goes out without "
                            "source changes" % v))
            elif src[0] == changelog.NO_TITLE:
                out.append(("source", None, "The newest notes in changelogs/source.txt have no title line above them"))
        return out


def screen_row(n, label, text, more=""):
    print("  %s%d%s  %-15s%s%s" % (C["c"], n, C["0"], label, text, "  " + C["d"] + more + C["0"] if more else ""))


def telegram_line(plan):
    if github_posts(plan.conf):
        chat = tgpost.simple_conf(os.path.join(HERE, "release.conf")).get("TELEGRAM_CHAT_ID", "")
        return "GitHub posts it%s" % (" to " + chat if chat else "")
    if not plan.post:
        return "No post"
    return "Posted to " + ", ".join(tgpost.targets_for(tgpost.settings(), plan.devices[0]))


def show_plan(plan, checks, keys=False, others=()):
    """others: phones that have a build too, for the first line."""
    conf, many = plan.conf, len(plan.devices) > 1
    print("\n %s⚗  Alch3myOS release%s\n" % (C["b"] + C["m"], C["0"]))
    screen_row(1, "Phones" if many else "Phone", ", ".join("%s (%s)" % (P["facts"]["model"], d)
                                                          for d, P in plan.ph.items()),
               "also built: " + ", ".join(others) if others else "")

    def rows(n, label, line):
        for i, (d, P) in enumerate(plan.ph.items()):
            text, more = line(d, P)
            if i == 0:
                screen_row(n, label, text, more)
            else:
                print("     %-15s%s%s" % ("", text, "  " + C["d"] + more + C["0"] if more else ""))

    rows(2, "Build", lambda d, P: (os.path.basename(P["rom"]), "%s, %s" % (
        human(os.path.getsize(P["rom"])), ago(os.path.getmtime(P["rom"])))))
    same = len({P["files"] for P in plan.ph.values()}) == 1
    if same:
        screen_row(3, "Files", FILES[plan.ph[plan.devices[0]]["files"]][0])
    else:
        rows(3, "Files", lambda d, P: (FILES[P["files"]][0], d))
    rows(4, "Goes to", lambda d, P: (hosts.describe(conf, d, P["version"], P["folder"]),
                                    "%s/ for the .img files" % P["imgs_sub"] if P["imgs_sub"] and P["host"] != "manual" and
                                    any(n.endswith(".img") for n in P["upload_names"]) else ""))

    def news(d, P):
        n = len(device_part(read(P["dev_file"])))
        return ("%d change%s for the %s" % (n, "" if n == 1 else "s", P["facts"]["model"]), "") if n else \
            ("Nothing just for the %s" % P["facts"]["model"], "its changelog stays as it is")
    rows(5, "What's new", news)
    rows(6, "Install steps", lambda d, P: (STEPS[P["steps"]], d if many else ""))
    screen_row(7, "Telegram", telegram_line(plan))
    have = [LINK_LABELS[k] for k in LINK_KEYS if conf_for(conf, k.upper(), plan.devices[0])]
    screen_row(8, "Updater links", ", ".join(have) or "none")
    src = plan.source()
    if src:
        print("\n     %sSource changes: %d from changelogs/source.txt%s%s" % (
            C["d"], len(src[1]), " (%s)" % src[0] if src[0] != changelog.NO_TITLE else "", C["0"]))
    print("%s     %sIt changes only: %s%s\n" % ("" if src else "\n", C["d"], ", ".join(plan.changes()), C["0"]))
    for _, ok, text in checks:
        if ok is False and len(text) > 130 and ". " in text:
            text = text.split(". ")[0] + (". Enter helps you fix it" if keys else "")
        print("  %s %s" % (C["g"] + "✔" + C["0"] if ok else C["y"] + ("·" if ok is None else "✗") + C["0"], text))
    if not keys:
        return
    print("\n  %sEnter releases it   1-8 change one   t testers first   u files only   o already uploaded\n"
          "  d dry run   ? help   q quit%s" % (C["d"], C["0"]))


def pick_phones(plan, builds):
    newest = {}
    for d, p in builds:
        newest.setdefault(d, p)
    opts = [("%s (%s)" % (device_facts(d)["model"], d), os.path.basename(p)) for d, p in newest.items()]
    if len(newest) > 1:
        opts.append(("All of them", "the newest build of each"))
    topic("build")
    print("\n Which phone?")
    c = pick("Phone", opts)
    plan.builds(list(newest.items()) if c == len(newest) else [list(newest.items())[c]])
    plan.where()


def pick_build(plan, builds):
    topic("build")
    print("\n Which build?")
    mine = [(d, p) for d, p in builds if d in plan.ph][:9]
    c = pick("Build", [(os.path.basename(p), "%s, %s" % (human(os.path.getsize(p)), ago(os.path.getmtime(p))))
                       for _, p in mine])
    d, rom = mine[c]
    plan.builds([(x, rom if x == d else P["rom"]) for x, P in plan.ph.items()])
    plan.where()


def pick_files(plan):
    topic("what")
    print("\n What goes online?")
    have = any(P["boot_imgs"] for P in plan.ph.values())
    opts = [(FILES[i][0], ["the IMGs button opens their folder" if i == 0 else "", "", "", "", "only with u, no release"][i])
            for i in (range(5) if have else (3,))]
    if not have:
        print("   %s(there are no boot images in this ROM zip)%s" % (C["d"], C["0"]))
    cur = plan.ph[plan.devices[0]]["files"]
    c = pick("Files", opts, cur + 1 if have else 1)
    for d, P in plan.ph.items():
        set_files(plan.conf, d, P, c if P["boot_imgs"] else 3)
        write_steps(plan.conf, d, P) if P["steps"] == "standard" else None
    plan.where()


def pick_steps(plan):
    topic("instructions")
    for d, P in plan.ph.items():
        now, behind = published_instructions(d), steps_behind(d, P)
        print("\n %sInstall steps for the %s%s  %s(the website's install page)%s" % (
            C["b"], P["facts"]["model"], C["0"], C["d"], C["0"]))
        if behind:
            print("   %sThe website's say %s.%s" % (C["y"], behind, C["0"]))
        opts = [("keep", "Leave the website's as they are" if now else "None: the website shows its standard ones", ""),
                ("standard", "Write them for this build" if not now else "Write them again for this build", "")]
        opts.append(("edited", "Edit them", "opens them in your editor"))
        if now:
            opts.append(("none", "Remove them", "the website shows its standard ones"))
        keys = [k for k, _, _ in opts]
        P["steps"] = keys[pick("Steps", [o[1:] for o in opts], keys.index(P["steps"]) + 1 if P["steps"] in keys else 1)]
        if P["steps"] == "edited":
            path = os.path.join(P["out"], d + "-instructions.md")
            with open(path, "w", encoding="utf-8") as f:
                f.write(read(now) if now else generate_website_instructions(
                    P["rom"], d, P["version"], P["imgs_mode"], conf_for(plan.conf, "INSTALL_NOTE", d), plan.conf, P["boot_name"]))
            edit(path)
            if not read(path).strip():
                P["steps"] = "none"
        asked = P["steps"]
        write_steps(plan.conf, d, P)
        if asked != P["steps"] and now:
            print("   %sThey say what the website's say already, so those stay as they are.%s" % (C["d"], C["0"]))


def pick_telegram(plan):
    """Shows the real post for this build, and (when you post it yourself) whether to."""
    topic("telegram")
    tconf = tgpost.settings()
    for d in plan.devices:
        state = post_state(plan, d)
        text, kb, _ = tgpost.render(state, tconf, None, fit_caption=True)
        print("\n %sThe post for the %s%s" % (C["b"], plan.ph[d]["facts"]["model"], C["0"]))
        for l in tgpost.plain(text).splitlines():
            print("   %s│%s %s" % (C["c"], C["0"], l))
        print("   %s└%s %s" % (C["c"], C["0"], "  ".join("[%s]" % b["text"] for row in kb["inline_keyboard"] for b in row)))
    if github_posts(plan.conf):
        print("   %sGitHub posts it when the release lands.%s" % (C["d"], C["0"]))
        ask("Enter goes back:")
    elif tconf.get("TG_TOKEN") and tgpost.targets_for(tconf, plan.devices[0]):
        plan.post = yes("Post it when it's out?", plan.post)
    elif yes("Telegram isn't set up. Set it up now?"):
        plan.post = setup_telegram(plan.conf, plan.devices)


def post_state(plan, d, links=None):
    """What tools/telegram.py needs to know about this release."""
    conf, P = plan.conf, plan.ph[d]
    when = utc(zip_timestamp(P["rom"]))
    if links is None:
        try:
            links = {"download": hosts.link(conf, d, P["version"], P["folder"], os.path.basename(P["rom"]), planned=True),
                     "boot": imgs_link(conf, d, P["version"], P["folder"], P["boot_name"] or "", P["imgs_mode"],
                                       planned=True, sub=P["imgs_sub"]) if "IMGs" in P["what"] else ""}
        except hosts.HostError:
            links = {}
    src = plan.source(d)
    m = NAME_RE.match(os.path.basename(P["rom"]))
    return {"values": {"model": P["facts"]["model"], "device": d, "version": P["version"],
                       "android": conf.get("ANDROID_VERSION") or "17",
                       "status": m.group("type").upper() if m else conf.get("BUILDTYPE", "OFFICIAL"),
                       "maintainer_name": conf_for(conf, "MAINTAINER", d) or "Alch3myOS",
                       "date": "%s %d, %d" % (when.strftime("%B"), when.day, when.year),
                       "size_bytes": os.path.getsize(P["rom"]), "filename": os.path.basename(P["rom"])},
            "changes": {"source": src[1] if src else [], "device": device_part(read(P["dev_file"]))},
            "links": links}


def shelf(plan, d):
    """What the phone has on its host already: ([its folders, newest version first], [files lying loose
    in its own folder], that folder, why it can't be seen)."""
    conf, P = plan.conf, plan.ph[d]
    if P["host"] == "manual":
        return [], [], "", ""
    if not plan.login(d)[0]:
        return [], [], "", plan.login(d)[1]
    home = d if hosts.outside(conf, d, P["folder"]) else hosts.home(conf, d, P["folder"])
    dirs, files, why = plan.look(d, home)
    skip = (hosts.TESTING, hosts.PULLED)
    names = sorted(n for n in dirs if n not in skip and home + "/" + n != hosts.under(P["folder"], P["imgs_sub"]))
    names.sort(key=lambda n: [-int(x) for x in re.findall(r"\d+", n)] if n[0].isdigit() else [1])
    found = [home + "/" + n for n in names]
    if P["folder"] in found:
        inside = [n for n in plan.look(d, P["folder"])[0] if n not in skip and n != P["imgs_sub"] and not
                  re.search(r"(?i)img|image", n)]
        i = found.index(P["folder"]) + 1
        found[i:i] = [P["folder"] + "/" + n for n in sorted(inside)]
    usual = hosts.where(conf, d, P["version"])
    if usual not in found:
        found.insert(0, usual)
    return found, files, home, "" if why == "new" else why


def keep_where(plan):
    """Makes the folders the screen has now the usual ones, from now on."""
    conf = plan.conf
    for d in plan.devices:
        key, tpl = hosts.template_key(conf, d), plan.tpls.get(d)
        if key and tpl:
            one = "%s_%s" % (key, d)
            if one in conf or "{device}" not in tpl:
                key = one
            conf[key] = tpl
            save_local(key, tpl)
        if plan.imgs_tpl is not None:
            one = "IMGS_FOLDER_" + d
            key = one if one in conf else "IMGS_FOLDER"
            conf[key] = plan.imgs_tpl
            save_local(key, plan.imgs_tpl)
        tick(True, "%s: from now on %s" % (d, hosts.describe(conf, d, "{version}", hosts.where(conf, d, "{version}"))))
    plan.tpls, plan.imgs_tpl = {}, None


def show_where(plan):
    """The folders of each phone and what lands in them."""
    many = len(plan.devices) > 1
    for d, P in plan.ph.items():
        own = [n for n in P["upload_names"] if P["imgs_sub"] and n.endswith(".img")]
        names = [n for n in P["upload_names"] if n not in own]
        if P["host"] == "sourceforge":
            tree = sfupload.tree(plan.conf.get("SF_PROJECT", "?"), P["folder"], names, P["imgs_sub"], own)
            for l in (tree if d == plan.devices[0] else tree[1:]):
                print(l)
        else:
            print("   %s%s%s  %s" % (C["c"] + (d + "  ") if many else "", hosts.NAMES[P["host"]].split(" (")[0],
                                     C["0"], C["d"] + hosts.describe(plan.conf, d, P["version"], P["folder"]) + C["0"]))
            for l in sfupload.branches(names, P["imgs_sub"], own, "     "):
                print(l)


def where_step(plan):
    """Where each phone's files go: one of its folders, a new one, another place, or check it now."""
    conf, devices, ph = plan.conf, plan.devices, plan.ph
    many = len(devices) > 1
    while True:
        topic("where")
        print("\n %sWhere it goes%s" % (C["b"], C["0"]))
        loose = [d for d in devices if any(n.endswith(".img") for n in ph[d]["upload_names"]) and ph[d]["host"] != "manual"]
        online = [d for d in devices if ph[d]["host"] != "manual"]
        show_where(plan)
        choices = []
        for d in online:
            found, files, home, why = shelf(plan, d)
            more = [f for f in found if f != ph[d]["folder"]][:9 // len(online)]
            if why:
                print("   %sCan't look into %s's folders (%s).%s" % (C["y"], d, why, C["0"]))
            elif more:
                print("   %s%s can go here too:%s" % (C["d"], d if many else "It", C["0"]))
            there = plan.look(d, home)[0] if home else []
            for f in more if not why else ():
                choices.append((d, f))
                new = f.startswith(home + "/") and f[len(home) + 1:].split("/")[0] not in there
                print("   %s%d)%s %s/%s" % (C["c"], len(choices), C["0"], f, "  %s(new)%s" % (C["d"], C["0"]) if new else ""))
            if files:
                print("   %s%d file%s in %s/ itself, outside any version: %s%s" % (
                    C["d"], len(files), " lies" if len(files) == 1 else "s lie", home,
                    ", ".join(sorted(files, key=lambda n: not n.endswith(".zip"))[:2]) + (" ..." if len(files) > 2 else ""), C["0"]))
        if online:
            print("   %sFolders that aren't there yet get made before the upload.%s" % (C["d"], C["0"]))
        typed = ask("Enter) looks right   %s%s%s%sh) another place   c) check   ?) help  >" % (
            ("1%s) that folder   " % ("-%d" % len(choices) if len(choices) > 1 else "")) if choices else "",
            "or type a folder's name   " if online else "", "i) IMGs folder   " if loose else "",
            "s) always like this   " if plan.tpls or plan.imgs_tpl is not None else ""))
        a = typed.lower()
        if a == "":
            return
        if a.isdigit() and len(a) < 2 and int(a) <= len(choices) and choices:
            if int(a):
                d, f = choices[int(a) - 1]
                plan.tpls[d] = hosts.as_template(conf, d, ph[d]["version"], f)
        elif a == "i" and loose:
            print("   %sThe .img files get a folder of their own. {device} and {version} get filled in.%s" % (C["d"], C["0"]))
            nf = ask("Folder for the IMGs (now %s; - for none):" % (ph[loose[0]]["imgs_sub"] or "none, they're next to the ROM")).strip()
            if nf:
                plan.imgs_tpl = "" if nf == "-" else nf
        elif a == "s" and (plan.tpls or plan.imgs_tpl is not None):
            keep_where(plan)
        elif a == "h":
            who = devices[0] if not many else devices[pick("Which phone?", [(d, "") for d in devices])]
            setup_host(conf, who, devices)
            plan.tpls.pop(who, None)
            plan.logins.clear()
            plan.looks.clear()
        elif a == "c":
            plan.logins.clear()
            plan.looks.clear()
            for d in devices:
                ok, why = plan.login(d)
                tick(ok, "%s: %s" % (d, why))
                if not ok:
                    guide(ph[d]["host"])
                if ok and ph[d]["host"] == "sourceforge":
                    full_path = hosts.under(ph[d]["folder"], ph[d]["imgs_sub"] if d in loose else "")
                    ok, why = sfupload.ensure_folders(conf_for(conf, "SF_USER", d), conf.get("SF_PROJECT"), full_path)
                    tick(ok, "%s/ is ready" % full_path, "couldn't make %s/: %s" % (full_path, why))
        elif len(a) < 2 or not online or ".." in a.split("/") or not re.match(r"[\w./{}+@:~ -]+$", typed):
            print("   %sPick a number or a letter from the line above, or type a folder's name, like beta or 1.2.%s" % (C["y"], C["0"]))
        else:
            for d in online:
                plan.tpls[d] = hosts.typed(conf, d, ph[d]["version"], ph[d]["folder"], typed)
        plan.where()


def ready(plan, asking=True, how="release"):
    """Goes through what the checks found. Offers to fix it, or says how. False: back to the screen."""
    conf = plan.conf
    for _ in range(6):
        bad = [(what, text) for what, ok, text in plan.checks() if ok is False and
               not (how == "files" and what != "host") and not (how == "ota" and what == "host")]
        if not bad:
            break
        if not asking:
            for what, text in bad:
                guide({"host": plan.ph[plan.devices[0]]["host"], "push": "gitpush", "newer": "build"}.get(what, "checks"), text)
            raise Fail("nothing was uploaded or changed. Fix the above, then run it again")
        what, text = bad[0]
        if what == "host":
            d = next(d for d in plan.devices if not plan.login(d)[0])
            guide(plan.ph[d]["host"], text)
            if not yes("Fix it now (sets up where %s's files go)?" % d):
                return False
            setup_host(conf, d, plan.devices)
            plan.logins.clear()
            plan.where()
        elif what == "git":
            guide("git", text)
            name, email = ask("Your name for commits:"), ask("Your email for commits:")
            if not name or not email:
                return False
            subprocess.run(["git", "config", "--global", "user.name", name])
            subprocess.run(["git", "config", "--global", "user.email", email])
        elif what == "push":
            topic("gitpush")
            print("\n %s%s%s" % (C["y"], text, C["0"]))
            if yes("Set up the GitHub CLI now, so releases go to pull requests from your fork?") and setup_gh()[0]:
                plan.can_push = None
            elif yes("Carry on, and only commit it here for now (send it later with upload --pr)?", False):
                plan.commit_only = True
            else:
                return False
        else:
            print("\n %s%s%s" % (C["y"], text, C["0"]))
            if what in ("clean", "links") or not yes("Release it anyway?", False):
                return False
            break
    if asking and how != "files" and plan.can_push[0] and not plan.source() and \
            not yes("changelogs/source.txt has nothing for %s yet. Release it without source changes?"
                    % plan.ph[plan.devices[0]]["version"], False):
        print("   %sAdd them on top of changelogs/source.txt on GitHub, then press Enter again here.%s" % (C["d"], C["0"]))
        catch_up(conf)
        return False
    return True


def lunched():
    """The phone this terminal is set up to build (lunch), or ""."""
    out = os.environ.get("ANDROID_PRODUCT_OUT") or ""
    return os.path.basename(out.rstrip("/")) or os.environ.get("TARGET_PRODUCT", "").rpartition("_")[2]


def released(conf, d, rom):
    """Is this the build phones get already?"""
    for variant in ("gapps", "vanilla"):
        try:
            if json.loads(read(os.path.join(REPO, "builds", variant, d + ".json")))["response"][0]["filename"] == os.path.basename(rom):
                return True
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            pass
    return False


def pick_newest(conf, builds):
    """(the build to start with, the phones with a build that isn't out). It starts with the phone this
    terminal builds when its newest zip isn't released yet, and with the newest zip of all otherwise."""
    newest = {}
    for d, p in builds:
        newest.setdefault(d, p)
    waiting = [d for d, p in newest.items() if not released(conf, d, p)]
    mine = lunched()
    first = mine if mine in waiting else builds[0][0]
    return (first, newest[first]), waiting


def menu(argv, then=None):
    """`upload`: one screen with everything filled in. then: go straight to one of its keys."""
    print("\n %s⚗  Alch3myOS%s" % (C["b"] + C["m"], C["0"]))
    fresh_start(load_conf(os.path.join(HERE, "release.conf")))
    if not os.path.isfile(LOCAL_CONF):
        print(" First time here? Setup asks where your files go (a few minutes, once).")
        if yes("Set up now?"):
            setup()
            print()
    builds = find_builds(argv[0] if argv else None)
    topic("build")
    if not builds:
        guide("build", "No Alch3myOS build found in out/ yet.")
        raise Fail("no Alch3myOS zips in out/target/product/%s; run m bacon first"
                   % (argv[0] + "/" if argv else "*/"))
    conf = load_conf(os.path.join(HERE, "release.conf"))
    start, waiting = pick_newest(conf, builds)
    plan = Plan(conf, [start])
    if then == "t":
        import releases
        rc = releases.testers(plan)
        if rc is None:
            raise Fail("nothing was uploaded; your testers didn't get anything")
        return rc
    while True:
        print(" %sChecking your logins and GitHub ...%s" % (C["d"], C["0"])) if not plan.logins else None
        show_plan(plan, plan.checks(), keys=True, others=[d for d in waiting if d not in plan.ph])
        topic("screen")
        forget_keys()
        a = ask(">").lower()
        if a in ("q", "quit"):
            raise Fail("cancelled; nothing was changed")
        if a == "1":
            builds = builds if argv else find_builds()
            waiting = pick_newest(conf, builds)[1]
            pick_phones(plan, builds)
        elif a == "2":
            pick_build(plan, builds)
        elif a == "3":
            pick_files(plan)
        elif a == "4":
            where_step(plan)
        elif a == "5":
            for d, P in plan.ph.items():
                notes_step(P["facts"]["model"], P["dev_file"], lambda d=d: remake_notes(d, plan.days), plan.days)
        elif a == "6":
            pick_steps(plan)
        elif a == "7":
            pick_telegram(plan)
        elif a == "8":
            links_step(conf, plan.devices)
        elif a == "d":
            release(plan, "dry")
            ask("Enter goes back:")
        elif a == "t":
            import releases
            rc = releases.testers(plan)
            if rc is not None:
                return rc
        elif a in ("", "o", "u"):
            if a != "u" and any("ROM zip" not in P["what"] for P in plan.ph.values()):
                print("\n %sA release needs the ROM too. Pick other files with 3, or u uploads just these.%s" % (C["y"], C["0"]))
            elif a == "u":
                if ready(plan, how="files"):
                    return release(plan, "files")
            elif ready(plan, how="ota" if a == "o" else "release"):
                return release(plan, "ota" if a == "o" else "release")
        else:
            print("   %sPick a number or a letter from the last lines, or press Enter to release.%s" % (C["y"], C["0"]))


def release(plan, how="release"):
    """Does it. how: release, ota (the files are up already), files (no release), dry (changes nothing)."""
    import tempfile
    conf, ph, devices = plan.conf, plan.ph, plan.devices
    many, dry = len(devices) > 1, how == "dry"
    push = how in ("release", "ota") and not plan.commit_only and not plan.pr
    done = []
    for d in devices:
        P = ph[d]
        print("\n %s━━ %s (%s) ━━%s" % (C["b"], P["facts"]["model"], d, C["0"]))
        key = release_key_for(P["rom"])
        if how == "release":
            import releases
            releases.move_from_testing(conf, d, P, key)
        needs = "IMGs" in P["what"] and how in ("release", "files")
        boot_zip = make_boot_zip(P["rom"], P["boot_name"] or boot_zip_name(conf, d, P["version"], P["rom"])) if needs else None
        if how == "files":
            boot_files, tmp = prepare_boot_zip_artifacts(boot_zip, P["imgs_mode"])
            up = ([P["rom"]] if "ROM zip" in P["what"] else []) + boot_files
            try:
                upload_files(conf, d, P["folder"], up, P["imgs_sub"], key)
                for f in up:
                    if P["host"] != "manual" and not (P["imgs_sub"] and f.endswith(".img")):
                        print("    %s%s%s" % (C["d"], hosts.link(conf, d, P["version"], P["folder"], os.path.basename(f)), C["0"]))
                page = hosts.folder_link(conf, d, P["version"], P["folder"], P["imgs_sub"])
                if P["imgs_sub"] and page and any(f.endswith(".img") for f in up):
                    print("    %s%s%s" % (C["d"], page, C["0"]))
            except hosts.HostError as e:
                raise Fail(str(e))
            finally:
                shutil.rmtree(tmp, ignore_errors=True) if tmp else None
            continue
        args = [P["rom"], "--device", d, "--variant", P["variant"], "--where", hosts.exactly(conf, d, P["folder"]), "--imgs-mode",
                P["imgs_mode"], "--imgs-folder=" + P["imgs_sub"], "--device-notes", P["dev_file"]]
        if P["instr"]:
            args += ["--instructions", P["instr"]]
        if dry:
            tmp = tempfile.mkdtemp(prefix="alch3my-dry-")
            link = (post_state(plan, d)["links"].get("boot") or "") if "IMGs" in P["what"] else ""
            try:
                main(args + ["--out", tmp] + (["--boot-url", link] if link else []))
                print("\n %sWould go up:%s %s" % (C["b"], C["0"], ", ".join(P["upload_names"]) or "nothing"))
                print(" %sThe JSON it would publish:%s" % (C["b"], C["0"]))
                print(read(os.path.join(tmp, d + ".json")).rstrip())
                if device_part(read(P["dev_file"])):
                    title, lines = entries(read(os.path.join(tmp, d + "-changelog.txt")))[0]
                    print(" %sWhat its Updater would show:%s\n   %s" % (C["b"], C["0"], title))
                    show_lines([l for l in lines if l.strip()], 30)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            continue
        if P["host"] == "manual":
            args += manual_links(P, d, boot_zip, how == "release")
        elif how == "release":
            args += ["--upload"] + (["--boot-zip", boot_zip] if boot_zip else [])
        elif "IMGs" in P["what"]:
            try:
                args += ["--boot-url", imgs_link(conf, d, P["version"], P["folder"], P["boot_name"], P["imgs_mode"], sub=P["imgs_sub"])]
            except hosts.HostError as e:
                print(" %sNo link for the boot images: %s%s" % (C["y"], e, C["0"]))
        if conf.get("SF_USER"):
            args += ["--sf-user", conf["SF_USER"]]
        main(args + ["--commit", "--quiet-end"])
        e = json.loads(read(os.path.join(REPO, "builds", P["variant"], d + ".json")))["response"][0]
        done.append((d, e, device_part(read(P["dev_file"]))))
        if load_checkpoint(key).get("testing"):
            mark_checkpoint(key, "testing", dict(load_checkpoint(key)["testing"], public=time.strftime("%Y-%m-%d %H:%M")))
    if dry:
        print("\n %sIn vendor/OTA it would change only:%s %s" % (C["b"], C["0"], ", ".join(plan.changes())))
        print(" %sDry run: nothing uploaded, written or pushed.%s" % (C["y"], C["0"]))
        return 0
    if how == "files":
        return 0

    version = ph[devices[0]]["version"]
    print()
    send_ota(conf, devices, version, push, plan.pr)
    src = plan.source()
    src_l = src[1] if src else []
    post = announcement(conf, done, src_l)
    post_path = os.path.join(ph[devices[0]]["out"], ("release" if many else devices[0]) + "-announcement.txt")
    with open(post_path, "w", encoding="utf-8") as f:
        f.write(post)
    if push and plan.post and not github_posts(conf):
        for d, e, dev_l in done:
            post_card(d, e, src_l, dev_l, key=release_key_for(ph[d]["rom"]))
    shown = os.path.relpath(post_path)
    print(" %sThe announcement as plain text, for XDA or anywhere else: %s%s" % (
        C["d"], post_path if shown.startswith("..") else shown, C["0"]))
    names = " and ".join(filter(None, [", ".join(plan.names()[:-1]), plan.names()[-1]]))
    if push:
        print("\n %s⚗  Released!%s The %s sees it in Settings > System > Updater within a few minutes."
              % (C["b"] + C["m"], C["0"], names) if not many else
              "\n %s⚗  Released!%s %s see it in Settings > System > Updater within a few minutes."
              % (C["b"] + C["m"], C["0"], names))
        if (conf.get("CHECK_RELEASE") or "yes").lower() != "no":
            import releases
            releases.verify(devices, wait=True)
    elif plan.pr:
        print("\n %s⚗  Sent for review.%s Phones see it once the pull request is merged%s."
              % (C["b"] + C["m"], C["0"], "; Telegram posts it then" if github_posts(conf) else ""))
    else:
        print("\n Committed in vendor/OTA. Send it when you're ready: upload --pr")
    return 0


def send_ota(conf, devices, version, push, pr, title=None):
    """Sends what's committed in vendor/OTA: pushed, or as a pull request, or neither."""
    if push:
        ok, why = push_ota(conf)
        if not ok:
            print(why)
            raise Fail("the push failed; everything is committed in vendor/OTA. Run upload --pr when "
                       "that's fixed: it pushes when it can, or opens a pull request from your fork")
        print(" %s✔ Pushed to GitHub (OTA, branch %s)%s" % (C["g"], conf.get("OTA_BRANCH", "17"), C["0"]))
    elif pr:
        if sync_fork_and_push_pr(REPO, devices[0], version, auto_open=True, devices=devices, title=title) != 0:
            raise Fail("it's committed in vendor/OTA, but the pull request didn't go up: "
                       "fix the line above, then run upload --pr")


def github_posts(conf):
    """True when GitHub posts releases (TG_POST_FROM=github): then upload doesn't, so nothing posts twice."""
    return (conf.get("TG_POST_FROM") or "local").lower() == "github"


def auto(device=None):
    """`upload --yes [phone]`: releases the newest build of each of your phones with no questions, the
    way the screen has it filled in. Every check runs first; if one fails it stops before anything is
    uploaded, with how to fix it."""
    print("\n %s⚗  Alch3myOS release, no questions (upload --yes)%s" % (C["b"] + C["m"], C["0"]))
    fresh_start(load_conf(os.path.join(HERE, "release.conf")))
    conf = load_conf(os.path.join(HERE, "release.conf"))
    newest = {}
    for d, p_ in find_builds(device):
        newest.setdefault(d, p_)
    mine = (conf.get("MY_DEVICES") or "").split()
    targets = [device] if device else ([d for d in newest if d in mine] if mine else
                                      [pick_newest(conf, list(newest.items()))[0][0]] if newest else [])
    targets = [d for d in targets if d in newest]
    if not targets:
        guide("build", "No build of %s in out/." % (device or ", ".join(mine) or "your phones"))
        raise Fail("nothing to release")
    for d in targets:
        if hosts.host_of(conf, d) == "manual":
            raise Fail("%s uploads by hand, which needs you to paste links: run upload" % d)
    plan = Plan(conf, [(d, newest[d]) for d in targets])
    show_plan(plan, plan.checks())
    ready(plan, asking=False)
    return release(plan)


def post_check(mode, device=None):
    """`upload check [phone]` shows the Telegram post, `upload test [phone]` sends it to your test group.
    No phone given: yours (MY_DEVICES), asking which when you have several."""
    conf = load_conf(os.path.join(HERE, "release.conf"))
    if not device:
        mine = (conf.get("MY_DEVICES") or "").split() or [d for d, _ in find_builds()][:1]
        if not mine:
            device = ask("Which phone (codename)?").strip().lower()
        elif len(mine) == 1:
            device = mine[0]
        else:
            topic("phones")
            device = mine[pick("Which phone?", [(d, "") for d in mine])]
    if not device:
        raise Fail("which phone?  upload %s grizzly" % mode)
    return tgpost.main([mode, device])


def help_text():
    lines = read(os.path.abspath(__file__)).splitlines()
    first = next(i for i, l in enumerate(lines) if l.startswith("#   upload [phone]"))
    print()
    for l in lines[first:]:
        if not l.startswith("#   upload"):
            break
        print(" " + l[3:])
    print("\n Type ? at any question for help with it. The whole guide: vendor/OTA/README.md")
    return 0


COMMANDS = ("undo", "verify", "status", "add", "check", "test", "help")


def run(argv):
    """What was typed after upload."""
    words = [a.lower() for a in argv if not a.startswith("-")]
    flags = [a for a in argv if a.startswith("-")]
    zips = any(a.endswith(".zip") for a in argv)
    if not zips and flags in (["--testers"], ["--public"]) and len(words) < 2:
        if flags == ["--testers"]:
            return menu(words, then="t")
        import releases
        return releases.public(words[0] if words else None)
    if flags[:1] in (["--yes"], ["-y"]) and len(argv) <= 2 and not zips:
        return auto(words[0] if words else None)
    if words[:1] == ["help"]:
        return help_text()
    if words[:1] and words[0] in ("check", "test") and not flags:
        return post_check(words[0], words[1] if len(words) > 1 else None)
    if words[:1] and words[0] in ("undo", "verify", "status", "add") and not zips:
        import releases
        who = words[1] if len(words) > 1 else None
        if words[0] == "status":
            return releases.status(flags)
        return {"undo": releases.undo, "verify": releases.verify_command, "add": releases.add_phone}[words[0]](who)
    if not flags and not zips and len(words) < 2:
        if words and not find_builds(words[0]):
            import difflib
            close = difflib.get_close_matches(words[0], COMMANDS, 1)
            if close:
                raise Fail("no phone or command called %s. Did you mean: upload %s" % (words[0], close[0]))
        return menu(words)
    return main(argv)


if __name__ == "__main__":
    try:
        sys.exit(run(sys.argv[1:]))
    except KeyboardInterrupt:
        print("\n Cancelled.")
        sys.exit(130)
    except Fail as e:
        print(" STOPPED: %s" % e)
        sys.exit(1)
