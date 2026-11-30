"""Reads the app's one JSON secret from Secrets Manager (cached per Lambda container)."""
import json
import os

import boto3

_cache = None


def get_secrets():
    global _cache
    if _cache is None:
        resp = boto3.client("secretsmanager").get_secret_value(SecretId=os.environ["SECRET_ARN"])
        _cache = json.loads(resp["SecretString"])
    return _cache


def get(name, default=None):
    value = get_secrets().get(name, default)
    if isinstance(value, str) and value.startswith("REPLACE_ME"):
        return default
    return value
