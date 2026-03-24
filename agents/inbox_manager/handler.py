"""
Inbox Manager Agent — Lambda handler.

EventBridge trigger: every 5 minutes
  Event payload: { "user_id": "<cognito_sub>", "agent_id": "inbox_manager" }

Job:
  1. Fetch unread emails from Gmail
  2. Classify each email with Haiku (lead/support/invoice/newsletter/personal/spam)
  3. For leads and support: fetch full body, draft a reply with Sonnet
  4. Upsert a contact record for every unique sender
  5. Mark processed emails as read
  6. Log activity and notify user if drafts are waiting

All agent logic lives in InboxManagerAgent; handler() is just the Lambda shim.
"""
import json
import logging
import os
import re
import sys

import boto3

# AWS Lambda layers are mounted at /opt/python
sys.path.insert(0, "/opt/python")

from base_agent import BaseAgent
from db import (
    get_item, put_item, update_item,
    contacts_table, tokens_table,
)
from gmail_client import GmailClient, extract_email_address
from utils import user_pk, contact_sk, utcnow

logger = logging.getLogger()
logger.setLevel(logging.INFO)


# ──────────────────────────────────────────────────────────────────
# Prompts
# ──────────────────────────────────────────────────────────────────

_CLASSIFICATION_SYSTEM = """You are an email classifier for a small business owner.

Read the subject line, sender name/email, and snippet CAREFULLY before classifying.
Classify each email into exactly one of these categories:

  lead        – A person who has NOT previously bought from the business is
                INQUIRING about services, pricing, availability, or expressing
                interest in hiring / partnering / working with the owner.
                Key signals: "question about your services", "interested in",
                "looking for", "can you help", "how much do you charge",
                "do you offer", "partnership", "collaboration", a VP / Director /
                Manager / Owner asking about what the business does.
                IMPORTANT: Any genuine inquiry about the business = lead, not spam.

  support     – An existing customer, client, or known contact needing help,
                asking a follow-up question, reporting a problem, or continuing
                an ongoing engagement.
                Key signals: "my account", "issue with", "not working", "follow up
                on my order / project", "you worked with us before".

  invoice     – Bills, invoices, payment requests, receipts, or financial
                documents from vendors, contractors, or service providers.
                Key signals: "Invoice #", "Invoice from", "Payment due",
                "Receipt for", dollar amounts in the subject, "billing statement",
                "due date", sender from an accounting / finance team or QuickBooks /
                FreshBooks / Stripe / PayPal.
                IMPORTANT: Subject "Invoice #XXXX" or "Invoice from [Company]" = invoice, never spam.

  newsletter  – Marketing emails, product announcements, blog digests, or bulk
                subscription mail the owner signed up for.
                Key signals: "unsubscribe" in snippet, "[Newsletter]",
                "Weekly roundup", "Issue #", no-reply sender address,
                recognisable newsletter platforms (Substack, Mailchimp, etc.).

  personal    – Emails from people the owner knows personally (friends, family)
                or ambiguous emails that don't clearly fit another category.
                DEFAULT to this when you are uncertain — do not default to spam.

  spam        – Use ONLY for obvious unsolicited commercial solicitation,
                phishing attempts, or random bulk mail with no business relevance.
                Do NOT classify a genuine business inquiry or invoice as spam.
                When in doubt between spam and any other category, choose the
                other category.

Return ONLY a valid JSON array — no markdown fences, no extra text.
Each element must have exactly these fields:
  id            – the message id passed in (copy it exactly)
  category      – one of the six categories above
  sender_name   – the sender's full name (empty string if unknown)
  sender_email  – the sender's bare email address (e.g. alice@example.com)
  company       – sender's company name if determinable, else empty string

Example output:
[
  {"id": "abc123", "category": "lead", "sender_name": "Alice Smith", "sender_email": "alice@acme.com", "company": "Acme Corp"},
  {"id": "def456", "category": "invoice", "sender_name": "Billing Team", "sender_email": "billing@acme.com", "company": "Acme Corp"},
  {"id": "ghi789", "category": "newsletter", "sender_name": "", "sender_email": "news@substack.com", "company": "Substack"}
]"""

