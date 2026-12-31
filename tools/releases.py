# What upload does around a release (publish.py runs these):
#
#   upload --testers [phone]    the build for your testers only: your bot posts it, or you send it
#   upload --public [phone]     that same build for everyone, without uploading it again
#   upload undo [phone]         pull a release back (again: put it back)
#   upload verify [phone]       is it really out? download, Updater, website, Telegram
#   upload status               every phone: which version, how old, whose
#   upload add [codename]       a new phone, ready for its first release
import concurrent.futures
import datetime
import glob
import html
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

import ci
import hosts
import publish as pub
import telegram as tg
from publish import C, REPO, Fail, ask, pick, read, tick, yes


def newest(text):
    return ci.newest(text or "")


def model_of(device, conf):
    return tg.device_model(device, conf)


def phones(conf):
    """[(device, variant, its newest build or None)] for every phone in builds/."""
    out = []
    for p in sorted(glob.glob(os.path.join(REPO, "builds", "*", "*.json"))):
        out.append((os.path.basename(p)[:-5], os.path.basename(os.path.dirname(p)), newest(read(p))))
    return out


def the_phone(conf, device, choices, question="Which phone?"):
    """The phone asked for, or the only one there is, or a question."""
    if device:
        return device
    if len(choices) == 1:
        return choices[0]
    if not choices:
        return None
    pub.topic("phones")
    return choices[pick(question, [("%s (%s)" % (model_of(d, conf), d), "") for d in choices])]


# ---- Testers first ------------------------------------------------------------------------------

def tester_chat(conf):
    """Where your testers get builds: the group your bot posts to, or tg.SELF when you send them the
    message. Asked once, then remembered."""
    tconf = tg.settings()
    chat = tconf.get("TG_TESTERS_CHAT_ID")
    if not chat or chat != tg.SELF and not tconf.get("TG_TOKEN"):
        chat = pub.ask_testers(tconf)
        tconf = tg.settings()
    return chat, tconf


