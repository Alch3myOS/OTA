# The changelog files, for upload (publish.py), the Telegram post (telegram.py) and GitHub (ci.py).
#
#   changelogs/source.txt     what changed for every phone. Only the project leads write it, by hand;
#                             upload reads it and never changes it.
#   changelogs/<device>.txt   what changed for that phone. upload adds each release's entry.
#
# An entry is a title underlined with = signs, then one change per line. The title is a date, with
# the version after it if you like: "December 27, 2026" or "December 27, 2026 - Alch3myOS 1.1".
import datetime
import os
import re

SOURCE, DEVICE = "Source changes:", "Device changes:"
HEAD_RE = re.compile(r"(?m)^(?=.+\n=+[ \t]*$)")
NO_TITLE = "(no title)"
# What older releases wrote when a phone had no changes of its own. It never counts as a change.
NOTHING_OWN = "• Nothing just for this phone this time. The source changelog has what's new for every phone."


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def bullets(text):
    """A notes text as tidy lines: bullets get a •, headings and blank lines stay."""
    out = []
    for l in text.strip().splitlines():
        l = l.rstrip()
        out.append(l if not l or l.startswith(("•", "-", " ", "=")) or l.endswith(":") else "• " + l)
    return out


def clean_lines(lines):
    """Changelog lines without merges, fixups, squashes, translation imports or repeats.
    Bullets stay as they are, plain lines become "• " bullets, "Heading:" lines stay."""
    seen, cleaned = set(), []
    noise = re.compile(r"^[-•*]?\s*(?:Merge\b|fixup!|squash!|Automatic translation import)", re.I)
    for raw in lines:
        s = raw.strip()
        if not s or noise.match(s):
            continue
        norm = re.sub(r"^[-•*]\s*", "", s).strip().lower()
        if norm in seen:
            continue
        seen.add(norm)
        cleaned.append(raw if s.startswith(("-", "•")) or s.endswith(":") else "• " + s)
    return cleaned


def own_lines(lines):
    """Changes without the lines that say there are none. Only headings left means nothing at all."""
    def says(l):
        return re.sub(r"^[-•*\s]+", "", l).strip().lower().rstrip(".")

    out = [l for l in lines if l.strip() != NOTHING_OWN and says(l) not in ("", "none", "nothing", "n/a", "no changes")]
    return out if any(not l.strip().endswith(":") or l.strip()[0] in "-•*" for l in out) else []


def device_part(text):
    """The device changes of a notes text. A "Source changes:" part in it doesn't count."""
    out, skip = [], False
    for l in bullets(text or ""):
        name = l.strip().rstrip(":").lower()
        if name == "source changes":
            skip = True
        elif name == "device changes":
            skip = False
        elif l.strip() and not skip:
            out.append(l)
    return own_lines(clean_lines(out))


def entries(text):
    """A changelog file as [(title, body lines)], newest first."""
    out = []
    for blk in HEAD_RE.split(text):
        ls = blk.strip("\n").splitlines()
        if len(ls) >= 2 and re.fullmatch(r"=+\s*", ls[1]):
            out.append((ls[0].strip(), ls[2:]))
    return out


def head_for(version, day=None):
    day = day or datetime.date.today()
    return "%s %d, %d - Alch3myOS %s" % (day.strftime("%B"), day.day, day.year, version)


def without(path, head):
    """A changelog file's text without the entry of this title."""
    old = read(path) if os.path.isfile(path) else ""
    return "".join(b for b in HEAD_RE.split(old) if b.split("\n", 1)[0].strip() != head).lstrip("\n")


def drop_entry(path_in, path_out, head):
    text = without(path_in, head)
    with open(path_out, "w", encoding="utf-8") as f:
        f.write(text)
    return path_out


def put_entry(path_in, path_out, head, body_lines):
    """Writes the entry on top, replacing an entry with the same title (a re-release that day)."""
    old = without(path_in, head)
    os.makedirs(os.path.dirname(path_out), exist_ok=True)
    with open(path_out, "w", encoding="utf-8") as f:
        f.write("%s\n%s\n%s\n" % (head, "=" * len(head), "\n".join(body_lines).rstrip()) + ("\n" + old if old else ""))
    return path_out


MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
MONTH_RE = r"(%s)[a-z]*\.?" % "|".join(MONTHS)
DAY_RE = r"(\d{1,2})(?:st|nd|rd|th)?"
DATE_RES = ((re.compile(r"(?i)\b%s\s+%s,?\s+(\d{4})\b" % (MONTH_RE, DAY_RE)), "mdy"),
            (re.compile(r"(?i)\b%s\s+%s,?\s+(\d{4})\b" % (DAY_RE, MONTH_RE)), "dmy"),
            (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"), "ymd"),
            (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"), "mdy"))


def head_info(head):
    """A title -> (its date or None, its version or None). How the date is written doesn't matter:
    "December 27, 2026 - Alch3myOS 1.1", "Dec 27 2026", "2026-12-27"."""
    day = None
    for rx, order in DATE_RES:
        m = rx.search(head)
        if not m:
            continue
        part = dict(zip(order, m.groups()))
        month = part["m"].lower()[:3]
        try:
            day = datetime.date(int(part["y"]), MONTHS.index(month) + 1 if month in MONTHS else int(month),
                                int(part["d"]))
        except ValueError:
            continue
        head = head[:m.start()] + " " + head[m.end():]
        break
    m = re.search(r"(?i)(?<![\d.])v?(\d+\.\d+(?:\.\d+)?)(?![\d.])", head)
    return day, m.group(1) if m else None


def source_blocks(text):
    """source.txt as [(title, lines)], newest first. Notes above the first underlined title count
    too: their first line is the title when it reads like one, else it's NO_TITLE."""
    out = []
    for blk in HEAD_RE.split(text.replace("\ufeff", "")):
        ls = blk.strip("\n").splitlines()
        body = [l for l in ls if l.strip()]
        if not body:
            continue
        if len(ls) >= 2 and re.fullmatch(r"=+\s*", ls[1]):
            title, body = ls[0].strip(), [l for l in ls[2:] if l.strip()]
        elif not body[0].lstrip().startswith(("•", "-", "*")) and \
                (head_info(body[0])[0] or re.match(r"(?i)\s*alch3my\s?os\s+v?\d", body[0])):
            title, body = body[0].strip(), body[1:]
        else:
            title = NO_TITLE
        body = [l for l in bullets("\n".join(body)) if l.strip() not in ("", SOURCE)]
        if body:
            out.append((title, body))
    return out
