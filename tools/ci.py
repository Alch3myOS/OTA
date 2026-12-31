#!/usr/bin/env python3
# What GitHub runs on every push to this repo (.github/workflows/release.yml).
#
#   1. every builds/*/*.json loads in the Updater (the same check as publish.py --check)
#   2. each phone with a NEW build in this push: its download and IMGs links really download, or
#      the IMGs folder opens when they went up as separate files (retried for up to 20 minutes:
#      a new SourceForge file takes a while to reach the mirrors)
#   3. that release is posted to Telegram, when tools/release.conf says TG_POST_FROM=github. One
#      whose links failed, or that Telegram refused, is tried again on the next push.
#   4. a release that was pulled back (`upload undo`) isn't a new one: its Telegram post is marked
#      instead, and marked back when it's put back
#   Anything wrong: a message to the maintainers' chat (TELEGRAM_ALERT_CHAT_ID) and a failed run,
#   which GitHub emails to whoever pushed.
#
#   python3 tools/ci.py [BEFORE_SHA]     what the workflow runs on a push
#   python3 tools/ci.py --post DEVICE    post that phone's latest release (again)
#   python3 tools/ci.py --test DEVICE    send it to TELEGRAM_TEST_CHAT_ID only
#   python3 tools/ci.py --pr BASE_SHA    check a pull request (.github/workflows/pr-check.yml): every
#                                        JSON loads, each new build is newer and its links download.
#                                        Posts nothing; needs no secrets (safe for forks).
#
# The bot token and chats come from the repo's secrets (Settings > Secrets and variables > Actions):
#   TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, and optionally TELEGRAM_TEST_CHAT_ID, TELEGRAM_ALERT_CHAT_ID.
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import telegram as tg  # noqa: E402

STATE_DIR = os.environ.get("TG_STATE_DIR") or os.path.join(REPO, ".tgstate")
LINK_TRIES = int(os.environ.get("LINK_TRIES") or 20)
LINK_WAIT = int(os.environ.get("LINK_WAIT") or 60)


def say(msg):
    print(msg, flush=True)


