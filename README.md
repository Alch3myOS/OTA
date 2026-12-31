# Alch3myOS OTA: the release guide

Everything a release needs lives in this repo: what each phone's Updater offers, the source and
device changelogs the website shows, each phone's flashing steps, and the Telegram release post.
Every maintainer releases the same way, from any build machine, uploading wherever they like.

**Contents:** [Quick start](#quick-start) · [Stuck? Type ?](#stuck-type-) ·
[First-time setup](#first-time-setup) · [Where your files go](#where-your-files-go) ·
[Telegram](#telegram) · [Releasing a build](#releasing-a-build) · [After a release](#after-a-release) ·
[Changelogs](#changelogs) ·
[Flashing instructions](#flashing-instructions) · [The Telegram post](#the-telegram-post) ·
[Settings](#settings) · [For scripts](#for-scripts) · [Troubleshooting](#troubleshooting) ·
[For the project lead](#for-the-project-lead)

---

## Quick start

```sh
. build/envsetup.sh
upload --setup        # once per build machine (also signs in the GitHub CLI if you need it)
upload --doctor       # before a release: checks everything, changes nothing
m bacon               # build
upload                # one screen with everything filled in: Enter releases it
```

| command | what it does |
|---|---|
| `upload` | shows one screen with everything filled in; Enter releases it |
| `upload --yes` | the same with no questions (checks first) |
| `upload --testers`, then `upload --public` | your testers get the build first, with or without a bot; then everyone gets that same build |
| `upload verify` | is it really out? the download, the Updater, the website, Telegram |
| `upload undo` | pulls a release back; run it again and it comes back |
| `upload status` | every phone: which version, how old, whose |
| `upload add` | a new phone |
| `upload check`, `upload test` | shows the Telegram post, or sends it to your test group |
| `upload help` | this list |

`upload --setup` asks a few questions and checks each answer. `upload` then does the rest:
it uploads the build, updates the phones' Updater and the website, and GitHub posts it to
Telegram when it lands. No push access to this repo? Nothing changes for you: `upload` opens a
pull request from your fork instead, and it goes live once a lead merges it (see
[Releasing without push access](#releasing-without-push-access)).

### Stuck? Type `?`

At any question in `upload` or `upload --setup`, type **`?`** and press Enter: you get a short
walkthrough of that step. When something isn't set up, or a check fails, the walkthrough
comes up by itself with what to do, and `upload` offers to fix it right there:

```
 SourceForge login failed for you@frs.sourceforge.net: Permission denied (publickey).
 ┌ how to
 │ SourceForge, set up once:
 │   1. Make an account at sourceforge.net, and ask the project lead to add it to the
 │      alch3myos project (Admin > User Permissions).
 │   2. An SSH key: setup makes one if you have none (~/.ssh/id_ed25519.pub).
 │   3. Paste that key at sourceforge.net > Account > SSH Settings (the whole line).
 │   ...
 └
 Fix it now (sets up where grizzly's files go)? [Y/n]
```

The same goes for git, pushing to GitHub, rclone, your server, Telegram and the banner.

## What's in this repo

| file | what it is | who reads it |
|---|---|---|
| `builds/gapps/<device>.json` | the build the Updater offers | phones, the website's Downloads page |
| `builds/vanilla/<device>.json` | the same, for builds without GMS | phones |
| `changelogs/source.txt` | each release's source changes, written by the project leads | the website's **Source changelog**, the Telegram post |
| `changelogs/<device>.txt` | that phone's own changes, each release | the phone's Updater, the website's **Device changelog** |
| `instructions/<device>.md` | how to flash that phone | the website's flashing page, README on SourceForge |
| `telegram/post.html`, `telegram/banner.png` | the Telegram release post | `upload` |
| `tools/release.conf` | the project's shared settings | `upload` |
| `tools/publish.py` | `upload` itself | you |
| `tools/releases.py` | testers, undo, verify, status, add | `upload` |
| `tools/changelog.py` | reads and writes the changelogs | `upload`, GitHub |
| `tools/hosts.py`, `tools/sfupload.py` | uploading to SourceForge, rclone, a server | `upload` |
| `tools/telegram.py` | makes, checks and sends the Telegram post | `upload`, you |
| `tools/payload.py` | takes the release-signed boot images out of the ROM zip | `upload` |

The Updater reads
`https://raw.githubusercontent.com/Alch3myOS/OTA/refs/heads/17/builds/gapps/<device>.json`,
so a phone sees a release a few minutes after it's pushed here.

---

## First-time setup

```sh
. build/envsetup.sh
upload --setup
```

Do it once on each build machine; run it again any time to change an answer. Your answers go
in `~/.config/alch3my/release.conf`: only you can read it, and it's never committed.
(`upload` offers to run setup the first time if you haven't.) It goes through four parts.

### 1. Git

A release is a commit to this repo, so git needs your name and email. Setup asks for them if
git doesn't know them, then checks you can push here.

- `✔ can push to GitHub`: you're set.
- `✗ can't push to GitHub yet`: ask the project lead for write access to
  [Alch3myOS/OTA](https://github.com/Alch3myOS/OTA), then log in to GitHub on this machine
  (`gh auth login`, or add an SSH key to your GitHub account). Until then `upload` still
  commits the release here, and you push it later or send it to the lead.

### 2. Your phones

The codenames you release, space between (`grizzly kodiak`). Setup suggests the phones you
build (from `out/`) and the ones listed for you in `tools/release.conf`.

### 3. Where your files go

One place for all your phones, or a different place for each. See
[Where your files go](#where-your-files-go) for what each choice needs. Setup checks each choice
works before it saves it.

### 4. Telegram

Whether to post your releases, and where. See [Telegram](#telegram).

When it's done, setup shows a summary, one line per phone:

```
 All set
   grizzly    SourceForge  sourceforge.net/projects/alch3myos/files/grizzly/{version}/
   kodiak     rclone       gdrive:Alch3myOS/kodiak/{version}/
   Telegram   @alch3myos
```

---

## Where your files go

Pick whatever you already use. `{device}` and `{version}` in a folder get filled in.

### SourceForge

The Alch3myOS project at sourceforge.net/projects/alch3myos.

- **You need:** a SourceForge account that the project lead has added to the project, and an SSH key on it.
- **Setup:** asks your SourceForge username and the folder (default `{device}/{version}`). If you
  have no SSH key it offers to make one, then shows the key: paste it at SourceForge >
  Account > SSH Settings.
- **Every phone has a folder of its own**, and its files always go inside it: a folder without
  `{device}`, like `{version}` or `beta`, means `{device}/{version}` or `{device}/beta`. Start it with
  `/` if you really want one in the project's home (`/beta`).
- **Uploads with** rsync (it resumes a dropped upload) or scp. Missing folders are made first,
  and each file is checked for its full size afterwards.

### Google Drive, OneDrive, Dropbox, MEGA, pCloud... (rclone)

Any cloud storage [rclone](https://rclone.org) supports that can share public links.

- **You need:** rclone (`sudo apt install rclone`, or `curl https://rclone.org/install.sh | sudo bash`).
- **Setup:** if you have no rclone remote yet, it opens `rclone config` for you. Choose `n`
  (new remote), name it (`gdrive`), pick the service (Google Drive is `drive`), press Enter
  through the rest and log in in the browser. Then pick the remote and the folder (default
  `Alch3myOS/{device}/{version}`).
- **Links:** each file gets a public link. Google Drive and Dropbox links are turned into direct
  downloads, so the phone's Updater can fetch them. A remote that can't share links is caught
  before anything is uploaded.

### Your own server

Any server you can SSH into without a password, which also serves the folder on the web.

- **You need:** an SSH key login (`ssh-copy-id you@yourserver`), and a web address for the folder.
- **Setup:** asks where to upload (`you@yourserver:/var/www/files/{device}/{version}`) and its web
  address (`https://files.example.com/{device}/{version}`). Pick another folder for a release, and its
  links follow.
- **Uploads with** rsync or scp, then checks each file's size on the server.

### By hand

Upload anywhere you like yourself. `upload` builds the files (including the IMGs zip),
shows where they are, and asks for each download link once you've uploaded them.

---

## Telegram

Every maintainer's release post looks the same: its text and picture are in this repo
(see [The Telegram post](#the-telegram-post)).

**GitHub posts every release** (`TG_POST_FROM=github`, the default) when it lands on branch 17,
pushed by a lead or merged from a pull request, with the project's bot. So you don't need a bot
token to release; say no to Telegram in setup. Set up your own bot only to try the post in a
test group (`upload test`), as below.

1. **The bot.** Use the project's bot (ask the lead for its token), or make your own: in
   Telegram, talk to **@BotFather**, send `/newbot`, and copy the token.
2. **The release channel.** Make the bot an admin of the channel with **Post messages**
   (and **Edit messages of others**, so it can pin the post and edit it on a re-upload).
   In a group: admin with **Pin messages**.
3. **A test group.** Make a private group with just you and the bot. Test posts go there, never
   to the channel.

Setup checks the token works, then asks for the release chat and your test chat. A public
channel is just `@channelname`. For a private one, type **f**: post any message in the
chat, press Enter, and setup lists the chats the bot has seen, with their IDs (they start with
`-100`). It ends with a test post to your test group.

**Your testers** (for `upload --testers`) don't need any of this: you can send them the build yourself. A
bot of your own can also post it in your tester group, see [Testers first](#testers-first).

> The bot token is a password. Only ever type it into setup, never into a chat, a web page or a repo.

---

## Releasing a build

```sh
m bacon
upload            # or: upload grizzly
```

One screen shows the whole release, filled in from your setup and the phone's last release:

```
 ⚗  Alch3myOS release

  1  Phone          Pixel 11 Pro (grizzly)  also built: kodiak
  2  Build          Alch3myOS-1.2-grizzly-OFFICIAL-20270103-1200.zip  4.3 GB, 12 min ago
  3  Files          ROM + boot images, each on its own
  4  Goes to        sourceforge.net/projects/alch3myos/files/grizzly/1.2/  boot-images-1.2/ for the .img files
  5  What's new     3 changes for the Pixel 11 Pro
  6  Install steps  The website's stay as they are
  7  Telegram       GitHub posts it to @Alch3myOS
  8  Updater links  Telegram group

     Source changes: 5 from changelogs/source.txt (January 3, 2027)
     It changes only: builds/gapps/grizzly.json, changelogs/grizzly.txt

  ✔ Newer than the build phones have now (1.1)
  ✔ SourceForge login works (you@frs.sourceforge.net)
  ✔ Can push to GitHub

  Enter releases it   1-8 change one   t testers first   u files only   o already uploaded
  d dry run   ? help   q quit
```

It starts with the phone this terminal builds (`lunch`) when that build isn't out yet, and with the
newest zip in `out/` otherwise.

**Enter** uploads the files with a progress bar, writes the JSON, commits, pushes, and then looks
whether it's [really out](#is-it-really-out). Phones see it in Settings > System > Updater within a few
minutes. The changelog and the install steps are only written when there's something new in them. "It
changes only" lists the files.

**A number** changes that line, and you come back to the screen:

1. **Phone:** another phone you built, or all of them in one go.
2. **Build:** an older zip in `out/`.
3. **Files:** the ROM with the boot images each on its own, in one `<device>-imgs.zip`, or both ways; or
   just the ROM. It starts with what the phone's last release had (`IMGS_UPLOAD_MODE` sets it for
   good). The boot images (`boot`, `init_boot`, `vendor_boot`, `dtbo`, `vendor_kernel_boot`,
   `recovery`: the ones the phone has) are taken out of the ROM zip itself, so they're the
   release-signed ones. Separate files go in a folder of their own inside the phone's (`IMGS_FOLDER`,
   `boot-images-1.2`), so its page is just the ROMs; on SourceForge the **IMGs** button opens that folder.
4. **Goes to:** shows what lands where, and the folders the phone has already. Pick one by its number,
   or type the name of a new one (`beta`, `beta/{version}`): it's made in the phone's own folder, or in
   the project's home with a `/` in front. `s` keeps it that way for every release. Also: another folder
   for the `.img` files (`i`), another place (`h`), or check the login and make the folders now (`c`).
5. **What's new:** only this phone's own changes. None? Then its changelog stays as it is. See
   [Changelogs](#changelogs).
6. **Install steps:** the website's stay as they are unless you say so: write them again for this build,
   edit them, or remove them. See [Flashing instructions](#flashing-instructions).
7. **Telegram:** shows the real post for this build.
8. **Updater links:** the buttons under the update (Telegram group, forum, donations), for one
   phone or every phone. They're saved for next time. `https://` can be left out: it's added.

**A letter** does something else than releasing: `t` [testers first](#testers-first), `u` only uploads the
files, `o` only tells the phones (the files are online already), `d` a dry run that shows every step
and changes nothing. Try that one first.

A **✗** is something that isn't ready: not newer than what phones have, a login that doesn't
work, no way to push. Press Enter and `upload` offers to fix it, or says how. Nothing is uploaded or
changed before that.

### Testers first

```sh
upload --testers      # or t on the screen
upload --public       # when they're happy
```

`--testers` uploads the build to a `testing` folder inside the phone's. The Updater, the website and the
channel don't change. The folder isn't linked anywhere, but someone who looks through your files can
find it. The first time, it asks how your testers get the build, and remembers it:

- **I send it to them.** No bot needed. It writes the message with the links and what's new, and a link
  that opens Telegram with a short one filled in: pick your group and tap Send. The message is also in
  `<device>-testers.txt` next to the build, and works in any chat, Discord and WhatsApp too.
- **My bot posts it** in your tester group, with a poll ("Works great", "Found a problem"). Every
  maintainer has a bot and a group of their own. No bot yet? Talk to **@BotFather**, send `/newbot` and
  copy the token. Then open the link it shows and pick your group: that adds the bot, and `upload` finds
  the group by itself.

`upload --setup` changes it later (`TELEGRAM_TESTERS_CHAT_ID`: the group's ID, or `self`).

`--public` shows the votes if there's a poll, and closes it. Then it moves the files out of the testing folder and
releases that same build, with the notes and install steps you picked. Nothing is uploaded twice. Someone
found a problem? Then it asks first, and can start a new poll. The build has to be in `out/` still.

### Releasing without push access

Only the project leads push to this repo. Everyone else releases through a pull request, and
`upload` does all of it:

1. **Once:** `upload --setup` sees you can't push and sets up the GitHub CLI: it tells you how to
   install it (`sudo apt install gh`), signs you in (`gh auth login`) and lets git push with that
   login. `upload --doctor` shows "releases go to pull requests from your fork" when it's ready.
2. **Each release:** run `upload` (or `upload --yes`) as usual. It uploads your files and writes the
   same files as for everyone, then forks Alch3myOS/OTA to your
   account (once), pushes the release to a `release/<phone>-<version>` branch there, and opens the
   pull request with the template filled in. Your own `vendor/OTA` branch doesn't change.
3. **Then:** the pull request is checked automatically (every JSON loads, the build is newer than
   what phones have, the download and IMGs links download). A lead merges it, and phones see the
   update within minutes; GitHub posts it to Telegram then.

Ran `upload` again for the same build (a fix after review)? The upload isn't repeated, and the
same pull request is updated. Committed without a pull request? `upload --pr` sends it.

Before every release `upload` also brings `vendor/OTA` up to date with Alch3myOS/OTA, so a
release that landed meanwhile can't make the push fail, and it finds the OTA remote by its
address (a `repo sync` checkout calls it `gh`, a clone `origin`).

### Running it again

Each build remembers what's done (in `~/.config/alch3my/release_state/`). If something stopped
halfway, run `upload` again: files that already went up aren't sent again, and
a release that was posted to Telegram isn't posted twice. `--reupload` and `--repost` do them
anyway.

Did they land in the wrong folder? Pick the right one with `4` and release again: they're moved there. On
SourceForge that also works for a zip that got into the project's home or the phone's folder some other way.

### Before your first release

```sh
upload --doctor
```

checks everything without changing anything: git, pushing to the OTA repo, every published JSON,
each of your phones' upload login (and on SourceForge, that you're a member of the project), how
the IMGs go up, the Telegram bot and chats, and zstd.

### In one command

```sh
m bacon && upload --yes          # or: upload --yes grizzly
```

`upload --yes` releases the newest build of each of your phones the way the screen has it filled in,
no questions. Every check runs first; if one fails it stops before anything is uploaded and shows
the fix. A phone you upload by hand needs the screen (`upload`), since it asks for the links.

A copy of the announcement as plain text is saved next to the build
(`<device>-announcement.txt`), for XDA or anywhere else.

---

## After a release

### Is it really out?

Every release ends with a check from the outside, the way a user would see it:

```
 Is 1.2 for the Pixel 11 Pro really out?  (Ctrl+C stops looking; nothing changes)
   ✔ Download works: 4.3 GB, the same size as the build
   ✔ Boot images: 5 files in their folder
   ✔ The Updater offers 1.2
   ✔ The website shows it, with its changelog and install steps
   ✔ The Telegram post is up in @Alch3myOS
 Everything is out.
```

SourceForge and GitHub can need a few minutes, so it keeps looking for up to 20, and says what it's
waiting for. `upload verify grizzly` looks again any time. `CHECK_RELEASE=no` in your
`~/.config/alch3my/release.conf` leaves it out after a release.

### Pulling a release back

```sh
upload undo           # or: upload undo grizzly
```

The phone's Updater, its changelog and the website go back to the build before it (or to none, if it was
the first), and the Telegram post says it was pulled back, with your reason. The ROM moves to a
`pulled-back` folder next to where it was, so old links stop working, but it isn't deleted.

Run `upload undo` again and the release comes back, post and all. (GitHub remembers its posts for about a
week after the last push here. A post older than that has to be edited by hand.)

Phones that installed it already stay on it, because an Updater never goes back to an older build. They
get your next one.

### Every phone at a glance

```sh
upload status             # version, build date and maintainer of every phone
upload status --behind    # only the phones that aren't on the newest version
upload status --missing   # only the phones without a build
upload status --links     # tries every download too
```

---

## Changelogs

Each release has two parts, and `upload` only ever writes the second:

- **Source changes:** what changed for every phone. The project leads write them by hand in
  `changelogs/source.txt`. Nothing makes them automatically, and `upload` never changes the file.
- **Device changes:** that phone's own (device tree, kernel, vendor). They're all that's in
  `changelogs/<device>.txt`, which is what the phone's Updater shows. A release without any adds nothing
  there; the release's commit says so (`Device changelog: none`), so the Telegram post leaves them out too.

`upload` gets the newest `source.txt` from GitHub, shows what it found under the screen, and gives the
phone's own entry the same title. The website and the Telegram post put the two together by that title.

**Writing the source changes (project leads):** put them on top of `changelogs/source.txt` on GitHub before
the first phone of a version is released:

```
January 3, 2027 - Alch3myOS 1.2
===============================
• One change per line
```

The version in the title is optional. With one, that entry goes with that version. Without one, the
newest entry goes with the version being released, unless phones went out with it as another version
already. Nothing there for this version yet? `upload` says so and asks before it releases without them.

**This phone's changes** (5 on the screen) start with the last few days of commits in its own repos: device
tree, kernel and vendor (`CHANGELOG_DAYS`, default 4). Merges, fixups, translation imports, repeats and
what its last entry has already are left out, and so is everything outside those repos. You can:

- `Enter`: use them
- `e`: edit them in your editor
- `r`: make them again from the commits
- `n`: none

Keep them short and in plain words: they're read by users.

On the website, every phone's card on the Downloads page has the same four things: **Download
now**, **IMGs**, **Flashing instructions** (from `instructions/<device>.md`) and **Changelog** (the
newest entry of `changelogs/<device>.txt`, with links to the full changelogs). The changelog pages:

| link | shows |
|---|---|
| `alch3myos.github.io/changelog.html?view=source` | the **Source changelog**, every release (the default view) |
| `alch3myos.github.io/changelog.html?device=grizzly` | the **Device changelog** of that phone: only its own changes |

The Telegram post's **Changelog** button goes there too.

---

## Flashing instructions

`instructions/<device>.md` is what the website's flashing page shows for that phone
(`alch3myos.github.io/install.html?device=grizzly`). With `SF_UPLOAD_README=yes` it also goes up
next to the files on SourceForge as their README.

A release leaves them alone: the page puts the newest build's file name in them by itself, and a phone
without any shows the website's standard steps. `6` on the screen changes that:

- **Write them for this build:** clean install from stock, and updating, for that phone and its stock
  build. The `fastboot` lines are the partition images the ROM zip's payload really has, and the IMGs step
  matches how they were uploaded (unzip the zip, or download the `.img` files). `INSTALL_NOTE_<device>`
  adds a note at the end.
- **Edit them:** plain Markdown, in your editor.
- **Remove them:** the page goes back to the standard ones.

Do they name another stock build than this ROM is based on, or not every image it has? The screen says so.

---

## The Telegram post

```
[ banner ]
⚗️ Alch3myOS 1.2 for the Pixel 11 Pro

📱 grizzly · Android 17 · Official
📅 January 3, 2027 · 4.3 GB
👤 Maintained by Pyrtle93

What's new
• Dynamic Island cards for timers and calls
• Settings opens faster
Pixel 11 Pro
• January firmware

#Alch3myOS #grizzly

[ ⬇️ Download ]  [ 🧩 Boot Images ]
[ 📝 Changelog ]  [ 📖 How to Flash ]
[         💬 Support Group         ]
```

What's new is the version's entry in `changelogs/source.txt`; the part under the phone's name is that
phone's own changes.

**Download** opens the phone's card on the website's Downloads page
(`alch3myos.github.io/downloads.html#grizzly`): **Download now**, **IMGs**, and the phone's
**Flashing instructions** and **Changelog**, all in one place. So the post itself stays short.

### Where its look comes from

| file | what |
|---|---|
| `telegram/post.html` | the text, in Telegram HTML (`<b>` `<i>` `<u>` `<s>` `<code>` `<a href="…">` `<blockquote>`) |
| `telegram/post-<device>.html` | optional: one phone's own text |
| `telegram/banner.png` (or `.jpg`) | the picture on top: wide (about 1280 × 640), under 10 MB |
| `telegram/banner-<version>.png` | the picture for one version only, when its number is on it (`banner-1.1.jpg`) |
| `telegram/banner-<device>.png` | optional: one phone's own picture |
| `tools/release.conf` | the buttons and the rest (below) |

To change it, edit `telegram/post.html` and the settings in `tools/release.conf`. Look at it with
`upload check grizzly` (sends nothing) or `upload test grizzly` (sends it to your test group),
then push.

### Placeholders

| placeholder | becomes |
|---|---|
| `{project}` `{model}` `{device}` `{version}` `{android}` `{status}` | Alch3myOS, Pixel 11 Pro, grizzly, 1.2, 17, OFFICIAL |
| `{maintainer}` | the maintainer (a link, with `MAINTAINER_LINK_<device>`) |
| `{date}` `{size}` `{filename}` `{md5}` | the build's date, size, zip name, md5 |
| `{whatsnew}` | "What's new" with the source and device changes |
| `{source_changes}` `{device_changes}` `{changes}` | just those lists |
| `{boot}` | an IMGs line (not in the default post: it has a button for them) |
| `{joke}` | a developer joke (`POST_JOKES=ENABLED`) |
| `{tags}` | `PROJECT_TAGS` |

A line whose placeholders all come out empty is left out (no IMGs: no IMGs line).

### Buttons

`TG_BUTTONS` lists them, rows split by `|`:

```
TG_BUTTONS=download boot | changelog flash | support
```

| name | opens |
|---|---|
| `download` | the phone's card on the website's Downloads page (Download now, IMGs, flashing instructions, changelog); `TG_DOWNLOAD=direct` makes it the zip itself |
| `boot` | the boot images: the zip, or the folder with the `.img` files |
| `changelog` | that phone's changelog on the website |
| `flash` | how to flash that phone, on the website |
| `support` | the Telegram group (`TELEGRAM`) |
| `donate` | `PAYPAL` |
| `source`, `file` | optional extras: the source changelog, the zip itself |

- **Rename one:** `TG_LABEL_flash=📖 Install Guide`.
- **Add your own:** `TG_LINK_news=https://t.me/...`, `TG_LABEL_news=📣 News`, and put `news` in `TG_BUTTONS`.
- **No link:** the button isn't shown.

### Checked before it's sent

- Telegram allows 1,024 characters under a picture (tags don't count). Longer, and the picture
  goes first with the text right under it.
- Tags Telegram would reject (unclosed, unknown, a bare `&` or `<`) are named in the output. If
  Telegram still refuses the formatting, the post goes out again as plain text. A release post
  is never silently lost.

### GitHub posts the release (recommended)

GitHub can post every release itself when the push lands, so maintainers need no bot token at all
and every post comes from one place. On every push to branch 17 it also checks each Updater JSON
loads and that each new build's download and IMGs links really download (separate `.img` files:
that their folder opens). It gives a new upload 20 minutes to reach the mirrors. Anything wrong goes to
the maintainers' chat and fails the run (GitHub emails whoever pushed). It's
`.github/workflows/release.yml` + `tools/ci.py`.

Set it up once (project lead):

1. On GitHub: Alch3myOS/OTA > Settings > Secrets and variables > Actions > New repository secret:
   - `TELEGRAM_BOT_TOKEN`: the project bot's token
   - `TELEGRAM_ALERT_CHAT_ID` (optional): the maintainers' chat, for problems
   - `TELEGRAM_TEST_CHAT_ID` (optional): a test chat, for "Run workflow" tests
2. The channel is `TELEGRAM_CHAT_ID` in `tools/release.conf` (`@channel` or `-100…`; several with
   commas). Make the bot an admin there, with "Post messages" on.
3. Make sure Actions are on: Settings > Actions > General > Allow all actions.
4. `tools/release.conf` has `TG_POST_FROM=github`. `upload --doctor` (run by a lead, who can see
   the repo's secrets) says whether they're there.

Only a build that's new in the push gets posted, squashed and force-pushed or not. One that failed (a
link that didn't work yet, or Telegram said no) is tried again on the next push, or right away with
"Re-run jobs" on the failed run. What's posted already isn't posted again. A release that's pulled
back (`upload undo`) gets its post marked, and unmarked when it comes back.
Releases merged from pull requests are posted the same way: a merge is a push to branch 17.
Pull requests themselves are checked by `.github/workflows/pr-check.yml` (`tools/ci.py --pr`):
no secrets, nothing posted, safe for forks. From then on `upload` (and `upload --yes`) push and
leave the post to GitHub. To post a phone's
latest release again, or test it: Actions > "Release check and post" > Run workflow, its codename,
and `test` or `post` (the button shows once the workflow is on the repo's default branch).

### See it, test it

```sh
upload check     # prints the post, its length and any problem; sends nothing
upload test      # sends it to your test group only
upload check kodiak   # another phone (without one: yours, or it asks which)
```

Both use that phone's latest release from this repo (or sample values before its first one).

---

## Settings

Two files. Later lines win, and `KEY_<device>` wins over `KEY` for one phone.

### `tools/release.conf`: the project's, shared (committed)

| setting | what |
|---|---|
| `SF_PROJECT` | the SourceForge project (`alch3myos`) |
| `OTA_BRANCH` | the branch the Updater reads (`17`) |
| `CHANGELOG_DAYS` | how many days of a phone's own commits its changes start with (4) |
| `MODEL_<device>` | each phone's name, for the release's title on GitHub (`Pixel 11 Pro: 1.1 Update`), the posts, the flashing steps and the website's phone list |
| `MAINTAINER_<device>` | who maintains each phone |
| `IDS_<device>` | its model numbers, so the website recognises a visitor's phone |
| `TELEGRAM`, `FORUM`, `PAYPAL`, `RECOVERY` | the Updater's buttons (`RECOVERY` = a fixed IMGs link) |
| `BOOT_ZIP_NAME_FORMAT` | the IMGs zip's name (`{device}-imgs.zip`; also `{version}` `{date}` `{rom}`) |
| `IMGS_FOLDER` | the folder separate `.img` files get inside the phone's (`boot-images-{version}`; empty: next to the ROM) |
| `IMGS_UPLOAD_MODE` | how the IMGs go up: `ask` (what the phone's last release had, changed with 3 on the screen), `zip`, `extract` (separate `.img` files) or `both` |
| `SF_UPLOAD_README` | `yes`: the flashing steps also go up as README.md on SourceForge (default `no`) |
| `INSTALL_NOTE_<device>` | a note at the end of that phone's flashing steps |
| `TG_BUTTONS`, `TG_LABEL_x`, `TG_LINK_x` | the post's buttons |
| `TG_DOWNLOAD` | `website` (default: the Download button opens the phone's card on the website) or `direct` (the zip) |
| `TG_CHANGES_MAX` | lines of What's new from each changelog (5; 0 = none) |
| `PROJECT_NAME`, `PROJECT_TAGS`, `WEBSITE` | the post's name, tags (`{device}` works), and the site its links use |
| `POST_JOKES`, `BOOT_IMAGES`, `TG_BANNER` | `ENABLED` / `DISABLED` |
| `TG_PIN`, `TG_SILENT`, `TG_REPOST` | pin the post (and unpin the phone's last one), no sound, `edit` the post on a re-upload of the same zip |
| `TELEGRAM_CHAT_ID` | the official channel, for every maintainer |
| `TG_POST_FROM` | `local` (whoever runs upload posts) or `github` (GitHub posts it when the push lands) |
| `MODEL_<device>` | the phone's name in the post |
| `JSON_STYLE` | `full` keeps every old key, for Updaters older than kit325 |

### `~/.config/alch3my/release.conf`: yours (never committed; `upload --setup` writes it)

| setting | what |
|---|---|
| `MY_DEVICES` | your phones |
| `UPLOAD_HOST` (`_<device>`) | `sourceforge`, `rclone`, `server` or `manual` |
| `SF_USER`, `SF_PATH` | your SourceForge username, the folder inside the phone's own (`{device}/{version}`; `/` in front: from the project's home) |
| `RCLONE_REMOTE`, `RCLONE_PATH` | the rclone remote (`gdrive:`), the folder |
| `SERVER_DEST`, `SERVER_URL` | where to upload (`you@host:/path`), its web address |
| `UPLOAD_TOOL` | `rsync` or `scp` (default: rsync if you have it) |
| `TELEGRAM_BOT_TOKEN` | your bot's token |
| `TELEGRAM_CHAT_ID`, `TG_CHAT_ID_<device>` | your release chats (comma between), and chats for one phone only |
| `TELEGRAM_TEST_CHAT_ID` | your test group, for trying the post |
| `TELEGRAM_TESTERS_CHAT_ID` | for `upload --testers`: the group your bot posts in, or `self` when you send it yourself |
| `CHECK_RELEASE` | `no`: don't look whether a release is really out after it |
| `TELEGRAM_THREAD_ID` | a topic in a group with topics |

---

## For scripts

Everything `upload` does, without questions:

```sh
python3 vendor/OTA/tools/publish.py out/target/product/grizzly/Alch3myOS-1.2-grizzly-OFFICIAL-20261205-1200.zip \
    --upload --boot-zip grizzly-imgs.zip --git-changelog . --push --post
```

| option | does |
|---|---|
| `--upload` | upload where your setup says for that phone |
| `--url URL` / `--boot-url URL` | the links, when the files are already uploaded (leave out `--upload`) |
| `--boot-zip FILE` | the IMGs zip: uploaded, linked in the Updater and on the website |
| `--imgs-folder NAME` | the folder separate `.img` files go in this time (`""`: next to the ROM) |
| `--imgs-mode zip\|extract\|both` | how `--boot-zip` goes up (default `IMGS_UPLOAD_MODE`, else zip) |
| `--changelog FILE` | this phone's changes; a `Source changes:` part in them is left out |
| `--device-notes FILE` | this phone's changes from their own file |
| `--git-changelog SRC` | make them from the last `CHANGELOG_DAYS` days of the phone's own commits in the tree `SRC` |
| `--instructions FILE` | the flashing steps (Markdown) |
| `--where FOLDER` | another folder on the host, this time. On SourceForge it's inside the phone's own, unless it starts with `/` |
| `--commit` / `--push` | commit, or commit and push, this repo |
| `--post` | post to Telegram |
| `--out DIR` | write the results to `DIR` and change nothing here |
| `--check` | check every `builds/*/*.json` loads in the Updater |
| `--reupload` / `--repost` | upload / post again although this build already was |
| `--doctor` | check the whole setup, change nothing |
| `--pr` | push the committed release, or open a pull request from your fork |
| `--setup` | the first-time setup |
| `--yes [phone]` | release your phones' newest builds with no questions (checks first) |

A build script with its own uploader can post the same card with `telegram.py release STATE.json`;
the header of `tools/telegram.py` describes the file.

---

## Troubleshooting

| it says | do this |
|---|---|
| `git doesn't know who you are` | `upload --setup` (it asks), or `git config --global user.name/user.email` |
| `can't push to GitHub` / `gh isn't signed in` | `upload --setup` sets up the GitHub CLI; then your releases go to pull requests from your fork. Already committed: `upload --pr` |
| `vendor/OTA has changes that aren't committed` | `git -C vendor/OTA status`: commit or undo them, then run upload again |
| `… clash with Alch3myOS/OTA's latest` | an older release commit of yours that was never pushed: `git -C vendor/OTA log`, then drop it |
| `Already uploaded on …` | it went up in an earlier run; `--reupload` sends it again |
| `…'s files go to …, outside its own folder` | `4` on the screen: pick or type the right one, `s` keeps it. Files that are up already get moved |
| `must be a whole link, with https://` | a link in `builds/…/<device>.json` without `https://` closes the Updater when it's tapped: `8` on the screen, or fix the file |
| `can't open the alch3myos project's files` | ask the project admin to add your SourceForge account (Admin > User Permissions) |
| `SourceForge login failed` | the message says why and what to do. Usually: SF_USER must be your SourceForge username, not your email; the key on SourceForge > Account > SSH Settings must be this computer's; a key with a passphrase needs `ssh-add` first; a key added a few minutes ago may not work yet. To see the whole answer: `echo pwd \| sftp -v -b - USER@frs.sourceforge.net` |
| `… can't make public download links` | that rclone remote can't share; use Drive, OneDrive, Dropbox, MEGA or pCloud |
| `rclone can't open gdrive:` | `rclone config reconnect gdrive:` (the login expired) |
| `can't log in to … without a password` | `ssh-copy-id you@yourserver` |
| `not newer than the build phones have now` | the Updater only offers newer builds: build again, or check the zip |
| `Unauthorized` (Telegram) | the bot token is wrong or revoked: get it again from @BotFather, run `upload --setup` |
| `chat not found` | wrong ID (channels and groups start with `-100`), or the bot isn't in that chat |
| `not enough rights` | make the bot an admin that can post |
| `📌 couldn't pin` | channel: "Edit messages of others"; group: "Pin messages" |
| `can't parse entities` | a broken tag in `telegram/post.html`; it was sent as plain text; `upload check` names it |
| the picture and text came separately | over 1,024 characters: lower `TG_CHANGES_MAX` |
| `changelogs/source.txt has nothing for …` | the project leads haven't written this version's source changes yet; ask them, or release without |
| `No Telegram post … GitHub's check failed` | open the link it gives, fix what the run says, press "Re-run jobs" there, then `upload verify` |
| `isn't in out/ anymore` (`--public`) | copy the ROM zip back to where it was; it's needed for the checksums and boot images |
| a phone doesn't see the update | `upload verify <phone>` says which part isn't there |

---

## For the project lead

**Adding a maintainer**

Applications come in from [alch3myos.github.io/maintain.html](https://alch3myos.github.io/maintain.html)
as issues on this repo, each with the lines for step 1 ready to copy at the end.

1. Add their phone: `upload add houji` asks its name and who maintains it, then sets up its Updater
   JSON, changelog and install page, and pushes. The website lists it from then on, so there's
   nothing to change there. `IDS_houji=23127PN0CC,23127PN0CG` in `tools/release.conf` (optional) are its
   model numbers: the website uses them to recognise a visitor's phone.
2. If they'll use SourceForge: add their account to the project (Admin > User Permissions).
   `upload --doctor` tells them when it's done.
3. No write access needed: their releases come as pull requests. Give write access only to
   people who should release without review.

They then `repo sync`, run `upload --setup`, and release with `upload`. `getphone houji` (in the ROM's
source) downloads the phone's device tree, kernel and vendor files.

**Reviewing a release pull request**

The "Release pull request check" on it says whether every JSON loads, the build is newer than
what phones have, and the links download; a warning means it changes more than builds/,
changelogs/ and instructions/, that it touches `changelogs/source.txt`, which only you write, or that it
names another maintainer than `tools/release.conf`, or a folder that isn't the phone's. Merge it, and
phones get the update and GitHub posts it.

**Changing the look of every post**

Edit `telegram/post.html` and the settings in `tools/release.conf`, change `telegram/banner.png`
if you like, look at it with `upload check` or `upload test`, and push.
Everyone gets it on their next `repo sync vendor/OTA`.

**One official channel**

The channel is `TELEGRAM_CHAT_ID` in `tools/release.conf`. With GitHub posting (the default) nobody
else needs the bot token. With `TG_POST_FROM=local`, share it with maintainers who can push.
