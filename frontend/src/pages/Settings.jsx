import { useState, useEffect, useCallback } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { startCheckout, fetchBillingStatus } from '../services/stripe'
import api from '../services/api'

// ── Constants ────────────────────────────────────────────────────────────────

const PLAN_LABELS = { free: 'Free', pro: 'Pro', business: 'Business' }

const TONE_OPTIONS = [
  { value: 'professional', label: 'Professional', desc: 'Formal and polished' },
  { value: 'friendly',     label: 'Friendly',     desc: 'Warm and approachable' },
  { value: 'casual',       label: 'Casual',       desc: 'Relaxed and direct' },
]

const TIER_CARDS = [
  {
    tier: 'free',
    label: 'Free',
    price: 0,
    features: ['2 agents', '100 runs/month', '50 emails/day', '10 lead researches/month'],
  },
  {
    tier: 'pro',
    label: 'Pro',
    price: 29,
    features: [
      '5 agents', '2,000 runs/month', '500 emails/day',
      '100 lead researches/month', 'Meeting Prep', 'Weekly Digest', 'Autonomy mode',
    ],
  },
  {
    tier: 'business',
    label: 'Business',
    price: 79,
    features: [
      'Unlimited agents & runs', 'Unlimited email processing',
      'Invoice Watcher', 'Priority execution', 'All Pro features',
    ],
  },
]

// ── Shared primitives ─────────────────────────────────────────────────────────

function SectionHeader({ title }) {
  return (
    <h2 className="text-xs font-semibold uppercase tracking-widest text-muted mb-3">
      {title}
    </h2>
  )
}

function Card({ children, className = '' }) {
  return (
    <div className={`bg-surface border border-border rounded-xl ${className}`}>
      {children}
    </div>
  )
}

function FieldLabel({ children }) {
  return (
    <label className="block text-xs font-medium text-muted mb-1.5">{children}</label>
  )
}

