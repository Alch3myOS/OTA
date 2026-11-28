# The Telegram release post

Every maintainer's release post is made from this folder, so every phone's post looks the same.

| file | what it is |
|---|---|
| `post.html` | the post (Telegram HTML: `<b>` `<i>` `<code>` `<a href="…">`) |
| `post-<device>.html` | optional: one phone's own post, used instead of `post.html` |
| `banner.png` | the picture on top of every post (`.jpg` works too). Wide, about 1280 × 640, under 10 MB |
| `banner-<device>.png` | optional: one phone's own picture |

The buttons and the rest are in `tools/release.conf` (`TG_BUTTONS`, `TG_CHANGES_MAX`, `PROJECT_TAGS`, ...).
The easiest way to change any of it is the post builder page: design it there, copy the template
into `post.html` and the settings into `tools/release.conf`, then push.

Placeholders: `{project} {model} {device} {version} {android} {status} {maintainer} {date} {size}
{filename} {md5} {whatsnew} {source_changes} {device_changes} {changes} {boot} {joke} {tags}`.
A line whose placeholders all come out empty is left out.

Who posts where (the bot token, the chats) is each maintainer's own, in
`~/.config/alch3my/release.conf`, never in this repo. `upload --setup` asks for it once.

Check a change before the next release (sends nothing):

    upload check          (or: upload check grizzly)

Send it to your own test chat:

    upload test
