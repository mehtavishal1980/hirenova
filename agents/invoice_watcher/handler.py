"""
Invoice Watcher Agent — Lambda handler.

Event-driven: invoked by the Inbox Manager when an email is classified as 'invoice'.

Supported event shapes:

  Shape A — single invoice (from Inbox Manager):
    {
      "user_id":      "<cognito_sub>",
      "agent_id":     "invoice_watcher",
      "email_id":     "<gmail_message_id>",
      "sender_email": "billing@vendor.com",
      "sender_name":  "Vendor Corp Billing",
      "company":      "Vendor Corp"
    }

  Shape B — periodic overdue scan (e.g. scheduled EventBridge rule):
    {
      "user_id":  "<cognito_sub>",
      "agent_id": "invoice_watcher",
      "mode":     "overdue_scan"
    }

Job:
  1. Fetch the full invoice email from Gmail (Shape A)
  2. Use Haiku to extract structured details: amount, due_date, invoice_number,
     vendor_name, currency, description, is_receipt
  3. Upsert the vendor as a contact in hirenova-contacts with invoice tracking fields
  4. Append a human-readable invoice note to the contact's notes list
  5. Check if the invoice is overdue (due_date < today, non-receipt only)
  6. If overdue → draft a polite payment acknowledgment email with Sonnet
  7. Log activity (action_type: "invoice_tracked")
  8. Notify the user via SES when an overdue invoice draft is ready

Config options (stored on the agent record in hirenova-agents):
  max_invoices_per_scan: int — cap for overdue_scan mode (default 20)
"""
import json
import logging
import os
import re
import sys
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Optional

import boto3

sys.path.insert(0, "/opt/python")

from base_agent import BaseAgent
from db import (
    contacts_table, tokens_table,
    get_item, put_item, update_item,
)
from gmail_client import GmailClient
from utils import user_pk, contact_sk, utcnow, utcnow_dt

logger = logging.getLogger()
logger.setLevel(logging.INFO)


# ──────────────────────────────────────────────────────────────────
# Prompt templates
# ──────────────────────────────────────────────────────────────────

_EXTRACTION_SYSTEM = """You are an invoice data extractor for a small business owner.

Given the content of an email that contains an invoice or payment request, extract the
key financial details and return them as a single valid JSON object.

Return ONLY valid JSON — no markdown fences, no extra text, no commentary.

Fields (use null if not determinable):
{
  "vendor_name":    string | null,   // company or person sending the invoice
  "invoice_number": string | null,   // invoice ID or reference number
  "amount":         number | null,   // total amount due (numeric, no currency symbol)
  "currency":       string | null,   // ISO currency code e.g. "USD", "GBP" — default "USD"
  "invoice_date":   string | null,   // invoice date in YYYY-MM-DD format
  "due_date":       string | null,   // payment due date in YYYY-MM-DD format
  "description":    string | null,   // brief description of what the invoice is for
  "is_receipt":     boolean          // true if this is a payment receipt (already paid)
}

Rules:
- Strip currency symbols from amounts: "$2,500.00" → 2500.00
- If no due_date is stated but invoice_date is present, assume net-30 (30 days later)
- If this is a payment receipt / order confirmation of a completed payment, set is_receipt=true"""

_REMINDER_SYSTEM = """You are a professional payment assistant for a small business owner.

Draft a polite, brief email to a vendor acknowledging their overdue invoice and committing
to payment. Write in first person as the business owner.

Tone: {tone}
Business: {business_name}

Guidelines:
- Keep it brief: 2–3 short paragraphs
- Reference the invoice by number and amount
- Express intention to pay very soon
- Give a vague, professional reason for the delay ("a processing delay on our end")
- Close with a concrete commitment ("payment will be processed by end of this week")
- Body only — no subject line
- No sign-off placeholders like [Your Name]; the owner will personalise"""


# ──────────────────────────────────────────────────────────────────
# InvoiceWatcherAgent
# ──────────────────────────────────────────────────────────────────

