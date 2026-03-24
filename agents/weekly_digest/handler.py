"""
Weekly Digest Agent for HireNova.

Trigger: EventBridge cron — Monday 7:00 AM UTC.

Execution:
    1.  Query hirenova-activity for the past 7 days (all action types)
    2.  Query hirenova-drafts for pending draft count
    3.  Query hirenova-contacts for new leads and follow-ups due this week
    4.  Fetch upcoming calendar events for the next 7 days (if Calendar connected)
    5.  Calculate per-agent stats and hours-saved estimate
    6.  Call Sonnet to generate a narrative weekly summary
    7.  Send the digest via SES (HTML email)
    8.  Store the digest as DIGEST#LATEST in hirenova-users so the dashboard
        can display it in-app without scanning the activity feed
    9.  Log activity: action_type="digest_sent"

Hours-saved heuristic (conservative, user-visible estimate):
    email classified/handled   →  2 min each
    draft created              →  5 min each
    lead researched            → 30 min each
    follow-up drafted          → 10 min each
    meeting prepped            → 45 min each
"""
import logging
import os
from datetime import datetime, timezone, timedelta
from typing import Optional

import boto3
from boto3.dynamodb.conditions import Key, Attr

from base_agent import BaseAgent
from calendar_client import CalendarClient
from db import (
    users_table, drafts_table, contacts_table,
    tokens_table, activity_table, _sanitize,
)
from utils import user_pk, utcnow

logger = logging.getLogger(__name__)

# ── Hours-saved weights (minutes per action) ──────────────────────────────────

_MINUTES_PER_ACTION = {
    "email_classified": 2,
    "draft_created": 5,
    "lead_researched": 30,
    "follow_up_identified": 10,
    "meeting_prepped": 45,
    "invoice_tracked": 8,
}

# ── Sonnet prompts ────────────────────────────────────────────────────────────

_DIGEST_SYSTEM = """\
You are an executive assistant writing a Monday morning briefing for a small business owner.
Your tone is warm, direct, and motivating — like a trusted business partner who knows
the owner's week inside-out and is setting them up for success.

The briefing should:
  • Open with a punchy 1-sentence summary of the week ("Your agents had a strong week — X emails processed, Y leads found.")
  • Celebrate specific wins when the data supports it
  • Flag anything that needs the owner's attention (pending drafts, overdue follow-ups)
  • Preview what's coming this week (calendar events, scheduled follow-ups)
  • Close with a motivating one-liner

Write in flowing prose with light use of bold for names/numbers.
Do NOT use headers or bullet lists — write in paragraphs, 3-5 short ones.
Keep it under 300 words. Be specific, not generic.
"""

# ── HTML email template ───────────────────────────────────────────────────────