function TextInput({ value, onChange, placeholder, disabled }) {
  return (
    <input
      type="text"
      value={value}
      onChange={e => onChange(e.target.value)}
      placeholder={placeholder}
      disabled={disabled}
      className="w-full bg-[#0a0a0f] border border-border rounded-xl px-4 py-2.5
                 text-sm text-[#e8e8f0] placeholder:text-faint
                 focus:outline-none focus:border-primary transition-colors
                 disabled:opacity-50"
    />
  )
}

function TextArea({ value, onChange, placeholder, rows = 3, disabled }) {
  return (
    <textarea
      value={value}
      onChange={e => onChange(e.target.value)}
      placeholder={placeholder}
      rows={rows}
      disabled={disabled}
      className="w-full bg-[#0a0a0f] border border-border rounded-xl px-4 py-2.5
                 text-sm text-[#e8e8f0] placeholder:text-faint resize-none
                 focus:outline-none focus:border-primary transition-colors
                 disabled:opacity-50"
    />
  )
}

// ── Plan badge ────────────────────────────────────────────────────────────────

function PlanBadge({ plan }) {
  const colours = {
    free:     'bg-border text-muted',
    pro:      'bg-primary/20 text-primary',
    business: 'bg-warning/20 text-warning',
  }
  return (
    <span className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium ${colours[plan] ?? colours.free}`}>
      {PLAN_LABELS[plan] ?? plan}
    </span>
  )
}

// ── Usage bar ─────────────────────────────────────────────────────────────────

function UsageBar({ label, used, max }) {
  const pct = max ? Math.min(Math.round((used / max) * 100), 100) : 0
  const colour = pct >= 90 ? 'bg-danger' : pct >= 70 ? 'bg-warning' : 'bg-primary'
  return (
    <div className="space-y-1">
      <div className="flex justify-between text-xs text-muted">
        <span>{label}</span>
        <span>{max === null ? `${used} (unlimited)` : `${used} / ${max}`}</span>
      </div>
      <div className="w-full bg-[#0a0a0f] rounded-full h-1.5">
        <div className={`h-1.5 rounded-full transition-all ${colour}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  )
}

// ── Plan upgrade card ─────────────────────────────────────────────────────────

function UpgradeCard({ tier, price, features, currentPlan, onUpgrade, upgrading }) {
  const isCurrentPlan = currentPlan === tier
  const isDowngrade   = currentPlan === 'business' && tier === 'pro'

  return (
    <div className={`rounded-xl border p-5 flex flex-col gap-3 transition-colors ${
      isCurrentPlan
        ? 'border-primary bg-primary/10 shadow-[0_0_20px_rgba(108,92,231,0.15)]'
        : 'border-border bg-surface hover:border-border-active'
    }`}>
      <div className="flex items-center justify-between">
        <div>
          <div className="font-semibold text-[#e8e8f0]">{PLAN_LABELS[tier]}</div>
          {price > 0
            ? <div className="text-2xl font-bold text-[#e8e8f0] mt-0.5">
                ${price}<span className="text-sm font-normal text-muted">/mo</span>
              </div>
            : <div className="text-2xl font-bold text-[#e8e8f0] mt-0.5">Free</div>
          }
        </div>
        {isCurrentPlan && <PlanBadge plan={tier} />}
      </div>

      <ul className="space-y-1.5 flex-1">
        {features.map(f => (
          <li key={f} className="flex items-start gap-2 text-sm text-muted">
            <span className="text-primary mt-0.5">✓</span>
            <span>{f}</span>
          </li>
        ))}
      </ul>

      {!isCurrentPlan && !isDowngrade && price > 0 && (
        <button
          onClick={() => onUpgrade(tier)}
          disabled={upgrading === tier}
          className="mt-auto w-full py-2 px-4 rounded-xl bg-primary hover:bg-primary/90
                     disabled:opacity-50 text-sm font-medium text-white transition-colors
                     shadow-[0_0_16px_rgba(108,92,231,0.3)]"
        >
          {upgrading === tier ? 'Redirecting…' : `Upgrade to ${PLAN_LABELS[tier]}`}
        </button>
      )}
      {isCurrentPlan && (
        <div className="text-xs text-center text-muted">Current plan</div>
      )}
      {isDowngrade && !isCurrentPlan && (
        <div className="text-xs text-center text-faint">Contact support to downgrade</div>
      )}
    </div>
  )
}

// ── Integration row ───────────────────────────────────────────────────────────

function IntegrationRow({ icon, label, description, connected, onConnect, onDisconnect }) {
  return (
    <div className="flex items-center justify-between py-4 border-b border-border last:border-0">
      <div className="flex items-center gap-3">
        <span className="text-xl w-8 text-center">{icon}</span>
        <div>
          <div className="text-sm font-medium text-[#e8e8f0]">{label}</div>
          <div className="text-xs text-muted">{description}</div>
          <div className={`text-xs mt-0.5 font-medium ${connected ? 'text-success' : 'text-faint'}`}>
            {connected ? '● Connected' : '○ Not connected'}
          </div>
        </div>
      </div>
      <div className="flex items-center gap-2">
        {connected && onDisconnect && (
          <button
            onClick={onDisconnect}
            className="text-xs px-3 py-1.5 rounded-lg border border-border
                       text-faint hover:text-danger hover:border-danger/40 transition-colors"
          >
            Disconnect
          </button>
        )}
        <button
          onClick={onConnect}
          className={`text-xs px-3 py-1.5 rounded-lg border transition-colors ${
            connected
              ? 'border-border text-muted hover:text-[#e8e8f0] hover:border-border-active'
              : 'border-primary/50 bg-primary/10 text-primary hover:bg-primary/20'
          }`}
        >
          {connected ? 'Reconnect' : 'Connect'}
        </button>
      </div>
    </div>
  )
}

// ── Profile section ───────────────────────────────────────────────────────────

function ProfileSection() {
  const [form, setForm] = useState({
    business_name: '',
    business_description: '',
    ideal_customer: '',
    tone_preference: 'professional',
  })
  const [loading, setLoading]   = useState(true)
  const [saving, setSaving]     = useState(false)
  const [saved, setSaved]       = useState(false)
  const [error, setError]       = useState(null)

  useEffect(() => {
    api.get('/profile')
      .then(({ data }) => {
        setForm({
          business_name:        data.business_name        ?? '',
          business_description: data.business_description ?? '',
          ideal_customer:       data.ideal_customer       ?? '',
          tone_preference:      data.tone_preference      ?? 'professional',
        })
      })
      .catch(() => {/* silently fall back to empty form */})
      .finally(() => setLoading(false))
  }, [])

  function setField(key) {
    return (val) => {
      setSaved(false)
      setForm(f => ({ ...f, [key]: val }))
    }
  }

  async function handleSave() {
    setSaving(true)
    setError(null)
    setSaved(false)
    try {
      await api.put('/profile', form)
      setSaved(true)
    } catch (err) {
      setError(err?.response?.data?.message ?? 'Failed to save profile')
    } finally {
      setSaving(false)
    }
  }

  const isDirty = !loading // simplified — always show Save when editable

  return (
    <section>
      <SectionHeader title="Profile" />
      <Card className="p-5 space-y-5">
        {loading ? (
          <div className="space-y-4">
            {[...Array(3)].map((_, i) => (
              <div key={i} className="h-10 bg-[#0a0a0f] rounded-xl border border-border animate-pulse" />
            ))}
          </div>
        ) : (
          <>
            <div>
              <FieldLabel>Business name</FieldLabel>
              <TextInput
                value={form.business_name}
                onChange={setField('business_name')}
                placeholder="e.g. Apex Consulting"
                disabled={saving}
              />
            </div>

            <div>
              <FieldLabel>What does your business do?</FieldLabel>
              <TextArea
                value={form.business_description}
                onChange={setField('business_description')}
                placeholder="2–3 sentences describing your products, services, and value proposition…"
                rows={3}
                disabled={saving}
              />
            </div>

            <div>
              <FieldLabel>Who are your ideal customers?</FieldLabel>
              <TextArea
                value={form.ideal_customer}
                onChange={setField('ideal_customer')}
                placeholder="e.g. B2B SaaS companies with 10–50 employees looking to improve their sales pipeline…"
                rows={2}
                disabled={saving}
              />
            </div>

            <div>
              <FieldLabel>Communication tone</FieldLabel>
              <div className="grid grid-cols-3 gap-3">
                {TONE_OPTIONS.map(({ value, label, desc }) => (
                  <button
                    key={value}
                    onClick={() => { setSaved(false); setForm(f => ({ ...f, tone_preference: value })) }}
                    disabled={saving}
                    className={`flex flex-col items-start gap-0.5 px-4 py-3 rounded-xl border text-left transition-all ${
                      form.tone_preference === value
                        ? 'border-primary bg-primary/10 shadow-[0_0_14px_rgba(108,92,231,0.2)]'
                        : 'border-border bg-[#0a0a0f] hover:border-border-active'
                    }`}
                  >
                    <span className="text-sm font-medium text-[#e8e8f0]">{label}</span>
                    <span className="text-xs text-muted">{desc}</span>
                  </button>
                ))}
              </div>
            </div>

            {error && (
              <div className="text-xs text-danger bg-danger/10 border border-danger/20 rounded-lg px-3 py-2">
                {error}
              </div>
            )}

            <div className="flex items-center justify-end gap-3 pt-1">
              {saved && (
                <span className="text-xs text-success">Changes saved</span>
              )}
              <button
                onClick={handleSave}
                disabled={saving}
                className="px-5 py-2 rounded-xl bg-primary hover:bg-primary/90 disabled:opacity-50
                           text-sm font-medium text-white transition-colors
                           shadow-[0_0_16px_rgba(108,92,231,0.25)]"
              >
                {saving ? 'Saving…' : 'Save changes'}
              </button>
            </div>
          </>
        )}
      </Card>
    </section>
  )
}

// ── Billing section ───────────────────────────────────────────────────────────

function BillingSection() {
  const [searchParams] = useSearchParams()
  const billingResult  = searchParams.get('billing')
  const billingTier    = searchParams.get('tier')

  const [billing, setBilling]           = useState(null)
  const [billingLoading, setBillingLoading] = useState(true)
  const [billingError, setBillingError]   = useState(null)
  const [upgrading, setUpgrading]         = useState(null)

  const loadBilling = useCallback(async () => {
    try {
      setBillingLoading(true)
      setBillingError(null)
      const data = await fetchBillingStatus()
      setBilling(data)
    } catch (err) {
      setBillingError(err?.response?.data?.error ?? 'Failed to load billing info')
    } finally {
      setBillingLoading(false)
    }
  }, [])

  useEffect(() => { loadBilling() }, [loadBilling])

  async function handleUpgrade(tier) {
    setUpgrading(tier)
    try {
      await startCheckout(tier)
    } catch (err) {
      console.error('Checkout failed:', err)
      setUpgrading(null)
    }
  }

  const currentPlan = billing?.plan ?? 'free'

  return (
    <section>
      <SectionHeader title="Plan & Billing" />

      {billingResult === 'success' && (
        <div className="rounded-xl bg-success/10 border border-success/20 px-4 py-3 text-sm text-success mb-4">
          Payment successful — you are now on the <strong>{PLAN_LABELS[billingTier] ?? billingTier}</strong> plan.
        </div>
      )}
      {billingResult === 'cancelled' && (
        <div className="rounded-xl bg-surface border border-border px-4 py-3 text-sm text-muted mb-4">
          Upgrade cancelled — no charge was made.
        </div>
      )}

      {billingLoading ? (
        <div className="space-y-3">
          <div className="h-28 bg-surface rounded-xl border border-border animate-pulse" />
          <div className="grid grid-cols-3 gap-4">
            {[...Array(3)].map((_, i) => (
              <div key={i} className="h-48 bg-surface rounded-xl border border-border animate-pulse" />
            ))}
          </div>
        </div>
      ) : billingError ? (
        <div className="text-xs text-danger bg-danger/10 border border-danger/20 rounded-xl px-4 py-3">
          {billingError}
        </div>
      ) : (
        <>
          {/* Current plan summary */}
          <Card className="p-5 mb-4 space-y-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-3">
                <span className="text-sm text-muted">Current plan</span>
                <PlanBadge plan={currentPlan} />
                {billing?.subscription_status && billing.subscription_status !== 'active' && (
                  <span className="text-xs text-warning">({billing.subscription_status})</span>
                )}
              </div>
              {billing?.next_billing_date && (
                <div className="text-xs text-muted">
                  Next billing: {new Date(billing.next_billing_date).toLocaleDateString()}
                </div>
              )}
            </div>

            <div className="space-y-3">
              <UsageBar
                label="Monthly agent runs"
                used={billing?.usage?.monthly_runs ?? 0}
                max={billing?.limits?.monthly_runs ?? null}
              />
              {billing?.limits?.daily_emails != null && (
                <UsageBar
                  label="Daily emails processed"
                  used={billing?.usage?.daily_emails ?? 0}
                  max={billing.limits.daily_emails}
                />
              )}
            </div>
          </Card>

          {/* Plan comparison */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
            {TIER_CARDS.map(({ tier, price, features }) => (
              <UpgradeCard
                key={tier}
                tier={tier}
                price={price}
                features={features}
                currentPlan={currentPlan}
                onUpgrade={handleUpgrade}
                upgrading={upgrading}
              />
            ))}
          </div>
        </>
      )}
    </section>
  )
}

// ── Integrations section ──────────────────────────────────────────────────────

function IntegrationsSection() {
  const [gmailConnected, setGmailConnected]       = useState(
    localStorage.getItem('hirenova_gmail_connected') === 'true'
  )
  const [calendarConnected, setCalendarConnected] = useState(
    localStorage.getItem('hirenova_calendar_connected') === 'true'
  )
  const [oauthError, setOAuthError] = useState(null)

  // Listen for OAuth popup postMessage result
  useEffect(() => {
    function onMessage(event) {
      if (event.data?.type !== 'oauth_result') return
      if (!event.data?.success) {
        setOAuthError('Connection failed — please try again')
        return
      }
      if (event.data.provider === 'google') {
        localStorage.setItem('hirenova_gmail_connected', 'true')
        setGmailConnected(true)
      } else if (event.data.provider === 'google_calendar') {
        localStorage.setItem('hirenova_calendar_connected', 'true')
        setCalendarConnected(true)
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [])

  async function openOAuth(includeCalendar = false) {
    setOAuthError(null)
    try {
      const { data } = await api.get(
        `/auth/google/connect${includeCalendar ? '?include_calendar=true' : ''}`
      )
      window.open(data.auth_url, 'hirenova_oauth', 'width=520,height=620,left=200,top=100')
    } catch (err) {
      setOAuthError('Could not start OAuth flow — please try again')
      console.error('OAuth connect failed:', err)
    }
  }

  function handleDisconnect(provider) {
    if (provider === 'gmail') {
      localStorage.removeItem('hirenova_gmail_connected')
      setGmailConnected(false)
    } else if (provider === 'calendar') {
      localStorage.removeItem('hirenova_calendar_connected')
      setCalendarConnected(false)
    }
  }

  return (
    <section>
      <SectionHeader title="Integrations" />
      {oauthError && (
        <div className="text-xs text-danger bg-danger/10 border border-danger/20 rounded-xl px-4 py-3 mb-3">
          {oauthError}
        </div>
      )}
      <Card className="px-5 divide-y divide-border">
        <IntegrationRow
          icon="📧"
          label="Gmail"
          description="Read, classify, and draft email replies"
          connected={gmailConnected}
          onConnect={() => openOAuth(false)}
          onDisconnect={() => handleDisconnect('gmail')}
        />
        <IntegrationRow
          icon="📅"
          label="Google Calendar"
          description="Trigger meeting briefs before calendar events"
          connected={calendarConnected}
          onConnect={() => openOAuth(true)}
          onDisconnect={() => handleDisconnect('calendar')}
        />
      </Card>
    </section>
  )
}

// ── Danger zone section ───────────────────────────────────────────────────────

function DangerZoneSection() {
  const [showDialog, setShowDialog] = useState(false)
  const [confirmText, setConfirmText] = useState('')
  const [resetting, setResetting]   = useState(false)
  const [resetDone, setResetDone]   = useState(false)
  const [resetError, setResetError] = useState(null)

  async function handleReset() {
    if (confirmText !== 'RESET') return
    setResetting(true)
    setResetError(null)
    try {
      await api.post('/reset')
      setResetDone(true)
      setShowDialog(false)
      setConfirmText('')
    } catch (err) {
      setResetError(err?.response?.data?.error ?? 'Reset failed — please try again')
    } finally {
      setResetting(false)
    }
  }

  return (
    <section>
      <SectionHeader title="Danger Zone" />
      <Card className="p-5">
        {resetDone && (
          <div className="mb-4 rounded-xl bg-success/10 border border-success/20 px-4 py-3 text-sm text-success">
            Reset complete. All agent data cleared and 6 default agents recreated.
          </div>
        )}
        {resetError && (
          <div className="mb-4 text-xs text-danger bg-danger/10 border border-danger/20 rounded-lg px-3 py-2">
            {resetError}
          </div>
        )}
        <div className="flex items-center justify-between">
          <div>
            <div className="text-sm font-medium text-[#e8e8f0]">Reset All Data</div>
            <div className="text-xs text-muted mt-0.5">
              Clears all activity, drafts, contacts, and agent memory. Recreates 6 default agents.
              Your profile is preserved.
            </div>
          </div>
          <button
            onClick={() => { setShowDialog(true); setConfirmText(''); setResetError(null) }}
            className="ml-6 shrink-0 text-xs px-4 py-2 rounded-lg border border-danger/30
                       text-danger hover:bg-danger/10 transition-colors"
          >
            Reset All Data
          </button>
        </div>
      </Card>

      {/* Confirmation dialog */}
      {showDialog && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
          <div className="bg-[#12121a] border border-border rounded-2xl p-6 w-full max-w-md shadow-2xl">
            <h3 className="text-base font-semibold text-[#e8e8f0] mb-2">Reset All Data?</h3>
            <p className="text-sm text-muted mb-4">
              This will permanently delete all your agent activity, drafts, contacts, and memory.
              Your 6 default agents will be recreated fresh. Your profile is preserved.
            </p>
            <p className="text-xs text-muted mb-2">
              Type <span className="font-mono font-bold text-danger">RESET</span> to confirm:
            </p>
            <input
              type="text"
              value={confirmText}
              onChange={e => setConfirmText(e.target.value)}
              placeholder="Type RESET"
              className="w-full bg-[#0a0a0f] border border-border rounded-xl px-4 py-2.5
                         text-sm text-[#e8e8f0] placeholder:text-faint mb-4
                         focus:outline-none focus:border-danger transition-colors"
            />
            <div className="flex gap-3 justify-end">
              <button
                onClick={() => { setShowDialog(false); setConfirmText('') }}
                disabled={resetting}
                className="px-4 py-2 rounded-xl border border-border text-sm text-muted
                           hover:text-[#e8e8f0] hover:border-border-active transition-colors"
              >
                Cancel
              </button>
              <button
                onClick={handleReset}
                disabled={confirmText !== 'RESET' || resetting}
                className="px-4 py-2 rounded-xl bg-danger hover:bg-danger/90 disabled:opacity-40
                           text-sm font-medium text-white transition-colors"
              >
                {resetting ? 'Resetting…' : 'Reset Everything'}
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  )
}

// ── Account section ───────────────────────────────────────────────────────────

function AccountSection() {
  const navigate = useNavigate()

  function handleSignOut() {
    localStorage.clear()
    navigate('/onboarding')
  }

  const userId = localStorage.getItem('hirenova_user_id') ?? '—'

  return (
    <section>
      <SectionHeader title="Account" />
      <Card className="p-5">
        <div className="flex items-center justify-between">
          <div>
            <div className="text-xs text-muted mb-0.5">Signed in as</div>
            <div className="text-sm text-[#e8e8f0] font-mono">{userId}</div>
          </div>
          <button
            onClick={handleSignOut}
            className="text-xs px-4 py-2 rounded-lg border border-danger/30 text-danger
                       hover:bg-danger/10 transition-colors"
          >
            Sign out
          </button>
        </div>
      </Card>
    </section>
  )
}

// ── Main page ─────────────────────────────────────────────────────────────────

export default function Settings() {
  const navigate = useNavigate()

  return (
    <div className="min-h-screen bg-[#0a0a0f] text-[#e8e8f0]">
      {/* Topbar */}
      <header className="sticky top-0 z-10 bg-[#0a0a0f]/80 backdrop-blur border-b border-border">
        <div className="max-w-3xl mx-auto px-6 h-14 flex items-center justify-between">
          <button
            onClick={() => navigate('/')}
            className="flex items-center gap-1.5 text-sm text-muted hover:text-[#e8e8f0] transition-colors"
          >
            ← Dashboard
          </button>
          <span className="text-sm font-bold tracking-tight">
            HireNova<span className="text-muted font-mono text-xs">.ai</span>
          </span>
          <div className="w-24" />
        </div>
      </header>

      <main className="max-w-3xl mx-auto px-6 py-8 space-y-10">
        <ProfileSection />
        <BillingSection />
        <IntegrationsSection />
        <AccountSection />
        <DangerZoneSection />
      </main>
    </div>
  )
}