class InvoiceWatcherAgent(BaseAgent):
    """
    Extracts invoice details from emails, tracks them on vendor contacts,
    and drafts payment reminders for overdue invoices.
    """

    def __init__(
        self,
        user_id: str,
        agent_id: str,
        email_id: Optional[str] = None,
        sender_email: str = "",
        sender_name: str = "",
        company: str = "",
        mode: str = "single",
    ):
        super().__init__(user_id, agent_id)
        self.email_id = email_id
        self.sender_email = sender_email
        self.sender_name = sender_name
        self.company = company
        self.mode = mode

    # ── Public run() ──────────────────────────────────────────────

    def run(self) -> dict:
        if self.mode == "overdue_scan":
            return self._run_overdue_scan()
        return self._run_single_invoice()

    # ── Single-invoice mode ───────────────────────────────────────

    def _run_single_invoice(self) -> dict:
        """
        Process one invoice email end-to-end:
          extract → store → check overdue → draft reminder → log → notify
        """
        if not self.email_id:
            logger.warning("[InvoiceWatcher] No email_id — nothing to process")
            return {"processed": 0}

        # 1 — Gmail connection (best-effort; extraction still works from sender info)
        gmail = self._init_gmail()

        # 2 — Fetch full email body
        body, subject, from_header = self._fetch_email(gmail)

        # 3 — Extract invoice details with Haiku
        invoice = self._extract_invoice_details(body, subject, from_header)

        if not invoice:
            logger.warning(
                "[InvoiceWatcher] Extraction failed for email_id=%s", self.email_id
            )
            self._log_activity(
                action_type="invoice_tracked",
                summary=(
                    f"Invoice email from {self.sender_name or self.sender_email} "
                    f"— could not extract details"
                ),
                details={"email_id": self.email_id, "error": "extraction_failed"},
            )
            return {"processed": 0, "error": "extraction_failed"}

        # Fill vendor name from classification data if Haiku left it blank
        if not invoice.get("vendor_name") and (self.company or self.sender_name):
            invoice["vendor_name"] = self.company or self.sender_name

        vendor_name = (
            invoice.get("vendor_name")
            or self.company
            or self.sender_name
            or self.sender_email
        )
        amount = invoice.get("amount")
        due_date = invoice.get("due_date")
        invoice_number = invoice.get("invoice_number")
        is_receipt = invoice.get("is_receipt", False)

        logger.info(
            "[InvoiceWatcher] Extracted — vendor=%s amount=%s due=%s receipt=%s",
            vendor_name, amount, due_date, is_receipt,
        )

        # 4 — Upsert vendor contact with invoice tracking fields
        self._upsert_vendor_contact(invoice)

        # 5 — Check if overdue (receipts are already paid, skip)
        is_overdue = (
            not is_receipt
            and bool(due_date)
            and self._is_overdue(due_date)
        )

        # 6 — Draft payment reminder if overdue
        draft_sk_val: Optional[str] = None
        if is_overdue:
            logger.info(
                "[InvoiceWatcher] Invoice overdue — drafting reminder for %s",
                self.sender_email,
            )
            draft_sk_val = self._draft_payment_reminder(vendor_name, invoice)

        # 7 — Log activity
        summary = _build_activity_summary(vendor_name, amount, due_date, invoice_number, is_receipt, is_overdue)
        self._log_activity(
            action_type="invoice_tracked",
            summary=summary,
            details={
                "email_id": self.email_id,
                "vendor_name": vendor_name,
                "vendor_email": self.sender_email,
                "amount": amount,
                "currency": invoice.get("currency", "USD"),
                "due_date": due_date,
                "invoice_number": invoice_number,
                "is_receipt": is_receipt,
                "is_overdue": is_overdue,
                "draft_sk": draft_sk_val,
            },
            status="pending_approval" if draft_sk_val else "completed",
        )

        # 8 — Notify user for overdue invoices
        if is_overdue and draft_sk_val:
            self._notify_overdue(vendor_name, amount, due_date, invoice_number)

        return {
            "processed": 1,
            "vendor": vendor_name,
            "amount": amount,
            "due_date": due_date,
            "is_overdue": is_overdue,
            "is_receipt": is_receipt,
            "draft_created": bool(draft_sk_val),
        }

    # ── Overdue-scan mode ─────────────────────────────────────────

    def _run_overdue_scan(self) -> dict:
        """
        Scan all vendor contacts for invoices with status="unpaid" and a past due date.
        Draft payment reminders for each overdue invoice found.
        Useful as a periodic safety-net in addition to event-driven triggers.
        """
        from boto3.dynamodb.conditions import Attr, Key

        today = utcnow_dt().strftime("%Y-%m-%d")
        pk = user_pk(self.user_id)
        max_per_scan = int(self._config("max_invoices_per_scan", 20))

        try:
            resp = contacts_table().query(
                KeyConditionExpression=(
                    Key("PK").eq(pk) & Key("SK").begins_with("CONTACT#")
                ),
                FilterExpression=(
                    Attr("category").eq("vendor")
                    & Attr("latest_invoice_status").eq("unpaid")
                    & Attr("latest_invoice_due_date").lte(today)
                    & Attr("latest_invoice_due_date").gt("")
                ),
                Limit=max_per_scan,
            )
        except Exception as exc:
            logger.error("[InvoiceWatcher] Overdue scan query failed: %s", exc)
            return {"processed": 0, "error": str(exc)}

        from db import _sanitize  # noqa: PLC0415
        overdue_contacts = _sanitize(resp.get("Items", []))

        if not overdue_contacts:
            self._log_activity(
                action_type="invoice_tracked",
                summary="Overdue scan: no outstanding invoices found",
                details={"scanned": "vendor contacts", "today": today},
            )
            return {"processed": 0, "overdue": 0}

        drafted = 0
        for contact in overdue_contacts:
            vendor_name = contact.get("company") or contact.get("name") or contact.get("email", "")
            invoice_snapshot = {
                "vendor_name": vendor_name,
                "amount": contact.get("latest_invoice_amount"),
                "currency": contact.get("latest_invoice_currency", "USD"),
                "due_date": contact.get("latest_invoice_due_date"),
                "invoice_number": contact.get("latest_invoice_number") or None,
                "description": "",
                "is_receipt": False,
            }
            # Temporarily set sender_email so _draft_payment_reminder can use it
            original_sender = self.sender_email
            self.sender_email = contact.get("email", "")
            sk = self._draft_payment_reminder(vendor_name, invoice_snapshot)
            self.sender_email = original_sender
            if sk:
                drafted += 1

        n = len(overdue_contacts)
        summary = (
            f"Overdue scan: {n} overdue invoice{'s' if n != 1 else ''} found; "
            f"{drafted} reminder draft{'s' if drafted != 1 else ''} created"
        )
        self._log_activity(
            action_type="invoice_tracked",
            summary=summary,
            details={"overdue_count": n, "drafts_created": drafted, "today": today},
            status="pending_approval" if drafted else "completed",
        )

        if drafted:
            self._send_notification(
                subject=(
                    f"HireNova: {drafted} overdue invoice reminder "
                    f"draft{'s' if drafted != 1 else ''} ready for review"
                ),
                body_text=(
                    f"Found {n} overdue invoice{'s' if n != 1 else ''}.\n\n"
                    f"{drafted} payment reminder draft{'s' if drafted != 1 else ''} "
                    f"{'are' if drafted != 1 else 'is'} waiting for your review "
                    f"and approval in the HireNova dashboard."
                ),
            )

        logger.info("[InvoiceWatcher] Overdue scan complete. %s", summary)
        return {"processed": n, "overdue": n, "drafts_created": drafted}

    # ── Gmail ──────────────────────────────────────────────────────

    def _init_gmail(self) -> Optional[GmailClient]:
        """Load OAuth tokens and return a GmailClient, or None on failure."""
        resp = tokens_table().get_item(
            Key={"user_id": self.user_id, "provider": "google"}
        )
        token_row = resp.get("Item")
        if not token_row:
            logger.warning("[InvoiceWatcher] No Gmail tokens for user_id=%s", self.user_id)
            return None
        try:
            return GmailClient.from_token_item(token_row.get("tokens", {}))
        except Exception as exc:
            logger.error("[InvoiceWatcher] GmailClient init failed: %s", exc)
            return None

    def _fetch_email(
        self,
        gmail: Optional[GmailClient],
    ) -> tuple[str, str, str]:
        """
        Fetch the full body, subject, and from header for self.email_id.

        Returns (body, subject, from_header). Falls back to minimal context
        strings if Gmail is unavailable so extraction can still attempt a parse.
        """
        fallback_body = (
            f"Invoice received from {self.sender_name or self.sender_email}."
        )
        fallback_subject = "Invoice"
        fallback_from = self.sender_email or self.sender_name

        if gmail is None:
            return fallback_body, fallback_subject, fallback_from

        try:
            msg = gmail.get_message(self.email_id)
            if msg:
                body = (msg.get("body") or msg.get("snippet") or "").strip()
                return (
                    body or fallback_body,
                    msg.get("subject") or fallback_subject,
                    msg.get("from") or fallback_from,
                )
        except Exception as exc:
            logger.warning(
                "[InvoiceWatcher] Could not fetch email %s: %s", self.email_id, exc
            )

        return fallback_body, fallback_subject, fallback_from

    # ── Invoice extraction ────────────────────────────────────────

    def _extract_invoice_details(
        self,
        body: str,
        subject: str,
        from_header: str,
    ) -> Optional[dict]:
        """
        Call Haiku with the email content and return a parsed invoice dict.
        Returns None on LLM or parse failure.
        """
        user_msg = (
            f"From: {from_header}\n"
            f"Subject: {subject}\n\n"
            f"Email body:\n{body[:3000]}"
        )

        try:
            result = self._call_llm(
                messages=[{"role": "user", "content": user_msg}],
                system=_EXTRACTION_SYSTEM,
                model="haiku",
                max_tokens=512,
            )
        except Exception as exc:
            logger.error("[InvoiceWatcher] Haiku extraction failed: %s", exc)
            return None

        return _parse_invoice_json(result["text"])

    # ── Contact upsert ────────────────────────────────────────────

    def _upsert_vendor_contact(self, invoice: dict) -> None:
        """
        Create or update the vendor's record in hirenova-contacts.

        New contacts get a full record with invoice tracking fields.
        Existing contacts get their latest_invoice_* fields refreshed and
        a new note appended (list_append) summarising this invoice.
        """
        if not self.sender_email:
            logger.warning("[InvoiceWatcher] No sender_email — skipping contact upsert")
            return

        pk = user_pk(self.user_id)
        sk = contact_sk(self.sender_email.lower())
        now = utcnow()

        amount = invoice.get("amount")
        due_date = invoice.get("due_date") or ""
        invoice_number = invoice.get("invoice_number") or ""
        currency = invoice.get("currency") or "USD"
        is_receipt = invoice.get("is_receipt", False)
        vendor_name = (
            invoice.get("vendor_name") or self.company or self.sender_name
        )

        # Determine invoice status
        if is_receipt:
            inv_status = "paid"
        elif due_date and self._is_overdue(due_date):
            inv_status = "overdue"
        else:
            inv_status = "unpaid"

        # Build a human-readable note for the notes list
        amount_str = f"{currency} {amount:,.2f}" if amount is not None else "unknown amount"
        note = (
            f"[Invoice {invoice_number or 'received'} on {now[:10]}] "
            f"{amount_str} — due {due_date or 'unknown'} — {inv_status}"
        )

        # Convert amount to Decimal for DynamoDB (numbers must not be float)
        amount_decimal = _to_decimal(amount) if amount is not None else None

        existing = get_item(contacts_table, pk, sk)

        if existing:
            # Build update expression pieces — only update amount if we extracted it
            set_parts = [
                "last_interaction_at = :ts",
                "interaction_count = interaction_count + :one",
                "latest_invoice_status = :inv_status",
                "latest_invoice_due_date = :due",
                "latest_invoice_number = :num",
                "latest_invoice_currency = :cur",
                "notes = list_append(if_not_exists(notes, :empty), :new_note)",
                "updated_at = :ts",
            ]
            expr_vals: dict = {
                ":ts": now,
                ":one": 1,
                ":inv_status": inv_status,
                ":due": due_date,
                ":num": invoice_number,
                ":cur": currency,
                ":empty": [],
                ":new_note": [note],
            }

            if amount_decimal is not None:
                set_parts.append("latest_invoice_amount = :amt")
                expr_vals[":amt"] = amount_decimal

            update_item(
                contacts_table,
                pk=pk, sk=sk,
                update_expr="SET " + ", ".join(set_parts),
                expr_attr_values=expr_vals,
            )
        else:
            put_item(contacts_table, {
                "PK": pk,
                "SK": sk,
                "name": self.sender_name or vendor_name,
                "email": self.sender_email.lower(),
                "company": self.company or vendor_name,
                "source": "email",
                "category": "vendor",
                "last_interaction_at": now,
                "interaction_count": 1,
                "follow_up_status": "none",
                "notes": [note],
                "latest_invoice_amount": amount_decimal,
                "latest_invoice_currency": currency,
                "latest_invoice_due_date": due_date,
                "latest_invoice_number": invoice_number,
                "latest_invoice_status": inv_status,
                "created_at": now,
                "updated_at": now,
            })

        logger.info(
            "[InvoiceWatcher] Vendor contact upserted for %s (status=%s)",
            self.sender_email, inv_status,
        )

        # Save invoice pattern to agent memory for this vendor domain
        if "@" in self.sender_email:
            domain = self.sender_email.split("@", 1)[1].lower()
            self._save_memory(
                memory_type="email_pattern",
                key=domain,
                value=(
                    f"Emails from @{domain} are typically 'invoice'. "
                    f"Vendor: {vendor_name}."
                ),
                confidence=0.7,
            )

    # ── Overdue check ─────────────────────────────────────────────

    def _is_overdue(self, due_date_str: str) -> bool:
        """
        Return True if due_date_str (YYYY-MM-DD) is strictly before today UTC.
        Returns False on any parse error to avoid false positives.
        """
        if not due_date_str:
            return False
        try:
            due = datetime.strptime(due_date_str[:10], "%Y-%m-%d").replace(
                tzinfo=timezone.utc
            )
            return utcnow_dt() > due
        except (ValueError, TypeError):
            logger.warning("[InvoiceWatcher] Could not parse due_date: %s", due_date_str)
            return False

    # ── Payment reminder draft ────────────────────────────────────

    def _draft_payment_reminder(
        self,
        vendor_name: str,
        invoice: dict,
    ) -> Optional[str]:
        """
        Call Sonnet to draft a polite payment acknowledgment email to the vendor.
        Saves the draft to hirenova-drafts (status="pending") for user approval.

        Returns the draft SK on success, None on failure.
        """
        tone = self.user_profile.get("tone_preference", "professional")
        business_name = self.user_profile.get("business_name", "our company")

        amount = invoice.get("amount")
        currency = invoice.get("currency", "USD")
        due_date = invoice.get("due_date", "unknown")
        invoice_number = invoice.get("invoice_number")
        description = invoice.get("description") or ""

        system = _REMINDER_SYSTEM.format(tone=tone, business_name=business_name)

        amount_str = (
            f"{currency} {amount:,.2f}" if amount is not None else "the amount on your invoice"
        )
        invoice_ref = f"Invoice #{invoice_number}" if invoice_number else "your invoice"

        user_msg = (
            f"Draft a polite payment acknowledgment email to {vendor_name}.\n\n"
            f"Invoice details:\n"
            f"  Reference: {invoice_ref}\n"
            f"  Amount: {amount_str}\n"
            f"  Due date: {due_date}\n"
            + (f"  Description: {description}\n" if description else "")
            + "\nThe invoice is past due. Acknowledge it professionally and commit to paying soon."
        )

        try:
            result = self._call_llm(
                messages=[{"role": "user", "content": user_msg}],
                system=system,
                model="sonnet",
                max_tokens=400,
            )
        except Exception as exc:
            logger.error(
                "[InvoiceWatcher] Sonnet reminder call failed for %s: %s",
                self.sender_email, exc,
            )
            return None

        body = result["text"].strip()
        if not body:
            logger.warning("[InvoiceWatcher] Empty reminder body for %s", self.sender_email)
            return None

        subject = (
            f"Re: Invoice #{invoice_number} — Payment Processing"
            if invoice_number
            else f"Re: Invoice from {vendor_name} — Payment Processing"
        )

        sk = self._create_draft(
            draft_type="payment_reminder",
            subject=subject,
            recipient=self.sender_email,
            body=body,
            context={
                "vendor_name": vendor_name,
                "invoice_number": invoice_number,
                "amount": amount,
                "currency": currency,
                "due_date": due_date,
                "tokens_used": result["output_tokens"],
            },
        )

        logger.info(
            "[InvoiceWatcher] Payment reminder draft created for %s", self.sender_email
        )
        return sk

    # ── Notification ──────────────────────────────────────────────

    def _notify_overdue(
        self,
        vendor_name: str,
        amount: Optional[float],
        due_date: Optional[str],
        invoice_number: Optional[str],
    ) -> None:
        """Send an SES alert when an overdue invoice draft is created."""
        amount_str = f"${amount:,.2f}" if amount is not None else "unknown amount"
        invoice_ref = f" (Invoice #{invoice_number})" if invoice_number else ""

        body = (
            f"An overdue invoice has been detected and a draft reminder is ready:\n\n"
            f"  Vendor:    {vendor_name}{invoice_ref}\n"
            f"  Amount:    {amount_str}\n"
            f"  Due date:  {due_date or 'unknown'}\n\n"
            f"Review and approve the draft in your HireNova dashboard before it is sent."
        )

        self._send_notification(
            subject=(
                f"HireNova: Overdue invoice from {vendor_name} — {amount_str}"
            ),
            body_text=body,
        )


