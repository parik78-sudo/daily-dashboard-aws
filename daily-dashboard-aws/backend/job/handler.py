"""The summary job. Runs daily from EventBridge Scheduler and on demand from the Refresh buttons.

Event: {"panels": ["gmail", "stocks", "signals", "bda", "jobs"]}  (missing/empty = all panels)
"""
import os
import traceback

from common import secrets, store
from job import bda, claude, mail_fetch, stocks


def _api_key():
    key = secrets.get("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError("Set ANTHROPIC_API_KEY in the app secret")
    return key


def _gmail_login():
    address, password = secrets.get("GMAIL_ADDRESS"), secrets.get("GMAIL_APP_PASSWORD")
    if not address or not password:
        raise RuntimeError("Set GMAIL_ADDRESS and GMAIL_APP_PASSWORD in the app secret")
    return address, password


def run_gmail():
    address, password = _gmail_login()
    msgs = mail_fetch.fetch_recent(
        "gmail", address, password,
        hours=int(os.environ.get("MAIL_LOOKBACK_HOURS", "24")),
        max_messages=int(os.environ.get("MAIL_MAX_MESSAGES", "120")),
    )
    summary = claude.summarize_mail(_api_key(), msgs)
    important = summary.get("important") or []
    return {
        "account": address,
        "count": len(msgs),
        "important_count": len(important),
        "action_count": len(summary.get("action_items") or []),
        "phishing_count": sum(1 for i in important if i.get("tag") == "phishing"),
        "summary": summary,
    }


def run_stocks():
    doc = store.get_holdings_doc()
    return {"quotes": stocks.get_quotes(doc["items"]), "source": doc.get("source"), "uploaded_at": doc.get("uploaded_at")}


def run_signals():
    latest = store.get_panel("stocks")
    age = store.age_seconds(latest.get("updated_at"))
    quotes = latest.get("quotes") if age is not None and age < 6 * 3600 else None
    if quotes is None:
        quotes = stocks.get_quotes(store.get_holdings())
    max_pct = float(os.environ.get("MAX_POSITION_PCT", "20"))
    return {"max_position_pct": max_pct, "summary": claude.stock_signals(_api_key(), quotes, max_pct)}


def run_bda():
    urls = [u.strip() for u in os.environ.get("BDA_URLS", ",".join(bda.DEFAULT_URLS)).split(",") if u.strip()]
    pages, errors = bda.fetch_pages(urls)
    if not pages:
        raise RuntimeError("Couldn't open any BDA page: " + "; ".join(errors))
    summary = claude.bda_summary(_api_key(), pages)
    previous = (store.get_panel("bda").get("summary") or {}).get("auction") or {}
    current = summary.get("auction") or {}
    is_new = bool(current) and current.get("title") != previous.get("title")
    return {"summary": summary, "is_new": is_new, "sources": urls, "fetch_errors": errors}


def run_jobs():
    address, password = _gmail_login()
    emails = mail_fetch.fetch_recent(
        "gmail", address, password,
        hours=int(os.environ.get("JOB_LOOKBACK_HOURS", "48")),
        max_messages=10, body_chars=4000,
        from_filter="linkedin.com", with_job_links=True,
    )
    alerts = [m for m in emails if m.get("job_links") or "job" in m["subject"].lower()]
    result = claude.jobs_from_alerts(_api_key(), alerts, os.environ.get("JOB_PROFILE", ""))
    known_ids = {l["id"] for m in alerts for l in m.get("job_links", [])}
    jobs = []
    for j in result.get("jobs") or []:
        job_id = str(j.get("job_id") or "")
        j["url"] = f"https://www.linkedin.com/jobs/view/{job_id}/" if job_id in known_ids else None
        jobs.append(j)
    return {"alert_count": len(alerts), "jobs": jobs}


RUNNERS = {"gmail": run_gmail, "stocks": run_stocks, "signals": run_signals, "bda": run_bda, "jobs": run_jobs}


def run_panel(panel):
    store.update_panel(panel, status="running", started_at=store.now_iso(), error=None)
    try:
        result = RUNNERS[panel]()
        store.update_panel(panel, status="ok", error=None, updated_at=store.now_iso(), **result)
        return "ok"
    except Exception as e:
        traceback.print_exc()
        store.update_panel(panel, status="error", error=str(e)[:300], failed_at=store.now_iso())
        return "error"


def handler(event, context):
    wanted = set((event or {}).get("panels") or store.PANELS)
    return {p: run_panel(p) for p in store.PANELS if p in wanted}
