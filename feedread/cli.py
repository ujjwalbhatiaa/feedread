"""Command-line interface for feedread.

Subcommands:

    feedread add NAME URL       subscribe to a feed
    feedread remove NAME        unsubscribe from a feed
    feedread feeds              list subscriptions
    feedread list [options]     show latest entries across feeds
    feedread mark-read ID       mark one entry read (guid or link)
    feedread mark-all-read      mark every fetched entry read

Exit codes: 0 success, 1 no subscriptions / every feed failed /
mark-read found nothing, 2 usage error (argparse).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .core import DEFAULT_DB, Entry, Feed, Store, fetch_all, filter_entries, strip_html

EPILOG = """examples:
  feedread add hackernews https://news.ycombinator.com/rss
  feedread list --limit 10
  feedread list --feed hackernews --keyword python --unread
  feedread list --json --limit 5 > latest.json
  feedread mark-all-read
"""


def _db_path(args: argparse.Namespace) -> Path:
    return Path(args.db) if args.db else DEFAULT_DB


def _cmd_add(args: argparse.Namespace) -> int:
    store = Store.load(_db_path(args))
    if store.find_feed(args.name) is not None:
        print(f"already subscribed to a feed named {args.name!r}", file=sys.stderr)
        return 1
    if any(f.url == args.url for f in store.feeds):
        print(f"already subscribed to {args.url}", file=sys.stderr)
        return 1
    store.feeds.append(Feed(args.name, args.url))
    store.save()
    print(f"subscribed: {args.name} -> {args.url}")
    return 0


def _cmd_remove(args: argparse.Namespace) -> int:
    store = Store.load(_db_path(args))
    feed = store.find_feed(args.name)
    if feed is None:
        print(f"no feed named {args.name!r}", file=sys.stderr)
        return 1
    store.feeds.remove(feed)
    store.save()
    print(f"removed: {feed.name}")
    return 0


def _cmd_feeds(args: argparse.Namespace) -> int:
    store = Store.load(_db_path(args))
    if not store.feeds:
        print("no subscriptions yet — use: feedread add NAME URL")
        return 1
    for feed in store.feeds:
        print(f"{feed.name}\t{feed.url}")
    return 0


def _print_entries(entries: list[Entry], read: set[str], args: argparse.Namespace) -> None:
    if args.json:
        payload = [
            {**e.to_dict(), "read": e.identity in read} for e in entries
        ]
        print(json.dumps(payload, indent=2))
        return
    if not entries:
        print("no entries match.")
        return
    for entry in entries:
        marker = " " if entry.identity in read else "*"
        print(f"[{marker}] {entry.feed} — {entry.title}")
        print(f"    {entry.link}")
        if entry.published:
            print(f"    {entry.published}")
        if args.show_summary and entry.summary:
            print(f"    {strip_html(entry.summary)[:200]}")


def _cmd_list(args: argparse.Namespace) -> int:
    store = Store.load(_db_path(args))
    if not store.feeds:
        print("no subscriptions yet — use: feedread add NAME URL", file=sys.stderr)
        return 1
    if args.feed and store.find_feed(args.feed) is None:
        print(f"no feed named {args.feed!r}", file=sys.stderr)
        return 1
    entries, errors = fetch_all(store, timeout=args.timeout)
    for error in errors:
        print(f"warning: failed to fetch {error}", file=sys.stderr)
    if errors and not entries:
        print("all feeds failed to load", file=sys.stderr)
        return 1
    shown = filter_entries(
        entries,
        feed_name=args.feed,
        keyword=args.keyword,
        unread_only=args.unread,
        read=store.read,
        limit=args.limit,
        sort=args.sort,
    )
    _print_entries(shown, store.read, args)
    return 0


def _cmd_mark_read(args: argparse.Namespace) -> int:
    store = Store.load(_db_path(args))
    if not store.feeds:
        print("no subscriptions yet — use: feedread add NAME URL", file=sys.stderr)
        return 1
    entries, errors = fetch_all(store, timeout=args.timeout)
    for error in errors:
        print(f"warning: failed to fetch {error}", file=sys.stderr)
    target = args.identifier
    match = next(
        (e for e in entries if e.identity == target or e.link == target), None
    )
    if match is None:
        print(f"no entry found with guid/link {target!r}", file=sys.stderr)
        return 1
    store.read.add(match.identity)
    store.save()
    print(f"marked read: {match.title}")
    return 0


def _cmd_mark_all_read(args: argparse.Namespace) -> int:
    store = Store.load(_db_path(args))
    if not store.feeds:
        print("no subscriptions yet — use: feedread add NAME URL", file=sys.stderr)
        return 1
    entries, errors = fetch_all(store, timeout=args.timeout)
    for error in errors:
        print(f"warning: failed to fetch {error}", file=sys.stderr)
    if args.feed:
        entries = [e for e in entries if e.feed.lower() == args.feed.lower()]
    count = 0
    for entry in entries:
        if entry.identity not in store.read:
            store.read.add(entry.identity)
            count += 1
    store.save()
    print(f"marked {count} entr{'y' if count == 1 else 'ies'} read")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="feedread",
        description="Subscribe to RSS/Atom feeds and read the latest entries.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--db",
        metavar="PATH",
        default=None,
        help="subscription database path (default ~/.feedread/feeds.json)",
    )
    sub = parser.add_subparsers(dest="command")

    p_add = sub.add_parser("add", help="subscribe to a feed")
    p_add.add_argument("name", help="short name for the feed")
    p_add.add_argument("url", help="feed URL (RSS 2.0 or Atom)")
    p_add.set_defaults(func=_cmd_add)

    p_remove = sub.add_parser("remove", help="unsubscribe from a feed")
    p_remove.add_argument("name", help="feed name to remove")
    p_remove.set_defaults(func=_cmd_remove)

    sub.add_parser("feeds", help="list subscriptions").set_defaults(func=_cmd_feeds)

    p_list = sub.add_parser("list", help="show latest entries")
    p_list.add_argument("--feed", metavar="NAME", help="only this feed")
    p_list.add_argument("--keyword", metavar="WORD", help="match title/summary (case-insensitive)")
    p_list.add_argument("--limit", metavar="N", type=int, default=None,
                        help="show at most N entries")
    p_list.add_argument("--unread", action="store_true", help="only unread entries")
    p_list.add_argument("--sort", choices=["newest", "oldest"], default="newest",
                        help="entry order (default newest)")
    p_list.add_argument("--json", action="store_true", help="print entries as JSON")
    p_list.add_argument("--show-summary", action="store_true",
                        help="also print a short summary per entry")
    p_list.add_argument("--timeout", type=float, default=10.0,
                        help="per-feed fetch timeout in seconds (default 10)")
    p_list.set_defaults(func=_cmd_list)

    p_mark = sub.add_parser("mark-read", help="mark one entry read by guid or link")
    p_mark.add_argument("identifier", help="entry guid or link")
    p_mark.add_argument("--timeout", type=float, default=10.0)
    p_mark.set_defaults(func=_cmd_mark_read)

    p_all = sub.add_parser("mark-all-read", help="mark all fetched entries read")
    p_all.add_argument("--feed", metavar="NAME", help="only this feed")
    p_all.add_argument("--timeout", type=float, default=10.0)
    p_all.set_defaults(func=_cmd_mark_all_read)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
