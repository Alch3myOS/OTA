#!/usr/bin/env python3
# The Telegram release post, the same for every maintainer.
#
#   Its look lives in this repo, so every phone's post matches:
#     telegram/post.html              the post (Telegram HTML, placeholders below)
#     telegram/post-<device>.html     one phone's own, if it needs one
#     telegram/banner.png             the picture on top (.jpg works too)
#     telegram/banner-<version>.png   the picture for one version, when its number is on it
#     telegram/banner-<device>.png    one phone's own picture
#     tools/release.conf              the buttons and the rest (TG_BUTTONS, TG_CHANGES_MAX, ...)
#   Who posts where is yours alone, in ~/.config/alch3my/release.conf (never committed):
#     TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, TELEGRAM_TEST_CHAT_ID   (`upload --setup` asks)
#     TELEGRAM_TESTERS_CHAT_ID   the group that tries a build before it's public (`upload --testers` asks)
#
#   GitHub posts a release when it lands, or `upload` does with TG_POST_FROM=local. Any time:
#     upload check [device]    the post for the phone's latest release; sends nothing
#     upload test  [device]    send it to your test chat only
#   (the same as python3 vendor/OTA/tools/telegram.py check|test <device>)
#   From another build script:
#     telegram.py release STATE.json [--bash-conf config.conf] [--local-dir DIR] [--state-dir DIR]
#
# Placeholders: {project} {model} {device} {version} {android} {status} {maintainer} {date} {size}
#   {filename} {md5} {whatsnew} {source_changes} {device_changes} {changes} {boot} {device_note} {joke} {tags}
# A line whose placeholders all come out empty is left out.
#
# Buttons (TG_BUTTONS, rows split by |): download boot changelog flash support (also source, file, donate),
#   or your own: TG_LINK_<name>=https://... and TG_LABEL_<name>=💬 Label. No link, no button.
#
# The post is checked before it goes out: Telegram counts 1,024 characters under a picture (tags
# don't count) and rejects broken tags. Too long: picture first, then the text. Rejected: sent again
# as plain text. A release post is never silently lost.
import datetime
import html
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import changelog  # noqa: E402

LOCAL_CONF = os.path.expanduser("~/.config/alch3my/release.conf")
STATE_DIR = os.path.expanduser("~/.config/alch3my/telegram")
CAPTION_MAX, TEXT_MAX = 1024, 4096
DEFAULT_BUTTONS = "download boot | changelog flash | support"
LABELS = {"download": "⬇️ Download", "file": "📦 ROM zip", "boot": "🧩 Boot Images", "source": "📜 Source changelog",
          "changelog": "📝 Changelog", "flash": "📖 How to Flash",
          "support": "💬 Support Group", "donate": "💸 Donate"}
ALIASES = {"TG_TOKEN": "TELEGRAM_BOT_TOKEN", "TG_CHAT_ID": "TELEGRAM_CHAT_ID",
           "TG_TEST_CHAT_ID": "TELEGRAM_TEST_CHAT_ID", "TG_THREAD_ID": "TELEGRAM_THREAD_ID",
           "TG_TESTERS_CHAT_ID": "TELEGRAM_TESTERS_CHAT_ID"}
JOKES = [
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "Status: 0 errors, 0 warnings... and 2000 bugs.",
    "Real programmers count from 0.",
    "There are 10 types of people: those who understand binary, and those who don't.",
    "To understand what recursion is, you must first understand what recursion is.",
    "Programmer: An organism that turns caffeine into code.",
    "Hardware: The part of a computer that you can kick.",
]
DEFAULT_TEMPLATE = """⚗️ <b>{project} {version} for the {model}</b>

📱 <code>{device}</code> · Android {android} · {status}
📅 {date} · {size}
👤 Maintained by {maintainer}

{device_note}

{whatsnew}

{joke}

{tags}
"""


def say(msg):
    print(msg, flush=True)


def _format_date(ts=None):
    dt = datetime.datetime.fromtimestamp(ts if ts is not None else time.time())
    return "%s %d, %d" % (dt.strftime("%B"), dt.day, dt.year)


HOW = {
    "token": """   How to set it up (once):
     1. In Telegram, talk to @BotFather: /newbot, and copy the token it gives you
        (or ask the project lead for the project bot's token).
     2. Add the bot as an admin of the release channel, with "Post messages".
     3. . build/envsetup.sh && upload --setup   (it asks for the token and the chats, and checks them)""",
    "test": """   How to set it up (once):
     1. Make a private Telegram group with just you and the bot.
     2. upload --setup: at "Your test chat", type f, post a message in the group, press Enter, pick it.""",
    "banner": """   🖼  No banner, so posts go out as text. To add one: put a wide picture (about 1280 x 640,
      under 10 MB) at vendor/OTA/telegram/banner.png, or banner-1.2.png when it's only for 1.2,
      commit and push it.""",
}


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def simple_conf(path):
    """KEY=value lines (release.conf's format)."""
    conf = {}
    if os.path.isfile(path):
        for line in read(path).splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                conf[k.strip()] = v.strip().strip('"').strip("'")
    return conf


