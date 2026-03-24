# HireNova.ai — Architecture & Build Blueprint

## Project Identity

**Name:** HireNova.ai
**Tagline:** "Your Digital Team, Always On"
**Pitch:** AI-powered digital employees for small business owners — agents that manage your inbox, research leads, chase follow-ups, prep meetings, and report back to you, 24/7.

**Target User (Phase 1):** Vishal — solo builder and first power user. All architecture supports multi-user from day one, but the product is built, tested, and refined for a single user before opening up.

**Target Market (Phase 2+):** Small business owners, consultants, freelancers, and agencies (1-10 employees) who need operational leverage but can't afford to hire.

---

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Frontend | React (Vite) + TailwindCSS |
| Backend API | AWS API Gateway (REST) |
| Compute | AWS Lambda (Python 3.12) |
| Auth | AWS Cognito (User Pools + Identity Pools) |
| Database | AWS DynamoDB |
| Storage | AWS S3 |
| Scheduling | AWS EventBridge Scheduler |
| Email Integration | Gmail API (OAuth 2.0) |
| Calendar Integration | Google Calendar API (OAuth 2.0) |
| Notifications | AWS SES |
| LLM Provider | Anthropic (Claude Sonnet for generation, Haiku for classification) |
| Billing | Stripe (Checkout + Webhooks) |
| Infrastructure | Serverless (SAM/CloudFormation) |
| Domain/DNS | Route 53 + CloudFront |

---

## Core Principles

1. **Multi-user from day one** — every resource is keyed by `user_id`; no shortcuts
2. **Draft-first autonomy** — agents draft actions for human approval by default; auto-pilot is opt-in per agent
3. **Agent memory** — agents accumulate context about the user's business over time
4. **Visible value** — every agent action is logged and surfaced; users must see their agents working
5. **Serverless-native** — zero cost at zero usage, linear scaling, no servers to manage

---

## DynamoDB Table Design

### Table: `hirenova-users`
Primary user profile and business context.

```
PK: USER#{user_id}
SK: PROFILE

Attributes:
  email: string
  business_name: string
  business_type: string           # e.g., "consulting", "agency", "contractor"
  business_description: string    # 2-3 sentence description (provided during onboarding)
  ideal_customer: string          # who they sell to
  tone_preference: string         # "professional", "friendly", "casual"
  timezone: string
  plan: string                    # "free", "pro", "business"
  stripe_customer_id: string
  stripe_subscription_id: string
  onboarding_completed: boolean
  created_at: string (ISO)
  updated_at: string (ISO)
```

### Table: `hirenova-agents`
Agent configurations per user.

```
PK: USER#{user_id}
SK: AGENT#{agent_id}

Attributes:
  agent_type: string              # "inbox_manager", "lead_researcher", "follow_up", etc.
  display_name: string            # "Inbox Manager", "Lead Scout", etc.
  status: string                  # "active", "paused", "setup_required"
  autonomy_mode: string           # "draft" (default) | "auto"
  schedule: string                # cron expression or "event_driven"
  config: map                     # agent-specific settings (e.g., follow-up intervals)
  last_run_at: string (ISO)
  total_runs: number
  created_at: string (ISO)
```

### Table: `hirenova-activity`
Central activity log — powers the dashboard feed and analytics.

```
PK: USER#{user_id}
SK: ACTIVITY#{timestamp}#{uuid}

Attributes:
  agent_id: string
  agent_type: string
  action_type: string             # "email_classified", "draft_created", "lead_researched",
                                  # "follow_up_identified", "meeting_prepped", "digest_sent"
  summary: string                 # human-readable: "Classified 12 new emails (3 leads, 2 support)"
  details: map                    # structured payload (varies by action type)
  status: string                  # "completed", "pending_approval", "approved", "rejected"
  created_at: string (ISO)

GSI: agent_type-index (PK: agent_type, SK: created_at) — for agent-specific queries
GSI: status-index (PK: USER#{user_id}#STATUS#{status}, SK: created_at) — for pending approvals
```

### Table: `hirenova-drafts`
Pending drafts awaiting user approval.

