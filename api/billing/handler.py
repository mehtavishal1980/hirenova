"""
Billing API handler for HireNova.

Routes:
    POST /billing/checkout  — Create a Stripe Checkout session (pro/business tier)
    POST /billing/webhook   — Handle Stripe webhook events (subscription lifecycle)
    GET  /billing/status    — Return current plan, limits, and usage stats

Tier definitions (from CLAUDE.md):
    free     — 2 agents, 100 runs/mo, 50 emails/day
    pro      — 5 agents, 2 000 runs/mo, 500 emails/day  ($29/mo)
    business — unlimited agents/runs/emails              ($79/mo)
"""
import json
import logging
import os
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Key, Attr

logger = logging.getLogger(__name__)

# ── Tier config (single source of truth for backend enforcement) ─────────────

PLAN_LIMITS = {
    "free": {
        "max_agents": 2,
        "monthly_runs": 100,
        "daily_emails": 50,
        "lead_research_monthly": 10,
        "features": [],
    },
    "pro": {
        "max_agents": 5,
        "monthly_runs": 2000,
        "daily_emails": 500,
        "lead_research_monthly": 100,
        "features": ["meeting_prep", "weekly_digest", "autonomy_mode"],
    },
    "business": {
        "max_agents": None,       # unlimited
        "monthly_runs": None,
        "daily_emails": None,
        "lead_research_monthly": None,
        "features": [
            "meeting_prep", "weekly_digest", "invoice_watcher",
            "autonomy_mode", "priority_execution",
        ],
    },
}

# Stripe price IDs — set via environment (or SAM parameter)
PRICE_IDS = {
    "pro":      os.environ.get("STRIPE_PRO_PRICE_ID", ""),
    "business": os.environ.get("STRIPE_BUSINESS_PRICE_ID", ""),
}

STAGE = os.environ.get("STAGE", "dev")

# ── Secrets ──────────────────────────────────────────────────────────────────

_secrets_cache: dict | None = None


def _load_secrets() -> dict:
    global _secrets_cache
    if _secrets_cache:
        return _secrets_cache
    secrets_arn = os.environ.get("SECRETS_ARN", "")
    if secrets_arn:
        sm = boto3.client("secretsmanager")
        resp = sm.get_secret_value(SecretId=secrets_arn)
        _secrets_cache = json.loads(resp["SecretString"])
    else:
        # Fallback for local dev
        _secrets_cache = {
            "STRIPE_SECRET_KEY":      os.environ.get("STRIPE_SECRET_KEY", ""),
            "STRIPE_WEBHOOK_SECRET":  os.environ.get("STRIPE_WEBHOOK_SECRET", ""),
        }
    return _secrets_cache


def _get_stripe():
    """Import and initialise the stripe SDK with the secret key."""
    import stripe as _stripe  # noqa: PLC0415 — late import (stripe pkg in layer)
    secrets = _load_secrets()
    _stripe.api_key = secrets.get("STRIPE_SECRET_KEY", "")
    return _stripe


# ── DynamoDB helpers ──────────────────────────────────────────────────────────

_dynamodb = boto3.resource("dynamodb")


def _users_table():
    name = os.environ.get("USERS_TABLE", f"hirenova-{STAGE}-users")
    return _dynamodb.Table(name)


def _activity_table():
    name = os.environ.get("ACTIVITY_TABLE", f"hirenova-{STAGE}-activity")
    return _dynamodb.Table(name)


def _get_user(user_id: str) -> dict:
    resp = _users_table().get_item(Key={"PK": f"USER#{user_id}", "SK": "PROFILE"})
    return resp.get("Item", {})


