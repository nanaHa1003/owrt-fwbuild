# Ghostty terminal definition

The [reviewable definition](xterm-ghostty.terminfo) was recovered with Linux
`infocmp -x -1` from the official signed Ghostty 1.4.0 macOS application. The
source tag resolves to
[83fb95624b0439ee660c2679b43b38c8b63769cd](https://github.com/ghostty-org/ghostty/tree/83fb95624b0439ee660c2679b43b38c8b63769cd/src/terminfo).
The app stores the entry at `Contents/Resources/terminfo/78/xterm-ghostty` and
is signed by Mitchell Hashimoto (Apple team `24VZTF6M5V`). The entry is
distributed under the [Ghostty MIT license](../licenses/ghostty-LICENSE).

The upstream entry and the installed binary both have SHA256
`7b9448b1abe6f0f36410f424fd269da67116e31aea600dfbbfca863d09a5bc20`.
The source text has SHA256
`17e0d7e8aa58bde81b49550b6dfde080d97866e29aef2dfa2b8ee70a7d1e9844`.
Debian 12 Linux with ncurses 6.4.20221231 reproduced the upstream bytes.
From the repository root on Linux, with `tic` and `infocmp` installed, run

```sh
db=$(mktemp -d)
tic -x -e xterm-ghostty -o "$db" docs/terminfo/xterm-ghostty.terminfo
infocmp -x -1 -A "$db" xterm-ghostty
install -m 0644 "$db/x/xterm-ghostty" overlays/common/usr/share/terminfo/x/xterm-ghostty
rm -r "$db"
```

Review updates against [Ghostty's terminfo guidance](https://ghostty.org/docs/help/terminfo).
The overlay installs only the `xterm-ghostty` entry. Login and shell defaults
leave `TERM` to the connecting client.
