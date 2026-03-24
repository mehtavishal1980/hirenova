"""
Follow-Up Agent — Lambda handler.

EventBridge trigger: twice daily (9 AM and 2 PM UTC).
  Event payload: { "user_id": "<cognito_sub>", "agent_id": "follow_up" }

Job:
  1. Find contacts due for follow-up via two passes:
       a. GSI query — contacts explicitly scheduled (follow_up_due_at <= now)
       b. Cold-lead scan — lead contacts whose last_interaction_at has aged past
          the configured first_follow_up_days threshold
  2. For each contact due, fetch the recent email thread from Gmail
  3. Draft a personalised follow-up using Sonnet, varying content by sequence
     number (check-in → value-add → break-up)
  4. Save each draft to hirenova-drafts (status = "pending")
  5. Update the contact: increment follow_up_count, set next follow_up_due_at
     or mark as sent_max when max_follow_ups is reached
  6. Log a single activity record and notify the user

Config options (stored on the agent record in hirenova-agents):
  first_follow_up_days:   int   — days after last interaction for first follow-up  (default 3)
  second_follow_up_days:  int   — days between 1st and 2nd follow-up              (default 7)
  third_follow_up_days:   int   — days between 2nd and 3rd follow-up              (default 14)
  max_follow_ups:         int   — total follow-up attempts before giving up        (default 3)
  tone:                   str   — "friendly" | "professional" | "urgent"           (default "friendly")
  max_contacts_per_run:   int   — safety cap per Lambda invocation                 (default 20)
"""
import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Optional

sys.path.insert(0, "/opt/python")

import boto3
from boto3.dynamodb.conditions import Attr, Key

from base_agent import BaseAgent
from db import (
    contacts_table, tokens_table,
    get_item, put_item, update_item, query_pk,
)
from gmail_client import GmailClient, extract_email_address
from utils import (
    user_pk, contact_sk, utcnow, utcnow_dt,
    user_followup_gsi_pk,
)

logger = logging.getLogger()
logger.setLevel(logging.INFO)


# ──────────────────────────────────────────────────────────────────
# Prompt templates
# ──────────────────────────────────────────────────────────────────

_BASE_SYSTEM = """You are a professional email assistant for a small business owner.
Draft a follow-up email on their behalf — write in first person as the owner.

Tone: {tone}

Business context:
{business_description}

Ideal customer profile:
{ideal_customer}

{sequence_instructions}

Rules:
- Body only — no subject line in your output
- No placeholder text like [Your Name] or [Company]; the owner will personalise
- Be concise: 2–4 short paragraphs
- End with one clear, low-friction call to action"""

# Per-sequence instructions injected into the system prompt
_SEQUENCE_INSTRUCTIONS = {
    1: """This is the FIRST follow-up (friendly check-in).
- Assume the contact is simply busy, not disinterested
- Reference a specific detail from the original conversation
- Ask one gentle open-ended question (e.g., "Did you get a chance to look this over?")
- Keep it light and conversational""",

    2: """This is the SECOND follow-up (value-add).
- Acknowledge that the contact may be busy — keep it brief
- Add something new: a relevant insight, a short case study, a useful question, or a
  specific offer tailored to their apparent situation
- Reinforce why you reached out by connecting it to their world
- End with a direct but easy ask (e.g., "Worth a 15-minute call this week?")""",

    3: """This is the THIRD and FINAL follow-up (break-up email).
- Be direct and respectful — acknowledge this is your last outreach
- Make it easy for them to respond with a simple yes or no
- Offer to close the loop entirely if this isn't a fit
- Keep it short: 2 paragraphs maximum
- Example closing: "If now isn't a good time, just say the word and I won't follow up again."
  Adapt this to match the configured tone.""",
}

# Fallback for follow-up #4+ (should rarely occur with max_follow_ups ≤ 3)
_SEQUENCE_INSTRUCTIONS_FALLBACK = """This is a follow-up email.
- Be brief and respectful
- Ask if there is anything you can do to move the conversation forward"""


