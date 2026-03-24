"""
reset_for_testing.py — Clears all DynamoDB agent data for a user and recreates 6 default agents.

Usage:
    python scripts/reset_for_testing.py

Preserves: hirenova-dev-users (your profile)
Clears:    hirenova-dev-agents, hirenova-dev-activity, hirenova-dev-drafts,
           hirenova-dev-contacts, hirenova-dev-agent-memory
"""
import uuid
from datetime import datetime, timezone

import boto3

# ── Config ────────────────────────────────────────────────────────────────────
USER_ID   = "YOUR_COGNITO_USER_ID"
STAGE     = "dev"
PREFIX    = f"hirenova-{STAGE}"
REGION    = "us-east-1"

TABLES_TO_CLEAR = [
    f"{PREFIX}-agents",
    f"{PREFIX}-activity",
    f"{PREFIX}-drafts",
    f"{PREFIX}-contacts",
    f"{PREFIX}-agent-memory",
]

# ── Helpers ───────────────────────────────────────────────────────────────────
ddb = boto3.resource("dynamodb", region_name=REGION)
pk  = f"USER#{USER_ID}"


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def clear_user_items(table_name: str) -> int:
    """Delete all items with PK = USER#{USER_ID} from the table."""
    table = ddb.Table(table_name)
    deleted = 0
    last_key = None

    while True:
        kwargs = {
            "KeyConditionExpression": boto3.dynamodb.conditions.Key("PK").eq(pk),
            "ProjectionExpression": "PK, SK",
        }
        if last_key:
            kwargs["ExclusiveStartKey"] = last_key

        resp = table.query(**kwargs)
        items = resp.get("Items", [])

        for item in items:
            table.delete_item(Key={"PK": item["PK"], "SK": item["SK"]})
            deleted += 1

        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break

    return deleted


# ── Default agent definitions ─────────────────────────────────────────────────
_DEFAULT_AGENTS = [
    {
        "agent_type": "inbox_manager",
        "display_name": "Inbox Manager",
        "schedule": "rate(5 minutes)",
        "config": {
            "categories_to_draft": ["lead", "support"],
            "ignore_categories": ["newsletter", "spam"],
            "max_emails_per_run": 5,
        },
    },
    {
        "agent_type": "lead_researcher",
        "display_name": "Lead Scout",
        "schedule": "event_driven",
        "config": {"max_research_iterations": 6},
    },
    {
        "agent_type": "follow_up",
        "display_name": "Follow-Up Agent",
        "schedule": "event_driven",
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
        "config": {"brief_window_minutes": 60, "lookahead_hours": 24},
    },
    {
        "agent_type": "weekly_digest",
        "display_name": "Weekly Digest",
        "schedule": "event_driven",
        "config": {"lookback_days": 7},
    },
    {
        "agent_type": "invoice_watcher",
        "display_name": "Invoice Watcher",
        "schedule": "event_driven",
        "config": {"overdue_threshold_days": 30},
    },
]


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    print(f"\n=== HireNova Test Reset ===")
    print(f"User ID : {USER_ID}")
    print(f"Stage   : {STAGE}\n")

    # Step 1 — Clear all tables
    for table_name in TABLES_TO_CLEAR:
        n = clear_user_items(table_name)
        print(f"  ✓  Cleared {table_name:40s}  ({n} items deleted)")

    # Step 2 — Recreate 6 default agents
    print()
    agents_table = ddb.Table(f"{PREFIX}-agents")
    now = utcnow()

    for defn in _DEFAULT_AGENTS:
        agent_id = f"{defn['agent_type'].replace('_', '-')}-{uuid.uuid4().hex[:8]}"
        item = {
            "PK": pk,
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
        print(f"  ✓  Created agent: {defn['display_name']:25s}  (id={agent_id})")

    # Step 3 — Verify
    print()
    print("=== Verification ===")

    resp = agents_table.query(
        KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq(pk)
    )
    agents = resp.get("Items", [])
    print(f"\nagents table — {len(agents)} item(s):")
    for a in agents:
        print(f"  • {a.get('display_name'):25s}  status={a.get('status')}  total_runs={a.get('total_runs')}")

    activity_table = ddb.Table(f"{PREFIX}-activity")
    act_resp = activity_table.query(
        KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq(pk)
    )
    print(f"\nactivity table — {act_resp.get('Count', 0)} item(s) (should be 0)")

    print("\nReset complete.\n")


if __name__ == "__main__":
    main()
