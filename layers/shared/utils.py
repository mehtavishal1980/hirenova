"""
Shared utilities for HireNova agents.

Provides timestamp helpers, sort-key generators, and UUID utilities
used consistently across all Lambda functions and agent classes.
"""
import uuid
from datetime import datetime, timezone


def utcnow() -> str:
    """Return current UTC time as an ISO 8601 string (always UTC, no offset notation)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def utcnow_dt() -> datetime:
    """Return current UTC time as a timezone-aware datetime object."""
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    """Generate a short 12-character hex UUID (collision-safe at our scale)."""
    return uuid.uuid4().hex[:12]


# ──────────────────────────────────────────
# DynamoDB key builders
# All keys follow the single-table design
# patterns defined in CLAUDE.md.
# ──────────────────────────────────────────

def user_pk(user_id: str) -> str:
    """PK for any user-scoped record: USER#{user_id}"""
    return f"USER#{user_id}"


def profile_sk() -> str:
    """SK for the user profile record."""
    return "PROFILE"


def agent_sk(agent_id: str) -> str:
    """SK for an agent config record: AGENT#{agent_id}"""
    return f"AGENT#{agent_id}"


def activity_sk() -> str:
    """SK for a new activity record: ACTIVITY#{iso_ts}#{uuid}
    Lexicographic sort on timestamp gives newest-first with ScanIndexForward=False.
    """
    return f"ACTIVITY#{utcnow()}#{new_uuid()}"


def draft_sk() -> str:
    """SK for a new draft record: DRAFT#{iso_ts}#{uuid}"""
    return f"DRAFT#{utcnow()}#{new_uuid()}"


def memory_sk(memory_type: str, key: str) -> str:
    """SK for an agent memory record: MEMORY#{memory_type}#{key}"""
    return f"MEMORY#{memory_type}#{key}"


def contact_sk(identifier: str) -> str:
    """SK for a contact record: CONTACT#{email_or_id}"""
    return f"CONTACT#{identifier}"


def user_status_gsi_pk(user_id: str, status: str) -> str:
    """GSI PK for the activity status-index: USER#{user_id}#STATUS#{status}"""
    return f"USER#{user_id}#STATUS#{status}"


def user_followup_gsi_pk(user_id: str) -> str:
    """GSI PK for the contacts follow_up-index: USER#{user_id}#FOLLOWUP"""
    return f"USER#{user_id}#FOLLOWUP"
