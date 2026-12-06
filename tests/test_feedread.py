"""Tests for feedread — all network access is mocked.

No test hits the live network: urllib.request.urlopen is patched to
return canned RSS/Atom documents (or raise URLError).
"""

import io
import json
import urllib.error

import pytest

from feedread.core import (
    Entry,
    Feed,
    Store,
    fetch_all,
    filter_entries,
    parse_feed,
    strip_html,
)
from feedread.cli import main

RSS_SAMPLE = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Example Blog</title>
    <link>https://example.com/</link>
    <item>
      <title>Python 3.14 released</title>
      <link>https://example.com/py314</link>
      <guid>https://example.com/py314</guid>
      <pubDate>Fri, 05 Dec 2026 10:00:00 GMT</pubDate>
      <description>New &lt;b&gt;Python&lt;/b&gt; is out.</description>
    </item>
    <item>
      <title>Old post about Rust</title>
      <link>https://example.com/rust</link>
      <guid>guid-rust-1</guid>
      <pubDate>Mon, 01 Dec 2026 08:30:00 GMT</pubDate>
      <description>Rust things.</description>
    </item>
    <item>
      <title>Undated note</title>
      <link>https://example.com/note</link>
    </item>
  </channel>
</rss>
"""

ATOM_SAMPLE = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Atom Blog</title>
  <entry>
    <title>Atom post about Go</title>
    <id>urn:atom:go-1</id>
    <link rel="alternate" href="https://atom.example/go"/>
    <link rel="self" href="https://atom.example/go.xml"/>
    <updated>2026-12-04T12:00:00Z</updated>
    <summary>Go 1.25 notes.</summary>
  </entry>
  <entry>
    <title>Second Atom post</title>
    <id>urn:atom:second</id>
    <link href="https://atom.example/second"/>
    <published>2026-12-03T09:00:00Z</published>
    <content>More content here.</content>
  </entry>
</feed>
"""


class FakeResponse:
    """Minimal stand-in for urllib's HTTPResponse (context manager)."""

    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _urlopen_for(mapping):
    """Build a fake urlopen: url -> bytes, or an exception to raise."""

    def fake(request, timeout=None):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        result = mapping[url]
        if isinstance(result, Exception):
            raise result
        return FakeResponse(result)

    return fake


# ---------------------------------------------------------------- parsing


def test_parse_rss_items():
    entries = parse_feed(RSS_SAMPLE, "Example Blog")
    assert len(entries) == 3
    first = entries[0]
    assert first.title == "Python 3.14 released"
    assert first.link == "https://example.com/py314"
    assert first.guid == "https://example.com/py314"
    assert first.published == "Fri, 05 Dec 2026 10:00:00 GMT"
    assert first.feed == "Example Blog"


def test_parse_rss_missing_fields_default():
    entries = parse_feed(RSS_SAMPLE, "Example Blog")
    undated = entries[2]
    assert undated.title == "Undated note"
    assert undated.guid == ""
    assert undated.published == ""
    assert undated.identity == "https://example.com/note"


def test_parse_atom_entries_and_alternate_link():
    entries = parse_feed(ATOM_SAMPLE, "Atom Blog")
    assert len(entries) == 2
    first = entries[0]
    assert first.title == "Atom post about Go"
    assert first.link == "https://atom.example/go"  # alternate wins over self
    assert first.guid == "urn:atom:go-1"
    assert first.summary == "Go 1.25 notes."
    second = entries[1]
    assert second.link == "https://atom.example/second"
    assert second.published == "2026-12-03T09:00:00Z"
    assert second.summary == "More content here."


def test_parse_malformed_xml_raises():
    with pytest.raises(ValueError, match="malformed XML"):
        parse_feed(b"<rss><channel><item>", "Bad")


def test_parse_unsupported_root_raises():
    with pytest.raises(ValueError, match="unsupported feed format"):
        parse_feed(b"<html><body>not a feed</body></html>", "Bad")


def test_entry_identity_prefers_guid():
    assert Entry("F", "T", "https://x/y", guid="g1").identity == "g1"
    assert Entry("F", "T", "https://x/y").identity == "https://x/y"


