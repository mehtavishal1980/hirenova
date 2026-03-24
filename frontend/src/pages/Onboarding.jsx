import { useState, useEffect, useRef, useCallback } from 'react'
import { useNavigate } from 'react-router-dom'
import api from '../services/api'

// ── Constants ─────────────────────────────────────────────────────────────────

const TOTAL_STEPS = 5

const TONE_OPTIONS = [
  {
    value: 'professional',
    label: 'Professional',
    description: 'Clear, direct, and business-focused',
    icon: '💼',
  },
  {
    value: 'friendly',
    label: 'Friendly',
    description: 'Warm and approachable without being casual',
    icon: '😊',
  },
  {
    value: 'casual',
    label: 'Casual',
    description: 'Relaxed and conversational',
    icon: '✌️',
  },
]

// ── Progress indicator ────────────────────────────────────────────────────────

function ProgressBar({ step }) {
  return (
    <div className="flex items-center gap-0 mb-10">
      {Array.from({ length: TOTAL_STEPS }).map((_, i) => {
        const done = i < step
        const active = i === step
        return (
          <div key={i} className="flex items-center flex-1 last:flex-none">
            {/* Circle */}
            <div
              className={[
                'w-8 h-8 rounded-full flex items-center justify-center text-xs font-bold shrink-0 transition-all duration-300',
                done
                  ? 'bg-primary text-white shadow-[0_0_12px_rgba(108,92,231,0.4)]'
                  : active
                  ? 'bg-primary/20 border-2 border-primary text-primary'
                  : 'bg-surface border border-border text-faint',
              ].join(' ')}
            >
              {done ? (
                <svg className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2.5}>
                  <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
                </svg>
              ) : (
                i + 1
              )}
            </div>
            {/* Connector line */}
            {i < TOTAL_STEPS - 1 && (
              <div
                className={[
                  'h-px flex-1 mx-1 transition-all duration-500',
                  done ? 'bg-primary' : 'bg-border',
                ].join(' ')}
              />
            )}
          </div>
        )
      })}
    </div>
  )
}

// ── Step 1 — Business name ────────────────────────────────────────────────────

function StepBusinessName({ value, onChange, onNext }) {
  const inputRef = useRef(null)
  useEffect(() => inputRef.current?.focus(), [])

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold text-[#e8e8f0] mb-2">What's your business name?</h2>
        <p className="text-sm text-muted">Your agents will use this when communicating on your behalf.</p>
      </div>
      <input
        ref={inputRef}
        type="text"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => e.key === 'Enter' && value.trim() && onNext()}
        placeholder="e.g. Acme Consulting"
        className="w-full bg-surface border border-border rounded-xl px-4 py-3 text-[#e8e8f0] text-base placeholder:text-faint focus:outline-none focus:border-primary transition-colors"
      />
    </div>
  )
}

// ── Step 2 — Business description ─────────────────────────────────────────────

function StepBusinessDescription({ value, onChange }) {
  const ref = useRef(null)
  useEffect(() => ref.current?.focus(), [])

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold text-[#e8e8f0] mb-2">What does your business do?</h2>
        <p className="text-sm text-muted">2–3 sentences. Your agents use this to understand your context.</p>
      </div>
      <textarea
        ref={ref}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder="e.g. We help SaaS companies grow their outbound pipeline through done-for-you demand generation campaigns. Our clients are B2B software companies with 10–200 employees."
        rows={4}
        className="w-full bg-surface border border-border rounded-xl px-4 py-3 text-[#e8e8f0] text-base placeholder:text-faint focus:outline-none focus:border-primary transition-colors resize-none leading-relaxed"
      />
    </div>
  )
}

// ── Step 3 — Ideal customer ───────────────────────────────────────────────────

