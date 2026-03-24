"""
Lead Researcher Agent — Lambda handler.

Trigger: Event-driven
  • Inbox Manager invokes this asynchronously when a new lead contact is created.
  • Dashboard calls POST /contacts/{contact_id}/research on-demand.

Event payload:
  { "user_id": "<cognito_sub>", "agent_id": "lead_researcher",
    "contact_email": "alice@acme.com" }

Job:
  1. Load the contact record from hirenova-contacts
  2. Run a Sonnet tool-use research loop (search_web / fetch_page) to gather:
       - company overview, size, industry
       - person's role and background
       - recent news or activity
  3. Synthesize findings into a structured briefing with a fit score (1–10)
     and suggested talking points — in a second, tool-free Sonnet call
  4. Update the contact record with research_summary + briefing fields
  5. Log activity to hirenova-activity
  6. Save company/person context to agent memory
  7. Send the briefing to the user via SES notification
"""
import json
import logging
import os
import re
import sys

sys.path.insert(0, "/opt/python")

from base_agent import BaseAgent
from db import get_item, update_item, contacts_table
from utils import user_pk, contact_sk, utcnow
from web_client import RESEARCH_TOOLS, execute_research_tool

logger = logging.getLogger()
logger.setLevel(logging.INFO)


# ──────────────────────────────────────────────────────────────────
# Prompts
# ──────────────────────────────────────────────────────────────────

_RESEARCH_SYSTEM = """You are a business intelligence researcher for a small business owner.

Your task is to research a new lead contact — a person who has reached out or been identified
as a potential customer. Use the search_web and fetch_page tools to gather information.

Conduct exactly these three research passes (use the tools in this order):
  1. Search for the PERSON: their full name + company, LinkedIn profile, role, background.
  2. Search for the COMPANY: overview, size, industry, products/services, funding, recent news.
  3. Search for RECENT ACTIVITY: news, press releases, job postings, or events in the last
     6–12 months that signal growth, challenges, or relevant context.

After completing your research, write a comprehensive research report covering all three areas.
Be specific and cite concrete facts you found (employee count, funding amount, product names, etc.).
If you could not find information on something, say so explicitly — do not fabricate."""

_SYNTHESIS_SYSTEM = """You are a business intelligence analyst.

Given a research report about a lead contact, produce a structured JSON briefing.
Return ONLY valid JSON — no markdown fences, no preamble, no trailing text.

The JSON must have exactly these fields:
{{
  "company_overview":   string — 1–2 sentence description of the company,
  "company_size":       string — estimated headcount or range (e.g. "50–100 employees"),
  "industry":           string — primary industry/sector (e.g. "B2B SaaS / HR Tech"),
  "person_role":        string — the contact's job title or function,
  "person_background":  string — relevant career background, 1–3 sentences,
  "recent_news":        array of strings — up to 3 notable recent developments,
  "fit_score":          integer 1–10 — how well this lead matches the ideal customer profile,
  "fit_reasoning":      string — 1–2 sentences explaining the fit score,
  "talking_points":     array of 3 strings — specific, personalised talking points for outreach,
  "research_summary":   string — one concise paragraph (3–5 sentences) capturing the most
                        important facts; this is stored on the contact record and read by
                        other agents, so make it information-dense
}}

Ideal customer profile for this business:
{ideal_customer}

Business description:
{business_description}

Scoring guidance:
  9–10  Perfect fit: matches ICP exactly, clear pain point, decision-maker
  7–8   Strong fit: close match, likely buyer, some qualifications missing
  5–6   Moderate fit: some overlap but significant gaps
  3–4   Weak fit: different industry or stage, unlikely to convert
  1–2   No fit: completely outside target market"""


# ──────────────────────────────────────────────────────────────────
# LeadResearcherAgent
# ──────────────────────────────────────────────────────────────────