def test_published_dt_sorting_handles_undated():
    dated = Entry("F", "T", "l", published="Fri, 05 Dec 2026 10:00:00 GMT")
    undated = Entry("F", "T", "l2")
    assert dated.published_dt() > undated.published_dt()
    assert Entry("F", "T", "l3", published="garbage").published_dt() == undated.published_dt()


def test_strip_html():
    assert strip_html("<p>Hello <b>world</b></p>") == "Hello world"


# ---------------------------------------------------------------- filtering


def _entries():
    return parse_feed(RSS_SAMPLE, "Example Blog") + parse_feed(ATOM_SAMPLE, "Atom Blog")


def test_filter_by_feed_name_case_insensitive():
    result = filter_entries(_entries(), feed_name="atom blog")
    assert len(result) == 2
    assert all(e.feed == "Atom Blog" for e in result)


def test_filter_by_keyword_title_and_summary():
    assert len(filter_entries(_entries(), keyword="python")) == 1
    assert len(filter_entries(_entries(), keyword="GO")) == 1
    assert len(filter_entries(_entries(), keyword="content")) == 1
    assert filter_entries(_entries(), keyword="zzz") == []


def test_filter_unread_only():
    entries = _entries()
    read = {entries[0].identity}
    result = filter_entries(entries, unread_only=True, read=read)
    assert len(result) == len(entries) - 1
    assert all(e.identity != entries[0].identity for e in result)


def test_sort_newest_first_and_oldest():
    entries = _entries()
    newest = filter_entries(entries, sort="newest")
    assert newest[0].title == "Python 3.14 released"
    assert newest[-1].title == "Undated note"
    oldest = filter_entries(entries, sort="oldest")
    assert oldest[0].title == "Undated note"
    assert oldest[-1].title == "Python 3.14 released"


def test_limit_applies_after_sort():
    result = filter_entries(_entries(), limit=2)
    assert len(result) == 2
    assert result[0].title == "Python 3.14 released"


# ---------------------------------------------------------------- fetching


def test_fetch_all_merges_and_reports_errors(monkeypatch):
    store = Store(path=__import__("pathlib").Path("/tmp/nope.json"))
    store.feeds = [
        Feed("Good", "https://example.com/rss"),
        Feed("Down", "https://down.example/rss"),
        Feed("Broken", "https://broken.example/rss"),
    ]
    mapping = {
        "https://example.com/rss": RSS_SAMPLE,
        "https://down.example/rss": urllib.error.URLError("no route to host"),
        "https://broken.example/rss": b"<rss><oops>",
    }
    monkeypatch.setattr(
        "feedread.core.urllib.request.urlopen", _urlopen_for(mapping)
    )
    entries, errors = fetch_all(store)
    assert len(entries) == 3  # only the good feed's items
    assert len(errors) == 2
    assert any("Down" in e for e in errors)
    assert any("Broken" in e for e in errors)


# ---------------------------------------------------------------- store


def test_store_round_trip(tmp_path):
    path = tmp_path / "feeds.json"
    store = Store(path=path)
    store.feeds = [Feed("Blog", "https://example.com/rss")]
    store.read = {"guid-1"}
    store.save()
    loaded = Store.load(path)
    assert loaded.feeds == [Feed("Blog", "https://example.com/rss")]
    assert loaded.read == {"guid-1"}


def test_store_load_missing_and_corrupt(tmp_path):
    assert Store.load(tmp_path / "missing.json").feeds == []
    corrupt = tmp_path / "bad.json"
    corrupt.write_text("{not json", encoding="utf-8")
    assert Store.load(corrupt).feeds == []


def test_store_find_feed_case_insensitive(tmp_path):
    store = Store(path=tmp_path / "f.json")
    store.feeds = [Feed("My Blog", "https://example.com/rss")]
    assert store.find_feed("my blog").url == "https://example.com/rss"
    assert store.find_feed("other") is None


# ---------------------------------------------------------------- CLI