_HTML = """\
<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, sans-serif;
         background: #f0f0f5; padding: 32px 16px; color: #1a1a2e; }}
  .wrap {{ max-width: 640px; margin: 0 auto; }}
  .card {{ background: #fff; border-radius: 16px; overflow: hidden;
           box-shadow: 0 4px 20px rgba(0,0,0,0.08); }}
  .header {{ background: linear-gradient(135deg, #6c5ce7 0%, #a29bfe 100%);
             padding: 32px 36px; color: white; }}
  .header-title {{ font-size: 22px; font-weight: 700; letter-spacing: -0.3px; }}
  .header-sub {{ font-size: 13px; opacity: 0.85; margin-top: 4px; }}
  .hero {{ display: flex; align-items: center; gap: 24px; padding: 28px 36px;
           background: #faf9ff; border-bottom: 1px solid #ede9ff; }}
  .hero-num {{ font-size: 56px; font-weight: 800; color: #6c5ce7; line-height: 1; }}
  .hero-label {{ font-size: 14px; color: #636e72; line-height: 1.4; }}
  .hero-label strong {{ display: block; font-size: 18px; color: #2d3436; }}
  .stats {{ display: flex; gap: 0; border-bottom: 1px solid #f0eff5; }}
  .stat {{ flex: 1; padding: 18px 20px; text-align: center; border-right: 1px solid #f0eff5; }}
  .stat:last-child {{ border-right: none; }}
  .stat-n {{ font-size: 26px; font-weight: 700; color: #2d3436; }}
  .stat-l {{ font-size: 11px; color: #8888a0; margin-top: 3px; text-transform: uppercase;
             letter-spacing: 0.5px; }}
  .body {{ padding: 32px 36px; }}
  .section-title {{ font-size: 11px; font-weight: 600; text-transform: uppercase;
                    letter-spacing: 1px; color: #a29bfe; margin-bottom: 12px; }}
  .narrative {{ font-size: 15px; line-height: 1.7; color: #2d3436; white-space: pre-wrap; }}
  .meetings {{ margin-top: 28px; }}
  .meeting-item {{ display: flex; gap: 12px; padding: 10px 0;
                   border-bottom: 1px solid #f0eff5; font-size: 13px; }}
  .meeting-item:last-child {{ border-bottom: none; }}
  .meeting-time {{ color: #8888a0; white-space: nowrap; min-width: 90px; }}
  .meeting-title {{ color: #2d3436; font-weight: 500; }}
  .pending-bar {{ margin-top: 20px; background: #fff8e1; border-left: 3px solid #fdcb6e;
                  border-radius: 0 8px 8px 0; padding: 12px 16px; font-size: 13px; color: #636e72; }}
  .pending-bar strong {{ color: #2d3436; }}
  .footer {{ padding: 20px 36px; text-align: center; font-size: 12px; color: #b2bec3;
             border-top: 1px solid #f0eff5; }}
</style>
</head>
<body>
<div class="wrap">
<div class="card">

  <div class="header">
    <div class="header-title">📊 Your Week in Review</div>
    <div class="header-sub">Week of {week_of} &nbsp;·&nbsp; HireNova Weekly Digest</div>
  </div>

  <div class="hero">
    <div class="hero-num">{hours_saved}</div>
    <div class="hero-label">
      <strong>hours saved this week</strong>
      Your agents worked while you focused on what matters.
    </div>
  </div>

  <div class="stats">
    <div class="stat">
      <div class="stat-n">{emails_handled}</div>
      <div class="stat-l">Emails</div>
    </div>
    <div class="stat">
      <div class="stat-n">{leads_found}</div>
      <div class="stat-l">Leads</div>
    </div>
    <div class="stat">
      <div class="stat-n">{follow_ups}</div>
      <div class="stat-l">Follow-Ups</div>
    </div>
    <div class="stat">
      <div class="stat-n">{meetings_prepped}</div>
      <div class="stat-l">Meetings</div>
    </div>
    <div class="stat">
      <div class="stat-n">{drafts_created}</div>
      <div class="stat-l">Drafts</div>
    </div>
  </div>

  <div class="body">
    <div class="section-title">This Week's Summary</div>
    <div class="narrative">{narrative}</div>

    {meetings_section}

    {pending_section}
  </div>

  <div class="footer">
    HireNova.ai &nbsp;·&nbsp; Your Digital Team, Always On
  </div>

</div>
</div>
</body>
</html>
"""

_MEETINGS_HTML = """\
<div class="meetings">
  <div class="section-title" style="margin-top:0">This Week's Meetings</div>
  {items}
</div>"""

_MEETING_ITEM_HTML = """\
<div class="meeting-item">
  <div class="meeting-time">{time}</div>
  <div class="meeting-title">{title}</div>
</div>"""

_PENDING_HTML = """\
<div class="pending-bar">
  <strong>{count} draft{plural} waiting for your review.</strong>
  Log in to HireNova to approve, edit, or reject them.
</div>"""


# ── Agent class ───────────────────────────────────────────────────────────────