def hand_over(state, tconf, out, d):
    """Shows the message a maintainer sends to the testers."""
    text, link = tg.testers_message(state, tconf)
    path = os.path.join(out, d + "-testers.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    print("\n %sYour message for the testers%s\n" % (C["b"], C["0"]))
    print(text)
    shown = os.path.relpath(path)
    print("\n %sSend it, either way:%s\n   Copy it into your group from above, or from %s\n"
          "   Or open this link: Telegram fills in a short one, and you pick the group\n   %s\n" % (
              C["b"], C["0"], path if shown.startswith("..") else shown, link))
    return {"chat": tg.SELF, "post": None, "poll": None}


def testers(plan):
    """Uploads the build to a testing folder. Your bot posts it, with a poll, to the tester group, or
    you get the message to send. Nothing public changes. Returns None when it was called off (back to
    the screen)."""
    conf = plan.conf
    chat, tconf = tester_chat(conf)
    if not chat:
        return None
    if any("ROM zip" not in P["what"] for P in plan.ph.values()):
        print("\n %sYour testers need the ROM. Pick other files with 3.%s" % (C["y"], C["0"]))
        return None
    if not pub.ready(plan, how="files"):
        return None
    for d in plan.devices:
        P = plan.ph[d]
        key = pub.release_key_for(P["rom"])
        old = pub.load_checkpoint(key).get("testing") or {}
        print("\n %s━━ %s (%s), for your testers ━━%s" % (C["b"], P["facts"]["model"], d, C["0"]))
        if old.get("post") and not old.get("public") and not yes(
                "Your testers have this build already (since %s). Send it again?" % old.get("at"), False):
            continue
        boot_zip = pub.make_boot_zip(P["rom"], P["boot_name"]) if "IMGs" in P["what"] else None
        folder = hosts.under(P["folder"], hosts.TESTING) if P["host"] != "manual" else ""
        files, tmp = pub.prepare_boot_zip_artifacts(boot_zip, P["imgs_mode"])
        imgs = [os.path.basename(f) for f in files]
        links = {}
        try:
            if P["host"] == "manual":
                a = pub.manual_links(P, d, boot_zip, True)
                links = {"download": a[1], "recovery": a[3] if len(a) > 3 else ""}
            else:
                pub.upload_files(conf, d, folder, [P["rom"]] + files, P["imgs_sub"], key)
                links = {"download": hosts.link(conf, d, P["version"], folder, os.path.basename(P["rom"])),
                         "recovery": pub.imgs_link(conf, d, P["version"], folder, P["boot_name"] or "", P["imgs_mode"],
                                                   sub=P["imgs_sub"]) if files else ""}
                if P["host"] == "server":
                    links = {k: re.sub(r"/([^/]+/?)$", r"/%s/\1" % hosts.TESTING, v) if v and "/%s/" % hosts.TESTING not in v
                             else v for k, v in links.items()}
        except hosts.HostError as e:
            raise Fail(str(e))
        finally:
            pub.shutil.rmtree(tmp, ignore_errors=True) if tmp else None
        state = pub.post_state(plan, d, {"download": links["download"], "boot": links["recovery"]})
        if chat == tg.SELF:
            sent = hand_over(state, tconf, P["out"], d)
        else:
            print("\n %sTelegram%s" % (C["b"], C["0"]))
            sent = tg.send_testers(state, tconf, chat)
        if not sent:
            raise Fail("the build is uploaded, but your testers didn't get it: fix the line above, then "
                       "upload --testers again (the files aren't sent twice)")
        pub.mark_checkpoint(key, "testing", dict(
            sent, device=d, version=P["version"], rom=P["rom"], host=P["host"], folder=P["folder"], test_folder=folder,
            imgs_sub=P["imgs_sub"], imgs=imgs, files=P["files"], steps=P["steps"], notes=read(P["dev_file"]),
            instr=read(P["instr"]) if P["instr"] else None, links=links if P["host"] == "manual" else None,
            at=time.strftime("%Y-%m-%d %H:%M")))
        if sent["chat"] != chat:
            chat = sent["chat"]
            pub.save_local("TELEGRAM_TESTERS_CHAT_ID", chat)
        if chat == tg.SELF:
            tick(True, "The build is online for your testers")
        else:
            tick(True, "Your testers have it%s" % (", with a poll" if sent["poll"] else ""))
        tick(True, "The Updater, the website and the channel didn't change")
    print("\n When they're happy: %supload --public%s%s" % (C["b"], " " + plan.devices[0] if len(plan.devices) == 1 else "", C["0"]))
    return 0


def in_testing():
    """[(checkpoint name, what testers() wrote)] of the builds only testers have, newest first."""
    out = []
    for p in glob.glob(os.path.join(pub.RELEASE_STATE_DIR, "*.json")):
        t = pub.load_checkpoint(os.path.basename(p)[:-5]).get("testing")
        if t and not t.get("public"):
            out.append((os.path.basename(p)[:-5], t))
    return sorted(out, key=lambda x: x[1].get("at", ""), reverse=True)


def move_from_testing(conf, d, P, key):
    """Before a release: a build the testers have moves to its public folder, so it isn't sent again."""
    t = pub.load_checkpoint(key).get("testing")
    if not t or t.get("public") or t.get("host") != P["host"]:
        return
    if P["host"] == "manual":
        P["links"] = P.get("links") or t.get("links")
        return
    rom, sub = os.path.basename(P["rom"]), t.get("imgs_sub") or ""
    own = [n for n in t.get("imgs") or [] if sub and n.endswith(".img")]
    top = [rom] + [n for n in t.get("imgs") or [] if n not in own]
    print(" Moving it out of the testing folder, so it isn't uploaded again ...")
    try:
        if own:
            hosts.move(conf, d, hosts.under(t["test_folder"], sub), hosts.under(P["folder"], P["imgs_sub"]), own)
        hosts.move(conf, d, t["test_folder"], P["folder"], top)
    except hosts.HostError as e:
        print(" %sThat didn't work (%s), so it's uploaded again. The copy in %s/ can go.%s" % (
            C["y"], e, hosts.TESTING, C["0"]))
        pub.mark_checkpoint(key, "uploaded", {})
        return
    now = {"host": P["host"], "folder": P["folder"], "files": sorted(top), "at": time.strftime("%Y-%m-%d %H:%M")}
    if own:
        now["imgs"] = dict(now, folder=hosts.under(P["folder"], P["imgs_sub"]), files=sorted(own))
    pub.mark_checkpoint(key, "uploaded", now)


def public(device=None):
    """`upload --public`: what the testers have, for everyone."""
    print("\n %s⚗  Alch3myOS, from testers to everyone%s" % (C["b"] + C["m"], C["0"]))
    pub.fresh_start(pub.load_conf(os.path.join(pub.HERE, "release.conf")))
    conf = pub.load_conf(os.path.join(pub.HERE, "release.conf"))
    waiting = [(k, t) for k, t in in_testing() if not device or t["device"] == device]
    if not waiting:
        raise Fail("your testers have no build%s waiting. Send them one: upload --testers" % (
            " of the " + model_of(device, conf) if device else ""))
    key, t = waiting[0] if len(waiting) == 1 else waiting[pick("Which one?", [
        ("%s %s" % (model_of(t["device"], conf), t["version"]), "with your testers since " + t["at"]) for _, t in waiting])]
    d = t["device"]
    rom = next((p for p in [t["rom"]] + [p for _, p in pub.find_builds(d)]
                if os.path.isfile(p) and pub.release_key_for(p) == key), None)
    if not rom:
        raise Fail("%s isn't in out/ anymore, and it's needed for the release's checksums and boot images. Copy "
                   "it back to %s" % (os.path.basename(t["rom"]), os.path.dirname(t["rom"])))
    plan = pub.Plan(conf, [(d, rom)])
    P = plan.ph[d]
    pub.set_files(conf, d, P, t["files"])
    plan.where()
    P["folder"], P["imgs_sub"] = t["folder"], t["imgs_sub"]
    P["steps"] = t["steps"] if t["steps"] in pub.STEPS else "keep" if t["steps"] in (1, 3) else "edited"
    with open(P["dev_file"], "w", encoding="utf-8") as f:
        f.write(t["notes"])
    if P["steps"] != "keep" and t.get("instr") is not None:
        P["instr"] = os.path.join(P["out"], d + "-instructions.md")
        with open(P["instr"], "w", encoding="utf-8") as f:
            f.write(t["instr"])
    else:
        P["instr"] = None

    tconf = tg.settings()
    votes, name = t.get("votes"), "%s %s" % (P["facts"]["model"], P["version"])
    print("\n %s%s%s  %swith your testers since %s%s" % (C["b"], name, C["0"], C["d"], t["at"], C["0"]))
    if t.get("poll") and not votes and tconf.get("TG_TOKEN"):
        got, why = tg.close_poll(tconf, t["chat"], t["poll"])
        if got:
            votes = got
            pub.mark_checkpoint(key, "testing", dict(t, votes=votes))
        else:
            print("   %s· Couldn't read the poll (%s)%s" % (C["d"], why, C["0"]))
    if votes:
        good, bad = votes["good"], votes["bad"]
        print("   Your testers: %s%d say%s it works%s, %s" % (
            C["g"], good, "s" if good == 1 else "", C["0"],
            "%s%d found a problem%s" % (C["y"], bad, C["0"]) if bad else "no problems"))
    pub.topic("testers")
    if not yes("Make it public anyway?" if votes and votes["bad"] else "Make it public now?" if votes else
               "Do your testers say it works? Make it public now?", not (votes and votes["bad"])):
        if votes and t.get("poll") and yes("Ask your testers again (a new poll)?", False):
            V = {"version": P["version"], "model": P["facts"]["model"]}
            t = dict(t, poll=tg.send_poll(tconf, t["chat"], V, t.get("post")), votes=None)
            pub.mark_checkpoint(key, "testing", t)
        raise Fail("nothing public changed")
    pub.show_plan(plan, plan.checks())
    if not pub.ready(plan):
        raise Fail("nothing public changed")
    rc = pub.release(plan)
    done = pub.load_checkpoint(key).get("testing") or t
    pub.mark_checkpoint(key, "testing", dict(done, public=time.strftime("%Y-%m-%d %H:%M")))
    return rc


# ---- Pull a release back ------------------------------------------------------------------------

def git_out(*args):
    return pub._git(REPO, *args)


def last_change(path):
    """How this phone got its current build: {"commit", "time", "now", "before", "pulled"}, or None.
    now/before: the builds, None for no build. pulled: the last change was a pull back."""
    now = newest(git_out("show", "HEAD:" + path))
    name = (now or {}).get("filename")
    commits = git_out("log", "-n", "60", "--format=%H", "--", path).split()
    for i, c in enumerate(commits):
        older = newest(git_out("show", "%s^:%s" % (c, path)))
        if (older or {}).get("filename") != name:
            notes = tg.notes_in(git_out("log", "-1", "--format=%B", c))
            return {"commit": c, "time": int(git_out("log", "-1", "--format=%ct", c).strip() or 0),
                    "now": now, "before": older, "pulled": "Pulled back" in notes, "notes": notes}
    return None


def states_of(name):
    """What this computer remembers about releasing a build: its checkpoint names."""
    return [os.path.basename(p)[:-5] for p in glob.glob(os.path.join(
        pub.RELEASE_STATE_DIR, "%s-*.json" % re.sub(r"[^A-Za-z0-9._-]", "_", name)))]


def file_folder(build, conf, d):
    """The folder a public build's file belongs in on this phone's host ("" if it isn't there)."""
    url, name, host = build.get("download"), build.get("filename"), hosts.host_of(conf, d)
    if host == "sourceforge":
        m = re.search(r"sourceforge\.net/projects/%s/files/(.+)/[^/]+/download" % re.escape(conf.get("SF_PROJECT", "")), url or "")
        return urllib.parse.unquote(m.group(1)) if m else ""
    for key in states_of(name):
        for up in (pub.load_checkpoint(key).get(k) or {} for k in ("uploaded", "pulled")):
            if up.get("host") == host and up.get("folder"):
                return up["folder"]
    return hosts.where(conf, d, build.get("version"))


def restore(path, commit, now_text):
    """Puts a file back as it was before a commit, when nobody changed it since. Returns True if so."""
    full = os.path.join(REPO, path)
    if git_out("show", "%s:%s" % (commit, path)) != now_text:
        return False
    r = subprocess.run(["git", "-C", REPO, "show", "%s^:%s" % (commit, path)], capture_output=True)
    with open(full, "wb") as f:
        f.write(r.stdout if r.returncode == 0 else b"")
    return True


def changelog_notes(d, commit):
    """The lines a release's commit has about its changelogs, for the commit that brings it back."""
    if not commit:
        return []
    notes, path = tg.notes_in(git_out("log", "-1", "--format=%B", commit)), "changelogs/%s.txt" % d
    if "Device changelog" not in notes:
        top = tg.entries_in(git_out("show", "%s:%s" % (commit, path)))[:1]
        own = path in git_out("show", "--name-only", "--format=", commit).split()
        notes["Device changelog"] = top[0][0] if top and own else "none"
    return ["%s: %s" % (k, notes[k]) for k in ("Source changelog", "Device changelog") if notes.get(k)]


def undo(device=None):
    """`upload undo`: a phone goes back to the build it had before its last release. Run again, the
    release comes back."""
    print("\n %s⚗  Pull a release back%s" % (C["b"] + C["m"], C["0"]))
    pub.fresh_start(pub.load_conf(os.path.join(pub.HERE, "release.conf")))
    conf = pub.load_conf(os.path.join(pub.HERE, "release.conf"))
    found = []
    for d, variant, _ in phones(conf):
        if device and d != device:
            continue
        path = "builds/%s/%s.json" % (variant, d)
        ch = last_change(path)
        if ch and (ch["now"] or ch["pulled"]):
            found.append((ch["time"], d, variant, path, ch))
    found.sort(key=lambda x: x[0], reverse=True)
    if not found:
        raise Fail("%s has no release to pull back" % (model_of(device, conf) if device else "no phone"))
    pub.topic("undo")
    if len(found) == 1:
        c = 0
    else:
        print("\n What do you want to change back?")
        c = pick("Release", [("%s: %s" % (model_of(d, conf), "put %s back" % ch["before"].get("version") if ch["pulled"] else
                                         "pull %s back" % ch["now"].get("version")),
                              ("pulled back " if ch["pulled"] else "released ") + pub.ago(at))
                             for at, d, _, _, ch in found[:9]])
    _, d, variant, path, ch = found[c]
    model, back = model_of(d, conf), ch["pulled"]
    was, to = ch["now"], ch["before"]
    build = to if back else was

    print("\n The %s%s%s goes back to %s." % (C["b"], model, C["0"], "%s%s%s from %s" % (
        C["b"], to.get("version"), C["0"], pub.utc(to.get("timestamp") or 0).strftime("%d %B")) if to else "no build at all"))
    text = git_out("show", "%s^:%s" % (ch["commit"], path)) if to else '{\n  "response": []\n}\n'
    if to and not back:
        ok, why = ci.downloads(to.get("download") or "")
        if not ok:
            print(" %s%s isn't online anymore (%s), so phones couldn't download it.%s" % (C["y"], to.get("version"), why, C["0"]))
            if not yes("Offer phones nothing instead?"):
                raise Fail("nothing was changed")
            to, text = None, '{\n  "response": []\n}\n'
    reason = ""
    if not back:
        print(" %sPhones that have %s already stay on it: the Updater never goes back. They get your next build.%s" % (
            C["d"], was.get("version"), C["0"]))
        reason = " ".join(ask("A reason for the Telegram post (Enter for none):").split())[:200]
    if not yes("Put %s back?" % build.get("version") if back else "Pull %s back?" % build.get("version")):
        raise Fail("nothing was changed")

    ok, why = pub.sync_ota(conf)
    if not ok:
        raise Fail(why)
    if newest(git_out("show", "HEAD:" + path)) != was:
        raise Fail("the %s got another build on GitHub meanwhile. Run upload undo again" % model)
    if back:
        moved = move_file(conf, d, build, back=True)
        ok, why = ci.downloads(build.get("download") or "")
        if not ok and moved and hosts.host_of(conf, d) == "sourceforge":
            print("   %s· Its download link needs a few minutes more: SourceForge is still noticing it (%s)%s" % (C["d"], why, C["0"]))
        elif not ok:
            print(" %sIts download link doesn't work (%s), so phones couldn't get it: %s%s" % (
                C["y"], why, build.get("download") or "no link", C["0"]))
            if not yes("Offer it to phones anyway?", False):
                raise Fail("%s stays pulled back" % build.get("version"))
    with open(os.path.join(REPO, path), "w", encoding="utf-8") as f:
        f.write(text)
    changed = [path]
    for p in ("changelogs/%s.txt" % d, "instructions/%s.md" % d):
        now_text = git_out("show", "HEAD:" + p)
        if p in git_out("show", "--name-only", "--format=", ch["commit"]).split():
            if restore(p, ch["commit"], now_text):
                changed.append(p)
            else:
                print(" %s· %s was changed since, so it stays as it is%s" % (C["y"], p, C["0"]))
    title = "%s: %s %s" % (model, build.get("version"), "is back" if back else "pulled back")
    body = ["%s: %s" % ("Put back" if back else "Pulled back", build.get("filename"))]
    if reason:
        body.append("Reason: " + reason)
    body += changelog_notes(d, git_out("log", "-1", "--format=%H", ch["commit"] + "^", "--", path).strip())
    for cmd in (["add"] + changed, ["commit", "-q", "-m", title, "-m", "\n".join(body)]):
        r = subprocess.run(["git", "-C", REPO] + cmd, capture_output=True, text=True)
        if r.returncode != 0:
            subprocess.run(["git", "-C", REPO, "checkout", "-q", "HEAD", "--"] + changed, capture_output=True)
            raise Fail("git couldn't commit it: %s" % (r.stderr or r.stdout).strip())
    tick(True, "Committed: " + title)

    can_push = pub.can_push_ota(conf)[0]
    if not can_push and not pub.gh_status()[0]:
        pub.guide("gitpush")
        raise Fail("it's committed in vendor/OTA, but not on GitHub yet. Then run upload --pr")
    pub.send_ota(conf, [d], build.get("version"), can_push, not can_push, title=title)
    if can_push:
        tick(True, "The Updater offers %s" % (to["version"] + " again" if to else "nothing"))
        tick(True, "The website shows it too")
        if not back:
            move_file(conf, d, build, back=False)
        if pub.github_posts(conf):
            tick(True, "GitHub %s the Telegram post" % ("puts back" if back else "marks"))
        else:
            tconf = tg.settings()
            ok, why = tg.put_back(d, build.get("filename"), tconf) if back else \
                tg.pull_back(d, build.get("filename"), (to or {}).get("version"), reason, tconf)
            tick(ok is not False, ("The Telegram post is as it was" if back else "The Telegram post says so") if ok else
                 "Telegram: nothing to change",
                 "The Telegram post couldn't be changed (%s): edit it by hand" % why)
        print("\n %sPhones see it within a few minutes. Changed your mind? upload undo %s again.%s" % (C["d"], d, C["0"]))
    else:
        print("\n %sIt happens once a lead merges the pull request. The file itself stays where it is.%s" % (C["d"], C["0"]))
    return 0


def move_file(conf, d, build, back):
    """A pulled back ROM goes into pulled-back/ next to where it was, so old links don't work; and back.
    Returns whether it's there now."""
    folder, name = file_folder(build, conf, d), build.get("filename")
    host = hosts.host_of(conf, d)
    if host == "manual" or not folder:
        if not back:
            print("   %s· %s stays online where it was uploaded%s" % (C["d"], name, C["0"]))
        return False
    other = hosts.under(folder, hosts.PULLED)
    try:
        hosts.move(conf, d, other if back else folder, folder if back else other, [name])
        tick(True, "%s %s" % (name, "is back in its folder" if back else "moved to %s/, not deleted" % hosts.PULLED))
    except hosts.HostError as e:
        print("   %s· %s stays where it is (%s)%s" % (C["y"], name, e, C["0"]))
        return False
    for key in states_of(name):
        pub.mark_checkpoint(key, "pulled", {} if back else {"host": host, "folder": folder})
        pub.mark_checkpoint(key, "uploaded", {})
    return True


# ---- Is it really out? --------------------------------------------------------------------------

UA = {"User-Agent": "Alch3myOS-release-check", "Cache-Control": "no-cache"}


def fetch(url):
    """(status, text) of a web page or file; status 0 when it can't be reached."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25) as r:
            return r.status, r.read(4 << 20).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except (urllib.error.URLError, OSError, ValueError) as e:
        return 0, str(getattr(e, "reason", e))


def size_online(url):
    """How big the file behind a download link is, without downloading it (None: it doesn't say)."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=dict(UA, Range="bytes=0-0")), timeout=25) as r:
            m = re.search(r"/(\d+)$", r.headers.get("Content-Range") or "")
            return int(m.group(1)) if m else int(r.headers["Content-Length"]) if r.status == 200 and \
                (r.headers.get("Content-Length") or "").isdigit() else None
    except (urllib.error.URLError, OSError, ValueError):
        return None


def online(conf, path):
    return "https://raw.githubusercontent.com/%s/refs/heads/%s/%s" % (pub.UPSTREAM_OTA_REPO, conf.get("OTA_BRANCH", "17"), path)


def check_download(conf, d, e, variant):
    ok, why = ci.downloads(e["download"])
    if not ok:
        return False, "The download doesn't work yet (%s)" % why
    size = size_online(e["download"])
    if size is not None and size != e["size"]:
        there, built = pub.human(size), pub.human(e["size"])
        if there == built:
            there, built = "%d bytes" % size, "%d" % e["size"]
        return False, "The download is %s, but the build is %s" % (there, built)
    return True, "Download works: %s%s" % (pub.human(e["size"]), ", the same size as the build" if size else "")


def check_imgs(conf, d, e, variant):
    url = e.get("recovery")
    if not url:
        return None, "No boot images in this release"
    folder = ci.is_folder(url)
    ok, why = ci.downloads(url, folder=folder)
    if not ok:
        return False, "The boot images link doesn't work yet (%s)" % why
    if folder:
        n = len(set(re.findall(r"\b(?:init_boot|vendor_kernel_boot|vendor_boot|boot|dtbo|recovery)\.img\b", fetch(url)[1])))
        return True, "Boot images: %s" % ("%d files in their folder" % n if n else "their folder opens")
    return True, "Boot images download"


def check_updater(conf, d, e, variant):
    code, text = fetch(online(conf, "builds/%s/%s.json" % (variant, d)))
    there = newest(text) if code == 200 else None
    if there and there.get("filename") == e["filename"]:
        return True, "The Updater offers %s" % e["version"]
    return False, "The Updater still has %s" % ((there or {}).get("version") or "nothing") if code == 200 else \
        "GitHub didn't answer (%s)" % (code or text)


def check_website(conf, d, e, variant):
    site = (conf.get("WEBSITE") or "https://alch3myos.github.io").rstrip("/")
    code, _ = fetch(site + "/downloads.html")
    if code != 200:
        return False, "The website doesn't answer (%s)" % (code or "no connection")
    mine = tg.changelog_entries(os.path.join(REPO, "changelogs", d + ".txt"))[:1]
    code, text = fetch(online(conf, "changelogs/%s.txt" % d))
    title = mine[0][0] if mine else ""
    if title and (code != 200 or not text.lstrip("\n").startswith(title)):
        return False, "The website still has the old changelog"
    code, text = fetch(online(conf, "instructions/%s.md" % d))
    p = os.path.join(REPO, "instructions", d + ".md")
    if os.path.isfile(p) and (code != 200 or text.strip() != read(p).strip()):
        return False, "The website still has the old install steps"
    return True, "The website shows it, with its changelog and install steps"


def before(found, when):
    """Whether a post's time is before the build was made: then it's an older build's."""
    try:
        return bool(found) and datetime.datetime.fromisoformat(found.group(1)) < when
    except (ValueError, TypeError):
        return False


def check_telegram(conf, d, e, variant):
    chat = tg.simple_conf(os.path.join(pub.HERE, "release.conf")).get("TELEGRAM_CHAT_ID", "") \
        if pub.github_posts(conf) else next(iter(tg.targets_for(tg.settings(), d)), "")
    if not chat.startswith("@"):
        return None, "Telegram: can't look into %s from here" % (chat or "a chat that isn't set")
    code, text = fetch("https://t.me/s/" + chat[1:])
    when = pub.utc(e.get("timestamp") or 0)
    days = ["%s %d, %d" % (t.strftime("%B"), t.day, t.year) for t in (when + datetime.timedelta(days=n) for n in (-1, 0, 1))]
    title = "%s %s for the %s" % (conf.get("PROJECT_NAME") or "Alch3myOS", e["version"], model_of(d, conf))
    for block in re.split(r'class="tgme_widget_message_wrap', text)[1:]:
        words = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", block)).split())
        if before(re.search(r'<time[^>]*\sdatetime="([^"]+)"', block), when):
            continue
        if title in words and re.search(r"\b%s\b" % re.escape(d), words) and any(day in words for day in days):
            return (False, "The Telegram post says it's pulled back") if "Pulled back" in words else \
                (True, "The Telegram post is up in %s" % chat)
    if code != 200:
        return None, "Telegram: %s, so look at %s yourself" % (
            "t.me can't be reached from here" if not code else "%s has no public page" % chat, chat)
    run, over = github_run(conf) if pub.github_posts(conf) else ("", False)
    return False, "No Telegram post in %s yet%s" % (chat, run), over


def github_run(conf):
    """What GitHub's release check says about a post that isn't there: (text, whether it gave up on it)."""
    code, text = fetch("https://api.github.com/repos/%s/actions/workflows/release.yml/runs?per_page=5&branch=%s" % (
        pub.UPSTREAM_OTA_REPO, conf.get("OTA_BRANCH", "17")))
    try:
        run = json.loads(text)["workflow_runs"][0]
    except (ValueError, KeyError, IndexError, TypeError):
        return "", False
    if run.get("status") != "completed":
        return ": GitHub is still checking the release", False
    if run.get("conclusion") == "success":
        return "", False
    return ": GitHub's check failed. See why, and press Re-run there once it's fixed: %s" % run.get("html_url"), \
        run.get("head_sha") == git_out("rev-parse", "HEAD").strip()


CHECKS = [check_download, check_imgs, check_updater, check_website, check_telegram]
WAIT, TRIES = int(os.environ.get("VERIFY_WAIT") or 30), 40


def verify(devices, wait=False):
    """Looks at a release the way a user would. wait: keeps looking while GitHub and SourceForge catch
    up. Returns 0 when everything is there."""
    conf = pub.load_conf(os.path.join(pub.HERE, "release.conf"))
    all_good = True
    for d in devices:
        variant, e = next(((v, b) for x, v, b in phones(conf) if x == d and b), (None, None))
        if not e:
            raise Fail("the %s has no release yet" % model_of(d, conf))
        print("\n %sIs %s for the %s really out?%s%s" % (C["b"], e["version"], model_of(d, conf), C["0"],
                                                         "  %s(Ctrl+C stops looking; nothing changes)%s" % (C["d"], C["0"]) if wait else ""))
        todo, said = list(CHECKS), None
        try:
            for attempt in range(TRIES if wait else 1):
                with concurrent.futures.ThreadPoolExecutor(len(todo)) as ex:
                    found = list(ex.map(lambda f: f(conf, d, e, variant), todo))
                bad, over = [], True
                for f, (ok, text, *gave_up) in zip(todo, found):
                    if ok is False:
                        bad.append((f, text))
                        over = over and gave_up == [True]
                    elif ok:
                        tick(True, text)
                    else:
                        print("   %s· %s%s" % (C["d"], text, C["0"]))
                todo = [f for f, _ in bad]
                if over:
                    break
                if wait and attempt < TRIES - 1:
                    now = "; ".join(t for _, t in bad)
                    if now != said:
                        print("   %s… %s. Looking again every %d seconds.%s" % (C["d"], now, WAIT, C["0"]))
                        said = now
                    time.sleep(WAIT)
        except KeyboardInterrupt:
            print("\n Stopped looking. Any time: upload verify %s" % d)
            return 0
        if bad:
            all_good = False
            for _, text in bad:
                tick(False, "", text)
            print(" %s%s Look again: upload verify %s%s" % (
                C["y"], "1 thing isn't right yet." if len(bad) == 1 else "%d things aren't right yet." % len(bad), d, C["0"]))
        else:
            print(" %sEverything is out.%s" % (C["b"], C["0"]))
    return 0 if all_good else 1


def verify_command(device=None):
    conf = pub.load_conf(os.path.join(pub.HERE, "release.conf"))
    pub.fresh_start(conf)
    out = [d for d, _, e in phones(conf) if e]
    mine = [d for d in (conf.get("MY_DEVICES") or "").split() if d in out]
    d = the_phone(conf, device, mine or out)
    if not d:
        raise Fail("no phone has a release yet")
    return verify([d])


# ---- Every phone --------------------------------------------------------------------------------

def version_of(e):
    return tuple(int(x) for x in re.findall(r"\d+", (e or {}).get("version") or "0"))


def status(argv=()):
    """`upload status`: every phone in one table. --behind, --missing: only those. --links: try each download."""
    conf = pub.load_conf(os.path.join(pub.HERE, "release.conf"))
    pub.catch_up(conf)
    conf = pub.load_conf(os.path.join(pub.HERE, "release.conf"))
    rows = [(d, v, e) for d, v, e in phones(conf) if conf.get("MODEL_" + d) and (e or v == "gapps")]
    top = max([version_of(e) for _, _, e in rows] or [(0,)])
    behind = [r for r in rows if r[2] and version_of(r[2]) < top]
    none = [r for r in rows if not r[2]]
    if "--behind" in argv or "--missing" in argv:
        rows = behind if "--behind" in argv else none
    names = [k[6:] for k in conf if k.startswith("MODEL_")]
    rows.sort(key=lambda r: ([-x for x in version_of(r[2])], names.index(r[0]), r[1]))
    testing = {t["device"]: t for _, t in in_testing()}
    links = {}
    if "--links" in argv:
        with concurrent.futures.ThreadPoolExecutor(8) as ex:
            links = dict(zip([(r[0], r[1]) for r in rows if r[2]],
                             ex.map(lambda r: ci.downloads(r[2].get("download") or ""), [r for r in rows if r[2]])))
    print("\n %s⚗  Alch3myOS phones%s\n" % (C["b"] + C["m"], C["0"]))
    if not rows:
        print("  None.")
    else:
        wide = max(len(conf["MODEL_" + d]) for d, _, _ in rows) + 2
        code = max(len(d) for d, _, _ in rows) + 2
        print("  %s%-*s%-*s%-8s%-13s%s%s" % (C["d"], wide, "Phone", code, "Codename", "Online", "Built", "Maintainer", C["0"]))
    for d, v, e in rows:
        who = pub.conf_for(conf, "MAINTAINER", d) if conf.get("MAINTAINER_" + d) else ""
        extra = "  vanilla" if v == "vanilla" else ""
        if d in testing and (not e or testing[d]["version"] != e.get("version")):
            extra += "  (%s is with your testers)" % testing[d]["version"]
        if (d, v) in links:
            ok, why = links[(d, v)]
            extra += "  " + (C["g"] + "✔ downloads" if ok else C["r"] + "✗ " + why) + C["0"]
        col = C["d"] if not e else C["g"] if version_of(e) == top else C["y"]
        print("  %-*s%s%-*s%s%s%-8s%s%-13s%s%s" % (
            wide, conf["MODEL_" + d], C["d"], code, d, C["0"], col, e["version"] if e else "none", C["0"],
            pub.utc(e["timestamp"]).strftime("%d %b %Y") if e else "-", who or C["r"] + "nobody yet" + C["0"], extra))
    say = ["%d on %s" % (len([r for r in rows if r[2] and version_of(r[2]) == top]), ".".join(map(str, top)))] if top != (0,) else []
    if not ("--behind" in argv or "--missing" in argv):
        say += ["%d behind" % len(behind)] * bool(behind) + ["%d without a build" % len(none)] * bool(none)
        print("\n  %s%s.%s" % (C["d"], ", ".join(say), C["0"]))
        nameless = sorted({d for d, _, e in phones(conf) if not conf.get("MODEL_" + d)})
        if nameless:
            print("  %sNot set up yet (upload add): %s%s" % (C["d"], ", ".join(nameless), C["0"]))
    return 0


# ---- A new phone --------------------------------------------------------------------------------

def put_line(text, key, value):
    """KEY=value in release.conf: changed where it is, else after the last line of its kind."""
    if re.search(r"(?m)^%s=" % re.escape(key), text):
        return re.sub(r"(?m)^%s=.*$" % re.escape(key), lambda m: "%s=%s" % (key, value), text)
    kind = key.split("_")[0] + "_"
    lines = text.rstrip("\n").split("\n")
    at = max([i for i, l in enumerate(lines) if re.match(re.escape(kind) + r"[a-z0-9]", l)] or [len(lines) - 1])
    lines.insert(at + 1, "%s=%s" % (key, value))
    return "\n".join(lines) + "\n"


def add_phone(code=None):
    """`upload add`: a new phone for the Updater, the website and the changelogs."""
    print("\n %s⚗  Add a phone%s" % (C["b"] + C["m"], C["0"]))
    pub.fresh_start(pub.load_conf(os.path.join(pub.HERE, "release.conf")))
    shared = os.path.join(pub.HERE, "release.conf")
    conf = tg.simple_conf(shared)
    pub.topic("add")
    while not re.fullmatch(r"[a-z0-9][a-z0-9_]*", code or ""):
        if code:
            print("   %sA codename has only small letters, numbers and _%s" % (C["y"], C["0"]))
        code = ask("Its codename (like houji):").strip().lower()
    facts = pub.device_facts(code)["model"]
    cur = conf.get("MODEL_" + code) or (facts if facts != code else "")
    name = " ".join(ask("Its name (like Xiaomi 14)%s:" % pub.keep(cur), cur).split())
    if not name:
        raise Fail("a phone needs a name; nothing was changed")
    me = pub._git(REPO, "config", "user.name").strip()
    who_now = conf.get("MAINTAINER_" + code) or me
    who = " ".join(ask("Who maintains it%s:" % pub.keep(who_now), who_now).split())

    ok, why = pub.sync_ota(pub.load_conf(shared))
    if not ok:
        raise Fail(why)
    text = read(shared)
    new = put_line(put_line(text, "MAINTAINER_" + code, who), "MODEL_" + code, name)
    made = {}
    for path, body in (("builds/gapps/%s.json" % code, '{\n  "response": []\n}\n'), ("changelogs/%s.txt" % code, ""),
                       ("instructions/%s.md" % code, "")):
        if not os.path.exists(os.path.join(REPO, path)):
            made[path] = body
    if new == text and not made:
        print(" %s✔ The %s is set up already%s" % (C["g"], name, C["0"]))
        return 0
    print("\n   MODEL_%s=%s\n   MAINTAINER_%s=%s" % (code, name, code, who))
    for path in made:
        print("   " + path)
    if not yes("Add it?"):
        raise Fail("nothing was changed")
    if new != text:
        with open(shared, "w", encoding="utf-8") as f:
            f.write(new)
    for path, body in made.items():
        with open(os.path.join(REPO, path), "w", encoding="utf-8") as f:
            f.write(body)
    title = "%s: %s" % (name, "new maintainer or name" if conf.get("MODEL_" + code) else "a new phone")
    files = ["tools/release.conf"] + list(made)
    for cmd in (["add"] + files, ["commit", "-q", "-m", title]):
        r = subprocess.run(["git", "-C", REPO] + cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise Fail("git couldn't commit it: %s" % (r.stderr or r.stdout).strip())
    tick(True, "Committed: " + title)
    conf = pub.load_conf(shared)
    can_push = pub.can_push_ota(conf)[0]
    if can_push or pub.gh_status()[0]:
        pub.send_ota(conf, [code], None, can_push, not can_push, title=title)
        tick(True, "The website lists it by itself" + ("" if can_push else ", once a lead merges it"))
    else:
        print("   Committed in vendor/OTA. Send it when you're ready: upload --pr")
    print("\n %sIts model numbers let the website know a visitor has one (optional): IDS_%s=... in tools/release.conf\n"
          " Next: getphone %s%s" % (C["d"], code, code, C["0"]))
    return 0
