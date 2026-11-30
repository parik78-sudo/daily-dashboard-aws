"""HTTP API behind API Gateway (Cognito JWT required on every route) and CloudFront /api/*.

GET  /api/summaries        all five panels
GET  /api/holdings         holdings from the last uploaded spreadsheet
POST /api/holdings/upload  {"filename": "holdings.xlsx", "content_base64": "..."}  replaces holdings
POST /api/refresh          {"panels": ["gmail"]} or {"panels": "all"}
"""
import base64
import binascii
import json
import os

import boto3

from api import holdings_import
from common import store

RUNNING_TIMEOUT_S = 15 * 60  # a "running" mark older than this is treated as stuck
MAX_UPLOAD_BYTES = 2 * 1024 * 1024

_lambda = None


def _lambda_client():
    global _lambda
    if _lambda is None:
        _lambda = boto3.client("lambda")
    return _lambda


def _resp(status, body):
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        "body": json.dumps(body, default=str),
    }


def _body(event):
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}


def start_panels(panels, force=False):
    """Marks panels as running and starts the job in the background. Returns (started, skipped)."""
    cooldown = int(os.environ.get("REFRESH_COOLDOWN_SECONDS", "300"))
    started, skipped = [], {}
    for p in dict.fromkeys(panels):
        info = store.get_panel(p)
        running_age = store.age_seconds(info.get("started_at"))
        if info.get("status") == "running" and running_age is not None and running_age < RUNNING_TIMEOUT_S:
            skipped[p] = "already refreshing"
            continue
        last = store.age_seconds(info.get("requested_at"))
        if not force and last is not None and last < cooldown:
            skipped[p] = f"refreshed {int(last // 60)} min ago; try again in {int((cooldown - last) // 60) + 1} min"
            continue
        store.update_panel(p, status="running", started_at=store.now_iso(), requested_at=store.now_iso(), error=None)
        started.append(p)
    if started:
        _lambda_client().invoke(
            FunctionName=os.environ["JOB_FUNCTION_NAME"],
            InvocationType="Event",  # async: the job can take a minute or more, API Gateway gives up after ~30 s
            Payload=json.dumps({"panels": started}).encode(),
        )
    return started, skipped


def summaries():
    return _resp(200, {p: store.get_panel(p) for p in store.PANELS})


def holdings():
    return _resp(200, store.get_holdings_doc())


def upload_holdings(body):
    filename = str(body.get("filename") or "")[:120]
    try:
        data = base64.b64decode(body.get("content_base64") or "", validate=True)
    except (binascii.Error, ValueError):
        return _resp(400, {"error": "The file didn't arrive intact. Try again."})
    if not data:
        return _resp(400, {"error": "The file is empty"})
    if len(data) > MAX_UPLOAD_BYTES:
        return _resp(413, {"error": "File is larger than 2 MB"})
    try:
        items, skipped = holdings_import.parse(filename, data, os.environ.get("DEFAULT_SYMBOL_SUFFIX", ".NS"))
    except holdings_import.ImportError_ as e:
        return _resp(400, {"error": str(e)})
    doc = {"items": items, "source": filename, "uploaded_at": store.now_iso()}
    store.put_holdings_doc(doc)
    started, _ = start_panels(["stocks"], force=True)  # price the new list right away (no Claude cost)
    return _resp(200, {**doc, "skipped_rows": skipped[:20], "refreshing": started})


def refresh(body):
    wanted = body.get("panels", "all")
    if wanted == "all" or not wanted:
        wanted = list(store.PANELS)
    if isinstance(wanted, str):
        wanted = [wanted]
    if any(p not in store.PANELS for p in wanted):
        return _resp(400, {"error": f"panels must be 'all' or a list of {list(store.PANELS)}"})
    started, skipped = start_panels(wanted)
    return _resp(202, {"started": started, "skipped": skipped})


def handler(event, context):
    route = event.get("routeKey", "")
    try:
        if route == "GET /api/summaries":
            return summaries()
        if route == "GET /api/holdings":
            return holdings()
        if route == "POST /api/holdings/upload":
            return upload_holdings(_body(event))
        if route == "POST /api/refresh":
            return refresh(_body(event))
        return _resp(404, {"error": "not found"})
    except Exception as e:  # never leak a stack trace to the browser
        print("ERROR", route, repr(e))
        return _resp(500, {"error": "internal error"})