class WeeklyDigestAgent(BaseAgent):
    """
    Generates and delivers a personalised weekly digest every Monday morning.
    """

    def run(self) -> dict:
        now = datetime.now(timezone.utc)
        week_start = now - timedelta(days=7)
        week_start_iso = _iso(week_start)
        now_iso = _iso(now)

        # ── 1. Gather data ────────────────────────────────────────────────────
        activities = self._query_week_activities(week_start_iso, now_iso)
        stats = self._compute_stats(activities)

        pending_drafts = self._count_pending_drafts()
        new_leads = self._count_new_leads(week_start_iso)
        followups_due = self._count_followups_due(now_iso)
        upcoming_events = self._get_upcoming_events(now, now + timedelta(days=7))

        hours_saved = self._calc_hours_saved(stats)

        # ── 2. Build the data context passed to Sonnet ────────────────────────
        user_name = self.user_profile.get("business_name", "Your Business")
        week_of = week_start.strftime("%B %-d").replace("-", "").lstrip()  # best-effort
        # Portable date formatting
        week_of = f"{week_start.strftime('%B')} {week_start.day}"

        data_block = _build_data_block(
            stats=stats,
            pending_drafts=pending_drafts,
            new_leads=new_leads,
            followups_due=followups_due,
            upcoming_events=upcoming_events,
            hours_saved=hours_saved,
            business_name=user_name,
            week_of=week_of,
        )

        # ── 3. Generate narrative with Sonnet ─────────────────────────────────
        narrative = self._generate_narrative(data_block, user_name)

        # ── 4. Build HTML and plain-text email ────────────────────────────────
        html = self._render_html(
            narrative=narrative,
            stats=stats,
            hours_saved=hours_saved,
            pending_drafts=pending_drafts,
            upcoming_events=upcoming_events,
            week_of=week_of,
        )
        plain_text = self._render_plain_text(narrative, stats, hours_saved, pending_drafts, week_of)

        # ── 5. Store as DIGEST#LATEST for in-app display ──────────────────────
        self._store_digest_record(
            narrative=narrative,
            html=html,
            stats=stats,
            hours_saved=hours_saved,
            week_of=week_of,
        )

        # ── 6. Log activity ───────────────────────────────────────────────────
        summary = (
            f"Weekly digest sent — {stats['emails_handled']} emails, "
            f"{stats['leads_researched']} leads, ~{hours_saved:.1f} hrs saved"
        )
        self._log_activity(
            action_type="digest_sent",
            summary=summary,
            details={
                "week_of": week_of,
                "stats": stats,
                "hours_saved": round(hours_saved, 1),
                "pending_drafts": pending_drafts,
            },
        )

        # ── 7. Send via SES ───────────────────────────────────────────────────
        subject = f"📊 Your Week: {hours_saved:.1f} hrs saved, {stats['emails_handled']} emails handled"
        sent = self._send_notification(
            subject=subject,
            body_text=plain_text,
            body_html=html,
        )

        logger.info("[WeeklyDigest] Digest sent for user %s | sent=%s stats=%s",
                    self.user_id, sent, stats)

        return {
            "stats": stats,
            "hours_saved": round(hours_saved, 1),
            "sent": sent,
        }

    # ── Data gathering ────────────────────────────────────────────────────────

    def _query_week_activities(self, week_start_iso: str, now_iso: str) -> list[dict]:
        """
        Return all activity records from the past 7 days.

        Uses SK BETWEEN since query_pk only supports begins_with.
        Activity SK format: ACTIVITY#{iso_ts}#{uuid} — sorts lexicographically.
        """
        try:
            resp = activity_table().query(
                KeyConditionExpression=(
                    Key("PK").eq(user_pk(self.user_id)) &
                    Key("SK").between(
                        f"ACTIVITY#{week_start_iso}",
                        f"ACTIVITY#{now_iso}~",  # '~' is after all alphanumerics
                    )
                ),
                ScanIndexForward=False,
                Limit=500,
            )
            return _sanitize(resp.get("Items", []))
        except Exception as exc:
            logger.error("[WeeklyDigest] Activity query failed: %s", exc)
            return []

    def _compute_stats(self, activities: list[dict]) -> dict:
        """Tally activities by action_type into a stats dict."""
        stats = {
            "emails_handled": 0,
            "drafts_created": 0,
            "leads_researched": 0,
            "follow_ups_identified": 0,
            "meetings_prepped": 0,
            "invoices_tracked": 0,
            "total_actions": len(activities),
        }
        for act in activities:
            atype = act.get("action_type", "")
            if atype == "email_classified":
                # details may have a count; fall back to 1
                count = act.get("details", {}).get("total_processed", 1)
                stats["emails_handled"] += int(count) if isinstance(count, (int, float)) else 1
            elif atype == "draft_created":
                stats["drafts_created"] += 1
            elif atype == "lead_researched":
                stats["leads_researched"] += 1
            elif atype == "follow_up_identified":
                count = act.get("details", {}).get("drafts_created", 1)
                stats["follow_ups_identified"] += int(count) if isinstance(count, (int, float)) else 1
            elif atype == "meeting_prepped":
                stats["meetings_prepped"] += 1
            elif atype == "invoice_tracked":
                stats["invoices_tracked"] += 1
        return stats

    def _count_pending_drafts(self) -> int:
        """Count drafts with status='pending' awaiting user approval."""
        try:
            resp = drafts_table().query(
                KeyConditionExpression=(
                    Key("PK").eq(user_pk(self.user_id)) &
                    Key("SK").begins_with("DRAFT#")
                ),
                FilterExpression=Attr("status").eq("pending"),
                Limit=100,
            )
            return len(resp.get("Items", []))
        except Exception as exc:
            logger.warning("[WeeklyDigest] Pending drafts query failed: %s", exc)
            return 0

    def _count_new_leads(self, week_start_iso: str) -> int:
        """Count contacts with category='lead' created in the past 7 days."""
        try:
            resp = contacts_table().query(
                KeyConditionExpression=(
                    Key("PK").eq(user_pk(self.user_id)) &
                    Key("SK").begins_with("CONTACT#")
                ),
                FilterExpression=(
                    Attr("category").eq("lead") &
                    Attr("created_at").gte(week_start_iso)
                ),
                Limit=200,
            )
            return len(resp.get("Items", []))
        except Exception as exc:
            logger.warning("[WeeklyDigest] New leads query failed: %s", exc)
            return 0

    def _count_followups_due(self, now_iso: str) -> int:
        """Count contacts with follow-ups currently due (using the GSI)."""
        try:
            from utils import user_followup_gsi_pk
            resp = contacts_table().query(
                IndexName="follow_up-index",
                KeyConditionExpression=(
                    Key("user_followup").eq(user_followup_gsi_pk(self.user_id)) &
                    Key("follow_up_due_at").lte(now_iso)
                ),
                Limit=100,
            )
            return len(resp.get("Items", []))
        except Exception as exc:
            logger.warning("[WeeklyDigest] Follow-ups-due query failed: %s", exc)
            return 0

    def _get_upcoming_events(
        self,
        time_min: datetime,
        time_max: datetime,
    ) -> list[dict]:
        """Fetch this week's calendar events (graceful if Calendar not connected)."""
        try:
            resp = tokens_table().get_item(
                Key={"user_id": self.user_id, "provider": "google_calendar"}
            )
            token_item = resp.get("Item")
            if not token_item:
                return []
            calendar = CalendarClient.from_token_item(token_item.get("tokens", {}))
            events = calendar.list_upcoming_events(
                time_min=time_min,
                time_max=time_max,
                max_results=15,
            )
            return [e for e in events if not e["is_all_day"]]
        except Exception as exc:
            logger.warning("[WeeklyDigest] Calendar fetch failed: %s", exc)
            return []

    # ── Hours saved ───────────────────────────────────────────────────────────

    def _calc_hours_saved(self, stats: dict) -> float:
        """
        Estimate hours saved using conservative per-action-type weights.

        Weights (minutes):
            email_classified    →  2 min  (reading, sorting, deciding)
            draft_created       →  5 min  (composing a reply from scratch)
            lead_researched     → 30 min  (manual LinkedIn + Google search)
            follow_up_drafted   → 10 min  (remembering context + writing)
            meeting_prepped     → 45 min  (pre-meeting research + notes)
        """
        minutes = (
            stats["emails_handled"]       * _MINUTES_PER_ACTION["email_classified"] +
            stats["drafts_created"]       * _MINUTES_PER_ACTION["draft_created"] +
            stats["leads_researched"]     * _MINUTES_PER_ACTION["lead_researched"] +
            stats["follow_ups_identified"] * _MINUTES_PER_ACTION["follow_up_identified"] +
            stats["meetings_prepped"]     * _MINUTES_PER_ACTION["meeting_prepped"] +
            stats["invoices_tracked"]     * _MINUTES_PER_ACTION["invoice_tracked"]
        )
        return round(minutes / 60, 1)

    # ── Narrative generation ──────────────────────────────────────────────────

    def _generate_narrative(self, data_block: str, business_name: str) -> str:
        """Call Sonnet to write the weekly narrative. Falls back to a template."""
        try:
            result = self._call_llm(
                messages=[{"role": "user", "content": data_block}],
                system=_DIGEST_SYSTEM,
                model="sonnet",
                max_tokens=600,
            )
            text = result.get("text", "").strip()
            if text:
                return text
        except Exception as exc:
            logger.error("[WeeklyDigest] Sonnet call failed: %s", exc)

        # Fallback plain summary
        return (
            f"Your HireNova agents had a productive week. "
            f"They handled your inbox, researched leads, and kept your pipeline moving — "
            f"all while you focused on running {business_name}."
        )

    # ── Storage ───────────────────────────────────────────────────────────────

    def _store_digest_record(
        self,
        narrative: str,
        html: str,
        stats: dict,
        hours_saved: float,
        week_of: str,
    ) -> None:
        """
        Write the digest to SK=DIGEST#LATEST in the users table.

        This gives the dashboard an O(1) lookup without scanning the activity feed.
        The previous record is overwritten — only the latest digest is kept inline;
        history lives in the activity table.
        """
        now = utcnow()
        try:
            users_table().put_item(Item={
                "PK": user_pk(self.user_id),
                "SK": "DIGEST#LATEST",
                "week_of": week_of,
                "narrative": narrative,
                "digest_html": html,
                "stats": stats,
                "hours_saved": str(hours_saved),   # Decimal-safe as string
                "created_at": now,
            })
        except Exception as exc:
            logger.warning("[WeeklyDigest] Failed to store DIGEST#LATEST: %s", exc)

    # ── Rendering ─────────────────────────────────────────────────────────────

    def _render_html(
        self,
        narrative: str,
        stats: dict,
        hours_saved: float,
        pending_drafts: int,
        upcoming_events: list[dict],
        week_of: str,
    ) -> str:
        # Meetings section
        if upcoming_events:
            items_html = ""
            for ev in upcoming_events[:7]:
                time_str = _short_time(ev.get("start", ""))
                items_html += _MEETING_ITEM_HTML.format(
                    time=time_str,
                    title=ev.get("title", "(No title)"),
                )
            meetings_section = _MEETINGS_HTML.format(items=items_html)
        else:
            meetings_section = ""

        # Pending drafts bar
        if pending_drafts > 0:
            pending_section = _PENDING_HTML.format(
                count=pending_drafts,
                plural="s" if pending_drafts != 1 else "",
            )
        else:
            pending_section = ""

        hours_str = f"{hours_saved:.1f}" if hours_saved != int(hours_saved) else str(int(hours_saved))

        return _HTML.format(
            week_of=week_of,
            hours_saved=hours_str,
            emails_handled=stats["emails_handled"],
            leads_found=stats["leads_researched"],
            follow_ups=stats["follow_ups_identified"],
            meetings_prepped=stats["meetings_prepped"],
            drafts_created=stats["drafts_created"],
            narrative=narrative,
            meetings_section=meetings_section,
            pending_section=pending_section,
        )

    def _render_plain_text(
        self,
        narrative: str,
        stats: dict,
        hours_saved: float,
        pending_drafts: int,
        week_of: str,
    ) -> str:
        lines = [
            f"YOUR WEEK IN REVIEW — Week of {week_of}",
            "=" * 48,
            "",
            f"⏱  {hours_saved:.1f} hours saved this week",
            "",
            f"  Emails handled:    {stats['emails_handled']}",
            f"  Leads researched:  {stats['leads_researched']}",
            f"  Follow-ups sent:   {stats['follow_ups_identified']}",
            f"  Meetings prepped:  {stats['meetings_prepped']}",
            f"  Drafts created:    {stats['drafts_created']}",
            "",
            "WEEKLY SUMMARY",
            "-" * 48,
            narrative,
            "",
        ]
        if pending_drafts > 0:
            lines += [
                f"PENDING APPROVAL: {pending_drafts} draft{'s' if pending_drafts != 1 else ''} waiting.",
                "Log in to HireNova to review them.",
                "",
            ]
        lines += [
            "—",
            "HireNova.ai · Your Digital Team, Always On",
        ]
        return "\n".join(lines)