class LeadResearcherAgent(BaseAgent):
    """
    Researches a lead contact using web search and synthesizes a
    structured briefing with fit score and talking points.
    """

    def __init__(self, user_id: str, agent_id: str, contact_email: str):
        super().__init__(user_id, agent_id)
        self.contact_email = contact_email.lower().strip()

    # ── Public run() ──────────────────────────────────────────────

    def run(self) -> dict:
        # 1. Load the contact record
        contact = self._load_contact()
        if contact is None:
            logger.warning(
                "[LeadResearcher] Contact not found: %s / %s",
                self.user_id, self.contact_email,
            )
            self._log_activity(
                action_type="lead_researched",
                summary=f"Contact not found: {self.contact_email}",
                details={"error": "contact_not_found"},
            )
            return {"error": "contact_not_found"}

        display_name = contact.get("name") or self.contact_email
        company = contact.get("company") or _infer_company_from_email(self.contact_email)
        logger.info(
            "[LeadResearcher] Starting research for %s at %s (user=%s)",
            display_name, company, self.user_id,
        )

        # 2. Research phase — Sonnet tool-use loop
        research_report, tokens_research = self._conduct_research(
            name=display_name,
            email=self.contact_email,
            company=company,
        )

        # 3. Synthesis phase — structured JSON briefing
        briefing, tokens_synthesis = self._synthesize_briefing(
            contact=contact,
            research_report=research_report,
        )

        total_tokens = tokens_research + tokens_synthesis
        fit_score = briefing.get("fit_score", 0)

        # 4. Update the contact record
        self._update_contact(contact, briefing)

        # 5. Log activity
        summary = (
            f"Researched {display_name}"
            + (f" at {company}" if company else "")
            + f" — {'Strong' if fit_score >= 7 else 'Moderate' if fit_score >= 5 else 'Weak'}"
            + f" fit ({fit_score}/10)"
        )
        self._log_activity(
            action_type="lead_researched",
            summary=summary,
            details={
                "contact_email": self.contact_email,
                "fit_score": fit_score,
                "company": company,
                "tokens_used": total_tokens,
            },
        )

        # 6. Save company / person context to agent memory
        self._save_research_memory(briefing, company, display_name)

        # 7. Notify user with the briefing
        self._send_briefing_notification(contact, briefing, summary)

        logger.info("[LeadResearcher] Done. %s", summary)
        return {
            "contact_email": self.contact_email,
            "fit_score": fit_score,
            "summary": summary,
            "briefing": briefing,
            "tokens_used": total_tokens,
        }

    # ── Contact loading ───────────────────────────────────────────

    def _load_contact(self) -> dict | None:
        """Fetch the contact record from hirenova-contacts."""
        return get_item(
            contacts_table,
            user_pk(self.user_id),
            contact_sk(self.contact_email),
        )

    # ── Research phase: Sonnet tool-use loop ──────────────────────

    def _conduct_research(
        self,
        name: str,
        email: str,
        company: str,
    ) -> tuple[str, int]:
        """
        Run a Sonnet tool-use loop to gather raw research.

        Sonnet is free to call search_web and fetch_page up to MAX_TOOL_CALLS
        times. When it stops calling tools, its final text is the research
        report used by the synthesis step.

        Returns:
            (research_report_text, total_tokens_used)
        """
        company_hint = f" at {company}" if company else ""
        user_msg = (
            f"Please research this new lead contact:\n\n"
            f"  Name:    {name}\n"
            f"  Email:   {email}\n"
            f"  Company: {company or 'unknown (infer from email domain)'}\n\n"
            f"Follow the three-pass research process described in your instructions."
        )

        messages = [{"role": "user", "content": user_msg}]
        total_tokens = 0
        tool_calls_made = 0
        MAX_TOOL_CALLS = 4  # cap at 4 searches to control cost/latency

        while tool_calls_made < MAX_TOOL_CALLS:
            result = self._call_llm(
                messages=messages,
                system=_RESEARCH_SYSTEM,
                model="sonnet",
                max_tokens=2048,
                tools=RESEARCH_TOOLS,
            )
            total_tokens += result["input_tokens"] + result["output_tokens"]

            # No tool calls → Sonnet produced its final research report
            if result["stop_reason"] != "tool_use":
                logger.info(
                    "[LeadResearcher] Research loop complete (%d tool calls, %d tokens)",
                    tool_calls_made, total_tokens,
                )
                return result["text"], total_tokens

            # Collect tool calls from raw content blocks
            content_blocks = result["content"]
            tool_use_blocks = [b for b in content_blocks if b.type == "tool_use"]

            if not tool_use_blocks:
                return result["text"], total_tokens

            # Build the assistant turn (mixed text + tool_use blocks)
            assistant_content = []
            for block in content_blocks:
                if block.type == "text":
                    assistant_content.append({"type": "text", "text": block.text})
                elif block.type == "tool_use":
                    assistant_content.append({
                        "type": "tool_use",
                        "id": block.id,
                        "name": block.name,
                        "input": block.input,
                    })
            messages.append({"role": "assistant", "content": assistant_content})

            # Execute each tool and collect results
            tool_results = []
            for block in tool_use_blocks:
                logger.info("[LeadResearcher] Tool call: %s %s",
                            block.name, str(block.input)[:120])
                output = execute_research_tool(block.name, block.input)
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": json.dumps(output, default=str),
                })
                tool_calls_made += 1

            messages.append({"role": "user", "content": tool_results})

        # Safety: exhausted tool call budget — ask for summary with what we have
        messages.append({
            "role": "user",
            "content": (
                "You've used the maximum number of searches. "
                "Please now write your comprehensive research report based on what you found."
            ),
        })
        final = self._call_llm(
            messages=messages,
            system=_RESEARCH_SYSTEM,
            model="sonnet",
            max_tokens=2048,
        )
        total_tokens += final["input_tokens"] + final["output_tokens"]
        return final["text"], total_tokens

    # ── Synthesis phase: structured briefing ─────────────────────

    def _synthesize_briefing(
        self,
        contact: dict,
        research_report: str,
    ) -> tuple[dict, int]:
        """
        Convert the prose research report into a structured JSON briefing.

        Uses a second, tool-free Sonnet call with the system prompt instructing
        it to output JSON. Parses the JSON and falls back gracefully on failure.

        Returns:
            (briefing_dict, tokens_used)
        """
        business_desc = self.user_profile.get("business_description", "a small business")
        ideal_customer = self.user_profile.get("ideal_customer", "small business owners")

        system = _SYNTHESIS_SYSTEM.format(
            ideal_customer=ideal_customer,
            business_description=business_desc,
        )

        user_msg = (
            f"Contact: {contact.get('name', '')} "
            f"<{self.contact_email}> "
            f"at {contact.get('company', 'unknown company')}\n\n"
            f"Research report:\n{research_report}"
        )

        result = self._call_llm(
            messages=[{"role": "user", "content": user_msg}],
            system=system,
            model="sonnet",
            max_tokens=1200,
        )

        briefing = _parse_briefing_json(result["text"])
        tokens = result["input_tokens"] + result["output_tokens"]
        return briefing, tokens

    # ── Contact update ────────────────────────────────────────────

    def _update_contact(self, contact: dict, briefing: dict) -> None:
        """
        Write the research results back onto the contact record.

        Updates: research_summary, company (if we now know it), industry,
        company_size, person_role, fit_score, and updated_at.
        """
        pk = user_pk(self.user_id)
        sk = contact_sk(self.contact_email)
        now = utcnow()

        # Build update expression dynamically — only set fields we have values for
        updates = {
            "research_summary": briefing.get("research_summary", ""),
            "updated_at": now,
        }
        # Enrich company name if the contact record has it blank
        if not contact.get("company") and briefing.get("company_overview"):
            updates["company"] = _extract_company_name(briefing["company_overview"])
        if briefing.get("person_role"):
            updates["role"] = briefing["person_role"]
        if briefing.get("fit_score") is not None:
            updates["fit_score"] = briefing["fit_score"]
        if briefing.get("industry"):
            updates["industry"] = briefing["industry"]

        set_clauses = ", ".join(f"#{k} = :{k}" for k in updates)
        expr_names = {f"#{k}": k for k in updates}
        expr_values = {f":{k}": v for k, v in updates.items()}

        update_item(
            contacts_table,
            pk=pk,
            sk=sk,
            update_expr=f"SET {set_clauses}",
            expr_attr_values=expr_values,
            expr_attr_names=expr_names,
        )
        logger.info(
            "[LeadResearcher] Updated contact %s with briefing (fit=%s)",
            self.contact_email, briefing.get("fit_score"),
        )

    # ── Agent memory ──────────────────────────────────────────────

    def _save_research_memory(
        self,
        briefing: dict,
        company: str,
        person_name: str,
    ) -> None:
        """
        Persist company and person context for future agent use.

        Meeting Prep and Follow-Up agents can read these memories to
        enrich their own prompts without re-researching from scratch.
        """
        if company and briefing.get("company_overview"):
            self._save_memory(
                memory_type="business_context",
                key=company.lower().replace(" ", "_"),
                value=(
                    f"{company}: {briefing.get('company_overview', '')} "
                    f"Size: {briefing.get('company_size', 'unknown')}. "
                    f"Industry: {briefing.get('industry', 'unknown')}."
                ),
                confidence=0.8,
            )

        if person_name and briefing.get("person_role"):
            self._save_memory(
                memory_type="contact_preference",
                key=self.contact_email,
                value=(
                    f"{person_name} is {briefing.get('person_role', 'unknown role')} "
                    f"at {company}. "
                    f"Fit score: {briefing.get('fit_score', '?')}/10. "
                    f"{briefing.get('fit_reasoning', '')}"
                ),
                confidence=0.75,
            )

    # ── Notification ──────────────────────────────────────────────

    def _send_briefing_notification(
        self,
        contact: dict,
        briefing: dict,
        summary: str,
    ) -> None:
        """Email the briefing to the user via SES."""
        display_name = contact.get("name") or self.contact_email
        company = contact.get("company") or ""
        fit_score = briefing.get("fit_score", "?")
        talking_points = briefing.get("talking_points", [])

        # Plain-text version
        tp_lines = "\n".join(f"  • {tp}" for tp in talking_points)
        recent_news = briefing.get("recent_news", [])
        news_lines = "\n".join(f"  • {n}" for n in recent_news)

        body_text = (
            f"Lead Research Brief: {display_name}"
            + (f" at {company}" if company else "")
            + f"\n{'=' * 60}\n\n"
            f"Fit Score: {fit_score}/10\n"
            f"{briefing.get('fit_reasoning', '')}\n\n"
            f"Company\n{'-' * 30}\n"
            f"{briefing.get('company_overview', 'No info found')}\n"
            f"Size: {briefing.get('company_size', 'unknown')}\n"
            f"Industry: {briefing.get('industry', 'unknown')}\n\n"
            f"Person\n{'-' * 30}\n"
            f"Role: {briefing.get('person_role', 'unknown')}\n"
            f"{briefing.get('person_background', '')}\n\n"
            + (f"Recent News\n{'-' * 30}\n{news_lines}\n\n" if recent_news else "")
            + f"Suggested Talking Points\n{'-' * 30}\n{tp_lines}\n\n"
            f"Summary\n{'-' * 30}\n"
            f"{briefing.get('research_summary', '')}\n"
        )

        self._send_notification(
            subject=f"HireNova: Lead brief — {display_name}"
            + (f" at {company}" if company else "")
            + f" ({fit_score}/10 fit)",
            body_text=body_text,
        )


