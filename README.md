# Alch3myOS OTA: the release guide

Everything a release needs lives in this repo: what each phone's Updater offers, the source and
device changelogs the website shows, each phone's flashing steps, and the Telegram release post.
Every maintainer releases the same way, from any build machine, uploading wherever they like.

**Contents:** [Quick start](#quick-start) · [Stuck? Type ?](#stuck-type-) ·
[First-time setup](#first-time-setup) · [Where your files go](#where-your-files-go) ·
[Telegram](#telegram) · [Releasing a build](#releasing-a-build) · [Changelogs](#changelogs) ·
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
upload                # release it (or: upload --yes, no questions)
upload check          # any time: see the Telegram post (upload test sends it to your test group)
```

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
 Checks
   ✗ SourceForge login failed: Permission denied (publickey).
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
| `changelogs/source.txt` | each release's source changes, once | the website's **Source changelog** |
| `changelogs/<device>.txt` | each release's source changes + that phone's own | the phone's Updater, the website's **Device changelog** |
| `instructions/<device>.md` | how to flash that phone | the website's flashing page, README on SourceForge |
| `telegram/post.html`, `telegram/banner.png` | the Telegram release post | `upload` |
| `tools/release.conf` | the project's shared settings | `upload` |
| `tools/publish.py` | `upload` itself | you |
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
  address (`https://files.example.com/{device}/{version}`).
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

> The bot token is a password. Only ever type it into setup, never into a chat, a web page or a repo.

---

## Releasing a build

```sh
m bacon
upload            # or: upload grizzly
```

1. **The build.** The newest Alch3myOS zip in `out/`. Built several phones? Pick one, or all.
2. **What to do:**
   - **Release it:** upload, update the Updater, push.
   - **Upload files only:** no OTA update.
   - **OTA update only:** the files are already uploaded.
   - **Dry run:** shows everything it would do and changes nothing. Try this first.
3. **What to upload:** the ROM zip, the IMGs, or both. The IMGs are the boot images
   (`boot`, `init_boot`, `vendor_boot`, `dtbo`, `vendor_kernel_boot`), taken out of the ROM zip
   itself, so they're the release-signed ones. They go up as one `<device>-imgs.zip` (the
   website's and the Updater's **IMGs** button links it), as the separate `.img` files (on
   SourceForge the button opens the folder), or both: `IMGS_UPLOAD_MODE` in `tools/release.conf`,
   else it asks.
4. **Install instructions:** keep the phone's published ones (an empty file doesn't count), write
   the standard ones, or edit them. See [Flashing instructions](#flashing-instructions).
5. **Links in the Updater:** the buttons under the update (Telegram group, forum, donations). Change them for one phone or every phone; they're saved for next time.
6. **Where it goes:** the plan for each phone, from your setup:
   - `Enter`: it's right
   - `f`: another folder, this time
   - `h`: another place, for this phone
   - `c`: check the login and make the folder now
7. **Changelogs:** the release's source changes, then each phone's own. See [Changelogs](#changelogs).
8. **Push and post:** push the OTA update now, and post to Telegram.
9. **Checks:** nothing changes until these pass, or you say carry on anyway.
   - the build is newer than what phones have (or the Updater won't offer it)
   - the upload login works
   - git can push (no write access? carry on: it commits, then offers a pull request from your
     fork, the same as `upload --pr`)
10. **Go.** It uploads with a progress bar, writes the JSON, changelogs and instructions,
    commits, pushes, and posts. Phones see it in Settings > System > Updater within a few minutes.

### Releasing without push access

Only the project leads push to this repo. Everyone else releases through a pull request, and
`upload` does all of it:

1. **Once:** `upload --setup` sees you can't push and sets up the GitHub CLI: it tells you how to
   install it (`sudo apt install gh`), signs you in (`gh auth login`) and lets git push with that
   login. `upload --doctor` shows "releases go to pull requests from your fork" when it's ready.
2. **Each release:** run `upload` (or `upload --yes`) as usual. It uploads your files and writes the
   Updater JSON, changelog and flashing steps like for everyone, then forks Alch3myOS/OTA to your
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
halfway, run `upload` again: files that already went up to the same place aren't sent again, and
a release that was posted to Telegram isn't posted twice. `--reupload` and `--repost` do them
anyway.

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

`upload --yes` releases the newest build of each of your phones with `upload`'s usual choices,
no questions: the ROM zip and IMGs, the published flashing steps (or standard ones), changelogs
from recent commits, push, post. It runs every check first (git, the upload login, pushing, newer
than what phones have); if one fails it stops before anything is uploaded and shows the fix. A
phone you upload by hand needs the menu (`upload`), since it asks for the links.

A copy of the announcement as plain text is saved next to the build
(`<device>-announcement.txt`), for XDA or anywhere else.

---

## Changelogs

Each release has two parts:

- **Source changes:** what changed for every phone (frameworks, Settings, ArcaniumUI...). Written
  once per release in `changelogs/source.txt`. When several maintainers release the same version,
  the second one sees "already published for this release" and every phone shows the same text.
- **Device changes:** that phone's own (device tree, kernel, vendor). Written in
  `changelogs/<device>.txt`, together with that release's source changes, which is what the
  phone's Updater shows.

`upload` writes both from the last few days of commits (`CHANGELOG_DAYS`, default 4), split
by repo: device, kernel and vendor repos count as device changes; source changes come only from
the core repos in `SOURCE_CHANGELOG_REPOS` (frameworks/base, Settings, ArcaniumUI, Launcher3,
vendor/extras, vendor/alch3my). Merges, fixups, translation imports and repeats are left out.
At each part you can:

- `Enter`: use them
- `r`: remake them
- `e`: edit them in your editor (device changes only: source changes come from the commits, and
  a `Source changes:` section in your own notes is dropped)
- `n`: none

Keep them short and in plain words: they're read by users.

On the website, every phone's card on the Downloads page has the same four things: **Download
now**, **IMGs**, **Flashing instructions** (from `instructions/<device>.md`) and **Changelog** (the
newest entry of `changelogs/<device>.txt`, with links to the full changelogs). The changelog pages:

| link | shows |
|---|---|
| `alch3myos.github.io/changelog.html?view=source` | the **Source changelog**, every release (the default view) |
| `alch3myos.github.io/changelog.html?device=grizzly` | the **Device changelog** of that phone, with each release's source changes folded under it |

The Telegram post's **Source changelog** and **Device changelog** buttons go to those pages.

---

## Flashing instructions

`instructions/<device>.md` is what the website's flashing page shows for that phone
(`alch3myos.github.io/install.html?device=grizzly`). With `SF_UPLOAD_README=yes` it also goes up
next to the files on SourceForge as their README. `upload` offers standard steps (clean install
from stock, and updating), written for that phone and its stock build: the `fastboot` lines are the
partition images the ROM zip's payload really has, and the IMGs step matches how they were
uploaded (unzip the zip, or download the `.img` files). `INSTALL_NOTE_<device>` adds a note at the
end. Choose "Edit them" to change them; they're plain Markdown.

---

## The Telegram post

```
[ banner ]
🧪 Alch3myOS Update

📱 Pixel 11 Pro · grizzly
🧬 1.2 · Android 17 · OFFICIAL
👤 Pyrtle93
📅 December 4, 2026 · 2.4 GB

What's new
Source
• Revert GC, view cache and input hacks
• New about phone page
Pixel 11 Pro
• Bind Doze prox sensor
…and 3 more in the changelogs

#Alch3myOS #grizzly

[            ⬇️ Download            ]
[ 📜 Source changelog ]  [ 📱 Device changelog ]
[         💬 Support Group          ]
```

**Download** opens the phone's card on the website's Downloads page
(`alch3myos.github.io/downloads.html#grizzly`): **Download now**, **IMGs**, and the phone's
**Flashing instructions** and **Changelog**, all in one place. So the post itself stays short.

### Where its look comes from

| file | what |
|---|---|
| `telegram/post.html` | the text, in Telegram HTML (`<b>` `<i>` `<u>` `<s>` `<code>` `<a href="…">` `<blockquote>`) |
| `telegram/post-<device>.html` | optional: one phone's own text |
| `telegram/banner.png` (or `.jpg`) | the picture on top: wide (about 1280 × 640), under 10 MB |
| `telegram/banner-<device>.png` | optional: one phone's own picture |
| `tools/release.conf` | the buttons and the rest (below) |

The easiest way to change it is the **post builder** page: design it there with a live
preview, then copy the template into `telegram/post.html` and the settings to the end of
`tools/release.conf`, and push.

### Placeholders

| placeholder | becomes |
|---|---|
| `{project}` `{model}` `{device}` `{version}` `{android}` `{status}` | Alch3myOS, Pixel 11 Pro, grizzly, 1.2, 17, OFFICIAL |
| `{maintainer}` | the maintainer (a link, with `MAINTAINER_LINK_<device>`) |
| `{date}` `{size}` `{filename}` `{md5}` | the build's date, size, zip name, md5 |
| `{whatsnew}` | "What's new" with the source and device changes |
| `{source_changes}` `{device_changes}` `{changes}` | just those lists |
| `{boot}` | an IMGs line (not in the default post: the website has them) |
| `{joke}` | a developer joke (`POST_JOKES=ENABLED`) |
| `{tags}` | `PROJECT_TAGS` |

A line whose placeholders all come out empty is left out (no IMGs: no IMGs line).

### Buttons

`TG_BUTTONS` lists them, rows split by `|`:

```
TG_BUTTONS=download | source device | support
```

| name | opens |
|---|---|
| `download` | the phone's card on the website's Downloads page (Download now, IMGs, flashing instructions, changelog); `TG_DOWNLOAD=direct` makes it the zip itself |
| `source` | the website's Source changelog |
| `device` | the website's Device changelog for that phone |
| `support` | the Telegram group (`TELEGRAM`) |
| `donate` | `PAYPAL` |
| `file`, `boot`, `flash` | optional extras: the zip itself, the IMGs zip, the flashing page |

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
loads and that each new build's download and IMGs links really download; anything wrong goes to
the maintainers' chat and fails the run (GitHub emails whoever pushed). It's
`.github/workflows/release.yml` + `tools/ci.py`.

Set it up once (project lead):

1. On GitHub: Alch3myOS/OTA > Settings > Secrets and variables > Actions > New repository secret:
   - `TELEGRAM_BOT_TOKEN`: the project bot's token
   - `TELEGRAM_CHAT_ID`: the release channel (`@channel` or `-100…`; several with commas)
   - `TELEGRAM_ALERT_CHAT_ID` (optional): the maintainers' chat, for problems
   - `TELEGRAM_TEST_CHAT_ID` (optional): a test chat, for "Run workflow" tests
2. Make sure Actions are on: Settings > Actions > General > Allow all actions.
3. `tools/release.conf` has `TG_POST_FROM=github`. `upload --doctor` (run by a lead, who can see
   the repo's secrets) says whether they're there.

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
| `CHANGELOG_DAYS` | how many days of commits the changelog covers (4) |
| `MAINTAINER_<device>` | who maintains each phone |
| `TELEGRAM`, `FORUM`, `PAYPAL`, `RECOVERY` | the Updater's buttons (`RECOVERY` = a fixed IMGs link) |
| `BOOT_ZIP_NAME_FORMAT` | the IMGs zip's name (`{device}-imgs.zip`; also `{version}` `{date}` `{rom}`) |
| `IMGS_UPLOAD_MODE` | how the IMGs go up: `ask`, `zip`, `extract` (separate `.img` files) or `both` |
| `SF_UPLOAD_README` | `yes`: the flashing steps also go up as README.md on SourceForge (default `no`) |
| `SOURCE_CHANGELOG_REPOS` | the repos source changes come from |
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
| `SF_USER`, `SF_PATH` | your SourceForge username, the folder |
| `RCLONE_REMOTE`, `RCLONE_PATH` | the rclone remote (`gdrive:`), the folder |
| `SERVER_DEST`, `SERVER_URL` | where to upload (`you@host:/path`), its web address |
| `UPLOAD_TOOL` | `rsync` or `scp` (default: rsync if you have it) |
| `TELEGRAM_BOT_TOKEN` | your bot's token |
| `TELEGRAM_CHAT_ID`, `TG_CHAT_ID_<device>` | your release chats (comma between), and chats for one phone only |
| `TELEGRAM_TEST_CHAT_ID` | your test group |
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
| `--imgs-mode zip\|extract\|both` | how `--boot-zip` goes up (default `IMGS_UPLOAD_MODE`, else zip) |
| `--changelog FILE` | your notes; only their `Device changes:` count |
| `--device-notes FILE` | this phone's changes from their own file |
| `--git-changelog SRC` | make the notes from the last `CHANGELOG_DAYS` days of commits in the tree `SRC` |
| `--instructions FILE` | the flashing steps (Markdown) |
| `--where FOLDER` | another folder on the host, this time |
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
| a phone doesn't see the update | `python3 vendor/OTA/tools/publish.py --check`; was it pushed?; is it newer? |

---

## For the project lead

**Adding a maintainer**

1. Add their phones to `tools/release.conf` (`MAINTAINER_<device>=TheirName`) and to the
   website's device list (the `devices` list in the `SITE` block of each website page).
2. If they'll use SourceForge: add their account to the project (Admin > User Permissions).
   `upload --doctor` tells them when it's done.
3. No write access needed: their releases come as pull requests. Give write access only to
   people who should release without review.

They then `repo sync`, run `upload --setup`, and release with `upload`.

**Reviewing a release pull request**

The "Release pull request check" on it says whether every JSON loads, the build is newer than
what phones have, and the links download; a warning means it changes more than builds/,
changelogs/ and instructions/. Merge it, and phones get the update and GitHub posts it.

**Changing the look of every post**

Design it in the post builder, copy the template into `telegram/post.html` and the settings
to the end of `tools/release.conf`, change `telegram/banner.png` if you like, and push.
Everyone gets it on their next `repo sync vendor/OTA`.

**One official channel**

With GitHub posting (the default), the channel is the `TELEGRAM_CHAT_ID` secret and nobody else
needs the bot token. With `TG_POST_FROM=local`, set `TELEGRAM_CHAT_ID=@yourchannel` in
`tools/release.conf` and share the token with maintainers who can push.
