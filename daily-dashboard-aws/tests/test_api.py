import base64
import json
from datetime import datetime, timedelta, timezone

from api import handler as api


class FakeLambda:
    def __init__(self):
        self.calls = []

    def invoke(self, **kw):
        self.calls.append(kw)


def call(route, body=None):
    event = {"routeKey": route, "body": json.dumps(body) if body is not None else None}
    resp = api.handler(event, None)
    return resp["statusCode"], json.loads(resp["body"])


def test_summaries_has_all_panels(fake_store):
    status, body = call("GET /api/summaries")
    assert status == 200 and set(body) == {"gmail", "stocks", "signals", "bda", "jobs"}


def test_upload_csv_replaces_holdings_and_prices_them(fake_store, monkeypatch):
    fake = FakeLambda()
    monkeypatch.setattr(api, "_lambda_client", lambda: fake)
    csv_bytes = b"Symbol,Quantity,Avg cost\nINFY,60,1380\nTCS,15,\"3,420.50\"\n"
    status, body = call("POST /api/holdings/upload", {"filename": "h.csv", "content_base64": base64.b64encode(csv_bytes).decode()})
    assert status == 200
    assert [h["symbol"] for h in body["items"]] == ["INFY.NS", "TCS.NS"]
    assert body["items"][1]["avg_cost"] == 3420.5
    assert fake_store["holdings.json"]["source"] == "h.csv"
    assert json.loads(fake.calls[0]["Payload"]) == {"panels": ["stocks"]}


def test_upload_rejects_bad_files(fake_store):
    assert call("POST /api/holdings/upload", {"filename": "h.pdf", "content_base64": base64.b64encode(b"x").decode()})[0] == 400
    assert call("POST /api/holdings/upload", {"filename": "h.csv", "content_base64": "%%%"})[0] == 400
    big = base64.b64encode(b"a" * (2 * 1024 * 1024 + 1)).decode()
    assert call("POST /api/holdings/upload", {"filename": "h.csv", "content_base64": big})[0] == 413


def test_refresh_one_panel_starts_job_async(fake_store, monkeypatch):
    fake = FakeLambda()
    monkeypatch.setattr(api, "_lambda_client", lambda: fake)
    status, body = call("POST /api/refresh", {"panels": ["jobs"]})
    assert status == 202 and body["started"] == ["jobs"]
    assert fake.calls[0]["InvocationType"] == "Event"
    assert fake_store["panels/jobs.json"]["status"] == "running"


def test_refresh_all_skips_running_and_cooldown(fake_store, monkeypatch):
    monkeypatch.setattr(api, "_lambda_client", lambda: FakeLambda())
    now = datetime.now(timezone.utc)
    fake_store["panels/gmail.json"] = {"status": "running", "started_at": now.isoformat()}
    fake_store["panels/bda.json"] = {"status": "ok", "requested_at": (now - timedelta(minutes=1)).isoformat()}
    status, body = call("POST /api/refresh", {"panels": "all"})
    assert body["started"] == ["stocks", "signals", "jobs"]
    assert set(body["skipped"]) == {"gmail", "bda"}


def test_stuck_running_mark_is_ignored(fake_store, monkeypatch):
    monkeypatch.setattr(api, "_lambda_client", lambda: FakeLambda())
    old = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    fake_store["panels/gmail.json"] = {"status": "running", "started_at": old, "requested_at": old}
    assert call("POST /api/refresh", {"panels": ["gmail"]})[1]["started"] == ["gmail"]


def test_unknown_panel_and_route(fake_store):
    assert call("POST /api/refresh", {"panels": ["yahoo"]})[0] == 400
    assert call("GET /api/nope")[0] == 404
