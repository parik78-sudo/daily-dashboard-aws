import email
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

import pytest

from job import bda, claude, handler as job, mail_fetch, stocks


def test_extract_json_tolerates_prose():
    assert claude.extract_json('Here you go:\n{"a": 1, "b": [2]}\nThanks') == {"a": 1, "b": [2]}
    with pytest.raises(ValueError):
        claude.extract_json("no json here")


def test_body_text_prefers_plain_and_strips_html():
    m = EmailMessage()
    m.set_content("plain   text")
    m.add_alternative("<p>html</p>", subtype="html")
    assert mail_fetch.body_text(email.message_from_bytes(m.as_bytes())) == "plain text"


def test_linkedin_job_links_are_extracted_once_each():
    m = EmailMessage()
    m.set_content("plain")
    m.add_alternative(
        '<a href="https://www.linkedin.com/comm/jobs/view/123?trk=x">Senior <b>PM</b></a>'
        '<a href="https://www.linkedin.com/comm/jobs/view/123?trk=y">Senior PM</a>'
        '<a href="https://www.linkedin.com/comm/jobs/view/456">Data Lead</a>', subtype="html")
    links = mail_fetch.linkedin_job_links(email.message_from_bytes(m.as_bytes()))
    assert links == [{"id": "123", "text": "Senior PM"}, {"id": "456", "text": "Data Lead"}]


def fake_chart(closes, price):
    return {"meta": {"regularMarketPrice": price, "currency": "INR", "longName": "Test Ltd",
                     "fiftyTwoWeekLow": 80, "fiftyTwoWeekHigh": 130},
            "indicators": {"quote": [{"close": closes}]}}


def test_quotes_compute_change_pl_weight_and_averages(monkeypatch):
    closes = [100.0] * 199 + [105.0, 110.0]
    monkeypatch.setattr(stocks, "fetch_chart", lambda s: fake_chart(closes, 110.0))
    a, b = stocks.get_quotes([{"symbol": "A.NS", "shares": 10, "avg_cost": 100}, {"symbol": "B.NS", "shares": 30, "avg_cost": 120}])
    assert a["change_pct"] == pytest.approx(4.76, abs=0.01) and a["day_change"] == 50.0
    assert a["value"] == 1100.0 and a["pl"] == 100.0 and a["pl_pct"] == 10.0
    assert a["weight_pct"] == 25.0 and b["weight_pct"] == 75.0
    assert a["dma_200"] is not None and len(a["history"]) == 30


def test_quote_errors_are_reported(monkeypatch):
    def boom(s):
        raise RuntimeError("no data for symbol")
    monkeypatch.setattr(stocks, "fetch_chart", boom)
    assert stocks.get_quote({"symbol": "NOPE"})["error"] == "no data for symbol"


def test_page_text_strips_scripts_and_tags():
    assert bda.page_text("<script>x()</script><p>Auction&nbsp;opens</p><div>8 Dec</div>") == "Auction\xa0opens\n8 Dec"


@pytest.fixture
def secrets_ok(monkeypatch):
    monkeypatch.setattr(job.secrets, "get", lambda name, default=None: "x")


def test_gmail_panel_counts(fake_store, secrets_ok, monkeypatch):
    monkeypatch.setattr(job.mail_fetch, "fetch_recent", lambda *a, **k: [{"from": "a", "subject": "s", "date": "", "body": "b"}])
    monkeypatch.setattr(job.claude, "summarize_mail", lambda key, msgs: {
        "headline": "h", "important": [{"tag": "phishing"}, {"tag": "work"}], "action_items": ["x"]})
    assert job.handler({"panels": ["gmail"]}, None) == {"gmail": "ok"}
    saved = fake_store["panels/gmail.json"]
    assert (saved["count"], saved["important_count"], saved["action_count"], saved["phishing_count"]) == (1, 2, 1, 1)


def test_signals_reuse_fresh_stock_prices(fake_store, secrets_ok, monkeypatch):
    fake_store["panels/stocks.json"] = {"updated_at": datetime.now(timezone.utc).isoformat(), "quotes": [{"symbol": "A"}]}
    monkeypatch.setattr(job.stocks, "get_quotes", lambda h: pytest.fail("should reuse stored prices"))
    seen = {}
    monkeypatch.setattr(job.claude, "stock_signals", lambda key, quotes, pct: seen.update(q=quotes, pct=pct) or {"items": []})
    assert job.handler({"panels": ["signals"]}, None) == {"signals": "ok"}
    assert seen == {"q": [{"symbol": "A"}], "pct": 20.0}


def test_signals_refetch_stale_prices(fake_store, secrets_ok, monkeypatch):
    old = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    fake_store["panels/stocks.json"] = {"updated_at": old, "quotes": [{"symbol": "OLD"}]}
    monkeypatch.setattr(job.stocks, "get_quotes", lambda h: [{"symbol": "NEW"}])
    monkeypatch.setattr(job.claude, "stock_signals", lambda key, quotes, pct: {"items": quotes})
    job.handler({"panels": ["signals"]}, None)
    assert fake_store["panels/signals.json"]["summary"]["items"] == [{"symbol": "NEW"}]


def test_bda_marks_new_auction(fake_store, secrets_ok, monkeypatch):
    fake_store["panels/bda.json"] = {"summary": {"auction": {"title": "Old auction"}}}
    monkeypatch.setattr(job.bda, "fetch_pages", lambda urls: ([{"url": "u", "text": "t"}], []))
    monkeypatch.setattr(job.claude, "bda_summary", lambda key, pages: {"auction": {"title": "Corner sites Dec"}, "layouts": []})
    job.handler({"panels": ["bda"]}, None)
    assert fake_store["panels/bda.json"]["is_new"] is True


def test_bda_fails_clearly_when_pages_unreachable(fake_store, secrets_ok, monkeypatch):
    monkeypatch.setattr(job.bda, "fetch_pages", lambda urls: ([], ["u: timeout"]))
    assert job.handler({"panels": ["bda"]}, None) == {"bda": "error"}
    assert "Couldn't open any BDA page" in fake_store["panels/bda.json"]["error"]


def test_jobs_only_link_ids_seen_in_email(fake_store, secrets_ok, monkeypatch):
    monkeypatch.setattr(job.mail_fetch, "fetch_recent", lambda *a, **k: [
        {"subject": "8 new jobs", "date": "", "body": "b", "job_links": [{"id": "123", "text": "PM"}]}])
    monkeypatch.setattr(job.claude, "jobs_from_alerts", lambda key, emails, profile: {"jobs": [
        {"job_id": "123", "title": "PM"}, {"job_id": "999", "title": "Made up"}]})
    job.handler({"panels": ["jobs"]}, None)
    jobs = fake_store["panels/jobs.json"]["jobs"]
    assert jobs[0]["url"] == "https://www.linkedin.com/jobs/view/123/" and jobs[1]["url"] is None


def test_error_keeps_last_result(fake_store, monkeypatch):
    fake_store["panels/gmail.json"] = {"status": "ok", "summary": {"headline": "old"}}
    monkeypatch.setattr(job.secrets, "get", lambda name, default=None: None)
    assert job.run_panel("gmail") == "error"
    saved = fake_store["panels/gmail.json"]
    assert saved["status"] == "error" and saved["summary"] == {"headline": "old"}