function StepIdealCustomer({ value, onChange }) {
  const ref = useRef(null)
  useEffect(() => ref.current?.focus(), [])

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold text-[#e8e8f0] mb-2">Who are your ideal customers?</h2>
        <p className="text-sm text-muted">
          Your Lead Scout uses this to score how well new contacts match your target.
        </p>
      </div>
      <textarea
        ref={ref}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder="e.g. Founders and VPs of Sales at B2B SaaS companies with 10–500 employees who are frustrated with inconsistent pipeline and want a reliable outbound system."
        rows={4}
        className="w-full bg-surface border border-border rounded-xl px-4 py-3 text-[#e8e8f0] text-base placeholder:text-faint focus:outline-none focus:border-primary transition-colors resize-none leading-relaxed"
      />
    </div>
  )
}

// ── Step 4 — Tone selector ────────────────────────────────────────────────────

function StepTone({ value, onChange }) {
  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold text-[#e8e8f0] mb-2">
          How would you describe your communication style?
        </h2>
        <p className="text-sm text-muted">Your agents will match this tone when drafting emails.</p>
      </div>
      <div className="grid grid-cols-3 gap-3">
        {TONE_OPTIONS.map((opt) => (
          <button
            key={opt.value}
            onClick={() => onChange(opt.value)}
            className={[
              'flex flex-col items-center gap-2 rounded-xl border-2 px-4 py-5 text-center transition-all duration-200',
              value === opt.value
                ? 'border-primary bg-primary/10 shadow-[0_0_16px_rgba(108,92,231,0.2)]'
                : 'border-border bg-surface hover:border-border-active hover:bg-surface-hover',
            ].join(' ')}
          >
            <span className="text-2xl select-none">{opt.icon}</span>
            <span className={`text-sm font-semibold ${value === opt.value ? 'text-primary' : 'text-[#e8e8f0]'}`}>
              {opt.label}
            </span>
            <span className="text-xs text-muted leading-snug">{opt.description}</span>
          </button>
        ))}
      </div>
    </div>
  )
}

// ── Step 5 — Gmail OAuth ──────────────────────────────────────────────────────

function OAuthButton({ label, icon, connected, connecting, onClick, optional = false }) {
  if (connected) {
    return (
      <div className="flex items-center gap-3 px-4 py-3.5 rounded-xl bg-success/10 border border-success/30">
        <span className="text-xl">{icon}</span>
        <div className="flex-1">
          <p className="text-sm font-medium text-success">{label} connected</p>
          {optional && <p className="text-xs text-muted">Optional · Connected</p>}
        </div>
        <svg className="w-5 h-5 text-success" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2.5}>
          <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
        </svg>
      </div>
    )
  }

  return (
    <button
      onClick={onClick}
      disabled={connecting}
      className={[
        'w-full flex items-center gap-3 px-4 py-3.5 rounded-xl border transition-all duration-200 text-left',
        optional
          ? 'border-border bg-surface hover:border-border-active hover:bg-surface-hover'
          : 'border-primary/40 bg-primary/10 hover:bg-primary/15 hover:border-primary/60',
        connecting ? 'opacity-60 cursor-not-allowed' : '',
      ].join(' ')}
    >
      <span className="text-xl">{icon}</span>
      <div className="flex-1">
        <p className={`text-sm font-medium ${optional ? 'text-[#e8e8f0]' : 'text-primary'}`}>
          {connecting ? `Connecting ${label}…` : `Connect ${label}`}
        </p>
        {optional && <p className="text-xs text-muted">Optional · Used for Meeting Prep agent</p>}
      </div>
      {!connecting && (
        <svg className="w-4 h-4 text-muted" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
          <path strokeLinecap="round" strokeLinejoin="round" d="M10 6H6a2 2 0 00-2 2v10a2 2 0 002 2h10a2 2 0 002-2v-4M14 4h6m0 0v6m0-6L10 14" />
        </svg>
      )}
    </button>
  )
}

