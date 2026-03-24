"""
Meeting Prep Agent for HireNova.

Trigger: EventBridge every 15 minutes.

For each calendar event starting 45–90 minutes from now (and not yet prepped):
    1.  Fetch event attendees from Google Calendar API
    2.  Look up each attendee in hirenova-contacts (company, role, research_summary)
    3.  Pull recent email threads with each attendee via Gmail API
    4.  Recall previous meeting notes from agent memory
    5.  Generate a one-page meeting brief using Sonnet:
            • Who you're meeting (bio, role, company, fit)
            • What you last discussed (from email context)
            • Suggested talking points
            • Open action items inferred from threads
    6.  Save the brief as a meeting_brief draft
    7.  Send brief via SES notification
    8.  Mark event as prepped in agent memory (prevents duplicate prep)
    9.  Log activity

The 45–90 minute window + 15 minute polling schedule means the agent always
fires at least once between 90 and 45 minutes before a meeting, and memory-based
deduplication ensures the same event is never prepped twice.
"""
import logging
import os
from datetime import datetime, timezone, timedelta
from typing import Optional

from base_agent import BaseAgent
from calendar_client import CalendarClient
from db import contacts_table, tokens_table
from gmail_client import GmailClient
from utils import user_pk, contact_sk

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

# Look ahead window: events starting between these offsets are eligible
_WINDOW_MIN_MINUTES = 45
_WINDOW_MAX_MINUTES = 90

# Max email threads fetched per attendee (avoids token bloat)
_MAX_THREADS_PER_ATTENDEE = 2
_MAX_THREAD_MESSAGES = 3
_THREAD_BODY_LIMIT = 800   # chars per message in thread context

# Max attendees to deeply research (focus brief on key contacts)
_MAX_ATTENDEES_FULL = 5

# ── System prompt ─────────────────────────────────────────────────────────────

_BRIEF_SYSTEM = """\
You are an expert executive assistant preparing a one-page pre-meeting brief.

The brief should be concise, scannable, and immediately useful. Write in a
professional but direct tone. Focus on what the user needs to walk in confident.

Output the brief in clean Markdown with these exact sections:

## Meeting Brief: {title}
**When:** {when}
**Who You're Meeting:** (names, roles, companies — pull from context)
**Location / Link:** {location}

---

### Who You're Meeting
For each external attendee: name, role, company, a 1-2 sentence background,
and any notable details from the contact record. If no data is available,
note that they're a new contact.

### What You Last Discussed
Summarise the most recent relevant email thread(s). Be specific — dates,
topics, any commitments made. If there's no prior history, say so.

### Suggested Talking Points
3-5 bullet points the user should raise, based on the conversation history,
contact research, and meeting context.

### Open Action Items
Any outstanding commitments from previous emails (e.g. "You said you'd send
the proposal", "They asked for a follow-up by X"). If none are apparent, omit
this section.

### Quick Background
One paragraph on the company/organisation if enough data is available.
Skip if attendees are purely personal/internal.

---
Keep the whole brief under 600 words. Use bullet points liberally.
Do not invent facts — if you don't know something, say so briefly.
"""

# ── HTML notification template ────────────────────────────────────────────────

_EMAIL_HTML_TEMPLATE = """\
<!DOCTYPE html>
<html>
<head>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
         background: #f5f5f5; margin: 0; padding: 20px; color: #1a1a2e; }}
  .card {{ background: #fff; border-radius: 12px; padding: 32px; max-width: 640px;
           margin: 0 auto; box-shadow: 0 2px 8px rgba(0,0,0,0.08); }}
  h2 {{ color: #6c5ce7; margin-top: 0; }}
  h3 {{ color: #2d3436; border-bottom: 1px solid #e0e0e0; padding-bottom: 6px; }}
  ul {{ padding-left: 20px; }}
  li {{ margin-bottom: 4px; }}
  .meta {{ color: #636e72; font-size: 13px; margin-bottom: 24px; }}
  .footer {{ font-size: 12px; color: #b2bec3; margin-top: 24px; text-align: center; }}
  pre {{ white-space: pre-wrap; font-family: inherit; }}
</style>
</head>
<body>
<div class="card">
  <h2>📅 Meeting Brief Ready</h2>
  <p class="meta">HireNova prepared this brief 1 hour before your meeting.</p>
  <pre>{brief_content}</pre>
  <div class="footer">HireNova.ai · Your Digital Team, Always On</div>
</div>
</body>
</html>
"""


