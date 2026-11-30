"""Read the last N hours of mail from Gmail / Yahoo over IMAP, read-only (nothing is marked read)."""
import email
import html
import imaplib
import re
from datetime import datetime, timedelta, timezone
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime

IMAP_HOSTS = {"gmail": "imap.gmail.com", "yahoo": "imap.mail.yahoo.com"}
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _decode(value):
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return str(value)


def _payload(part):
    data = part.get_payload(decode=True)
    if data is None:
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return data.decode(charset, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def _strip_html(text):
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return html.unescape(text)


JOB_LINK_RE = re.compile(r'<a[^>]+href="(https?://[^"]*linkedin\.com/(?:comm/)?jobs/view/(\d+)[^"]*)"[^>]*>(.*?)</a>', re.S | re.I)


def html_part(msg):
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_type() == "text/html":
            return _payload(part)
    return ""


def linkedin_job_links(msg):
    """[{id, text}] for each LinkedIn job link in an alert email, in order, de-duplicated."""
    seen, out = set(), []
    for _url, job_id, inner in JOB_LINK_RE.findall(html_part(msg)):
        text = re.sub(r"\s+", " ", _strip_html(inner)).strip()
        if job_id in seen or not text:
            continue
        seen.add(job_id)
        out.append({"id": job_id, "text": text[:120]})
    return out


def body_text(msg, limit=1200):
    text, html_part = "", None
    if msg.is_multipart():
        for part in msg.walk():
            if "attachment" in str(part.get("Content-Disposition") or ""):
                continue
            ctype = part.get_content_type()
            if ctype == "text/plain" and not text:
                text = _payload(part)
            elif ctype == "text/html" and html_part is None:
                html_part = _payload(part)
        if not text.strip() and html_part:
            text = _strip_html(html_part)
    else:
        text = _payload(msg)
        if msg.get_content_type() == "text/html":
            text = _strip_html(text)
    return re.sub(r"\s+", " ", text).strip()[:limit]


def fetch_recent(provider, address, password, hours=24, max_messages=120, body_chars=1200,
                 from_filter=None, with_job_links=False):
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    day = since - timedelta(days=1)  # IMAP SINCE is day-granular; filter precisely below
    since_str = f"{day.day:02d}-{_MONTHS[day.month - 1]}-{day.year}"

    conn = imaplib.IMAP4_SSL(IMAP_HOSTS[provider], timeout=30)
    try:
        conn.login(address, password.replace(" ", ""))
        conn.select("INBOX", readonly=True)
        criteria = ["SINCE", since_str] + (["FROM", f'"{from_filter}"'] if from_filter else [])
        typ, data = conn.search(None, *criteria)
        if typ != "OK":
            raise RuntimeError(f"IMAP search failed: {typ}")
        results = []
        for msg_id in reversed(data[0].split()):  # newest first
            typ, msg_data = conn.fetch(msg_id, "(BODY.PEEK[])")
            if typ != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                continue
            msg = email.message_from_bytes(msg_data[0][1])
            try:
                dt = parsedate_to_datetime(msg.get("Date"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
            except Exception:
                dt = None
            if dt and dt < since:
                continue
            item = {
                "from": _decode(msg.get("From")),
                "subject": _decode(msg.get("Subject")) or "(no subject)",
                "date": dt.isoformat() if dt else "",
                "body": body_text(msg, body_chars),
            }
            if with_job_links:
                item["job_links"] = linkedin_job_links(msg)
            results.append(item)
            if len(results) >= max_messages:
                break
        return results
    finally:
        try:
            conn.logout()
        except Exception:
            pass