function StepConnect({ gmailConnected, calendarConnected, onConnect }) {
  const [connectingGmail, setConnectingGmail] = useState(false)
  const [connectingCalendar, setConnectingCalendar] = useState(false)

  async function openPopup(includeCalendar) {
    const setter = includeCalendar ? setConnectingCalendar : setConnectingGmail
    setter(true)
    try {
      const { data } = await api.get('/auth/google/connect', {
        params: { include_calendar: includeCalendar ? 'true' : 'false' },
      })
      const popup = window.open(
        data.auth_url,
        'hirenova_oauth',
        'width=520,height=640,left=200,top=100,resizable=yes,scrollbars=yes'
      )
      if (!popup) {
        alert('Please allow popups for this site to connect your Google account.')
      }
    } catch (err) {
      console.error('OAuth connect error:', err)
      alert('Could not start OAuth flow. Please try again.')
    } finally {
      setter(false)
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold text-[#e8e8f0] mb-2">Connect your email</h2>
        <p className="text-sm text-muted">
          Your Inbox Manager needs Gmail access to read, classify, and draft replies on your behalf.
        </p>
      </div>

      <div className="space-y-3">
        <OAuthButton
          label="Gmail"
          icon="📧"
          connected={gmailConnected}
          connecting={connectingGmail}
          onClick={() => openPopup(false)}
        />
        <OAuthButton
          label="Google Calendar"
          icon="📅"
          connected={calendarConnected}
          connecting={connectingCalendar}
          onClick={() => openPopup(true)}
          optional
        />
      </div>

      {!gmailConnected && (
        <p className="text-xs text-faint text-center">
          Gmail connection is required to activate your agents.
        </p>
      )}

      {gmailConnected && (
        <div className="bg-accent/10 border border-accent/20 rounded-xl px-4 py-3">
          <p className="text-sm text-accent font-medium mb-1">All set!</p>
          <p className="text-xs text-muted leading-relaxed">
            Your agents will start running immediately. You'll see activity in your dashboard
            within 60 seconds as your Inbox Manager processes your recent emails.
          </p>
        </div>
      )}
    </div>
  )
}

// ── Main wizard ───────────────────────────────────────────────────────────────

const INITIAL_DATA = {
  business_name: '',
  business_description: '',
  ideal_customer: '',
  tone_preference: 'professional',
  timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
}

export default function Onboarding() {
  const [step, setStep] = useState(0)
  const [direction, setDirection] = useState(1) // 1 = forward, -1 = backward
  const [formData, setFormData] = useState(INITIAL_DATA)
  const [gmailConnected, setGmailConnected] = useState(false)
  const [calendarConnected, setCalendarConnected] = useState(false)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [error, setError] = useState('')
  const navigate = useNavigate()

  // Listen for OAuth popup results
  useEffect(() => {
    function handleMessage(e) {
      if (e.data?.type !== 'oauth_result') return
      if (e.data.success) {
        if (e.data.provider === 'google') setGmailConnected(true)
        if (e.data.provider === 'google_calendar') {
          // Calendar OAuth also grants Gmail scopes — mark both connected
          setGmailConnected(true)
          setCalendarConnected(true)
        }
      }
    }
    window.addEventListener('message', handleMessage)
    return () => window.removeEventListener('message', handleMessage)
  }, [])

  const field = useCallback(
    (key) => (val) => setFormData((prev) => ({ ...prev, [key]: val })),
    []
  )

  // ── Validation per step ──────────────────────────────────────

  function canAdvance() {
    switch (step) {
      case 0: return formData.business_name.trim().length >= 2
      case 1: return formData.business_description.trim().length >= 20
      case 2: return formData.ideal_customer.trim().length >= 10
      case 3: return Boolean(formData.tone_preference)
      case 4: return gmailConnected
      default: return false
    }
  }

  // ── Navigation ────────────────────────────────────────────────

  function goNext() {
    if (!canAdvance()) return
    if (step < TOTAL_STEPS - 1) {
      setDirection(1)
      setStep((s) => s + 1)
      setError('')
    } else {
      handleFinish()
    }
  }

  function goBack() {
    if (step === 0) return
    setDirection(-1)
    setStep((s) => s - 1)
    setError('')
  }

  // ── Final submission ──────────────────────────────────────────

  async function handleFinish() {
    setIsSubmitting(true)
    setError('')
    try {
      await api.post('/onboarding/profile', formData)
      await api.post('/onboarding/activate')
      localStorage.setItem('hirenova_onboarding_completed', 'true')
      navigate('/dashboard')
    } catch (err) {
      setError(err.message || 'Something went wrong. Please try again.')
      setIsSubmitting(false)
    }
  }

  // ── Step content ──────────────────────────────────────────────

  function renderStep() {
    switch (step) {
      case 0:
        return (
          <StepBusinessName
            value={formData.business_name}
            onChange={field('business_name')}
            onNext={goNext}
          />
        )
      case 1:
        return (
          <StepBusinessDescription
            value={formData.business_description}
            onChange={field('business_description')}
          />
        )
      case 2:
        return (
          <StepIdealCustomer
            value={formData.ideal_customer}
            onChange={field('ideal_customer')}
          />
        )
      case 3:
        return (
          <StepTone
            value={formData.tone_preference}
            onChange={field('tone_preference')}
          />
        )
      case 4:
        return (
          <StepConnect
            gmailConnected={gmailConnected}
            calendarConnected={calendarConnected}
            onConnect={() => {}} // managed internally by StepConnect
          />
        )
      default:
        return null
    }
  }

  const isLastStep = step === TOTAL_STEPS - 1
  const nextLabel = isLastStep
    ? isSubmitting
      ? 'Activating…'
      : 'Get Started'
    : 'Continue'

  // ── Render ────────────────────────────────────────────────────

  return (
    <div className="min-h-screen bg-[#0a0a0f] flex flex-col">
      {/* Top bar */}
      <div className="flex items-center justify-center h-16 border-b border-border shrink-0">
        <span className="text-base font-bold text-[#e8e8f0] tracking-tight">
          HireNova<span className="text-muted font-mono">.ai</span>
        </span>
      </div>

      {/* Wizard card */}
      <div className="flex-1 flex items-center justify-center px-4 py-12">
        <div className="w-full max-w-lg">
          <ProgressBar step={step} />

          {/* Step content with fade animation */}
          <div
            key={step}
            className="animate-fade-in"
          >
            {renderStep()}
          </div>

          {/* Error */}
          {error && (
            <p className="mt-4 text-sm text-danger bg-danger/10 border border-danger/20 rounded-lg px-4 py-2">
              {error}
            </p>
          )}

          {/* Navigation */}
          <div className="flex items-center justify-between mt-8 pt-6 border-t border-border">
            <button
              onClick={goBack}
              disabled={step === 0}
              className="px-5 py-2.5 text-sm font-medium text-muted hover:text-[#e8e8f0] disabled:opacity-0 disabled:pointer-events-none transition-all"
            >
              ← Back
            </button>

            <div className="flex items-center gap-3">
              <span className="text-xs text-faint font-mono">
                {step + 1} / {TOTAL_STEPS}
              </span>
              <button
                onClick={goNext}
                disabled={!canAdvance() || isSubmitting}
                className={[
                  'px-6 py-2.5 text-sm font-semibold rounded-xl transition-all duration-200',
                  canAdvance() && !isSubmitting
                    ? 'bg-primary text-white hover:bg-primary/90 shadow-[0_0_20px_rgba(108,92,231,0.3)] hover:shadow-[0_0_28px_rgba(108,92,231,0.45)]'
                    : 'bg-surface border border-border text-faint cursor-not-allowed',
                ].join(' ')}
              >
                {nextLabel}
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* Footer hint */}
      <div className="text-center pb-8 text-xs text-faint">
        Your data is used only to power your agents. We never share it.
      </div>
    </div>
  )
}