def bash_conf(path):
    """A settings file a bash build script sources, read the same way."""
    conf = {}
    try:
        out = subprocess.run(["bash", "-c", 'set -a; source "$1" >/dev/null 2>&1; env -0', "_", path],
                             capture_output=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError) as e:
        say("⚠️  couldn't read %s: %s" % (path, e))
        return conf
    for item in out.split(b"\0"):
        k, sep, v = item.decode("utf-8", "replace").partition("=")
        if sep:
            conf[k] = v
    return conf


def settings(bash_confs=(), extra=None):
    """This repo's release.conf, then yours, then any build script's: the later one wins."""
    conf = simple_conf(os.path.join(HERE, "release.conf"))
    conf.update(simple_conf(LOCAL_CONF))
    for p in bash_confs:
        conf.update(bash_conf(p))
    conf.update(extra or {})
    for long_, short in (("TELEGRAM_BOT_TOKEN", "TG_TOKEN"), ("TELEGRAM_CHAT_ID", "TG_CHAT_ID"),
                         ("TELEGRAM_TEST_CHAT_ID", "TG_TEST_CHAT_ID"), ("TELEGRAM_ALERT_CHAT_ID", "TG_ALERT_CHAT_ID")):
        if os.environ.get(long_):
            conf[long_] = os.environ[long_]
            conf.pop(short, None)
    for short, long_ in ALIASES.items():
        if not conf.get(short) and conf.get(long_):
            conf[short] = conf[long_]
    return conf


def per_device(conf, key, device):
    return conf.get("%s_%s" % (key, device)) or conf.get(key, "")


def web_link(v):
    """A link the way phones and Telegram can open it: with the https:// that's often left out."""
    v = (v or "").strip()
    if v.startswith("@"):
        return "https://t.me/" + v[1:]
    return "https://" + v if re.match(r"[\w-]+(\.[\w-]+)+(/|$)", v) else v


def yes(v):
    return (v or "").strip().lower() in ("yes", "true", "1", "enabled", "on")


def chats(s):
    return [c.strip() for c in (s or "").split(",") if c.strip()]


ALLOWED = {"b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "code", "pre", "a",
           "tg-spoiler", "span", "blockquote", "tg-emoji"}
ENTITY = re.compile(r"&(lt|gt|amp|quot|#\d+|#x[0-9a-fA-F]+);")


def html_problems(text):
    """What Telegram's HTML mode would reject: unknown or unclosed tags, a stray < > &."""
    probs, stack, pos = [], [], 0

    def loose(chunk):
        if "<" in chunk or ">" in chunk:
            probs.append("a bare < or > (write &lt; or &gt;)")
        if "&" in ENTITY.sub("", chunk):
            probs.append("a bare & (write &amp;)")

    for m in re.finditer(r"<[^<>]*>", text):
        loose(text[pos:m.start()])
        pos = m.end()
        t = re.match(r"<(/?)([a-zA-Z][\w-]*)(\s[^>]*)?>$", m.group(0))
        if not t:
            probs.append("a broken tag: %s" % m.group(0))
            continue
        closing, name = t.group(1), t.group(2).lower()
        if name not in ALLOWED:
            probs.append("<%s> isn't a tag Telegram knows (use b, i, u, s, code, pre, a, blockquote)" % name)
            continue
        if not closing:
            if name == "a" and "href=" not in (t.group(3) or ""):
                probs.append("<a> without href")
            stack.append(name)
        elif not stack:
            probs.append("</%s> closes nothing" % name)
        elif stack[-1] != name:
            probs.append("</%s> closes <%s>: tags must close in order" % (name, stack[-1]))
            if name in stack:
                del stack[len(stack) - 1 - stack[::-1].index(name):]
        else:
            stack.pop()
    loose(text[pos:])
    probs += ["<%s> is never closed" % n for n in stack]
    return list(dict.fromkeys(probs))


def plain(text):
    return html.unescape(re.sub(r"<[^<>]*>", "", text))


def tg_len(text):
    """Length the way Telegram counts it: what you see (no tags), in UTF-16 units."""
    return len(plain(text).encode("utf-16-le")) // 2


def first_of(paths):
    return next((p for p in paths if p and os.path.isfile(p)), None)


def template_for(device, local_dir=None):
    tg = os.path.join(REPO, "telegram")
    p = first_of([os.path.join(tg, "post-%s.html" % device), os.path.join(tg, "post.html")] +
                 ([os.path.join(local_dir, "telegram_post_%s.html" % device),
                   os.path.join(local_dir, "telegram_post.html")] if local_dir else []))
    if p:
        return os.path.relpath(p, REPO) if p.startswith(REPO) else p, read(p)
    return "built-in card", DEFAULT_TEMPLATE


def device_note_for(conf, device):
    """Optional one-line per-device callout from telegram/note-<device>.html or TG_NOTE_<device>."""
    tg_note = os.path.join(REPO, "telegram", "note-%s.html" % device)
    if os.path.isfile(tg_note):
        txt = read(tg_note).strip()
        if txt:
            return txt
    raw = (conf.get("TG_NOTE_" + device) or "").strip()
    return ("⚠️ <i>%s</i>" % html.escape(raw, quote=False)) if raw else ""