_DRAFT_SYSTEM = """You are a professional email assistant for a small business owner.
Draft a reply to the incoming email on behalf of the business owner.
Write in first person ("I" / "we") as the owner.

Tone: {tone}

Business context:
{business_description}

Ideal customer profile:
{ideal_customer}

Guidelines:
- Be concise — 3–5 short paragraphs maximum
- Reference specific details from the email to show you read it
- For a lead: express genuine interest and propose a concrete next step
  (discovery call, product demo, or short meeting)
- For a support email: acknowledge the issue, provide a helpful answer or
  ask one targeted clarifying question
- Do NOT include a subject line — body only
- Do NOT add sign-off placeholders like "[Your Name]"; the owner will personalise
- End with a clear call to action"""


# ──────────────────────────────────────────────────────────────────
# Contact category mapping (email category → contact category)
# ──────────────────────────────────────────────────────────────────

_EMAIL_TO_CONTACT_CATEGORY = {
    "lead": "lead",
    "support": "client",
    "invoice": "vendor",
    "newsletter": "vendor",
    "personal": "personal",
    "spam": "personal",
}

_VALID_CATEGORIES = frozenset(
    {"lead", "support", "invoice", "newsletter", "personal", "spam"}
)


# ──────────────────────────────────────────────────────────────────
# InboxManagerAgent
# ──────────────────────────────────────────────────────────────────

