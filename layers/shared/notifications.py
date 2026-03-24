"""
SES notification helpers for HireNova.

All agent-initiated emails (draft-ready alerts, meeting briefs,
weekly digests, error notices) flow through this module.

The sender address is set via the SES_SENDER_EMAIL environment variable,
which must be a verified address or domain in AWS SES.
"""
import logging
import os
from typing import Optional

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)

_ses = boto3.client("ses")

DEFAULT_SENDER = os.environ.get("SES_SENDER_EMAIL", "noreply@hirenovai.ai")


class NotificationClient:
    """
    Wrapper around AWS SES for sending agent notification emails.

    Usage:
        notifier = NotificationClient(to_email="user@example.com")
        notifier.send(
            subject="3 follow-ups ready for your review",
            body_text="Your Follow-Up Agent found 3 conversations...",
            body_html="<p>Your Follow-Up Agent found <b>3 conversations</b>...</p>",
        )
    """

    def __init__(self, to_email: str, sender: Optional[str] = None):
        """
        Args:
            to_email: Recipient address (the HireNova user's email).
            sender:   Override the default sender address.
        """
        self.to_email = to_email
        self.sender = sender or DEFAULT_SENDER

    def send(
        self,
        subject: str,
        body_text: str,
        body_html: Optional[str] = None,
    ) -> bool:
        """
        Send an email via SES.

        Args:
            subject:    Email subject line.
            body_text:  Plain-text body (always provided as fallback).
            body_html:  Optional HTML body — used when provided.

        Returns:
            True on success, False on failure (error is logged but not raised
            so a notification failure never kills an agent run).
        """
        message_body: dict = {
            "Text": {
                "Data": body_text,
                "Charset": "UTF-8",
            }
        }
        if body_html:
            message_body["Html"] = {
                "Data": body_html,
                "Charset": "UTF-8",
            }

        try:
            resp = _ses.send_email(
                Source=self.sender,
                Destination={"ToAddresses": [self.to_email]},
                Message={
                    "Subject": {"Data": subject, "Charset": "UTF-8"},
                    "Body": message_body,
                },
            )
            logger.info("[SES] Sent to %s | MessageId=%s",
                        self.to_email, resp["MessageId"])
            return True

        except ClientError as exc:
            error_code = exc.response["Error"]["Code"]
            logger.error("[SES] Failed to send to %s | %s: %s",
                         self.to_email, error_code, exc)
            return False


def send_admin_alert(subject: str, body: str) -> bool:
    """
    Send an alert to the configured admin address.

    Used by agents to report errors and unexpected failures.
    The admin address is set via the ADMIN_EMAIL environment variable.
    """
    admin_email = os.environ.get("ADMIN_EMAIL")
    if not admin_email:
        logger.warning("[SES] ADMIN_EMAIL not set — alert not sent: %s", subject)
        return False

    client = NotificationClient(to_email=admin_email)
    return client.send(subject=f"[HireNova Alert] {subject}", body_text=body)
