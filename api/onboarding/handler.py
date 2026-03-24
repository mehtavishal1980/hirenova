"""
Onboarding API handler for HireNova.

Routes:
    POST /onboarding/profile   — Save user's business context from wizard steps 1-4
    POST /onboarding/activate  — Create the 3 default agents + trigger initial inbox scan
"""
import json
import logging
import os
import uuid
from datetime import datetime, timezone

import boto3

logger = logging.getLogger(__name__)

STAGE = os.environ.get("STAGE", "dev")
USERS_TABLE = os.environ.get("USERS_TABLE", f"hirenova-{STAGE}-users")
AGENTS_TABLE = os.environ.get("AGENTS_TABLE", f"hirenova-{STAGE}-agents")
INBOX_MANAGER_FUNCTION = os.environ.get("INBOX_MANAGER_FUNCTION", "")

_DEFAULT_AGENTS = [
    {
        "agent_type": "inbox_manager",
        "display_name": "Inbox Manager",
        "schedule": "rate(5 minutes)",
        "config": {
            "categories_to_draft": ["lead", "support"],
            "ignore_categories": ["newsletter", "spam"],
            "check_interval_minutes": 5,
            "max_emails_per_run": 5,  # process 5 emails per run to control LLM costs
        },
    },
    {
        "agent_type": "lead_researcher",
        "display_name": "Lead Scout",
        "schedule": "event_driven",
        "config": {
            "max_research_iterations": 6,
        },
    },
    {
        "agent_type": "follow_up",
        "display_name": "Follow-Up Agent",
        "schedule": "cron(0 9,14 * * ? *)",
        "config": {
            "first_follow_up_days": 3,
            "second_follow_up_days": 7,
            "max_follow_ups": 3,
            "tone": "friendly",
            "fresh_contacts_only_days": 7,
        },
    },
    {
        "agent_type": "meeting_prep",
        "display_name": "Meeting Prep",
        "schedule": "event_driven",
        "config": {
            "brief_window_minutes": 60,
        },
    },
    {
        "agent_type": "weekly_digest",
        "display_name": "Weekly Digest",
        "schedule": "cron(0 7 ? * MON *)",
        "config": {
            "lookback_days": 7,
        },
    },
    {
        "agent_type": "invoice_watcher",
        "display_name": "Invoice Watcher",
        "schedule": "event_driven",
        "config": {
            "overdue_threshold_days": 30,
        },
    },
]

VALID_TONES = {"professional", "friendly", "casual"}


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _cors() -> dict:
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "Content-Type,Authorization",
        "Access-Control-Allow-Methods": "GET,POST,PUT,DELETE,OPTIONS",
    }


def _user_id(event: dict) -> str:
    return event.get("requestContext", {}).get("authorizer", {}).get("claims", {}).get("sub", "")


def _email(event: dict) -> str:
    return event.get("requestContext", {}).get("authorizer", {}).get("claims", {}).get("email", "")


def _ok(body: dict) -> dict:
    return {"statusCode": 200, "headers": _cors(), "body": json.dumps(body)}


def _err(code: int, message: str) -> dict:
    return {"statusCode": code, "headers": _cors(), "body": json.dumps({"error": message})}


# ── POST /onboarding/profile ──────────────────────────────────────────────────

def handle_save_profile(event: dict) -> dict:
    user_id = _user_id(event)
    if not user_id:
        return _err(401, "Unauthorized")

    try:
        body = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return _err(400, "Invalid JSON")

    required = ["business_name", "business_description", "ideal_customer", "tone_preference"]
    missing = [k for k in required if not str(body.get(k, "")).strip()]
    if missing:
        return _err(400, f"Missing required fields: {', '.join(missing)}")

    tone = body["tone_preference"].lower()
    if tone not in VALID_TONES:
        return _err(400, f"tone_preference must be one of: {', '.join(VALID_TONES)}")

    now = _utcnow()
    item = {
        "PK": f"USER#{user_id}",
        "SK": "PROFILE",
        "email": _email(event),
        "business_name": body["business_name"].strip(),
        "business_description": body["business_description"].strip(),
        "ideal_customer": body["ideal_customer"].strip(),
        "tone_preference": tone,
        "timezone": body.get("timezone", "UTC"),
        "plan": "free",
        "onboarding_completed": False,
        "created_at": now,
        "updated_at": now,
    }

    boto3.resource("dynamodb").Table(USERS_TABLE).put_item(Item=item)
    logger.info("[Onboarding] Profile saved for user %s", user_id)
    return _ok({"message": "Profile saved", "user_id": user_id})


