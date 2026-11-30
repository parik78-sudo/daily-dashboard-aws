import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
os.environ.setdefault("AWS_DEFAULT_REGION", "ap-south-1")
os.environ.setdefault("DATA_BUCKET", "test-bucket")
os.environ.setdefault("JOB_FUNCTION_NAME", "test-job")
os.environ.setdefault("SECRET_ARN", "arn:aws:secretsmanager:ap-south-1:123456789012:secret:test")


@pytest.fixture
def fake_store(monkeypatch):
    """Replaces S3 with an in-memory dict."""
    from common import store

    files = {}
    monkeypatch.setattr(store, "get_json", lambda key, default: files.get(key, default))
    monkeypatch.setattr(store, "put_json", lambda key, data: files.__setitem__(key, data))
    return files