def _update_user_plan(
    user_id: str,
    plan: str,
    stripe_customer_id: str | None = None,
    stripe_subscription_id: str | None = None,
) -> None:
    """Persist plan change + optional Stripe IDs to the users table."""
    now = datetime.now(timezone.utc).isoformat()
    update_expr = "SET #plan = :plan, updated_at = :now"
    expr_vals: dict = {":plan": plan, ":now": now}
    expr_names: dict = {"#plan": "plan"}

    if stripe_customer_id:
        update_expr += ", stripe_customer_id = :cid"
        expr_vals[":cid"] = stripe_customer_id
    if stripe_subscription_id:
        update_expr += ", stripe_subscription_id = :sid"
        expr_vals[":sid"] = stripe_subscription_id

    _users_table().update_item(
        Key={"PK": f"USER#{user_id}", "SK": "PROFILE"},
        UpdateExpression=update_expr,
        ExpressionAttributeValues=expr_vals,
        ExpressionAttributeNames=expr_names,
    )
    logger.info("[Billing] Updated user %s → plan=%s", user_id, plan)


def _get_monthly_run_count(user_id: str) -> int:
    """Count all activity records for the current calendar month."""
    now = datetime.now(timezone.utc)
    month_prefix = f"ACTIVITY#{now.strftime('%Y-%m')}"

    count = 0
    last_key = None
    while True:
        kwargs: dict = {
            "KeyConditionExpression": (
                Key("PK").eq(f"USER#{user_id}") &
                Key("SK").begins_with(month_prefix)
            ),
            "Select": "COUNT",
        }
        if last_key:
            kwargs["ExclusiveStartKey"] = last_key
        resp = _activity_table().query(**kwargs)
        count += resp.get("Count", 0)
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
    return count


def _find_user_by_customer_id(customer_id: str) -> str | None:
    """
    Reverse-lookup: stripe_customer_id → user_id.

    Uses a table scan which is fine for Phase 1 (single user).
    TODO: add a GSI on stripe_customer_id for multi-user efficiency.
    """
    if not customer_id:
        return None
    resp = _users_table().scan(
        FilterExpression=Attr("stripe_customer_id").eq(customer_id),
        Limit=5,
    )
    items = resp.get("Items", [])
    if items:
        pk = items[0].get("PK", "")
        return pk.removeprefix("USER#") or None
    return None


# ── Response helpers ──────────────────────────────────────────────────────────

def _resp(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "Content-Type,Authorization",
            "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
        },
        "body": json.dumps(body, default=str),
    }


def _user_id_from_event(event: dict) -> str | None:
    """Extract Cognito sub from the JWT claims injected by API Gateway."""
    ctx = event.get("requestContext") or {}
    auth = ctx.get("authorizer") or {}
    # SAM local uses {"sub": "..."}, API Gateway wraps in {"claims": {"sub": "..."}}
    return auth.get("claims", {}).get("sub") or auth.get("sub")


# ── Endpoint: POST /billing/checkout ─────────────────────────────────────────

def handle_checkout(event: dict, user_id: str) -> dict:
    """
    Create a Stripe Checkout session for the requested tier.

    Body: {"tier": "pro" | "business"}
    Returns: {"checkout_url": "...", "session_id": "..."}
    """
    body = json.loads(event.get("body") or "{}")
    tier = body.get("tier", "").lower()

    if tier not in ("pro", "business"):
        return _resp(400, {"error": "tier must be 'pro' or 'business'"})

    price_id = PRICE_IDS.get(tier, "")
    if not price_id:
        return _resp(500, {"error": f"Stripe price ID for '{tier}' not configured"})

    user = _get_user(user_id)
    if not user:
        return _resp(404, {"error": "User not found"})

    stripe = _get_stripe()
    frontend_url = os.environ.get("FRONTEND_URL", "http://localhost:3000")

    try:
        session_kwargs: dict = {
            "mode": "subscription",
            "line_items": [{"price": price_id, "quantity": 1}],
            "success_url": f"{frontend_url}/settings?billing=success&tier={tier}",
            "cancel_url": f"{frontend_url}/settings?billing=cancelled",
            "metadata": {"user_id": user_id, "tier": tier},
            "client_reference_id": user_id,
        }

        # Reuse existing Stripe customer to keep billing history together
        if user.get("stripe_customer_id"):
            session_kwargs["customer"] = user["stripe_customer_id"]
        else:
            session_kwargs["customer_email"] = user.get("email", "")

        session = stripe.checkout.Session.create(**session_kwargs)
        return _resp(200, {"checkout_url": session.url, "session_id": session.id})

    except Exception as e:
        logger.exception("[Billing] Stripe error creating checkout session")
        return _resp(500, {"error": "Failed to create checkout session"})