# ── Agent class ───────────────────────────────────────────────────────────────

class MeetingPrepAgent(BaseAgent):
    """
    Prepares a one-page meeting brief for each upcoming calendar event.
    """

    def run(self) -> dict:
        """
        Main execution — scans for upcoming events and preps briefs.

        Returns a summary dict: {events_checked, briefs_created, events_skipped}
        """
        # ── Step 1: Init Calendar and Gmail clients ───────────────────────────
        calendar = self._init_calendar()
        gmail = self._init_gmail()  # Optional — graceful fallback if not connected

        if calendar is None:
            logger.warning("[MeetingPrep] No Calendar token — skipping run for user %s",
                           self.user_id)
            return {"events_checked": 0, "briefs_created": 0, "events_skipped": 0}

        # ── Step 2: Find qualifying events ───────────────────────────────────
        events = self._get_upcoming_events(calendar)
        logger.info("[MeetingPrep] Found %d upcoming events in window", len(events))

        briefs_created = 0
        events_skipped = 0

        for event in events:
            event_id = event["id"]

            # Skip events with no external attendees (e.g. reminders, blocks)
            if not event["attendees"]:
                events_skipped += 1
                logger.debug("[MeetingPrep] Skipping event %s — no attendees", event_id)
                continue

            # Skip already-prepped events (idempotency across 15-min poll runs)
            if self._already_prepped(event_id):
                events_skipped += 1
                logger.info("[MeetingPrep] Skipping event %s — already prepped", event_id)
                continue

            # ── Step 3: Enrich attendees ──────────────────────────────────────
            attendee_profiles = self._get_attendee_profiles(
                event["attendees"][:_MAX_ATTENDEES_FULL]
            )

            # ── Step 4: Fetch email thread context ────────────────────────────
            thread_context = self._fetch_thread_context(event["attendees"], gmail)

            # ── Step 5: Recall previous meeting notes ─────────────────────────
            previous_notes = self._recall_meeting_notes(event_id, event["attendees"])

            # ── Step 6: Generate brief with Sonnet ───────────────────────────
            brief = self._generate_brief(event, attendee_profiles, thread_context, previous_notes)

            if not brief:
                logger.warning("[MeetingPrep] Brief generation failed for event %s", event_id)
                events_skipped += 1
                continue

            # ── Step 7: Save as draft ─────────────────────────────────────────
            subject = f"Meeting Brief: {event['title']}"
            draft_sk = self._create_draft(
                draft_type="meeting_brief",
                subject=subject,
                recipient=self.user_profile.get("email", ""),
                body=brief,
                context={
                    "event_id": event_id,
                    "event_title": event["title"],
                    "event_start": event["start"],
                    "attendees": event["attendees"],
                },
            )

            # ── Step 8: Mark as prepped in memory ────────────────────────────
            self._mark_prepped(event_id, event["title"], event["start"])

            # ── Step 9: Log activity ──────────────────────────────────────────
            attendee_names = self._attendee_names(attendee_profiles, event["attendees"])
            self._log_activity(
                action_type="meeting_prepped",
                summary=f"Prepared brief for '{event['title']}' — {attendee_names}",
                details={
                    "event_id": event_id,
                    "event_title": event["title"],
                    "event_start": event["start"],
                    "attendees": event["attendees"],
                    "draft_sk": draft_sk,
                },
            )

            # ── Step 10: Send SES notification ────────────────────────────────
            self._send_brief_notification(event, brief)

            briefs_created += 1
            logger.info("[MeetingPrep] Brief created for event %s: %s", event_id, event["title"])

        return {
            "events_checked": len(events),
            "briefs_created": briefs_created,
            "events_skipped": events_skipped,
        }

    # ── Client initialisation ─────────────────────────────────────────────────

    def _init_calendar(self) -> Optional[CalendarClient]:
        """
        Load the Google Calendar OAuth token for this user from DynamoDB.
        Returns None gracefully if no calendar token exists.
        """
        try:
            resp = tokens_table().get_item(
                Key={"user_id": self.user_id, "provider": "google_calendar"}
            )
            item = resp.get("Item")
            if not item:
                return None
            return CalendarClient.from_token_item(item.get("tokens", {}))
        except Exception as exc:
            logger.error("[MeetingPrep] Calendar token load failed: %s", exc)
            return None

    def _init_gmail(self) -> Optional[GmailClient]:
        """
        Load the Gmail OAuth token. Returns None gracefully — email context
        is useful but not required for meeting prep.
        """
        try:
            resp = tokens_table().get_item(
                Key={"user_id": self.user_id, "provider": "google"}
            )
            item = resp.get("Item")
            if not item:
                return None
            return GmailClient.from_token_item(item.get("tokens", {}))
        except Exception as exc:
            logger.warning("[MeetingPrep] Gmail token load failed: %s", exc)
            return None

    # ── Event fetching ────────────────────────────────────────────────────────

    def _get_upcoming_events(self, calendar: CalendarClient) -> list[dict]:
        """
        Return events starting in [now + 45 min, now + 90 min].
        All-day events are excluded — they don't need meeting prep.
        """
        now = datetime.now(timezone.utc)
        time_min = now + timedelta(minutes=_WINDOW_MIN_MINUTES)
        time_max = now + timedelta(minutes=_WINDOW_MAX_MINUTES)

        events = calendar.list_upcoming_events(
            time_min=time_min,
            time_max=time_max,
            max_results=10,
        )

        # Filter out all-day events and events with no start time
        return [e for e in events if not e["is_all_day"] and e["start"]]

    # ── Idempotency ───────────────────────────────────────────────────────────

    def _already_prepped(self, event_id: str) -> bool:
        """
        Check if this event has already been prepped.
        We store MEMORY#meeting_prepped#{event_id} after each brief is created.
        """
        from db import get_item, agent_memory_table
        from utils import memory_sk
        existing = get_item(
            agent_memory_table,
            user_pk(self.user_id),
            memory_sk("meeting_prepped", event_id),
        )
        return existing is not None

    def _mark_prepped(self, event_id: str, title: str, start: str) -> None:
        """Store a memory record so this event is never prepped again."""
        self._save_memory(
            memory_type="meeting_prepped",
            key=event_id,
            value=f"Brief created for '{title}' at {start}",
            confidence=1.0,
        )

    # ── Contact enrichment ────────────────────────────────────────────────────

    def _get_attendee_profiles(self, attendee_emails: list[str]) -> dict:
        """
        Look up each attendee in hirenova-contacts.

        Returns {email: contact_dict} for known contacts.
        Unknown attendees get a minimal stub.
        """
        profiles = {}
        for email in attendee_emails:
            try:
                resp = contacts_table().get_item(
                    Key={"PK": user_pk(self.user_id), "SK": contact_sk(email)}
                )
                item = resp.get("Item")
                if item:
                    profiles[email] = {
                        "name": item.get("name", email),
                        "role": item.get("role", ""),
                        "company": item.get("company", ""),
                        "research_summary": item.get("research_summary", ""),
                        "category": item.get("category", ""),
                        "notes": item.get("notes", []),
                        "last_interaction_at": item.get("last_interaction_at", ""),
                    }
                else:
                    profiles[email] = {"name": email, "role": "", "company": "", "research_summary": ""}
            except Exception as exc:
                logger.warning("[MeetingPrep] Contact lookup failed for %s: %s", email, exc)
                profiles[email] = {"name": email, "role": "", "company": "", "research_summary": ""}

        return profiles

    # ── Email thread context ──────────────────────────────────────────────────

    def _fetch_thread_context(
        self,
        attendee_emails: list[str],
        gmail: Optional[GmailClient],
    ) -> str:
        """
        Search Gmail for recent threads with each attendee.

        Returns a formatted string summarising the most relevant threads.
        Falls back to "(No email history available)" if Gmail is unavailable.
        """
        if gmail is None:
            return "(No email history available — Gmail not connected)"

        thread_sections = []

        for email in attendee_emails[:_MAX_ATTENDEES_FULL]:
            try:
                # Find recent messages with this person
                messages = gmail.search_messages(
                    query=f"from:{email} OR to:{email}",
                    max_results=_MAX_THREADS_PER_ATTENDEE,
                )
                if not messages:
                    continue

                # Fetch the most recent full thread
                thread_id = messages[0].get("thread_id")
                if not thread_id:
                    continue

                thread_messages = gmail.get_thread_messages(
                    thread_id=thread_id,
                    max_messages=_MAX_THREAD_MESSAGES,
                )
                if not thread_messages:
                    continue

                # Format thread for LLM context
                thread_text = _format_thread(thread_messages)
                thread_sections.append(
                    f"--- Thread with {email} ---\n{thread_text}"
                )

            except Exception as exc:
                logger.warning("[MeetingPrep] Thread fetch failed for %s: %s", email, exc)

        if not thread_sections:
            return "(No prior email history found with these attendees)"

        return "\n\n".join(thread_sections)

    # ── Previous meeting notes ────────────────────────────────────────────────

    def _recall_meeting_notes(self, event_id: str, attendee_emails: list[str]) -> str:
        """
        Pull any previous meeting-related memories for the attendees.

        Looks for memory entries of type "meeting_notes" keyed by email.
        """
        notes_parts = []
        memory_dict = self._get_memory_dict()

        for email in attendee_emails:
            key = f"meeting_notes_{email}"
            if key in memory_dict:
                notes_parts.append(f"Previous notes on {email}: {memory_dict[key]}")

        # Also check for general contact preferences
        for email in attendee_emails:
            key = email.replace("@", "_at_")
            if key in memory_dict:
                notes_parts.append(f"Contact preference for {email}: {memory_dict[key]}")

        return "\n".join(notes_parts) if notes_parts else "(No previous meeting notes on file)"

    # ── Brief generation ──────────────────────────────────────────────────────

    def _generate_brief(
        self,
        event: dict,
        attendee_profiles: dict,
        thread_context: str,
        previous_notes: str,
    ) -> Optional[str]:
        """
        Call Sonnet to generate the meeting brief.

        Returns the brief as a Markdown string, or None if generation fails.
        """
        # Build the user message with all gathered context
        attendees_text = _format_attendee_profiles(attendee_profiles)
        event_time = _format_event_time(event["start"])
        location_text = event.get("location") or event.get("hangout_link") or "Not specified"

        user_content = f"""
MEETING DETAILS
===============
Title: {event['title']}
When: {event_time}
Location/Link: {location_text}
Calendar Description: {event.get('description') or '(none)'}

ATTENDEES
=========
{attendees_text}

EMAIL HISTORY
=============
{thread_context}

PREVIOUS NOTES
==============
{previous_notes}

USER'S BUSINESS CONTEXT
========================
Business: {self.user_profile.get('business_name', 'Unknown')}
Description: {self.user_profile.get('business_description', '')}
Ideal Customer: {self.user_profile.get('ideal_customer', '')}

Please write the meeting brief now.
""".strip()

        # Fill in the system prompt template
        system = _BRIEF_SYSTEM.format(
            title=event["title"],
            when=event_time,
            location=location_text,
        )

        try:
            result = self._call_llm(
                messages=[{"role": "user", "content": user_content}],
                system=system,
                model="sonnet",
                max_tokens=1500,
            )
            brief_text = result.get("text", "").strip()
            if not brief_text:
                return None
            return brief_text
        except Exception as exc:
            logger.error("[MeetingPrep] Sonnet call failed: %s", exc)
            return None

    # ── Notification ──────────────────────────────────────────────────────────

    def _send_brief_notification(self, event: dict, brief: str) -> None:
        """Send the brief via SES email with a formatted HTML version."""
        event_time = _format_event_time(event["start"])
        subject = f"📅 Meeting Brief Ready: {event['title']} at {event_time}"
        html = _EMAIL_HTML_TEMPLATE.format(
            brief_content=brief.replace("{", "{{").replace("}", "}}")
        )
        self._send_notification(
            subject=subject,
            body_text=brief,
            body_html=html,
        )

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _attendee_names(self, profiles: dict, emails: list[str]) -> str:
        """Return a readable string of attendee names for the activity log."""
        names = []
        for email in emails[:3]:
            p = profiles.get(email, {})
            name = p.get("name") or email
            names.append(name)
        result = ", ".join(names)
        if len(emails) > 3:
            result += f" + {len(emails) - 3} more"
        return result


