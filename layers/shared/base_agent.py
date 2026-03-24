"""
BaseAgent — shared foundation for all HireNova agents.

Every agent (InboxManager, LeadResearcher, FollowUpAgent, etc.) inherits
from this class and gets the full execution scaffold for free:

    Execution pattern (from CLAUDE.md):
    1.  Load user profile + agent config
    2.  Load relevant agent memory
    3.  Gather inputs  ← agent-specific, done in run()
    4.  Call LLM       ← via _call_llm()
    5.  Process output ← agent-specific, done in run()
    6.  Create draft OR execute action
    7.  Log activity
    8.  Update agent memory
    9.  Send notification

Concrete agents only need to implement run().  Everything else is provided.

Usage example (inside an agent Lambda handler):

    from base_agent import BaseAgent

    class InboxManagerAgent(BaseAgent):
        def run(self):
            emails = self._fetch_new_emails()
            result = self._call_llm(
                messages=[{"role": "user", "content": f"Classify: {emails}"}],
                system="You are an email classifier.",
                model="haiku",
                max_tokens=512,
            )
            self._log_activity(
                action_type="email_classified",
                summary="Classified 8 new emails (2 leads, 1 support)",
                details={"classified": result["text"]},
            )
"""
import logging
import uuid
from abc import ABC, abstractmethod
from typing import Any, Optional

from db import (
    get_item, put_item, update_item, query_pk, count_pk,
    users_table, agents_table, activity_table,
    drafts_table, agent_memory_table,
)
from llm_client import LLMClient
from notifications import NotificationClient, send_admin_alert
from utils import (
    utcnow, utcnow_dt,
    user_pk, profile_sk, agent_sk,
    activity_sk, draft_sk, memory_sk,
    user_status_gsi_pk,
)

logger = logging.getLogger(__name__)

# ── Billing tier enforcement ──────────────────────────────────────────────────
# Mirrors the tier definitions in CLAUDE.md and api/billing/handler.py.
# Agents check these limits in execute() before running.

# Monthly run caps per plan (None = unlimited)
_MONTHLY_RUN_LIMITS: dict[str, int | None] = {
    "free":     10000,
    "pro":      2000,
    "business": None,
}

# Which plan tier is required to run a given agent_id
# free=0, pro=1, business=2
_AGENT_PLAN_REQUIREMENTS: dict[str, str] = {
    "inbox_manager":   "free",
    "lead_researcher": "free",
    "follow_up":       "free",
    "meeting_prep":    "free",
    "weekly_digest":   "free",
    "invoice_watcher": "free",
}

_PLAN_RANK: dict[str, int] = {"free": 0, "pro": 1, "business": 2}

# Plans that allow agents to run in autonomy ("auto") mode
_AUTONOMY_PLANS: frozenset[str] = frozenset({"pro", "business"})


class PlanLimitError(Exception):
    """Raised when the user's current plan blocks this agent from running."""