def banner_for(conf, device, local_dir=None, version=""):
    if (per_device(conf, "TG_BANNER", device) or "").upper() == "DISABLED":
        return None
    tg = os.path.join(REPO, "telegram")
    names = [os.path.join(tg, "banner%s.%s" % (which, e)) for which in ("-" + device, "-" + (version or "?"), "")
             for e in ("png", "jpg", "jpeg")]
    if local_dir:
        names += [os.path.join(local_dir, "current_banner_%s.png" % device),
                  os.path.join(local_dir, "current_banner.png")]
    return first_of(names)


def tidy(s, prefixes=False):
    """A changelog line as a sentence: no bullet, no 'grizzly: init:' style prefixes (unless they stay)."""
    s = re.sub(r"^\s*(?:[-•*]|--)\s*", "", s).strip()
    for _ in range(0 if prefixes else 3):
        s2 = re.sub(r"^[\w.+/-]{1,24}: ", "", s)
        if s2 == s:
            break
        s = s2
    return s[:1].upper() + s[1:]


def quote(text):
    return "<blockquote>%s</blockquote>" % text if text else ""


def whats_new(state, cap, esc):
    """{source_changes}, {device_changes}, {changes}, {whatsnew}."""
    ch = state.get("changes")
    if isinstance(ch, dict):
        parts = {k: [tidy(l, k == "source") for l in ch.get(k) or [] if l.strip() and not l.strip().endswith(":")]
                 for k in ("source", "device")}
        parts["device"] = [l for l in parts["device"] if l not in parts["source"]]
        total = sum(len(v) for v in parts.values())
    else:
        lines, total = [], 0
        for l in (state.get("changelog") or "").splitlines():
            m = re.match(r"\s+- (.+)", l)
            if m:
                total += 1
                s = tidy(m.group(1))
                if s and s not in lines:
                    lines.append(s)
                continue
            for pat in (r"\s+… and (\d+) more", r"\+ (\d+) more change"):
                m = re.match(pat, l)
                if m:
                    total += int(m.group(1))
        parts = {"source": [], "device": lines}
    shown = {k: v[:cap] if cap > 0 else [] for k, v in parts.items()}
    fmt = lambda ls: "\n".join("• " + esc(s) for s in ls)
    out = {"source_changes": fmt(shown["source"]), "device_changes": fmt(shown["device"])}
    out["changes"] = "\n".join(x for x in (out["source_changes"], out["device_changes"]) if x)
    more = total - len(shown["source"]) - len(shown["device"])
    if shown["source"] and shown["device"]:
        body = "%s\n\n<b>%s</b>\n%s" % (quote(out["source_changes"]), esc(state.get("values", {}).get("model") or "Device"),
                                       quote(out["device_changes"]))
    else:
        body = quote(out["changes"])
    if body and more > 0:
        body += "\n<i>…and %d more in the changelog</i>" % more
    out["whatsnew"] = ("<b>What's new</b>\n" + body) if body else ""
    return out


def links(state, conf):
    V, L = state.get("values", {}), state.get("links", {})
    d = V.get("device", "")
    site = (conf.get("WEBSITE") or "https://alch3myos.github.io").rstrip("/")
    page = "%s/downloads.html#%s" % (site, d)
    direct = (conf.get("TG_DOWNLOAD") or "website").lower() == "direct"
    return {"download": (L.get("download") or page) if direct else page, "file": L.get("download"), "boot": L.get("boot"),
            "source": L.get("source") or "%s/changelog.html?view=source" % site,
            "changelog": L.get("device") or "%s/changelog.html?device=%s" % (site, d),
            "flash": L.get("flash") or "%s/install.html?device=%s" % (site, d),
            "support": web_link(conf.get("SUPPORT_GROUP") or L.get("support") or per_device(conf, "TELEGRAM", d)),
            "donate": web_link(per_device(conf, "PAYPAL", d))}


