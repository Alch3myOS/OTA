#!/usr/bin/env python3
# Alch3myOS: what GitHub runs on every push to this repo (.github/workflows/release.yml).
#
#   1. every builds/*/*.json loads in the Updater (the same check as publish.py --check)
#   2. each phone with a NEW build in this push: its download and IMGs links really download
#      (retried for a few minutes: a new SourceForge file takes a moment to reach the mirrors)
#   3. that release is posted to Telegram, when tools/release.conf says TG_POST_FROM=github
#   Anything wrong: a message to the maintainers' chat (TELEGRAM_ALERT_CHAT_ID) and a failed run,
#   which GitHub emails to whoever pushed.
#
#   python3 tools/ci.py [BEFORE_SHA]     what the workflow runs on a push
#   python3 tools/ci.py --post DEVICE    post that phone's latest release (again)
#   python3 tools/ci.py --test DEVICE    send it to TELEGRAM_TEST_CHAT_ID only
#
# The bot token and chats come from the repo's secrets (Settings > Secrets and variables > Actions):
#   TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, and optionally TELEGRAM_TEST_CHAT_ID, TELEGRAM_ALERT_CHAT_ID.
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import telegram as tg  # noqa: E402

STATE_DIR = os.environ.get("TG_STATE_DIR") or os.path.join(REPO, ".tgstate")
LINK_TRIES = int(os.environ.get("LINK_TRIES") or 6)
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


def new_releases(before):
    """[(device, variant, entry)] for every phone whose newest build changed in this push."""
    if not before or set(before) == {"0"} or git("cat-file", "-e", before + "^{commit}") is None:
        say("· no earlier commit to compare with (first push?): nothing is posted")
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
            if now and (not was or (now.get("filename"), now.get("download")) != (was.get("filename"), was.get("download"))):
                out.append((f[:-5], variant, now))
    return out


def downloads(url):
    """(ok, why): does the link really start a download? Follows redirects; asks for one byte."""
    req = urllib.request.Request(url, headers={"Range": "bytes=0-0", "User-Agent": "Alch3myOS-release-check"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            status = getattr(r, "status", None) or 200
            ctype = r.headers.get("Content-Type", "")
            if "text/html" in ctype and status in (200, 206) and not r.headers.get("Content-Range"):
                return False, "it opens a web page, not the file (phones' Updater can't download it)"
            return True, "HTTP %d" % status
    except urllib.error.HTTPError as e:
        return False, "HTTP %d" % e.code
    except (urllib.error.URLError, OSError, ValueError) as e:
        return False, str(getattr(e, "reason", e))


def check_links(device, entry):
    """Problems with this release's links (retried while a new upload reaches the mirrors)."""
    links = [("download", entry.get("download"))] + ([("IMGs", entry["recovery"])] if entry.get("recovery") else [])
    probs = []
    for name, url in links:
        if not url:
            probs.append("%s: no %s link" % (device, name))
            continue
        for attempt in range(1, LINK_TRIES + 1):
            ok, why = downloads(url)
            if ok:
                say("✔ %s %s link downloads (%s)" % (device, name, why))
                break
            if attempt < LINK_TRIES:
                say("· %s %s link: %s; trying again in %ds (%d/%d)" % (device, name, why, LINK_WAIT, attempt, LINK_TRIES))
                time.sleep(LINK_WAIT)
        else:
            probs.append("%s: the %s link doesn't download (%s): %s" % (device, name, why, url))
    return probs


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


def main(argv):
    conf = tg.settings()
    os.makedirs(STATE_DIR, exist_ok=True)       # the workflow caches it: pins and edits need the last post
    if argv[:1] in (["--post"], ["--test"]):
        if len(argv) < 2:
            sys.exit("usage: ci.py --post|--test DEVICE")
        device = argv[1].strip().lower()
        state = tg.latest(conf, device, STATE_DIR)
        if argv[0] == "--test":
            target = conf.get("TG_TEST_CHAT_ID")
            if not target:
                sys.exit("no TELEGRAM_TEST_CHAT_ID secret")
            return 1 if tg.post(state, conf, [target], test=True) else 0
        return 0 if tg.release(state, conf, STATE_DIR) == 0 else 1

    problems = []
    sys.path.insert(0, HERE)
    import publish
    say("── Checking every Updater JSON")
    if publish.check_all() != 0:
        problems.append("a builds/*.json file wouldn't load in the Updater (see the run's log)")

    releases = new_releases(argv[0] if argv else os.environ.get("BEFORE_SHA", ""))
    say("── New releases in this push: %s" % (", ".join(d for d, _, _ in releases) or "none"))
    good = []
    for device, variant, entry in releases:
        p = check_links(device, entry)
        problems += p
        if not p:
            good.append((device, variant, entry))

    posting = (conf.get("TG_POST_FROM") or "local").lower() == "github"
    if good and not posting:
        say("· TG_POST_FROM isn't github in tools/release.conf: the maintainer posts it, not GitHub")
    if good and posting and not conf.get("TG_TOKEN"):
        problems.append("TG_POST_FROM=github, but the repo has no TELEGRAM_BOT_TOKEN secret: nothing was posted")
        good = []
    for device, variant, entry in good if posting else []:
        say("── Posting %s to Telegram" % device)
        state = tg.state_from_ota(device, conf)
        if not state:
            problems.append("%s: couldn't read its release back from builds/%s" % (device, variant))
            continue
        rc = tg.release(state, conf, STATE_DIR)
        if rc == 1:
            problems.append("%s: the Telegram post didn't go out (see the run's log)" % device)
        elif rc == 2:
            problems.append("%s: the Telegram post failed in some chats (see the run's log)" % device)

    if problems:
        alert(conf, problems)
        return 1
    say("✔ All good")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