class BaseAgent(ABC):
    """
    Abstract base class for all HireNova agents.

    Subclasses must implement run() and may override any hook.
    """

    # ──────────────────────────────────────────
    # Construction & data loading
    # ──────────────────────────────────────────

    def __init__(self, user_id: str, agent_id: str):
        """
        Load everything an agent needs before run() is called.

        Args:
            user_id:  Cognito sub (UUID) identifying the HireNova user.
            agent_id: The agent's own identifier (e.g. "inbox_manager").
        """
        self.user_id = user_id
        self.agent_id = agent_id

        # Load persistent state from DynamoDB
        self.user_profile: dict = self._load_profile()
        self.agent_config: dict = self._load_agent_config()
        self.memories: list[dict] = self._load_memories()

        # Lazy LLM client — created on first _call_llm() call
        self._llm: Optional[LLMClient] = None

        # Notification client — initialised once we have the user email
        self._notifier: Optional[NotificationClient] = None

    def _load_profile(self) -> dict:
        """
        Fetch the user's profile from hirenova-users.

        Keys: PK=USER#{user_id}, SK=PROFILE
        Returns {} if the profile doesn't exist yet (e.g. onboarding in progress).
        """
        item = get_item(users_table, user_pk(self.user_id), profile_sk())
        if not item:
            logger.warning("[BaseAgent] No profile found for user_id=%s", self.user_id)
            return {}
        return item

    def _load_agent_config(self) -> dict:
        """
        Fetch this agent's configuration from hirenova-agents.

        Keys: PK=USER#{user_id}, SK=AGENT#{agent_id}
        Returns {} if the agent record doesn't exist.
        """
        item = get_item(
            agents_table,
            user_pk(self.user_id),
            agent_sk(self.agent_id),
        )
        if not item:
            logger.warning("[BaseAgent] No config for agent_id=%s user_id=%s",
                           self.agent_id, self.user_id)
            return {}
        return item

    def _load_memories(self) -> list[dict]:
        """
        Load all agent memory records for this user from hirenova-agent-memory.

        Returns a list of memory items sorted newest-first.
        Memory SK format: MEMORY#{memory_type}#{key}
        """
        items = query_pk(
            agent_memory_table,
            pk=user_pk(self.user_id),
            sk_prefix="MEMORY#",
            limit=100,
            newest_first=False,  # stable order for prompt injection
        )
        return items

    def _get_memory_dict(self) -> dict[str, str]:
        """
        Return memories as a flat {key: value} dict for easy prompt injection.

        The key is the last segment of the SK (e.g. "invoice" from
        MEMORY#email_pattern#invoice).
        """
        result = {}
        for m in self.memories:
            sk = m.get("SK", "")
            parts = sk.split("#", 2)  # MEMORY # type # key
            if len(parts) == 3:
                result[parts[2]] = m.get("value", "")
        return result

    # ──────────────────────────────────────────
    # LLM interaction
    # ──────────────────────────────────────────

    def _get_llm(self) -> LLMClient:
        """Lazily initialise the LLM client (avoids Secrets Manager call
        on construction if the agent short-circuits before needing LLM)."""
        if self._llm is None:
            self._llm = LLMClient.from_secrets()
        return self._llm

    def _call_llm(
        self,
        messages: list[dict],
        system: str = "",
        model: str = "sonnet",
        max_tokens: int = 1024,
        tools: Optional[list[dict]] = None,
        temperature: Optional[float] = None,
    ) -> dict:
        """
        Call Claude via the LLM client.

        Args:
            messages:    Conversation messages in Anthropic format.
            system:      System prompt string.
            model:       "haiku" (fast/cheap) or "sonnet" (capable/thorough).
                         Use Haiku for classification and extraction.
                         Use Sonnet for drafting, research, and summaries.
            max_tokens:  Max response tokens.
            tools:       Tool definitions for tool-use agentic flows.
            temperature: Optional temperature override.

        Returns:
            {
                "text":          str   — assistant response text
                "stop_reason":   str
                "input_tokens":  int
                "output_tokens": int
                "content":       list  — raw content blocks
            }
        """
        return self._get_llm().complete(
            messages=messages,
            system=system,
            model=model,
            max_tokens=max_tokens,
            tools=tools,
            temperature=temperature,
        )

    # ──────────────────────────────────────────
    # Activity logging
    # ──────────────────────────────────────────

    def _log_activity(
        self,
        action_type: str,
        summary: str,
        details: Optional[dict] = None,
        status: str = "completed",
    ) -> str:
        """
        Write an activity record to hirenova-activity.

        Args:
            action_type: e.g. "email_classified", "draft_created",
                         "lead_researched", "follow_up_identified",
                         "meeting_prepped", "digest_sent"
            summary:     Human-readable one-liner shown in the dashboard feed.
                         e.g. "Classified 12 new emails (3 leads, 2 support)"
            details:     Structured payload — varies by action type.
            status:      "completed" | "pending_approval" | "approved" | "rejected"

        Returns:
            The SK of the created activity record.
        """
        sk = activity_sk()
        now = utcnow()

        item = {
            "PK": user_pk(self.user_id),
            "SK": sk,
            "agent_id": self.agent_id,
            "agent_type": self.agent_config.get("agent_type", self.agent_id),
            "action_type": action_type,
            "summary": summary,
            "details": details or {},
            "status": status,
            # GSI attributes
            "user_status": user_status_gsi_pk(self.user_id, status),
            "created_at": now,
        }

        put_item(activity_table, item)
        logger.info("[Activity] %s | %s | %s", self.user_id, action_type, summary)
        return sk

    # ──────────────────────────────────────────
    # Draft creation
    # ──────────────────────────────────────────

    def _create_draft(
        self,
        draft_type: str,
        subject: str,
        recipient: str,
        body: str,
        context: Optional[dict] = None,
    ) -> str:
        """
        Create a draft record in hirenova-drafts pending user approval.

        Args:
            draft_type:  "email_reply" | "follow_up_email" | "meeting_brief"
            subject:     Email subject line.
            recipient:   Recipient email address.
            body:        The drafted content (plain text or HTML).
            context:     Optional structured context (original thread, lead info…).

        Returns:
            The SK of the created draft record (use to link activity → draft).
        """
        sk = draft_sk()
        draft_id = f"drft_{uuid.uuid4().hex[:12]}"
        now = utcnow()

        item = {
            "PK": user_pk(self.user_id),
            "SK": sk,
            "draft_id": draft_id,
            "agent_id": self.agent_id,
            "agent_type": self.agent_config.get("agent_type", self.agent_id),
            "draft_type": draft_type,
            "subject": subject,
            "recipient": recipient,
            "body": body,
            "context": context or {},
            "status": "pending",
            "created_at": now,
        }

        put_item(drafts_table, item)
        logger.info("[Draft] Created %s draft for %s (SK=%s)",
                    draft_type, recipient, sk)
        return sk

    # ──────────────────────────────────────────
    # Agent memory
    # ──────────────────────────────────────────

    def _save_memory(
        self,
        memory_type: str,
        key: str,
        value: str,
        confidence: float = 0.5,
    ) -> None:
        """
        Upsert an agent memory record in hirenova-agent-memory.

        Memories are append-first: always write, let a future consolidation
        agent prune low-confidence or contradictory entries.

        Args:
            memory_type: "email_pattern" | "contact_preference" |
                         "business_context" | "writing_style" |
                         "classification_rule"
            key:         Specific identifier (e.g. "invoice", "john@acme.com").
            value:       The learned context string.
            confidence:  0.0 (guess) to 1.0 (confirmed by user).
        """
        sk = memory_sk(memory_type, key)
        now = utcnow()

        # Check if this memory already exists — update if so, insert if not.
        existing = get_item(agent_memory_table, user_pk(self.user_id), sk)
        if existing:
            update_item(
                agent_memory_table,
                pk=user_pk(self.user_id),
                sk=sk,
                update_expr=(
                    "SET #val = :v, confidence = :c, "
                    "updated_at = :u, source_agent = :s"
                ),
                expr_attr_values={
                    ":v": value,
                    ":c": confidence,
                    ":u": now,
                    ":s": self.agent_id,
                },
                expr_attr_names={"#val": "value"},
            )
        else:
            put_item(agent_memory_table, {
                "PK": user_pk(self.user_id),
                "SK": sk,
                "memory_type": memory_type,
                "key": key,
                "value": value,
                "confidence": confidence,
                "source_agent": self.agent_id,
                "created_at": now,
                "updated_at": now,
            })

        # Refresh in-memory cache so this run can use the new value
        self.memories = self._load_memories()
        logger.info("[Memory] Saved %s#%s (confidence=%.2f)", memory_type, key, confidence)

    # ──────────────────────────────────────────
    # Notifications
    # ──────────────────────────────────────────

    def _get_notifier(self) -> Optional[NotificationClient]:
        """
        Lazily build the NotificationClient using the user's email from their profile.
        Returns None if the user email is not available (skips silently).
        """
        if self._notifier is None:
            email = self.user_profile.get("email")
            if not email:
                logger.warning("[BaseAgent] Cannot notify — no email in user profile")
                return None
            self._notifier = NotificationClient(to_email=email)
        return self._notifier

    def _send_notification(
        self,
        subject: str,
        body_text: str,
        body_html: Optional[str] = None,
    ) -> bool:
        """
        Send an email notification to the user via SES.

        Notification failures are logged but never propagate — a failed
        email must not kill an otherwise successful agent run.

        Args:
            subject:    Email subject line.
            body_text:  Plain-text body.
            body_html:  Optional HTML body.

        Returns:
            True if sent successfully, False otherwise.
        """
        notifier = self._get_notifier()
        if notifier is None:
            return False

        return notifier.send(
            subject=subject,
            body_text=body_text,
            body_html=body_html,
        )

    # ──────────────────────────────────────────
    # Agent config helpers
    # ──────────────────────────────────────────

    def _config(self, key: str, default: Any = None) -> Any:
        """
        Read a value from this agent's config map (from hirenova-agents).

        Looks first in agent_config["config"] (the nested map), then
        at the top-level agent_config dict.

        Example:
            days = self._config("first_follow_up_days", default=3)
        """
        nested = self.agent_config.get("config", {})
        if key in nested:
            return nested[key]
        return self.agent_config.get(key, default)

    def _autonomy_mode(self) -> str:
        """Return "draft" (default) or "auto" based on agent config."""
        return self.agent_config.get("autonomy_mode", "draft")

    def _is_auto(self) -> bool:
        """True if the agent is configured to execute actions without approval."""
        return self._autonomy_mode() == "auto"

    # ──────────────────────────────────────────
    # Plan / billing enforcement
    # ──────────────────────────────────────────

    def _check_plan_limits(self) -> None:
        """
        Enforce billing tier restrictions before the agent runs.

        Checks (in order):
          1. Feature gate — is this agent_id available on the user's plan?
          2. Autonomy mode gate — silently downgrade to draft if plan forbids auto.
          3. Monthly run cap — has the user exhausted their monthly quota?

        Raises:
            PlanLimitError: if the agent is not allowed to run.
        """
        plan = self.user_profile.get("plan", "free")
        plan_rank = _PLAN_RANK.get(plan, 0)

        # 1. Feature gate: check if this agent requires a higher plan
        required_plan = _AGENT_PLAN_REQUIREMENTS.get(self.agent_id, "free")
        required_rank = _PLAN_RANK.get(required_plan, 0)
        if plan_rank < required_rank:
            raise PlanLimitError(
                f"Agent '{self.agent_id}' requires the {required_plan} plan "
                f"(current plan: {plan}). Upgrade at hirenovai.ai/settings."
            )

        # 2. Autonomy mode gate: silently downgrade rather than blocking the run
        if self._is_auto() and plan not in _AUTONOMY_PLANS:
            logger.warning(
                "[BaseAgent] Autonomy mode requires pro/business plan "
                "(current: %s) — falling back to draft mode for agent %s",
                plan, self.agent_id,
            )
            self.agent_config["autonomy_mode"] = "draft"

        # 3. Monthly run cap
        max_runs = _MONTHLY_RUN_LIMITS.get(plan, 0)
        if max_runs is not None:
            now = utcnow_dt()
            month_prefix = f"ACTIVITY#{now.strftime('%Y-%m')}"
            monthly_runs = count_pk(
                activity_table,
                pk=user_pk(self.user_id),
                sk_prefix=month_prefix,
            )
            if monthly_runs >= max_runs:
                raise PlanLimitError(
                    f"Monthly run limit reached ({monthly_runs}/{max_runs}) "
                    f"on the {plan} plan. Upgrade at hirenovai.ai/settings."
                )

    # ──────────────────────────────────────────
    # Agent lifecycle
    # ──────────────────────────────────────────

    def _before_run(self) -> None:
        """Hook called before run(). Override for pre-run setup."""

    def _after_run(self, result: Any) -> None:
        """Hook called after run() completes. Override for post-run cleanup."""

    def execute(self) -> Any:
        """
        Public entry point called by Lambda handlers.

        Wraps run() with:
        - Plan limit enforcement (PlanLimitError → blocked result, no exception)
        - before/after lifecycle hooks
        - last_run_at and total_runs update on the agent record
        - error notification to admin on unhandled exception
        """
        self._before_run()
        try:
            self._check_plan_limits()
            result = self.run()
        except PlanLimitError as exc:
            logger.warning("[BaseAgent] Plan limit blocked agent %s: %s", self.agent_id, exc)
            return {"status": "blocked", "reason": str(exc)}
        except Exception as exc:
            logger.exception("[BaseAgent] Unhandled exception in agent %s", self.agent_id)
            send_admin_alert(
                subject=f"Agent error: {self.agent_id}",
                body=(
                    f"Agent {self.agent_id} failed for user {self.user_id}.\n\n"
                    f"Error: {exc}"
                ),
            )
            raise

        # Update last_run_at and total_runs on the agent record
        try:
            update_item(
                agents_table,
                pk=user_pk(self.user_id),
                sk=agent_sk(self.agent_id),
                update_expr=(
                    "SET last_run_at = :ts, "
                    "total_runs = if_not_exists(total_runs, :zero) + :one"
                ),
                expr_attr_values={
                    ":ts": utcnow(),
                    ":zero": 0,
                    ":one": 1,
                },
            )
        except Exception:
            logger.warning("[BaseAgent] Could not update run stats for %s", self.agent_id)

        self._after_run(result)
        return result

    @abstractmethod
    def run(self) -> Any:
        """
        Agent-specific execution logic.

        Implement this in each concrete agent:
          1. Gather inputs (Gmail, Calendar, DynamoDB, etc.)
          2. Call _call_llm() one or more times
          3. Call _create_draft() and/or _log_activity()
          4. Optionally call _save_memory() and _send_notification()
          5. Return a dict summarising what was done
        """
        raise NotImplementedError
