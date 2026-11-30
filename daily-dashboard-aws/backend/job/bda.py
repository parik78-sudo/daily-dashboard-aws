"""Fetches the BDA auction pages as plain text for Claude to read."""
import html
import re
import urllib.request

DEFAULT_URLS = [
    "https://bdakarnataka.in/e-auction",
    "https://biddingpulse.com/",
    "https://bdasites.in/docs/nadaprabhu-kempegowda-layout/",
]


def page_text(raw_html, limit=20000):
    text = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", raw_html)
    text = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d)>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" *\n[\s]*", "\n", text)
    return text.strip()[:limit]


def fetch_pages(urls):
    pages, errors = [], []
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (daily-dashboard)"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read(2_000_000).decode(resp.headers.get_content_charset() or "utf-8", errors="replace")
            pages.append({"url": url, "text": page_text(raw)})
        except Exception as e:
            errors.append(f"{url}: {e}"[:200])
    return pages, errors