# ──────────────────────────────────────────────────────────────────
# FollowUpAgent
# ──────────────────────────────────────────────────────────────────

class FollowUpAgent(BaseAgent):
    """
    Identifies cold lead conversations and drafts personalised follow-up emails.
    """

    # ── Public run() ──────────────────────────────────────────────

    def run(self) -> dict:
        # 1 — Gmail connection (needed for thread context; proceed without it
        #     if not connected — we'll draft with whatever context we have)
        gmail = self._init_gmail()

        # 2 — Find contacts due for follow-up
        contacts_due = self._find_contacts_due()

        if not contacts_due:
            logger.info("[FollowUp] No contacts due for user_id=%s", self.user_id)
            self._log_activity(
                action_type="follow_up_identified",
                summary="No conversations due for follow-up",
                details={"checked": 0},
            )
            return {"processed": 0, "drafts_created": 0}

        logger.info("[FollowUp] %d contact(s) due for user_id=%s",
                    len(contacts_due), self.user_id)

        # 3 — Draft follow-ups
        max_per_run = self._config("max_contacts_per_run", 20)
        contacts_due = contacts_due[:max_per_run]

        draft_sks: list[str] = []
        processed: list[dict] = []
        skipped = 0

        for contact in contacts_due:
            email = contact.get("email", "")
            if not email:
                skipped += 1
                continue

            follow_up_num = int(contact.get("follow_up_count", 0)) + 1
            thread_context = self._fetch_thread_context(email, gmail)

            sk = self._draft_followup(contact, follow_up_num, thread_context)
            if sk:
                draft_sks.append(sk)
                self._update_contact_after_followup(contact, follow_up_num)
                processed.append(contact)
            else:
                skipped += 1

        # 4 — Log activity
        n_drafts = len(draft_sks)
        n_processed = len(processed)
        summary = (
            f"Found {n_processed} conversation{'s' if n_processed != 1 else ''} "
            f"needing follow-up"
            + (f"; {n_drafts} draft{'s' if n_drafts != 1 else ''} created" if n_drafts else "")
        )
        self._log_activity(
            action_type="follow_up_identified",
            summary=summary,
            details={
                "contacts_due": len(contacts_due),
                "drafts_created": n_drafts,
                "skipped": skipped,
                "contact_emails": [c.get("email") for c in processed],
            },
        )

        # 5 — Save writing-style memory if we haven't already
        self._ensure_writing_style_memory()

        # 6 — Notify user
        if draft_sks:
            self._notify_user(n_drafts, processed)

        logger.info("[FollowUp] Complete. %s", summary)
        return {"processed": n_processed, "drafts_created": n_drafts}

    # ── Gmail initialisation ──────────────────────────────────────

    def _init_gmail(self) -> Optional[GmailClient]:
        """Load OAuth tokens and build GmailClient. Returns None on failure."""
        resp = tokens_table().get_item(
            Key={"user_id": self.user_id, "provider": "google"}
        )
        token_row = resp.get("Item")
        if not token_row:
            logger.warning("[FollowUp] No Gmail tokens for user_id=%s", self.user_id)
            return None
        try:
            return GmailClient.from_token_item(token_row.get("tokens", {}))
        except Exception as exc:
            logger.error("[FollowUp] GmailClient init failed: %s", exc)
            return None

    # ── Contact discovery ─────────────────────────────────────────

    def _find_contacts_due(self) -> list[dict]:
        """
        Identify contacts that need a follow-up using two passes.

        Pass 1 — GSI query (fast path):
            Contacts with user_followup set and follow_up_due_at <= now.
            These were explicitly scheduled by a previous agent run.

        Pass 2 — Cold-lead scan (safety net):
            Lead contacts whose last_interaction_at has aged past the
            first_follow_up_days threshold, created within fresh_contacts_only_days
            (default 7) to avoid scanning the full contacts history.

        Returns a deduplicated list, newest-first by follow_up_due_at / last_interaction_at.
        """
        now = utcnow()
        first_days = int(self._config("first_follow_up_days", 3))

        # ── Pass 1: GSI ───────────────────────────────────────────
        scheduled = self._query_followup_gsi(now)
        seen_emails = {c.get("email", "").lower() for c in scheduled}

        # ── Pass 2: Cold-lead scan ────────────────────────────────
        cutoff = (utcnow_dt() - timedelta(days=first_days)).strftime(
            "%Y-%m-%dT%H:%M:%S.000Z"
        )
        fresh_days = int(self._config("fresh_contacts_only_days", 7))
        fresh_since = (utcnow_dt() - timedelta(days=fresh_days)).strftime(
            "%Y-%m-%dT%H:%M:%S.000Z"
        )
        cold_leads = self._scan_cold_leads(cutoff, seen_emails, fresh_since)

        combined = scheduled + cold_leads
        logger.info(
            "[FollowUp] Found %d scheduled + %d cold leads = %d total",
            len(scheduled), len(cold_leads), len(combined),
        )
        return combined

    def _query_followup_gsi(self, now_iso: str) -> list[dict]:
        """
        Query the follow_up-index GSI for contacts with follow_up_due_at <= now.

        Uses a range condition on the sort key (boto3 Key.lte) which is not
        supported by the generic query_gsi helper, so we query boto3 directly.
        """
        gsi_pk = user_followup_gsi_pk(self.user_id)
        try:
            resp = contacts_table().query(
                IndexName="follow_up-index",
                KeyConditionExpression=(
                    Key("user_followup").eq(gsi_pk)
                    & Key("follow_up_due_at").lte(now_iso)
                ),
                Limit=50,
            )
        except Exception as exc:
            logger.warning("[FollowUp] GSI query failed: %s", exc)
            return []

        from db import _sanitize  # noqa: PLC0415
        return _sanitize(resp.get("Items", []))

    def _scan_cold_leads(
        self,
        cutoff_iso: str,
        exclude_emails: set[str],
        fresh_since_iso: str = "",
    ) -> list[dict]:
        """
        Scan lead contacts whose last_interaction_at predates the cutoff
        and haven't been explicitly scheduled in the GSI.

        fresh_since_iso: when set, only include contacts whose created_at is
        on or after this timestamp. Defaults to 7 days ago (via config
        fresh_contacts_only_days) to avoid scanning the full contacts history.

        Uses a DynamoDB FilterExpression so we only pull lead contacts back
        from the table, but date comparison is done in Python since
        DynamoDB can't filter on non-key attributes with range conditions.
        """
        pk = user_pk(self.user_id)
        try:
            resp = contacts_table().query(
                KeyConditionExpression=(
                    Key("PK").eq(pk)
                    & Key("SK").begins_with("CONTACT#")
                ),
                FilterExpression=(
                    Attr("category").eq("lead")
                    & (
                        Attr("follow_up_status").not_exists()
                        | Attr("follow_up_status").is_in(["none", "due"])
                    )
                ),
                Limit=200,
            )
        except Exception as exc:
            logger.warning("[FollowUp] Cold-lead scan failed: %s", exc)
            return []

        from db import _sanitize  # noqa: PLC0415
        items = _sanitize(resp.get("Items", []))

        cold = []
        for contact in items:
            email = contact.get("email", "").lower()
            if email in exclude_emails:
                continue
            # Skip if already at max follow-ups
            max_fu = int(self._config("max_follow_ups", 3))
            if int(contact.get("follow_up_count", 0)) >= max_fu:
                continue
            last = contact.get("last_interaction_at", "")
            if not (last and last < cutoff_iso):
                continue
            # Only include contacts created within fresh_since_iso window (default 7 days)
            if fresh_since_iso:
                created = contact.get("created_at", "")
                if created and created < fresh_since_iso:
                    continue
            cold.append(contact)

        return cold

    # ── Thread context ────────────────────────────────────────────

    def _fetch_thread_context(
        self,
        contact_email: str,
        gmail: Optional[GmailClient],
    ) -> str:
        """
        Build a readable conversation snippet for the follow-up prompt.

        Strategy:
          1. If Gmail is connected, search for recent messages to/from the contact.
             If the latest message is part of a thread, fetch the full thread.
          2. If Gmail is unavailable or search returns nothing, return a minimal
             context string so drafting can still proceed.
        """
        if gmail is None:
            return f"No email thread available. Contact email: {contact_email}."

        # Search for recent correspondence with this contact
        messages = gmail.search_messages(
            query=f"from:{contact_email} OR to:{contact_email}",
            max_results=1,
        )

        if not messages:
            return (
                f"No email thread found for {contact_email}. "
                f"Draft a general follow-up based on the contact's profile."
            )

        latest = messages[0]
        thread_id = latest.get("thread_id", "")

        # Prefer the full thread view if available
        if thread_id:
            thread_msgs = gmail.get_thread_messages(thread_id, max_messages=4)
            if thread_msgs:
                return _format_thread(thread_msgs)

        # Fallback: just the single latest message
        full_msg = gmail.get_message(latest["id"])
        if full_msg:
            return _format_thread([full_msg])

        return (
            f"Latest email subject: {latest.get('subject', '(unknown)')}\n"
            f"Snippet: {latest.get('snippet', '')}"
        )

    # ── Draft creation ────────────────────────────────────────────

    def _draft_followup(
        self,
        contact: dict,
        follow_up_num: int,
        thread_context: str,
    ) -> Optional[str]:
        """
        Call Sonnet to draft the follow-up and save it to hirenova-drafts.

        The system prompt varies by follow-up sequence number:
          1 → gentle check-in
          2 → value-add message
          3 → break-up email

        Returns the draft SK on success, None on failure.
        """
        tone = self._config("tone") or self.user_profile.get("tone_preference", "friendly")
        business_desc = self.user_profile.get("business_description", "a small business")
        ideal_customer = self.user_profile.get("ideal_customer", "")

        sequence_instructions = _SEQUENCE_INSTRUCTIONS.get(
            follow_up_num, _SEQUENCE_INSTRUCTIONS_FALLBACK
        )

        # Inject writing-style memories if available
        style_notes = self._get_writing_style_notes()

        system = _BASE_SYSTEM.format(
            tone=tone,
            business_description=business_desc,
            ideal_customer=ideal_customer,
            sequence_instructions=sequence_instructions,
        )
        if style_notes:
            system += f"\n\nPast writing style observations:\n{style_notes}"

        # Build the user turn
        contact_name = contact.get("name") or contact.get("email", "")
        company = contact.get("company", "")
        research_summary = contact.get("research_summary", "")

        user_msg_parts = [
            f"Contact: {contact_name}"
            + (f" at {company}" if company else ""),
            f"This is follow-up #{follow_up_num}.",
        ]
        if research_summary:
            user_msg_parts.append(f"Research notes: {research_summary}")
        user_msg_parts.append(f"\nRecent email thread:\n{thread_context}")
        user_msg = "\n".join(user_msg_parts)

        try:
            result = self._call_llm(
                messages=[{"role": "user", "content": user_msg}],
                system=system,
                model="sonnet",
                max_tokens=500,
            )
        except Exception as exc:
            logger.error("[FollowUp] LLM call failed for %s: %s",
                         contact.get("email"), exc)
            return None

        body = result["text"].strip()
        if not body:
            logger.warning("[FollowUp] Empty draft body for %s", contact.get("email"))
            return None

        # Build a subject line
        subject = _build_followup_subject(thread_context, contact_name, follow_up_num)

        sk = self._create_draft(
            draft_type="follow_up_email",
            subject=subject,
            recipient=contact.get("email", ""),
            body=body,
            context={
                "contact_name": contact_name,
                "company": company,
                "follow_up_num": follow_up_num,
                "thread_context_snippet": thread_context[:400],
                "tokens_used": result["output_tokens"],
            },
        )
        logger.info("[FollowUp] Draft created for %s (follow-up #%d)",
                    contact.get("email"), follow_up_num)
        return sk

    # ── Contact state update ──────────────────────────────────────

    def _update_contact_after_followup(
        self,
        contact: dict,
        follow_up_num: int,
    ) -> None:
        """
        Update the contact record after a follow-up draft is created.

        Increments follow_up_count and either:
          • Schedules the next follow-up (sets follow_up_due_at + user_followup GSI key)
          • Marks the contact as sent_max and removes it from the GSI
        """
        pk = user_pk(self.user_id)
        sk = contact_sk(contact["email"].lower())
        now = utcnow()
        now_dt = utcnow_dt()

        max_follow_ups = int(self._config("max_follow_ups", 3))
        second_days = int(self._config("second_follow_up_days", 7))
        third_days = int(self._config("third_follow_up_days", 14))

        # Choose the interval for the *next* follow-up
        days_until_next = {1: second_days, 2: third_days}.get(follow_up_num, third_days)

        if follow_up_num >= max_follow_ups:
            # Reached the limit — remove from GSI and stop scheduling
            update_item(
                contacts_table,
                pk=pk, sk=sk,
                update_expr=(
                    "SET follow_up_status = :s, "
                    "follow_up_count = :cnt, "
                    "updated_at = :ts "
                    "REMOVE user_followup, follow_up_due_at"
                ),
                expr_attr_values={
                    ":s": "sent_max",
                    ":cnt": follow_up_num,
                    ":ts": now,
                },
            )
            logger.info(
                "[FollowUp] Max follow-ups reached for %s — marked sent_max",
                contact.get("email"),
            )
        else:
            # Schedule the next follow-up
            next_due = (now_dt + timedelta(days=days_until_next)).strftime(
                "%Y-%m-%dT%H:%M:%S.000Z"
            )
            gsi_pk = user_followup_gsi_pk(self.user_id)
            update_item(
                contacts_table,
                pk=pk, sk=sk,
                update_expr=(
                    "SET follow_up_status = :s, "
                    "follow_up_count = :cnt, "
                    "follow_up_due_at = :due, "
                    "user_followup = :gsi_pk, "
                    "updated_at = :ts"
                ),
                expr_attr_values={
                    ":s": "due",
                    ":cnt": follow_up_num,
                    ":due": next_due,
                    ":gsi_pk": gsi_pk,
                    ":ts": now,
                },
            )
            logger.info(
                "[FollowUp] Scheduled next follow-up for %s on %s",
                contact.get("email"), next_due,
            )

    # ── Memory helpers ────────────────────────────────────────────

    def _get_writing_style_notes(self) -> str:
        """Return up to 5 writing-style memory values as a bullet list."""
        notes = [
            m.get("value", "")
            for m in self.memories
            if "MEMORY#writing_style" in m.get("SK", "")
        ]
        if not notes:
            return ""
        return "\n".join(f"- {n}" for n in notes[:5])

    def _ensure_writing_style_memory(self) -> None:
        """
        Save a writing-style memory entry for follow-up emails if one doesn't
        already exist, derived from the configured tone and business context.

        This is a bootstrap record — it will be enriched by future agents that
        observe the user actually editing/approving follow-up drafts.
        """
        sk_key = "follow_up"
        existing = [
            m for m in self.memories
            if m.get("SK", "").endswith(f"#writing_style#{sk_key}")
        ]
        if existing:
            return  # already have one

        tone = self._config("tone") or self.user_profile.get("tone_preference", "friendly")
        self._save_memory(
            memory_type="writing_style",
            key=sk_key,
            value=(
                f"Follow-up emails use a {tone} tone. "
                f"Sequence: check-in (day {self._config('first_follow_up_days', 3)}), "
                f"value-add (day {self._config('second_follow_up_days', 7)}), "
                f"break-up (day {self._config('third_follow_up_days', 14)})."
            ),
            confidence=0.5,
        )

    # ── Notification ──────────────────────────────────────────────

    def _notify_user(self, n_drafts: int, processed_contacts: list[dict]) -> None:
        """Send an SES summary email listing follow-up drafts ready for review."""
        contact_lines = "\n".join(
            "  • "
            + (c.get("name") or c.get("email", ""))
            + (f" at {c['company']}" if c.get("company") else "")
            + f" (follow-up #{int(c.get('follow_up_count', 0)) + 1})"
            for c in processed_contacts
        )

        body = (
            f"{n_drafts} follow-up draft{'s' if n_drafts != 1 else ''} "
            f"{'are' if n_drafts != 1 else 'is'} ready for your review "
            f"in the HireNova dashboard.\n\n"
            f"Conversations:\n{contact_lines}\n\n"
            f"Review, edit, and approve each draft before it gets sent."
        )

        self._send_notification(
            subject=(
                f"HireNova: {n_drafts} follow-up "
                f"draft{'s' if n_drafts != 1 else ''} ready for review"
            ),
            body_text=body,
        )