class InboxManagerAgent(BaseAgent):
    """
    Fetches unread Gmail messages, classifies them with Haiku, drafts replies
    for leads and support emails with Sonnet, upserts contacts, and logs all
    activity to the HireNova activity feed.
    """

    # ── Public run() ──────────────────────────────────────────────

    def run(self) -> dict:
        # Step 1 — connect to Gmail
        gmail = self._init_gmail()
        if gmail is None:
            self._log_activity(
                action_type="email_classified",
                summary="Gmail not connected — OAuth setup required",
                details={"error": "no_gmail_tokens"},
            )
            return {"processed": 0, "error": "gmail_not_connected"}

        # Step 2 — fetch unread emails (configurable, default 5 to control LLM costs)
        max_per_run = self._config("max_emails_per_run", 5)
        processed_ids = self._load_processed_ids()
        email_metas_raw = gmail.list_unread(max_results=max_per_run)
        # Filter out already-processed IDs (safety net — mark_as_read is primary mechanism)
        email_metas = [e for e in email_metas_raw if e["id"] not in processed_ids][:max_per_run]

        if not email_metas:
            logger.info("[InboxManager] No new emails for user_id=%s", self.user_id)
            self._log_activity(
                action_type="email_classified",
                summary="No new emails to process",
                details={"processed": 0},
            )
            return {"processed": 0}

        logger.info("[InboxManager] %d unread emails for user_id=%s",
                    len(email_metas), self.user_id)

        # Step 3 — classify all emails in a single Haiku call
        classifications = self._classify_emails(email_metas)

        # Step 4 — process each email
        categories_to_draft = set(
            self._config("categories_to_draft", ["lead", "support"])
        )
        stats: dict = {
            "total": len(email_metas),
            "by_category": {},
            "drafts_created": 0,
        }
        draft_sks: list[str] = []
        new_lead_emails: list[str] = []   # collected for Lead Researcher triggering
        invoice_emails: list[dict] = []   # collected for Invoice Watcher triggering

        for meta, clf in zip(email_metas, classifications):
            category = clf.get("category", "spam")
            if category not in _VALID_CATEGORIES:
                category = "spam"

            # Tally
            stats["by_category"][category] = (
                stats["by_category"].get(category, 0) + 1
            )

            # Upsert contact — returns the sender email if a brand-new lead was created
            new_lead_email = self._upsert_contact(meta, clf)
            if new_lead_email:
                new_lead_emails.append(new_lead_email)

            # Collect invoice emails for Invoice Watcher
            if category == "invoice":
                invoice_emails.append({
                    "email_id": meta["id"],
                    "sender_email": clf.get("sender_email", ""),
                    "sender_name": clf.get("sender_name", ""),
                    "company": clf.get("company", ""),
                })

            # Draft a reply for actionable categories
            if category in categories_to_draft:
                full_email = gmail.get_message(meta["id"])
                if full_email:
                    sk = self._draft_reply(full_email, category, gmail)
                    if sk:
                        draft_sks.append(sk)
                        stats["drafts_created"] += 1

            # Mark as read to prevent reprocessing
            gmail.mark_as_read(meta["id"])

        # Step 5 — log a single activity record for the whole run
        summary = _build_run_summary(stats)
        self._log_activity(
            action_type="email_classified",
            summary=summary,
            details={
                "stats": stats,
                "draft_sks": draft_sks,
            },
        )

        # Step 6 — save processed email IDs to prevent reprocessing
        self._save_processed_ids({m["id"] for m in email_metas})

        # Step 6a — save learned classification patterns to memory
        self._update_classification_memory(classifications)

        # Step 6b — async-trigger Lead Researcher for each brand-new lead contact (only current run)
        for lead_email in new_lead_emails:
            self._invoke_lead_researcher(lead_email)
        if new_lead_emails:
            logger.info(
                "[InboxManager] Triggered Lead Researcher for %d new lead(s): %s",
                len(new_lead_emails), new_lead_emails,
            )

        # Step 6c — async-trigger Invoice Watcher for each invoice email
        for inv in invoice_emails:
            self._invoke_invoice_watcher(inv)
        if invoice_emails:
            logger.info(
                "[InboxManager] Triggered Invoice Watcher for %d invoice(s)",
                len(invoice_emails),
            )

        # Step 7 — notify the user if drafts are waiting for approval
        if draft_sks:
            n = len(draft_sks)
            self._send_notification(
                subject=f"HireNova: {n} reply draft{'s' if n > 1 else ''} ready for review",
                body_text=(
                    f"{summary}\n\n"
                    f"{n} draft reply email{'s' if n > 1 else ''} "
                    f"{'are' if n > 1 else 'is'} waiting for your review "
                    f"and approval in the HireNova dashboard."
                ),
            )

        logger.info("[InboxManager] Complete. %s", summary)
        return stats

    # ── Gmail initialisation ──────────────────────────────────────

    def _init_gmail(self) -> GmailClient | None:
        """
        Load the user's Google OAuth tokens from DynamoDB and build a GmailClient.
        The tokens table uses (user_id, provider) as its key — not the PK/SK
        convention — so we query it directly via boto3.
        """
        resp = tokens_table().get_item(
            Key={"user_id": self.user_id, "provider": "google"}
        )
        token_row = resp.get("Item")
        if not token_row:
            logger.warning("[InboxManager] No Gmail tokens for user_id=%s", self.user_id)
            return None

        token_data = token_row.get("tokens", {})
        try:
            return GmailClient.from_token_item(token_data)
        except Exception as exc:
            logger.error("[InboxManager] GmailClient init failed: %s", exc)
            return None

    # ── Email classification ──────────────────────────────────────

    def _classify_emails(self, email_metas: list[dict]) -> list[dict]:
        """
        Send all email summaries to Haiku in one call.

        Batching keeps latency and cost low — one API call classifies 25 emails.
        Falls back to category="spam" for any email that can't be parsed.
        """
        # Build context from memory
        memory_rules = self._get_memory_dict()
        memory_block = ""
        if memory_rules:
            rules = "\n".join(f"- {k}: {v}" for k, v in list(memory_rules.items())[:15])
            memory_block = f"\n\nLearned classification rules for this user:\n{rules}"

        # Build the batch payload
        batch = json.dumps(
            [
                {
                    "id": e["id"],
                    "subject": e["subject"][:200],
                    "from": e["from"][:200],
                    "snippet": e["snippet"][:300],
                }
                for e in email_metas
            ],
            indent=2,
        )

        # Log first 5 emails so we can verify what data the agent sees
        logger.info("[InboxManager] First 5 emails being classified:")
        for e in email_metas[:5]:
            logger.info(
                "[InboxManager]   subject=%r  from=%r",
                e["subject"][:120],
                e["from"][:120],
            )

        user_msg = (
            f"Classify these {len(email_metas)} emails for a small business owner."
            f"{memory_block}\n\nEmails:\n{batch}"
        )

        # max_tokens must cover all 25 entries: each entry ~60 tokens × 25 = 1500 tokens
        # plus array framing.  Set to 2048 so the JSON array is never truncated.
        result = self._call_llm(
            messages=[{"role": "user", "content": user_msg}],
            system=_CLASSIFICATION_SYSTEM,
            model="haiku",
            max_tokens=2048,
        )

        if result.get("stop_reason") == "max_tokens":
            logger.warning(
                "[InboxManager] Haiku hit max_tokens (%d out) during classification — "
                "JSON may be truncated.  Consider reducing batch size.",
                result.get("output_tokens", 0),
            )

        classifications = _parse_classification_json(result["text"], email_metas)

        # Log per-email classification results for verification
        logger.info("[InboxManager] Classification results:")
        for clf in classifications:
            logger.info(
                "[InboxManager]   id=%s  category=%-12s  from=%s <%s>",
                clf.get("id", "?")[:16],
                clf.get("category", "?"),
                clf.get("sender_name", ""),
                clf.get("sender_email", ""),
            )

        logger.info(
            "[InboxManager] Category summary: %s",
            {c["category"] for c in classifications},
        )
        return classifications

    # ── Reply drafting ────────────────────────────────────────────

    def _draft_reply(
        self,
        full_email: dict,
        category: str,
        gmail: GmailClient,
    ) -> str | None:
        """
        Call Sonnet to write a reply draft, save it to hirenova-drafts,
        and optionally push it to Gmail Drafts as well.

        Returns the hirenova-drafts SK on success, None on failure.
        """
        tone = self.user_profile.get("tone_preference", "professional")
        business_desc = self.user_profile.get("business_description", "a small business")
        ideal_customer = self.user_profile.get("ideal_customer", "")

        # Inject any writing-style memory
        style_memories = [
            m.get("value", "")
            for m in self.memories
            if "MEMORY#writing_style" in m.get("SK", "")
        ]
        style_block = ""
        if style_memories:
            style_block = (
                "\n\nAdditional writing style notes from past behaviour:\n"
                + "\n".join(f"- {s}" for s in style_memories[:5])
            )

        system = _DRAFT_SYSTEM.format(
            tone=tone,
            business_description=business_desc,
            ideal_customer=ideal_customer,
        ) + style_block

        user_msg = (
            f"Draft a {category} reply to this email.\n\n"
            f"From: {full_email['from']}\n"
            f"Subject: {full_email['subject']}\n"
            f"Date: {full_email['date']}\n\n"
            f"{full_email['body']}"
        )

        try:
            result = self._call_llm(
                messages=[{"role": "user", "content": user_msg}],
                system=system,
                model="sonnet",
                max_tokens=600,
            )
        except Exception as exc:
            logger.error("[InboxManager] Draft LLM call failed: %s", exc)
            return None

        reply_body = result["text"].strip()
        original_subject = full_email.get("subject", "")
        reply_subject = (
            original_subject
            if original_subject.lower().startswith("re:")
            else f"Re: {original_subject}"
        )
        recipient = full_email.get("from_email") or extract_email_address(
            full_email.get("from", "")
        )

        # Save to hirenova-drafts (approval queue)
        sk = self._create_draft(
            draft_type="email_reply",
            subject=reply_subject,
            recipient=recipient,
            body=reply_body,
            context={
                "original_email_id": full_email["id"],
                "original_thread_id": full_email.get("thread_id", ""),
                "original_subject": original_subject,
                "original_from": full_email.get("from", ""),
                "category": category,
                "tokens_used": result["output_tokens"],
            },
        )

        # Also push as a Gmail draft when agent is in auto mode
        if self._is_auto():
            gmail.create_gmail_draft(
                to=recipient,
                subject=reply_subject,
                body=reply_body,
                reply_to_thread_id=full_email.get("thread_id"),
            )

        logger.info("[InboxManager] Draft created for %s (category=%s)", recipient, category)
        return sk

    # ── Contact upsert ────────────────────────────────────────────

    def _upsert_contact(self, email_meta: dict, clf: dict) -> str | None:
        """
        Create a new contact record or bump last_interaction_at + interaction_count
        on an existing one.

        Spammy senders are intentionally skipped to keep the contacts table clean.

        Returns:
            The sender's email address if a brand-new lead contact was created
            (so the caller can trigger Lead Researcher), otherwise None.
        """
        category = clf.get("category", "spam")
        if category == "spam":
            return None

        sender_email = clf.get("sender_email") or extract_email_address(
            email_meta.get("from", "")
        )
        if not sender_email:
            return None

        pk = user_pk(self.user_id)
        sk = contact_sk(sender_email.lower())
        now = utcnow()
        contact_category = _EMAIL_TO_CONTACT_CATEGORY.get(category, "personal")

        existing = get_item(contacts_table, pk, sk)

        if existing:
            # Keep category as "lead" if it was already a lead (don't downgrade)
            update_expr = (
                "SET last_interaction_at = :ts, "
                "interaction_count = interaction_count + :one, "
                "updated_at = :ts"
            )
            expr_vals: dict = {":ts": now, ":one": 1}

            was_lead = existing.get("category") == "lead"
            # Upgrade to lead if we now know this sender is a lead
            if contact_category == "lead" and not was_lead:
                update_expr += ", category = :cat"
                expr_vals[":cat"] = "lead"
                update_item(contacts_table, pk, sk, update_expr, expr_vals)
                return sender_email.lower()  # newly-upgraded lead → trigger research

            update_item(contacts_table, pk, sk, update_expr, expr_vals)

            # Re-trigger Lead Scout if this existing lead has never been researched
            if was_lead and not existing.get("research_summary"):
                return sender_email.lower()

            return None  # existing researched contact — no re-research needed
        else:
            put_item(contacts_table, {
                "PK": pk,
                "SK": sk,
                "name": clf.get("sender_name", ""),
                "email": sender_email.lower(),
                "company": clf.get("company", ""),
                "source": "email",
                "category": contact_category,
                "last_interaction_at": now,
                "interaction_count": 1,
                "follow_up_status": "none",
                "notes": [],
                "created_at": now,
                "updated_at": now,
            })
            # Return email only for brand-new lead contacts
            return sender_email.lower() if contact_category == "lead" else None

    def _invoke_lead_researcher(self, contact_email: str) -> None:
        """
        Asynchronously invoke the Lead Researcher Lambda for a new lead contact.

        Uses InvocationType='Event' so the Inbox Manager doesn't wait for the
        research to complete — it fires and forgets. The Lead Researcher runs
        independently and writes results back to the contact record.
        """
        function_name = os.environ.get("LEAD_RESEARCHER_FUNCTION")
        if not function_name:
            logger.warning(
                "[InboxManager] LEAD_RESEARCHER_FUNCTION not set — "
                "skipping Lead Researcher trigger for %s", contact_email,
            )
            return

        payload = json.dumps({
            "user_id": self.user_id,
            "agent_id": "lead_researcher",
            "contact_email": contact_email,
        })

        try:
            boto3.client("lambda").invoke(
                FunctionName=function_name,
                InvocationType="Event",  # async — do not wait for result
                Payload=payload,
            )
            logger.info(
                "[InboxManager] Triggered Lead Researcher for new lead: %s", contact_email,
            )
        except Exception as exc:
            # Non-fatal — Inbox Manager run should succeed even if trigger fails
            logger.error(
                "[InboxManager] Failed to invoke Lead Researcher for %s: %s",
                contact_email, exc,
            )

    def _invoke_invoice_watcher(self, invoice_meta: dict) -> None:
        """
        Asynchronously invoke the Invoice Watcher Lambda for an email classified
        as 'invoice'. Uses InvocationType='Event' (fire-and-forget) so the Inbox
        Manager does not wait for extraction and tracking to complete.
        """
        function_name = os.environ.get("INVOICE_WATCHER_FUNCTION")
        if not function_name:
            logger.warning(
                "[InboxManager] INVOICE_WATCHER_FUNCTION not set — "
                "skipping Invoice Watcher trigger for email_id=%s",
                invoice_meta.get("email_id"),
            )
            return

        payload = json.dumps({
            "user_id": self.user_id,
            "agent_id": "invoice_watcher",
            "email_id": invoice_meta["email_id"],
            "sender_email": invoice_meta["sender_email"],
            "sender_name": invoice_meta["sender_name"],
            "company": invoice_meta["company"],
        })

        try:
            boto3.client("lambda").invoke(
                FunctionName=function_name,
                InvocationType="Event",  # async — do not wait for result
                Payload=payload,
            )
            logger.info(
                "[InboxManager] Triggered Invoice Watcher for email_id=%s vendor=%s",
                invoice_meta.get("email_id"), invoice_meta.get("sender_email"),
            )
        except Exception as exc:
            # Non-fatal — Inbox Manager run succeeds even if trigger fails
            logger.error(
                "[InboxManager] Failed to invoke Invoice Watcher for email_id=%s: %s",
                invoice_meta.get("email_id"), exc,
            )

    # ── Processed email ID tracking ───────────────────────────────

    def _load_processed_ids(self) -> set:
        """
        Return the set of Gmail message IDs processed in previous runs.
        Stored in agent memory as a JSON-encoded list under memory_type=processed_emails.
        """
        for mem in self.memories:
            if mem.get("SK", "").endswith("#processed_emails#id_set"):
                try:
                    return set(json.loads(mem.get("value", "[]")))
                except (json.JSONDecodeError, TypeError):
                    return set()
        return set()

    def _save_processed_ids(self, new_ids: set) -> None:
        """
        Merge new_ids with the existing processed ID set and persist it.
        Capped at 1000 entries to prevent unbounded growth.
        """
        existing = self._load_processed_ids()
        combined = list(existing | new_ids)
        if len(combined) > 1000:
            combined = combined[-1000:]  # keep most recently added
        self._save_memory(
            memory_type="processed_emails",
            key="id_set",
            value=json.dumps(combined),
            confidence=1.0,
        )

    # ── Agent memory ──────────────────────────────────────────────

    def _update_classification_memory(self, classifications: list[dict]) -> None:
        """
        Persist classification patterns so future runs are smarter.

        Saves one memory entry per sender domain for lead/support/invoice
        senders — these patterns are the most valuable to remember.
        """
        seen_domains: set[str] = set()

        for clf in classifications:
            category = clf.get("category", "")
            if category not in {"lead", "support", "invoice"}:
                continue

            sender_email = clf.get("sender_email", "")
            if "@" not in sender_email:
                continue

            domain = sender_email.split("@", 1)[1].lower()
            if domain in seen_domains or not domain:
                continue

            seen_domains.add(domain)
            self._save_memory(
                memory_type="email_pattern",
                key=domain,
                value=(
                    f"Emails from @{domain} are typically '{category}'. "
                    f"Example: {clf.get('sender_name', 'unknown sender')} — "
                    f"{clf.get('company', 'unknown company')}."
                ),
                confidence=0.6,
            )


