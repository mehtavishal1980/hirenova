#!/usr/bin/env python3
"""
One-time cleanup: remove duplicate agents from hirenova-dev-agents DynamoDB table.

Keeps exactly ONE agent per (user_id, agent_type) — the earliest created_at wins.
Prints a dry-run summary first, then prompts before deleting.

Usage:
    python scripts/cleanup_duplicate_agents.py
    python scripts/cleanup_duplicate_agents.py --yes   # skip confirmation
"""
import argparse
import sys
from collections import defaultdict

import boto3

TABLE = "hirenova-dev-agents"
REGION = "us-east-1"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--yes", action="store_true", help="Skip confirmation prompt")
    args = parser.parse_args()

    ddb = boto3.resource("dynamodb", region_name=REGION)
    table = ddb.Table(TABLE)

    print(f"Scanning {TABLE}...")
    items = []
    resp = table.scan()
    items.extend(resp.get("Items", []))
    while "LastEvaluatedKey" in resp:
        resp = table.scan(ExclusiveStartKey=resp["LastEvaluatedKey"])
        items.extend(resp.get("Items", []))

    print(f"Total items found: {len(items)}")

    # Group by (PK, agent_type)
    groups: dict[tuple, list] = defaultdict(list)
    for item in items:
        pk = item.get("PK", "")
        agent_type = item.get("agent_type", "unknown")
        groups[(pk, agent_type)].append(item)

    # Find duplicates
    to_delete = []
    for (pk, agent_type), group in groups.items():
        if len(group) <= 1:
            continue
        # Sort by created_at ascending — keep first (oldest), delete the rest
        group_sorted = sorted(group, key=lambda x: x.get("created_at", ""))
        keeper = group_sorted[0]
        dupes = group_sorted[1:]
        print(
            f"\n  {pk} / {agent_type}: {len(group)} copies — "
            f"keeping {keeper['SK']}, deleting {len(dupes)}"
        )
        for d in dupes:
            print(f"    DELETE {d['SK']}")
            to_delete.append({"PK": d["PK"], "SK": d["SK"]})

    if not to_delete:
        print("\nNo duplicates found. Nothing to do.")
        return

    print(f"\n{len(to_delete)} items will be deleted.")
    if not args.yes:
        confirm = input("Proceed? [y/N] ").strip().lower()
        if confirm != "y":
            print("Aborted.")
            sys.exit(0)

    print("\nDeleting duplicates...")
    with table.batch_writer() as batch:
        for key in to_delete:
            batch.delete_item(Key=key)

    print(f"Done. Deleted {len(to_delete)} duplicate agent records.")


if __name__ == "__main__":
    main()