def render(state, conf, local_dir=None, fit_caption=False):
    """(text, keyboard, template name) for this release with today's template and settings."""
    esc = lambda s: html.escape(s or "", quote=False)
    V = state.get("values", {})
    device = V.get("device", "")
    v = {k: esc(str(V.get(k, "") or "")) for k in
         ("model", "device", "version", "android", "status", "date", "filename", "md5")}
    v["status"] = v["status"].capitalize()
    v["project"] = esc(V.get("project") or conf.get("PROJECT_NAME") or "Alch3myOS")
    v["tags"] = esc((conf.get("PROJECT_TAGS") or V.get("tags", "")).replace("{device}", device))
    name, link = V.get("maintainer_name", ""), V.get("maintainer_link") or per_device(conf, "MAINTAINER_LINK", device)
    v["maintainer"] = ('<a href="%s">%s</a>' % (html.escape(link), esc(name))) if link and name else esc(name)
    size = int(V.get("size_bytes") or 0)
    v["size"] = ("%.1f GB" % (size / 1e9)) if size >= 1e9 else ("%d MB" % (size / 1e6)) if size else ""
    v["joke"] = ("💡 <i>%s</i>" % esc(random.choice(JOKES))) if conf.get("POST_JOKES") == "ENABLED" else ""
    v["device_note"] = device_note_for(conf, device)
    try:
        cap = int(per_device(conf, "TG_CHANGES_MAX", device) or 5)
    except ValueError:
        cap = 5

    L = links(state, conf)
    if L.get("boot"):
        v["boot"] = "🧩 Release-signed IMGs included: flash them directly, or patch <code>init_boot.img</code> for root."
    elif conf.get("BOOT_IMAGES") == "DISABLED":
        v["boot"] = ""
    else:
        v["boot"] = ("🧩 IMGs: take them out of the ROM zip with payload-dumper-go "
                     "(<code>-p boot,init_boot,vendor_boot,dtbo,vendor_kernel_boot</code>).")

    tname, tpl = template_for(device, local_dir)

    def _build_text(cur_cap):
        v_copy = dict(v)
        v_copy.update(whats_new(state, cur_cap, esc))
        out = []
        for line in tpl.splitlines():
            known = [k for k in re.findall(r"\{(\w+)\}", line) if k in v_copy]
            if known and all(not v_copy[k] for k in known):
                continue
            out.append(re.sub(r"\{(\w+)\}", lambda m: v_copy.get(m.group(1), m.group(0)), line).rstrip())
        rendered = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
        return re.sub(r" · (?= · |$)", "", rendered, flags=re.M)

    text = _build_text(cap)
    if fit_caption and tg_len(text) > CAPTION_MAX and cap > 1:
        for try_cap in range(cap - 1, 0, -1):
            candidate = _build_text(try_cap)
            if tg_len(candidate) <= CAPTION_MAX:
                text = candidate
                break

    btn_spec = per_device(conf, "TG_BUTTONS", device) or DEFAULT_BUTTONS

    rows, used = [], set()
    for row in btn_spec.split("|"):
        btns = []
        for b in row.split():
            if b == "device":
                b = "changelog"
            if b in used:
                continue
            used.add(b)
            url = L.get(b) or conf.get("TG_LINK_" + b)
            if url and url.startswith(("https://", "http://", "tg://")):
                btns.append({"text": conf.get("TG_LABEL_" + b) or LABELS.get(b) or b.capitalize(), "url": url})
        if btns:
            rows.append(btns)
    return text, {"inline_keyboard": rows}, tname


def report(text, banner, tname):
    n, probs = tg_len(text), html_problems(text)
    say("📝 Template: %s%s" % (tname, "" if not banner else "   🖼  " + (os.path.relpath(banner, REPO)
                                                                      if banner.startswith(REPO) else banner)))
    if not banner:
        say(HOW["banner"])
    if banner:
        say("📏 %d / %d characters under the banner%s" % (n, CAPTION_MAX,
            "" if n <= CAPTION_MAX else ": too long, so the picture goes first, then the text"))
    else:
        say("📏 %d / %d characters" % (n, TEXT_MAX))
    if n > TEXT_MAX:
        say("❌ longer than Telegram allows in one message: it will be cut. Lower TG_CHANGES_MAX.")
    for p in probs:
        say("⚠️  %s" % p)
    return probs


class Tg:
    def __init__(self, token):
        self.base = "%s/bot%s/" % ((os.environ.get("TG_API_URL") or "https://api.telegram.org").rstrip("/"), token)

    def call(self, method, fields, photo=None):
        fields = {k: v for k, v in fields.items() if v is not None}
        reply = {"ok": False, "description": "no answer"}
        for attempt in range(3):
            if photo:
                b = uuid.uuid4().hex
                parts = []
                for k, v in fields.items():
                    v = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list, bool)) else str(v)
                    parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n' % (b, k)).encode()
                                 + v.encode("utf-8") + b"\r\n")
                ext = os.path.splitext(photo)[1].lower().lstrip(".")
                ctype_img = "image/jpeg" if ext in ("jpg", "jpeg") else "image/png"
                with open(photo, "rb") as f:
                    parts.append(('--%s\r\nContent-Disposition: form-data; name="photo"; filename="banner.%s"\r\n'
                                  'Content-Type: %s\r\n\r\n' % (b, ext or "png", ctype_img)).encode() + f.read() + b"\r\n")
                body = b"".join(parts) + ("--%s--\r\n" % b).encode()
                ctype = "multipart/form-data; boundary=" + b
            else:
                body = json.dumps(fields, ensure_ascii=False).encode()
                ctype = "application/json"
            req = urllib.request.Request(self.base + method, data=body, headers={"Content-Type": ctype})
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    reply = json.loads(r.read().decode())
            except urllib.error.HTTPError as e:
                try:
                    reply = json.loads(e.read().decode())
                except ValueError:
                    reply = {"ok": False, "description": "HTTP %d" % e.code}
            except (urllib.error.URLError, OSError, ValueError) as e:
                reply = {"ok": False, "description": str(e)}
            wait = (reply.get("parameters") or {}).get("retry_after")
            if wait and attempt < 2:
                say("   (rate limited, waiting %ss)" % wait)
                time.sleep(int(wait) + 1)
                continue
            return reply
        return reply


def parse_error(reply):
    return "parse entities" in (reply.get("description") or "").lower()


