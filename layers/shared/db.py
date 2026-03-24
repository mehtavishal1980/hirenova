"""
DynamoDB helpers for HireNova.

Wraps boto3 with:
  - Table name resolution from environment variables
  - Consistent get/put/update/query patterns
  - Decimal ↔ float conversion (DynamoDB stores numbers as Decimal)
  - A thin error surface so agents don't import boto3 directly
"""
import os
import json
import logging
from decimal import Decimal
from typing import Any, Optional

import boto3
from boto3.dynamodb.conditions import Key, Attr  # re-exported for callers

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────
# Singleton boto3 resource (reused across
# warm Lambda invocations automatically).
# ──────────────────────────────────────────
_dynamodb = boto3.resource("dynamodb")


# ──────────────────────────────────────────
# Table name constants (from env vars)
# ──────────────────────────────────────────
def _table(env_var: str, fallback: str):
    """Lazy table handle — resolved at call time so tests can override env."""
    name = os.environ.get(env_var, fallback)
    return _dynamodb.Table(name)


def users_table():
    return _table("USERS_TABLE", "hirenova-dev-users")

def agents_table():
    return _table("AGENTS_TABLE", "hirenova-dev-agents")

def activity_table():
    return _table("ACTIVITY_TABLE", "hirenova-dev-activity")

def drafts_table():
    return _table("DRAFTS_TABLE", "hirenova-dev-drafts")

def contacts_table():
    return _table("CONTACTS_TABLE", "hirenova-dev-contacts")

def agent_memory_table():
    return _table("AGENT_MEMORY_TABLE", "hirenova-dev-agent-memory")

def tokens_table():
    return _table("USER_TOKENS_TABLE", "hirenova-dev-tokens")


# ──────────────────────────────────────────
# Decimal helpers
# DynamoDB returns Decimal for all numbers.
# Use these when passing data back to JSON.
# ──────────────────────────────────────────

def _sanitize(obj: Any) -> Any:
    """Recursively convert Decimal → float/int so values are JSON-safe."""
    if isinstance(obj, list):
        return [_sanitize(i) for i in obj]
    if isinstance(obj, dict):
        return {k: _sanitize(v) for k, v in obj.items()}
    if isinstance(obj, Decimal):
        return int(obj) if obj % 1 == 0 else float(obj)
    return obj


def _to_decimal(obj: Any) -> Any:
    """Recursively convert float → Decimal for DynamoDB storage."""
    if isinstance(obj, list):
        return [_to_decimal(i) for i in obj]
    if isinstance(obj, dict):
        return {k: _to_decimal(v) for k, v in obj.items()}
    if isinstance(obj, float):
        return Decimal(str(obj))
    return obj


# ──────────────────────────────────────────
# Core CRUD helpers
# ──────────────────────────────────────────

def get_item(table_fn, pk: str, sk: str) -> Optional[dict]:
    """
    Fetch a single item by its composite key.

    Returns the item dict (with Decimals converted) or None if not found.
    """
    resp = table_fn().get_item(Key={"PK": pk, "SK": sk})
    item = resp.get("Item")
    return _sanitize(item) if item else None


def put_item(table_fn, item: dict) -> None:
    """
    Write an item to DynamoDB.  Converts floats to Decimal automatically.
    """
    table_fn().put_item(Item=_to_decimal(item))


def update_item(table_fn, pk: str, sk: str,
                update_expr: str,
                expr_attr_values: dict,
                expr_attr_names: Optional[dict] = None) -> dict:
    """
    Run an UpdateExpression on a single item.

    Returns the updated attributes (ALL_NEW).
    """
    kwargs = {
        "Key": {"PK": pk, "SK": sk},
        "UpdateExpression": update_expr,
        "ExpressionAttributeValues": _to_decimal(expr_attr_values),
        "ReturnValues": "ALL_NEW",
    }
    if expr_attr_names:
        kwargs["ExpressionAttributeNames"] = expr_attr_names

    resp = table_fn().update_item(**kwargs)
    return _sanitize(resp.get("Attributes", {}))


def query_pk(table_fn, pk: str,
             sk_prefix: Optional[str] = None,
             limit: int = 50,
             newest_first: bool = True,
             index_name: Optional[str] = None) -> list[dict]:
    """
    Query all items for a given PK, optionally filtered by SK prefix.

    Args:
        table_fn:     one of the table accessor functions above
        pk:           the partition key value
        sk_prefix:    if set, adds begins_with(SK, sk_prefix) condition
        limit:        max records to return
        newest_first: reverses index scan order (SK must be sortable)
        index_name:   use a GSI instead of the main table index
    """
    key_cond = Key("PK").eq(pk)
    if sk_prefix:
        key_cond = key_cond & Key("SK").begins_with(sk_prefix)

    kwargs = {
        "KeyConditionExpression": key_cond,
        "ScanIndexForward": not newest_first,
        "Limit": limit,
    }
    if index_name:
        kwargs["IndexName"] = index_name

    resp = table_fn().query(**kwargs)
    return _sanitize(resp.get("Items", []))


def query_gsi(table_fn, index_name: str,
              pk_attr: str, pk_value: str,
              sk_attr: Optional[str] = None,
              sk_value: Optional[str] = None,
              limit: int = 50,
              newest_first: bool = True) -> list[dict]:
    """
    Query a GSI by its partition key (and optionally sort key).

    Args:
        pk_attr:   the GSI's hash key attribute name
        pk_value:  value to match on the hash key
        sk_attr:   the GSI's range key attribute name (optional)
        sk_value:  exact value to match on the range key (optional)
    """
    key_cond = Key(pk_attr).eq(pk_value)
    if sk_attr and sk_value is not None:
        key_cond = key_cond & Key(sk_attr).eq(sk_value)

    resp = table_fn().query(
        IndexName=index_name,
        KeyConditionExpression=key_cond,
        ScanIndexForward=not newest_first,
        Limit=limit,
    )
    return _sanitize(resp.get("Items", []))


def delete_item(table_fn, pk: str, sk: str) -> None:
    """Delete a single item by composite key."""
    table_fn().delete_item(Key={"PK": pk, "SK": sk})


def count_pk(table_fn, pk: str, sk_prefix: Optional[str] = None) -> int:
    """
    Count items for a given PK without fetching item data (uses SELECT COUNT).

    Handles DynamoDB pagination so the count is always accurate regardless
    of how many items exist.

    Args:
        table_fn:   one of the table accessor functions above
        pk:         the partition key value
        sk_prefix:  if set, adds begins_with(SK, sk_prefix) condition
    """
    key_cond = Key("PK").eq(pk)
    if sk_prefix:
        key_cond = key_cond & Key("SK").begins_with(sk_prefix)

    total = 0
    last_key = None
    while True:
        kwargs: dict = {"KeyConditionExpression": key_cond, "Select": "COUNT"}
        if last_key:
            kwargs["ExclusiveStartKey"] = last_key
        resp = table_fn().query(**kwargs)
        total += resp.get("Count", 0)
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
    return total