# ──────────────────────────────────────────────────────────────────
# Module-level helpers
# ──────────────────────────────────────────────────────────────────

def _parse_briefing_json(raw_text: str) -> dict:
    """
    Robustly parse Sonnet's structured briefing JSON.

    Strips markdown fences, finds the outermost {...}, and parses.
    Falls back to a minimal dict on any parse error so the agent
    never crashes due to a formatting issue.
    """
    # Strip code fences
    text = re.sub(r"```(?:json)?", "", raw_text).strip()
    text = text.replace("```", "").strip()

    # Find outermost JSON object
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        logger.warning("[LeadResearcher] No JSON object found in briefing response")
        return _empty_briefing()

    try:
        return json.loads(text[start: end + 1])
    except json.JSONDecodeError as exc:
        logger.warning("[LeadResearcher] Briefing JSON parse error: %s", exc)
        return _empty_briefing()


def _empty_briefing() -> dict:
    """Return a safe default when briefing synthesis fails."""
    return {
        "company_overview": "",
        "company_size": "unknown",
        "industry": "unknown",
        "person_role": "unknown",
        "person_background": "",
        "recent_news": [],
        "fit_score": 0,
        "fit_reasoning": "Research synthesis failed — please run again.",
        "talking_points": [],
        "research_summary": "Research incomplete — synthesis error.",
    }