def send_one(tg, chat, text, kb, banner, silent, thread=None):
    """Posts to one chat. Returns (reply, kind) with kind 'photo' or 'text'."""
    common = {"chat_id": chat, "disable_notification": True if silent else None,
              "message_thread_id": int(thread) if thread and str(thread).lstrip("-").isdigit() else None}
    markup = kb if kb["inline_keyboard"] else None
    if banner and tg_len(text) <= CAPTION_MAX:
        r = tg.call("sendPhoto", dict(common, caption=text, parse_mode="HTML", reply_markup=markup), photo=banner)
        if r.get("ok"):
            return r, "photo"
        if parse_error(r):
            say("   Telegram rejected the formatting (%s); sending it as plain text" % r.get("description"))
            r = tg.call("sendPhoto", dict(common, caption=plain(text), reply_markup=markup), photo=banner)
            if r.get("ok"):
                return r, "photo"
        say("   with the picture: %s; trying without it" % r.get("description"))
    elif banner:
        tg.call("sendPhoto", dict(common, disable_notification=True), photo=banner)
    msg = dict(common, text=text[:TEXT_MAX], parse_mode="HTML", reply_markup=markup,
               link_preview_options={"is_disabled": True})
    r = tg.call("sendMessage", msg)
    if not r.get("ok") and parse_error(r):
        say("   Telegram rejected the formatting (%s); sending it as plain text" % r.get("description"))
        msg.pop("parse_mode")
        msg["text"] = plain(text)[:TEXT_MAX]
        r = tg.call("sendMessage", msg)
    return r, "text"


def edit_one(tg, chat, old, text, kb):
    markup = kb if kb["inline_keyboard"] else None
    if old.get("kind") == "photo":
        if tg_len(text) > CAPTION_MAX:
            return False
        r = tg.call("editMessageCaption", {"chat_id": chat, "message_id": old["message_id"], "caption": text,
                                           "parse_mode": "HTML", "reply_markup": markup})
    else:
        r = tg.call("editMessageText", {"chat_id": chat, "message_id": old["message_id"], "text": text[:TEXT_MAX],
                                        "parse_mode": "HTML", "reply_markup": markup,
                                        "link_preview_options": {"is_disabled": True}})
    return r.get("ok") or "not modified" in (r.get("description") or "")


def targets_for(conf, device):
    return list(dict.fromkeys(chats(conf.get("TG_CHAT_ID")) + chats(conf.get("TG_CHAT_ID_" + device))))


def post(state, conf, targets, test=False, local_dir=None):
    """Sends to every chat in targets. Returns how many failed."""
    device = state.get("values", {}).get("device", "")
    banner = banner_for(conf, device, local_dir, state.get("values", {}).get("version", ""))
    text, kb, tname = render(state, conf, local_dir, fit_caption=bool(banner))
    report(text, banner, tname)
    token = conf.get("TG_TOKEN")
    if not token:
        say("❌ No bot token yet.\n" + HOW["token"])
        return len(targets) or 1
    tg, failed = Tg(token), 0
    silent, pin = yes(conf.get("TG_SILENT")), yes(conf.get("TG_PIN")) and not test
    posted = state.setdefault("posted", {})
    for chat in targets:
        say("📡 %s%s ..." % ("test → " if test else "", chat))
        old = None if test else posted.get(chat)
        if old and (conf.get("TG_REPOST") or "").lower() == "edit" and old.get("filename") == state["values"].get("filename"):
            if edit_one(tg, chat, old, text, kb):
                say("   ✅ edited the earlier post for this zip")
                continue
            say("   couldn't edit the earlier post; posting a new one")
        r, kind = send_one(tg, chat, text, kb, banner, silent, None if test else conf.get("TG_THREAD_ID"))
        if not r.get("ok"):
            failed += 1
            say("   ❌ FAILED: %s%s" % (r.get("description"), hint(r.get("description") or "")))
            continue
        mid = r["result"]["message_id"]
        say("   ✅ sent")
        if pin:
            if old and old.get("message_id") and old.get("pinned"):
                tg.call("unpinChatMessage", {"chat_id": chat, "message_id": old["message_id"]})
            p = tg.call("pinChatMessage", {"chat_id": chat, "message_id": mid, "disable_notification": silent})
            say("   📌 pinned" if p.get("ok") else "   📌 couldn't pin (%s): in a channel the bot needs "
                "'Edit messages of others', in a group 'Pin messages'" % p.get("description"))
        if not test:
            posted[chat] = {"message_id": mid, "kind": kind, "filename": state["values"].get("filename"),
                            "pinned": bool(pin)}
    return failed


def hint(desc):
    d = desc.lower()
    if "unauthorized" in d:
        return "\n      the bot token is wrong or was revoked: copy it again from @BotFather"
    if "chat not found" in d:
        return "\n      wrong chat id (channels and groups start with -100), or the bot isn't in that chat"
    if "not enough rights" in d or "have no rights" in d or "administrator rights" in d:
        return "\n      make the bot an admin there, with \"Post messages\" on"
    return ""


def state_file(device, state_dir=None):
    return os.path.join(state_dir or STATE_DIR, "%s.json" % device)