# ── Endpoint: POST /billing/webhook ──────────────────────────────────────────

def handle_webhook(event: dict) -> dict:
    """
    Receive and verify Stripe webhook events.

    Handles:
      checkout.session.completed         — link customer_id to user
      customer.subscription.created      — set plan from price_id
      customer.subscription.updated      — plan change (upgrade/downgrade)
      customer.subscription.deleted      — downgrade to free
      invoice.payment_failed             — log warning (Stripe handles dunning)
    """
    secrets = _load_secrets()
    webhook_secret = secrets.get("STRIPE_WEBHOOK_SECRET", "")
    payload = event.get("body", "")
    sig_header = (event.get("headers") or {}).get("Stripe-Signature", "")

    stripe = _get_stripe()
    try:
        stripe_event = stripe.Webhook.construct_event(payload, sig_header, webhook_secret)
    except stripe.error.SignatureVerificationError:
        logger.warning("[Billing] Invalid Stripe webhook signature")
        return _resp(400, {"error": "Invalid signature"})
    except Exception:
        logger.exception("[Billing] Webhook parse error")
        return _resp(400, {"error": "Webhook error"})

    event_type = stripe_event["type"]
    data = stripe_event["data"]["object"]
    logger.info("[Billing] Webhook received: %s", event_type)

    if event_type == "checkout.session.completed":
        _on_checkout_completed(data)
    elif event_type in ("customer.subscription.created", "customer.subscription.updated"):
        _on_subscription_change(data)
    elif event_type == "customer.subscription.deleted":
        _on_subscription_cancelled(data)
    elif event_type == "invoice.payment_failed":
        _on_payment_failed(data)
    else:
        logger.debug("[Billing] Unhandled event type: %s", event_type)

    return _resp(200, {"received": True})


def _on_checkout_completed(session: dict) -> None:
    """Checkout completed — persist stripe_customer_id and tentative plan tier."""
    user_id = session.get("client_reference_id") or (
        (session.get("metadata") or {}).get("user_id")
    )
    customer_id = session.get("customer")
    tier = (session.get("metadata") or {}).get("tier", "free")

    if not user_id:
        logger.warning("[Billing] checkout.session.completed: missing user_id in metadata")
        return

    # Subscription-created event will confirm the plan from the price_id.
    # We pre-set it here so the user sees an immediate upgrade in the dashboard.
    _update_user_plan(user_id, tier, stripe_customer_id=customer_id)


def _on_subscription_change(subscription: dict) -> None:
    """Map Stripe price ID → plan tier and persist to DynamoDB."""
    customer_id = subscription.get("customer")
    subscription_id = subscription.get("id")
    status = subscription.get("status")

    items = subscription.get("items", {}).get("data", [])
    price_id = items[0].get("price", {}).get("id") if items else None

    # Reverse-map price_id → tier
    tier = "free"
    for t, pid in PRICE_IDS.items():
        if pid and pid == price_id:
            tier = t
            break

    # Treat non-active subscriptions as free (will be confirmed by .deleted event)
    if status not in ("active", "trialing"):
        tier = "free"

    user_id = _find_user_by_customer_id(customer_id)
    if not user_id:
        logger.warning("[Billing] Subscription change: no user found for customer %s", customer_id)
        return

    _update_user_plan(user_id, tier, stripe_customer_id=customer_id, stripe_subscription_id=subscription_id)


