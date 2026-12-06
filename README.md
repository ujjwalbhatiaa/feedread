# feedread

Subscribe to RSS/Atom feeds and read the latest entries from the command
line. Pure Python standard library, no dependencies.

Subscriptions and read state live in a small JSON file
(`~/.feedread/feeds.json` by default, or any path with `--db`).

## Install

```bash
pip install .
```

This installs the `feedread` command. Or run it without installing:

```bash
python -m feedread list
```

## Usage

```bash
feedread add NAME URL
feedread remove NAME
feedread feeds
feedread list [--feed NAME] [--keyword WORD] [--limit N] [--unread]
              [--sort newest|oldest] [--json] [--show-summary]
              [--timeout SECONDS]
feedread mark-read GUID_OR_LINK
feedread mark-all-read [--feed NAME]
```

## Examples

```bash
# Subscribe to a couple of feeds
$ feedread add hackernews https://news.ycombinator.com/rss
subscribed: hackernews -> https://news.ycombinator.com/rss
$ feedread add python https://blog.python.org/feeds/posts/default

# Latest 10 entries across all feeds, newest first
$ feedread list --limit 10
[*] hackernews — Show HN: A tiny Lisp in 200 lines
    https://news.ycombinator.com/item?id=123456
    Sat, 05 Dec 2026 14:02:11 GMT

# Only unread entries from one feed mentioning "python"
$ feedread list --feed python --keyword python --unread

# Machine-readable output for scripting
$ feedread list --json --limit 5 > latest.json

# Mark one entry read (by guid or link), or everything at once
$ feedread mark-read https://news.ycombinator.com/item?id=123456
marked read: Show HN: A tiny Lisp in 200 lines
$ feedread mark-all-read
marked 12 entries read
```

Unread entries are shown with a `*` marker; read ones with a space.
Entries are sorted by published date, newest first; entries with no
date sort last.

## Behaviour notes

- Both RSS 2.0 and Atom feeds are supported. For Atom entries the
  `rel="alternate"` link is used when present.
- A feed that is unreachable, times out, or returns malformed XML is
  reported as a warning on stderr and skipped — the other feeds still
  load. If every feed fails, `list` exits with code 1.
- Read state is keyed by each entry's guid (RSS) or id (Atom), falling
  back to its link when no guid/id exists.
- Use `--db PATH` to keep a separate subscription file, e.g. one per
  topic: `feedread --db ~/tech-feeds.json list`.

## Exit codes

- `0` — success
- `1` — no subscriptions, every feed failed, or the requested feed /
  entry was not found
- `2` — usage error (bad flags, bad subcommand)

## Tests

```bash
pip install pytest
python -m pytest -q
```

The test suite mocks the HTTP layer, so it never touches the network.