# ──────────────────────────────────────────────────────────────────
# Module-level helpers
# ──────────────────────────────────────────────────────────────────

def _format_thread(messages: list[dict]) -> str:
    """
    Format a list of email message dicts into a readable thread context string
    for injection into the Sonnet prompt.

    Uses snippet when body is empty, caps each message body at 800 chars to
    keep the overall context manageable.
    """
    parts = []
    for msg in messages:
        body = (msg.get("body") or msg.get("snippet") or "").strip()
        parts.append(
            f"Date:    {msg.get('date', 'unknown')}\n"
            f"From:    {msg.get('from', 'unknown')}\n"
            f"Subject: {msg.get('subject', '(no subject)')}\n"
            f"\n{body[:800]}"
        )
    return "\n\n" + ("─" * 50 + "\n\n").join(parts)


def _build_followup_subject(
    thread_context: str,
    contact_name: str,
    follow_up_num: int,
) -> str:
    """
    Derive a follow-up subject line from the thread context.

    Tries to find a "Subject: ..." line in the thread context and prefix it
    with "Re:" for continuity. Falls back to a generic subject.
    """
    import re
    match = re.search(r"Subject:\s*(.+)", thread_context)
    if match:
        original = match.group(1).strip()
        if original.lower().startswith("re:"):
            return original
        return f"Re: {original}"

    # Generic fallback
    ordinal = {1: "Following up", 2: "One more thought", 3: "Last note"}.get(
        follow_up_num, "Following up"
    )
    return f"{ordinal} — {contact_name}" if contact_name else ordinal


# ──────────────────────────────────────────────────────────────────
# Lambda entry point
# ──────────────────────────────────────────────────────────────────

def handler(event: dict, context) -> dict:
    """
    EventBridge invokes this twice daily with:
      { "user_id": "<cognito_sub>", "agent_id": "follow_up" }

    Can also be triggered on-demand via POST /agents/follow_up/run
    with the same payload.
    """
    user_id = event.get("user_id") or os.environ.get("DEFAULT_USER_ID", "")
    agent_id = event.get("agent_id", "follow_up")

    if not user_id:
        logger.error("[FollowUp] handler called without user_id and DEFAULT_USER_ID not set")
        return {"statusCode": 400, "body": {"error": "user_id required"}}

    logger.info("[FollowUp] Starting for user_id=%s", user_id)

    try:
        agent = FollowUpAgent(user_id=user_id, agent_id=agent_id)
        result = agent.execute()
        return {"statusCode": 200, "body": result}
    except Exception as exc:
        logger.exception("[FollowUp] Unhandled error for user_id=%s", user_id)
        return {"statusCode": 500, "body": {"error": str(exc)}}