def _infer_company_from_email(email: str) -> str:
    """
    Derive a company hint from the email domain.

    "alice@acmecorp.com" → "acmecorp.com"
    Strips common freemail providers and returns "" for them.
    """
    _FREEMAIL = {
        "gmail.com", "yahoo.com", "hotmail.com", "outlook.com",
        "icloud.com", "me.com", "aol.com", "protonmail.com",
    }
    if "@" not in email:
        return ""
    domain = email.split("@", 1)[1].lower()
    return "" if domain in _FREEMAIL else domain


def _extract_company_name(company_overview: str) -> str:
    """
    Pull the company name from the first words of the overview.
    Simple heuristic: everything before the first comma or period.
    """
    first_sentence = re.split(r"[,.]", company_overview, maxsplit=1)[0].strip()
    # If it's very long it's not just a name, skip
    return first_sentence if len(first_sentence) <= 60 else ""


# ──────────────────────────────────────────────────────────────────
# Lambda entry point
# ──────────────────────────────────────────────────────────────────

def _find_next_unresearched_lead(user_id: str) -> str:
    """
    Find the best lead contact to research next.

    Priority order:
      1. A lead with no research_summary at all (never been researched)
      2. A lead whose research failed (research_summary contains "incomplete" / fit_score=0)
      3. The lead with the most recent last_interaction_at (re-research on new interaction)

    Used when the agent is triggered manually from the dashboard without a specific contact.
    Returns the contact's email address, or "" if no lead contacts exist at all.
    """
    import boto3
    from boto3.dynamodb.conditions import Key, Attr

    ddb = boto3.resource("dynamodb")
    table_name = os.environ.get("CONTACTS_TABLE", f"hirenova-{os.environ.get('STAGE', 'dev')}-contacts")
    table = ddb.Table(table_name)
    pk = user_pk(user_id)

    try:
        # Fetch all lead contacts
        resp = table.query(
            KeyConditionExpression=(
                Key("PK").eq(pk) & Key("SK").begins_with("CONTACT#")
            ),
            FilterExpression=Attr("category").eq("lead"),
            ScanIndexForward=False,
            Limit=100,
        )
        items = resp.get("Items", [])
        if not items:
            return ""

        # Priority 1: never researched
        unresearched = [
            c for c in items
            if not c.get("research_summary")
        ]
        if unresearched:
            unresearched.sort(key=lambda x: x.get("created_at", ""), reverse=True)
            logger.info("[LeadResearcher] Found %d unresearched lead(s)", len(unresearched))
            return unresearched[0].get("email", "")

        # Priority 2: research failed (summary contains "incomplete" or fit_score is 0/missing)
        failed = [
            c for c in items
            if "incomplete" in c.get("research_summary", "").lower()
            or int(c.get("fit_score", 1)) == 0
        ]
        if failed:
            failed.sort(key=lambda x: x.get("last_interaction_at", ""), reverse=True)
            logger.info("[LeadResearcher] Found %d lead(s) with failed research — re-researching", len(failed))
            return failed[0].get("email", "")

        # Priority 3: most recently interacted lead (re-research on new activity)
        items.sort(key=lambda x: x.get("last_interaction_at", x.get("created_at", "")), reverse=True)
        logger.info(
            "[LeadResearcher] All leads already researched — re-researching most recent: %s",
            items[0].get("email", ""),
        )
        return items[0].get("email", "")

    except Exception as exc:
        logger.warning("[LeadResearcher] Could not find lead to research: %s", exc)
        return ""