# ── POST /onboarding/activate ─────────────────────────────────────────────────

def handle_activate(event: dict) -> dict:
    user_id = _user_id(event)
    if not user_id:
        return _err(401, "Unauthorized")

    now = _utcnow()
    ddb = boto3.resource("dynamodb")
    agents_table = ddb.Table(AGENTS_TABLE)

    # Query existing agents so we can skip types that already exist (idempotent)
    existing_resp = agents_table.query(
        KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq(f"USER#{user_id}")
    )
    existing_types = {item.get("agent_type") for item in existing_resp.get("Items", [])}

    created = []
    skipped = []
    inbox_agent_id = None

    for defn in _DEFAULT_AGENTS:
        if defn["agent_type"] in existing_types:
            # Already exists — find its agent_id for inbox scan reference
            if defn["agent_type"] == "inbox_manager":
                for item in existing_resp.get("Items", []):
                    if item.get("agent_type") == "inbox_manager":
                        inbox_agent_id = item.get("agent_id")
                        break
            skipped.append(defn["agent_type"])
            continue

        agent_id = f"{defn['agent_type'].replace('_', '-')}-{uuid.uuid4().hex[:8]}"
        item = {
            "PK": f"USER#{user_id}",
            "SK": f"AGENT#{agent_id}",
            "agent_id": agent_id,
            "agent_type": defn["agent_type"],
            "display_name": defn["display_name"],
            "status": "active",
            "autonomy_mode": "draft",
            "schedule": defn["schedule"],
            "config": defn["config"],
            "total_runs": 0,
            "created_at": now,
        }
        agents_table.put_item(Item=item)
        created.append({
            "agent_id": agent_id,
            "agent_type": defn["agent_type"],
            "display_name": defn["display_name"],
        })
        if defn["agent_type"] == "inbox_manager":
            inbox_agent_id = agent_id

    # Mark profile as onboarding complete
    ddb.Table(USERS_TABLE).update_item(
        Key={"PK": f"USER#{user_id}", "SK": "PROFILE"},
        UpdateExpression="SET onboarding_completed = :t, updated_at = :now",
        ExpressionAttributeValues={":t": True, ":now": now},
    )

    # Kick off initial inbox scan asynchronously (non-fatal if it fails)
    if INBOX_MANAGER_FUNCTION and inbox_agent_id:
        try:
            boto3.client("lambda").invoke(
                FunctionName=INBOX_MANAGER_FUNCTION,
                InvocationType="Event",
                Payload=json.dumps({
                    "user_id": user_id,
                    "agent_id": inbox_agent_id,
                    "initial_scan": True,
                }),
            )
            logger.info("[Onboarding] Initial inbox scan triggered for user %s", user_id)
        except Exception as exc:
            logger.warning("[Onboarding] Could not trigger initial scan: %s", exc)

    logger.info(
        "[Onboarding] Activation complete for user %s — %d created, %d skipped",
        user_id, len(created), len(skipped),
    )
    return _ok({
        "message": "Agents activated. Initial inbox scan started.",
        "agents": created,
        "skipped": skipped,
    })


# ── Entry point ───────────────────────────────────────────────────────────────

def handler(event: dict, context) -> dict:
    method = event.get("httpMethod", "POST")
    path = event.get("path", "")

    if method == "OPTIONS":
        return {"statusCode": 200, "headers": _cors(), "body": ""}

    if path.endswith("/profile"):
        return handle_save_profile(event)
    if path.endswith("/activate"):
        return handle_activate(event)

    return _err(404, "Not found")