# ──────────────────────────────────────────────────────────────────
# Module-level helpers
# ──────────────────────────────────────────────────────────────────

def _parse_classification_json(
    raw_text: str,
    email_metas: list[dict],
) -> list[dict]:
    """
    Robustly parse Haiku's classification response.

    Haiku occasionally wraps JSON in markdown fences or adds commentary.
    We strip everything outside the outermost [...] array, then parse.
    If parsing fails completely, every email falls back to category="spam".
    """
    # Strip markdown code fences
    text = re.sub(r"```(?:json)?", "", raw_text).strip()

    # Find the outermost JSON array
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1 or end <= start:
        logger.warning("[InboxManager] Could not find JSON array in classification response")
        return _fallback_classifications(email_metas)

    try:
        parsed: list[dict] = json.loads(text[start: end + 1])
    except json.JSONDecodeError as exc:
        logger.warning("[InboxManager] JSON parse error in classification: %s", exc)
        return _fallback_classifications(email_metas)

    # Build lookup by id so ordering is preserved even if Haiku reordered
    by_id = {item.get("id"): item for item in parsed if isinstance(item, dict)}

    result = []
    for meta in email_metas:
        clf = by_id.get(meta["id"])
        if clf and clf.get("category") in _VALID_CATEGORIES:
            result.append(clf)
        else:
            # Fallback for any email that Haiku missed or gave an invalid category
            result.append({
                "id": meta["id"],
                "category": "spam",
                "sender_name": "",
                "sender_email": extract_email_address(meta.get("from", "")),
                "company": "",
            })

    return result


