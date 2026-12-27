# The Telegram Release Post

Every maintainer's release post is generated from this folder so every device's announcement shares the exact same design, typography, and button layout.

## Files in `telegram/`

| File | Purpose |
|---|---|
| `post.html` | Default post template (Telegram HTML: `<b>`, `<i>`, `<u>`, `<s>`, `<code>`, `<pre>`, `<a href="…">`, `<blockquote>`) |
| `post-<device>.html` | Optional per-device template override (used instead of `post.html` for that device) |
| `note-<device>.html` | Optional one-line device callout rendered in `{device_note}` without duplicating `post.html` |
| `banner.png` | Default header banner image (`.jpg`/`.jpeg` also supported; ~1280 × 640 px, under 10 MB) |
| `banner-<version>.png` | Header banner for one version only, when its number is on it (e.g. `banner-1.1.jpg`) |
| `banner-<device>.png` | Optional per-device header banner image |

To change the design, edit `post.html` and the settings in `tools/release.conf`. Look at the result with `upload check <device>` (sends nothing) or `upload test <device>` (sends it to your test group).

---

## Available Placeholders

Any line whose placeholders all resolve to empty strings is automatically omitted (with extra blank lines collapsed):

| Placeholder | Output |
|---|---|
| `{project}` | Project name (`Alch3myOS`) |
| `{model}` | Marketing device name from `MODEL_<device>` (e.g., `Pixel 11 Pro`) |
| `{device}` | Device codename (e.g., `grizzly`) |
| `{version}` | ROM version (e.g., `1.1`) |
| `{android}` | Android version (e.g., `17`) |
| `{status}` | Build type (`Official`, `Beta`, etc.) |
| `{maintainer}` | Maintainer name (or `<a href="...">` link if `MAINTAINER_LINK_<device>` is set) |
| `{date}` | Build date (`December 15, 2026`) |
| `{size}` | Formatted zip size (`2.4 GB`) |
| `{filename}` / `{md5}` | ROM zip filename and MD5 checksum |
| `{boot}` | Automatic note when release-signed partition IMGs are included (`imgs.zip` / `.img` files) |
| `{device_note}` | Optional per-device callout from `telegram/note-<device>.html` or `TG_NOTE_<device>` |
| `{whatsnew}` | Combined **What's new** section (`{source_changes}` + `{device_changes}`, capped by `TG_CHANGES_MAX`) |
| `{joke}` | Random developer one-liner (only shown when `POST_JOKES=ENABLED` in `release.conf`) |
| `{tags}` | Hashtags from `PROJECT_TAGS` (e.g., `#Alch3myOS #grizzly`) |

---

## Inline Buttons (`tools/release.conf`)

Configure button rows separated by `|` in `TG_BUTTONS` (or per-device `TG_BUTTONS_<device>`):

- Built-in buttons: `download`, `boot` (`🧩 Boot Images`), `changelog`, `flash`, `support`, `source`, `file` (`📦 ROM zip`), `donate`. A button without a link is left out.
- Custom buttons: `TG_LINK_news=https://t.me/...` + `TG_LABEL_news=📣 News`

---

## Posts That Aren't a Release

- **For testers** (`upload --testers`): the same post with direct links, "Test build, not public yet" on top and a poll under it. It only goes to your tester group. Without a bot, `upload` writes a message for you to send instead.
- **Pulled back** (`upload undo`): the release's post gets a "Pulled back" note with the reason, and loses its download buttons. It's restored when the release is put back.

---

## Maintainer Walkthrough

1. **Create a Bot & Channel Admin (once):**
   - Message `@BotFather` -> `/newbot` -> copy your bot token.
   - Add the bot as an admin in your release channel with **Post messages** (plus **Pin messages** if `TG_PIN=yes` and **Edit messages of others** if `TG_REPOST=edit`).
   - Create a private Telegram group with just you and the bot for test posts.
2. **Configure Local Credentials (never committed to Git):**
   ```bash
   source build/envsetup.sh
   upload --setup
   ```
   Saves `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, and `TELEGRAM_TEST_CHAT_ID` to `~/.config/alch3my/release.conf`.
3. **Run Pre-Flight Check & Preview (sends nothing):**
   ```bash
   upload --doctor
   upload check grizzly
   ```
4. **Send a Live Preview to Your Private Test Group:**
   ```bash
   upload test grizzly
   ```
5. **Release & Announce:**
   ```bash
   upload
   ```