def handler(event: dict, context) -> dict:
    """
    Invoked by:
      • Inbox Manager (async) when a new lead contact is created
      • API Gateway (sync) via POST /contacts/{id}/research
      • Dashboard "Run Now" button (no contact_email — picks most recent unresearched lead)

    Event payload:
      { "user_id": "...", "agent_id": "lead_researcher",
        "contact_email": "alice@acme.com" }   ← optional when run from dashboard
    """
    user_id = event.get("user_id")
    agent_id = event.get("agent_id", "lead_researcher")
    contact_email = event.get("contact_email", "").strip().lower()

    if not user_id:
        logger.error("[LeadResearcher] Missing user_id in event")
        return {"statusCode": 400, "body": {"error": "user_id required"}}

    # If no contact_email was provided (e.g. triggered manually from dashboard),
    # find the most recently created unresearched lead contact automatically.
    if not contact_email:
        contact_email = _find_next_unresearched_lead(user_id)
        if not contact_email:
            logger.info("[LeadResearcher] No lead contacts found for user=%s", user_id)
            return {
                "statusCode": 200,
                "body": {
                    "message": "No lead contacts found. "
                               "Run Inbox Manager first to discover leads from your inbox.",
                    "processed": 0,
                },
            }
        logger.info(
            "[LeadResearcher] No contact_email in event — auto-selected: %s", contact_email
        )

    logger.info(
        "[LeadResearcher] Starting for user=%s contact=%s",
        user_id, contact_email,
    )

    try:
        agent = LeadResearcherAgent(
            user_id=user_id,
            agent_id=agent_id,
            contact_email=contact_email,
        )
        result = agent.execute()
        return {"statusCode": 200, "body": result}
    except Exception as exc:
        logger.exception(
            "[LeadResearcher] Unhandled error user=%s contact=%s",
            user_id, contact_email,
        )
        return {"statusCode": 500, "body": {"error": str(exc)}}