# ── Module-level helpers ──────────────────────────────────────────────────────

def _format_thread(messages: list[dict]) -> str:
    """Format a list of thread messages into a compact readable string."""
    parts = []
    for msg in messages:
        date = msg.get("date", "")[:16]  # trim to YYYY-MM-DD HH:MM
        sender = msg.get("from", "Unknown")
        body = (msg.get("body") or msg.get("snippet") or "")[:_THREAD_BODY_LIMIT]
        parts.append(f"[{date}] From: {sender}\n{body}")
    return "\n\n".join(parts)


def _format_attendee_profiles(profiles: dict) -> str:
    """Format attendee profiles into a readable block for the LLM prompt."""
    sections = []
    for email, p in profiles.items():
        lines = [f"Email: {email}"]
        if p.get("name") and p["name"] != email:
            lines.append(f"Name: {p['name']}")
        if p.get("role"):
            lines.append(f"Role: {p['role']}")
        if p.get("company"):
            lines.append(f"Company: {p['company']}")
        if p.get("research_summary"):
            lines.append(f"Research: {p['research_summary'][:500]}")
        if p.get("notes"):
            lines.append(f"Notes: {'; '.join(str(n) for n in p['notes'][:3])}")
        sections.append("\n".join(lines))
    return "\n\n".join(sections) if sections else "(No attendee data available)"


