"""Tiny JSON-in-S3 store. Each panel has its own file so refreshes never overwrite each other."""
import json
import os
from datetime import datetime, timezone

import boto3
from botocore.exceptions import ClientError

# Order matters for "refresh all": signals reads the prices that stocks just fetched.
PANELS = ("gmail", "stocks", "signals", "bda", "jobs")
HOLDINGS_KEY = "holdings.json"  # {"items": [...], "source": "file.xlsx", "uploaded_at": "..."}

_s3 = None


def _client():
    global _s3
    if _s3 is None:
        _s3 = boto3.client("s3")
    return _s3


def _bucket():
    return os.environ["DATA_BUCKET"]


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def age_seconds(iso):
    if not iso:
        return None
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds()
    except ValueError:
        return None


def panel_key(panel):
    if panel not in PANELS:
        raise ValueError(f"unknown panel {panel!r}")
    return f"panels/{panel}.json"


def get_json(key, default):
    try:
        obj = _client().get_object(Bucket=_bucket(), Key=key)
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            return default
        raise
    return json.loads(obj["Body"].read())


def put_json(key, data):
    _client().put_object(
        Bucket=_bucket(),
        Key=key,
        Body=json.dumps(data, indent=1, default=str).encode(),
        ContentType="application/json",
    )


def get_panel(panel):
    return get_json(panel_key(panel), {})


def update_panel(panel, **fields):
    """Read-modify-write one panel file, keeping the last good result."""
    data = get_panel(panel)
    data.update(fields)
    put_json(panel_key(panel), data)
    return data


def get_holdings_doc():
    doc = get_json(HOLDINGS_KEY, {})
    if isinstance(doc, list):  # older format
        doc = {"items": doc}
    doc.setdefault("items", [])
    return doc


def get_holdings():
    return get_holdings_doc()["items"]


def put_holdings_doc(doc):
    put_json(HOLDINGS_KEY, doc)
