"""Read public article bodies from trusted news publishers only."""
import json
import logging
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

PUBLISHERS = {
    "www.indiatodayne.in", "www.indiatoday.in", "www.thehindu.com", "www.livemint.com", "techcrunch.com",
    "www.aajtak.in", "timesofindia.indiatimes.com", "www.hindustantimes.com",
    "www.amarujala.com", "zeenews.india.com", "www.moneycontrol.com",
    "www.thehindubusinessline.com", "www.ndtvprofit.com", "www.wired.com",
    "www.espncricinfo.com", "www.espn.com",
}


def extract_body(html: bytes) -> str:
    soup = BeautifulSoup(html, "lxml")
    candidates = []
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.get_text())
        except ValueError:
            continue
        nodes = data if isinstance(data, list) else [data]
        for obj in nodes:
            if not isinstance(obj, dict):
                continue
            if isinstance(obj.get("@graph"), list):
                nodes.extend(obj["@graph"])
            body = obj.get("articleBody")
            if isinstance(body, str):
                candidates.append(BeautifulSoup(body, "html.parser").get_text(" ", strip=True))
    for selector in ("amp-story-page", ".entry-content p", ".storyContent p",
                     '[itemprop="articleBody"] p', 'article p', '.storyDetails p'):
        parts = [tag.get_text(" ", strip=True) for tag in soup.select(selector)]
        if selector == "amp-story-page":
            parts = [part for part in parts if not part.startswith(("Related Stories", "Read More:"))]
        candidates.append(" ".join(dict.fromkeys(parts)).split("Related Stories")[0])
    return " ".join(max(candidates, key=len).split())


def read_article(url: str, fallback: str, redirects: int = 2) -> str:
    try:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc not in PUBLISHERS:
            return fallback
        with requests.get(url, timeout=(4, 10), stream=True, allow_redirects=False) as res:
            if res.is_redirect and redirects:
                return read_article(urljoin(url, res.headers["Location"]), fallback, redirects - 1)
            if res.status_code != 200 or "html" not in res.headers.get("Content-Type", ""):
                return fallback
            data = bytearray()
            for chunk in res.iter_content(65536):
                data.extend(chunk)
                if len(data) > 4_000_000:
                    return fallback
        return max(fallback, extract_body(bytes(data)), key=len)
    except (requests.RequestException, ValueError):
        logging.warning("Could not retrieve public article body")
        return fallback
