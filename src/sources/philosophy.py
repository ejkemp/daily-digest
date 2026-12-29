"""WordPress posts since the previous digest's scrape, per source."""

import datetime as dt
import json
import re
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

import feedparser
import requests

from ..common import DATA_DIR, DIGESTS_DIR, DOCS_DIR, USER_AGENT
from ..extract import fetch_article_text, html_to_text

FEEDS = {
    "dailynous": "https://dailynous.com/feed/",
    "leiterreports": "https://leiterreports.com/feed/",
}


def previous_cutoff(source: str, until: dt.datetime) -> dt.datetime:
    # A rerun replaces today's edition, so rebuild its entire window.
    today = until.astimezone().date().isoformat()
    previous = max((p.stem for p in DIGESTS_DIR.glob("????-??-??.md")
                    if p.stem < today), default=None)
    path = DATA_DIR / f"{previous}.json"
    if previous and path.exists():
        data = json.loads(path.read_text())
        result = data["sources"].get(source, {})
        # Carry the old boundary forward through consecutive feed failures.
        return dt.datetime.fromisoformat(result.get("retry_since", data["generated_at"]))
    # Fresh checkout without the runner's private scrape history.
    atom = DOCS_DIR / "feed.xml"
    if previous and atom.exists():
        updated = ElementTree.parse(atom).findtext("{http://www.w3.org/2005/Atom}updated")
        if updated:
            stamp = dt.datetime.fromisoformat(updated)
            if stamp.astimezone().date().isoformat() == previous:
                return stamp
    if previous:
        return dt.datetime.combine(dt.date.fromisoformat(previous), dt.time(6, 30)).astimezone()
    return until - dt.timedelta(days=1)


def fetch(config: dict, source: str, since: dt.datetime, until: dt.datetime) -> list[dict]:
    settings = config.get("content", {})
    timeout = settings.get("fetch_timeout_seconds", 15)
    limit = settings.get("max_chars", 4000)
    items = {}
    page = 1
    while True:
        response = requests.get(
            FEEDS[source], params={"paged": page} if page > 1 else {},
            headers={"User-Agent": USER_AGENT}, timeout=timeout,
        )
        if page > 1 and response.status_code == 404:
            break
        response.raise_for_status()
        feed = feedparser.parse(response.content)
        if feed.bozo or not feed.version:
            raise ValueError(f"Invalid {source} feed: {feed.get('bozo_exception')}")
        if not feed.entries:
            break
        reached_cutoff = False
        for entry in feed.entries:
            published = parsedate_to_datetime(entry.published)
            if published.tzinfo is None:
                raise ValueError("Missing publication timezone")
            reached_cutoff |= published <= since
            if not since < published <= until or entry.link in items:
                continue
            # Daily Nous announces additions to its Heap of Links as "Mini-Heap".
            if source == "dailynous" and re.match(
                r"^(?:mini[-–—\s]+heap|link[-\s]+heap|heap of links)\b", entry.title, re.I
            ):
                continue
            body = entry.get("content", [{}])[0].get("value")
            text = html_to_text(body, limit) if body else fetch_article_text(entry.link, limit, timeout)
            items[entry.link] = {
                "source": source, "title": entry.title, "url": entry.link,
                "published": published.astimezone(dt.UTC).isoformat(),
                "content": text or html_to_text(entry.get("summary", ""), limit) or None,
            }
        if reached_cutoff:
            break
        oldest = min(entry.published_parsed for entry in feed.entries)
        if page > 1 and oldest >= last_oldest:
            raise RuntimeError(f"{source} pagination stopped advancing")
        last_oldest = oldest
        page += 1
    return sorted(items.values(), key=lambda item: item["published"])