```
PK: USER#{user_id}
SK: DRAFT#{timestamp}#{uuid}

Attributes:
  agent_id: string
  agent_type: string
  draft_type: string              # "email_reply", "follow_up_email", "meeting_brief"
  subject: string
  recipient: string               # email address
  body: string                    # the drafted content
  context: map                    # original email thread, lead info, etc.
  status: string                  # "pending", "approved", "rejected", "edited"
  approved_at: string (ISO)
  created_at: string (ISO)
```

### Table: `hirenova-contacts`
Agent-built knowledge about contacts and leads.

```
PK: USER#{user_id}
SK: CONTACT#{email_or_id}

Attributes:
  name: string
  email: string
  company: string
  role: string
  source: string                  # "email", "manual", "research"
  category: string                # "lead", "client", "vendor", "personal"
  research_summary: string        # AI-generated brief
  last_interaction_at: string (ISO)
  interaction_count: number
  follow_up_status: string        # "none", "due", "sent", "responded"
  follow_up_due_at: string (ISO)
  notes: list<string>             # agent-appended observations
  created_at: string (ISO)
  updated_at: string (ISO)

GSI: follow_up-index (PK: USER#{user_id}#FOLLOWUP, SK: follow_up_due_at) — for follow-up agent
```

### Table: `hirenova-agent-memory`
Persistent per-user context that agents learn over time.

```
PK: USER#{user_id}
SK: MEMORY#{memory_type}#{key}

Attributes:
  memory_type: string             # "email_pattern", "contact_preference", "business_context",
                                  # "writing_style", "classification_rule"
  key: string                     # specific identifier
  value: string                   # the learned context
  confidence: number              # 0.0 to 1.0
  source_agent: string
  created_at: string (ISO)
  updated_at: string (ISO)

Examples:
  MEMORY#email_pattern#invoice     → "User receives invoices from QuickBooks with subject 'Invoice from...'"
  MEMORY#contact_preference#john   → "John prefers brief emails, responds faster to bullet points"
  MEMORY#writing_style#follow_up   → "User prefers friendly but professional follow-ups, mentions specific details from prior conversation"
```

---

## Agent Architecture

### Base Agent Pattern

Every agent follows this execution pattern:

```
┌─────────────────────────────────────────────┐
│                AGENT RUNNER                   │
│                                               │
│  1. Load user profile + agent config          │
│  2. Load relevant agent memory                │
│  3. Gather inputs (email, calendar, etc.)     │
│  4. Call LLM with context + instructions      │
│  5. Process LLM output                        │
│  6. Create draft OR execute action            │
│  7. Log activity                              │
│  8. Update agent memory (if learned anything) │
│  9. Send notification (if needed)             │
└─────────────────────────────────────────────┘
```

Each agent is a Lambda function that imports a shared `BaseAgent` class:

```python
# agents/base_agent.py
class BaseAgent:
    def __init__(self, user_id, agent_id):
        self.user_id = user_id
        self.agent_id = agent_id
        self.user_profile = self._load_profile()
        self.agent_config = self._load_agent_config()
        self.memories = self._load_memories()

    def _load_profile(self): ...       # DynamoDB get from hirenova-users
    def _load_agent_config(self): ...   # DynamoDB get from hirenova-agents
    def _load_memories(self): ...       # DynamoDB query hirenova-agent-memory
    def _call_llm(self, messages, model="sonnet"): ...  # Anthropic API
    def _log_activity(self, action_type, summary, details): ...
    def _create_draft(self, draft_type, subject, recipient, body, context): ...
    def _save_memory(self, memory_type, key, value, confidence): ...
    def _send_notification(self, subject, body): ...  # SES
    def run(self): raise NotImplementedError
```

### Agent Definitions

#### 1. Inbox Manager (`inbox_manager`)
**Trigger:** EventBridge schedule — every 5 minutes
**Job:** Fetch new emails via Gmail API, classify each one, draft replies for important ones.

```
Inputs:
  - New unread emails from Gmail API
  - User's business context (from profile)
  - Classification rules (from agent memory)

LLM Calls:
  - Haiku: Classify each email → lead | support | invoice | newsletter | personal | spam
  - Sonnet: Draft reply for leads and support emails

Outputs:
  - Activity log: "Processed 8 new emails: 2 leads, 1 support, 3 newsletters, 2 spam"
  - Drafts: reply drafts for leads and support emails → hirenova-drafts
  - Contacts: new/updated contacts → hirenova-contacts
  - Memory: learned classification patterns

Config Options:
  - categories_to_draft: ["lead", "support"]  # which categories get auto-drafted replies
  - ignore_categories: ["newsletter", "spam"]
  - check_interval_minutes: 5
```