def load_state(device, state_dir=None):
    try:
        with open(state_file(device, state_dir), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save_state(state, state_dir=None):
    os.makedirs(state_dir or STATE_DIR, exist_ok=True)
    p = state_file(state["values"]["device"], state_dir)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(p + ".tmp", p)


def release(state, conf, state_dir=None, local_dir=None):
    """Posts a new release to the release chats and remembers it. Returns 0 ok, 2 some failed, 1 none sent."""
    device = state["values"]["device"]
    old = load_state(device, state_dir) or {}
    state["posted"] = old.get("posted", {})
    targets = targets_for(conf, device)
    if not targets:
        say("❌ No release chat set yet.\n" + HOW["token"])
        return 1
    failed = post(state, conf, targets, local_dir=local_dir)
    save_state(state, state_dir)
    return 0 if failed == 0 else (1 if failed == len(targets) else 2)


def changelog_entries(path):
    """A changelog file as [(title, lines)], newest first."""
    return entries_in(read(path)) if os.path.isfile(path) else []


def entries_in(text):
    out = []
    for b in re.split(r"(?m)^(?=.+\n=+[ \t]*$)", text):
        if re.match(r".+\n=+[ \t]*(\n|$)", b):
            title, _, body = b.split("\n", 2) if b.count("\n") > 1 else (b.split("\n")[0], "", "")
            out.append((title.strip(), [l for l in body.split("\n") if l.strip()]))
    return out


def source_changes(title):
    """The source changes under this title in changelogs/source.txt ([] when there are none)."""
    p = os.path.join(REPO, "changelogs", "source.txt")
    es = changelog.source_blocks(read(p)) if os.path.isfile(p) else []
    return next((ls for t, ls in es if t == title), None) or \
        next((ls for t, ls in es if t and title and t != changelog.NO_TITLE and (t in title or title in t)), [])


NOTES = ("Source changelog", "Device changelog", "Pulled back", "Put back", "Reason")


def notes_in(message):
    """The "Name: value" lines upload leaves in a release's commit message."""
    return dict(re.findall(r"(?m)^(%s): (.+?)\s*$" % "|".join(NOTES), message or ""))


def git(*args):
    r = subprocess.run(["git", "-C", REPO] + list(args), capture_output=True, encoding="utf-8", errors="replace")
    return r.stdout if r.returncode == 0 else ""


def history(device, ref="HEAD"):
    """The commits that changed this phone's entry, newest first: (commit, its builds then, message)."""
    for item in git("log", "-n", "40", "--format=%H%x1f%B%x1e", ref, "--", "builds/*/%s.json" % device).split("\x1e"):
        commit, sep, message = item.strip().partition("\x1f")
        if not sep:
            continue
        builds = []
        for variant in ("gapps", "vanilla"):
            try:
                e = json.loads(git("show", "%s:builds/%s/%s.json" % (commit, variant, device)))["response"][0]
                builds.append(e.get("filename"))
            except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                builds.append(None)
        yield commit, tuple(builds), message


def release_notes(device, ref="HEAD"):
    """notes_in() of the commit that released this phone's build. Later ones that only corrected its
    entry have no notes and are passed over."""
    now = None
    for _, builds, message in history(device, ref):
        now = now or builds
        found = notes_in(message)
        if builds != now or found:
            return found if builds == now else {}
    return {}


def release_entry(device, notes=None):
    """The entry in changelogs/<device>.txt that belongs to the phone's newest build: (title, lines), or
    None when that build has no changes of its own."""
    def own(es):
        return [(t, changelog.own_lines(ls)) for t, ls in es]

    es = own(changelog_entries(os.path.join(REPO, "changelogs", device + ".txt")))
    said = (release_notes(device) if notes is None else notes).get("Device changelog")
    if said:
        found = next((e for e in es if e[0] == said), None)
    else:
        found, now = es[0] if es else None, None
        for commit, builds, _ in history(device) if found else ():
            now = now or builds
            if builds != now:
                if own(entries_in(git("show", "%s:changelogs/%s.txt" % (commit, device))))[:1] == [found]:
                    found = None
                break
    return found if found and found[1] else None


def newest_source(device, version):
    """The source changes a release went out with, when its commit doesn't say: the ones for its version
    that were on top of changelogs/source.txt then."""
    now, landed = None, ""
    for commit, builds, _ in history(device):
        now = now or builds
        if builds != now:
            break
        landed = commit
    p = os.path.join(REPO, "changelogs", "source.txt")
    text = git("show", landed + ":changelogs/source.txt") if landed else ""
    for i, (title, lines) in enumerate(changelog.source_blocks(text or (read(p) if os.path.isfile(p) else ""))):
        ver = changelog.head_info(title)[1]
        if ver == version or ver is None and i == 0:
            return lines
    return []


def state_from_ota(device, conf):
    """A phone's latest release, as this repo has it (builds/*/<device>.json + its changelog)."""
    for variant in ("gapps", "vanilla"):
        p = os.path.join(REPO, "builds", variant, device + ".json")
        try:
            e = (json.loads(read(p)).get("response") or [None])[0]
        except (OSError, ValueError):
            e = None
        if e:
            break
    else:
        return None
    src, dev, notes = [], [], release_notes(device)
    title, lines = release_entry(device, notes) or ("", [])
    cur = dev
    for l in lines:
        if l.strip() in ("Source changes:", "Device changes:"):
            cur = src if l.strip().startswith("Source") else dev
        else:
            cur.append(l)
    from_ = notes.get("Source changelog")
    if not src and from_ != "none":
        src = source_changes(from_ or title) or source_changes(title) or newest_source(device, e.get("version", ""))
    when = _format_date(e.get("timestamp"))
    return {"values": {"model": device_model(device, conf), "device": device, "version": e.get("version", ""),
                       "android": conf.get("ANDROID_VERSION") or "17", "status": e.get("buildtype", ""),
                       "maintainer_name": e.get("maintainer", ""), "date": when,
                       "size_bytes": e.get("size", 0), "filename": e.get("filename", ""), "md5": e.get("md5", "")},
            "changes": {"source": src, "device": dev},
            "links": {"download": e.get("download"), "boot": e.get("recovery")}}


def device_model(device, conf=None):
    """The phone's name: MODEL_<device> in release.conf, else vendor/alch3my/vars/<device>'s first line."""
    if conf and conf.get("MODEL_" + device):
        return conf["MODEL_" + device]
    p = os.path.join(os.path.dirname(os.path.dirname(REPO)), "vendor", "alch3my", "vars", device)
    try:
        first = read(p).splitlines()[0]
        if first.startswith("#") and first.strip("# ").strip():
            return first.strip("# ").strip()
    except (OSError, IndexError):
        pass
    return device.capitalize()


def sample_state(conf, device):
    return {"values": {"model": device_model(device, conf), "device": device, "version": "1.1", "android": "17",
                       "status": "OFFICIAL", "maintainer_name": per_device(conf, "MAINTAINER", device),
                       "date": _format_date(), "size_bytes": 2400000000,
                       "filename": "Alch3myOS-1.1-%s-OFFICIAL-test.zip" % device},
            "changes": {"source": ["• Sample source change %d" % i for i in range(1, 5)],
                        "device": ["• Sample device change %d" % i for i in range(1, 4)]},
            "links": {"download": "https://alch3myos.github.io/downloads.html"}}


def latest(conf, device, state_dir=None):
    for how, s in (("your last post", load_state(device, state_dir)), ("the OTA repo", state_from_ota(device, conf))):
        if s:
            say("📦 %s: %s, from %s" % (device, s["values"].get("filename") or "?", how))
            return s
    say("📦 %s: no release yet, so sample values are used" % device)
    return sample_state(conf, device)


SELF = "self"
TEST_NOTE = "🧪 <b>Test build, not public yet.</b> Please don't share the link."
VOTES = ("👍 Works great", "👎 Found a problem")


def testers_message(state, conf):
    """The testers' message for a maintainer who sends it: (the whole text, a link that opens Telegram
    with a short one filled in)."""
    V, L = state["values"], state.get("links") or {}
    text, _, _ = render(state, dict(conf, PROJECT_TAGS=""), None)
    asks = "👍 if it works. Found a problem? Tell me what you did and send a log."
    boot = ["Boot images: " + L["boot"]] if L.get("boot") else []
    whole = "\n".join([plain(TEST_NOTE), "", plain(text).strip(), "", "Download: " + L["download"]] + boot + ["", asks])
    short = "\n".join(["🧪 %s %s test build for the %s. Not public yet, please don't share the link." % (
        V.get("project") or conf.get("PROJECT_NAME") or "Alch3myOS", V["version"], V["model"])] + boot + [asks])
    return whole, "https://t.me/share/url?" + urllib.parse.urlencode({"url": L["download"], "text": short},
                                                                    quote_via=urllib.parse.quote)


def send_testers(state, conf, chat):
    """The release's post for the tester group, with direct links, then a poll under it.
    Returns {"chat", "post", "poll"}, or None when it couldn't be sent."""
    V = state["values"]
    conf = dict(conf, TG_DOWNLOAD="direct", TG_BUTTONS="download boot")
    conf.pop("TG_BUTTONS_" + V["device"], None)
    banner = banner_for(conf, V["device"], None, V.get("version", ""))
    text, kb, _ = render(state, conf, None, fit_caption=bool(banner))
    tg = Tg(conf["TG_TOKEN"])
    r, _ = send_one(tg, chat, TEST_NOTE + "\n\n" + text, kb, banner, False)
    moved = (r.get("parameters") or {}).get("migrate_to_chat_id")
    if moved:
        chat = str(moved)
        r, _ = send_one(tg, chat, TEST_NOTE + "\n\n" + text, kb, banner, False)
    if not r.get("ok"):
        say("   ❌ %s: %s%s" % (chat, r.get("description"), hint(r.get("description") or "")))
        return None
    out = {"chat": chat, "post": r["result"]["message_id"], "poll": None}
    out["poll"] = send_poll(conf, chat, V, out["post"])
    return out


def send_poll(conf, chat, V, under=None):
    r = Tg(conf["TG_TOKEN"]).call("sendPoll", {
        "chat_id": chat, "question": "Is %s for the %s good to go?" % (V.get("version"), V.get("model")),
        "options": [{"text": v} for v in VOTES], "is_anonymous": False,
        "reply_parameters": {"message_id": under, "allow_sending_without_reply": True} if under else None})
    if r.get("ok"):
        return r["result"]["message_id"]
    say("   ⚠️  the poll didn't go out: %s" % r.get("description"))
    return None


def close_poll(conf, chat, poll):
    """Closes the testers' poll. Returns ({"good": n, "bad": n} or None, why)."""
    r = Tg(conf["TG_TOKEN"]).call("stopPoll", {"chat_id": chat, "message_id": poll})
    if not r.get("ok"):
        return None, r.get("description") or "no answer"
    n = [o.get("voter_count", 0) for o in r["result"].get("options", [])]
    return ({"good": n[0], "bad": n[1]} if len(n) == 2 else None), ""


def pulled_text(state, conf):
    """What a pulled back release's post says instead."""
    esc = lambda s: html.escape(s or "", quote=False)
    V, P = state["values"], state["pulled"]
    now = P.get("now")
    lines = ["⚠️ <b>Pulled back.</b> " + ("Please stay on %s for now." % esc(now) if now else
                                         "Please wait for the next build.")]
    if P.get("reason"):
        lines.append(esc(P["reason"]))
    lines += ["", "<s>%s %s for the %s</s>" % (esc(V.get("project") or conf.get("PROJECT_NAME") or "Alch3myOS"),
                                              esc(V.get("version")), esc(V.get("model")))]
    support = links(state, conf).get("support")
    kb = [[{"text": conf.get("TG_LABEL_support") or LABELS["support"], "url": support}]] \
        if (support or "").startswith("http") else []
    return "\n".join(lines), {"inline_keyboard": kb}


def change_posts(state, conf, text, kb):
    """Edits every post of this release. Returns the chats where that didn't work."""
    tg, bad = Tg(conf["TG_TOKEN"]), []
    for chat, old in state.get("posted", {}).items():
        if old.get("filename") == state["values"].get("filename") and not edit_one(tg, chat, old, text, kb):
            bad.append(chat)
    return bad


def pull_back(device, filename, now, reason, conf, state_dir=None):
    """Marks a release's posts as pulled back. Returns (ok, why)."""
    state = load_state(device, state_dir)
    if not state or state["values"].get("filename") != filename or not state.get("posted"):
        return False, "its post isn't known here"
    if not conf.get("TG_TOKEN"):
        return False, "no bot token"
    state["pulled"] = {"now": now, "reason": reason}
    bad = change_posts(state, conf, *pulled_text(state, conf))
    save_state(state, state_dir)
    return (False, "couldn't edit it in %s" % ", ".join(bad)) if bad else (True, "")


def put_back(device, filename, conf, state_dir=None):
    """Undoes pull_back(). Returns (ok, why); (None, "") when the post wasn't marked."""
    state = load_state(device, state_dir)
    if not state or state["values"].get("filename") != filename or not state.get("pulled"):
        return None, ""
    state.pop("pulled")
    text, kb, _ = render(state, conf, None, fit_caption=True)
    bad = change_posts(state, conf, text, kb)
    save_state(state, state_dir)
    return (False, "couldn't edit it in %s" % ", ".join(bad)) if bad else (True, "")


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(description="The Alch3myOS Telegram release post")
    ap.add_argument("mode", choices=["check", "test", "release"])
    ap.add_argument("what", nargs="?", help="device (check/test) or the release's STATE.json (release)")
    ap.add_argument("--bash-conf", action="append", default=[], help="a build script's settings (bash), read last")
    ap.add_argument("--local-dir", help="a folder with your own telegram_post.html / current_banner.png, "
                    "used only when this repo has none")
    ap.add_argument("--state-dir", help="where each phone's last post is remembered (default %s)" % STATE_DIR)
    a = ap.parse_args(argv)
    conf = settings(a.bash_conf)
    if a.mode == "release":
        if not a.what:
            ap.error("release needs the STATE.json")
        with open(a.what, encoding="utf-8") as f:
            return release(json.load(f), conf, a.state_dir, a.local_dir)
    device = (a.what or conf.get("SAVED_DEVICE") or "").lower()
    if not device:
        ap.error("which device?  telegram.py %s grizzly" % a.mode)
    state = latest(conf, device, a.state_dir)
    if a.mode == "check":
        banner = banner_for(conf, device, a.local_dir, state["values"].get("version", ""))
        text, kb, tname = render(state, conf, a.local_dir, fit_caption=bool(banner))
        say("─" * 48)
        say(text)
        say("─" * 48)
        say("Buttons: " + " | ".join(" ".join(b["text"] for b in row) for row in kb["inline_keyboard"]))
        report(text, banner, tname)
        big = dict(state, changes={"source": ["Source change %02d %s" % (i, "x" * 50) for i in range(30)],
                                   "device": ["Device change %02d %s" % (i, "x" * 50) for i in range(30)]})
        say("📏 on a big release (long What's new): about %d characters" % tg_len(render(big, conf, a.local_dir)[0]))
        return 0
    target = (conf.get("TG_TEST_CHAT_ID") or "").strip()
    if not target:
        say("❌ No test chat yet.\n" + HOW["test"])
        return 1
    return 1 if post(state, conf, [target], test=True, local_dir=a.local_dir) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
