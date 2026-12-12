#!/usr/bin/env python3
"""Bouwt een gefilterde FD-feed met een archief van 30 dagen.

De bronfeed toont alleen de nieuwste artikelen (een venster van ongeveer een
halve dag). Dit script bewaart elk artikel dat het tegenkomt in archive.json en
bouwt de feed op uit het hele archief, zodat de feed ook na weken niet lezen
nog alles bevat wat er in de tussentijd verscheen.

GitHub start de geplande run vaak maar twee keer per dag, en op werkdagen is
dat te weinig voor het venster van de bronfeed. Daarom haalt het script ook de
feeds op die de FD-buffer (een Cloudflare Worker, zie worker/) elk half uur
bewaart. Zonder FD_BUFFER_URL werkt het script zoals voorheen.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen, Request

FD_RSS = "https://fd.nl/laatste-nieuws?rss="
OUTPUT = Path("feed.xml")
ARCHIVE_FILE = Path("archive.json")

# Hoelang een artikel in de feed blijft, gerekend vanaf het moment dat dit
# script het voor het eerst zag.
FEED_DAYS = 30

SECTIONS = {
    "economie",
    "politiek",
    "bedrijfsleven",
    "samenleving",
    "tech-en-innovatie",
}

# Podcasts en andere items die niet in de feed horen. Er wordt gezocht in de
# titel en de beschrijving, zonder op hoofdletters te letten. FD schrijft de
# intro van een podcast niet altijd hetzelfde ("Vandaag in Dagkoers:",
# "Vandaag in de Dagkoers:", "In deze Dagkoers:"), dus we matchen ruim.
EXCLUDE_PATTERNS = [
    r"\bdagkoers\b",                      # dagelijkse FD-podcast
    r"\bin deze aflevering\b",            # o.a. podcast Toegevoegde Waarde
    r"\btoegevoegde waarde\b",            # wekelijkse FD-podcast
    r"^luisterverhaal\b",                  # voorgelezen artikel (audio)
    r"\bluister nu naar\b",               # aankondiging van podcastafleveringen
    r"^personalia\b",
]
EXCLUDE_RE = re.compile("|".join(EXCLUDE_PATTERNS), re.IGNORECASE | re.MULTILINE)


# De FD-buffer (worker/fd-buffer.js). Beide als geheim in GitHub ingesteld.
BUFFER_URL = os.environ.get("FD_BUFFER_URL", "").rstrip("/")
BUFFER_TOKEN = os.environ.get("FD_BUFFER_TOKEN", "")

# Hoeveel eerder dan de vorige run we nog bufferfeeds ophalen, voor de zekerheid.
BUFFER_MARGE = timedelta(hours=2)


def fetch_source() -> bytes:
    req = Request(FD_RSS, headers={"User-Agent": "FD-RSS-Filter/1.0"})
    with urlopen(req, timeout=15) as resp:
        return resp.read()


def _buffer_get(path: str) -> bytes:
    url = f"{BUFFER_URL}{path}?token={quote(BUFFER_TOKEN)}"
    req = Request(url, headers={"User-Agent": "FD-RSS-Filter/1.0"})
    with urlopen(req, timeout=15) as resp:
        return resp.read()


def fetch_buffer(since: datetime | None) -> list[tuple[datetime, bytes]]:
    """Bufferfeeds sinds `since` (alle als None), oudste eerst.

    Een fout in de buffer is nooit fataal: dan blijft alleen de bronfeed over.
    """
    if not BUFFER_URL:
        return []
    try:
        keys = json.loads(_buffer_get("/snapshots"))
    except (urllib.error.URLError, OSError, TimeoutError, ValueError) as e:
        print(f"FD-buffer niet bereikbaar: {e}", file=sys.stderr)
        return []
    snapshots = []
    for key in keys:
        try:
            when = datetime.fromisoformat(key.removeprefix("snap:").replace("Z", "+00:00"))
        except ValueError:
            continue
        if since is not None and when < since:
            continue
        try:
            snapshots.append((when, _buffer_get("/snapshot/" + quote(key, safe=""))))
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            print(f"Bufferfeed {key} niet op te halen: {e}", file=sys.stderr)
    snapshots.sort(key=lambda s: s[0])
    return snapshots


def section_from_url(url: str) -> str | None:
    parts = url.split("/")
    if len(parts) >= 4:
        return parts[3]
    return None


def article_id(url: str) -> str:
    """Stabiele sleutel: het FD-artikelnummer uit de URL.

    De sectie en de slug kunnen veranderen, het nummer niet.
    """
    parts = url.split("/")
    if len(parts) >= 5 and parts[4].isdigit():
        return parts[4]
    return url


def should_exclude(title: str, description: str) -> bool:
    return bool(EXCLUDE_RE.search(f"{title}\n{description}"))


def keep(link: str, title: str, description: str) -> bool:
    return (
        section_from_url(link) in SECTIONS
        and not should_exclude(title, description)
    )


def load_archive() -> dict:
    if not ARCHIVE_FILE.exists():
        return {}
    try:
        return json.loads(ARCHIVE_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def save_archive(archive: dict) -> None:
    ARCHIVE_FILE.write_text(
        json.dumps(archive, indent=1, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )


def _parse(rfc_date: str) -> datetime | None:
    try:
        dt = parsedate_to_datetime(rfc_date)
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def is_recent(rfc_date: str, cutoff: datetime) -> bool:
    """Onparseerbare datum telt als recent, zodat we niets per ongeluk wissen."""
    dt = _parse(rfc_date)
    return True if dt is None else dt >= cutoff


def _sort_key(rfc_date: str) -> datetime:
    dt = _parse(rfc_date)
    return dt or datetime.min.replace(tzinfo=timezone.utc)


def build_item(entry: dict) -> ET.Element:
    item = ET.Element("item")
    ET.SubElement(item, "title").text = entry["title"]
    ET.SubElement(item, "link").text = entry["link"]
    ET.SubElement(item, "description").text = entry["description"]
    if entry.get("enclosure"):
        ET.SubElement(item, "enclosure", entry["enclosure"])
    ET.SubElement(item, "pubDate").text = entry["pubDate"]
    # De guid blijft de artikel-URL, net als in de bronfeed: zo herkent de
    # RSS-reader artikelen die hij al heeft en komen ze niet opnieuw binnen.
    ET.SubElement(item, "guid").text = entry["link"]
    return item


def add_items(archive: dict, channel: ET.Element, seen: datetime) -> int:
    """Neemt de items van één feed op in het archief; geeft het aantal nieuwe."""
    seen_str = format_datetime(seen)
    n_new = 0
    for item in channel.findall("item"):
        link = item.findtext("link", "")
        title = item.findtext("title", "")
        description = item.findtext("description", "")
        if not keep(link, title, description):
            continue

        enclosure = item.find("enclosure")
        fields = {
            "title": title,
            "link": link,
            "description": description,
            "enclosure": dict(enclosure.attrib) if enclosure is not None else None,
        }

        key = article_id(link)
        entry = archive.get(key)
        if entry is None:
            n_new += 1
            archive[key] = {
                **fields,
                "pubDate": item.findtext("pubDate", seen_str),
                "first_seen": seen_str,
                "last_seen": seen_str,
            }
        else:
            # Titel en tekst mogen bijwerken, pubDate en first_seen niet: het
            # artikel mag niet opnieuw als nieuw binnenkomen bij de lezer.
            entry.update(fields)
            if _sort_key(entry["last_seen"]) < seen:
                entry["last_seen"] = seen_str
    return n_new


def last_run(archive: dict) -> datetime | None:
    if not archive:
        return None
    return max(_sort_key(v["last_seen"]) for v in archive.values())


def main() -> int:
    archive = load_archive()
    now = datetime.now(timezone.utc)

    since = last_run(archive)
    if since is not None:
        since -= BUFFER_MARGE
    feeds = []
    for when, raw in fetch_buffer(since):
        try:
            feeds.append((when, ET.fromstring(raw)))
        except ET.ParseError as e:
            print(f"Bufferfeed van {when} onleesbaar: {e}", file=sys.stderr)
    n_buffer = len(feeds)

    try:
        feeds.append((now, ET.fromstring(fetch_source())))
    except (urllib.error.URLError, OSError, TimeoutError, ET.ParseError) as e:
        print(f"Bronfeed niet op te halen: {e}", file=sys.stderr)

    if not feeds:
        # Niets wegschrijven: feed.xml en archive.json blijven staan zoals ze
        # waren, dus de feed verliest geen artikelen door een mislukte run.
        return 1

    n_new = 0
    for when, feed in feeds:
        n_new += add_items(archive, feed.find("channel"), when)
    # De nieuwste feed is het sjabloon voor de uitvoer.
    root = feeds[-1][1]
    channel = root.find("channel")

    cutoff = now - timedelta(days=FEED_DAYS)
    archive = {
        k: v
        for k, v in archive.items()
        if is_recent(v["first_seen"], cutoff)
        and keep(v["link"], v["title"], v["description"])
    }
    save_archive(archive)

    for item in channel.findall("item"):
        channel.remove(item)
    channel.find("title").text = "FD – Selectie"
    channel.find("description").text = (
        "Gefilterd op: " + ", ".join(sorted(SECTIONS))
    )
    for _, entry in sorted(
        archive.items(), key=lambda kv: _sort_key(kv[1]["pubDate"]), reverse=True
    ):
        channel.append(build_item(entry))

    ET.indent(root, space="  ")
    xml = ET.tostring(root, encoding="unicode", xml_declaration=True)
    OUTPUT.write_text(xml, encoding="utf-8")
    print(
        f"{len(archive)} artikelen in de feed "
        f"({n_new} nieuw, archief van {FEED_DAYS} dagen, "
        f"{n_buffer} feeds uit de buffer)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
