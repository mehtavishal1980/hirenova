"""
Gmail MCP Server
Tools: search_emails, read_email, send_email, create_draft
Uses Google Gmail API with OAuth2 tokens stored in DynamoDB.
"""
import base64
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email.mime.text import MIMEText
from email import encoders
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials


class GmailMCP:
    """MCP server that gives agents full Gmail access."""

    def __init__(self, client_id, client_secret, tokens):
        """
        Initialize with Google OAuth credentials.

        Args:
            client_id: From Google Cloud Console
            client_secret: From Google Cloud Console
            tokens: Dict with token, refresh_token, etc. from DynamoDB
        """
        self.creds = None
        self.service = None

        if tokens and tokens.get("token"):
            self.creds = Credentials(
                token=tokens.get("token"),
                refresh_token=tokens.get("refresh_token"),
                token_uri=tokens.get(
                    "token_uri", "https://oauth2.googleapis.com/token"
                ),
                client_id=client_id,
                client_secret=client_secret,
                scopes=tokens.get("scopes", []),
            )
            self.service = build(
                "gmail", "v1", credentials=self.creds
            )

    def get_tool_definitions(self):
        """
        Returns tool definitions in Claude's tool-use format.
        Claude reads these to understand what it can do with Gmail.
        """
        return [
            {
                "name": "search_emails",
                "description": (
                    "Search Gmail inbox using a query string. Supports all "
                    "Gmail search operators: from:, to:, subject:, after:, "
                    "before:, has:attachment, is:unread, label:, etc. "
                    "Returns subject, sender, date, and snippet for each match."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": (
                                "Gmail search query, e.g. "
                                "'from:boss@company.com subject:Q3 report'"
                            )
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Max emails to return (default: 10)",
                            "default": 10
                        },
                    },
                    "required": ["query"]
                }
            },
            {
                "name": "read_email",
                "description": (
                    "Read the full content of a specific email by its "
                    "message ID. Returns subject, sender, recipients, date, "
                    "and the full body text. Use this after search_emails "
                    "to read a specific email."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "message_id": {
                            "type": "string",
                            "description": "Gmail message ID from search results"
                        },
                    },
                    "required": ["message_id"]
                }
            },
            {
                "name": "send_email",
                "description": (
                    "Send an email immediately. Use create_draft instead "
                    "if the user wants to review before sending. "
                    "Supports file attachments: pass the 'content_base64' "
                    "value returned by save_presentation (or any base64 "
                    "file content) in the 'attachments' array."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "to": {
                            "type": "string",
                            "description": "Recipient email address"
                        },
                        "subject": {
                            "type": "string",
                            "description": "Email subject line"
                        },
                        "body": {
                            "type": "string",
                            "description": "Email body text"
                        },
                        "attachments": {
                            "type": "array",
                            "description": (
                                "Optional list of file attachments. Each item needs "
                                "'filename', 'mime_type', and a file source: "
                                "PREFERRED — 'tmp_path': the 'tmp_path' value returned "
                                "by save_presentation (e.g. '/tmp/Report.pptx'). Use "
                                "this for PowerPoint and any large file — it reads "
                                "directly from disk and avoids passing huge base64 "
                                "through the model. "
                                "ALTERNATIVE — 'content_base64': raw base64 bytes, "
                                "only suitable for very small files. "
                                "Common mime_types: 'application/vnd.openxmlformats-"
                                "officedocument.presentationml.presentation' for .pptx, "
                                "'application/pdf' for PDF, 'image/png' for PNG."
                            ),
                            "items": {
                                "type": "object",
                                "properties": {
                                    "filename": {"type": "string"},
                                    "tmp_path": {"type": "string"},
                                    "content_base64": {"type": "string"},
                                    "mime_type": {"type": "string"},
                                },
                                "required": ["filename", "mime_type"],
                            },
                        },
                    },
                    "required": ["to", "subject", "body"]
                }
            },
            {
                "name": "create_draft",
                "description": (
                    "Create a draft email saved to Gmail Drafts folder. "
                    "The email is NOT sent - the user can review and send "
                    "it manually. Can also create a reply draft to an "
                    "existing email thread. Supports file attachments via "
                    "the 'attachments' array (same format as send_email)."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "to": {
                            "type": "string",
                            "description": "Recipient email address"
                        },
                        "subject": {
                            "type": "string",
                            "description": "Email subject line"
                        },
                        "body": {
                            "type": "string",
                            "description": "Email body text"
                        },
                        "reply_to_id": {
                            "type": "string",
                            "description": (
                                "Optional: message ID to reply to. "
                                "Links the draft to an existing thread."
                            )
                        },
                        "attachments": {
                            "type": "array",
                            "description": (
                                "Optional list of file attachments. Same format as "
                                "send_email: each item needs 'filename', 'mime_type', "
                                "and either 'tmp_path' (preferred for PowerPoint — use "
                                "the 'tmp_path' returned by save_presentation) or "
                                "'content_base64' for small inline content."
                            ),
                            "items": {
                                "type": "object",
                                "properties": {
                                    "filename": {"type": "string"},
                                    "tmp_path": {"type": "string"},
                                    "content_base64": {"type": "string"},
                                    "mime_type": {"type": "string"},
                                },
                                "required": ["filename", "mime_type"],
                            },
                        },
                    },
                    "required": ["to", "subject", "body"]
                }
            },
        ]

    def execute(self, tool_name, params):
        """Route a tool call to the right method."""
        if not self.service:
            return {
                "error": (
                    "Gmail not connected. Please complete the OAuth "
                    "setup in the MCP Tools tab first."
                )
            }

        try:
            if tool_name == "search_emails":
                return self._search_emails(params)
            elif tool_name == "read_email":
                return self._read_email(params)
            elif tool_name == "send_email":
                return self._send_email(params)
            elif tool_name == "create_draft":
                return self._create_draft(params)
            else:
                return {"error": f"Unknown tool: {tool_name}"}
        except Exception as e:
            return {"error": str(e)}

    def _search_emails(self, params):
        """
        Search Gmail inbox.
        Example: search_emails({"query": "from:jnj.com AIDMS review"})

        Uses Gmail's powerful search syntax - same as the Gmail search bar.
        Returns ID (needed for read_email), subject, sender, date, snippet.
        """
        results = self.service.users().messages().list(
            userId="me",
            q=params["query"],
            maxResults=params.get("max_results", 10),
        ).execute()

        messages = results.get("messages", [])
        if not messages:
            return {"count": 0, "emails": [], "query": params["query"]}

        summaries = []
        for msg in messages[:10]:
            detail = self.service.users().messages().get(
                userId="me",
                id=msg["id"],
                format="metadata",
                metadataHeaders=["Subject", "From", "Date"],
            ).execute()

            headers = {
                h["name"]: h["value"]
                for h in detail.get("payload", {}).get("headers", [])
            }

            summaries.append({
                "id": msg["id"],
                "subject": headers.get("Subject", "(no subject)"),
                "from": headers.get("From", "unknown"),
                "date": headers.get("Date", ""),
                "snippet": detail.get("snippet", ""),
            })

        return {
            "query": params["query"],
            "count": len(summaries),
            "emails": summaries,
        }

    def _read_email(self, params):
        """
        Read full email content.
        Example: read_email({"message_id": "msg_18f3a2b"})

        Decodes the email body from base64 and returns clean text.
        Caps at 5,000 chars to keep Claude's context window manageable.
        """
        msg = self.service.users().messages().get(
            userId="me",
            id=params["message_id"],
            format="full",
        ).execute()

        headers = {
            h["name"]: h["value"]
            for h in msg.get("payload", {}).get("headers", [])
        }

        # Extract body - handle both simple and multipart emails
        body = ""
        payload = msg.get("payload", {})

        if "parts" in payload:
            # Multipart email - find the text/plain part
            for part in payload["parts"]:
                if part.get("mimeType") == "text/plain":
                    data = part.get("body", {}).get("data", "")
                    body = base64.urlsafe_b64decode(data).decode(
                        "utf-8", errors="replace"
                    )
                    break
        elif "body" in payload and "data" in payload["body"]:
            # Simple email - body is directly in payload
            body = base64.urlsafe_b64decode(
                payload["body"]["data"]
            ).decode("utf-8", errors="replace")

        return {
            "id": params["message_id"],
            "subject": headers.get("Subject", ""),
            "from": headers.get("From", ""),
            "to": headers.get("To", ""),
            "date": headers.get("Date", ""),
            "body": body[:5000],
        }

    def _build_mime_message(self, params):
        """
        Build a MIME email message with optional file attachments.

        If 'attachments' is provided, returns a MIMEMultipart message so
        binary files can be embedded.  Otherwise returns a plain MIMEText
        message (smaller, simpler).

        Each attachment dict must have:
            filename  - e.g. "Q3_Report.pptx"
            mime_type - e.g. "application/vnd.openxmlformats-
                        officedocument.presentationml.presentation"

        Plus ONE of:
            tmp_path       - local path written by save_presentation
                             (preferred: avoids passing large base64 through
                             the model — PowerPoint files should always use this)
            content_base64 - base64-encoded bytes (fine for small files)
        """
        attachments = params.get("attachments") or []

        if attachments:
            message = MIMEMultipart()
            message.attach(MIMEText(params["body"]))
            for att in attachments:
                if att.get("tmp_path"):
                    with open(att["tmp_path"], "rb") as f:
                        file_bytes = f.read()
                else:
                    file_bytes = base64.b64decode(att["content_base64"])
                maintype, subtype = att["mime_type"].split("/", 1)
                part = MIMEBase(maintype, subtype)
                part.set_payload(file_bytes)
                encoders.encode_base64(part)
                part.add_header(
                    "Content-Disposition",
                    "attachment",
                    filename=att["filename"],
                )
                message.attach(part)
        else:
            message = MIMEText(params["body"])

        message["to"] = params["to"]
        message["subject"] = params["subject"]
        return message

    def _send_email(self, params):
        """
        Send an email immediately, with optional attachments.
        Example (plain): send_email({"to": "sarah@jnj.com", "subject": "...", "body": "..."})
        Example (with attachment):
            send_email({
                "to": "sarah@jnj.com", "subject": "Q3 deck", "body": "See attached.",
                "attachments": [{
                    "filename": "Q3_Report.pptx",
                    "content_base64": "<value from save_presentation>",
                    "mime_type": "application/vnd.openxmlformats-officedocument.presentationml.presentation"
                }]
            })
        """
        message = self._build_mime_message(params)
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()

        result = self.service.users().messages().send(
            userId="me",
            body={"raw": raw},
        ).execute()

        return {
            "sent": True,
            "message_id": result["id"],
            "to": params["to"],
            "attachments_count": len(params.get("attachments") or []),
        }

    def _create_draft(self, params):
        """
        Create a draft (not sent) with optional attachments - user reviews before sending.
        Example: create_draft({"to": "sarah@jnj.com", "subject": "...", "body": "..."})

        If reply_to_id is provided, the draft is linked to that thread
        so it shows up as a reply in Gmail.
        """
        message = self._build_mime_message(params)
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()

        draft_body = {"message": {"raw": raw}}

        # If replying to an existing email, link to that thread
        if params.get("reply_to_id"):
            draft_body["message"]["threadId"] = params["reply_to_id"]

        result = self.service.users().drafts().create(
            userId="me",
            body=draft_body,
        ).execute()

        return {
            "draft_created": True,
            "draft_id": result["id"],
            "to": params["to"],
            "subject": params["subject"],
            "attachments_count": len(params.get("attachments") or []),
        }