# ──────────────────────────────────────────────────────────────────
# Module-level helpers
# ──────────────────────────────────────────────────────────────────

def _parse_invoice_json(raw_text: str) -> Optional[dict]:
    """
    Parse Haiku's invoice extraction response into a dict.

    Strips markdown fences, locates the outermost {...} object, and parses JSON.
    Normalises the amount field to a float.
    Returns None if parsing fails completely.
    """
    text = re.sub(r"```(?:json)?", "", raw_text).strip()

    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        logger.warning("[InvoiceWatcher] No JSON object found in Haiku response")
        return None

    try:
        data: dict = json.loads(text[start: end + 1])
    except json.JSONDecodeError as exc:
        logger.warning("[InvoiceWatcher] JSON parse error: %s", exc)
        return None

    if not isinstance(data, dict):
        return None

    # Normalise amount to float (Haiku sometimes returns a string)
    raw_amount = data.get("amount")
    if raw_amount is not None:
        try:
            # Strip any stray currency symbols before converting
            cleaned = re.sub(r"[^\d.]", "", str(raw_amount))
            data["amount"] = float(cleaned) if cleaned else None
        except (ValueError, TypeError):
            data["amount"] = None

    return data


def _to_decimal(value) -> Optional[Decimal]:
    """Safely convert a numeric value to Decimal for DynamoDB storage."""
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _build_activity_summary(
    vendor_name: str,
    amount: Optional[float],
    due_date: Optional[str],
    invoice_number: Optional[str],
    is_receipt: bool,
    is_overdue: bool,
) -> str:
    """Build the human-readable one-liner for the activity feed."""
    amount_str = f"${amount:,.2f}" if amount is not None else "unknown amount"
    due_str = due_date or "unknown due date"

    parts = [f"Tracked"]
    if invoice_number:
        parts.append(f"invoice #{invoice_number}")
    else:
        parts.append("invoice")
    parts.append(f"from {vendor_name} — {amount_str} due {due_str}")

    if is_receipt:
        parts.append("(receipt — already paid)")
    elif is_overdue:
        parts.append("— OVERDUE")

    return " ".join(parts)


