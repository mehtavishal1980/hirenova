"""
Digest API handler for HireNova.

Routes:
    GET /digest/latest  — Fetch the most recent weekly digest for the authenticated user
                          Reads DIGEST#LATEST from hirenova-users table (written by WeeklyDigestAgent)
"""
import json
import logging
import os

import boto3
from boto3.dynamodb.conditions import Key

logger = logging.getLogger(__name__)

STAGE = os.environ.get("STAGE", "dev")
USERS_TABLE = os.environ.get("USERS_TABLE", f"hirenova-{STAGE}-users")


def _cors() -> dict:
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "Content-Type,Authorization",
        "Access-Control-Allow-Methods": "GET,OPTIONS",
    }


def _user_id(event: dict) -> str:
    return event.get("requestContext", {}).get("authorizer", {}).get("claims", {}).get("sub", "")


def handle_latest(event: dict) -> dict:
    user_id = _user_id(event)
    if not user_id:
        return {"statusCode": 401, "headers": _cors(), "body": json.dumps({"error": "Unauthorized"})}

    try:
        resp = boto3.resource("dynamodb").Table(USERS_TABLE).get_item(
            Key={"PK": f"USER#{user_id}", "SK": "DIGEST#LATEST"}
        )
        item = resp.get("Item")
        if not item:
            return {"statusCode": 404, "headers": _cors(), "body": json.dumps({"error": "No digest yet"})}

        # Scrub DynamoDB-internal keys; don't send HTML over the API (it's large)
        payload = {
            "week_of": item.get("week_of", ""),
            "narrative": item.get("narrative", ""),
            "stats": item.get("stats", {}),
            "hours_saved": item.get("hours_saved", "0"),
            "created_at": item.get("created_at", ""),
        }
        return {"statusCode": 200, "headers": _cors(), "body": json.dumps(payload)}

    except Exception as exc:
        logger.exception("[Digest] GET /digest/latest failed: %s", exc)
        return {"statusCode": 500, "headers": _cors(), "body": json.dumps({"error": "Internal error"})}


def handler(event: dict, context) -> dict:
    method = event.get("httpMethod", "GET")
    if method == "OPTIONS":
        return {"statusCode": 200, "headers": _cors(), "body": ""}
    if method == "GET":
        return handle_latest(event)
    return {"statusCode": 405, "headers": _cors(), "body": json.dumps({"error": "Method not allowed"})}
