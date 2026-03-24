"""
Gmail API client for HireNova agents.

Direct wrapper around the Google Gmail API — no MCP tool-use scaffolding.
Agents import this class and call plain Python methods.

OAuth tokens are stored in hirenova-{stage}-tokens with:
  user_id  (hash key)
  provider = "google"
  tokens   = { token, refresh_token, token_uri, client_id, client_secret, scopes }

Token refresh is handled automatically by the Google auth library.
"""
import base64
import logging
import re
from email.mime.text import MIMEText
from typing import Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

logger = logging.getLogger(__name__)

# Maximum email body length sent to the LLM (keeps context windows sane)
_BODY_LIMIT = 4000


def _extract_email_address(raw: str) -> str:
    """
    Pull a bare email address out of a Gmail From/To header.

    Handles both:
      "Alice Smith <alice@example.com>"  →  "alice@example.com"
      "alice@example.com"                →  "alice@example.com"
    """
    match = re.search(r"<([^>]+)>", raw)
    if match:
        return match.group(1).strip().lower()
    raw = raw.strip().lower()
    # bare address (no angle brackets)
    if "@" in raw:
        return raw
    return ""


def _decode_body(payload: dict) -> str:
    """
    Recursively walk a Gmail message payload and return the plain-text body.

    Gmail can structure messages as:
      • Simple: payload.body.data  (base64url)
      • Multipart: payload.parts[].body.data  (first text/plain wins)
      • Nested multipart: payload.parts[].parts[].body.data
    """
    mime = payload.get("mimeType", "")

    if mime == "text/plain":
        data = payload.get("body", {}).get("data", "")
        if data:
            return base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")

    if mime.startswith("multipart/"):
        for part in payload.get("parts", []):
            text = _decode_body(part)
            if text:
                return text

    return ""


def _headers_dict(payload: dict) -> dict:
    """Convert a Gmail payload headers list → plain dict."""
    return {
        h["name"]: h["value"]
        for h in payload.get("headers", [])
    }