# ──────────────────────────────────────────────────────────────────
# Lambda entry point
# ──────────────────────────────────────────────────────────────────

def handler(event: dict, context) -> dict:
    """
    Invoked by the Inbox Manager (async/event) or EventBridge (overdue_scan mode).

    Shape A — single invoice:
      { "user_id": "...", "agent_id": "invoice_watcher",
        "email_id": "...", "sender_email": "...",
        "sender_name": "...", "company": "..." }

    Shape B — overdue scan:
      { "user_id": "...", "agent_id": "invoice_watcher", "mode": "overdue_scan" }
    """
    user_id = event.get("user_id")
    agent_id = event.get("agent_id", "invoice_watcher")

    if not user_id:
        logger.error("[InvoiceWatcher] handler called without user_id")
        return {"statusCode": 400, "body": {"error": "user_id required"}}

    mode = event.get("mode", "single")
    logger.info(
        "[InvoiceWatcher] Starting for user_id=%s mode=%s email_id=%s",
        user_id, mode, event.get("email_id"),
    )

    try:
        agent = InvoiceWatcherAgent(
            user_id=user_id,
            agent_id=agent_id,
            email_id=event.get("email_id"),
            sender_email=event.get("sender_email", ""),
            sender_name=event.get("sender_name", ""),
            company=event.get("company", ""),
            mode=mode,
        )
        result = agent.execute()
        return {"statusCode": 200, "body": result}
    except Exception as exc:
        logger.exception("[InvoiceWatcher] Unhandled error for user_id=%s", user_id)
        return {"statusCode": 500, "body": {"error": str(exc)}}