def git(*args):
    r = subprocess.run(["git", "-C", REPO] + list(args), capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def newest(text):
    try:
        return (json.loads(text).get("response") or [None])[0]
    except (ValueError, AttributeError):
        return None


def comparable(before):
    known = before and set(before) != {"0"}
    if known and git("cat-file", "-e", before + "^{commit}") is None:
        git("fetch", "-q", "origin", before)  # squashed away: GitHub still has it
    return bool(known) and git("cat-file", "-e", before + "^{commit}") is not None


def changed_builds(before):
    """[(device, variant, now, was)] for every phone whose newest build changed in this push."""
    if not comparable(before):
        say("::warning::No earlier commit to compare with, so new builds in this push can't be told from "
            "old ones and aren't posted. Post one with Run workflow.")
        return []
    out = []
    for variant in ("gapps", "vanilla"):
        d = os.path.join(REPO, "builds", variant)
        for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if not f.endswith(".json"):
                continue
            with open(os.path.join(d, f), encoding="utf-8") as fh:
                now = newest(fh.read())
            was = newest(git("show", "%s:builds/%s/%s" % (before, variant, f)) or "")
            if (now or {}).get("filename") != (was or {}).get("filename") or \
                    now and was and now.get("download") != was.get("download"):
                out.append((f[:-5], variant, now, was))
    return out


def older(now, was):
    """Did the phone go back from build was to an older one (now), or to none?"""
    return bool(was) and (not now or now.get("filename") != was.get("filename")
                          and int(now.get("timestamp") or 0) < int(was.get("timestamp") or 0))


def new_releases(before):
    """[(device, variant, entry)] for every phone with a new build in this push."""
    return [(d, v, now) for d, v, now, was in changed_builds(before) if now and not older(now, was)]


def pulled_releases(before):
    """[(device, now or None, was)] for every phone whose build was pulled back in this push."""
    return [(d, now, was) for d, _, now, was in changed_builds(before) if older(now, was)]


def mark_pulled(conf, pulled):
    """Marks the Telegram posts of pulled back releases. Returns [problems]."""
    problems, sent = [], [e[0] for e in memory()["posted"].values()]
    for device, now, was in pulled:
        reason = tg.release_notes(device).get("Reason", "")
        ok, why = tg.pull_back(device, was.get("filename"), (now or {}).get("version"), reason, conf, STATE_DIR)
        say("%s%s: %s was pulled back%s" % ("✔ " if ok else "::warning::", device, was.get("version"),
                                           ", and its Telegram post says so" if ok else
                                           ", but %s: if there is one, edit it by hand" % why))
        if not ok and was.get("filename") in sent:
            problems.append("%s: %s was pulled back, but its Telegram post couldn't be marked (%s). Edit it by hand."
                            % (device, was.get("version"), why))
    return problems


MEMORY = os.path.join(STATE_DIR, "releases.json")


def memory():
    """{"missed": [[device, variant, filename]], "posted": {"device/variant": [filename, download]}}"""
    try:
        with open(MEMORY, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"missed": [], "posted": {}}


def remember(missed, posted):
    """missed: releases that still have to be posted. posted: the ones that just were."""
    old = memory()["posted"]
    old.update(("%s/%s" % (d, v), [e.get("filename"), e.get("download")]) for d, v, e in posted)
    with open(MEMORY, "w", encoding="utf-8") as f:
        json.dump({"missed": missed, "posted": old}, f)


def not_posted(releases):
    """Leaves out what's in the channel already: "Re-run jobs" checks the same push again."""
    posted = memory()["posted"]
    return [(d, v, e) for d, v, e in releases
            if posted.get("%s/%s" % (d, v)) != [e.get("filename"), e.get("download")]]


def missed_releases(releases):
    """Releases of earlier pushes that never got posted and are still their phone's newest build."""
    out = []
    for device, variant, filename in memory()["missed"]:
        now = newest(git("show", "HEAD:builds/%s/%s.json" % (variant, device)) or "")
        if now and now.get("filename") == filename and (device, variant) not in [r[:2] for r in releases]:
            out.append((device, variant, now))
    return out


def is_folder(url):
    """Is this IMGs link a page with the separate .img files on it, instead of one file?"""
    return not re.search(r"(\.(zip|img|7z|xz)|/download)$", urllib.parse.urlsplit(url).path, re.I)


def downloads(url, folder=False):
    """(ok, why): does the link really start a download? Follows redirects; asks for one byte.
    folder: a web page is fine too, as long as it opens."""
    req = urllib.request.Request(url, headers={"Range": "bytes=0-0", "User-Agent": "Alch3myOS-release-check"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            status = getattr(r, "status", None) or 200
            ctype = r.headers.get("Content-Type", "")
            if folder and "text/html" in ctype:
                return True, "the folder opens"
            if "text/html" in ctype and status in (200, 206) and not r.headers.get("Content-Range"):
                return False, "it opens a web page, not the file (phones' Updater can't download it)"
            return True, "HTTP %d" % status
    except urllib.error.HTTPError as e:
        return False, "HTTP %d" % e.code
    except (urllib.error.URLError, OSError, ValueError) as e:
        return False, str(getattr(e, "reason", e))


def check_links(releases):
    """{(device, variant): [problems]}: every new release's links, tried together each round while
    new uploads reach the mirrors."""
    problems, waiting = {}, []
    for device, variant, entry in releases:
        found = problems[(device, variant)] = []
        if not entry.get("download"):
            found.append("%s: no download link" % device)
        waiting += [(found, device, name, url) for name, url in
                    (("download", entry.get("download")), ("IMGs", entry.get("recovery"))) if url]
    for attempt in range(1, LINK_TRIES + 1):
        failed = []
        for found, device, name, url in waiting:
            ok, why = downloads(url, folder=name == "IMGs" and is_folder(url))
            say("%s %s %s link: %s" % ("✔" if ok else "·", device, name, why))
            if not ok:
                failed.append((found, device, name, url, why))
        if not failed:
            return problems
        if attempt < LINK_TRIES:
            say("· trying %s again in %ds (%d/%d)" % ("it" if len(failed) == 1 else "those %d" % len(failed),
                                                      LINK_WAIT, attempt, LINK_TRIES))
            time.sleep(LINK_WAIT)
            waiting = [f[:4] for f in failed]
    for found, device, name, url, why in failed:
        found.append("%s: the %s link doesn't work (%s): %s" % (device, name, why, url))
    return problems


def alert(conf, lines):
    """Tells the maintainers' chat what went wrong (and the run's page)."""
    chat = conf.get("TELEGRAM_ALERT_CHAT_ID")
    run = ""
    if os.environ.get("GITHUB_SERVER_URL") and os.environ.get("GITHUB_RUN_ID"):
        run = "\n%s/%s/actions/runs/%s" % (os.environ["GITHUB_SERVER_URL"], os.environ.get("GITHUB_REPOSITORY", ""),
                                            os.environ["GITHUB_RUN_ID"])
    text = "⚠️ OTA release check failed\n" + "\n".join("• " + l for l in lines) + run
    say(text)
    if chat and conf.get("TG_TOKEN"):
        tg.Tg(conf["TG_TOKEN"]).call("sendMessage", {"chat_id": chat, "text": text[:4096],
                                                     "link_preview_options": {"is_disabled": True}})


RELEASE_PATHS = ("builds/", "changelogs/", "instructions/")
SOURCE_TXT = "changelogs/source.txt"


def pr_check(base):
    """A maintainer's release pull request, checked before a lead merges it. 0 = good."""
    sys.path.insert(0, HERE)
    import publish
    problems, back = [], []
    say("── Every Updater JSON loads")
    if publish.check_all() != 0:
        problems.append("a builds/*.json file wouldn't load in the Updater (see above)")
    changed = (git("diff", "--name-only", base, "HEAD") or "").split()
    conf = tg.simple_conf(os.path.join(HERE, "release.conf"))
    say("── Files in this pull request: %s" % (", ".join(changed) or "none"))
    outside = [f for f in changed if not f.startswith(RELEASE_PATHS)]
    if outside:
        say("::warning::This pull request also changes %s: a release only touches builds/, changelogs/ "
            "and instructions/. Review those by hand." % ", ".join(outside))
    if SOURCE_TXT in changed:
        say("::warning::This pull request changes %s, which only the project leads write." % SOURCE_TXT)
    for path in changed:
        m = re.match(r"builds/(gapps|vanilla)/([a-z0-9_]+)\.json$", path)
        if not m or not os.path.isfile(os.path.join(REPO, path)):
            continue
        device = m.group(2)
        with open(os.path.join(REPO, path), encoding="utf-8") as fh:
            now = newest(fh.read())
        was = newest(git("show", "%s:%s" % (base, path)) or "")
        pulled = older(now, was) and bool(tg.release_notes(device).get("Pulled back"))
        if pulled:
            back.append(device)
            say("✔ %s: pulls %s back%s" % (device, was.get("version"), " to " + now.get("version") if now else ""))
        if not now:
            continue
        if now.get("device") and now["device"] != device:
            problems.append("%s says it's for %s" % (path, now["device"]))
        for odd in publish.oddities(conf, device, now):
            say("::warning::%s" % odd)
        if not pulled and was and now.get("filename") != was.get("filename") \
                and int(now.get("timestamp") or 0) <= int(was.get("timestamp") or 0):
            problems.append("%s: %s isn't newer than %s, so the Updater won't offer it"
                            % (device, now.get("filename"), was.get("filename")))
    releases = new_releases(base)
    say("── New releases: %s" % (", ".join(d for d, _, _ in releases) or "none"))
    for found in check_links(releases).values():
        problems += found
    if problems:
        for p in problems:
            say("::error::%s" % p)
        return 1
    say("✔ Ready to merge%s" % (": Telegram posts it once it's merged" if releases else
                                ": its Telegram post says so once it's merged" if back else ""))
    return 0


def main(argv):
    if argv[:1] == ["--pr"]:
        if len(argv) < 2:
            sys.exit("usage: ci.py --pr BASE_SHA")
        return pr_check(argv[1])
    conf = tg.settings()
    channel = tg.simple_conf(os.path.join(HERE, "release.conf")).get("TELEGRAM_CHAT_ID")
    if channel:
        conf["TG_CHAT_ID"] = channel
    os.makedirs(STATE_DIR, exist_ok=True)
    if argv[:1] in (["--post"], ["--test"]):
        if len(argv) < 2:
            sys.exit("usage: ci.py --post|--test DEVICE")
        device = argv[1].strip().lower()
        state = tg.state_from_ota(device, conf) or tg.latest(conf, device, STATE_DIR)
        if argv[0] == "--test":
            target = conf.get("TG_TEST_CHAT_ID")
            if not target:
                sys.exit("no TELEGRAM_TEST_CHAT_ID secret")
            return 1 if tg.post(state, conf, [target], test=True) else 0
        rc = tg.release(state, conf, STATE_DIR)
        if rc != 1:
            entry = {"filename": state["values"].get("filename"), "download": state["links"].get("download")}
            sent = [(device, v, entry) for v in ("gapps", "vanilla") if (newest(
                git("show", "HEAD:builds/%s/%s.json" % (v, device)) or "") or {}).get("filename") == entry["filename"]]
            remember([m for m in memory()["missed"] if m[0] != device], sent)
        return 0 if rc == 0 else 1

    problems = []
    sys.path.insert(0, HERE)
    import publish
    say("── Checking every Updater JSON")
    if publish.check_all() != 0:
        problems.append("a builds/*.json file wouldn't load in the Updater (see the run's log)")

    posting = (conf.get("TG_POST_FROM") or "local").lower() == "github"
    before = argv[0] if argv else os.environ.get("BEFORE_SHA", "")
    releases = new_releases(before)
    say("── New releases in this push: %s" % (", ".join(d for d, _, _ in releases) or "none"))
    pulled = pulled_releases(before) if comparable(before) else []
    if pulled:
        say("── Pulled back in this push: %s" % ", ".join("%s %s" % (d, was.get("version")) for d, _, was in pulled))
        if posting:
            problems += mark_pulled(conf, pulled)
    again = missed_releases(releases) if posting else []
    if again:
        say("── Not posted yet from an earlier push: %s" % ", ".join(d for d, _, _ in again))
    releases += again
    if posting:
        done = [d for d, _, _ in releases]
        for device, _, entry in releases:
            ok, why = tg.put_back(device, entry.get("filename"), conf, STATE_DIR)
            if ok:
                say("✔ %s: %s is back, and its Telegram post is as it was" % (device, entry.get("version")))
            elif why:
                problems.append("%s: %s is back, but its Telegram post still says pulled back (%s)"
                                % (device, entry.get("version"), why))
        releases = not_posted(releases)
        done = [d for d in done if d not in [r[0] for r in releases]]
        if done:
            say("── Posted already: %s" % ", ".join(done))
        remember([(d, v, e.get("filename")) for d, v, e in releases], [])
    checked, good = check_links(releases), []
    for device, variant, entry in releases:
        problems += checked[(device, variant)]
        if not checked[(device, variant)]:
            good.append((device, variant, entry))

    if good and not posting:
        say("· TG_POST_FROM isn't github in tools/release.conf: the maintainer posts it, not GitHub")
    if good and posting and not conf.get("TG_TOKEN"):
        problems.append("TG_POST_FROM=github, but the repo has no TELEGRAM_BOT_TOKEN secret: nothing was posted")
        good = []
    posted = []
    for device, variant, entry in good if posting else []:
        say("── Posting %s to Telegram" % device)
        state = tg.state_from_ota(device, conf)
        if not state:
            problems.append("%s: couldn't read its release back from builds/%s" % (device, variant))
            continue
        rc = tg.release(state, conf, STATE_DIR)
        if rc != 1:
            posted.append((device, variant, entry))
        if rc == 1:
            problems.append("%s: the Telegram post didn't go out (see the run's log)" % device)
        elif rc == 2:
            problems.append("%s: the Telegram post failed in some chats (see the run's log)" % device)

    if posting:
        out = [r[:2] for r in posted]
        remember([(d, v, e.get("filename")) for d, v, e in releases if (d, v) not in out], posted)

    if problems:
        alert(conf, problems)
        return 1
    if posting and not releases and not done and not pulled:
        say("· No new build in this push, so there's nothing to post on Telegram. To post a phone's latest "
            "release: Actions > Release check and post > Run workflow, its codename, and \"post\".")
    say("✔ All good")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