class GmailClient:
    """
    Thin, synchronous Gmail API wrapper for HireNova agents.

    Construct via GmailClient.from_token_item() using a row from the
    hirenova-tokens DynamoDB table.
    """

    def __init__(self, credentials: Credentials):
        self._creds = credentials
        self._service = build("gmail", "v1", credentials=self._creds, cache_discovery=False)

    @classmethod
    def from_token_item(cls, token_item: dict) -> "GmailClient":
        """
        Build a GmailClient from a DynamoDB token record.

        Args:
            token_item: The 'tokens' sub-dict from the hirenova-tokens table row.
                        Keys: token, refresh_token, token_uri, client_id,
                              client_secret, scopes.

        Raises:
            ValueError: if the token record is empty or missing required fields.
        """
        if not token_item or not token_item.get("token"):
            raise ValueError("Empty or missing Gmail token record.")

        creds = Credentials(
            token=token_item["token"],
            refresh_token=token_item.get("refresh_token"),
            token_uri=token_item.get("token_uri", "https://oauth2.googleapis.com/token"),
            client_id=token_item["client_id"],
            client_secret=token_item["client_secret"],
            scopes=token_item.get("scopes", []),
        )

        # Refresh if expired — the Google library does this automatically on
        # first API call anyway, but doing it here surfaces auth errors early.
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())

        return cls(credentials=creds)

    # ──────────────────────────────────────────
    # Read operations
    # ──────────────────────────────────────────

    def list_unread(
        self,
        max_results: int = 25,
        extra_query: str = "",
    ) -> list[dict]:
        """
        Return compact metadata for unread inbox messages (newest first).

        Args:
            max_results:  Upper bound on messages returned (1–100).
            extra_query:  Additional Gmail search terms appended to the
                          base "is:unread" query, e.g. "-label:newsletter".

        Returns:
            List of dicts with keys: id, thread_id, subject, from,
            date, snippet.  Returns [] on any API error.
        """
        query = "is:unread in:inbox"
        if extra_query:
            query = f"{query} {extra_query}"

        try:
            resp = self._service.users().messages().list(
                userId="me",
                q=query,
                maxResults=min(max_results, 100),
            ).execute()
        except HttpError as exc:
            logger.error("[Gmail] list_unread failed: %s", exc)
            return []

        raw_messages = resp.get("messages", [])
        if not raw_messages:
            return []

        results = []
        for msg in raw_messages:
            meta = self._get_metadata(msg["id"])
            if meta:
                results.append(meta)

        return results

    def _get_metadata(self, message_id: str) -> Optional[dict]:
        """Fetch subject/from/date/snippet for a single message."""
        try:
            detail = self._service.users().messages().get(
                userId="me",
                id=message_id,
                format="metadata",
                metadataHeaders=["Subject", "From", "Date"],
            ).execute()
        except HttpError as exc:
            logger.warning("[Gmail] metadata fetch failed for %s: %s", message_id, exc)
            return None

        hdrs = _headers_dict(detail.get("payload", {}))
        return {
            "id": message_id,
            "thread_id": detail.get("threadId", ""),
            "subject": hdrs.get("Subject", "(no subject)"),
            "from": hdrs.get("From", ""),
            "date": hdrs.get("Date", ""),
            "snippet": detail.get("snippet", ""),
        }

    def get_message(self, message_id: str) -> Optional[dict]:
        """
        Fetch a message's full content including the decoded body.

        Returns:
            Dict with keys: id, thread_id, subject, from, to, date,
            snippet, body (plain text, capped at _BODY_LIMIT chars).
            Returns None on any API error.
        """
        try:
            msg = self._service.users().messages().get(
                userId="me",
                id=message_id,
                format="full",
            ).execute()
        except HttpError as exc:
            logger.error("[Gmail] get_message failed for %s: %s", message_id, exc)
            return None

        payload = msg.get("payload", {})
        hdrs = _headers_dict(payload)
        body = _decode_body(payload)

        return {
            "id": message_id,
            "thread_id": msg.get("threadId", ""),
            "subject": hdrs.get("Subject", "(no subject)"),
            "from": hdrs.get("From", ""),
            "to": hdrs.get("To", ""),
            "date": hdrs.get("Date", ""),
            "snippet": msg.get("snippet", ""),
            "body": body[:_BODY_LIMIT],
            "from_email": _extract_email_address(hdrs.get("From", "")),
        }

    def get_thread_messages(
        self,
        thread_id: str,
        max_messages: int = 5,
    ) -> list[dict]:
        """
        Return recent messages in a thread — used for follow-up context.

        Returns messages newest-first, limited to max_messages.
        Each dict has: id, subject, from, date, snippet, body.
        """
        try:
            thread = self._service.users().threads().get(
                userId="me",
                id=thread_id,
                format="full",
            ).execute()
        except HttpError as exc:
            logger.error("[Gmail] get_thread failed for %s: %s", thread_id, exc)
            return []

        messages = thread.get("messages", [])
        # Newest first, limited count
        messages = messages[-max_messages:][::-1]

        results = []
        for msg in messages:
            payload = msg.get("payload", {})
            hdrs = _headers_dict(payload)
            results.append({
                "id": msg["id"],
                "subject": hdrs.get("Subject", "(no subject)"),
                "from": hdrs.get("From", ""),
                "date": hdrs.get("Date", ""),
                "snippet": msg.get("snippet", ""),
                "body": _decode_body(payload)[:_BODY_LIMIT],
            })

        return results

    def search_messages(
        self,
        query: str,
        max_results: int = 10,
    ) -> list[dict]:
        """
        Search all messages (read and unread) matching a Gmail query string.

        Supports the full Gmail search syntax, e.g.:
          "from:alice@acme.com"
          "from:alice@acme.com OR to:alice@acme.com"
          "subject:proposal after:2026/01/01"

        Returns compact metadata dicts (same format as list_unread):
          id, thread_id, subject, from, date, snippet — newest first.
        Returns [] on any API error.
        """
        try:
            resp = self._service.users().messages().list(
                userId="me",
                q=query,
                maxResults=min(max_results, 50),
            ).execute()
        except HttpError as exc:
            logger.error("[Gmail] search_messages failed for %r: %s", query, exc)
            return []

        raw = resp.get("messages", [])
        if not raw:
            return []

        results = []
        for msg in raw:
            meta = self._get_metadata(msg["id"])
            if meta:
                results.append(meta)

        return results

    # ──────────────────────────────────────────
    # Write operations
    # ──────────────────────────────────────────

    def mark_as_read(self, message_id: str) -> bool:
        """
        Remove the UNREAD label so the email is not re-processed next run.

        Returns True on success, False on failure (non-fatal).
        """
        try:
            self._service.users().messages().modify(
                userId="me",
                id=message_id,
                body={"removeLabelIds": ["UNREAD"]},
            ).execute()
            return True
        except HttpError as exc:
            logger.warning("[Gmail] mark_as_read failed for %s: %s", message_id, exc)
            return False

    def create_gmail_draft(
        self,
        to: str,
        subject: str,
        body: str,
        reply_to_thread_id: Optional[str] = None,
    ) -> Optional[str]:
        """
        Create a Gmail draft (saves to user's Drafts folder, does NOT send).

        Args:
            to:                   Recipient email address.
            subject:              Draft subject line.
            body:                 Plain-text body.
            reply_to_thread_id:   If set, links the draft to this Gmail thread.

        Returns:
            The Gmail draft ID, or None on failure.
        """
        message = MIMEText(body)
        message["to"] = to
        message["subject"] = subject
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()

        draft_body: dict = {"message": {"raw": raw}}
        if reply_to_thread_id:
            draft_body["message"]["threadId"] = reply_to_thread_id

        try:
            result = self._service.users().drafts().create(
                userId="me",
                body=draft_body,
            ).execute()
            return result.get("id")
        except HttpError as exc:
            logger.error("[Gmail] create_gmail_draft failed: %s", exc)
            return None


# ──────────────────────────────────────────
# Module-level helper re-exported for agents
# ──────────────────────────────────────────
extract_email_address = _extract_email_address