def _format_event_time(iso_str: str) -> str:
    """Convert an ISO datetime string to a human-readable format."""
    if not iso_str:
        return "Unknown time"
    try:
        # Handle both 'Z' and '+HH:MM' timezone formats
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        # Avoid %-d / %-I which are Linux-only strftime flags
        day = str(dt.day)
        hour_12 = dt.strftime("%I").lstrip("0") or "12"
        return dt.strftime(f"%A, %B {day} at {hour_12}:%M %p %Z")
    except Exception:
        return iso_str


# ── Lambda entry point ────────────────────────────────────────────────────────

def handler(event: dict, context) -> dict:
    """
    Lambda handler — invoked by EventBridge every 15 minutes.

    Expected event payload:
        { "user_id": "...", "agent_id": "..." }

    Falls back to DEFAULT_USER_ID / DEFAULT_AGENT_ID env vars for
    Phase 1 (single-user deployment via EventBridge Input).
    """
    user_id = (
        event.get("user_id")
        or os.environ.get("DEFAULT_USER_ID", "")
    )
    agent_id = (
        event.get("agent_id")
        or os.environ.get("DEFAULT_AGENT_ID", "meeting-prep")
    )

    if not user_id:
        logger.error("[MeetingPrep] No user_id in event or DEFAULT_USER_ID env var")
        return {"statusCode": 400, "error": "Missing user_id"}

    agent = MeetingPrepAgent(user_id=user_id, agent_id=agent_id)
    result = agent.execute()

    logger.info("[MeetingPrep] Run complete: %s", result)
    return {"statusCode": 200, **result}