# ── Module-level helpers ──────────────────────────────────────────────────────

def _iso(dt: datetime) -> str:
    """UTC datetime → ISO 8601 string without microseconds."""
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _short_time(iso_str: str) -> str:
    """Convert ISO datetime to 'Mon Mar 9, 2:00 PM' style."""
    if not iso_str:
        return "TBD"
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        day = str(dt.day)
        hour_12 = dt.strftime("%I").lstrip("0") or "12"
        return dt.strftime(f"%a %b {day}, {hour_12}:%M %p")
    except Exception:
        return iso_str[:16]


def _build_data_block(
    stats: dict,
    pending_drafts: int,
    new_leads: int,
    followups_due: int,
    upcoming_events: list[dict],
    hours_saved: float,
    business_name: str,
    week_of: str,
) -> str:
    """Build the structured data block sent to Sonnet as context."""
    events_text = ""
    if upcoming_events:
        event_lines = [
            f"  - {ev.get('title', '(No title)')} at {_short_time(ev.get('start', ''))}"
            f"{' with ' + ', '.join(ev['attendees'][:2]) if ev.get('attendees') else ''}"
            for ev in upcoming_events[:7]
        ]
        events_text = "UPCOMING MEETINGS THIS WEEK:\n" + "\n".join(event_lines)
    else:
        events_text = "UPCOMING MEETINGS THIS WEEK: None scheduled (or Calendar not connected)"

    return f"""
WEEKLY DIGEST DATA — Week of {week_of}
Business: {business_name}

LAST WEEK'S ACTIVITY:
  Emails handled (classified/processed): {stats['emails_handled']}
  Draft emails created by agents:        {stats['drafts_created']}
  Leads researched by Lead Scout:        {stats['leads_researched']}
  Follow-ups drafted:                    {stats['follow_ups_identified']}
  Meeting briefs prepared:               {stats['meetings_prepped']}
  Invoices tracked:                      {stats['invoices_tracked']}
  Total agent actions:                   {stats['total_actions']}
  Estimated hours saved:                 {hours_saved:.1f}

NEW THIS WEEK:
  New leads added to contacts: {new_leads}

CURRENT STATUS:
  Drafts waiting for approval: {pending_drafts}
  Follow-ups overdue:          {followups_due}

{events_text}

Write the Monday morning briefing now. Be warm, specific, and encouraging.
Reference actual numbers. If it was a quiet week, acknowledge it briefly and
look forward to the week ahead.
""".strip()


# ── Lambda entry point ────────────────────────────────────────────────────────

def handler(event: dict, context) -> dict:
    """
    Lambda handler — invoked by EventBridge Monday 7:00 AM UTC.

    Expected event: { "user_id": "...", "agent_id": "..." }
    Falls back to DEFAULT_USER_ID / DEFAULT_AGENT_ID env vars.
    """
    user_id = event.get("user_id") or os.environ.get("DEFAULT_USER_ID", "")
    agent_id = event.get("agent_id") or os.environ.get("DEFAULT_AGENT_ID", "weekly-digest")

    if not user_id:
        logger.error("[WeeklyDigest] No user_id in event or DEFAULT_USER_ID env var")
        return {"statusCode": 400, "error": "Missing user_id"}

    agent = WeeklyDigestAgent(user_id=user_id, agent_id=agent_id)
    result = agent.execute()

    logger.info("[WeeklyDigest] Run complete: %s", result)
    return {"statusCode": 200, **result}