def _fallback_classifications(email_metas: list[dict]) -> list[dict]:
    """Return safe spam classifications for all emails when parsing fails."""
    return [
        {
            "id": m["id"],
            "category": "spam",
            "sender_name": "",
            "sender_email": extract_email_address(m.get("from", "")),
            "company": "",
        }
        for m in email_metas
    ]


def _build_run_summary(stats: dict) -> str:
    """
    Build a human-readable one-liner for the activity feed.

    Example: "Processed 8 new emails: 2 leads, 1 support, 3 newsletters, 2 spam"
    """
    total = stats["total"]
    by_cat = stats["by_category"]
    parts = []
    for cat in ("lead", "support", "invoice", "newsletter", "personal", "spam"):
        count = by_cat.get(cat, 0)
        if count:
            label = cat if count == 1 else f"{cat}s"
            parts.append(f"{count} {label}")

    cat_str = ", ".join(parts) if parts else "none"
    email_word = "email" if total == 1 else "emails"
    return f"Processed {total} new {email_word}: {cat_str}"


# ──────────────────────────────────────────────────────────────────
# Lambda entry point
# ──────────────────────────────────────────────────────────────────

def handler(event: dict, context) -> dict:
    """
    EventBridge calls this every 5 minutes with:
      { "user_id": "<cognito_sub>", "agent_id": "inbox_manager" }

    Can also be invoked manually from the dashboard via POST /agents/{id}/run,
    in which case the API handler wraps the same payload format.
    """
    user_id = event.get("user_id") or os.environ.get("DEFAULT_USER_ID", "")
    agent_id = event.get("agent_id", "inbox_manager")

    if not user_id:
        logger.error("[InboxManager] handler called without user_id and DEFAULT_USER_ID not set")
        return {"statusCode": 400, "body": {"error": "user_id required"}}

    logger.info("[InboxManager] Starting for user_id=%s agent_id=%s", user_id, agent_id)

    try:
        agent = InboxManagerAgent(user_id=user_id, agent_id=agent_id)
        result = agent.execute()
        return {"statusCode": 200, "body": result}
    except Exception as exc:
        logger.exception("[InboxManager] Unhandled error for user_id=%s", user_id)
        return {"statusCode": 500, "body": {"error": str(exc)}}
