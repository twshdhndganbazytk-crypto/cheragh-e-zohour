import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CFG = json.loads((ROOT / "config/sources.json").read_text(encoding="utf-8"))
STATE = ROOT / "state/published.json"
TOKEN = os.getenv("EITAAYAR_TOKEN", "").strip()
CHAT = os.getenv("EITAAYAR_CHANNEL_ID", "").strip() or "11352872"
CHANNEL_URL = "https://eitaa.com/zohoremamzman313"
return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()
DRY = os.getenv("DRY_RUN", "true").lower() in ("1", "true", "yes")
LIMIT = max(1, min(int(os.getenv("MAX_POSTS_PER_RUN", "2")), 5))


def clean(value):
    return re.sub(r"\\s+", " ", unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()


def get(item, tag):
    return (
        item.findtext(tag)
        or item.findtext("{http://www.w3.org/2005/Atom}" + tag)
        or ""
    )


def parse_date(raw):
    try:
        try:
            result = parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            result = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if result.tzinfo is None:
            result = result.replace(tzinfo=timezone.utc)
        return result.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def build_post(title, summary, source_name):
    parts = ["🔔 " + title]
    if summary:
        parts.extend(["", summary[:650]])
    parts.extend(["", "منبع: " + source_name, "", FOOTER, CHANNEL_URL])
    return "\n".join(parts)


def main():
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"published": []}
    known = set(state.get("published", []))
    candidates = []
    now = datetime.now(timezone.utc)

    for source in CFG.get("sources", []):
        if not source.get("enabled"):
            continue
        request = urllib.request.Request(
            source["url"], headers={"User-Agent": "Cheragh-e-Zohour/1.1"}
        )
        with urllib.request.urlopen(request, timeout=25) as response:
            root = ET.fromstring(response.read())

        channel = root.find("channel")
        items = (
            channel.findall("item")
            if channel is not None
            else root.findall("{http://www.w3.org/2005/Atom}entry")
        )

        for item in items:
            title = clean(get(item, "title"))
            summary = clean(
                get(item, "description") or get(item, "summary") or get(item, "content")
            )
            link = get(item, "link").strip()
            if not link:
                atom_link = item.find("{http://www.w3.org/2005/Atom}link")
                link = atom_link.attrib.get("href", "") if atom_link is not None else ""

            parsed = urllib.parse.urlparse(link)
            allowed_hosts = set(source.get("allowed_hosts", []))
            if (
                not title
                or len(title) < int(CFG.get("min_title_chars", 12))
                or parsed.scheme != "https"
                or parsed.hostname not in allowed_hosts
            ):
                continue

            raw_date = get(item, "pubDate") or get(item, "published") or get(item, "updated")
            published_at = parse_date(raw_date)
            if published_at is None:
                continue
            age_seconds = (now - published_at).total_seconds()
            if age_seconds < -3600 or age_seconds > int(CFG.get("max_age_hours", 72)) * 3600:
                continue

            key = hashlib.sha256((source["name"] + "|" + link).encode()).hexdigest()
            if key in known:
                continue

            matches = [
                word for word in CFG.get("importance_keywords", [])
                if word in title + " " + summary
            ]
            if not matches:
                continue
            candidates.append((published_at, len(matches), source, title, summary, key))

    candidates.sort(key=lambda item: (item[1], item[0]), reverse=True)
    if not candidates:
        print("No new high-importance items; nothing published.")
        return

    for published_at, score, source, title, summary, key in candidates[:LIMIT]:
        message = build_post(title, summary, source["name"])
        print("Candidate:", title, "importance:", score)
        if DRY:
            print("DRY RUN: not sent and not recorded as published.")
            continue

        if not TOKEN:
            raise RuntimeError("Missing EITAAYAR_TOKEN secret")
        if not CHAT:
            raise RuntimeError("Missing EITAAYAR_CHANNEL_ID variable")

        endpoint = (
            "https://eitaayar.ir/api/"
            + urllib.parse.quote(TOKEN, safe="")
            + "/sendMessage"
        )
        payload = urllib.parse.urlencode({"chat_id": CHAT, "text": message}).encode()
        request = urllib.request.Request(
            endpoint,
            data=payload,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.loads(response.read().decode("utf-8"))

        if not result.get("ok"):
            raise RuntimeError("Eitaayar rejected sendMessage; token or channel access may be invalid")

        state.setdefault("published", []).append(key)
        state["published"] = state["published"][-5000:]
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print("Published. message_id:", result.get("result", {}).get("message_id"))
        time.sleep(2)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("ERROR:", type(error).__name__, str(error), file=sys.stderr)
        sys.exit(1)