def _seed_db(tmp_path):
    path = tmp_path / "feeds.json"
    data = {
        "feeds": [
            {"name": "Example Blog", "url": "https://example.com/rss"},
            {"name": "Atom Blog", "url": "https://atom.example/feed"},
        ],
        "read": [],
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _mock_feeds(monkeypatch):
    mapping = {
        "https://example.com/rss": RSS_SAMPLE,
        "https://atom.example/feed": ATOM_SAMPLE,
    }
    monkeypatch.setattr(
        "feedread.core.urllib.request.urlopen", _urlopen_for(mapping)
    )


def test_cli_list_text_output(tmp_path, monkeypatch, capsys):
    _mock_feeds(monkeypatch)
    assert main(["--db", str(_seed_db(tmp_path)), "list", "--limit", "2"]) == 0
    out = capsys.readouterr().out
    assert "Python 3.14 released" in out
    assert "https://example.com/py314" in out
    assert "[*]" in out  # unread marker


def test_cli_list_json_output(tmp_path, monkeypatch, capsys):
    _mock_feeds(monkeypatch)
    assert main(["--db", str(_seed_db(tmp_path)), "list", "--json", "--limit", "1"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload) == 1
    assert payload[0]["title"] == "Python 3.14 released"
    assert payload[0]["read"] is False
    assert payload[0]["feed"] == "Example Blog"


def test_cli_list_keyword_and_feed_filters(tmp_path, monkeypatch, capsys):
    _mock_feeds(monkeypatch)
    db = str(_seed_db(tmp_path))
    assert main(["--db", db, "list", "--feed", "Atom Blog", "--keyword", "go"]) == 0
    out = capsys.readouterr().out
    assert "Atom post about Go" in out
    assert "Python 3.14" not in out


def test_cli_list_unread_after_mark_read(tmp_path, monkeypatch, capsys):
    _mock_feeds(monkeypatch)
    db = str(_seed_db(tmp_path))
    assert main(["--db", db, "mark-read", "https://example.com/py314"]) == 0
    capsys.readouterr()  # discard the "marked read" confirmation line
    assert main(["--db", db, "list", "--unread"]) == 0
    out = capsys.readouterr().out
    assert "Python 3.14 released" not in out
    assert "Old post about Rust" in out


def test_cli_mark_read_unknown_identifier(tmp_path, monkeypatch):
    _mock_feeds(monkeypatch)
    assert main(["--db", str(_seed_db(tmp_path)), "mark-read", "nope"]) == 1


def test_cli_mark_all_read(tmp_path, monkeypatch, capsys):
    _mock_feeds(monkeypatch)
    db = str(_seed_db(tmp_path))
    assert main(["--db", db, "mark-all-read"]) == 0
    assert "marked 5 entries read" in capsys.readouterr().out
    # Second run: everything already read, count is 0
    assert main(["--db", db, "mark-all-read"]) == 0
    assert "marked 0 entries read" in capsys.readouterr().out


def test_cli_add_remove_feeds(tmp_path, capsys):
    db = str(tmp_path / "feeds.json")
    assert main(["--db", db, "add", "Blog", "https://example.com/rss"]) == 0
    assert "subscribed" in capsys.readouterr().out
    assert main(["--db", db, "add", "Blog", "https://example.com/rss"]) == 1  # dup name
    assert main(["--db", db, "add", "Other", "https://example.com/rss"]) == 1  # dup url
    assert main(["--db", db, "feeds"]) == 0
    assert "Blog" in capsys.readouterr().out
    assert main(["--db", db, "remove", "Blog"]) == 0
    assert main(["--db", db, "remove", "Blog"]) == 1  # already gone
    assert main(["--db", db, "feeds"]) == 1  # empty


def test_cli_list_no_subscriptions(tmp_path):
    assert main(["--db", str(tmp_path / "empty.json"), "list"]) == 1


def test_cli_list_all_feeds_down(tmp_path, monkeypatch, capsys):
    db = str(_seed_db(tmp_path))
    monkeypatch.setattr(
        "feedread.core.urllib.request.urlopen",
        _urlopen_for(
            {
                "https://example.com/rss": urllib.error.URLError("down"),
                "https://atom.example/feed": urllib.error.URLError("down"),
            }
        ),
    )
    assert main(["--db", db, "list"]) == 1
    assert "all feeds failed" in capsys.readouterr().err


def test_cli_list_unknown_feed_name(tmp_path, monkeypatch):
    _mock_feeds(monkeypatch)
    assert main(["--db", str(_seed_db(tmp_path)), "list", "--feed", "Nope"]) == 1


def test_cli_no_subcommand_returns_usage_code():
    assert main([]) == 2


def test_cli_bad_args_exit_2():
    with pytest.raises(SystemExit) as exc:
        main(["list", "--sort", "sideways"])
    assert exc.value.code == 2
