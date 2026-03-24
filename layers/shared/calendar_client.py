"""
Google Calendar API client for HireNova agents.

Direct wrapper around the Google Calendar API — no MCP tool-use scaffolding.
Agents import this class and call plain Python methods.

Token storage follows the same pattern as GmailClient:
  hirenova-{stage}-tokens table, provider = "google_calendar"
  (The calendar token is stored separately so Gmail and Calendar OAuth flows
  can be granted independently during onboarding.)
"""
import logging
from datetime import datetime, timezone
from typing import Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

logger = logging.getLogger(__name__)

# Events with no external attendees are skipped (internal blocks, reminders, etc.)
_MIN_ATTENDEES = 1


def _parse_event(item: dict) -> dict:
    """
    Normalise a raw Google Calendar event into the shape used by agents.

    Keys returned:
        id, title, start (ISO str), end (ISO str),
        attendees (list of bare email strings, self excluded),
        description, location, hangout_link, organizer_email,
        is_all_day (bool)
    """
    start_block = item.get("start", {})
    end_block = item.get("end", {})
    is_all_day = "date" in start_block and "dateTime" not in start_block

    attendees = [
        a["email"]
        for a in item.get("attendees", [])
        if not a.get("self") and not a.get("resource") and a.get("email")
    ]

    return {
        "id": item.get("id", ""),
        "title": item.get("summary", "(No title)"),
        "start": start_block.get("dateTime") or start_block.get("date", ""),
        "end": end_block.get("dateTime") or end_block.get("date", ""),
        "attendees": attendees,
        "description": (item.get("description") or "").strip(),
        "location": (item.get("location") or "").strip(),
        "hangout_link": item.get("hangoutLink", ""),
        "organizer_email": item.get("organizer", {}).get("email", ""),
        "is_all_day": is_all_day,
    }


class CalendarClient:
    """
    Thin, synchronous Google Calendar API wrapper for HireNova agents.

    Construct via CalendarClient.from_token_item() using a row from the
    hirenova-tokens DynamoDB table (provider = "google_calendar").
    """

    def __init__(self, credentials: Credentials):
        self._creds = credentials
        self._service = build("calendar", "v3", credentials=self._creds, cache_discovery=False)

    @classmethod
    def from_token_item(cls, token_item: dict) -> "CalendarClient":
        """
        Build a CalendarClient from a DynamoDB token record.

        Args:
            token_item: The 'tokens' sub-dict from the hirenova-tokens table row.

        Raises:
            ValueError: if the token record is empty or missing required fields.
        """
        if not token_item or not token_item.get("token"):
            raise ValueError("Empty or missing Calendar token record.")

        creds = Credentials(
            token=token_item["token"],
            refresh_token=token_item.get("refresh_token"),
            token_uri=token_item.get("token_uri", "https://oauth2.googleapis.com/token"),
            client_id=token_item["client_id"],
            client_secret=token_item["client_secret"],
            scopes=token_item.get("scopes", []),
        )

        if creds.expired and creds.refresh_token:
            creds.refresh(Request())

        return cls(credentials=creds)

    # ──────────────────────────────────────────
    # Read operations
    # ──────────────────────────────────────────

    def list_upcoming_events(
        self,
        time_min: datetime,
        time_max: datetime,
        max_results: int = 20,
    ) -> list[dict]:
        """
        Return events from the user's primary calendar in [time_min, time_max).

        Both arguments must be timezone-aware UTC datetimes.
        All-day events are included but flagged with is_all_day=True.

        Args:
            time_min:    Window start (inclusive).
            time_max:    Window end (exclusive).
            max_results: Upper bound on events returned.

        Returns:
            List of normalised event dicts (see _parse_event).
            Returns [] on any API error.
        """
        try:
            resp = self._service.events().list(
                calendarId="primary",
                timeMin=time_min.isoformat(),
                timeMax=time_max.isoformat(),
                maxResults=max_results,
                singleEvents=True,   # expand recurring events
                orderBy="startTime",
            ).execute()
        except HttpError as exc:
            logger.error("[Calendar] list_upcoming_events failed: %s", exc)
            return []

        return [_parse_event(item) for item in resp.get("items", [])]

    def get_event(self, event_id: str) -> Optional[dict]:
        """
        Fetch a single event by its ID.

        Returns a normalised event dict, or None on any API error.
        """
        try:
            item = self._service.events().get(
                calendarId="primary",
                eventId=event_id,
            ).execute()
        except HttpError as exc:
            logger.error("[Calendar] get_event failed for %s: %s", event_id, exc)
            return None

        return _parse_event(item)