#### 2. Lead Researcher (`lead_researcher`)
**Trigger:** Event-driven (new lead contact created) + on-demand from dashboard
**Job:** Research a person/company and produce a briefing.

```
Inputs:
  - Contact name, email, company (from hirenova-contacts)
  - User's ideal customer profile (from profile)

LLM Calls:
  - Sonnet: Synthesize web research into a briefing
    - Company overview, size, industry
    - Person's role and background
    - Recent news or activity
    - Fit score (how well they match ideal customer)
    - Suggested talking points

Outputs:
  - Activity log: "Researched Acme Corp — Strong fit (8/10), 50-person SaaS company"
  - Updated contact record with research_summary
  - Notification: briefing sent via SES

Tools Used:
  - Web search (via Anthropic tool use or dedicated search API)
```

#### 3. Follow-Up Agent (`follow_up`)
**Trigger:** EventBridge schedule — twice daily (9 AM and 2 PM user's timezone)
**Job:** Identify conversations that went cold and draft follow-ups.

```
Inputs:
  - Contacts with follow_up_status = "due" (from hirenova-contacts)
  - Original email thread (from Gmail API)
  - User's writing style preferences (from agent memory)

LLM Calls:
  - Sonnet: Draft personalized follow-up referencing the original conversation

Outputs:
  - Drafts: follow-up emails → hirenova-drafts
  - Activity log: "Found 3 conversations needing follow-up"
  - Notification: "3 follow-ups ready for your review"

Config Options:
  - first_follow_up_days: 3
  - second_follow_up_days: 7
  - max_follow_ups: 3
  - tone: "friendly" | "professional" | "urgent"
```

#### 4. Meeting Prep Agent (`meeting_prep`)
**Trigger:** EventBridge schedule — runs 1 hour before each calendar event
**Job:** Research attendees and compile a pre-meeting brief.

```
Inputs:
  - Upcoming calendar event (from Google Calendar API)
  - Attendee emails → look up in hirenova-contacts
  - Past email threads with attendees (from Gmail API)
  - Previous meeting notes (from agent memory)

LLM Calls:
  - Sonnet: Generate meeting brief
    - Who you're meeting (pulled from contacts + research)
    - What you last discussed (from email threads)
    - Suggested talking points
    - Any open action items

Outputs:
  - Activity log: "Prepared brief for '2:00 PM — Call with Acme Corp'"
  - Brief stored as draft (type: "meeting_brief")
  - Notification: email with brief sent 1 hour before meeting
```

#### 5. Weekly Digest Agent (`weekly_digest`)
**Trigger:** EventBridge schedule — Monday 7:00 AM user's timezone
**Job:** Compile a weekly summary of all agent activity.

```
Inputs:
  - All activity logs from past 7 days
  - Pending drafts
  - Contact stats (new leads, follow-ups due)
  - Upcoming calendar events for the week

LLM Calls:
  - Sonnet: Generate a narrative weekly summary

Outputs:
  - Email via SES with:
    - Emails handled this week
    - Leads discovered
    - Follow-ups sent/pending
    - Meetings prepped
    - Hours saved estimate
    - This week's calendar overview
  - Activity log: "Weekly digest sent"
```

#### 6. Invoice Watcher (`invoice_watcher`)
**Trigger:** Event-driven (piggybacks on Inbox Manager classification)
**Job:** Track invoices received and payment follow-ups.

```
Inputs:
  - Emails classified as "invoice" by Inbox Manager
  - Existing invoice records

LLM Calls:
  - Haiku: Extract invoice details (amount, due date, vendor)
  - Sonnet: Draft payment reminder if overdue

Outputs:
  - Invoice tracking records (stored in contacts table or dedicated table)
  - Draft payment reminders
  - Activity log: "Tracked invoice from Acme — $2,500 due March 15"
```

---

## API Routes

### Auth
```
POST   /auth/signup              # Cognito sign-up
POST   /auth/login               # Cognito sign-in → JWT
POST   /auth/refresh             # Token refresh
POST   /auth/google/connect      # OAuth 2.0 flow for Gmail + Calendar
```

### Onboarding
```
POST   /onboarding/profile       # Save business context (5-question wizard)
POST   /onboarding/activate      # Activate default agents after onboarding
```

### Dashboard
```
GET    /dashboard/summary        # Agent status cards, pending drafts count, stats
GET    /activity?limit=50        # Activity feed (paginated)
GET    /activity/stats           # Hours saved, emails handled, leads found (for value tracker)
```

### Agents
```
GET    /agents                   # List user's agents with status
PUT    /agents/{agent_id}        # Update agent config (pause, change settings, toggle autonomy)
POST   /agents/{agent_id}/run    # Manually trigger an agent run
```

### Drafts
```
GET    /drafts?status=pending    # List pending drafts
GET    /drafts/{draft_id}        # Get draft details
POST   /drafts/{draft_id}/approve   # Approve and send
POST   /drafts/{draft_id}/edit      # Edit then approve
POST   /drafts/{draft_id}/reject    # Reject draft
```

### Contacts
```
GET    /contacts                 # List contacts (paginated, filterable)
GET    /contacts/{contact_id}    # Contact detail with research + history
POST   /contacts/{contact_id}/research  # Trigger lead research on-demand
```

### Billing
```
POST   /billing/checkout         # Create Stripe checkout session
POST   /billing/webhook          # Stripe webhook handler
GET    /billing/status           # Current plan, usage, next billing date
```

---

## Frontend Structure

```
src/
├── App.jsx                      # Router + auth wrapper
├── pages/
│   ├── Login.jsx                # Cognito-hosted UI or custom
│   ├── Onboarding.jsx           # 5-step wizard
│   ├── Dashboard.jsx            # Main dashboard (home)
│   ├── AgentDetail.jsx          # Individual agent config + history
│   ├── Drafts.jsx               # Approval queue
│   ├── Contacts.jsx             # Contact list + detail
│   ├── Settings.jsx             # Profile, billing, integrations
│   └── Landing.jsx              # Marketing landing page (pre-login)
├── components/
│   ├── AgentCard.jsx            # Status card per agent
│   ├── ActivityFeed.jsx         # Real-time activity stream
│   ├── DraftCard.jsx            # Draft preview with approve/edit/reject
│   ├── ValueTracker.jsx         # "Hours saved" / "Emails handled" counters
│   ├── ContactCard.jsx          # Contact summary
│   ├── MeetingBrief.jsx         # Meeting prep display
│   └── WeeklyDigest.jsx         # In-app version of the digest
├── hooks/
│   ├── useAuth.js               # Cognito auth state
│   ├── useAgents.js             # Agent data + controls
│   ├── useActivity.js           # Activity feed polling
│   └── useDrafts.js             # Draft queue management
├── services/
│   ├── api.js                   # Axios instance with JWT interceptor
│   ├── auth.js                  # Cognito integration
│   └── stripe.js                # Billing helpers
└── utils/
    ├── constants.js
    └── formatters.js            # Time ago, currency, etc.
```

### Key UI Screens

**Dashboard (Home)**
```
┌─────────────────────────────────────────────┐
│  HireNova.ai              [Settings] [User] │
├─────────────────────────────────────────────┤
│                                             │
│  ┌─────────┐ ┌─────────┐ ┌─────────┐       │
│  │ 47 hrs  │ │ 234     │ │ 12      │       │
│  │ saved   │ │ emails  │ │ leads   │       │
│  │ (month) │ │ handled │ │ found   │       │
│  └─────────┘ └─────────┘ └─────────┘       │
│                                             │
│  YOUR AGENTS                                │
│  ┌──────────────────────────────────────┐   │
│  │ 📧 Inbox Manager     ● Active       │   │
│  │    Last run: 3 min ago | 234 runs    │   │
│  ├──────────────────────────────────────┤   │
│  │ 🔍 Lead Scout         ● Active      │   │
│  │    Last run: 1 hr ago  | 48 runs     │   │
│  ├──────────────────────────────────────┤   │
│  │ 🔄 Follow-Up Agent    ● Active      │   │
│  │    Last run: 2 hrs ago | 67 runs     │   │
│  └──────────────────────────────────────┘   │
│                                             │
│  PENDING APPROVALS (3)                      │
│  ┌──────────────────────────────────────┐   │
│  │ Reply to John@acme.com              │   │
│  │ "Thanks for reaching out about..."   │   │
│  │ [Approve] [Edit] [Reject]            │   │
│  └──────────────────────────────────────┘   │
│                                             │
│  RECENT ACTIVITY                            │
│  • 3 min ago — Inbox Manager classified     │
│    8 emails (2 leads, 1 support)            │
│  • 1 hr ago — Lead Scout researched         │
│    "Acme Corp" — Strong fit (8/10)          │
│  • 2 hrs ago — Follow-Up Agent found        │
│    3 conversations needing follow-up        │
│                                             │
└─────────────────────────────────────────────┘
```

---

## Scheduling (EventBridge)

| Agent | Schedule | Notes |
|-------|----------|-------|
| Inbox Manager | Every 5 min | `rate(5 minutes)` |
| Follow-Up Agent | Twice daily | `cron(0 9,14 * * ? *)` adjusted to user TZ |
| Meeting Prep | Dynamic | Triggered 1 hour before each calendar event |
| Weekly Digest | Weekly | `cron(0 7 ? * MON *)` adjusted to user TZ |
| Invoice Watcher | Event-driven | Triggered by Inbox Manager when invoice detected |
| Lead Researcher | Event-driven | Triggered when new lead contact created |

Each scheduled event passes `{ "user_id": "...", "agent_id": "..." }` as input to the Lambda.

---

## Notification Strategy

| Event | Channel | Priority |
|-------|---------|----------|
| Draft ready for approval | SES email + dashboard badge | High |
| Meeting brief ready | SES email (1 hour before) | High |
| Weekly digest | SES email | Medium |
| Follow-ups identified | SES email summary | Medium |
| New lead discovered | Dashboard only | Low |
| Agent error/failure | SES email to admin | High |

Future: Add Slack and SMS as notification channels.

---

## Billing Tiers

| | Free | Pro ($29/mo) | Business ($79/mo) |
|---|------|-------------|-------------------|
| Agents | 2 | 5 | Unlimited |
| Runs/month | 100 | 2,000 | Unlimited |
| Email processing | 50/day | 500/day | Unlimited |
| Agent memory | 30 days | 1 year | Unlimited |
| Lead research/month | 10 | 100 | Unlimited |
| Meeting prep | ❌ | ✅ | ✅ |
| Weekly digest | ❌ | ✅ | ✅ |
| Invoice watcher | ❌ | ❌ | ✅ |
| Autonomy mode | ❌ | ✅ | ✅ |
| Priority execution | ❌ | ❌ | ✅ |

---

## Onboarding Flow (5 Questions)

```
Step 1: "What's your business name?"
        → free text

Step 2: "What does your business do?"
        → free text (2-3 sentences)

Step 3: "Who are your ideal customers?"
        → free text

Step 4: "How would you describe your communication style?"
        → select: Professional | Friendly | Casual

Step 5: "Connect your email"
        → Gmail OAuth flow
        → (Optional) Connect Google Calendar
```

After completion:
1. Save profile to `hirenova-users`
2. Create default agents (Inbox Manager, Lead Researcher, Follow-Up Agent)
3. Inbox Manager does initial scan of last 50 emails
4. Dashboard shows first results within 60 seconds

---

## Build Phases

### Phase 1: Foundation + Core Agents (Weeks 1-4)
- [ ] Set up project repo with SAM/CDK template
- [ ] DynamoDB tables (all 6)
- [ ] BaseAgent class with LLM integration
- [ ] Gmail OAuth integration
- [ ] Inbox Manager agent
- [ ] Lead Researcher agent
- [ ] Follow-Up Agent
- [ ] Activity logging
- [ ] Draft creation + approval API
- [ ] React dashboard with agent cards, activity feed, draft approval
- [ ] Onboarding wizard
- [ ] EventBridge schedules for Inbox Manager and Follow-Up Agent
- [ ] SES notification setup

### Phase 2: Intelligence + Polish (Weeks 5-8)
- [ ] Google Calendar integration
- [ ] Meeting Prep agent
- [ ] Weekly Digest agent
- [ ] Invoice Watcher agent
- [ ] Agent memory system (learn patterns over time)
- [ ] Value tracker (hours saved calculations)
- [ ] Contact management UI
- [ ] Dashboard polish and responsive design
- [ ] Landing page (marketing)

### Phase 3: Monetization + Launch (Weeks 9-12)
- [ ] Stripe integration (checkout, webhooks, plan management)
- [ ] Usage tracking and tier enforcement
- [ ] Settings page (profile, billing, integrations)
- [ ] CloudFront + custom domain (hirenovai.ai)
- [ ] Product Hunt launch prep
- [ ] LinkedIn content strategy
- [ ] r/smallbusiness, r/entrepreneur, r/SaaS posts

### Phase 4: Growth (Ongoing)
- [ ] Slack notification channel
- [ ] Agent performance analytics
- [ ] Template gallery for quick agent setup
- [ ] Referral system
- [ ] Competitor Watcher agent (premium)
- [ ] Content Drafter agent (premium)
- [ ] Social Listener agent (premium)

---

## Cost Estimate (Single User — Phase 1)

| Service | Estimated Monthly Cost |
|---------|----------------------|
| Lambda | Free tier (400K GB-sec) |
| API Gateway | Free tier (1M calls) |
| DynamoDB | Free tier (25 RCU/WCU) |
| S3 | < $0.10 |
| Cognito | Free (< 50K MAU) |
| EventBridge | Free (< 14M invocations) |
| SES | < $0.10 |
| CloudWatch | ~$1-2 (minimal logging) |
| Anthropic API | ~$5-10 (personal usage) |
| **Total** | **~$7-13/month** |

---

## File Structure (Backend)

```
hirenova/
├── template.yaml                # SAM template (all AWS resources)
├── CLAUDE.md                    # → symlink or copy of this file
├── layers/
│   └── shared/                  # Lambda layer with shared code
│       ├── base_agent.py
│       ├── llm_client.py        # Anthropic API wrapper
│       ├── db.py                # DynamoDB helpers
│       ├── gmail_client.py      # Gmail API wrapper
│       ├── calendar_client.py   # Google Calendar wrapper
│       ├── notifications.py     # SES wrapper
│       └── utils.py
├── agents/
│   ├── inbox_manager/
│   │   └── handler.py
│   ├── lead_researcher/
│   │   └── handler.py
│   ├── follow_up/
│   │   └── handler.py
│   ├── meeting_prep/
│   │   └── handler.py
│   ├── weekly_digest/
│   │   └── handler.py
│   └── invoice_watcher/
│       └── handler.py
├── api/
│   ├── auth/
│   │   └── handler.py
│   ├── dashboard/
│   │   └── handler.py
│   ├── agents/
│   │   └── handler.py
│   ├── drafts/
│   │   └── handler.py
│   ├── contacts/
│   │   └── handler.py
│   ├── billing/
│   │   └── handler.py
│   └── onboarding/
│       └── handler.py
└── frontend/
    └── (React app — see Frontend Structure above)
```

---

## Key Technical Decisions

1. **Single-table vs multi-table DynamoDB:** Using multiple tables for clarity since we have distinct access patterns. Can consolidate later if needed.

2. **Haiku for classification, Sonnet for generation:** Inbox Manager email classification uses Haiku (~$0.001/call). Drafting, research synthesis, and meeting briefs use Sonnet (~$0.01/call). This keeps LLM costs ~60% lower than Sonnet-only.

3. **Gmail polling vs push:** Starting with polling (every 5 min via EventBridge) for simplicity. Can migrate to Gmail push notifications (pub/sub webhook) later for near-real-time processing.

4. **Draft approval as default:** All outbound actions go through the drafts table first. Users approve in dashboard or via email link. This builds trust and prevents bad AI outputs from reaching clients.

5. **Agent memory as append-only log:** Memories are cheap to write, expensive to curate. Start by appending everything, then use a periodic "memory consolidation" agent to prune and strengthen high-confidence memories.

6. **SAM over CDK:** SAM is simpler for this size project, well-documented, and Vishal has existing Lambda experience. Can migrate to CDK if infrastructure complexity grows.
