"""Core logic for feedread: subscription store, feed fetching, parsing.

Subscriptions and read state live in one JSON file (default
``~/.feedread/feeds.json``)::

    {
      "feeds": [{"name": "Example Blog", "url": "https://example.com/rss"}],
      "read": ["https://example.com/post-1", ...]
    }

An entry is identified by its guid (RSS) or id (Atom) when present,
otherwise by its link. That identifier is what goes into ``"read"``.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

DEFAULT_DB = Path.home() / ".feedread" / "feeds.json"
USER_AGENT = "feedread/1.0 (+https://github.com/ujjwalbhatiaa/feedread)"

ATOM_NS = "{http://www.w3.org/2005/Atom}"


@dataclass
class Entry:
    """One item from a feed."""

    feed: str
    title: str
    link: str
    published: str = ""
    guid: str = ""
    summary: str = ""

    @property
    def identity(self) -> str:
        """Stable identifier used for read tracking."""
        return self.guid or self.link

    def published_dt(self) -> datetime:
        """Best-effort parse of the published string for sorting.

        Unknown or unparsable dates sort as the earliest possible time.
        """
        text = (self.published or "").strip()
        if not text:
            return datetime.min.replace(tzinfo=timezone.utc)
        try:
            dt = parsedate_to_datetime(text)
        except (TypeError, ValueError):
            dt = None
        if dt is None:
            try:
                dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                return datetime.min.replace(tzinfo=timezone.utc)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt

    def to_dict(self) -> dict:
        return {
            "feed": self.feed,
            "title": self.title,
            "link": self.link,
            "published": self.published,
            "guid": self.guid,
            "summary": self.summary,
        }


@dataclass
class Feed:
    name: str
    url: str


@dataclass
class Store:
    """The JSON subscription/read-state file."""

    path: Path
    feeds: list[Feed] = field(default_factory=list)
    read: set[str] = field(default_factory=set)

    @classmethod
    def load(cls, path: Path) -> "Store":
        store = cls(path=path)
        if not path.exists():
            return store
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return store
        if not isinstance(data, dict):
            return store
        for item in data.get("feeds", []) or []:
            if isinstance(item, dict) and item.get("name") and item.get("url"):
                store.feeds.append(Feed(name=item["name"], url=item["url"]))
        for ident in data.get("read", []) or []:
            if isinstance(ident, str):
                store.read.add(ident)
        return store

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "feeds": [{"name": f.name, "url": f.url} for f in self.feeds],
            "read": sorted(self.read),
        }
        self.path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def find_feed(self, name: str) -> Feed | None:
        for feed in self.feeds:
            if feed.name.lower() == name.lower():
                return feed
        return None


def fetch_feed(url: str, timeout: float = 10.0) -> bytes:
    """Download one feed document. Raises URLError / HTTPError on failure."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def _text(element: ET.Element | None) -> str:
    if element is None or element.text is None:
        return ""
    return element.text.strip()


def _link_from_atom_links(element: ET.Element) -> str:
    """Pick the best link from an Atom entry: rel=alternate, else first href."""
    alternate = ""
    first = ""
    for link in element.findall(f"{ATOM_NS}link"):
        href = (link.get("href") or "").strip()
        if not href:
            continue
        if not first:
            first = href
        if link.get("rel", "alternate") == "alternate":
            alternate = href
    return alternate or first


def parse_feed(xml_bytes: bytes, feed_name: str) -> list[Entry]:
    """Parse an RSS 2.0 or Atom document into entries.

    Raises ValueError on malformed XML or on a document that is neither
    RSS nor Atom.
    """
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"malformed XML: {exc}") from exc

    tag = root.tag
    if tag == "rss" or tag.endswith("}rss"):
        return _parse_rss(root, feed_name)
    if tag == f"{ATOM_NS}feed" or tag == "feed":
        return _parse_atom(root, feed_name)
    raise ValueError(f"unsupported feed format (root element <{tag}>)")


def _parse_rss(root: ET.Element, feed_name: str) -> list[Entry]:
    entries: list[Entry] = []
    channel = root.find("channel")
    items = channel.findall("item") if channel is not None else root.findall("item")
    for item in items:
        entries.append(
            Entry(
                feed=feed_name,
                title=_text(item.find("title")) or "(no title)",
                link=_text(item.find("link")),
                published=_text(item.find("pubDate")),
                guid=_text(item.find("guid")),
                summary=_text(item.find("description")),
            )
        )
    return entries


def _parse_atom(root: ET.Element, feed_name: str) -> list[Entry]:
    entries: list[Entry] = []
    for node in root.findall(f"{ATOM_NS}entry"):
        title = _text(node.find(f"{ATOM_NS}title")) or "(no title)"
        link = _link_from_atom_links(node)
        published = _text(node.find(f"{ATOM_NS}updated")) or _text(
            node.find(f"{ATOM_NS}published")
        )
        guid = _text(node.find(f"{ATOM_NS}id"))
        summary = _text(node.find(f"{ATOM_NS}summary")) or _text(
            node.find(f"{ATOM_NS}content")
        )
        entries.append(
            Entry(
                feed=feed_name,
                title=title,
                link=link,
                published=published,
                guid=guid,
                summary=summary,
            )
        )
    return entries


def fetch_all(
    store: Store, timeout: float = 10.0
) -> tuple[list[Entry], list[str]]:
    """Fetch every subscribed feed.

    Returns ``(entries, errors)``. A feed that fails (network error,
    malformed XML, unsupported format) contributes an error message and
    no entries — it never aborts the other feeds.
    """
    entries: list[Entry] = []
    errors: list[str] = []
    for feed in store.feeds:
        try:
            raw = fetch_feed(feed.url, timeout=timeout)
            entries.extend(parse_feed(raw, feed.name))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            errors.append(f"{feed.name} ({feed.url}): {exc}")
    return entries, errors


def filter_entries(
    entries: list[Entry],
    *,
    feed_name: str | None = None,
    keyword: str | None = None,
    unread_only: bool = False,
    read: set[str] | None = None,
    limit: int | None = None,
    sort: str = "newest",
) -> list[Entry]:
    """Filter and sort entries.

    ``sort`` is ``"newest"`` (default, newest published first, undated
    last) or ``"oldest"``.
    """
    result = list(entries)
    if feed_name is not None:
        result = [e for e in result if e.feed.lower() == feed_name.lower()]
    if keyword is not None:
        needle = keyword.lower()
        result = [
            e
            for e in result
            if needle in e.title.lower() or needle in e.summary.lower()
        ]
    if unread_only and read is not None:
        result = [e for e in result if e.identity not in read]
    reverse = sort != "oldest"
    result.sort(key=lambda e: e.published_dt(), reverse=reverse)
    if limit is not None:
        result = result[:limit]
    return result


def strip_html(text: str) -> str:
    """Remove HTML tags from a summary for plain-text display."""
    return re.sub(r"<[^>]+>", "", text).strip()