def _on_subscription_cancelled(subscription: dict) -> None:
    """Subscription fully cancelled — downgrade the user to free."""
    customer_id = subscription.get("customer")
    user_id = _find_user_by_customer_id(customer_id)
    if not user_id:
        logger.warning("[Billing] Cancellation: no user found for customer %s", customer_id)
        return

    logger.info("[Billing] Subscription cancelled for user %s — downgrading to free", user_id)
    _update_user_plan(user_id, "free")


def _on_payment_failed(invoice: dict) -> None:
    """
    Payment failed — Stripe's dunning logic will retry automatically.
    We log it here; if all retries fail, Stripe fires subscription.deleted.
    """
    customer_id = invoice.get("customer")
    amount_due = invoice.get("amount_due", 0)
    user_id = _find_user_by_customer_id(customer_id)
    logger.warning(
        "[Billing] Payment failed — customer=%s user=%s amount=%d cents",
        customer_id, user_id, amount_due,
    )


# ── Endpoint: GET /billing/status ────────────────────────────────────────────

def handle_status(event: dict, user_id: str) -> dict:
    """
    Return current plan, feature set, usage stats, and next billing date.

    Used by the Settings page to render the billing section.
    """
    user = _get_user(user_id)
    if not user:
        return _resp(404, {"error": "User not found"})

    plan = user.get("plan", "free")
    tier = PLAN_LIMITS.get(plan, PLAN_LIMITS["free"])

    monthly_runs = _get_monthly_run_count(user_id)
    max_runs = tier["monthly_runs"]

    # Fetch subscription details from Stripe (best-effort)
    next_billing_date = None
    subscription_status = None
    stripe_sub_id = user.get("stripe_subscription_id")

    if stripe_sub_id and plan != "free":
        try:
            stripe = _get_stripe()
            sub = stripe.Subscription.retrieve(stripe_sub_id)
            subscription_status = sub.get("status")
            period_end = sub.get("current_period_end")
            if period_end:
                next_billing_date = datetime.fromtimestamp(
                    period_end, tz=timezone.utc
                ).isoformat()
        except Exception:
            logger.warning("[Billing] Could not fetch Stripe subscription %s", stripe_sub_id)

    return _resp(200, {
        "plan": plan,
        "subscription_status": subscription_status,
        "next_billing_date": next_billing_date,
        "limits": {
            "monthly_runs":          max_runs,
            "daily_emails":          tier["daily_emails"],
            "max_agents":            tier["max_agents"],
            "lead_research_monthly": tier["lead_research_monthly"],
        },
        "usage": {
            "monthly_runs":     monthly_runs,
            "monthly_runs_pct": (
                round(monthly_runs / max_runs * 100) if max_runs else 0
            ),
        },
        "features": tier["features"],
        "available_upgrades": [
            {"tier": "pro",      "price_usd": 29},
            {"tier": "business", "price_usd": 79},
        ] if plan != "business" else [],
    })


# ── Lambda entry point ────────────────────────────────────────────────────────

def handler(event: dict, context) -> dict:
    method = event.get("httpMethod", "GET")
    path = event.get("path", "")

    if method == "OPTIONS":
        return _resp(200, {})

    # Webhook is public — Stripe signs the payload instead of using Cognito JWT
    if path.endswith("/webhook") and method == "POST":
        return handle_webhook(event)

    # All other billing routes require an authenticated Cognito user
    user_id = _user_id_from_event(event)
    if not user_id:
        return _resp(401, {"error": "Unauthorized"})

    try:
        if path.endswith("/checkout") and method == "POST":
            return handle_checkout(event, user_id)
        if path.endswith("/status") and method == "GET":
            return handle_status(event, user_id)
        return _resp(404, {"error": "Not found"})
    except Exception:
        logger.exception("[Billing] Unhandled error for path=%s user=%s", path, user_id)
        return _resp(500, {"error": "Internal server error"})
